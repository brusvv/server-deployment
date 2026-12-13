"""Secure reader for the canonical settings.json document."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from .schema import ConfigurationError, validate_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.json"
MAX_CONFIG_BYTES = 1024 * 1024


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConfigurationError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ConfigurationError(f"non-standard JSON constant is not allowed: {value}")


def _read_secure_file(path: Path) -> bytes:
    parent = Path(os.path.abspath(path.parent))
    try:
        parent_real = parent.resolve(strict=True)
    except OSError as exc:
        raise ConfigurationError(f"settings parent directory is unavailable: {exc}") from exc
    if parent_real != parent:
        raise ConfigurationError("settings parent path must not contain symlink components")
    if not path.name or path.name in {".", ".."}:
        raise ConfigurationError("settings path must include a filename")

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        dir_fd = os.open(parent_real, dir_flags)
    except OSError as exc:
        raise ConfigurationError(f"cannot safely open settings directory: {exc}") from exc

    try:
        directory = os.fstat(dir_fd)
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid():
            raise ConfigurationError("settings directory must be owned by the effective user")
        if stat.S_IMODE(directory.st_mode) & 0o022:
            raise ConfigurationError("settings directory must not be group/world writable")

        try:
            before = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError as exc:
            raise ConfigurationError(f"cannot stat settings file: {exc}") from exc
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
            raise ConfigurationError("settings path must be a regular, non-symlink file")
        if before.st_uid != os.geteuid():
            raise ConfigurationError("settings file must be owned by the effective user")
        if stat.S_IMODE(before.st_mode) & 0o077:
            raise ConfigurationError("settings file permissions must not grant group/other access")
        if before.st_size > MAX_CONFIG_BYTES:
            raise ConfigurationError("settings file exceeds the 1 MiB size limit")

        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path.name, flags, dir_fd=dir_fd)
        except OSError as exc:
            raise ConfigurationError(f"cannot safely open settings file: {exc}") from exc
        try:
            after = os.fstat(fd)
            if not stat.S_ISREG(after.st_mode) or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
                raise ConfigurationError("settings file changed while it was being opened")
            if after.st_uid != os.geteuid() or stat.S_IMODE(after.st_mode) & 0o077:
                raise ConfigurationError("settings file ownership or permissions changed during open")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                payload = handle.read(MAX_CONFIG_BYTES + 1)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)

    if len(payload) > MAX_CONFIG_BYTES:
        raise ConfigurationError("settings file exceeds the 1 MiB size limit")
    return payload

def load_settings(path: str | os.PathLike[str] = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load, strictly parse and validate the canonical settings document."""
    config_path = Path(path)
    payload = _read_secure_file(config_path)
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigurationError("settings file must be UTF-8") from exc
    try:
        document = json.loads(
            text,
            object_pairs_hook=_object_without_duplicates,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc
    return validate_settings(document)
