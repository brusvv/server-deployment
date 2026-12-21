#!/usr/bin/env python3
"""Validate backup archives and build a digest-bound manifest from an opened FD."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import stat
import sys
import tarfile
import zlib
from pathlib import Path
from typing import Any


# Resource ceilings protect privileged validation from archive bombs and
# pathological metadata. Keep these limits aligned with supported backup sizes.
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_COUNT = 20_000
MAX_TOTAL_FILE_BYTES = 4 * 1024 * 1024 * 1024
MAX_SINGLE_FILE_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_PATH_BYTES = 4096
MAX_MEMBER_DEPTH = 128
MAX_TOTAL_PATH_COMPONENTS = 40_000
MAX_EXPANDED_ARCHIVE_BYTES = MAX_TOTAL_FILE_BYTES + MAX_MEMBER_COUNT * 8192 + 16 * 1024 * 1024
READ_CHUNK_BYTES = 1024 * 1024
MANIFEST_SCHEMA = 1


def _operator_text(english: str, russian: str, **values: object) -> str:
    template = russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english
    return template.format(**values)


class ArchiveValidationError(ValueError):
    pass


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _stat_signature(st: os.stat_result) -> tuple[int, ...]:
    """Metadata that must remain stable while a pinned archive FD is inspected."""
    return (
        st.st_dev,
        st.st_ino,
        st.st_mode,
        st.st_uid,
        st.st_gid,
        st.st_nlink,
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
    )


def _sha256_fd(fd: int, size: int) -> str:
    """Hash exactly size bytes without changing the caller's shared file offset."""
    if not hasattr(os, "pread"):
        raise ArchiveValidationError("pread is required for descriptor-bound archive validation")
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        chunk = os.pread(fd, min(READ_CHUNK_BYTES, size - offset), offset)
        if not chunk:
            raise ArchiveValidationError("backup archive was truncated while hashing")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(fd, 1, size):
        raise ArchiveValidationError("backup archive size changed while hashing")
    return digest.hexdigest()


def _verify_gzip_stream_fd(fd: int) -> None:
    """Read the entire gzip stream so CRC/trailer truncation cannot be skipped."""
    try:
        original_offset = os.lseek(fd, 0, os.SEEK_CUR)
        duplicate_fd = os.dup(fd)
        raw = os.fdopen(duplicate_fd, "rb")
    except OSError as exc:
        raise ArchiveValidationError(f"Cannot duplicate archive for gzip integrity check: {exc}") from exc

    expanded = 0
    try:
        with raw:
            raw.seek(0)
            with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
                while True:
                    chunk = stream.read(READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    expanded += len(chunk)
                    if expanded > MAX_EXPANDED_ARCHIVE_BYTES:
                        raise ArchiveValidationError(
                            "Expanded gzip stream exceeds the archive safety limit "
                            f"({expanded} > {MAX_EXPANDED_ARCHIVE_BYTES} bytes)"
                        )
    except ArchiveValidationError:
        raise
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ArchiveValidationError(f"Backup gzip stream is truncated or corrupt: {exc}") from exc
    finally:
        try:
            os.lseek(fd, original_offset, os.SEEK_SET)
        except OSError as exc:
            raise ArchiveValidationError(f"Cannot restore archive descriptor offset: {exc}") from exc


def _check_destination_components(filesystem_root: Path, parts: tuple[str, ...]) -> None:
    """Reject symlinked destination components without following them.

    This is an early structural check only. It is not a substitute for the
    descriptor-relative destination pinning required by a Restore executor.
    """
    current = Path(filesystem_root.anchor)
    components = (*filesystem_root.parts[1:], *parts)
    if not components and not current.is_dir():
        raise ArchiveValidationError(_operator_text(
            "Restore root is not a directory: {path}",
            "Корень восстановления не является каталогом: {path}",
            path=current,
        ))

    for index, part in enumerate(components):
        current = current / part
        try:
            current.lstat()
        except FileNotFoundError:
            break
        except OSError as exc:
            raise ArchiveValidationError(_operator_text(
                "Cannot inspect destination component {path}: {error}",
                "Не удалось проверить компонент пути назначения {path}: {error}",
                path=current, error=exc,
            )) from exc
        if current.is_symlink():
            raise ArchiveValidationError(_operator_text(
                "Destination path contains a symlink: {path}",
                "Путь назначения содержит symlink: {path}",
                path=current,
            ))
        if index < len(components) - 1 and not current.is_dir():
            raise ArchiveValidationError(_operator_text(
                "Destination parent is not a directory: {path}",
                "Родительский компонент назначения не является каталогом: {path}",
                path=current,
            ))


def _allowed_roots(allowed_roots: list[str]) -> list[str]:
    roots = [os.path.abspath(root).lstrip("/") for root in allowed_roots]
    roots = [root.rstrip("/") for root in roots if root.rstrip("/")]
    if not roots:
        raise ArchiveValidationError(_operator_text(
            "No allowed restore paths were configured.",
            "Не настроены разрешённые пути восстановления.",
        ))
    return roots


def _hash_member(tf: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    stream = tf.extractfile(member)
    if stream is None:
        raise ArchiveValidationError(f"Cannot read regular archive member: {member.name}")
    digest = hashlib.sha256()
    actual_size = 0
    try:
        with stream:
            while True:
                chunk = stream.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                actual_size += len(chunk)
                if actual_size > member.size:
                    raise ArchiveValidationError(f"Archive member exceeds its declared size: {member.name}")
                digest.update(chunk)
    except (OSError, EOFError, tarfile.TarError, zlib.error) as exc:
        raise ArchiveValidationError(f"Cannot fully read archive member {member.name}: {exc}") from exc
    if actual_size != member.size:
        raise ArchiveValidationError(
            f"Archive member is truncated: {member.name} (read {actual_size}, expected {member.size})"
        )
    return digest.hexdigest()


def inspect_archive_fd(
    archive_fd: int,
    allowed_roots: list[str],
    filesystem_root: str = "/",
) -> dict[str, Any]:
    """Validate and describe the exact archive object opened by the caller.

    The caller retains ownership of archive_fd. The returned manifest contains
    normalized member names and content digests, but archive UID/GID/mode
    values are evidence only and must never be applied without a separate
    destination ownership policy.
    """
    roots = _allowed_roots(allowed_roots)
    try:
        before = os.fstat(archive_fd)
    except OSError as exc:
        raise ArchiveValidationError(f"Cannot inspect opened backup archive: {exc}") from exc
    if not stat.S_ISREG(before.st_mode):
        raise ArchiveValidationError(_operator_text(
            "Backup archive must be a regular, non-symlink file.",
            "Архив резервной копии должен быть обычным файлом, не являющимся symlink.",
        ))
    if before.st_size > MAX_ARCHIVE_BYTES:
        raise ArchiveValidationError(_operator_text(
            "Backup archive exceeds the compressed size limit ({size} > {limit} bytes).",
            "Архив превышает ограничение сжатого размера ({size} > {limit} байт).",
            size=before.st_size, limit=MAX_ARCHIVE_BYTES,
        ))

    signature_before = _stat_signature(before)
    archive_sha_before = _sha256_fd(archive_fd, before.st_size)
    _verify_gzip_stream_fd(archive_fd)
    try:
        original_offset = os.lseek(archive_fd, 0, os.SEEK_CUR)
        duplicate_fd = os.dup(archive_fd)
        archive_file = os.fdopen(duplicate_fd, "rb")
    except OSError as exc:
        raise ArchiveValidationError(f"Cannot duplicate or seek opened backup archive: {exc}") from exc

    manifest_members: list[dict[str, Any]] = []
    try:
        with archive_file:
            # dup() shares the open-file-description offset. Start parsing at
            # byte zero, then restore the caller's offset in the outer finally.
            archive_file.seek(0)
            try:
                tf = tarfile.open(fileobj=archive_file, mode="r:gz")
            except (OSError, tarfile.TarError, EOFError, zlib.error) as exc:
                raise ArchiveValidationError(_operator_text(
                    "Cannot read backup archive: {error}",
                    "Не удалось прочитать архив резервной копии: {error}",
                    error=exc,
                )) from exc

            with tf:
                members: list[tarfile.TarInfo] = []
                total_file_bytes = 0
                for member in tf:
                    if len(members) >= MAX_MEMBER_COUNT:
                        raise ArchiveValidationError(_operator_text(
                            "Backup archive exceeds the member count limit ({limit}).",
                            "Архив превышает ограничение количества записей ({limit}).",
                            limit=MAX_MEMBER_COUNT,
                        ))
                    if not isinstance(member.name, str):
                        raise ArchiveValidationError("Archive member name is not text")
                    pax_headers = getattr(member, "pax_headers", {}) or {}
                    if getattr(member, "sparse", None) is not None or any(
                        str(key).startswith("GNU.sparse.") for key in pax_headers
                    ):
                        raise ArchiveValidationError(
                            f"Sparse archive members are not supported: {member.name!r}"
                        )

                    path_bytes = len(member.name.encode("utf-8", errors="surrogatepass"))
                    if path_bytes > MAX_MEMBER_PATH_BYTES:
                        raise ArchiveValidationError(_operator_text(
                            "Archive member path exceeds the length limit ({size} > {limit} bytes).",
                            "Путь записи архива превышает ограничение длины ({size} > {limit} байт).",
                            size=path_bytes, limit=MAX_MEMBER_PATH_BYTES,
                        ))

                    if member.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
                        if member.size < 0 or member.size > MAX_SINGLE_FILE_BYTES:
                            raise ArchiveValidationError(_operator_text(
                                "Archive member exceeds the per-file size limit: {name}",
                                "Запись архива превышает ограничение размера файла: {name}",
                                name=member.name,
                            ))
                        total_file_bytes += member.size
                        if total_file_bytes > MAX_TOTAL_FILE_BYTES:
                            raise ArchiveValidationError(_operator_text(
                                "Backup archive exceeds the total uncompressed file size limit ({limit} bytes).",
                                "Архив превышает ограничение общего распакованного размера файлов ({limit} байт).",
                                limit=MAX_TOTAL_FILE_BYTES,
                            ))
                    elif member.type == tarfile.DIRTYPE:
                        if member.size != 0:
                            raise ArchiveValidationError(f"Directory entry has a non-zero payload: {member.name}")
                    else:
                        members.append(member)
                        continue
                    members.append(member)

                if not members:
                    raise ArchiveValidationError(_operator_text(
                        "Backup archive is empty.",
                        "Архив резервной копии пуст.",
                    ))

                names: set[str] = set()
                member_types: dict[str, str] = {}
                normalized: list[tuple[tarfile.TarInfo, str, str]] = []
                total_path_components = 0

                for member in members:
                    name = member.name
                    if not name or name.startswith("/") or "\x00" in name or "\\" in name:
                        raise ArchiveValidationError(_operator_text(
                            "Unsafe absolute, empty or non-portable archive path: {name}",
                            "Недопустимый абсолютный, пустой или непереносимый путь в архиве: {name}",
                            name=repr(name),
                        ))

                    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
                        if member.issym():
                            raise ArchiveValidationError(_operator_text(
                                "Symbolic links are not allowed in backup archives: {name}",
                                "Символические ссылки запрещены в архивах резервных копий: {name}",
                                name=name,
                            ))
                        if member.islnk():
                            raise ArchiveValidationError(_operator_text(
                                "Hard links are not allowed in backups: {name}",
                                "Жёсткие ссылки запрещены в архивах резервных копий: {name}",
                                name=name,
                            ))
                        raise ArchiveValidationError(_operator_text(
                            "Unsupported archive entry type: {name}",
                            "Неподдерживаемый тип записи архива: {name}",
                            name=name,
                        ))

                    parts = name.split("/")
                    entry_type = "dir" if member.type == tarfile.DIRTYPE else "file"
                    if any(part in ("", ".", "..") for part in parts):
                        if not (
                            entry_type == "dir"
                            and parts[-1] == ""
                            and all(part not in ("", ".", "..") for part in parts[:-1])
                        ):
                            raise ArchiveValidationError(_operator_text(
                                "Unsafe archive path: {name}",
                                "Недопустимый путь в архиве: {name}",
                                name=repr(name),
                            ))
                        name = name[:-1]

                    if not name or name in names:
                        raise ArchiveValidationError(_operator_text(
                            "Duplicate or invalid archive path: {name}",
                            "Повторяющийся или некорректный путь в архиве: {name}",
                            name=repr(name),
                        ))
                    names.add(name)

                    canonical_parts = name.split("/")
                    if len(canonical_parts) > MAX_MEMBER_DEPTH:
                        raise ArchiveValidationError(
                            f"Archive member path exceeds the component depth limit: {name!r}"
                        )
                    total_path_components += len(canonical_parts)
                    if total_path_components > MAX_TOTAL_PATH_COMPONENTS:
                        raise ArchiveValidationError(
                            "Archive exceeds the total path component limit "
                            f"({total_path_components} > {MAX_TOTAL_PATH_COMPONENTS})"
                        )

                    if not any(_inside(name, root) for root in roots):
                        raise ArchiveValidationError(_operator_text(
                            "Path is outside configured backup roots: {name}",
                            "Путь находится вне настроенных каталогов резервной копии: {name}",
                            name=name,
                        ))

                    if not isinstance(member.mode, int) or member.mode < 0 or member.mode & ~0o777:
                        raise ArchiveValidationError(_operator_text(
                            "Unsafe permission bits are not allowed in backups: {name}",
                            "Недопустимые биты прав доступа запрещены в резервных копиях: {name}",
                            name=name,
                        ))
                    if not isinstance(member.uid, int) or member.uid < 0 or not isinstance(member.gid, int) or member.gid < 0:
                        raise ArchiveValidationError(f"Invalid numeric owner metadata: {name}")

                    member_types[name] = entry_type
                    normalized.append((member, name, entry_type))

                # A regular file cannot also be an ancestor of another archive member.
                for _, name, _ in normalized:
                    parts = name.split("/")
                    for index in range(1, len(parts)):
                        parent = "/".join(parts[:index])
                        if member_types.get(parent) == "file":
                            raise ArchiveValidationError(_operator_text(
                                "Archive path collides with a regular file: {parent} -> {name}",
                                "Путь архива конфликтует с обычным файлом: {parent} -> {name}",
                                parent=parent, name=name,
                            ))

                root = Path(filesystem_root).absolute()
                _check_destination_components(root, ())
                for _, name, _ in normalized:
                    _check_destination_components(root, tuple(name.split("/")))

                for member, name, entry_type in normalized:
                    content_sha256 = _hash_member(tf, member) if entry_type == "file" else None
                    manifest_members.append({
                        "path": name,
                        "type": entry_type,
                        "size": member.size if entry_type == "file" else 0,
                        "content_sha256": content_sha256,
                        # Evidence only. Restore must derive target metadata from
                        # policy, never directly from these archive values.
                        "archive_mode": member.mode,
                        "archive_uid": member.uid,
                        "archive_gid": member.gid,
                    })
    except ArchiveValidationError:
        raise
    except (OSError, tarfile.TarError, EOFError, zlib.error) as exc:
        raise ArchiveValidationError(_operator_text(
            "Cannot fully validate backup archive: {error}",
            "Не удалось полностью проверить архив резервной копии: {error}",
            error=exc,
        )) from exc
    finally:
        try:
            os.lseek(archive_fd, original_offset, os.SEEK_SET)
        except OSError as exc:
            raise ArchiveValidationError(f"Cannot restore caller archive offset: {exc}") from exc

    try:
        after = os.fstat(archive_fd)
        archive_sha_after = _sha256_fd(archive_fd, after.st_size)
    except OSError as exc:
        raise ArchiveValidationError(f"Cannot re-check opened archive after validation: {exc}") from exc
    if _stat_signature(after) != signature_before or archive_sha_after != archive_sha_before:
        raise ArchiveValidationError("Backup archive changed while it was being validated")

    manifest: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "archive": {
            "format": "tar.gz",
            "sha256": archive_sha_before,
            "device": before.st_dev,
            "inode": before.st_ino,
            "size": before.st_size,
            "mode": stat.S_IMODE(before.st_mode),
            "uid": before.st_uid,
            "gid": before.st_gid,
            "nlink": before.st_nlink,
            "mtime_ns": before.st_mtime_ns,
            "ctime_ns": before.st_ctime_ns,
        },
        "members": manifest_members,
    }
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    manifest["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
    return manifest


def validate_archive(
    archive: str,
    allowed_roots: list[str],
    filesystem_root: str = "/",
) -> dict[str, Any]:
    """Path convenience API; the fd-based API is required for Restore planning."""
    # Reject an invalid policy before touching the supplied archive path.
    _allowed_roots(allowed_roots)
    try:
        archive_fd = os.open(
            Path(archive),
            os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
        )
    except OSError as exc:
        raise ArchiveValidationError(_operator_text(
            "Cannot safely open backup archive: {error}",
            "Не удалось безопасно открыть архив резервной копии: {error}",
            error=exc,
        )) from exc
    try:
        return inspect_archive_fd(archive_fd, allowed_roots, filesystem_root)
    finally:
        os.close(archive_fd)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(_operator_text(
            "Usage: backup_archive.py ARCHIVE ALLOWED_ROOT [ALLOWED_ROOT ...]",
            "Использование: backup_archive.py АРХИВ РАЗРЕШЁННЫЙ_КАТАЛОГ [ДОПОЛНИТЕЛЬНЫЕ_КАТАЛОГИ]",
        ), file=sys.stderr)
        return 2
    try:
        validate_archive(argv[1], argv[2:])
    except (ArchiveValidationError, OSError, tarfile.TarError, EOFError, zlib.error) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
    print(_operator_text("Archive validation passed.", "Проверка архива прошла успешно."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
