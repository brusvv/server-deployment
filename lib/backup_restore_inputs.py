#!/usr/bin/env python3
"""Durable, operation-scoped copies of Restore inputs for restart rediscovery.

The directory is private and created before restore_started is journaled. Its
expected identity and file digests are recorded in that first journal event;
the files themselves are published only after the record is durable. A crash
therefore leaves either an explicitly journaled incomplete bundle or an
unreferenced private directory. Neither case is auto-cleaned.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from typing import Any

from backup_archive import MAX_ARCHIVE_BYTES, inspect_archive_fd

OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
INPUTS_PREFIX = ".sd-restore-inputs-"
MAX_PLAN_BYTES = 64 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
IDENTITY_FIELDS = ("device", "inode", "mode", "uid", "gid")


class RestoreInputsError(RuntimeError):
    """Durable Restore input evidence is missing, stale or unsafe."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _archive_members_match_plan(manifest: dict[str, Any], plan: dict[str, Any]) -> bool:
    members = manifest.get("members")
    resources = plan.get("resources")
    if not isinstance(members, list) or not isinstance(resources, list) or len(members) != len(resources):
        return False
    for member, resource in zip(members, resources):
        if not isinstance(member, dict) or not isinstance(resource, dict):
            return False
        if (
            member.get("path") != resource.get("path")
            or member.get("type") != resource.get("type")
            or member.get("size") != resource.get("expected_size")
            or member.get("content_sha256") != resource.get("expected_sha256")
        ):
            return False
    return True


def _same_file_signature(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mode == right.st_mode
        and left.st_uid == right.st_uid
        and left.st_gid == right.st_gid
        and left.st_nlink == right.st_nlink
        and left.st_size == right.st_size
        and left.st_mtime_ns == right.st_mtime_ns
        and left.st_ctime_ns == right.st_ctime_ns
    )


def _stat_identity(st: os.stat_result) -> dict[str, int]:
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
    }


def _identity_is_private(value: Any, label: str) -> dict[str, int]:
    if not isinstance(value, dict) or set(value) != set(IDENTITY_FIELDS):
        raise RestoreInputsError(f"{label} identity is malformed")
    result: dict[str, int] = {}
    for key in IDENTITY_FIELDS:
        item = value.get(key)
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            raise RestoreInputsError(f"{label} identity has invalid {key}")
        result[key] = item
    if result["inode"] == 0 or result["mode"] != 0o700 or result["uid"] != os.geteuid():
        raise RestoreInputsError(f"{label} is not a private effective-user-owned directory")
    return result


def describe_restore_inputs(archive_fd: int, plan: dict[str, Any]) -> dict[str, Any]:
    """Compute immutable input metadata before recording restore_started."""
    if not isinstance(plan, dict) or plan.get("schema") != 1 or plan.get("apply_ready") is not False:
        raise RestoreInputsError("only a schema-1 read-only Restore plan can be persisted")
    operation_id = plan.get("operation_id")
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreInputsError("invalid Restore operation_id")
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    plan_digest = plan.get("plan_sha256")
    if not isinstance(plan_digest, str) or not SHA256_RE.fullmatch(plan_digest):
        raise RestoreInputsError("Restore plan digest is missing or malformed")
    plan_bytes = _canonical_json(plan)
    if _sha256(_canonical_json(unsigned)) != plan_digest:
        raise RestoreInputsError("Restore plan digest does not match canonical plan content")
    if len(plan_bytes) <= 0 or len(plan_bytes) > MAX_PLAN_BYTES:
        raise RestoreInputsError("canonical Restore plan exceeds the durable input limit")

    archive = plan.get("archive")
    if not isinstance(archive, dict):
        raise RestoreInputsError("Restore plan has no archive identity")
    expected_archive_sha = archive.get("sha256")
    expected_archive_size = archive.get("size")
    if not isinstance(expected_archive_sha, str) or not SHA256_RE.fullmatch(expected_archive_sha):
        raise RestoreInputsError("Restore plan has an invalid archive digest")
    if (
        not isinstance(expected_archive_size, int)
        or isinstance(expected_archive_size, bool)
        or expected_archive_size <= 0
        or expected_archive_size > MAX_ARCHIVE_BYTES
    ):
        raise RestoreInputsError("Restore plan has an invalid archive size")

    try:
        before = os.fstat(archive_fd)
    except OSError as exc:
        raise RestoreInputsError(f"cannot inspect opened source archive: {exc}") from exc
    planned_metadata = {
        "device": before.st_dev,
        "inode": before.st_ino,
        "size": before.st_size,
        "mode": stat.S_IMODE(before.st_mode),
        "uid": before.st_uid,
        "gid": before.st_gid,
        "nlink": before.st_nlink,
        "mtime_ns": before.st_mtime_ns,
        "ctime_ns": before.st_ctime_ns,
    }
    expected_metadata = {
        key: archive.get(key)
        for key in ("device", "inode", "size", "mode", "uid", "gid", "nlink", "mtime_ns", "ctime_ns")
    }
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_size != expected_archive_size
        or before.st_nlink != 1
        or planned_metadata != expected_metadata
    ):
        raise RestoreInputsError("opened source archive type or identity differs from the confirmed plan")
    digest = hashlib.sha256()
    offset = 0
    while offset < before.st_size:
        chunk = os.pread(archive_fd, min(CHUNK_SIZE, before.st_size - offset), offset)
        if not chunk:
            raise RestoreInputsError("source archive was truncated while preparing durable inputs")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(archive_fd, 1, before.st_size):
        raise RestoreInputsError("source archive grew while preparing durable inputs")
    after = os.fstat(archive_fd)
    if not _same_file_signature(before, after) or digest.hexdigest() != expected_archive_sha:
        raise RestoreInputsError("source archive changed or no longer matches the confirmed digest")

    return {
        "inputs_name": f"{INPUTS_PREFIX}{operation_id}",
        "plan_file_sha256": _sha256(plan_bytes),
        "plan_file_size": len(plan_bytes),
        "source_archive_sha256": expected_archive_sha,
        "source_archive_size": before.st_size,
        "plan_bytes": plan_bytes,
    }


def create_restore_inputs_directory(
    snapshot_parent_fd: int,
    operation_id: str,
) -> tuple[str, int, dict[str, int]]:
    """Create and pin the empty inputs directory; never replace an existing entry."""
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreInputsError("invalid Restore operation_id")
    parent = os.fstat(snapshot_parent_fd)
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != os.geteuid()
        or stat.S_IMODE(parent.st_mode) != 0o700
    ):
        raise RestoreInputsError("durable input parent must be an owned mode-0700 directory")

    name = f"{INPUTS_PREFIX}{operation_id}"
    try:
        os.mkdir(name, 0o700, dir_fd=snapshot_parent_fd)
        os.fsync(snapshot_parent_fd)
    except FileExistsError as exc:
        raise RestoreInputsError(
            f"durable Restore input directory already exists; refusing operation ID reuse: {name}"
        ) from exc
    except OSError as exc:
        raise RestoreInputsError(f"cannot create durable Restore input directory: {exc}") from exc

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        root_fd = os.open(name, flags, dir_fd=snapshot_parent_fd)
    except OSError as exc:
        raise RestoreInputsError(f"cannot safely open durable Restore input directory: {exc}") from exc
    try:
        opened = os.fstat(root_fd)
        identity = _stat_identity(opened)
        if (
            not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or opened.st_dev != parent.st_dev
        ):
            raise RestoreInputsError("durable Restore input directory is not private or changed device")
        visible = os.stat(name, dir_fd=snapshot_parent_fd, follow_symlinks=False)
        if _stat_identity(visible) != identity:
            raise RestoreInputsError("durable Restore input directory was replaced while opening")
        return name, root_fd, identity
    except Exception:
        os.close(root_fd)
        raise


def _write_new_file(root_fd: int, name: str, chunks: Any, expected_size: int, expected_sha: str) -> None:
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, 0o600, dir_fd=root_fd)
    except OSError as exc:
        raise RestoreInputsError(f"cannot create durable input {name}: {exc}") from exc
    try:
        os.fchmod(fd, 0o600)
        digest = hashlib.sha256()
        size = 0
        for chunk in chunks:
            view = memoryview(chunk)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise RestoreInputsError(f"short write while persisting {name}")
                view = view[written:]
            digest.update(chunk)
            size += len(chunk)
            if size > expected_size:
                raise RestoreInputsError(f"durable input {name} exceeded its confirmed size")
        if size != expected_size or digest.hexdigest() != expected_sha:
            raise RestoreInputsError(f"durable input {name} failed size/digest verification")
        os.fsync(fd)
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != 0o600
            or st.st_size != expected_size
        ):
            raise RestoreInputsError(f"durable input {name} has unsafe read-back metadata")
        readback = hashlib.sha256()
        offset = 0
        while offset < expected_size:
            chunk = os.pread(fd, min(CHUNK_SIZE, expected_size - offset), offset)
            if not chunk:
                raise RestoreInputsError(f"durable input {name} was truncated during read-back")
            readback.update(chunk)
            offset += len(chunk)
        if os.pread(fd, 1, expected_size) or readback.hexdigest() != expected_sha:
            raise RestoreInputsError(f"durable input {name} failed read-back digest verification")
    finally:
        os.close(fd)


def persist_restore_inputs(
    inputs_root_fd: int,
    archive_fd: int,
    plan: dict[str, Any],
    expected: dict[str, Any],
) -> dict[str, Any]:
    """Persist canonical plan and a byte-for-byte archive copy with bounded memory."""
    actual = describe_restore_inputs(archive_fd, plan)
    for key in (
        "inputs_name", "plan_file_sha256", "plan_file_size",
        "source_archive_sha256", "source_archive_size",
    ):
        if actual.get(key) != expected.get(key):
            raise RestoreInputsError(f"durable input identity changed before persistence: {key}")
    root_st = os.fstat(inputs_root_fd)
    if (
        not stat.S_ISDIR(root_st.st_mode)
        or root_st.st_uid != os.geteuid()
        or stat.S_IMODE(root_st.st_mode) != 0o700
    ):
        raise RestoreInputsError("pinned durable input directory is no longer private")

    plan_bytes = actual["plan_bytes"]
    _write_new_file(
        inputs_root_fd, "plan.json", [plan_bytes],
        actual["plan_file_size"], actual["plan_file_sha256"],
    )

    source_before = os.fstat(archive_fd)

    def archive_chunks():
        offset = 0
        while offset < actual["source_archive_size"]:
            chunk = os.pread(
                archive_fd,
                min(CHUNK_SIZE, actual["source_archive_size"] - offset),
                offset,
            )
            if not chunk:
                raise RestoreInputsError("source archive was truncated during durable copy")
            yield chunk
            offset += len(chunk)
        if os.pread(archive_fd, 1, actual["source_archive_size"]):
            raise RestoreInputsError("source archive grew during durable copy")

    _write_new_file(
        inputs_root_fd, "source.archive", archive_chunks(),
        actual["source_archive_size"], actual["source_archive_sha256"],
    )
    source_after = os.fstat(archive_fd)
    if not _same_file_signature(source_before, source_after):
        raise RestoreInputsError("source archive metadata changed during durable copy")
    os.fsync(inputs_root_fd)
    if set(os.listdir(inputs_root_fd)) != {"plan.json", "source.archive"}:
        raise RestoreInputsError("durable input directory inventory is not exact")
    return {
        "verified": True,
        "plan_file_sha256": actual["plan_file_sha256"],
        "plan_file_size": actual["plan_file_size"],
        "source_archive_sha256": actual["source_archive_sha256"],
        "source_archive_size": actual["source_archive_size"],
    }


def _open_absolute_private_directory(path: str, expected: dict[str, int], label: str) -> int:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path == "/"
        or chr(0) in path
        or chr(92) in path
        or os.path.normpath(path) != path
    ):
        raise RestoreInputsError(f"{label} path is not a canonical absolute non-root path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current_fd = os.open("/", flags)
    try:
        for component in path.split("/")[1:]:
            if not component or component in (".", ".."):
                raise RestoreInputsError(f"{label} path has an unsafe component")
            child_fd = os.open(component, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = child_fd
        opened = os.fstat(current_fd)
        if (
            not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or _stat_identity(opened) != expected
        ):
            raise RestoreInputsError(f"{label} no longer matches its journaled directory identity")
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _read_plan_file(root_fd: int, expected_sha: str, expected_size: int) -> dict[str, Any]:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open("plan.json", flags, dir_fd=root_fd)
    except OSError as exc:
        raise RestoreInputsError(f"cannot safely open durable plan.json: {exc}") from exc
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != 0o600
            or st.st_size != expected_size
            or st.st_size <= 0
            or st.st_size > MAX_PLAN_BYTES
        ):
            raise RestoreInputsError("durable plan.json has unsafe type, owner, mode, link count or size")
        payload = bytearray()
        offset = 0
        while offset < st.st_size:
            chunk = os.pread(fd, min(CHUNK_SIZE, st.st_size - offset), offset)
            if not chunk:
                raise RestoreInputsError("durable plan.json was truncated")
            payload.extend(chunk)
            offset += len(chunk)
        if os.pread(fd, 1, st.st_size) or _sha256(bytes(payload)) != expected_sha:
            raise RestoreInputsError("durable plan.json size or digest differs from the journal")
        after = os.fstat(fd)
        visible = os.stat("plan.json", dir_fd=root_fd, follow_symlinks=False)
        if not _same_file_signature(st, after) or not _same_file_signature(st, visible):
            raise RestoreInputsError("durable plan.json changed or was replaced while being read")
    finally:
        os.close(fd)

    try:
        plan = json.loads(bytes(payload).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RestoreInputsError(f"durable plan.json is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(plan, dict) or _canonical_json(plan) != bytes(payload):
        raise RestoreInputsError("durable plan.json is not canonical JSON")
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    if (
        plan.get("schema") != 1
        or plan.get("apply_ready") is not False
        or not isinstance(plan.get("plan_sha256"), str)
        or not SHA256_RE.fullmatch(plan["plan_sha256"])
        or _sha256(_canonical_json(unsigned)) != plan["plan_sha256"]
    ):
        raise RestoreInputsError("durable plan.json has an invalid immutable plan digest")
    return plan


def _open_and_verify_archive(root_fd: int, expected_sha: str, expected_size: int) -> int:
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open("source.archive", flags, dir_fd=root_fd)
    except OSError as exc:
        raise RestoreInputsError(f"cannot safely open durable source.archive: {exc}") from exc
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != 0o600
            or st.st_size != expected_size
            or st.st_size <= 0
            or st.st_size > MAX_ARCHIVE_BYTES
        ):
            raise RestoreInputsError("durable source.archive has unsafe type, owner, mode, link count or size")
        digest = hashlib.sha256()
        offset = 0
        while offset < st.st_size:
            chunk = os.pread(fd, min(CHUNK_SIZE, st.st_size - offset), offset)
            if not chunk:
                raise RestoreInputsError("durable source.archive was truncated")
            digest.update(chunk)
            offset += len(chunk)
        if os.pread(fd, 1, st.st_size) or digest.hexdigest() != expected_sha:
            raise RestoreInputsError("durable source.archive digest differs from the journal")
        after = os.fstat(fd)
        visible = os.stat("source.archive", dir_fd=root_fd, follow_symlinks=False)
        if not _same_file_signature(st, after) or not _same_file_signature(st, visible):
            raise RestoreInputsError("durable source.archive changed or was replaced while being hashed")
        return fd
    except Exception:
        os.close(fd)
        raise


def open_verified_restore_inputs(
    snapshot_parent_path: str,
    snapshot_parent_identity: dict[str, int],
    started_event: dict[str, Any],
    operation_id: str,
) -> tuple[int, dict[str, Any]]:
    """Rediscover verified archive/plan from journaled paths, without old FDs."""
    if not isinstance(started_event, dict) or started_event.get("event") != "restore_started":
        raise RestoreInputsError("Restore journal has no valid restore_started input record")
    expected_name = f"{INPUTS_PREFIX}{operation_id}"
    if started_event.get("inputs_name") != expected_name:
        raise RestoreInputsError("journal does not contain durable input bundle metadata")
    inputs_identity = _identity_is_private(started_event.get("inputs_root_identity"), "input root")
    plan_sha = started_event.get("plan_file_sha256")
    archive_sha = started_event.get("source_archive_sha256")
    plan_size = started_event.get("plan_file_size")
    archive_size = started_event.get("source_archive_size")
    if (
        not isinstance(plan_sha, str) or not SHA256_RE.fullmatch(plan_sha)
        or not isinstance(archive_sha, str) or not SHA256_RE.fullmatch(archive_sha)
        or not isinstance(plan_size, int) or isinstance(plan_size, bool) or plan_size <= 0 or plan_size > MAX_PLAN_BYTES
        or not isinstance(archive_size, int) or isinstance(archive_size, bool) or archive_size <= 0 or archive_size > MAX_ARCHIVE_BYTES
        or archive_sha != started_event.get("archive_sha256")
    ):
        raise RestoreInputsError("journal has malformed durable input metadata")

    parent_identity = _identity_is_private(snapshot_parent_identity, "snapshot parent")
    parent_fd = _open_absolute_private_directory(snapshot_parent_path, parent_identity, "snapshot parent")
    root_fd: int | None = None
    archive_fd: int | None = None
    try:
        root_fd = os.open(
            expected_name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=parent_fd,
        )
        root_st = os.fstat(root_fd)
        if (
            _stat_identity(root_st) != inputs_identity
            or root_st.st_dev != os.fstat(parent_fd).st_dev
            or _stat_identity(os.stat(expected_name, dir_fd=parent_fd, follow_symlinks=False)) != inputs_identity
        ):
            raise RestoreInputsError("durable input directory was replaced or differs from its journaled identity")
        plan = _read_plan_file(root_fd, plan_sha, plan_size)
        if (
            plan.get("operation_id") != operation_id
            or plan.get("plan_sha256") != started_event.get("plan_digest")
            or plan.get("archive", {}).get("sha256") != archive_sha
            or plan.get("archive", {}).get("size") != archive_size
            or plan.get("manifest_sha256") != started_event.get("member_manifest_sha256")
            or hashlib.sha256(_canonical_json(plan.get("root_identities"))).hexdigest()
                != started_event.get("root_identities_sha256")
        ):
            raise RestoreInputsError("durable plan identity differs from restore_started journal")
        archive_fd = _open_and_verify_archive(root_fd, archive_sha, archive_size)
        if set(os.listdir(root_fd)) != {"plan.json", "source.archive"}:
            raise RestoreInputsError("durable input directory contains missing or unexpected entries")
        manifest = inspect_archive_fd(
            archive_fd,
            [root["path"] for root in plan["roots"]],
            plan.get("filesystem_root", "/"),
        )
        if (
            manifest.get("archive", {}).get("sha256") != archive_sha
            or manifest.get("archive", {}).get("size") != archive_size
            or not _archive_members_match_plan(manifest, plan)
        ):
            raise RestoreInputsError("durable archive content or member inventory differs from the recorded Restore plan")
        plan_again = _read_plan_file(root_fd, plan_sha, plan_size)
        if plan_again != plan:
            raise RestoreInputsError("durable plan.json changed during archive verification")
        archive_st = os.fstat(archive_fd)
        archive_entry = os.stat("source.archive", dir_fd=root_fd, follow_symlinks=False)
        if not _same_file_signature(archive_st, archive_entry):
            raise RestoreInputsError("durable source.archive was replaced during manifest verification")
        final_root = os.fstat(root_fd)
        visible_root = os.stat(expected_name, dir_fd=parent_fd, follow_symlinks=False)
        if _stat_identity(final_root) != inputs_identity or _stat_identity(visible_root) != inputs_identity:
            raise RestoreInputsError("durable input directory changed during rediscovery")
        final_parent_path_fd = _open_absolute_private_directory(
            snapshot_parent_path, parent_identity, "snapshot parent"
        )
        try:
            if _stat_identity(os.fstat(final_parent_path_fd)) != _stat_identity(os.fstat(parent_fd)):
                raise RestoreInputsError("snapshot parent path changed during input rediscovery")
        finally:
            os.close(final_parent_path_fd)
        return archive_fd, plan
    except Exception:
        if archive_fd is not None:
            os.close(archive_fd)
        raise
    finally:
        if root_fd is not None:
            os.close(root_fd)
        os.close(parent_fd)
