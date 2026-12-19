#!/usr/bin/env python3
"""No-follow, destination-local publication for existing Restore file targets.

The primitive never creates missing targets and never applies archive metadata.
The caller journals apply_intent before preparing a destination-local swap,
apply_ready only after this module's read-back verification, and applied only
after an independent destination read-back. Uncertain entries are retained.
"""
from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import re
import stat
from typing import Any, Callable

from backup_archive import MAX_SINGLE_FILE_BYTES

OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
CHUNK_SIZE = 1024 * 1024
RENAME_EXCHANGE = 2
RESOURCE_IDENTITY_FIELDS = (
    "device", "inode", "mode", "uid", "gid", "nlink",
    "size", "mtime_ns", "ctime_ns",
)
STABLE_FILE_FIELDS = (
    "device", "inode", "mode", "uid", "gid", "nlink",
    "size", "mtime_ns",
)
STABLE_PARENT_FIELDS = ("device", "inode", "mode", "uid", "gid")


class RestorePublicationError(RuntimeError):
    """Publication could not be proven safe; existing evidence is preserved."""


def resource_temp_name(operation_id: str, resource_index: int) -> str:
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestorePublicationError("invalid Restore operation_id")
    if (
        not isinstance(resource_index, int)
        or isinstance(resource_index, bool)
        or resource_index < 0
        or resource_index > 999999
    ):
        raise RestorePublicationError("invalid Restore resource index")
    return f".sd-restore-{operation_id}-r{resource_index:06d}.swap"


def _basename(value: str, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or "/" in value
        or "\\" in value
        or "\x00" in value
    ):
        raise RestorePublicationError(f"{label} must be a single safe path component")
    return value


def _identity(st: os.stat_result) -> dict[str, int]:
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
        "nlink": st.st_nlink,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
    }


def _same_object(actual: dict[str, int], expected: dict[str, int] | None) -> bool:
    return (
        isinstance(expected, dict)
        and all(actual.get(key) == expected.get(key) for key in STABLE_FILE_FIELDS)
    )


def _same_parent(actual: os.stat_result, expected: dict[str, int] | None) -> bool:
    return (
        isinstance(expected, dict)
        and all(
            (
                actual.st_dev if key == "device"
                else actual.st_ino if key == "inode"
                else stat.S_IMODE(actual.st_mode) if key == "mode"
                else actual.st_uid if key == "uid"
                else actual.st_gid
            ) == expected.get(key)
            for key in STABLE_PARENT_FIELDS
        )
    )


def _signature(st: os.stat_result) -> tuple[int, ...]:
    return (
        st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
        st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
    )


def _require_exclusive_file_writer(identity: dict[str, int]) -> None:
    """Require DAC to exclude other unprivileged UIDs from in-place writes."""
    _validate_identity_record(identity, "destination before_identity")
    if identity["uid"] != os.geteuid():
        raise RestorePublicationError(
            "destination file is not owned by the Restore effective user"
        )
    if identity["mode"] & 0o022:
        raise RestorePublicationError(
            "destination file is group/world-writable and outside the exclusive Restore namespace"
        )


def _validate_identity_record(value: Any, label: str) -> None:
    if not isinstance(value, dict) or set(value) != set(RESOURCE_IDENTITY_FIELDS):
        raise RestorePublicationError(f"{label} must contain the complete resource identity")
    for key in RESOURCE_IDENTITY_FIELDS:
        item = value.get(key)
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            raise RestorePublicationError(f"{label}.{key} is invalid")


def _hash_fd(fd: int, expected_size: int, label: str) -> str:
    if (
        not isinstance(expected_size, int)
        or isinstance(expected_size, bool)
        or expected_size < 0
        or expected_size > MAX_SINGLE_FILE_BYTES
    ):
        raise RestorePublicationError(f"{label} has an unsupported size")
    digest = hashlib.sha256()
    offset = 0
    while offset < expected_size:
        chunk = os.pread(fd, min(CHUNK_SIZE, expected_size - offset), offset)
        if not chunk:
            raise RestorePublicationError(f"{label} was truncated while hashing")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(fd, 1, expected_size):
        raise RestorePublicationError(f"{label} grew while hashing")
    return digest.hexdigest()


def _require_trusted_path_directory(directory_st: os.stat_result, label: str) -> None:
    """Reject ancestors another unprivileged UID can rename or replace.

    The owner of each path component must be root or the Restore UID. A
    group/other-writable ancestor is accepted only with the sticky bit, whose
    rename/unlink restriction protects child entries owned by root/Restore.
    This does not protect against root or another process with the same UID.
    """
    if not stat.S_ISDIR(directory_st.st_mode):
        raise RestorePublicationError(f"{label} is not a real directory")
    if directory_st.st_uid not in (0, os.geteuid()):
        raise RestorePublicationError(
            f"{label} is owned by an identity outside the trusted root/Restore principals"
        )
    mode = stat.S_IMODE(directory_st.st_mode)
    if mode & 0o022 and not (directory_st.st_mode & stat.S_ISVTX):
        raise RestorePublicationError(
            f"{label} is group/world-writable without sticky-directory protection"
        )


def _open_absolute_parent(parent_path: str) -> int:
    if (
        not isinstance(parent_path, str)
        or not parent_path.startswith("/")
        or parent_path == "/"
        or "\x00" in parent_path
        or "\\" in parent_path
        or os.path.normpath(parent_path) != parent_path
    ):
        raise RestorePublicationError("destination parent path is not a canonical absolute non-root path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current_fd = os.open("/", flags)
    try:
        _require_trusted_path_directory(os.fstat(current_fd), "destination path root")
        for component in parent_path.split("/")[1:]:
            if not component or component in (".", ".."):
                raise RestorePublicationError("destination parent path contains an unsafe component")
            child_fd = os.open(component, flags, dir_fd=current_fd)
            try:
                _require_trusted_path_directory(
                    os.fstat(child_fd), f"destination path ancestor {component!r}"
                )
            except Exception:
                os.close(child_fd)
                raise
            os.close(current_fd)
            current_fd = child_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _parent_path_matches(
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
) -> bool:
    try:
        path_fd = _open_absolute_parent(parent_path)
    except (OSError, RestorePublicationError):
        return False
    try:
        opened = os.fstat(path_fd)
        pinned = os.fstat(parent_fd)
        return (
            stat.S_ISDIR(opened.st_mode)
            and _same_parent(opened, expected_parent_identity)
            and opened.st_dev == pinned.st_dev
            and opened.st_ino == pinned.st_ino
        )
    finally:
        os.close(path_fd)


def _require_safe_parent(
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
) -> os.stat_result:
    parent_st = os.fstat(parent_fd)
    if not stat.S_ISDIR(parent_st.st_mode):
        raise RestorePublicationError("pinned destination parent is not a directory")
    if parent_st.st_dev != expected_parent_identity.get("device"):
        raise RestorePublicationError("destination parent device differs from the immutable plan")
    if parent_st.st_uid != os.geteuid():
        raise RestorePublicationError("destination parent is not owned by the Restore effective user")
    if stat.S_IMODE(parent_st.st_mode) & 0o022:
        raise RestorePublicationError("destination parent is group/world-writable")
    if not _same_parent(parent_st, expected_parent_identity):
        raise RestorePublicationError("pinned destination parent differs from its immutable identity")
    if not _parent_path_matches(parent_fd, parent_path, expected_parent_identity):
        raise RestorePublicationError("destination parent path no longer resolves to the pinned directory")
    return parent_st


def open_staged_regular_file(staging_root_fd: int, relative_path: str) -> int:
    """Open one staged regular file without following any path component."""
    if (
        not isinstance(relative_path, str)
        or not relative_path
        or relative_path.startswith("/")
        or "\x00" in relative_path
        or "\\" in relative_path
        or any(part in ("", ".", "..") for part in relative_path.split("/"))
    ):
        raise RestorePublicationError("staged member path is not canonical and relative")
    root_st = os.fstat(staging_root_fd)
    if (
        not stat.S_ISDIR(root_st.st_mode)
        or root_st.st_uid != os.geteuid()
        or stat.S_IMODE(root_st.st_mode) != 0o700
    ):
        raise RestorePublicationError("staging root is not an owned mode-0700 directory")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current_fd = os.dup(staging_root_fd)
    try:
        parts = relative_path.split("/")
        for component in parts[:-1]:
            try:
                child_fd = os.open(component, flags, dir_fd=current_fd)
            except OSError as exc:
                raise RestorePublicationError(
                    f"cannot safely open staged directory component {component!r}: {exc}"
                ) from exc
            child_st = os.fstat(child_fd)
            if (
                not stat.S_ISDIR(child_st.st_mode)
                or child_st.st_dev != root_st.st_dev
                or child_st.st_uid != os.geteuid()
                or stat.S_IMODE(child_st.st_mode) != 0o700
            ):
                os.close(child_fd)
                raise RestorePublicationError("staged parent is not a private owned directory")
            os.close(current_fd)
            current_fd = child_fd

        try:
            file_fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=current_fd,
            )
        except OSError as exc:
            raise RestorePublicationError(
                f"cannot safely open staged regular file {parts[-1]!r}: {exc}"
            ) from exc
        file_st = os.fstat(file_fd)
        if (
            not stat.S_ISREG(file_st.st_mode)
            or file_st.st_dev != root_st.st_dev
            or file_st.st_uid != os.geteuid()
            or stat.S_IMODE(file_st.st_mode) != 0o600
            or file_st.st_nlink != 1
            or file_st.st_size > MAX_SINGLE_FILE_BYTES
        ):
            os.close(file_fd)
            raise RestorePublicationError("staged file is not a private single-link regular file")
        visible_st = os.stat(parts[-1], dir_fd=current_fd, follow_symlinks=False)
        if _signature(visible_st) != _signature(file_st):
            os.close(file_fd)
            raise RestorePublicationError("staged file was replaced while opening")
        return file_fd
    finally:
        os.close(current_fd)


def _read_regular_at(parent_fd: int, name: str) -> dict[str, Any]:
    try:
        visible_before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return {"state": "absent"}
    except OSError as exc:
        return {"state": "unsafe", "reason": f"cannot lstat {name}: {exc}"}

    if not stat.S_ISREG(visible_before.st_mode):
        return {"state": "unsafe", "reason": f"{name} is not a regular file"}
    if visible_before.st_nlink != 1:
        return {"state": "unsafe", "reason": f"{name} has a hardlink count other than one"}
    if visible_before.st_size < 0 or visible_before.st_size > MAX_SINGLE_FILE_BYTES:
        return {"state": "unsafe", "reason": f"{name} exceeds the supported file size"}

    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        return {"state": "unsafe", "reason": f"cannot open {name} without following links: {exc}"}
    try:
        opened = os.fstat(fd)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or _signature(opened) != _signature(visible_before)
        ):
            return {"state": "unsafe", "reason": f"{name} changed while opening"}
        digest = _hash_fd(fd, opened.st_size, name)
        after = os.fstat(fd)
        visible_after = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            _signature(after) != _signature(opened)
            or _signature(visible_after) != _signature(opened)
        ):
            return {"state": "unsafe", "reason": f"{name} changed or was replaced while hashing"}
        return {"state": "regular", "identity": _identity(after), "sha256": digest}
    except (OSError, RestorePublicationError) as exc:
        return {"state": "unsafe", "reason": str(exc)}
    finally:
        os.close(fd)


def prepare_destination_file(
    staged_file_fd: int,
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
    operation_id: str,
    resource_index: int,
    *,
    target_name: str,
    before_identity: dict[str, int],
    before_sha256: str,
    after_sha256: str,
    expected_size: int,
    fault_hook: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Copy verified staged bytes into a destination-local private swap file.

    This supports existing regular single-link targets only. It preserves the
    target's owner/group/mode; it never consumes archive metadata. The caller
    must have durably appended apply_intent before calling. Any partial temp
    file is retained on error and therefore remains explicitly recoverable.
    """
    target_name = _basename(target_name, "target name")
    temporary_name = resource_temp_name(operation_id, resource_index)
    _validate_identity_record(before_identity, "before_identity")
    _require_exclusive_file_writer(before_identity)
    if not re.fullmatch(r"[0-9a-f]{64}", before_sha256):
        raise RestorePublicationError("before-state SHA-256 is malformed")
    if not re.fullmatch(r"[0-9a-f]{64}", after_sha256):
        raise RestorePublicationError("expected after-state SHA-256 is malformed")
    if (
        not isinstance(expected_size, int)
        or isinstance(expected_size, bool)
        or expected_size < 0
        or expected_size > MAX_SINGLE_FILE_BYTES
    ):
        raise RestorePublicationError("expected destination file size is invalid")
    if before_identity["mode"] & 0o7000:
        raise RestorePublicationError("existing target has special permission bits; metadata preservation is blocked")

    parent_st = _require_safe_parent(parent_fd, parent_path, expected_parent_identity)
    before = _read_regular_at(parent_fd, target_name)
    if (
        before["state"] != "regular"
        or not _same_object(before["identity"], before_identity)
        or before["sha256"] != before_sha256
    ):
        raise RestorePublicationError("destination target changed after Observe/Plan; no swap file was created")

    stage_before = os.fstat(staged_file_fd)
    if (
        not stat.S_ISREG(stage_before.st_mode)
        or stage_before.st_uid != os.geteuid()
        or stat.S_IMODE(stage_before.st_mode) != 0o600
        or stage_before.st_nlink != 1
        or stage_before.st_size != expected_size
    ):
        raise RestorePublicationError("staged source identity/metadata differs from the verified stage contract")
    source_digest = _hash_fd(staged_file_fd, expected_size, "staged source")
    stage_after = os.fstat(staged_file_fd)
    if _signature(stage_after) != _signature(stage_before) or source_digest != after_sha256:
        raise RestorePublicationError("staged source changed or differs from the confirmed archive digest")

    # The operation-specific name is created in the exact pinned destination
    # parent; O_EXCL ensures an existing or attacker-created name is preserved.
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        destination_fd = os.open(temporary_name, flags, 0o600, dir_fd=parent_fd)
    except OSError as exc:
        raise RestorePublicationError(f"cannot create destination-local swap file: {exc}") from exc

    try:
        digest = hashlib.sha256()
        offset = 0
        while offset < expected_size:
            chunk = os.pread(staged_file_fd, min(CHUNK_SIZE, expected_size - offset), offset)
            if not chunk:
                raise RestorePublicationError("staged source was truncated during destination copy")
            digest.update(chunk)
            view = memoryview(chunk)
            while view:
                if fault_hook is not None:
                    fault_hook("before_copy_write", offset, expected_size)
                written = os.write(destination_fd, view)
                if written <= 0:
                    raise RestorePublicationError("short write while preparing destination-local swap file")
                view = view[written:]
                if fault_hook is not None:
                    fault_hook("after_copy_write", offset + (len(chunk) - len(view)), expected_size)
            offset += len(chunk)
            if fault_hook is not None:
                fault_hook("after_copy_chunk", offset, expected_size)
        if fault_hook is not None:
            fault_hook("after_copy_before_fsync", expected_size, expected_size)
        if digest.hexdigest() != after_sha256:
            raise RestorePublicationError("destination-local copy digest differs from the archive plan")

        # Ownership is inherited from the existing destination object, not the
        # archive or staging file. chown precedes chmod because chown may clear
        # special mode bits on some platforms.
        try:
            os.fchown(destination_fd, before_identity["uid"], before_identity["gid"])
        except OSError as exc:
            raise RestorePublicationError(
                f"cannot preserve existing destination owner/group: {exc}"
            ) from exc
        os.fchmod(destination_fd, before_identity["mode"])
        if fault_hook is not None:
            fault_hook("before_file_fsync", expected_size, expected_size)
        os.fsync(destination_fd)
        if fault_hook is not None:
            fault_hook("after_file_fsync", expected_size, expected_size)

        copied_st = os.fstat(destination_fd)
        if (
            not stat.S_ISREG(copied_st.st_mode)
            or copied_st.st_nlink != 1
            or copied_st.st_uid != before_identity["uid"]
            or copied_st.st_gid != before_identity["gid"]
            or stat.S_IMODE(copied_st.st_mode) != before_identity["mode"]
            or copied_st.st_size != expected_size
            or _hash_fd(destination_fd, expected_size, "destination-local swap") != after_sha256
        ):
            raise RestorePublicationError("destination-local swap failed owner/mode/size/read-back verification")
        if fault_hook is not None:
            fault_hook("before_parent_fsync", expected_size, expected_size)
        os.fsync(parent_fd)
        if fault_hook is not None:
            fault_hook("after_parent_fsync", expected_size, expected_size)
        prepared_identity = _identity(copied_st)

        # Recheck both the pinned parent name and the original target after the
        # copy. If an external actor changed either, keep the swap and refuse
        # to report PREPARED.
        if not _parent_path_matches(parent_fd, parent_path, expected_parent_identity):
            raise RestorePublicationError("destination parent path changed during swap preparation")
        target_after_copy = _read_regular_at(parent_fd, target_name)
        if (
            target_after_copy["state"] != "regular"
            or not _same_object(target_after_copy["identity"], before_identity)
            or target_after_copy["sha256"] != before_sha256
        ):
            raise RestorePublicationError("destination target changed during swap preparation; partial evidence retained")
        temporary_after_copy = _read_regular_at(parent_fd, temporary_name)
        if (
            temporary_after_copy["state"] != "regular"
            or not _same_object(temporary_after_copy["identity"], prepared_identity)
            or temporary_after_copy["sha256"] != after_sha256
        ):
            raise RestorePublicationError("destination swap was replaced during read-back; evidence retained")
        parent_after = os.fstat(parent_fd)
        return {
            "classification": "prepared",
            "temporary_name": temporary_name,
            "expected_identity": prepared_identity,
            "observed_identity": target_after_copy["identity"],
            "counterpart_identity": None,
            "parent_identity": _identity(parent_after),
            "before_sha256": before_sha256,
            "after_sha256": after_sha256,
            "expected_size": expected_size,
            "archive_metadata_applied": False,
        }
    finally:
        os.close(destination_fd)


def classify_file_exchange(
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
    target_name: str,
    temporary_name: str,
    *,
    before_state: str,
    before_identity: dict[str, int] | None,
    before_sha256: str | None,
    expected_identity: dict[str, int] | None,
    after_sha256: str,
    expected_size: int,
) -> dict[str, Any]:
    """Read-only classification of target and swap without deleting anything."""
    target_name = _basename(target_name, "target name")
    temporary_name = _basename(temporary_name, "temporary name")
    _require_safe_parent(parent_fd, parent_path, expected_parent_identity)

    target = _read_regular_at(parent_fd, target_name)
    temporary = _read_regular_at(parent_fd, temporary_name)
    evidence: dict[str, Any] = {
        "target": target,
        "temporary": temporary,
        "parent_identity": _identity(os.fstat(parent_fd)),
        "parent_path_bound": _parent_path_matches(parent_fd, parent_path, expected_parent_identity),
    }
    if target["state"] == "unsafe" or temporary["state"] == "unsafe":
        evidence["classification"] = "conflict"
        evidence["reason"] = target.get("reason") or temporary.get("reason")
        return evidence
    if not evidence["parent_path_bound"]:
        evidence["classification"] = "conflict"
        evidence["reason"] = "destination parent path no longer resolves to the pinned directory"
        return evidence

    if before_state in ("absent", "absent-parent"):
        evidence["classification"] = (
            "absent_unchanged"
            if target["state"] == "absent" and temporary["state"] == "absent"
            else "external_change"
        )
        return evidence
    if before_state != "present" or not isinstance(before_identity, dict):
        raise RestorePublicationError("invalid confirmed pre-state for destination file")

    target_before = (
        target["state"] == "regular"
        and _same_object(target["identity"], before_identity)
        and target.get("sha256") == before_sha256
    )
    temporary_before = (
        temporary["state"] == "regular"
        and _same_object(temporary["identity"], before_identity)
        and temporary.get("sha256") == before_sha256
    )
    target_after = (
        target["state"] == "regular"
        and expected_identity is not None
        and _same_object(target["identity"], expected_identity)
        and target.get("sha256") == after_sha256
        and target["identity"]["size"] == expected_size
    )
    temporary_after = (
        temporary["state"] == "regular"
        and expected_identity is not None
        and _same_object(temporary["identity"], expected_identity)
        and temporary.get("sha256") == after_sha256
        and temporary["identity"]["size"] == expected_size
    )

    if target_before and temporary["state"] == "absent":
        evidence["classification"] = "not_applied"
    elif target_before and temporary_after:
        evidence["classification"] = "prepared"
    elif target_before and temporary["state"] == "regular" and expected_identity is None:
        evidence["classification"] = "partial"
        evidence["reason"] = "operation swap exists before durable apply_ready identity was recorded"
    elif target_before and temporary["state"] == "regular":
        evidence["classification"] = "conflict"
        evidence["reason"] = "swap entry is not the expected prepared replacement"
    elif target_after and temporary_before:
        evidence["classification"] = "applied"
    elif target_after and temporary["state"] == "absent":
        evidence["classification"] = "partial"
        evidence["reason"] = "published target exists but its before-state peer is missing"
    else:
        evidence["classification"] = "conflict"
        evidence["reason"] = "destination and swap entries do not match a known transaction state"
    return evidence


def _rename_exchange(parent_fd: int, first_name: str, second_name: str) -> None:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = libc.renameat2
    except (OSError, AttributeError) as exc:
        raise RestorePublicationError("atomic renameat2(RENAME_EXCHANGE) is unavailable") from exc
    renameat2.argtypes = (
        ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint,
    )
    renameat2.restype = ctypes.c_int
    result = renameat2(
        parent_fd, os.fsencode(first_name),
        parent_fd, os.fsencode(second_name),
        RENAME_EXCHANGE,
    )
    if result != 0:
        error_number = ctypes.get_errno()
        if error_number in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.EXDEV):
            raise RestorePublicationError(
                f"atomic descriptor-relative exchange is unsupported: {os.strerror(error_number)}"
            )
        raise OSError(error_number, os.strerror(error_number), f"{first_name} <-> {second_name}")


def exchange_prepared_file(
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
    target_name: str,
    temporary_name: str,
    *,
    before_state: str,
    before_identity: dict[str, int],
    before_sha256: str,
    expected_identity: dict[str, int],
    after_sha256: str,
    expected_size: int,
) -> dict[str, Any]:
    """Atomically exchange a prepared destination-local file with its target."""
    if before_state != "present":
        raise RestorePublicationError("publication of absent targets is disabled pending an explicit metadata policy")
    first = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if first["classification"] == "applied":
        return {"classification": "applied", "already_applied": True, "evidence": first}
    if first["classification"] != "prepared":
        raise RestorePublicationError(
            f"publication refused because observed state is {first['classification']}"
        )
    second = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if (
        second["classification"] != "prepared"
        or second["target"].get("identity") != first["target"].get("identity")
        or second["temporary"].get("identity") != first["temporary"].get("identity")
    ):
        raise RestorePublicationError("destination or swap changed during publication preflight")

    _rename_exchange(parent_fd, target_name, temporary_name)
    os.fsync(parent_fd)
    after = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if after["classification"] != "applied":
        return {
            "classification": "recovery_required",
            "already_applied": False,
            "pre_state": second,
            "post_state": after,
            "unexpected_state_preserved": True,
        }
    return {
        "classification": "applied",
        "already_applied": False,
        "pre_state": second,
        "post_state": after,
        "target_identity": after["target"]["identity"],
        "counterpart_identity": after["temporary"]["identity"],
        "parent_path_bound": after["parent_path_bound"],
    }


def rollback_file_exchange(
    parent_fd: int,
    parent_path: str,
    expected_parent_identity: dict[str, int],
    target_name: str,
    temporary_name: str,
    *,
    before_state: str,
    before_identity: dict[str, int] | None,
    before_sha256: str | None,
    expected_identity: dict[str, int] | None,
    after_sha256: str,
    expected_size: int,
) -> dict[str, Any]:
    """Idempotently restore the before-state using only a proven exchange pair."""
    state = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if state["classification"] == "absent_unchanged":
        return {"classification": "rolled_back", "already_rolled_back": True, "evidence": state}
    if state["classification"] in ("not_applied", "prepared"):
        return {
            "classification": "rolled_back",
            "already_rolled_back": True,
            "evidence": state,
            "swap_retained": state["temporary"]["state"] == "regular",
        }
    if state["classification"] != "applied":
        raise RestorePublicationError(
            f"rollback refused because observed state is {state['classification']}; no entry was removed"
        )
    confirmation = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if (
        confirmation["classification"] != "applied"
        or confirmation["target"].get("identity") != state["target"].get("identity")
        or confirmation["temporary"].get("identity") != state["temporary"].get("identity")
    ):
        raise RestorePublicationError("destination or swap changed during rollback preflight")

    _rename_exchange(parent_fd, target_name, temporary_name)
    os.fsync(parent_fd)
    after = classify_file_exchange(
        parent_fd, parent_path, expected_parent_identity,
        target_name, temporary_name,
        before_state=before_state,
        before_identity=before_identity,
        before_sha256=before_sha256,
        expected_identity=expected_identity,
        after_sha256=after_sha256,
        expected_size=expected_size,
    )
    if after["classification"] != "prepared":
        return {
            "classification": "recovery_required",
            "already_rolled_back": False,
            "pre_state": confirmation,
            "post_state": after,
            "unexpected_state_preserved": True,
        }
    return {
        "classification": "rolled_back",
        "already_rolled_back": False,
        "pre_state": confirmation,
        "post_state": after,
        "target_identity": after["target"]["identity"],
        "counterpart_identity": after["temporary"]["identity"],
        "parent_path_bound": after["parent_path_bound"],
    }
