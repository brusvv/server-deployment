#!/usr/bin/env python3
"""Fail-closed, atomic pinning of the backup/restore helper self-update URL."""
from __future__ import annotations

import os
import secrets
import stat
import sys

PINNED_COMMIT = "68cb909eb74da1c98f0a74578ea48724441a58b2"
OLD_URL = (
    'SCRIPT_REPO_URL="https://raw.githubusercontent.com/'
    'distillium/remnawave-backup-restore/main/backup-restore.sh"'
)
PINNED_URL = (
    'SCRIPT_REPO_URL="https://raw.githubusercontent.com/'
    'distillium/remnawave-backup-restore/'
    + PINNED_COMMIT
    + '/backup-restore.sh"'
)
MAX_FILE_BYTES = 1024 * 1024


class SourcePinError(RuntimeError):
    """The downloaded helper cannot be safely pinned."""


def _signature(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
        info.st_uid, info.st_gid, info.st_size, info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _check_file(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode):
        raise SourcePinError("backup/restore helper must be a regular file")
    if info.st_nlink != 1:
        raise SourcePinError("backup/restore helper must have exactly one hard link")
    if info.st_uid != os.geteuid():
        raise SourcePinError("backup/restore helper must be owned by the effective user")
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise SourcePinError("backup/restore helper must not be group/world writable")
    if info.st_size < 0 or info.st_size > MAX_FILE_BYTES:
        raise SourcePinError("backup/restore helper exceeds the size limit")


def _open_parent(path: str) -> tuple[int, str]:
    if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
        raise SourcePinError("helper path must be an absolute path")
    components = path.split("/")
    if (
        len(components) < 3
        or components[0] != ""
        or components[-1] in {"", ".", ".."}
        or any(part in {"", ".", ".."} for part in components[1:-1])
    ):
        raise SourcePinError("helper path contains an empty or traversal component")

    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    directory_fd = os.open("/", flags)
    try:
        for component in components[1:-1]:
            next_fd = os.open(component, flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        info = os.fstat(directory_fd)
        if not stat.S_ISDIR(info.st_mode):
            raise SourcePinError("helper parent must be a directory")
        if info.st_uid != os.geteuid():
            raise SourcePinError("helper parent must be owned by the effective user")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise SourcePinError("helper parent must not be group/world writable")
        return directory_fd, components[-1]
    except Exception:
        os.close(directory_fd)
        raise


def _read_bounded(fd: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(65536, MAX_FILE_BYTES - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_FILE_BYTES:
            raise SourcePinError("backup/restore helper exceeds the size limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise SourcePinError("short write while preparing pinned helper")
        view = view[written:]


def pin_helper(path: str) -> None:
    directory_fd, name = _open_parent(path)
    source_fd = -1
    temporary_fd = -1
    temporary_name: str | None = None
    try:
        named_before = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        _check_file(named_before)
        source_flags = (
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        source_fd = os.open(name, source_flags, dir_fd=directory_fd)
        opened_before = os.fstat(source_fd)
        _check_file(opened_before)
        if _signature(named_before) != _signature(opened_before):
            raise SourcePinError("helper directory entry changed while opening")

        original = _read_bounded(source_fd)
        opened_after = os.fstat(source_fd)
        named_after = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (
            _signature(opened_before) != _signature(opened_after)
            or _signature(opened_before) != _signature(named_after)
        ):
            raise SourcePinError("helper changed while being read")

        try:
            source_text = original.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise SourcePinError("backup/restore helper is not valid UTF-8") from exc
        count = source_text.count(OLD_URL)
        if count != 1:
            raise SourcePinError(
                f"expected exactly one backup/restore updater URL anchor, found {count}"
            )
        replacement = source_text.replace(OLD_URL, PINNED_URL, 1).encode("utf-8")

        temporary_name = (
            f".{name}.server-deployment-pin.{os.getpid()}.{secrets.token_hex(8)}"
        )
        write_flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        temporary_fd = os.open(
            temporary_name, write_flags, 0o600, dir_fd=directory_fd
        )
        if (opened_before.st_uid, opened_before.st_gid) != (
            os.geteuid(), os.getegid()
        ):
            os.fchown(temporary_fd, opened_before.st_uid, opened_before.st_gid)
        os.fchmod(temporary_fd, stat.S_IMODE(opened_before.st_mode))
        _write_all(temporary_fd, replacement)
        os.fsync(temporary_fd)
        temporary_info = os.fstat(temporary_fd)
        if (
            not stat.S_ISREG(temporary_info.st_mode)
            or temporary_info.st_nlink != 1
            or temporary_info.st_uid != opened_before.st_uid
            or temporary_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            or temporary_info.st_size != len(replacement)
        ):
            raise SourcePinError("temporary pinned helper failed its metadata checks")
        os.close(temporary_fd)
        temporary_fd = -1

        # Compare-and-swap the original name immediately before atomic replace.
        if (
            _signature(os.fstat(source_fd)) != _signature(opened_before)
            or _signature(
                os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            ) != _signature(opened_before)
        ):
            raise SourcePinError("helper changed before atomic replacement")
        os.replace(
            temporary_name, name,
            src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
        )
        temporary_name = None
        os.fsync(directory_fd)

        verify_fd = os.open(name, source_flags, dir_fd=directory_fd)
        try:
            _check_file(os.fstat(verify_fd))
            if _read_bounded(verify_fd) != replacement:
                raise SourcePinError("pinned helper read-back mismatch")
        finally:
            os.close(verify_fd)
    finally:
        if temporary_fd >= 0:
            os.close(temporary_fd)
        if temporary_name is not None:
            try:
                os.unlink(temporary_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
        if source_fd >= 0:
            os.close(source_fd)
        os.close(directory_fd)


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "Usage: backup-restore-source-pin.py <downloaded-helper-file>",
            file=sys.stderr,
        )
        return 2
    try:
        pin_helper(sys.argv[1])
    except (OSError, SourcePinError) as exc:
        print(
            f"Refusing to execute an unpinned backup/restore helper: {exc}",
            file=sys.stderr,
        )
        return 1
    print(
        "Pinned backup/restore helper self-updater to commit "
        f"{PINNED_COMMIT}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
