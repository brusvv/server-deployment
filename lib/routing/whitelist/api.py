#!/usr/bin/env python3
"""Discover and apply Client Whitelist templates with client-side compensation.

Panel PATCH is not a server-side transaction or compare-and-swap; see the F-05 contract for the remote GET/PATCH race and upstream requirement.

This module uses the unified Server Deployment API token and validates the
subscription-template consumer scope before making Panel requests. It never
uses eGamesAPI-owned credentials. It never creates/deletes Panel objects or
VPN users. Template discovery is read-only; apply is a sequence of
compensating PATCH/read-back operations, not a Panel transaction.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import errno
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any, Callable, Iterable
import uuid as uuidlib

_ROOT = Path(__file__).resolve().parents[3]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing.whitelist.dlc import (  # noqa: E402
    DEFAULT_OVERRIDE_FILE,
    DEFAULT_PROVIDER_FILE,
    DLCExpansionError,
    ExpandedClientList,
    load_generated_expansion,
)
from routing.whitelist.renderers import (  # noqa: E402
    RendererError,
    render_clash_template,
    render_mihomo_template,
    render_singbox_template,
    render_stash_template,
    render_xray_template,
)

def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


FORMATS = ("xray", "singbox", "mihomo", "stash", "clash")
TEMPLATE_TYPES = {
    "xray": "XRAY_JSON",
    "singbox": "SINGBOX",
    "mihomo": "MIHOMO",
    "stash": "STASH",
    "clash": "CLASH",
}
TEMPLATE_FIELDS = {
    "xray": "templateJson",
    "singbox": "templateJson",
    "mihomo": "encodedTemplateYaml",
    "stash": "encodedTemplateYaml",
    "clash": "encodedTemplateYaml",
}
TEMPLATE_LIST_PATH = "/api/subscription-templates"
HOST_LIST_PATH = "/api/hosts"
DEFAULT_HOST_INSPECTOR_STATE_FILE = remnawave_api.DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE
DEFAULT_STATE_DIR = remnawave_api.DEFAULT_STATE_DIR
DEFAULT_SELECTORS_FILE = DEFAULT_STATE_DIR / "routing" / "template-selectors.json"
DEFAULT_SIDECAR_FILE = DEFAULT_STATE_DIR / "routing" / "client-whitelist-sidecar.json"
DEFAULT_BACKUP_DIR = DEFAULT_STATE_DIR / "routing" / "backups"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class WhitelistAPIError(RuntimeError):
    """Subscription Template discovery or apply failed."""


class WhitelistApplyCancelled(WhitelistAPIError):
    """The operator did not explicitly approve the live apply."""


def _normalize_formats(formats: Iterable[str] | None = None) -> tuple[str, ...]:
    """Validate a requested subset while preserving the canonical format order."""
    if formats is None:
        return FORMATS
    requested = tuple(formats)
    if not requested or any(not isinstance(item, str) or item not in FORMATS for item in requested):
        raise WhitelistAPIError("formats must be a non-empty subset of the five supported client formats")
    if len(set(requested)) != len(requested):
        raise WhitelistAPIError("formats contains duplicate client formats")
    return tuple(fmt for fmt in FORMATS if fmt in set(requested))


@dataclass(frozen=True, slots=True)
class DiscoveredTemplate:
    format: str
    uuid: str
    name: str
    template_type: str


@dataclass(frozen=True, slots=True)
class TemplateOperation:
    target: DiscoveredTemplate
    field: str
    before_payload: dict[str, Any]
    after_payload: dict[str, Any]
    before_sha256: str
    after_sha256: str

    @property
    def changed(self) -> bool:
        return self.before_payload != self.after_payload


@dataclass(frozen=True, slots=True)
class WhitelistPlan:
    operations: tuple[TemplateOperation, ...]
    previous_sidecar: dict[str, Any]
    next_sidecar: dict[str, Any]

    @property
    def changed(self) -> tuple[TemplateOperation, ...]:
        return tuple(operation for operation in self.operations if operation.changed)

    def summary(self) -> dict[str, Any]:
        templates = [
            {
                "format": item.target.format,
                "template_type": item.target.template_type,
                "name": item.target.name,
                "uuid": item.target.uuid,
                "changed": item.changed,
                "before_sha256": item.before_sha256,
                "after_sha256": item.after_sha256,
            }
            for item in self.operations
        ]
        plan_sha256 = _sha256({
            "templates": [
                {
                    "format": item.target.format,
                    "uuid": item.target.uuid,
                    "before_sha256": item.before_sha256,
                    "after_sha256": item.after_sha256,
                }
                for item in self.operations
            ],
            "previous_sidecar": self.previous_sidecar,
            "next_sidecar": self.next_sidecar,
        })
        return {
            "templates": templates,
            "changed_templates": len(self.changed),
            "total_templates": len(self.operations),
            "plan_sha256": plan_sha256,
        }


def _json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise WhitelistAPIError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise WhitelistAPIError(f"value is not JSON serializable: {exc}") from exc


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _raw_sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _private_json_bytes(data: dict[str, Any]) -> bytes:
    """Return the exact UTF-8 bytes emitted by the private JSON writer."""
    try:
        return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WhitelistAPIError(f"value is not JSON serializable: {exc}") from exc


def _renameat2_at(directory_fd: int, source_name: str, destination_name: str, flags: int) -> None:
    """Descriptor-relative Linux rename primitive for a pinned private directory."""
    if (
        not isinstance(source_name, str) or not source_name or source_name in {".", ".."}
        or "/" in source_name or "\\" in source_name
        or not isinstance(destination_name, str) or not destination_name
        or destination_name in {".", ".."} or "/" in destination_name or "\\" in destination_name
    ):
        raise WhitelistAPIError("descriptor-relative rename requires plain directory-entry names")
    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, "renameat2", None)
    if function is None:
        raise WhitelistAPIError("filesystem does not expose renameat2; refusing non-CAS sidecar publication")
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    result = function(
        directory_fd, os.fsencode(source_name),
        directory_fd, os.fsencode(destination_name), flags,
    )
    if result != 0:
        error_number = ctypes.get_errno()
        if flags == 1 and error_number == errno.EEXIST:
            raise FileExistsError(error_number, os.strerror(error_number), destination_name)
        raise OSError(error_number, os.strerror(error_number), source_name, destination_name)


def _read_private_bytes_at(parent_fd: int, name: str, label: str) -> bytes:
    descriptor = os.open(
        name,
        os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        dir_fd=parent_fd,
    )
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise WhitelistAPIError(f"{label} is not a private regular file")
        result = bytearray()
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            result.extend(chunk)
        return bytes(result)
    finally:
        os.close(descriptor)


def _read_sidecar_raw(path: str | Path) -> tuple[bool, bytes | None]:
    target = Path(path)
    _reject_symlink_components(target)
    if not target.exists():
        return False, None
    _require_private_file(target, "sing-box ownership sidecar")
    try:
        return True, target.read_bytes()
    except OSError as exc:
        raise WhitelistAPIError(f"cannot read raw sing-box sidecar bytes {target}: {exc}") from exc


def _read_sidecar_snapshot(path: str | Path) -> dict[str, Any]:
    """Return raw and semantic identity from one opened file descriptor.

    The opened object and pathname are checked before returning. These checks
    detect replacement and in-place mutation during acquisition; they do not
    provide a kernel CAS against writes after the final check.
    """
    target = Path(path)
    _reject_symlink_components(target)

    def private_parent_identity() -> tuple[int, int]:
        try:
            parent = target.parent.stat(follow_symlinks=False)
        except OSError as exc:
            raise WhitelistAPIError(f"cannot inspect Sidecar parent: {exc}") from exc
        if (
            not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.geteuid()
            or stat.S_IMODE(parent.st_mode) & 0o077
        ):
            raise WhitelistAPIError(
                "Sidecar parent must be an operator-owned private directory"
            )
        return parent.st_dev, parent.st_ino

    parent_identity = private_parent_identity()
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except FileNotFoundError:
        _reject_symlink_components(target)
        if private_parent_identity() != parent_identity:
            raise WhitelistAPIError("Sidecar parent changed during absent snapshot")
        try:
            target.lstat()
        except FileNotFoundError:
            empty = {"schema_version": 1, "templates": {}}
            return {"exists": False, "raw_bytes": None, "raw_sha256": None, "payload": empty, "semantic_sha256": _sha256(empty), "identity": None}
        except OSError as exc:
            raise WhitelistAPIError(f"cannot verify absent Sidecar path: {exc}") from exc
        raise WhitelistAPIError("Sidecar appeared during absent snapshot")
    except OSError as exc:
        raise WhitelistAPIError(f"cannot open Sidecar snapshot: {exc}") from exc
    try:
        if private_parent_identity() != parent_identity:
            raise WhitelistAPIError("Sidecar parent changed while opening snapshot")
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise WhitelistAPIError("Sidecar snapshot must be a regular file")
        if before.st_uid != os.geteuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != 0o600:
            raise WhitelistAPIError("Sidecar snapshot violates owner/mode/hardlink policy")
        if private_parent_identity() != parent_identity:
            raise WhitelistAPIError("Sidecar parent changed during snapshot read")
        chunks = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        raw = b"".join(chunks)
        after = os.fstat(fd)
        fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, field) != getattr(after, field) for field in fields):
            raise WhitelistAPIError("Sidecar inode changed while being read")
        if len(raw) != after.st_size:
            raise WhitelistAPIError("Sidecar byte count differs from opened file size")
        try:
            path_fd = os.open(target, flags)
        except OSError as exc:
            raise WhitelistAPIError("Sidecar pathname changed during snapshot read") from exc
        try:
            path_info = os.fstat(path_fd)
            if (path_info.st_dev, path_info.st_ino) != (after.st_dev, after.st_ino):
                raise WhitelistAPIError("Sidecar pathname now identifies a different file")
        finally:
            os.close(path_fd)
        try:
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_pairs)
        except (UnicodeError, json.JSONDecodeError, WhitelistAPIError) as exc:
            raise WhitelistAPIError("Sidecar snapshot is not valid unambiguous UTF-8 JSON") from exc
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "templates"}:
            raise WhitelistAPIError("Sidecar snapshot schema is invalid")
        if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
            raise WhitelistAPIError("Sidecar snapshot schema_version is unsupported")
        if not isinstance(payload["templates"], dict):
            raise WhitelistAPIError("Sidecar snapshot templates is not an object")
        for template_uuid, rules in payload["templates"].items():
            if not isinstance(template_uuid, str) or not _UUID_RE.fullmatch(template_uuid):
                raise WhitelistAPIError("Sidecar snapshot contains an invalid UUID")
            if str(uuidlib.UUID(template_uuid)) != template_uuid.lower():
                raise WhitelistAPIError("Sidecar snapshot UUID is not canonical")
            if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
                raise WhitelistAPIError("Sidecar snapshot contains invalid managed rules")
        final_info = os.fstat(fd)
        if any(getattr(after, field) != getattr(final_info, field) for field in fields):
            raise WhitelistAPIError("Sidecar inode changed during snapshot validation")
        if private_parent_identity() != parent_identity:
            raise WhitelistAPIError("Sidecar parent changed during snapshot validation")
        try:
            final_path_fd = os.open(target, flags)
        except OSError as exc:
            raise WhitelistAPIError("Sidecar pathname changed during snapshot validation") from exc
        try:
            final_path_info = os.fstat(final_path_fd)
            if (final_path_info.st_dev, final_path_info.st_ino) != (after.st_dev, after.st_ino):
                raise WhitelistAPIError("Sidecar pathname no longer identifies the snapshot inode")
        finally:
            os.close(final_path_fd)
        return {"exists": True, "raw_bytes": raw, "raw_sha256": _raw_sha256(raw), "payload": payload, "semantic_sha256": _sha256(payload), "identity": (after.st_dev, after.st_ino)}
    finally:
        os.close(fd)

def _atomic_private_bytes(
    path: str | Path,
    raw_bytes: bytes,
    *,
    expected_current_exists: bool,
    expected_current_sha256: str | None,
) -> str:
    """Publish exact bytes with an atomic filesystem compare/exchange precondition.

    All reads, temporary files, renames, and cleanup are relative to one pinned
    private parent directory. Existing targets are exchanged with a fsynced
    temp inode and the captured previous inode is verified before disposal.
    Absent targets use RENAME_NOREPLACE.
    """
    target = Path(path).expanduser().absolute()
    if not isinstance(raw_bytes, bytes):
        raise WhitelistAPIError("private byte publication requires bytes")
    if type(expected_current_exists) is not bool:
        raise WhitelistAPIError("expected sidecar existence must be a boolean")
    if expected_current_exists:
        if not isinstance(expected_current_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_current_sha256):
            raise WhitelistAPIError("expected existing sidecar requires a raw SHA-256")
    elif expected_current_sha256 is not None:
        raise WhitelistAPIError("absent sidecar precondition must not include a raw SHA-256")

    _reject_symlink_components(target)
    parent = target.parent
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise WhitelistAPIError(f"cannot prepare private sidecar directory {parent}: {exc}") from exc

    parent_fd, parent_identity = _open_private_directory_fd(parent)
    temporary_name = f".{target.name}.{uuidlib.uuid4().hex}.tmp"
    descriptor: int | None = None
    temporary_created = False
    preserve_temporary = False
    try:
        _assert_private_directory_identity(parent, parent_fd, parent_identity)
        before = _private_state_target_identity(parent_fd, target.name)
        if expected_current_exists:
            if before is None:
                raise WhitelistAPIError("sing-box sidecar disappeared before publication")
            current_raw = _read_private_bytes_at(parent_fd, target.name, "sing-box sidecar publication target")
            if _raw_sha256(current_raw) != expected_current_sha256:
                raise WhitelistAPIError("sing-box sidecar changed concurrently before publication")
        elif before is not None:
            raise WhitelistAPIError("sing-box sidecar was created concurrently before publication")

        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=parent_fd,
        )
        temporary_created = True
        os.fchmod(descriptor, 0o600)
        offset = 0
        while offset < len(raw_bytes):
            written = os.write(descriptor, raw_bytes[offset:])
            if written <= 0:
                raise OSError("short write while publishing private sidecar bytes")
            offset += written
        os.fsync(descriptor)
        candidate_info = os.fstat(descriptor)
        os.close(descriptor)
        descriptor = None

        _assert_private_directory_identity(parent, parent_fd, parent_identity)
        if _private_state_target_identity(parent_fd, target.name) != before:
            raise WhitelistAPIError("sing-box sidecar changed concurrently before atomic publication")

        if expected_current_exists:
            # The exchange may complete before a fault hook raises or the
            # process is killed. Preserve the temp name until its inode proves
            # whether it contains the candidate or the captured before-image.
            preserve_temporary = True
            try:
                _renameat2_at(parent_fd, temporary_name, target.name, 2)  # RENAME_EXCHANGE
            except Exception:
                try:
                    staged_info = os.stat(temporary_name, dir_fd=parent_fd, follow_symlinks=False)
                    if (staged_info.st_dev, staged_info.st_ino) == (
                        candidate_info.st_dev, candidate_info.st_ino
                    ):
                        preserve_temporary = False
                except OSError:
                    pass
                raise
            captured = _read_private_bytes_at(parent_fd, temporary_name, "captured prior sing-box sidecar")
            if _raw_sha256(captured) != expected_current_sha256:
                current_info = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
                if (current_info.st_dev, current_info.st_ino) == (
                    candidate_info.st_dev, candidate_info.st_ino
                ):
                    _renameat2_at(parent_fd, temporary_name, target.name, 2)
                    _fsync_directory_fd(parent_fd)
                    preserve_temporary = False
                raise WhitelistAPIError(
                    "sing-box sidecar changed concurrently at atomic publication; replacement was refused"
                )
            preserve_temporary = False
            os.unlink(temporary_name, dir_fd=parent_fd)
            temporary_created = False
        else:
            _renameat2_at(parent_fd, temporary_name, target.name, 1)  # RENAME_NOREPLACE
            temporary_created = False

        _fsync_directory_fd(parent_fd)
        _private_state_target_identity(parent_fd, target.name)
        published = _read_private_bytes_at(parent_fd, target.name, "published sing-box sidecar")
        digest = _raw_sha256(published)
        if published != raw_bytes:
            raise WhitelistAPIError("published sing-box sidecar raw-byte read-back mismatch")
        _assert_private_directory_identity(parent, parent_fd, parent_identity)
        return digest
    except Exception:
        if temporary_created and not preserve_temporary:
            try:
                info = os.stat(temporary_name, dir_fd=parent_fd, follow_symlinks=False)
                if (
                    stat.S_ISREG(info.st_mode)
                    and info.st_uid == os.geteuid()
                    and info.st_nlink == 1
                    and stat.S_IMODE(info.st_mode) == 0o600
                ):
                    os.unlink(temporary_name, dir_fd=parent_fd)
                    _fsync_directory_fd(parent_fd)
            except OSError:
                pass
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent_fd)


def _remove_private_file_expected(
    path: str | Path,
    *,
    expected_current_exists: bool,
    expected_current_sha256: str | None,
) -> None:
    """Remove a sidecar only after atomically capturing and verifying its inode.

    The containing directory stays pinned for the complete rename, verification,
    unlink, and fsync sequence. A captured file is retained as recovery evidence
    whenever its identity cannot be safely restored or discarded.
    """
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    if type(expected_current_exists) is not bool:
        raise WhitelistAPIError("expected sidecar existence must be a boolean")
    if expected_current_exists:
        if not isinstance(expected_current_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_current_sha256):
            raise WhitelistAPIError("sidecar removal requires an expected raw SHA-256")
    elif expected_current_sha256 is not None:
        raise WhitelistAPIError("absent sidecar precondition must not include a raw SHA-256")

    parent_fd, parent_identity = _open_private_directory_fd(target.parent)
    tombstone_name = f".{target.name}.remove.{uuidlib.uuid4().hex}"
    try:
        _assert_private_directory_identity(target.parent, parent_fd, parent_identity)
        before = _private_state_target_identity(parent_fd, target.name)
        if not expected_current_exists:
            if before is not None:
                raise WhitelistAPIError("sidecar was created concurrently before removal")
            return
        if before is None:
            raise WhitelistAPIError("sidecar disappeared before removal")
        current_raw = _read_private_bytes_at(parent_fd, target.name, "sing-box sidecar removal target")
        if _raw_sha256(current_raw) != expected_current_sha256:
            raise WhitelistAPIError("sidecar changed concurrently before removal")
        _assert_private_directory_identity(target.parent, parent_fd, parent_identity)
        if _private_state_target_identity(parent_fd, target.name) != before:
            raise WhitelistAPIError("sidecar changed concurrently before removal publication")

        _renameat2_at(parent_fd, target.name, tombstone_name, 1)  # RENAME_NOREPLACE
        _fsync_directory_fd(parent_fd)
        captured = _read_private_bytes_at(parent_fd, tombstone_name, "captured sing-box sidecar removal target")
        if _raw_sha256(captured) != expected_current_sha256:
            if _private_state_target_identity(parent_fd, target.name) is not None:
                raise WhitelistAPIError(
                    f"sidecar changed concurrently during removal; captured file retained as {tombstone_name}"
                )
            _renameat2_at(parent_fd, tombstone_name, target.name, 1)
            _fsync_directory_fd(parent_fd)
            raise WhitelistAPIError("sidecar changed concurrently during removal; original file restored")

        if _private_state_target_identity(parent_fd, target.name) is not None:
            raise WhitelistAPIError(
                f"sidecar was recreated concurrently during removal; captured file retained as {tombstone_name}"
            )
        os.unlink(tombstone_name, dir_fd=parent_fd)
        _fsync_directory_fd(parent_fd)
        if _private_state_target_identity(parent_fd, target.name) is not None:
            raise WhitelistAPIError("sidecar was recreated concurrently during removal")
        _assert_private_directory_identity(target.parent, parent_fd, parent_identity)
    finally:
        # A tombstone left by an interrupted/uncertain operation is evidence;
        # never delete it from a generic cleanup path.
        os.close(parent_fd)


def _restore_sidecar_bytes(
    path: str | Path,
    raw_bytes: bytes | None,
    *,
    existed_before: bool,
    expected_current_exists: bool,
    expected_current_sha256: str | None,
) -> None:
    """Restore a journaled sidecar image using its exact original bytes."""
    if existed_before:
        if not isinstance(raw_bytes, bytes):
            raise WhitelistAPIError("journal has no raw-byte before-image for an existing sidecar")
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=_json_pairs)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise WhitelistAPIError("journaled raw sidecar before-image is corrupt") from exc
        if not isinstance(parsed, dict) or set(parsed) != {"schema_version", "templates"}:
            raise WhitelistAPIError("journaled raw sidecar before-image has an invalid schema")
        _atomic_private_bytes(
            path,
            raw_bytes,
            expected_current_exists=expected_current_exists,
            expected_current_sha256=expected_current_sha256,
        )
        loaded = load_singbox_sidecar(path)
        if loaded != parsed:
            raise WhitelistAPIError("restored sidecar JSON read-back mismatch")
    else:
        _remove_private_file_expected(
            path,
            expected_current_exists=expected_current_exists,
            expected_current_sha256=expected_current_sha256,
        )


def _reject_symlink_components(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise WhitelistAPIError(f"symlink in protected path is not allowed: {component}")


def _require_private_file(path: Path, label: str) -> None:
    _reject_symlink_components(path)
    try:
        info = path.lstat()
        parent_info = path.parent.stat()
        if not stat.S_ISREG(info.st_mode):
            raise WhitelistAPIError(f"{label} must be a regular file: {path}")
        if info.st_uid != os.geteuid():
            raise WhitelistAPIError(f"{label} must be owned by the current service user: {path}")
        if info.st_nlink != 1:
            raise WhitelistAPIError(f"{label} must have exactly one hard link: {path}")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise WhitelistAPIError(f"{label} must have mode 0600: {path}")
        if not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.geteuid():
            raise WhitelistAPIError(f"{label} parent must be a directory owned by the current service user: {path.parent}")
        if stat.S_IMODE(parent_info.st_mode) & 0o077:
            raise WhitelistAPIError(f"{label} parent must be private (0700): {path.parent}")
    except OSError as exc:
        raise WhitelistAPIError(f"cannot inspect {label} {path}: {exc}") from exc


def _read_private_json(path: Path, label: str) -> dict[str, Any]:
    _require_private_file(path, label)
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_json_pairs)
    except WhitelistAPIError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WhitelistAPIError(f"cannot read {label} {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WhitelistAPIError(f"{label} must be a JSON object")
    return data


def _open_private_directory_fd(path: Path) -> tuple[int, tuple[int, int]]:
    _reject_symlink_components(path)
    try:
        fd = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError as exc:
        raise WhitelistAPIError(f"cannot pin private state directory {path}: {exc}") from exc
    info = os.fstat(fd)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        os.close(fd)
        raise WhitelistAPIError(
            f"private state directory must be service-owned and mode 0700: {path}"
        )
    return fd, (info.st_dev, info.st_ino)


def _assert_private_directory_identity(path: Path, fd: int, identity: tuple[int, int]) -> None:
    try:
        opened = os.fstat(fd)
        current = path.stat(follow_symlinks=False)
    except OSError as exc:
        raise WhitelistAPIError(f"cannot revalidate private state directory {path}: {exc}") from exc
    if (
        not stat.S_ISDIR(current.st_mode)
        or (opened.st_dev, opened.st_ino) != identity
        or (current.st_dev, current.st_ino) != identity
    ):
        raise WhitelistAPIError(f"private state parent changed during operation: {path}")


def _private_state_target_identity(parent_fd: int, name: str) -> tuple[int, ...] | None:
    try:
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise WhitelistAPIError(f"protected state destination is unsafe: {name}")
    return (
        info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_nlink,
        info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def _fsync_directory_fd(directory_fd: int) -> None:
    os.fsync(directory_fd)


def _unlink_private_file(path: Path) -> bool:
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    parent_fd, identity = _open_private_directory_fd(target.parent)
    try:
        _assert_private_directory_identity(target.parent, parent_fd, identity)
        try:
            info = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise WhitelistAPIError(f"protected state file is unsafe to remove: {target}")
        _assert_private_directory_identity(target.parent, parent_fd, identity)
        os.unlink(target.name, dir_fd=parent_fd)
        _fsync_directory_fd(parent_fd)
        _assert_private_directory_identity(target.parent, parent_fd, identity)
        return True
    except OSError as exc:
        raise WhitelistAPIError(f"cannot durably remove private state file {target}: {exc}") from exc
    finally:
        os.close(parent_fd)


def _atomic_private_json(path: Path, data: dict[str, Any]) -> None:
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    parent = target.parent
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise WhitelistAPIError(f"cannot create private state directory {parent}: {exc}") from exc

    parent_fd, identity = _open_private_directory_fd(parent)
    temporary_name = f".{target.name}.{uuidlib.uuid4().hex}.tmp"
    descriptor: int | None = None
    temporary_created = False
    try:
        _assert_private_directory_identity(parent, parent_fd, identity)
        before = _private_state_target_identity(parent_fd, target.name)
        payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=parent_fd,
        )
        temporary_created = True
        os.fchmod(descriptor, 0o600)
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:
                raise OSError("short write while publishing private state JSON")
            offset += written
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None

        _assert_private_directory_identity(parent, parent_fd, identity)
        if _private_state_target_identity(parent_fd, target.name) != before:
            raise WhitelistAPIError(f"protected state destination changed during atomic write: {target}")
        os.replace(
            temporary_name,
            target.name,
            src_dir_fd=parent_fd,
            dst_dir_fd=parent_fd,
        )
        temporary_created = False
        _fsync_directory_fd(parent_fd)
        after = _private_state_target_identity(parent_fd, target.name)
        if after is None:
            raise WhitelistAPIError(f"private state destination disappeared after publication: {target}")
        read_fd = os.open(
            target.name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_fd,
        )
        try:
            actual = bytearray()
            while True:
                chunk = os.read(read_fd, 1024 * 1024)
                if not chunk:
                    break
                actual.extend(chunk)
        finally:
            os.close(read_fd)
        if bytes(actual) != payload:
            raise WhitelistAPIError(f"private state read-back mismatch after publication: {target}")
        _assert_private_directory_identity(parent, parent_fd, identity)
    except WhitelistAPIError:
        raise
    except OSError:
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_created:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
                _fsync_directory_fd(parent_fd)
            except FileNotFoundError:
                pass
            except OSError:
                pass
        os.close(parent_fd)


def _create_private_json_exclusive(path: Path, data: dict[str, Any]) -> None:
    """Create a private JSON file without replacing a concurrent publisher."""
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent_fd, identity = _open_private_directory_fd(parent)
    temporary_name = f".{target.name}.{uuidlib.uuid4().hex}.tmp"
    descriptor: int | None = None
    temporary_created = False
    try:
        _assert_private_directory_identity(parent, parent_fd, identity)
        if _private_state_target_identity(parent_fd, target.name) is not None:
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
        payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=parent_fd,
        )
        temporary_created = True
        os.fchmod(descriptor, 0o600)
        offset = 0
        while offset < len(payload):
            written = os.write(descriptor, payload[offset:])
            if written <= 0:
                raise OSError("short write while creating private JSON archive")
            offset += written
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        _assert_private_directory_identity(parent, parent_fd, identity)
        _renameat2_at(parent_fd, temporary_name, target.name, 1)  # RENAME_NOREPLACE
        temporary_created = False
        _fsync_directory_fd(parent_fd)
        _private_state_target_identity(parent_fd, target.name)
        actual = _read_private_bytes_at(parent_fd, target.name, "published private JSON archive")
        if actual != payload:
            raise WhitelistAPIError(f"private JSON archive read-back mismatch: {target}")
        _assert_private_directory_identity(parent, parent_fd, identity)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_created:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
                _fsync_directory_fd(parent_fd)
            except OSError:
                pass
        os.close(parent_fd)


def load_template_selectors(
    path: str | Path = DEFAULT_SELECTORS_FILE,
) -> dict[str, str | None]:
    """Read optional per-format exact template-name selectors.

    With no file, discovery is allowed only when each managed type has exactly
    one template. UUID values are never stored in this configuration.
    """
    target = Path(path)
    if not target.exists():
        _reject_symlink_components(target)
        return {fmt: None for fmt in FORMATS}
    document = _read_private_json(target, "Subscription Template selector file")
    if not {"schema_version", "templates"} <= set(document) or set(document) - {"schema_version", "templates", "xray_proxy_tag"}:
        raise WhitelistAPIError("selector file may contain only schema_version, templates and optional xray_proxy_tag")
    proxy_tag = document.get("xray_proxy_tag")
    if proxy_tag is not None and (
        not isinstance(proxy_tag, str) or not proxy_tag.strip() or proxy_tag != proxy_tag.strip()
    ):
        raise WhitelistAPIError("xray_proxy_tag must be null or an exact non-empty outbound tag")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise WhitelistAPIError("unsupported selector schema_version; expected integer 1")
    selections = document["templates"]
    if not isinstance(selections, dict) or set(selections) != set(FORMATS):
        raise WhitelistAPIError(
            "selector file must define exactly: " + ", ".join(FORMATS)
        )
    result: dict[str, str | None] = {}
    for fmt in FORMATS:
        value = selections[fmt]
        if value is not None and (
            not isinstance(value, str) or not value.strip() or value != value.strip()
        ):
            raise WhitelistAPIError(
                f"templates.{fmt} must be null or an exact non-empty template name"
            )
        result[fmt] = value
    return result




def load_xray_proxy_tag(path: str | Path = DEFAULT_SELECTORS_FILE) -> str | None:
    """Read an optional exact proxy outbound tag from the private selector file."""
    target = Path(path)
    if not target.exists():
        _reject_symlink_components(target)
        return None
    document = _read_private_json(target, "Subscription Template selector file")
    allowed = {"schema_version", "templates", "xray_proxy_tag"}
    if not {"schema_version", "templates"} <= set(document) or set(document) - allowed:
        raise WhitelistAPIError("selector file may contain only schema_version, templates and optional xray_proxy_tag")
    value = document.get("xray_proxy_tag")
    if value is not None and (
        not isinstance(value, str) or not value.strip() or value != value.strip()
    ):
        raise WhitelistAPIError("xray_proxy_tag must be null or an exact non-empty outbound tag")
    return value


def inspect_xray_template_host_binding(
    template_uuid: str,
    *,
    state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE_FILE,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Read-only check that an enabled, visible Host is bound to this Xray template."""
    panel = _load_panel_credentials(
        state_file,
        consumer="client-host-inspector",
        api_call_fn=api_call_fn,
    )
    hosts = _api_call(panel, "GET", HOST_LIST_PATH, api_call_fn=api_call_fn)
    if not isinstance(hosts, list):
        raise WhitelistAPIError("Panel API response is incompatible; expected GET /api/hosts list")

    matching: list[dict[str, Any]] = []
    eligible_count = 0
    for index, host in enumerate(hosts):
        if not isinstance(host, dict):
            raise WhitelistAPIError(f"Panel hosts[{index}] is not an object")
        if host.get("xrayJsonTemplateUuid") != template_uuid:
            continue

        reasons: list[str] = []
        if host.get("isDisabled") is not False:
            reasons.append("host_disabled_or_status_unknown")
        if host.get("isHidden") is not False:
            reasons.append("host_hidden_or_status_unknown")
        # Remnawave's Host.nodes field is an administrator-facing visual link,
        # not the runtime Host -> Node route. Runtime reachability is determined
        # by the Host address, its selected inbound, and that inbound being
        # active on a Node. Keep this field informational only.
        nodes = host.get("nodes")
        linked_node_count = len(nodes) if isinstance(nodes, list) else 0
        inbound = host.get("inbound")
        if (
            not isinstance(inbound, dict)
            or not isinstance(inbound.get("configProfileUuid"), str)
            or not inbound.get("configProfileUuid")
            or not isinstance(inbound.get("configProfileInboundUuid"), str)
            or not inbound.get("configProfileInboundUuid")
        ):
            reasons.append("inbound_binding_missing")
        excluded = host.get("excludeFromSubscriptionTypes")
        if not isinstance(excluded, list) or any(
            not isinstance(item, str) or not item for item in excluded
        ):
            reasons.append("subscription_exclusions_unknown")
        elif "XRAY_JSON" in excluded:
            reasons.append("excluded_from_xray_json")

        eligible = not reasons
        if eligible:
            eligible_count += 1
        matching.append({
            "remark": host.get("remark") if isinstance(host.get("remark"), str) else None,
            "eligible": eligible,
            "reasons": reasons,
            "linked_node_count": linked_node_count,
            "nodes_linkage": "VISUAL_ONLY",
        })

    status = "PANEL_READY" if eligible_count else "FAIL"
    return {
        "status": status,
        "template_uuid": template_uuid,
        "matching_host_count": len(matching),
        "eligible_host_count": eligible_count,
        "hosts": matching,
        "user_squad_access": "NOT_VERIFIED",
        "generated_subscription_proxy": "NOT_VERIFIED",
    }


def inspect_xray_template(
    *,
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    host_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE_FILE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Read only the selected Xray Subscription Template and list outbound tags."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    selectors = load_template_selectors(selectors_file)
    discovered = discover_templates(panel, selectors=selectors, api_call_fn=api_call_fn)
    target = discovered["xray"]
    template = _get_template(panel, target, api_call_fn=api_call_fn)
    template_json = template.get("templateJson")
    if not isinstance(template_json, dict):
        raise WhitelistAPIError(f"Xray template {target.uuid} has no object templateJson")
    outbounds = template_json.get("outbounds")
    if not isinstance(outbounds, list):
        raise WhitelistAPIError("Xray templateJson has no outbounds array")
    entries: list[dict[str, Any]] = []
    for index, outbound in enumerate(outbounds):
        if not isinstance(outbound, dict):
            raise WhitelistAPIError(f"Xray outbounds[{index}] is not an object")
        tag, protocol = outbound.get("tag"), outbound.get("protocol")
        if not isinstance(tag, str) or not tag:
            raise WhitelistAPIError(f"Xray outbounds[{index}] has no non-empty tag")
        entries.append({"tag": tag, "protocol": protocol if isinstance(protocol, str) else None})
    candidates = [
        item for item in entries
        if item["tag"] not in {"direct", "DIRECT", "block", "BLOCK"}
        and isinstance(item["protocol"], str)
        and item["protocol"] not in {"freedom", "blackhole", "dns", "dokodemo-door"}
    ]
    remnawave = template_json.get("remnawave")
    add_virtual_host = (
        isinstance(remnawave, dict)
        and remnawave.get("addVirtualHostAsOutbound") is True
    )
    inject_hosts = remnawave.get("injectHosts") if isinstance(remnawave, dict) else None
    proxy_injection_groups = 0
    if isinstance(inject_hosts, list):
        proxy_injection_groups = sum(
            1 for group in inject_hosts
            if isinstance(group, dict) and group.get("tagPrefix") == "proxy"
        )
    configured_proxy_tag = load_xray_proxy_tag(selectors_file)
    effective_proxy_tag = configured_proxy_tag or "proxy"
    static_proxy = next((item for item in entries if item["tag"] == effective_proxy_tag), None)
    dynamic_proxy = add_virtual_host or proxy_injection_groups > 0
    host_binding_check: dict[str, Any] = {
        "status": "NOT_REQUIRED",
        "reason": "A static outbound already provides the configured proxy tag.",
        "user_squad_access": "NOT_VERIFIED",
        "generated_subscription_proxy": "NOT_VERIFIED",
    }
    if static_proxy is None and effective_proxy_tag == "proxy":
        if proxy_injection_groups and not add_virtual_host:
            host_binding_check = {
                "status": "NOT_CHECKED",
                "reason": (
                    "proxy-tag injectHosts selectors are not evaluated by this inspector; "
                    "use addVirtualHostAsOutbound for the primary Host or verify the generated subscription separately."
                ),
                "user_squad_access": "NOT_VERIFIED",
                "generated_subscription_proxy": "NOT_VERIFIED",
            }
        else:
            try:
                host_binding_check = inspect_xray_template_host_binding(
                    target.uuid,
                    state_file=host_state_file,
                    api_call_fn=api_call_fn,
                )
            except (WhitelistAPIError, remnawave_api.RemnawaveAPIError) as exc:
                host_binding_check = {
                    "status": "NOT_CHECKED",
                    "reason": str(exc),
                    "user_squad_access": "NOT_VERIFIED",
                    "generated_subscription_proxy": "NOT_VERIFIED",
                }
    dynamic_proxy_panel_ready = add_virtual_host and host_binding_check.get("status") == "PANEL_READY"
    has_static_proxy_tag = any(item["tag"] == "proxy" for item in entries)
    proxy_tag_collision = dynamic_proxy and has_static_proxy_tag
    if proxy_tag_collision and effective_proxy_tag == "proxy":
        proxy_resolution = {"status": "DUPLICATE_PROXY_TAG_RISK", "tag": "proxy"}
    elif static_proxy is not None:
        proxy_resolution = {"status": "STATIC_OUTBOUND", "tag": effective_proxy_tag}
    elif effective_proxy_tag == "proxy" and dynamic_proxy_panel_ready:
        proxy_resolution = {
            "status": "REMNAWAVE_DYNAMIC_OUTBOUND_PANEL_READY",
            "tag": "proxy",
        }
    elif effective_proxy_tag == "proxy" and dynamic_proxy:
        proxy_resolution = {"status": "DYNAMIC_HOST_NOT_VERIFIED", "tag": "proxy"}
    elif effective_proxy_tag == "proxy" and len(candidates) == 1:
        proxy_resolution = {
            "status": "SINGLE_STATIC_CANDIDATE",
            "tag": candidates[0]["tag"],
        }
    elif effective_proxy_tag == "proxy" and len(candidates) > 1:
        proxy_resolution = {"status": "AMBIGUOUS_STATIC_CANDIDATES", "tag": None}
    else:
        proxy_resolution = {"status": "MISSING_CONFIGURED_OUTBOUND", "tag": effective_proxy_tag}

    by_tag = {item["tag"]: item for item in entries}
    return {
        "mode": "READ_ONLY_CLIENT_SUBSCRIPTION_TEMPLATE",
        "role": "CLIENT_SUBSCRIPTION_TEMPLATE",
        "template": {"name": target.name, "uuid": target.uuid},
        "required_outbounds": {
            "direct": {
                "present": "direct" in by_tag,
                "valid": "direct" in by_tag and by_tag["direct"]["protocol"] == "freedom",
            },
            "block": {
                "present": "block" in by_tag,
                "valid": "block" in by_tag and by_tag["block"]["protocol"] == "blackhole",
            },
        },
        "configured_xray_proxy_tag": configured_proxy_tag,
        "proxy_resolution": proxy_resolution,
        "outbounds": entries,
        "proxy_candidates": candidates,
        "remnawave_directives": {
            "addVirtualHostAsOutbound": add_virtual_host,
            "proxy_injection_groups": proxy_injection_groups,
        },
        "host_binding_check": host_binding_check,
        "dynamic_proxy_panel_ready": dynamic_proxy_panel_ready,
        "proxy_tag_collision": proxy_tag_collision,
        "dynamic_proxy_verification": {
            "panel_host_binding": host_binding_check.get("status", "NOT_CHECKED"),
            "user_squad_access": "NOT_VERIFIED" if dynamic_proxy else "NOT_APPLICABLE",
            "generated_subscription_proxy": "NOT_VERIFIED" if dynamic_proxy else "NOT_APPLICABLE",
        },
        "panel_changed": False,
    }

def load_singbox_sidecar(
    path: str | Path = DEFAULT_SIDECAR_FILE,
) -> dict[str, Any]:
    """Load exact sing-box generated-rule ownership from private state."""
    target = Path(path)
    if not target.exists():
        _reject_symlink_components(target)
        return {"schema_version": 1, "templates": {}}
    state = _read_private_json(target, "sing-box ownership sidecar")
    if set(state) != {"schema_version", "templates"}:
        raise WhitelistAPIError("sing-box sidecar has unknown or missing top-level keys")
    if type(state["schema_version"]) is not int or state["schema_version"] != 1:
        raise WhitelistAPIError("unsupported sing-box sidecar schema_version")
    templates = state["templates"]
    if not isinstance(templates, dict):
        raise WhitelistAPIError("sing-box sidecar templates must be an object")
    for template_uuid, rules in templates.items():
        if not isinstance(template_uuid, str) or not _UUID_RE.fullmatch(template_uuid):
            raise WhitelistAPIError(f"invalid UUID in sing-box sidecar: {template_uuid!r}")
        try:
            normalized_uuid = str(uuidlib.UUID(template_uuid))
        except (ValueError, TypeError, AttributeError) as exc:
            raise WhitelistAPIError(f"invalid UUID in sing-box sidecar: {template_uuid!r}") from exc
        if normalized_uuid != template_uuid.lower():
            raise WhitelistAPIError(f"non-canonical UUID in sing-box sidecar: {template_uuid!r}")
        if not isinstance(rules, list) or any(not isinstance(rule, dict) for rule in rules):
            raise WhitelistAPIError(f"invalid managed-rule data in sing-box sidecar for {template_uuid}")
    return state


_api_call = remnawave_api.dispatch_api_call


def _load_panel_credentials(
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    *,
    consumer: str = "subscription-templates",
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    panel = remnawave_api.get_managed_config(
        state_file,
        consumers=(consumer,),
        api_call_fn=api_call_fn,
    )
    if not isinstance(panel, dict) or not panel.get("token"):
        raise WhitelistAPIError(
            "shared Remnawave API credentials are not configured; configure them from Manage server first"
        )
    return panel


def _template_inventory(
    panel: dict[str, Any],
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, list[dict[str, str]]]:
    """Return all supported Panel templates grouped by core type."""
    response = _api_call(panel, "GET", TEMPLATE_LIST_PATH, api_call_fn=api_call_fn)
    if not isinstance(response, dict) or not isinstance(response.get("templates"), list):
        raise WhitelistAPIError(
            "Panel template list response is incompatible; expected response.templates"
        )
    reported_total = response.get("total")
    if (
        isinstance(reported_total, bool)
        or not isinstance(reported_total, int)
        or reported_total != len(response["templates"])
    ):
        raise WhitelistAPIError(
            "Panel template inventory is incomplete or malformed: "
            f"response.total={reported_total!r}, "
            f"received templates={len(response['templates'])}; "
            "refusing to assume this is the full template inventory"
        )

    by_type: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen_uuids: set[str] = set()
    for index, item in enumerate(response["templates"]):
        if not isinstance(item, dict):
            raise WhitelistAPIError(f"Panel templates[{index}] is not an object")
        raw_type = item.get("templateType")
        if not isinstance(raw_type, str):
            raise WhitelistAPIError(f"Panel templates[{index}] has no templateType")
        if raw_type not in set(TEMPLATE_TYPES.values()):
            continue
        raw_uuid = item.get("uuid")
        raw_name = item.get("name")
        if not isinstance(raw_uuid, str) or not _UUID_RE.fullmatch(raw_uuid):
            raise WhitelistAPIError(
                f"Panel returned an invalid UUID for a {raw_type} template"
            )
        try:
            canonical_uuid = str(uuidlib.UUID(raw_uuid))
        except (ValueError, TypeError, AttributeError) as exc:
            raise WhitelistAPIError(
                f"Panel returned an invalid UUID for a {raw_type} template"
            ) from exc
        if canonical_uuid != raw_uuid.lower():
            raise WhitelistAPIError(
                f"Panel returned a non-canonical UUID for a {raw_type} template"
            )
        if canonical_uuid in seen_uuids:
            raise WhitelistAPIError(
                f"Panel template list contains duplicate UUID {canonical_uuid}"
            )
        seen_uuids.add(canonical_uuid)
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise WhitelistAPIError(f"Panel template {canonical_uuid} has an empty name")
        by_type[raw_type].append({
            "uuid": canonical_uuid,
            "name": raw_name,
            "template_type": raw_type,
        })
    return by_type


def list_template_candidates(
    *,
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Read-only inventory of every supported template and current selector."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    selectors = load_template_selectors(selectors_file)
    inventory = _template_inventory(panel, api_call_fn=api_call_fn)
    rows = []
    for fmt in FORMATS:
        template_type = TEMPLATE_TYPES[fmt]
        selected_name = selectors[fmt]
        candidates = inventory.get(template_type, [])
        for item in candidates:
            rows.append({
                "format": fmt,
                "template_type": template_type,
                "name": item["name"],
                "uuid": item["uuid"],
                "selected": item["name"] == selected_name if selected_name is not None else len(candidates) == 1,
                "ambiguous": len(candidates) > 1 and selected_name is None,
            })
    return {
        "mode": "READ_ONLY_SUBSCRIPTION_TEMPLATE_INVENTORY",
        "selectors_file": str(selectors_file),
        "formats": [
            {
                "format": fmt,
                "template_type": TEMPLATE_TYPES[fmt],
                "candidate_count": len(inventory.get(TEMPLATE_TYPES[fmt], [])),
                "selected_name": selectors[fmt],
            }
            for fmt in FORMATS
        ],
        "templates": rows,
        "panel_changed": False,
    }


def configure_template_selectors_interactive(
    *,
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    api_call_fn: Callable | None = None,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Let the operator choose exact template names when a format is ambiguous."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    inventory = _template_inventory(panel, api_call_fn=api_call_fn)
    existing = load_template_selectors(selectors_file)
    selected: dict[str, str | None] = {}

    for fmt in FORMATS:
        template_type = TEMPLATE_TYPES[fmt]
        candidates = inventory.get(template_type, [])
        if not candidates:
            selected[fmt] = None
            print_fn(f"{fmt}: no {template_type} templates found")
            continue

        current = existing[fmt]
        matches = [item for item in candidates if item["name"] == current] if current else []
        if len(matches) == 1:
            selected[fmt] = current
            continue
        if len(candidates) == 1:
            selected[fmt] = candidates[0]["name"]
            continue

        print_fn(f"\n{fmt} ({template_type}): choose the exact template to manage")
        for index, item in enumerate(candidates, start=1):
            print_fn(f"  {index}. {item['name']}  [{item['uuid']}]")
        answer = input_fn(f"Select {fmt} template [1-{len(candidates)}] (0 cancels): ").strip()
        if answer == "0":
            raise WhitelistApplyCancelled(
                "template selection cancelled; selector file was not changed"
            )
        if not answer.isdigit() or not 1 <= int(answer) <= len(candidates):
            raise WhitelistAPIError(f"invalid selection for {fmt}; enter a number from 1 to {len(candidates)}")
        selected[fmt] = candidates[int(answer) - 1]["name"]

    for fmt in FORMATS:
        name = selected[fmt]
        if name is not None:
            matches = [
                item for item in inventory.get(TEMPLATE_TYPES[fmt], [])
                if item["name"] == name
            ]
            if len(matches) != 1:
                raise WhitelistAPIError(
                    f"{fmt} template name {name!r} is not unique; rename duplicate templates in Panel first"
                )

    document: dict[str, Any] = {
        "schema_version": 1,
        "templates": selected,
    }
    proxy_tag = load_xray_proxy_tag(selectors_file)
    if proxy_tag is not None:
        document["xray_proxy_tag"] = proxy_tag
    _atomic_private_json(Path(selectors_file), document)
    return {
        "mode": "SUBSCRIPTION_TEMPLATE_SELECTORS_SAVED",
        "selectors_file": str(selectors_file),
        "selected_templates": selected,
        "panel_changed": False,
    }


def discover_templates(
    panel: dict[str, Any],
    *,
    selectors: dict[str, str | None] | None = None,
    formats: Iterable[str] | None = None,
    api_call_fn: Callable | None = None,
) -> dict[str, DiscoveredTemplate]:
    """Discover exactly one unambiguous Panel template for each requested format."""
    requested_formats = _normalize_formats(formats)
    selected = selectors or {fmt: None for fmt in FORMATS}
    if set(selected) != set(FORMATS):
        raise WhitelistAPIError("all five format selectors must be supplied")

    by_type = _template_inventory(panel, api_call_fn=api_call_fn)

    discovered: dict[str, DiscoveredTemplate] = {}
    chosen_uuids: set[str] = set()
    for fmt in requested_formats:
        template_type = TEMPLATE_TYPES[fmt]
        candidates = by_type.get(template_type, [])
        selector = selected[fmt]
        if selector is not None:
            matches = [item for item in candidates if item["name"] == selector]
            if len(matches) != 1:
                raise WhitelistAPIError(
                    f"template selector for {fmt} matched {len(matches)} templates named {selector!r}; expected exactly one"
                )
            match = matches[0]
        else:
            if len(candidates) != 1:
                candidate_labels = ", ".join(
                    f"{item['name']!r} [{item['uuid']}]"
                    for item in candidates
                ) or "none"
                raise WhitelistAPIError(
                    f"Panel has {len(candidates)} {template_type} templates; "
                    f"candidates: {candidate_labels}. "
                    "Run client_protection.py list-templates, then select-templates."
                )
            match = candidates[0]
        if match["uuid"] in chosen_uuids:
            raise WhitelistAPIError("one Panel template UUID was selected for more than one format")
        chosen_uuids.add(match["uuid"])
        discovered[fmt] = DiscoveredTemplate(
            format=fmt,
            uuid=match["uuid"],
            name=match["name"],
            template_type=match["template_type"],
        )
    return discovered


def _get_template(
    panel: dict[str, Any],
    target: DiscoveredTemplate,
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    response = _api_call(
        panel,
        "GET",
        TEMPLATE_LIST_PATH + "/" + target.uuid,
        api_call_fn=api_call_fn,
    )
    if not isinstance(response, dict):
        raise WhitelistAPIError(
            f"Panel returned an invalid template object for {target.format}/{target.uuid}"
        )
    if response.get("uuid") != target.uuid:
        raise WhitelistAPIError(
            f"Panel returned a different UUID for {target.format}/{target.uuid}"
        )
    if response.get("templateType") != target.template_type:
        raise WhitelistAPIError(
            f"template {target.uuid} changed type after discovery; expected {target.template_type}"
        )
    if response.get("name") != target.name:
        raise WhitelistAPIError(
            f"template {target.uuid} changed name after discovery; re-run read-only discovery"
        )
    return response


def _render_payload(
    target: DiscoveredTemplate,
    template: dict[str, Any],
    data: ExpandedClientList,
    previous_sidecar: dict[str, Any],
    *,
    xray_proxy_tag: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    fmt = target.format
    field = TEMPLATE_FIELDS[fmt]
    if field not in template:
        raise WhitelistAPIError(f"{fmt} template {target.uuid} has no {field} field")

    if fmt == "xray":
        source = template[field]
        if not isinstance(source, dict):
            raise WhitelistAPIError(f"Xray templateJson for {target.uuid} is not an object")
        renderer_tags = data.source_metadata.get("renderer_tags", {})
        configured_proxy = xray_proxy_tag or renderer_tags.get("xray_proxy", "proxy")
        direct_tag = renderer_tags.get("xray_direct", "direct")
        return {
            field: render_xray_template(
                source,
                data,
                proxy_tag=configured_proxy,
                direct_tag=direct_tag,
                auto_detect_proxy=xray_proxy_tag is None,
            )
        }, None

    if fmt == "singbox":
        source = template[field]
        if not isinstance(source, dict):
            raise WhitelistAPIError(f"sing-box templateJson for {target.uuid} is not an object")
        previous = previous_sidecar.get("templates", {}).get(target.uuid, [])
        rendered = render_singbox_template(
            source,
            data,
            previous_managed_rules=previous,
        )
        return {field: rendered.template}, list(rendered.managed_rules)

    encoded = template[field]
    if not isinstance(encoded, str) or not encoded:
        raise WhitelistAPIError(f"{fmt} encodedTemplateYaml for {target.uuid} is empty")
    try:
        raw = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise WhitelistAPIError(
            f"{fmt} encodedTemplateYaml for {target.uuid} is not valid base64 UTF-8"
        ) from exc
    if fmt == "mihomo":
        rendered = render_mihomo_template(raw, data)
    elif fmt == "stash":
        rendered = render_stash_template(raw, data)
    else:
        rendered = render_clash_template(raw, data)
    return {
        field: base64.b64encode(rendered.encode("utf-8")).decode("ascii")
    }, None


def build_plan(
    panel: dict[str, Any],
    data: ExpandedClientList,
    discovered: dict[str, DiscoveredTemplate],
    *,
    formats: Iterable[str] | None = None,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    host_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE_FILE,
    xray_proxy_tag: str | None = None,
    api_call_fn: Callable | None = None,
) -> WhitelistPlan:
    """GET and render the requested client templates before any live PATCH."""
    requested_formats = _normalize_formats(formats)
    if set(discovered) != set(requested_formats):
        raise WhitelistAPIError("one discovered template per requested client format is required")
    sidecar = load_singbox_sidecar(sidecar_file)
    next_sidecar = deepcopy(sidecar)
    next_sidecar.setdefault("templates", {})
    operations: list[TemplateOperation] = []

    for fmt in requested_formats:
        target = discovered[fmt]
        if target.format != fmt or target.template_type != TEMPLATE_TYPES[fmt]:
            raise WhitelistAPIError(f"discovered template mapping is inconsistent for {fmt}")
        full_template = _get_template(panel, target, api_call_fn=api_call_fn)
        if fmt == "xray":
            xray_json = full_template.get("templateJson")
            if isinstance(xray_json, dict):
                xray_outbounds = xray_json.get("outbounds", [])
                has_static_proxy = (
                    isinstance(xray_outbounds, list)
                    and any(
                        isinstance(item, dict) and item.get("tag") == "proxy"
                        for item in xray_outbounds
                    )
                )
                directives = xray_json.get("remnawave")
                add_virtual_host = (
                    isinstance(directives, dict)
                    and directives.get("addVirtualHostAsOutbound") is True
                )
                proxy_injection = False
                if isinstance(directives, dict):
                    inject_hosts = directives.get("injectHosts")
                    if isinstance(inject_hosts, list):
                        proxy_injection = any(
                            isinstance(group, dict) and group.get("tagPrefix") == "proxy"
                            for group in inject_hosts
                        )
                dynamic_proxy = add_virtual_host or proxy_injection

                if dynamic_proxy and has_static_proxy:
                    raise WhitelistAPIError(
                        "Xray template has both a Remnawave-generated proxy outbound "
                        "and a static outbound tagged proxy. Remove one source to avoid "
                        "duplicate proxy tags in the generated client configuration."
                    )

                if xray_proxy_tag in (None, "proxy") and dynamic_proxy:
                    if not add_virtual_host:
                        raise WhitelistAPIError(
                            "Xray Client Whitelist cannot validate a proxy-tag injectHosts selector by itself. "
                            "For the primary single Host, enable root-level remnawave.addVirtualHostAsOutbound "
                            "or use a static outbound tagged proxy; verify the generated subscription separately."
                        )
                    host_check = inspect_xray_template_host_binding(
                        target.uuid,
                        state_file=host_state_file,
                        api_call_fn=api_call_fn,
                    )
                    if host_check.get("status") != "PANEL_READY":
                        raise WhitelistAPIError(
                            "Xray Client Whitelist needs the Remnawave dynamic proxy, "
                            "but no enabled, visible Host assigned to this Xray template "
                            "passed the Panel-level Host binding check. Inspect Hosts and the template "
                            "assignment before preview/apply."
                        )
        field = TEMPLATE_FIELDS[fmt]
        if field not in full_template:
            raise WhitelistAPIError(f"{fmt} template {target.uuid} is missing {field}")
        before_payload = {field: deepcopy(full_template[field])}
        after_payload, managed_rules = _render_payload(
            target,
            full_template,
            data,
            sidecar,
            xray_proxy_tag=xray_proxy_tag,
        )
        if managed_rules is not None:
            next_sidecar["templates"][target.uuid] = managed_rules
        operations.append(
            TemplateOperation(
                target=target,
                field=field,
                before_payload=before_payload,
                after_payload=after_payload,
                before_sha256=_sha256(before_payload),
                after_sha256=_sha256(after_payload),
            )
        )
    return WhitelistPlan(tuple(operations), sidecar, next_sidecar)


def _write_unique_backup(backup_dir: str | Path, document: dict[str, Any]) -> Path:
    """Durably publish a private backup under a collision-free name.

    The final name is claimed with renameat2(RENAME_NOREPLACE), which moves the
    fully fsynced temporary file atomically and never replaces an existing backup.
    """
    directory = Path(backup_dir)
    _reject_symlink_components(directory)
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory_fd, identity = _open_private_directory_fd(directory)
    except OSError as exc:
        raise WhitelistAPIError(
            f"cannot prepare private Subscription Template backup directory: {exc}"
        ) from exc
    except WhitelistAPIError:
        raise

    temporary_name = f".client-whitelist-backup.{uuidlib.uuid4().hex}.tmp"
    descriptor = None
    temporary_created = False
    try:
        _assert_private_directory_identity(directory, directory_fd, identity)
        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        temporary_created = True
        os.fchmod(descriptor, 0o600)
        payload = json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        view = memoryview(payload)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise WhitelistAPIError("short write while creating Subscription Template backup")
            view = view[written:]
        os.fsync(descriptor)
        temporary_info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(temporary_info.st_mode)
            or temporary_info.st_uid != os.geteuid()
            or temporary_info.st_nlink != 1
            or stat.S_IMODE(temporary_info.st_mode) != 0o600
        ):
            raise WhitelistAPIError("temporary Subscription Template backup violates private-file policy")

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for suffix in range(10000):
            suffix_text = "" if suffix == 0 else f"-{suffix}"
            candidate_name = f"client-whitelist-{timestamp}{suffix_text}.json"
            try:
                _renameat2_at(directory_fd, temporary_name, candidate_name, 1)
            except FileExistsError:
                continue
            temporary_name = ""
            temporary_created = False
            os.fsync(directory_fd)
            final_info = os.stat(candidate_name, dir_fd=directory_fd, follow_symlinks=False)
            if (
                (final_info.st_dev, final_info.st_ino)
                != (temporary_info.st_dev, temporary_info.st_ino)
                or not stat.S_ISREG(final_info.st_mode)
                or final_info.st_uid != os.geteuid()
                or final_info.st_nlink != 1
                or stat.S_IMODE(final_info.st_mode) != 0o600
            ):
                raise WhitelistAPIError("published Subscription Template backup failed identity verification")
            _assert_private_directory_identity(directory, directory_fd, identity)
            return directory / candidate_name
        raise WhitelistAPIError("could not reserve a unique Subscription Template backup name")
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_created and temporary_name:
            try:
                os.unlink(temporary_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            except OSError:
                pass
        os.close(directory_fd)


def _write_backup(
    backup_dir: str | Path,
    plan: WhitelistPlan,
    *,
    sidecar_existed: bool,
    sidecar_raw_bytes: bytes | None,
) -> Path:
    document = {
        "schema_version": 2,
        "kind": "server-deployment-client-whitelist",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "templates": [
            {
                "format": item.target.format,
                "template_type": item.target.template_type,
                "name": item.target.name,
                "uuid": item.target.uuid,
                "payload": item.before_payload,
                "sha256": item.before_sha256,
            }
            for item in plan.operations
        ],
        "singbox_sidecar": plan.previous_sidecar,
        "singbox_sidecar_existed": sidecar_existed,
        "singbox_sidecar_raw_sha256": (
            _raw_sha256(sidecar_raw_bytes) if sidecar_raw_bytes is not None else None
        ),
        "singbox_sidecar_raw_bytes_b64": (
            base64.b64encode(sidecar_raw_bytes).decode("ascii")
            if sidecar_raw_bytes is not None else None
        ),
    }
    return _write_unique_backup(backup_dir, document)


def _verify_apply_backup(
    backup_path: str | Path,
    plan: WhitelistPlan,
    *,
    sidecar_existed: bool,
    sidecar_raw_bytes: bytes | None,
) -> str:
    """Verify an existing APPLY backup against the exact plan and raw sidecar."""
    target = Path(backup_path)
    _require_private_file(target, "Client Whitelist APPLY recovery backup")
    raw = target.read_bytes()
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_json_pairs,
        )
    except (UnicodeError, json.JSONDecodeError, WhitelistAPIError) as exc:
        raise WhitelistAPIError("Client Whitelist APPLY backup is not valid unambiguous JSON") from exc
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 2
        or document.get("kind") != "server-deployment-client-whitelist"
    ):
        raise WhitelistAPIError("Client Whitelist APPLY backup schema is invalid")

    expected_raw_digest = _raw_sha256(sidecar_raw_bytes) if sidecar_raw_bytes is not None else None
    expected_raw_b64 = (
        base64.b64encode(sidecar_raw_bytes).decode("ascii")
        if sidecar_raw_bytes is not None else None
    )
    if (
        document.get("singbox_sidecar") != plan.previous_sidecar
        or document.get("singbox_sidecar_existed") is not sidecar_existed
        or document.get("singbox_sidecar_raw_sha256") != expected_raw_digest
        or document.get("singbox_sidecar_raw_bytes_b64") != expected_raw_b64
    ):
        raise WhitelistAPIError("Client Whitelist APPLY backup raw sidecar image does not match the plan")

    saved_templates = document.get("templates")
    if not isinstance(saved_templates, list):
        raise WhitelistAPIError("Client Whitelist APPLY backup template inventory is malformed")
    saved_by_uuid = {
        item.get("uuid"): item for item in saved_templates
        if isinstance(item, dict) and isinstance(item.get("uuid"), str)
    }
    expected_by_uuid = {item.target.uuid: item for item in plan.operations}
    if len(saved_by_uuid) != len(saved_templates) or set(saved_by_uuid) != set(expected_by_uuid):
        raise WhitelistAPIError("Client Whitelist APPLY backup template targets do not match the plan")
    for template_uuid, operation in expected_by_uuid.items():
        saved = saved_by_uuid[template_uuid]
        if (
            saved.get("format") != operation.target.format
            or saved.get("template_type") != operation.target.template_type
            or saved.get("name") != operation.target.name
            or saved.get("payload") != operation.before_payload
            or saved.get("sha256") != operation.before_sha256
        ):
            raise WhitelistAPIError(
                "Client Whitelist APPLY backup before-image does not match the plan"
            )
    return _raw_sha256(raw)


def _rollback(
    panel: dict[str, Any],
    attempted: list[TemplateOperation],
    *,
    api_call_fn: Callable | None,
    transaction_event_fn: Callable[[str, TemplateOperation], None] | None = None,
) -> list[str]:
    errors: list[str] = []
    for operation in reversed(attempted):
        body = {"uuid": operation.target.uuid, **operation.before_payload}
        try:
            current = _get_template(panel, operation.target, api_call_fn=api_call_fn)
        except Exception as exc:  # noqa: BLE001 - fail closed when live state is unknown
            errors.append(
                f"{operation.target.format}/{operation.target.uuid}: "
                "current Panel state could not be read after an ambiguous Client Whitelist PATCH; "
                f"refusing a compensating PATCH to avoid overwriting newer operator state "
                f"({type(exc).__name__})"
            )
            continue

        if all(
            current.get(key) == value
            for key, value in operation.before_payload.items()
        ):
            continue

        # Compensation is a content-CAS: restore only when the exact managed
        # fields still contain the after-image sent by this operation. A
        # third value may be an independent operator edit and must be kept.
        if not all(
            current.get(key) == value
            for key, value in operation.after_payload.items()
        ):
            errors.append(
                f"{operation.target.format}/{operation.target.uuid}: "
                "Panel template changed after the Client Whitelist PATCH; "
                "refusing to overwrite state that does not match the operation after-image"
            )
            continue

        try:
            if transaction_event_fn is not None:
                transaction_event_fn("COMPENSATION_INTENT", operation)
            _api_call(
                panel,
                "PATCH",
                TEMPLATE_LIST_PATH,
                body,
                api_call_fn=api_call_fn,
            )
            restored = _get_template(panel, operation.target, api_call_fn=api_call_fn)
            if any(
                restored.get(key) != value
                for key, value in operation.before_payload.items()
            ):
                raise WhitelistAPIError("restore read-back did not match the saved original")
            if transaction_event_fn is not None:
                transaction_event_fn("COMPENSATION_VERIFIED", operation)
        except Exception as exc:  # noqa: BLE001 - attempt every reverse operation
            errors.append(
                f"{operation.target.format}/{operation.target.uuid}: "
                f"compensating PATCH/read-back failed ({type(exc).__name__})"
            )
    return errors


def _apply_plan(
    panel: dict[str, Any],
    plan: WhitelistPlan,
    *,
    sidecar_file: str | Path,
    sidecar_existed: bool,
    backup_dir: str | Path,
    api_call_fn: Callable | None,
    before_apply_check: Callable[[], None] | None = None,
    transaction_event_fn: Callable[[str, TemplateOperation | None], None] | None = None,
    backup_path: str | Path | None = None,
) -> dict[str, Any]:
    if not plan.changed and plan.next_sidecar == plan.previous_sidecar:
        return {**plan.summary(), "applied": False, "reason": "already_current"}

    sidecar_path = Path(sidecar_file)
    sidecar_before_exists, sidecar_before_raw = _read_sidecar_raw(sidecar_path)
    if sidecar_before_exists is not sidecar_existed:
        raise WhitelistAPIError("sing-box ownership sidecar existence changed before apply backup")
    if load_singbox_sidecar(sidecar_path) != plan.previous_sidecar:
        raise WhitelistAPIError("sing-box ownership sidecar payload changed before apply backup")
    sidecar_before_sha256 = (
        _raw_sha256(sidecar_before_raw) if sidecar_before_raw is not None else None
    )
    sidecar_after_exists = sidecar_existed or plan.next_sidecar != plan.previous_sidecar
    if plan.next_sidecar != plan.previous_sidecar:
        sidecar_after_raw = _private_json_bytes(plan.next_sidecar)
    else:
        sidecar_after_raw = sidecar_before_raw
    sidecar_after_sha256 = (
        _raw_sha256(sidecar_after_raw) if sidecar_after_raw is not None else None
    )
    backup = (
        _write_backup(
            backup_dir,
            plan,
            sidecar_existed=sidecar_before_exists,
            sidecar_raw_bytes=sidecar_before_raw,
        )
        if backup_path is None
        else Path(backup_path)
    )
    _verify_apply_backup(
        backup,
        plan,
        sidecar_existed=sidecar_before_exists,
        sidecar_raw_bytes=sidecar_before_raw,
    )
    attempted: list[TemplateOperation] = []
    sidecar_conflict = False
    try:
        # Preflight every selected template before the cross-resource rules check.
        # This gives the Response Rules fingerprint check the latest practical
        # position before the first template PATCH.
        for operation in plan.changed:
            current = _get_template(panel, operation.target, api_call_fn=api_call_fn)
            if any(
                current.get(key) != value
                for key, value in operation.before_payload.items()
            ):
                raise WhitelistAPIError(
                    f"{operation.target.format} template changed after preview; no stale overwrite was attempted"
                )

        if before_apply_check is not None:
            before_apply_check()

        for operation in plan.changed:
            # Keep a second per-template check immediately before each write.
            current = _get_template(panel, operation.target, api_call_fn=api_call_fn)
            if any(
                current.get(key) != value
                for key, value in operation.before_payload.items()
            ):
                raise WhitelistAPIError(
                    f"{operation.target.format} template changed after preflight; no stale overwrite was attempted"
                )

            # Persist an operation-scoped intent before the remote side effect.
            # A timeout or SIGKILL after the Panel commits is reconciled from read-back.
            attempted.append(operation)
            if transaction_event_fn is not None:
                transaction_event_fn("PATCH_INTENT", operation)
            body = {"uuid": operation.target.uuid, **operation.after_payload}
            _api_call(
                panel,
                "PATCH",
                TEMPLATE_LIST_PATH,
                body,
                api_call_fn=api_call_fn,
            )
            read_back = _get_template(panel, operation.target, api_call_fn=api_call_fn)
            if any(
                read_back.get(key) != value
                for key, value in operation.after_payload.items()
            ):
                raise WhitelistAPIError(
                    f"{operation.target.format} template read-back does not match rendered payload"
                )
            if transaction_event_fn is not None:
                transaction_event_fn("PATCH_VERIFIED", operation)

        # Refuse to overwrite an ownership file changed by another process
        # while the Panel operations were in flight.
        current_sidecar_existed, current_sidecar_raw = _read_sidecar_raw(sidecar_path)
        current_sidecar = load_singbox_sidecar(sidecar_path)
        if (
            current_sidecar != plan.previous_sidecar
            or current_sidecar_existed != sidecar_before_exists
            or current_sidecar_raw != sidecar_before_raw
        ):
            sidecar_conflict = True
            raise WhitelistAPIError(
                "sing-box ownership sidecar changed during apply; refusing to overwrite newer state"
            )
        # Commit sing-box ownership state only after all Panel writes/read-backs.
        if plan.next_sidecar != plan.previous_sidecar:
            if transaction_event_fn is not None:
                transaction_event_fn("SIDECAR_INTENT", None)
            if not isinstance(sidecar_after_raw, bytes):
                raise WhitelistAPIError("sing-box sidecar after-image raw bytes are unavailable")
            _atomic_private_bytes(
                sidecar_path,
                sidecar_after_raw,
                expected_current_exists=sidecar_before_exists,
                expected_current_sha256=sidecar_before_sha256,
            )
            published_exists, published_raw = _read_sidecar_raw(sidecar_path)
            if (
                load_singbox_sidecar(sidecar_path) != plan.next_sidecar
                or published_exists != sidecar_after_exists
                or published_raw != sidecar_after_raw
                or (published_raw is not None and _raw_sha256(published_raw) != sidecar_after_sha256)
            ):
                raise WhitelistAPIError("sing-box ownership sidecar raw-byte publication read-back mismatch")
            if transaction_event_fn is not None:
                transaction_event_fn("SIDECAR_VERIFIED", None)
    except Exception as original:  # noqa: BLE001 - every partial update is compensated
        rollback_errors = _rollback(
            panel,
            attempted,
            api_call_fn=api_call_fn,
            transaction_event_fn=transaction_event_fn,
        )
        sidecar_errors: list[str] = []
        if sidecar_conflict:
            sidecar_errors.append(
                "sing-box ownership sidecar changed concurrently; newer state was preserved for manual reconciliation"
            )
        else:
            try:
                current_sidecar_existed, current_sidecar_raw = _read_sidecar_raw(sidecar_path)
                current_sidecar = load_singbox_sidecar(sidecar_path)
                if (
                    current_sidecar == plan.previous_sidecar
                    and current_sidecar_existed == sidecar_before_exists
                    and current_sidecar_raw == sidecar_before_raw
                ):
                    pass
                elif (
                    plan.next_sidecar != plan.previous_sidecar
                    and current_sidecar == plan.next_sidecar
                    and current_sidecar_existed == sidecar_after_exists
                    and current_sidecar_raw == sidecar_after_raw
                ):
                    # Restore only while both the semantic payload and exact
                    # transaction AFTER bytes are still present.
                    _restore_sidecar_bytes(
                        sidecar_path,
                        sidecar_before_raw,
                        existed_before=sidecar_before_exists,
                        expected_current_exists=sidecar_after_exists,
                        expected_current_sha256=sidecar_after_sha256,
                    )
                else:
                    sidecar_errors.append(
                        "sing-box ownership sidecar changed after apply; refusing to overwrite newer or unknown state"
                    )
            except Exception as exc:  # noqa: BLE001 - unknown state is never overwritten
                sidecar_errors.append(
                    f"sing-box ownership sidecar could not be verified; refusing compensation ({type(exc).__name__})"
                )
        if rollback_errors or sidecar_errors:
            details = "; ".join(rollback_errors + sidecar_errors)
            raise WhitelistAPIError(
                f"Client Whitelist apply failed and rollback was incomplete: {details}. "
                f"Recovery backup: {backup}"
            ) from original
        raise WhitelistAPIError(
            f"Client Whitelist apply failed; all attempted templates were restored. "
            f"Recovery backup: {backup}. Cause: {original}"
        ) from original

    return {
        **plan.summary(),
        "applied": True,
        "backup": str(backup),
        "sidecar": str(sidecar_path),
    }


def preview_client_whitelist(
    expanded_list_path: str | Path,
    *,
    formats: Iterable[str] | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    host_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE_FILE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    api_call_fn: Callable | None = None,
    overrides_path: str | Path = DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = DEFAULT_PROVIDER_FILE,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    enforce_current_sources: bool = True,
) -> dict[str, Any]:
    """Read-only discovery and local render for all or selected formats."""
    requested_formats = _normalize_formats(formats)
    data = load_generated_expansion(
        expanded_list_path,
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
        expected_artifact_sha256=expected_candidate_artifact_sha256,
        expected_sidecar_sha256=expected_candidate_sidecar_sha256,
        enforce_current_sources=enforce_current_sources,
    )
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    selectors = load_template_selectors(selectors_file)
    discovered = discover_templates(
        panel, selectors=selectors, formats=requested_formats, api_call_fn=api_call_fn
    )
    plan = build_plan(
        panel,
        data,
        discovered,
        formats=requested_formats,
        sidecar_file=sidecar_file,
        host_state_file=host_state_file,
        xray_proxy_tag=load_xray_proxy_tag(selectors_file),
        api_call_fn=api_call_fn,
    )
    return plan.summary()


def apply_client_whitelist(
    expanded_list_path: str | Path,
    *,
    confirmed: bool = False,
    formats: Iterable[str] | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    lifecycle_state_file: str | Path | None = None,
    host_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE_FILE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
    before_apply_check: Callable[[], None] | None = None,
    overrides_path: str | Path = DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = DEFAULT_PROVIDER_FILE,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    enforce_current_sources: bool = True,
) -> dict[str, Any]:
    """Compatibility API routed through the typed Client Whitelist action registry."""
    if confirmed is not True:
        raise WhitelistApplyCancelled(
            "apply requires explicit operator confirmation; preview is read-only"
        )
    from routing import client_whitelist_lifecycle
    from routing import client_whitelist_actions as actions

    requested_formats = _normalize_formats(formats)
    if lifecycle_state_file is None:
        if (
            Path(state_file).expanduser().absolute()
            == Path(remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE).expanduser().absolute()
        ):
            lifecycle_state_file = client_whitelist_lifecycle.DEFAULT_STATE_FILE
        else:
            lifecycle_state_file = (
                Path(state_file).expanduser().absolute().parent
                / "client-whitelist-lifecycle.json"
            )

    try:
        preview = actions.dispatch(
            "routing.clientwhitelist.enable",
            "preview",
            expanded_list_path=expanded_list_path,
            formats=list(requested_formats),
            scope_mode="EXPLICIT_API_FORMAT_SCOPE",
            client_whitelist_state_file=state_file,
            host_inspector_state_file=host_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            lifecycle_state_file=lifecycle_state_file,
            template_api_call_fn=api_call_fn,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            enforce_current_sources=enforce_current_sources,
        )
        if preview.get("status") != "READY":
            raise WhitelistAPIError(
                "Client Whitelist action preview is not READY: "
                + str(preview.get("status", "UNKNOWN"))
            )

        result = actions.dispatch(
            "routing.clientwhitelist.enable",
            "apply",
            confirmed=True,
            action_plan=preview["action_plan"],
            expected_plan_sha256=preview["plan_sha256"],
            expanded_list_path=expanded_list_path,
            formats=list(requested_formats),
            scope_mode="EXPLICIT_API_FORMAT_SCOPE",
            client_whitelist_state_file=state_file,
            host_inspector_state_file=host_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            lifecycle_state_file=lifecycle_state_file,
            backup_dir=backup_dir,
            template_api_call_fn=api_call_fn,
            before_apply_check=before_apply_check,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            enforce_current_sources=enforce_current_sources,
        )
    except actions.ClientWhitelistDispatchError as exc:
        raise WhitelistAPIError(str(exc)) from exc

    typed = result.get("action_result", {})
    if typed.get("status") != "verified":
        diagnostic = result.get("error") or typed.get("message")
        raise WhitelistAPIError(
            str(diagnostic or "Client Whitelist Lifecycle did not verify the apply result")
        )

    template_result = result.get("template_apply", {})
    return {
        **template_result,
        "applied": bool(template_result.get("applied")),
        "changed_templates": result.get("changed_templates", template_result.get("changed_templates", 0)),
        "lifecycle": {
            "status": result.get("status"),
            "scope_mode": result.get("scope_mode"),
            "state_file": result.get("state_file"),
        },
        "action_id": result.get("action_id"),
        "operation_id": result.get("operation_id"),
        "action_result": typed,
    }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Manage Remnawave Client Whitelist API discovery, preview, apply and rollback.",
        "Управление обнаружением шаблонов Remnawave, предпросмотром, применением и откатом Client Whitelist.",
    ))
    parser.add_argument("action", choices=("preview", "apply", "inspect-xray", "inspect-client-xray", "list-templates", "select-templates", "host-binding-preview", "host-binding-apply"))
    parser.add_argument(
        "--expanded-list",
        required=False,
        help=_operator_text("verified generated list and adjacent provenance sidecar (preview/apply only)", "проверенный сгенерированный список и соседний файл provenance (только preview/apply)"),
    )
    parser.add_argument("--state-file", default=str(remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE))
    parser.add_argument("--host-state-file", default=str(DEFAULT_HOST_INSPECTOR_STATE_FILE))
    parser.add_argument("--selectors-file", default=str(DEFAULT_SELECTORS_FILE))
    parser.add_argument("--sidecar-file", default=str(DEFAULT_SIDECAR_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    parser.add_argument("--config-profile-uuid")
    parser.add_argument("--expected-plan-sha256")
    args = parser.parse_args(argv)
    try:
        if args.action == "list-templates":
            result = list_template_candidates(
                state_file=args.state_file,
                selectors_file=args.selectors_file,
            )
        elif args.action == "select-templates":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise WhitelistApplyCancelled(_operator_text("select-templates requires an interactive TTY", "select-templates требует интерактивного терминала"))
            result = configure_template_selectors_interactive(
                state_file=args.state_file,
                selectors_file=args.selectors_file,
            )
        elif args.action in {"inspect-xray", "inspect-client-xray"}:
            result = inspect_xray_template(
                state_file=args.state_file,
                host_state_file=args.host_state_file,
                selectors_file=args.selectors_file,
            )
        elif args.action in {"host-binding-preview", "host-binding-apply"}:
            if not args.config_profile_uuid:
                raise WhitelistAPIError("--config-profile-uuid is required for Xray Host binding")
            from routing.whitelist import host_binding
            if args.action == "host-binding-preview":
                result = host_binding.preview(
                    args.config_profile_uuid,
                    state_file=args.state_file,
                    selectors_file=args.selectors_file,
                )
            else:
                if not (sys.stdin.isatty() and sys.stdout.isatty()):
                    raise WhitelistApplyCancelled("host-binding-apply requires an interactive TTY")
                live_preview = host_binding.preview(
                    args.config_profile_uuid,
                    state_file=args.state_file,
                    selectors_file=args.selectors_file,
                )
                print(_operator_text(
                    "Review the exact Xray Host binding plan below. No Panel changes have been made yet.",
                    "Проверь точный план привязки Xray Host ниже. Изменения в Panel ещё не вносились."
                ))
                print(json.dumps(live_preview, ensure_ascii=False, indent=2))
                if args.expected_plan_sha256 and args.expected_plan_sha256 != live_preview["plan_sha256"]:
                    raise WhitelistAPIError("Xray Host binding plan changed after the earlier preview; rerun preview")
                print(_operator_text(
                    "A private before-image backup, stale-state checks, PATCH read-back and compensating rollback will run.",
                    "Будут созданы закрытые резервные копии, проверено отсутствие устаревших изменений, выполнен PATCH с read-back и компенсирующий rollback."
                ))
                answer = input(_operator_text("Type APPLY to continue: ", "Введи APPLY для продолжения: ")).strip()
                result = host_binding.apply(
                    args.config_profile_uuid,
                    confirmed=(answer == "APPLY"),
                    expected_plan_sha256=live_preview["plan_sha256"],
                    state_file=args.state_file,
                    selectors_file=args.selectors_file,
                    backup_dir=args.backup_dir,
                )
        elif args.action == "preview":
            if not args.expanded_list:
                raise WhitelistAPIError(_operator_text("--expanded-list is required for preview", "Для preview необходимо указать --expanded-list."))
            result = preview_client_whitelist(
                args.expanded_list,
                state_file=args.state_file,
                host_state_file=args.host_state_file,
                selectors_file=args.selectors_file,
                sidecar_file=args.sidecar_file,
            )
        else:
            if not args.expanded_list:
                raise WhitelistAPIError(_operator_text("--expanded-list is required for apply", "Для apply необходимо указать --expanded-list."))
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise WhitelistApplyCancelled(_operator_text("apply requires an interactive TTY", "Для применения требуется интерактивный терминал."))
            print(_operator_text("This will PATCH the five discovered Remnawave Subscription Templates.", "Будут изменены через PATCH пять обнаруженных Subscription Templates Remnawave."))
            print(_operator_text("A private backup and read-back verification will be performed.", "Перед изменением будет создана закрытая резервная копия и выполнена проверка чтением обратно."))
            answer = input(_operator_text("Type APPLY to continue: ", "Введи APPLY, чтобы продолжить: ")).strip()
            result = apply_client_whitelist(
                args.expanded_list,
                confirmed=(answer == "APPLY"),
                state_file=args.state_file,
                host_state_file=args.host_state_file,
                selectors_file=args.selectors_file,
                sidecar_file=args.sidecar_file,
                backup_dir=args.backup_dir,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (
        WhitelistAPIError,
        WhitelistApplyCancelled,
        RendererError,
        DLCExpansionError,
        remnawave_api.RemnawaveAPIError,
    ) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(_operator_text("INFO: operation cancelled; no further changes requested.", "ИНФО: операция отменена; дальнейшие изменения не запрашивались."), file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
