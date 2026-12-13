#!/usr/bin/env python3
"""Validate server-deployment backup archives before privileged extraction."""
from __future__ import annotations

import os
import stat
import sys
import tarfile
import zlib
from pathlib import Path


# Resource ceilings protect privileged validation from archive bombs and
# pathological metadata. Keep these limits aligned with supported backup sizes.
MAX_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_COUNT = 20_000
MAX_TOTAL_FILE_BYTES = 4 * 1024 * 1024 * 1024
MAX_SINGLE_FILE_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_PATH_BYTES = 4096


def _operator_text(english: str, russian: str, **values: object) -> str:
    template = russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english
    return template.format(**values)


class ArchiveValidationError(ValueError):
    pass


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _check_destination_components(filesystem_root: Path, parts: tuple[str, ...]) -> None:
    """Reject symlinked destination components without following them."""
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


def validate_archive(archive: str, allowed_roots: list[str], filesystem_root: str = "/") -> None:
    roots = [os.path.abspath(root).lstrip("/") for root in allowed_roots]
    roots = [root.rstrip("/") for root in roots if root.rstrip("/")]
    if not roots:
        raise ArchiveValidationError(_operator_text("No allowed restore paths were configured.", "Не настроены разрешённые пути восстановления."))

    archive_path = Path(archive)
    archive_fd: int | None = None
    archive_file = None
    try:
        archive_fd = os.open(
            archive_path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
        )
        archive_file = os.fdopen(archive_fd, "rb")
        archive_fd = None  # Ownership transferred to the file object.
        archive_stat = os.fstat(archive_file.fileno())
    except OSError as exc:
        if archive_file is not None:
            archive_file.close()
        elif archive_fd is not None:
            os.close(archive_fd)
        raise ArchiveValidationError(_operator_text(
            "Cannot safely open backup archive: {error}",
            "Не удалось безопасно открыть архив резервной копии: {error}",
            error=exc,
        )) from exc
    if not stat.S_ISREG(archive_stat.st_mode):
        archive_file.close()
        raise ArchiveValidationError(_operator_text(
            "Backup archive must be a regular, non-symlink file.",
            "Архив резервной копии должен быть обычным файлом, не являющимся symlink.",
        ))
    archive_size = archive_stat.st_size
    if archive_size > MAX_ARCHIVE_BYTES:
        archive_file.close()
        raise ArchiveValidationError(_operator_text(
            "Backup archive exceeds the compressed size limit ({size} > {limit} bytes).",
            "Архив превышает ограничение сжатого размера ({size} > {limit} байт).",
            size=archive_size, limit=MAX_ARCHIVE_BYTES,
        ))

    try:
        tf = tarfile.open(fileobj=archive_file, mode="r:gz")
    except (OSError, tarfile.TarError, EOFError, zlib.error) as exc:
        archive_file.close()
        raise ArchiveValidationError(_operator_text("Cannot read backup archive: {error}", "Не удалось прочитать архив резервной копии: {error}", error=exc)) from exc

    with archive_file, tf:
        members: list[tarfile.TarInfo] = []
        total_file_bytes = 0
        for member in tf:
            if len(members) >= MAX_MEMBER_COUNT:
                raise ArchiveValidationError(_operator_text(
                    "Backup archive exceeds the member count limit ({limit}).",
                    "Архив превышает ограничение количества записей ({limit}).",
                    limit=MAX_MEMBER_COUNT,
                ))
            path_bytes = len(member.name.encode("utf-8", errors="surrogatepass"))
            if path_bytes > MAX_MEMBER_PATH_BYTES:
                raise ArchiveValidationError(_operator_text(
                    "Archive member path exceeds the length limit ({size} > {limit} bytes).",
                    "Путь записи архива превышает ограничение длины ({size} > {limit} байт).",
                    size=path_bytes, limit=MAX_MEMBER_PATH_BYTES,
                ))
            if member.isfile():
                if member.size > MAX_SINGLE_FILE_BYTES:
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
            members.append(member)

        if not members:
            raise ArchiveValidationError(_operator_text("Backup archive is empty.", "Архив резервной копии пуст."))

        names: set[str] = set()
        member_types: dict[str, str] = {}
        normalized: list[tuple[tarfile.TarInfo, str]] = []

        for member in members:
            name = member.name
            if not name or name.startswith("/") or "\x00" in name:
                raise ArchiveValidationError(_operator_text("Unsafe absolute or empty archive path: {name}", "Недопустимый абсолютный или пустой путь в архиве: {name}", name=repr(name)))

            parts = name.split("/")
            if any(part in ("", ".", "..") for part in parts):
                if not (member.isdir() and parts[-1] == "" and all(p not in ("", ".", "..") for p in parts[:-1])):
                    raise ArchiveValidationError(_operator_text("Unsafe archive path: {name}", "Недопустимый путь в архиве: {name}", name=repr(name)))
                name = name.rstrip("/")

            if not name or name in names:
                raise ArchiveValidationError(_operator_text("Duplicate or invalid archive path: {name}", "Повторяющийся или некорректный путь в архиве: {name}", name=repr(name)))
            names.add(name)

            if not any(_inside(name, root) for root in roots):
                raise ArchiveValidationError(_operator_text("Path is outside configured backup roots: {name}", "Путь находится вне настроенных каталогов резервной копии: {name}", name=name))

            if member.issym():
                raise ArchiveValidationError(_operator_text(
                    "Symbolic links are not allowed in backup archives: {name}",
                    "Символические ссылки запрещены в архивах резервных копий: {name}",
                    name=name,
                ))
            if member.islnk():
                raise ArchiveValidationError(_operator_text("Hard links are not allowed in backups: {name}", "Жёсткие ссылки запрещены в архивах резервных копий: {name}", name=name))
            if not (member.isfile() or member.isdir()):
                raise ArchiveValidationError(_operator_text("Unsupported archive entry type: {name}", "Неподдерживаемый тип записи архива: {name}", name=name))

            if member.mode & 0o7000:
                raise ArchiveValidationError(_operator_text("Special permission bits are not allowed in backups: {name}", "Специальные биты прав доступа запрещены в резервных копиях: {name}", name=name))

            member_types[name] = "dir" if member.isdir() else "file"
            normalized.append((member, name))

        # A regular file cannot also be an ancestor of another archive member.
        for _, name in normalized:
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
        for _, name in normalized:
            _check_destination_components(root, tuple(name.split("/")))


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(_operator_text("Usage: backup_archive.py ARCHIVE ALLOWED_ROOT [ALLOWED_ROOT ...]", "Использование: backup_archive.py АРХИВ РАЗРЕШЁННЫЙ_КАТАЛОГ [ДОПОЛНИТЕЛЬНЫЕ_КАТАЛОГИ]"), file=sys.stderr)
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
