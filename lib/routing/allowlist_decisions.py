"""Private, durable operator decisions for the Server Guard ALLOW list."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import stat
from datetime import datetime, timezone
from typing import Iterable

import durable_fs


class AllowlistDecisionError(ValueError):
    """The local ALLOW decision state is unsafe, stale or malformed."""


def _check_path(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise AllowlistDecisionError(f"symlink in ALLOW decision path: {component}")


def _normalize_set(values: Iterable[str], base_domains: Iterable[str]) -> list[str]:
    base = list(base_domains)
    if any(not isinstance(item, str) or not item for item in base):
        raise AllowlistDecisionError("base ALLOW domains must be non-empty strings")
    if len(base) != len(set(base)):
        raise AllowlistDecisionError("base ALLOW domains contain duplicates")
    supplied = list(values)
    if any(not isinstance(item, str) for item in supplied):
        raise AllowlistDecisionError("removed_domains must contain strings only")
    if len(supplied) != len(set(supplied)):
        raise AllowlistDecisionError("removed_domains contains duplicates")
    unknown = sorted(set(supplied) - set(base))
    if unknown:
        raise AllowlistDecisionError("decision state references domains absent from the source: " + ", ".join(unknown))
    if base and len(supplied) == len(base):
        raise AllowlistDecisionError("at least one ALLOW domain must remain active")
    return sorted(supplied)


def _read(path: Path, manifest_sha256: str, base_domains: Iterable[str]) -> list[str]:
    _check_path(path)
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AllowlistDecisionError(f"cannot open ALLOW decision state without following links: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise AllowlistDecisionError("ALLOW decision state must be a regular file")
        if info.st_uid != os.geteuid():
            raise AllowlistDecisionError("ALLOW decision state has an unexpected owner")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise AllowlistDecisionError("ALLOW decision state must have mode 0600")
        if info.st_size <= 0 or info.st_size > 64 * 1024:
            raise AllowlistDecisionError("ALLOW decision state is empty or exceeds 64 KiB")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            raw = stream.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise AllowlistDecisionError("ALLOW decision state exceeds 64 KiB")
        document = json.loads(raw.decode("utf-8"))
    except AllowlistDecisionError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AllowlistDecisionError(f"cannot read ALLOW decision state: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    required = {"schema_version", "manifest_sha256", "removed_domains", "updated_at"}
    if not isinstance(document, dict) or set(document) != required:
        raise AllowlistDecisionError("ALLOW decision state has unknown or missing fields")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise AllowlistDecisionError("unsupported ALLOW decision state schema_version")
    if document["manifest_sha256"] != manifest_sha256:
        raise AllowlistDecisionError(
            "ALLOW source manifest changed since operator decisions were saved; review/reset local decisions before using Server Guard"
        )
    if not isinstance(document["updated_at"], str):
        raise AllowlistDecisionError("ALLOW decision updated_at must be a timestamp")
    try:
        parsed = datetime.fromisoformat(document["updated_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise AllowlistDecisionError("ALLOW decision updated_at is invalid") from exc
    if parsed.tzinfo is None:
        raise AllowlistDecisionError("ALLOW decision updated_at must include a timezone")
    return _normalize_set(document["removed_domains"], base_domains)


def load_removed_domains(path: str | Path, manifest_sha256: str, base_domains: Iterable[str]) -> tuple[str, ...]:
    """Read operator exclusions without creating or changing state."""
    return tuple(_read(Path(path), manifest_sha256, base_domains))


def save_removed_domains(
    path: str | Path, manifest_sha256: str, base_domains: Iterable[str],
    removed_domains: Iterable[str],
) -> tuple[str, ...]:
    """Atomically save an exact operator-reviewed exclusion set under an exclusive lock."""
    target = Path(path)
    _check_path(target)
    base = list(base_domains)
    removed = _normalize_set(removed_domains, base)
    if not isinstance(manifest_sha256, str) or len(manifest_sha256) != 64:
        raise AllowlistDecisionError("manifest_sha256 must be a SHA-256 hex digest")
    if any(ch not in "0123456789abcdef" for ch in manifest_sha256):
        raise AllowlistDecisionError("manifest_sha256 must be lowercase hexadecimal")
    durable_fs.ensure_directory(target.parent.parent, 0o700)
    state_root_info = target.parent.parent.stat()
    if (
        not stat.S_ISDIR(state_root_info.st_mode)
        or stat.S_IMODE(state_root_info.st_mode) & 0o077
        or state_root_info.st_uid != os.geteuid()
    ):
        raise AllowlistDecisionError("ALLOW state root must be owned by the current user and private (0700)")
    durable_fs.ensure_directory(target.parent, 0o700)
    directory_info = target.parent.stat()
    if (
        not stat.S_ISDIR(directory_info.st_mode)
        or stat.S_IMODE(directory_info.st_mode) & 0o077
        or directory_info.st_uid != os.geteuid()
    ):
        raise AllowlistDecisionError("ALLOW decision directory must be owned by the current user and private (0700)")
    lock_path = target.with_name(target.name + ".lock")
    _check_path(lock_path)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise AllowlistDecisionError(f"cannot open ALLOW decision lock: {exc}") from exc
    try:
        lock_info = os.fstat(descriptor)
        if not stat.S_ISREG(lock_info.st_mode) or stat.S_IMODE(lock_info.st_mode) != 0o600:
            raise AllowlistDecisionError("ALLOW decision lock must be a regular 0600 file")
        if lock_info.st_uid != os.geteuid():
            raise AllowlistDecisionError("ALLOW decision lock has an unexpected owner")
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        _read(target, manifest_sha256, base)
        document = {
            "schema_version": 1,
            "manifest_sha256": manifest_sha256,
            "removed_domains": removed,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        payload = (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        durable_fs.replace_bytes(target, payload, mode=0o600)
    except OSError as exc:
        raise AllowlistDecisionError(f"cannot persist ALLOW decisions (publication may already be visible; run --allowlist-status before retrying): {exc}") from exc
    finally:
        os.close(descriptor)
    return tuple(removed)
