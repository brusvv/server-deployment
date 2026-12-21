#!/usr/bin/env python3
"""Private descriptor-relative extraction staging for a future Restore executor.

This module deliberately does not publish to destination roots and does not
apply archive ownership or permissions. Its only output is an operation-owned
private staging tree.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import tarfile
import zlib
from typing import Any

from backup_archive import ArchiveValidationError, inspect_archive_fd

OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
STAGE_PREFIX = ".sd-restore-"
CHUNK_SIZE = 1024 * 1024


class RestoreStageError(RuntimeError):
    """A staging failure; an already-created stage is deliberately preserved."""


def _require_descriptor_primitives() -> None:
    required = (
        hasattr(os, "O_NOFOLLOW"),
        hasattr(os, "O_DIRECTORY"),
        hasattr(os, "O_CLOEXEC"),
        hasattr(os, "O_NONBLOCK"),
        hasattr(os, "pread"),
        os.open in getattr(os, "supports_dir_fd", set()),
        os.mkdir in getattr(os, "supports_dir_fd", set()),
        os.stat in getattr(os, "supports_dir_fd", set()),
        os.stat in getattr(os, "supports_follow_symlinks", set()),
        os.listdir in getattr(os, "supports_fd", set()),
    )
    if not all(required):
        raise RestoreStageError("descriptor-relative no-follow filesystem primitives are unavailable")


def _directory_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_checked_directory(
    parent_fd: int,
    name: str,
    *,
    create: bool,
    device: int,
) -> int:
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise RestoreStageError(f"invalid staging path component: {name!r}")

    created = False
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
            created = True
            os.fsync(parent_fd)
        except FileExistsError:
            pass

    try:
        fd = os.open(name, _directory_flags(), dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreStageError(f"cannot safely open staging directory {name!r}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_dev != device
            or st.st_uid != os.geteuid()
            or st.st_nlink < 2
        ):
            raise RestoreStageError(f"staging path is not a private owned directory: {name!r}")
        if created:
            os.fchmod(fd, 0o700)
            os.fsync(fd)
        elif stat.S_IMODE(st.st_mode) != 0o700:
            raise RestoreStageError(f"existing staging directory is not mode 0700: {name!r}")
        return fd
    except Exception:
        os.close(fd)
        raise


def _open_directory_path(root_fd: int, parts: list[str], device: int, *, create: bool) -> int:
    current_fd = os.dup(root_fd)
    try:
        for part in parts:
            child_fd = _open_checked_directory(current_fd, part, create=create, device=device)
            os.close(current_fd)
            current_fd = child_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _normalize_member(member: tarfile.TarInfo) -> tuple[str, str, int]:
    if member.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
        entry_type = "file"
    elif member.type == tarfile.DIRTYPE:
        entry_type = "dir"
    else:
        raise RestoreStageError(f"unsupported archive entry type during staging: {member.name!r}")

    name = member.name
    if not isinstance(name, str) or not name or name.startswith("/") or "\x00" in name or "\\" in name:
        raise RestoreStageError(f"unsafe archive path during staging: {name!r}")
    if entry_type == "dir" and name.endswith("/"):
        name = name[:-1]
    parts = name.split("/")
    if not name or any(part in ("", ".", "..") for part in parts):
        raise RestoreStageError(f"non-canonical archive path during staging: {name!r}")
    size = member.size if entry_type == "file" else 0
    if entry_type == "dir" and member.size != 0:
        raise RestoreStageError(f"directory payload is not empty: {name!r}")
    if size < 0:
        raise RestoreStageError(f"negative archive member size: {name!r}")
    return name, entry_type, size


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise RestoreStageError("short write while staging an archive member")
        view = view[written:]


def _hash_fd(fd: int, expected_size: int) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < expected_size:
        chunk = os.pread(fd, min(CHUNK_SIZE, expected_size - offset), offset)
        if not chunk:
            raise RestoreStageError("staged file was truncated during read-back")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(fd, 1, expected_size):
        raise RestoreStageError("staged file grew during read-back")
    return digest.hexdigest()


def _write_staged_file(
    tf: tarfile.TarFile,
    member: tarfile.TarInfo,
    expected: dict[str, Any],
    parent_fd: int,
) -> None:
    basename = expected["path"].split("/")[-1]
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        file_fd = os.open(basename, flags, 0o600, dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreStageError(f"cannot create staged file {expected['path']!r}: {exc}") from exc

    try:
        st = os.fstat(file_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
            raise RestoreStageError(f"staged file identity is unsafe: {expected['path']!r}")
        os.fchmod(file_fd, 0o600)

        stream = tf.extractfile(member)
        if stream is None:
            raise RestoreStageError(f"cannot read archive member: {expected['path']!r}")
        digest = hashlib.sha256()
        actual_size = 0
        try:
            with stream:
                while True:
                    chunk = stream.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    actual_size += len(chunk)
                    if actual_size > expected["size"]:
                        raise RestoreStageError(f"archive member exceeded planned size: {expected['path']!r}")
                    _write_all(file_fd, chunk)
                    digest.update(chunk)
        except (OSError, EOFError, tarfile.TarError, zlib.error) as exc:
            raise RestoreStageError(f"cannot fully stage {expected['path']!r}: {exc}") from exc

        if actual_size != expected["size"]:
            raise RestoreStageError(
                f"staged member size mismatch for {expected['path']!r}: {actual_size} != {expected['size']}"
            )
        if digest.hexdigest() != expected["content_sha256"]:
            raise RestoreStageError(f"staged member digest differs from approved manifest: {expected['path']!r}")

        os.fsync(file_fd)
        after = os.fstat(file_fd)
        if (
            not stat.S_ISREG(after.st_mode)
            or after.st_uid != os.geteuid()
            or after.st_nlink != 1
            or stat.S_IMODE(after.st_mode) != 0o600
            or after.st_size != expected["size"]
        ):
            raise RestoreStageError(f"staged file metadata changed unexpectedly: {expected['path']!r}")
        if _hash_fd(file_fd, expected["size"]) != expected["content_sha256"]:
            raise RestoreStageError(f"staged file read-back digest mismatch: {expected['path']!r}")
        os.fsync(parent_fd)
    finally:
        os.close(file_fd)


def _manifest_tree(members: list[dict[str, Any]]) -> dict[str, Any]:
    root: dict[str, Any] = {}
    for member in members:
        parts = member["path"].split("/")
        node = root
        for part in parts[:-1]:
            child = node.setdefault(part, {"type": "dir", "children": {}})
            if child["type"] != "dir":
                raise RestoreStageError(f"manifest file is an ancestor of another resource: {member['path']!r}")
            node = child["children"]
        basename = parts[-1]
        if member["type"] == "dir":
            child = node.setdefault(basename, {"type": "dir", "children": {}})
            if child["type"] != "dir":
                raise RestoreStageError(f"manifest path type collision: {member['path']!r}")
        else:
            if basename in node:
                raise RestoreStageError(f"duplicate manifest path: {member['path']!r}")
            node[basename] = {"type": "file", **member}
    return root


def _verify_stage_directory(
    directory_fd: int,
    expected: dict[str, Any],
    *,
    device: int,
) -> tuple[int, int]:
    actual_names = set(os.listdir(directory_fd))
    expected_names = set(expected)
    if actual_names != expected_names:
        raise RestoreStageError(
            f"staging directory inventory mismatch: extra={sorted(actual_names - expected_names)}, "
            f"missing={sorted(expected_names - actual_names)}"
        )

    file_count = 0
    total_bytes = 0
    for name, item in expected.items():
        if item["type"] == "dir":
            child_fd = _open_checked_directory(directory_fd, name, create=False, device=device)
            try:
                child_files, child_bytes = _verify_stage_directory(
                    child_fd, item["children"], device=device
                )
                file_count += child_files
                total_bytes += child_bytes
                os.fsync(child_fd)
            finally:
                os.close(child_fd)
            continue

        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            file_fd = os.open(name, flags, dir_fd=directory_fd)
        except OSError as exc:
            raise RestoreStageError(f"cannot read staged file {name!r}: {exc}") from exc
        try:
            st = os.fstat(file_fd)
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_dev != device
                or st.st_uid != os.geteuid()
                or st.st_nlink != 1
                or stat.S_IMODE(st.st_mode) != 0o600
                or st.st_size != item["size"]
            ):
                raise RestoreStageError(f"staged file failed metadata read-back: {item['path']!r}")
            if _hash_fd(file_fd, item["size"]) != item["content_sha256"]:
                raise RestoreStageError(f"staged file failed digest read-back: {item['path']!r}")
            file_count += 1
            total_bytes += item["size"]
        finally:
            os.close(file_fd)

    os.fsync(directory_fd)
    return file_count, total_bytes


def stage_archive_fd(
    archive_fd: int,
    staging_parent_fd: int,
    operation_id: str,
    allowed_roots: list[str],
    expected_manifest_sha256: str,
) -> dict[str, Any]:
    """Extract to a unique private staging tree using descriptor-relative writes.

    A caller must durably journal the operation and expected stage basename
    before invoking this function. Existing/partial stage trees are never
    removed automatically; on error they remain as recovery evidence.
    """
    _require_descriptor_primitives()
    if not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreStageError("invalid restore operation_id")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_manifest_sha256):
        raise RestoreStageError("invalid expected manifest digest")

    try:
        parent_before = os.fstat(staging_parent_fd)
    except OSError as exc:
        raise RestoreStageError(f"cannot inspect staging parent descriptor: {exc}") from exc
    if (
        not stat.S_ISDIR(parent_before.st_mode)
        or parent_before.st_uid != os.geteuid()
        or stat.S_IMODE(parent_before.st_mode) != 0o700
    ):
        raise RestoreStageError("staging parent must be an owned directory with mode 0700")

    try:
        manifest = inspect_archive_fd(archive_fd, allowed_roots)
    except (ArchiveValidationError, OSError) as exc:
        raise RestoreStageError(f"archive validation failed before staging: {exc}") from exc
    if manifest["manifest_sha256"] != expected_manifest_sha256:
        raise RestoreStageError("archive manifest changed after Restore plan confirmation")

    stage_name = f"{STAGE_PREFIX}{operation_id}"
    root_fd: int | None = None
    created = False
    try:
        try:
            os.mkdir(stage_name, 0o700, dir_fd=staging_parent_fd)
            created = True
        except FileExistsError as exc:
            raise RestoreStageError(f"staging path already exists; refusing to overwrite: {stage_name}") from exc
        os.fsync(staging_parent_fd)
        root_fd = _open_checked_directory(
            staging_parent_fd, stage_name, create=False, device=parent_before.st_dev
        )
        root_stat = os.fstat(root_fd)
        expected_tree = _manifest_tree(manifest["members"])

        original_offset = os.lseek(archive_fd, 0, os.SEEK_CUR)
        duplicate_fd = os.dup(archive_fd)
        archive_file = os.fdopen(duplicate_fd, "rb")
        try:
            with archive_file:
                archive_file.seek(0)
                with tarfile.open(fileobj=archive_file, mode="r:gz") as tf:
                    index = 0
                    for member in tf:
                        if index >= len(manifest["members"]):
                            raise RestoreStageError("archive contains more entries than the confirmed manifest")
                        expected = manifest["members"][index]
                        name, entry_type, size = _normalize_member(member)
                        if (
                            name != expected["path"]
                            or entry_type != expected["type"]
                            or size != expected["size"]
                        ):
                            raise RestoreStageError(
                                f"archive entry differs from confirmed manifest at index {index}: {name!r}"
                            )
                        parts = name.split("/")
                        if entry_type == "dir":
                            directory_fd = _open_directory_path(
                                root_fd, parts, root_stat.st_dev, create=True
                            )
                            try:
                                os.fsync(directory_fd)
                            finally:
                                os.close(directory_fd)
                        else:
                            parent_fd = _open_directory_path(
                                root_fd, parts[:-1], root_stat.st_dev, create=True
                            )
                            try:
                                _write_staged_file(tf, member, expected, parent_fd)
                            finally:
                                os.close(parent_fd)
                        index += 1
                    if index != len(manifest["members"]):
                        raise RestoreStageError(
                            f"archive entry count changed during staging: {index} != {len(manifest['members'])}"
                        )
        finally:
            try:
                os.lseek(archive_fd, original_offset, os.SEEK_SET)
            except OSError as exc:
                raise RestoreStageError(f"cannot restore archive descriptor offset: {exc}") from exc

        try:
            final_manifest = inspect_archive_fd(archive_fd, allowed_roots)
        except (ArchiveValidationError, OSError) as exc:
            raise RestoreStageError(f"archive changed or failed validation during staging: {exc}") from exc
        if final_manifest["manifest_sha256"] != expected_manifest_sha256:
            raise RestoreStageError("archive changed while staging; private stage retained")

        file_count, total_bytes = _verify_stage_directory(
            root_fd, expected_tree, device=root_stat.st_dev
        )
        root_after = os.fstat(root_fd)
        parent_after = os.fstat(staging_parent_fd)
        try:
            stage_entry = os.stat(stage_name, dir_fd=staging_parent_fd, follow_symlinks=False)
        except OSError as exc:
            raise RestoreStageError(f"cannot revalidate staged directory entry: {exc}") from exc
        if (
            not stat.S_ISDIR(stage_entry.st_mode)
            or stage_entry.st_dev != root_stat.st_dev
            or stage_entry.st_ino != root_stat.st_ino
            or root_after.st_dev != root_stat.st_dev
            or root_after.st_ino != root_stat.st_ino
            or root_after.st_uid != os.geteuid()
            or root_after.st_nlink < 2
            or stat.S_IMODE(root_after.st_mode) != 0o700
            or parent_after.st_dev != parent_before.st_dev
            or parent_after.st_ino != parent_before.st_ino
            or parent_after.st_uid != parent_before.st_uid
            or parent_after.st_gid != parent_before.st_gid
            or stat.S_IMODE(parent_after.st_mode) != 0o700
        ):
            raise RestoreStageError("staging directory identity changed during extraction")
        os.fsync(root_fd)
        os.fsync(staging_parent_fd)
        return {
            "operation_id": operation_id,
            "staging_name": stage_name,
            "manifest_sha256": expected_manifest_sha256,
            "root": {
                "device": root_after.st_dev,
                "inode": root_after.st_ino,
                "mode": stat.S_IMODE(root_after.st_mode),
                "uid": root_after.st_uid,
                "gid": root_after.st_gid,
            },
            "files": file_count,
            "total_bytes": total_bytes,
            "verified": True,
        }
    except RestoreStageError:
        raise
    except (OSError, tarfile.TarError, EOFError, zlib.error) as exc:
        suffix = " (private stage retained)" if created else ""
        raise RestoreStageError(f"restore staging failed for {stage_name}{suffix}: {exc}") from exc
    finally:
        if root_fd is not None:
            os.close(root_fd)
