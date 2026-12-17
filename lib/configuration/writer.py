"""Atomic, serialized writer for canonical settings.json."""
from __future__ import annotations

import fcntl
import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any

from .schema import ConfigurationError, validate_settings


def save_settings(path: str | os.PathLike[str], document: Any) -> dict[str, Any]:
    """Validate and atomically replace settings.json with owner-only permissions."""
    normalized = validate_settings(document)
    target = Path(path)
    if not target.name or target.name in {".", ".."}:
        raise ConfigurationError("settings target must have a filename")

    parent_input = Path(os.path.abspath(target.parent))
    try:
        parent_real = parent_input.resolve(strict=True)
    except OSError as exc:
        raise ConfigurationError(f"settings parent directory does not exist: {exc}") from exc
    if parent_real != parent_input:
        raise ConfigurationError("settings parent path must not contain symlink components")

    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(parent_real, flags)
    except OSError as exc:
        raise ConfigurationError(f"cannot safely open settings directory: {exc}") from exc

    directory_stat = os.fstat(dir_fd)
    if not stat.S_ISDIR(directory_stat.st_mode) or directory_stat.st_uid != os.geteuid():
        os.close(dir_fd)
        raise ConfigurationError("settings directory must be owned by the effective user")
    if stat.S_IMODE(directory_stat.st_mode) & 0o022:
        os.close(dir_fd)
        raise ConfigurationError("settings directory must not be group/world writable")

    lock_name = f".{target.name}.lock"
    temp_name = ""
    lock_fd = -1
    try:
        lock_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        lock_fd = os.open(lock_name, lock_flags, 0o600, dir_fd=dir_fd)
        lock_stat = os.fstat(lock_fd)
        if not stat.S_ISREG(lock_stat.st_mode) or lock_stat.st_uid != os.geteuid() or lock_stat.st_nlink != 1:
            raise ConfigurationError("settings lock must be a regular file owned by the effective user")
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        try:
            current = os.stat(target.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            current = None
        if current is not None:
            if stat.S_ISLNK(current.st_mode) or not stat.S_ISREG(current.st_mode):
                raise ConfigurationError("existing settings target must be a regular, non-symlink file")
            if current.st_uid != os.geteuid() or stat.S_IMODE(current.st_mode) & 0o077:
                raise ConfigurationError("existing settings target has unsafe ownership or permissions")

        payload = (json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        temp_name = f".{target.name}.{secrets.token_hex(8)}.tmp"
        temp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        temp_fd = os.open(temp_name, temp_flags, 0o600, dir_fd=dir_fd)
        try:
            os.fchmod(temp_fd, 0o600)
            with os.fdopen(temp_fd, "wb", closefd=False) as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            os.close(temp_fd)

        os.replace(temp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        temp_name = ""
        os.fsync(dir_fd)
        return normalized
    except ConfigurationError:
        raise
    except OSError as exc:
        raise ConfigurationError(f"atomic settings write failed: {exc}") from exc
    finally:
        if temp_name:
            try:
                os.unlink(temp_name, dir_fd=dir_fd)
            except OSError:
                pass
        if lock_fd >= 0:
            os.close(lock_fd)
        os.close(dir_fd)
