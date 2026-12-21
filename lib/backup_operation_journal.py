#!/usr/bin/env python3
"""Private append-only operation journal and conservative backup crash recovery."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVENTS = {"started", "staging", "staged", "published", "verified", "failed", "interrupted", "ambiguous"}
RESTORE_EVENTS = {"restore_started", "restore_snapshot", "restore_stage", "restore_phase", "restore_resource"}
RESTORE_PHASES = {"PREPARED", "APPLYING", "COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}
RESTORE_RESOURCE_STEPS = {
    "apply_intent", "apply_ready", "applied", "not_applied",
    "before_state_verified", "rollback_intent", "rolled_back",
    "recovery_required", "recovery_observed",
}
RESTORE_RESOURCE_IDENTITY_FIELDS = (
    "device", "inode", "mode", "uid", "gid", "nlink", "size",
    "mtime_ns", "ctime_ns",
)
RESTORE_RESOURCE_CLASSIFICATIONS = {
    "intent", "ready", "applied", "rolled_back", "not_applied",
    "prepared", "conflict", "unknown", "absent_unchanged",
    "external_change", "missing_expected_temp", "partial",
    "recovery_required", "unchanged",
}
RESTORE_TERMINAL_PHASES = {"COMMITTED", "ROLLED_BACK"}
TERMINAL = {"verified", "failed", "interrupted", "ambiguous"}
OP_RE = re.compile(r"^[0-9a-f]{32}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
RESTORE_SNAPSHOT_RE = re.compile(r"^\.sd-restore-before-([0-9a-f]{32})$")
RESTORE_STAGE_RE = re.compile(r"^\.sd-restore-([0-9a-f]{32})$")
RESTORE_INPUTS_RE = re.compile(r"^\.sd-restore-inputs-([0-9a-f]{32})$")
RESTORE_BLOB_RE = re.compile(r"^resource-[0-9]{6}\.blob$")
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_STAGING_ARCHIVE_BYTES = 1024 * 1024 * 1024
STAGING_HASH_CHUNK_BYTES = 1024 * 1024


class JournalError(RuntimeError):
    pass


def _secure_state_dir(raw: str, create: bool = True) -> Path:
    path = Path(raw)
    if not path.is_absolute() or raw == "/" or ".." in path.parts:
        raise JournalError("STATE_DIR must be an absolute non-root path without traversal")
    current = Path("/")
    for part in path.parts[1:]:
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            if not create:
                raise JournalError(f"STATE_DIR component does not exist: {current}")
            try:
                os.mkdir(current, 0o700)
            except FileExistsError:
                pass
            st = current.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise JournalError(f"STATE_DIR contains a symlink or non-directory component: {current}")
    st = path.lstat()
    if st.st_uid != os.geteuid():
        raise JournalError("STATE_DIR must be owned by the effective user")
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise JournalError("STATE_DIR must not grant group or other permissions")
    os.chmod(path, 0o700, follow_symlinks=False)
    return path


def _open_journal(state: Path, create: bool) -> int:
    path = state / "backup-operations.jsonl"
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open operation journal: {exc}") from exc
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        os.close(fd)
        raise JournalError("operation journal must be a regular file owned by the effective user")
    os.fchmod(fd, 0o600)
    return fd


def _append(state: Path, record: dict[str, Any]) -> None:
    fd = _open_journal(state, True)
    payload = (json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise JournalError("short write while appending operation journal")
            view = view[written:]
        os.fsync(fd)
        dir_fd = os.open(state, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        os.close(fd)


def prepare_state(args: argparse.Namespace) -> None:
    state = _secure_state_dir(args.state_dir)
    lock_path = state / "backup-create.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open backup operation lock: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise JournalError("backup operation lock must be a regular file owned by the effective user")
        os.fchmod(fd, 0o600)
        os.fsync(fd)
    finally:
        os.close(fd)


def append_event(args: argparse.Namespace) -> None:
    if not OP_RE.fullmatch(args.operation_id):
        raise JournalError("invalid operation_id")
    if args.event not in EVENTS:
        raise JournalError("invalid journal event")
    if not re.fullmatch(r"[0-9a-f]{64}", args.plan_digest):
        raise JournalError("invalid plan digest")
    state = _secure_state_dir(args.state_dir)
    record: dict[str, Any] = {
        "schema": 1,
        "operation_id": args.operation_id,
        "event": args.event,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan_digest": args.plan_digest,
        "destination": args.destination,
        "archive": args.archive,
    }
    if args.staging:
        record["staging"] = args.staging
    if args.archive_sha256:
        if not re.fullmatch(r"[0-9a-f]{64}", args.archive_sha256):
            raise JournalError("invalid archive SHA-256")
        record["archive_sha256"] = args.archive_sha256
    _append(state, record)


RESTORE_PARENT_IDENTITY_FIELDS = ("device", "inode", "mode", "uid", "gid")


def _validate_restore_parent(
    path: Any,
    identity: Any,
    label: str,
    record_number: int | str,
) -> None:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path == "/"
        or chr(0) in path
        or chr(92) in path
        or os.path.normpath(path) != path
    ):
        raise JournalError(f"restore journal record {record_number} has a non-canonical {label} path")
    components = path.split("/")[1:]
    if not components or any(part in ("", ".", "..") for part in components):
        raise JournalError(f"restore journal record {record_number} has unsafe components in {label} path")
    if not isinstance(identity, dict) or set(identity) != set(RESTORE_PARENT_IDENTITY_FIELDS):
        raise JournalError(f"restore journal record {record_number} has an invalid {label} identity")
    for field in RESTORE_PARENT_IDENTITY_FIELDS:
        value = identity.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise JournalError(
                f"restore journal record {record_number} has an invalid {label} identity field {field}"
            )
    if (
        identity["inode"] == 0
        or identity["mode"] != 0o700
        or identity["uid"] != os.geteuid()
    ):
        raise JournalError(f"restore journal record {record_number} has an unsafe {label} identity")


RESTORE_DIR_IDENTITY_FIELDS = ("device", "inode", "mode", "uid", "gid")


def _validate_restore_directory_identity(
    identity: Any,
    label: str,
    record_number: int | str,
) -> None:
    if not isinstance(identity, dict) or set(identity) != set(RESTORE_DIR_IDENTITY_FIELDS):
        raise JournalError(f"restore journal record {record_number} has an invalid {label} identity")
    for field in RESTORE_DIR_IDENTITY_FIELDS:
        value = identity.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise JournalError(
                f"restore journal record {record_number} has an invalid {label} identity field {field}"
            )
    if (
        identity["inode"] == 0
        or identity["mode"] != 0o700
        or identity["uid"] != os.geteuid()
    ):
        raise JournalError(f"restore journal record {record_number} has an unsafe {label} identity")


def _validate_resource_identity(
    identity: Any,
    label: str,
    record_number: int | str,
    *,
    optional: bool = False,
) -> None:
    if identity is None and optional:
        return
    if not isinstance(identity, dict) or set(identity) != set(RESTORE_RESOURCE_IDENTITY_FIELDS):
        raise JournalError(f"Restore resource record {record_number} has invalid {label}")
    for field in RESTORE_RESOURCE_IDENTITY_FIELDS:
        value = identity.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise JournalError(
                f"Restore resource record {record_number} has invalid {label}.{field}"
            )
    if identity["inode"] == 0 or identity["nlink"] == 0 or identity["mode"] > 0o7777:
        raise JournalError(f"Restore resource record {record_number} has unsafe {label}")


def _resource_temp_name(operation_id: str, resource_index: int) -> str:
    return f".sd-restore-{operation_id}-r{resource_index:06d}.swap"


def _validate_restore_record(item: dict[str, Any], number: int | str) -> None:
    op = item.get("operation_id")
    if item.get("operation_type") != "restore":
        raise JournalError(f"restore journal record {number} has no restore operation type")
    for key in ("plan_digest", "archive_sha256", "member_manifest_sha256", "root_identities_sha256"):
        if not isinstance(item.get(key), str) or not SHA_RE.fullmatch(item[key]):
            raise JournalError(f"restore journal record {number} has invalid {key}")
    _validate_restore_parent(
        item.get("snapshot_parent_path"),
        item.get("snapshot_parent_identity"),
        "snapshot parent",
        number,
    )
    _validate_restore_parent(
        item.get("staging_parent_path"),
        item.get("staging_parent_identity"),
        "staging parent",
        number,
    )
    snapshot_name = item.get("snapshot_name")
    staging_name = item.get("staging_name")
    if not isinstance(snapshot_name, str) or not RESTORE_SNAPSHOT_RE.fullmatch(snapshot_name):
        raise JournalError(f"restore journal record {number} has an unsafe snapshot name")
    if not isinstance(staging_name, str) or not RESTORE_STAGE_RE.fullmatch(staging_name):
        raise JournalError(f"restore journal record {number} has an unsafe staging name")
    if RESTORE_SNAPSHOT_RE.fullmatch(snapshot_name).group(1) != op or RESTORE_STAGE_RE.fullmatch(staging_name).group(1) != op:
        raise JournalError(f"restore journal record {number} artifact names do not match operation_id")

    event = item.get("event")
    if event == "restore_started":
        input_keys = {
            "inputs_name", "inputs_root_identity", "plan_file_sha256",
            "plan_file_size", "source_archive_sha256", "source_archive_size",
        }
        present = input_keys.intersection(item)
        if present:
            if present != input_keys:
                raise JournalError(f"restore start record {number} has incomplete durable input metadata")
            inputs_name = item.get("inputs_name")
            if (
                not isinstance(inputs_name, str)
                or not RESTORE_INPUTS_RE.fullmatch(inputs_name)
                or RESTORE_INPUTS_RE.fullmatch(inputs_name).group(1) != op
            ):
                raise JournalError(f"restore start record {number} has an unsafe durable input directory name")
            _validate_restore_directory_identity(item.get("inputs_root_identity"), "durable input root", number)
            for key in ("plan_file_sha256", "source_archive_sha256"):
                if not isinstance(item.get(key), str) or not SHA_RE.fullmatch(item[key]):
                    raise JournalError(f"restore start record {number} has invalid {key}")
            if item.get("source_archive_sha256") != item.get("archive_sha256"):
                raise JournalError(f"restore start record {number} input archive digest differs from archive identity")
            plan_size = item.get("plan_file_size")
            archive_size = item.get("source_archive_size")
            if (
                not isinstance(plan_size, int) or isinstance(plan_size, bool)
                or plan_size <= 0 or plan_size > 64 * 1024 * 1024
                or not isinstance(archive_size, int) or isinstance(archive_size, bool)
                or archive_size <= 0 or archive_size > 1024 * 1024 * 1024
            ):
                raise JournalError(f"restore start record {number} has invalid durable input size")
        return
    if event == "restore_stage":
        _validate_restore_directory_identity(item.get("staging_root_identity"), "staging root", number)
        if not isinstance(item.get("staged_manifest_sha256"), str) or not SHA_RE.fullmatch(item["staged_manifest_sha256"]):
            raise JournalError(f"restore stage record {number} has an invalid staged_manifest_sha256")
        for key in ("file_count", "total_file_bytes"):
            value = item.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise JournalError(f"restore stage record {number} has invalid {key}")
        return
    if event == "restore_snapshot":
        _validate_restore_directory_identity(item.get("snapshot_root_identity"), "snapshot root", number)
        for key in ("snapshot_sha256", "snapshot_manifest_file_sha256"):
            if not isinstance(item.get(key), str) or not SHA_RE.fullmatch(item[key]):
                raise JournalError(f"restore snapshot record {number} has invalid {key}")
        for key in ("resource_count", "total_file_bytes"):
            value = item.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise JournalError(f"restore snapshot record {number} has invalid {key}")
        return
    if event == "restore_phase":
        if item.get("phase") not in RESTORE_PHASES:
            raise JournalError(f"restore journal record {number} has an invalid phase")
        return
    if event == "restore_resource":
        index = item.get("resource_index")
        if not isinstance(index, int) or isinstance(index, bool) or index < 0:
            raise JournalError(f"restore resource record {number} has an invalid resource_index")
        path = item.get("resource_path")
        if (
            not isinstance(path, str) or not path or path.startswith("/")
            or "\\x00" in path or "\\\\" in path
            or any(part in ("", ".", "..") for part in path.split("/"))
        ):
            raise JournalError(f"restore resource record {number} has an unsafe resource_path")
        if item.get("resource_type") not in ("file", "dir"):
            raise JournalError(f"restore resource record {number} has an invalid resource_type")
        step = item.get("step")
        if step not in RESTORE_RESOURCE_STEPS:
            raise JournalError(f"restore resource record {number} has an invalid step")
        if item.get("before_state") not in ("present", "absent", "absent-parent"):
            raise JournalError(f"restore resource record {number} has an invalid before_state")
        before_sha = item.get("before_sha256")
        after_sha = item.get("after_sha256")
        if before_sha is not None and (not isinstance(before_sha, str) or not SHA_RE.fullmatch(before_sha)):
            raise JournalError(f"restore resource record {number} has an invalid before_sha256")
        if after_sha is not None and (not isinstance(after_sha, str) or not SHA_RE.fullmatch(after_sha)):
            raise JournalError(f"restore resource record {number} has an invalid after_sha256")
        blob = item.get("snapshot_blob")
        if blob is not None and (not isinstance(blob, str) or not RESTORE_BLOB_RE.fullmatch(blob)):
            raise JournalError(f"restore resource record {number} has an unsafe snapshot_blob")
        if item.get("before_state") == "present" and item.get("resource_type") == "file":
            if before_sha is None or blob is None:
                raise JournalError(f"restore resource record {number} lacks its before digest or snapshot blob")

        # Every new per-resource record must carry the immutable pre-state and
        # parent binding, the expected content, its operation-owned swap name,
        # and a classification of what was actually observed.
        required = {
            "action", "before_identity", "parent_identity", "expected_identity",
            "observed_identity", "counterpart_identity", "expected_size",
            "temporary_name", "classification",
        }
        missing = required - set(item)
        if missing:
            raise JournalError(
                f"Restore resource record {number} lacks transaction evidence: {sorted(missing)}"
            )
        action = item.get("action")
        expected_action = {
            "apply_intent": "apply", "apply_ready": "apply", "applied": "apply",
            "not_applied": "recovery", "before_state_verified": "recovery",
            "rollback_intent": "rollback", "rolled_back": "rollback",
            "recovery_required": "recovery", "recovery_observed": "recovery",
        }[step]
        if action != expected_action:
            raise JournalError(f"Restore resource record {number} has an action inconsistent with step {step}")
        _validate_resource_identity(
            item.get("before_identity"), "before_identity", number,
            optional=item.get("before_state") != "present",
        )
        _validate_resource_identity(item.get("parent_identity"), "parent_identity", number)
        _validate_resource_identity(
            item.get("expected_identity"), "expected_identity", number, optional=True
        )
        _validate_resource_identity(
            item.get("observed_identity"), "observed_identity", number, optional=True
        )
        _validate_resource_identity(
            item.get("counterpart_identity"), "counterpart_identity", number, optional=True
        )
        expected_size = item.get("expected_size")
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size < 0:
            raise JournalError(f"Restore resource record {number} has an invalid expected_size")
        if item.get("resource_type") == "file" and after_sha is None:
            raise JournalError(f"Restore file resource record {number} lacks its expected after_sha256")
        if item.get("resource_type") == "dir" and (expected_size != 0 or after_sha is not None):
            raise JournalError(f"Restore directory resource record {number} has invalid file publication metadata")
        temporary_name = item.get("temporary_name")
        if item.get("resource_type") == "file":
            if temporary_name != _resource_temp_name(op, index):
                raise JournalError(f"Restore resource record {number} has an unsafe operation temp name")
        elif temporary_name is not None:
            raise JournalError(f"Restore directory resource record {number} must not declare a swap file")
        classification = item.get("classification")
        if classification not in RESTORE_RESOURCE_CLASSIFICATIONS:
            raise JournalError(f"Restore resource record {number} has an unknown classification")
        if step == "apply_intent":
            if (
                classification != "intent"
                or item.get("expected_identity") is not None
                or item.get("observed_identity") is not None
                or item.get("counterpart_identity") is not None
                or item.get("before_state") != "present"
                or item.get("resource_type") != "file"
            ):
                raise JournalError(f"Restore apply intent record {number} is incomplete or not safely publishable")
        elif step == "apply_ready":
            if classification != "ready" or item.get("expected_identity") is None:
                raise JournalError(f"Restore apply-ready record {number} lacks the prepared target identity")
        elif step == "applied":
            if (
                classification != "applied"
                or item.get("expected_identity") is None
                or item.get("observed_identity") is None
                or item.get("counterpart_identity") is None
            ):
                raise JournalError(f"Restore applied record {number} lacks independent read-back identities")
        elif step == "before_state_verified":
            if (
                classification != "unchanged"
                or item.get("expected_identity") is None
                or item.get("observed_identity") is None
                or item.get("counterpart_identity") is not None
                or item.get("before_state") != "present"
                or item.get("resource_type") != "file"
            ):
                raise JournalError(f"Restore before-state result {number} lacks independent identity evidence")
        elif step == "not_applied":
            if (
                classification != "not_applied"
                or item.get("expected_identity") is not None
                or item.get("observed_identity") is None
                or item.get("counterpart_identity") is not None
                or item.get("before_state") != "present"
                or item.get("resource_type") != "file"
            ):
                raise JournalError(f"Restore not-applied result {number} lacks independent before-state evidence")
        elif step == "rollback_intent":
            if (
                classification != "intent"
                or item.get("expected_identity") is None
                or item.get("observed_identity") is None
                or item.get("counterpart_identity") is None
            ):
                raise JournalError(f"Restore rollback intent record {number} lacks current-state identities")
        elif step == "rolled_back":
            if (
                classification != "rolled_back"
                or item.get("expected_identity") is None
                or item.get("observed_identity") is None
                or item.get("counterpart_identity") is None
            ):
                raise JournalError(f"Restore rolled-back record {number} lacks independent read-back identities")
        elif step == "recovery_observed":
            if item.get("action") != "recovery":
                raise JournalError(f"Restore recovery observation {number} has invalid action")
        elif step == "recovery_required":
            if classification != "recovery_required":
                raise JournalError(f"Restore recovery-required record {number} has invalid classification")
        return
    raise JournalError(f"restore journal record {number} has an unknown event")


def _restore_operation_states(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    operation_types: dict[str, set[str]] = {}
    for item in records:
        operation_id = item["operation_id"]
        kind = "restore" if item.get("event") in RESTORE_EVENTS else "backup-create"
        operation_types.setdefault(operation_id, set()).add(kind)
        if kind == "restore":
            grouped.setdefault(operation_id, []).append(item)

    for operation_id, kinds in operation_types.items():
        if len(kinds) > 1:
            raise JournalError(f"operation_id is shared by Backup and Restore records: {operation_id}")

    states: dict[str, dict[str, Any]] = {}
    for operation_id, events in grouped.items():
        if not events or events[0]["event"] != "restore_started":
            raise JournalError(f"Restore operation {operation_id} does not begin with restore_started")

        identity_keys = (
            "operation_id", "operation_type", "plan_digest", "archive_sha256",
            "member_manifest_sha256", "root_identities_sha256",
            "snapshot_name", "staging_name",
            "snapshot_parent_path", "snapshot_parent_identity",
            "staging_parent_path", "staging_parent_identity",
        )
        identity = {key: events[0].get(key) for key in identity_keys}
        snapshot_seen = False
        stage_seen = False
        staging_file_count: int | None = None
        snapshot_root_identity: dict[str, Any] | None = None
        staging_root_identity: dict[str, Any] | None = None
        phase: str | None = None
        terminal = False
        resource_steps: dict[int, str] = {}
        resource_identity: dict[int, tuple[Any, ...]] = {}
        resource_expected_identity: dict[int, dict[str, Any]] = {}
        resource_progress: dict[int, dict[str, Any]] = {}
        resource_observations: dict[int, list[dict[str, Any]]] = {}

        for index, item in enumerate(events):
            for key, value in identity.items():
                if item.get(key) != value:
                    raise JournalError(
                        f"Restore operation {operation_id} changed {key} in record {index + 1}"
                    )
            event = item["event"]
            if index == 0:
                continue
            if terminal:
                raise JournalError(f"Restore operation {operation_id} has records after a terminal phase")

            if event == "restore_started":
                raise JournalError(f"Restore operation {operation_id} has duplicate restore_started")
            if event == "restore_snapshot":
                if snapshot_seen or phase is not None:
                    raise JournalError(f"Restore operation {operation_id} has an out-of-order snapshot record")
                snapshot_seen = True
                snapshot_root_identity = item["snapshot_root_identity"]
                continue
            if event == "restore_stage":
                if not snapshot_seen or stage_seen or phase is not None:
                    raise JournalError(f"Restore operation {operation_id} has an out-of-order stage record")
                if item["staged_manifest_sha256"] != identity["member_manifest_sha256"]:
                    raise JournalError(f"Restore operation {operation_id} staged manifest differs from the approved archive manifest")
                stage_seen = True
                staging_file_count = item["file_count"]
                staging_root_identity = item["staging_root_identity"]
                continue
            if event == "restore_phase":
                next_phase = item["phase"]
                if next_phase == "PREPARED":
                    if not snapshot_seen or not stage_seen or phase is not None:
                        raise JournalError(f"Restore operation {operation_id} cannot enter PREPARED before snapshot and staging verification")
                elif next_phase == "APPLYING":
                    if phase not in ("PREPARED", "RECOVERY_REQUIRED"):
                        raise JournalError(f"Restore operation {operation_id} cannot enter APPLYING from {phase}")
                    if not snapshot_seen or not stage_seen:
                        raise JournalError(
                            f"Restore operation {operation_id} cannot enter APPLYING before verified snapshot and staging"
                        )
                elif next_phase == "RECOVERY_REQUIRED":
                    if phase not in (None, "PREPARED", "APPLYING", "RECOVERY_REQUIRED"):
                        raise JournalError(f"Restore operation {operation_id} cannot require recovery from {phase}")
                elif next_phase in ("COMMITTED", "ROLLED_BACK"):
                    if phase != "APPLYING":
                        raise JournalError(
                            f"Restore operation {operation_id} must re-enter APPLYING before terminal phase; current phase is {phase}"
                        )
                    if not snapshot_seen or not stage_seen:
                        raise JournalError(
                            f"Restore operation {operation_id} cannot enter a terminal phase before verified snapshot and staging"
                        )
                    if len(resource_steps) != staging_file_count:
                        raise JournalError(
                            f"Restore operation {operation_id} terminal phase has "
                            f"{len(resource_steps)} resource results for {staging_file_count} staged files"
                        )
                    if next_phase == "COMMITTED":
                        unresolved = [
                            resource_index for resource_index, step in resource_steps.items()
                            if step != "applied"
                        ]
                        if unresolved:
                            raise JournalError(
                                f"Restore operation {operation_id} cannot COMMIT with non-applied resources: {unresolved}"
                            )
                    else:
                        unresolved = [
                            resource_index for resource_index, step in resource_steps.items()
                            if step not in ("rolled_back", "not_applied", "before_state_verified")
                        ]
                        if unresolved:
                            raise JournalError(
                                f"Restore operation {operation_id} cannot finish rollback with unresolved resources: {unresolved}"
                            )
                    terminal = True
                phase = next_phase
                continue
            if event == "restore_resource":
                if phase not in ("APPLYING", "RECOVERY_REQUIRED"):
                    raise JournalError(f"Restore operation {operation_id} recorded a resource outside APPLYING/RECOVERY_REQUIRED")
                if not snapshot_seen or not stage_seen:
                    raise JournalError(
                        f"Restore operation {operation_id} recorded a resource before verified snapshot and staging"
                    )
                resource_index = item["resource_index"]
                immutable = (
                    item["resource_path"], item["resource_type"],
                    item["before_state"], item.get("before_sha256"),
                    item.get("snapshot_blob"), item.get("after_sha256"),
                    item.get("expected_size"), item.get("before_identity"),
                    item.get("parent_identity"), item.get("temporary_name"),
                )
                previous_identity = resource_identity.get(resource_index)
                if previous_identity is not None and previous_identity != immutable:
                    raise JournalError(
                        f"Restore operation {operation_id} changed immutable pre-state or target plan for resource {resource_index}"
                    )
                resource_identity[resource_index] = immutable
                step = item["step"]
                previous_step = resource_steps.get(resource_index)
                if step == "recovery_observed":
                    resource_observations.setdefault(resource_index, []).append({
                        "classification": item["classification"],
                        "observed_identity": item.get("observed_identity"),
                        "counterpart_identity": item.get("counterpart_identity"),
                        "timestamp": item.get("timestamp"),
                    })
                    observed_progress = resource_progress.setdefault(resource_index, {})
                    # Preserve the immutable resource binding even when the
                    # first durable event for a resource is a recovery
                    # observation (for example, a crash before apply_intent).
                    for field in (
                        "resource_path", "resource_type", "before_state",
                        "before_identity", "parent_identity", "temporary_name",
                        "expected_size", "before_sha256", "after_sha256",
                        "snapshot_blob",
                    ):
                        observed_progress.setdefault(field, item.get(field))
                    if item.get("expected_identity") is not None:
                        observed_progress.setdefault("expected_identity", item["expected_identity"])
                    observed_progress["last_observation"] = resource_observations[resource_index][-1]
                    continue

                allowed_steps = {
                    None: {"apply_intent", "not_applied", "recovery_required"},
                    "apply_intent": {"apply_ready", "not_applied", "recovery_required"},
                    "apply_ready": {"applied", "before_state_verified", "rollback_intent", "recovery_required"},
                    "applied": {"before_state_verified", "rollback_intent", "recovery_required"},
                    "not_applied": {"recovery_required"},
                    "before_state_verified": {"recovery_required"},
                    "rollback_intent": {"before_state_verified", "rolled_back", "recovery_required"},
                    "rolled_back": set(),
                    "recovery_required": {
                        "apply_intent", "apply_ready", "applied", "not_applied",
                        "before_state_verified", "rollback_intent", "rolled_back",
                        "recovery_required",
                    },
                }
                if step not in allowed_steps.get(previous_step, set()):
                    raise JournalError(
                        f"Restore operation {operation_id} has invalid resource step {previous_step} -> {step}"
                    )
                candidate_expected = item.get("expected_identity")
                if candidate_expected is not None:
                    previous_expected = resource_expected_identity.get(resource_index)
                    if previous_expected is not None and previous_expected != candidate_expected:
                        raise JournalError(
                            f"Restore operation {operation_id} changed expected publication identity for resource {resource_index}"
                        )
                    resource_expected_identity[resource_index] = candidate_expected
                resource_steps[resource_index] = step
                resource_progress[resource_index] = {
                    "step": step,
                    "action": item["action"],
                    "classification": item["classification"],
                    "resource_path": item["resource_path"],
                    "resource_type": item["resource_type"],
                    "before_state": item["before_state"],
                    "before_identity": item.get("before_identity"),
                    "parent_identity": item.get("parent_identity"),
                    "expected_identity": candidate_expected or resource_expected_identity.get(resource_index),
                    "observed_identity": item.get("observed_identity"),
                    "counterpart_identity": item.get("counterpart_identity"),
                    "temporary_name": item.get("temporary_name"),
                    "expected_size": item.get("expected_size"),
                    "before_sha256": item.get("before_sha256"),
                    "after_sha256": item.get("after_sha256"),
                    "snapshot_blob": item.get("snapshot_blob"),
                }
                continue
            raise JournalError(f"Restore operation {operation_id} has an unknown event")

        states[operation_id] = {
            "events": events,
            "phase": phase,
            "snapshot_verified": snapshot_seen,
            "snapshot_root_identity": snapshot_root_identity,
            "stage_verified": stage_seen,
            "staging_root_identity": staging_root_identity,
            "terminal": terminal,
            "resource_steps": resource_steps,
            "resource_progress": resource_progress,
            "resource_observations": resource_observations,
            "input_bundle": (
                {
                    "name": events[0].get("inputs_name"),
                    "root_identity": events[0].get("inputs_root_identity"),
                    "plan_file_sha256": events[0].get("plan_file_sha256"),
                    "plan_file_size": events[0].get("plan_file_size"),
                    "source_archive_sha256": events[0].get("source_archive_sha256"),
                    "source_archive_size": events[0].get("source_archive_size"),
                }
                if events[0].get("inputs_name") is not None
                else None
            ),
        }
    return states


def acquire_operation_lock(state_dir: str | Path, nonblocking: bool = True) -> int:
    """Acquire the same exclusive operation lock used by Backup creation.

    Restore orchestration must hold this FD from revalidation through snapshot,
    staging, publication and terminal journal publication. The caller owns the
    returned FD and must close it in every exit path.
    """
    state = _secure_state_dir(str(state_dir))
    lock_path = state / "backup-create.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open shared Backup/Restore operation lock: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
            raise JournalError("shared Backup/Restore operation lock must be a regular owned single-link file")
        os.fchmod(fd, 0o600)
        os.fsync(fd)
        operation = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        try:
            fcntl.flock(fd, operation)
        except BlockingIOError as exc:
            raise JournalError("another Backup/Restore operation holds the shared operation lock") from exc
        return fd
    except Exception:
        os.close(fd)
        raise


def _append_restore_record(state: Path, record: dict[str, Any]) -> None:
    journal_path = state / "backup-operations.jsonl"
    flags = (
        os.O_RDWR | os.O_APPEND | os.O_CREAT
        | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        fd = os.open(journal_path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open Restore operation journal: {exc}") from exc
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or st.st_size > MAX_JOURNAL_BYTES
        ):
            raise JournalError("Restore operation journal is not a bounded owned single-link regular file")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)

        # The file lock serializes validation + append with both Backup and
        # Restore journal writers. A Restore record is never appended if the
        # existing JSONL or current operation state is ambiguous.
        existing = _read_records(state)
        if any(item.get("operation_id") == record["operation_id"] for item in existing):
            same_operation = [item for item in existing if item.get("operation_id") == record["operation_id"]]
            if not same_operation or same_operation[0].get("operation_type") != "restore":
                raise JournalError("Restore operation_id collides with an existing Backup operation")
        candidate = existing + [record]
        _restore_operation_states(candidate)

        payload = (json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise JournalError("short write while appending Restore operation journal")
            view = view[written:]
        os.fsync(fd)
        dir_fd = os.open(state, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except (JournalError, OSError):
        raise
    finally:
        os.close(fd)


def append_restore_event(
    state_dir: str | Path,
    operation_id: str,
    event: str,
    plan_digest: str,
    archive_sha256: str,
    member_manifest_sha256: str,
    snapshot_name: str,
    staging_name: str,
    root_identities_sha256: str,
    snapshot_parent_path: str,
    snapshot_parent_identity: dict[str, int],
    staging_parent_path: str,
    staging_parent_identity: dict[str, int],
    **details: Any,
) -> dict[str, Any]:
    """Append one strictly validated Restore event to the existing JSONL journal.

    All Restore operations share schema 1 with Backup creation but have an
    explicit operation_type discriminator and event namespace. The writer
    serializes append/transition validation under the journal FD lock. A
    separate operation lock should still be held by the caller for the full
    transaction lifecycle.
    """
    if not OP_RE.fullmatch(operation_id):
        raise JournalError("invalid Restore operation_id")
    for value, label in (
        (plan_digest, "plan_digest"),
        (archive_sha256, "archive_sha256"),
        (member_manifest_sha256, "member_manifest_sha256"),
        (root_identities_sha256, "root_identities_sha256"),
    ):
        if not isinstance(value, str) or not SHA_RE.fullmatch(value):
            raise JournalError(f"invalid Restore {label}")
    if event not in RESTORE_EVENTS:
        raise JournalError("invalid Restore event")

    allowed_details = {
        "restore_started": {
            "inputs_name", "inputs_root_identity", "plan_file_sha256",
            "plan_file_size", "source_archive_sha256", "source_archive_size",
        },
        "restore_snapshot": {
            "snapshot_sha256", "snapshot_manifest_file_sha256", "snapshot_root_identity",
            "resource_count", "total_file_bytes",
        },
        "restore_stage": {
            "staged_manifest_sha256", "staging_root_identity", "file_count", "total_file_bytes",
        },
        "restore_phase": {"phase"},
        "restore_resource": {
            "resource_index", "resource_path", "resource_type", "step",
            "before_state", "before_sha256", "after_sha256", "snapshot_blob",
            "action", "before_identity", "parent_identity", "expected_identity",
            "observed_identity", "counterpart_identity", "expected_size",
            "temporary_name", "classification",
        },
    }
    unexpected = set(details) - allowed_details[event]
    missing = allowed_details[event] - set(details)
    if event == "restore_started":
        if details and (unexpected or missing):
            raise JournalError(
                f"Restore {event} details mismatch: missing={sorted(missing)}, unexpected={sorted(unexpected)}"
            )
    elif unexpected or missing:
        raise JournalError(
            f"Restore {event} details mismatch: missing={sorted(missing)}, unexpected={sorted(unexpected)}"
        )

    record: dict[str, Any] = {
        "schema": 1,
        "operation_type": "restore",
        "operation_id": operation_id,
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan_digest": plan_digest,
        "archive_sha256": archive_sha256,
        "member_manifest_sha256": member_manifest_sha256,
        "root_identities_sha256": root_identities_sha256,
        "snapshot_name": snapshot_name,
        "staging_name": staging_name,
        "snapshot_parent_path": snapshot_parent_path,
        "snapshot_parent_identity": snapshot_parent_identity,
        "staging_parent_path": staging_parent_path,
        "staging_parent_identity": staging_parent_identity,
    }
    record.update(details)
    _validate_restore_record(record, "pending")
    state = _secure_state_dir(str(state_dir))
    _append_restore_record(state, record)
    return record


def inspect_restore_operations(state_dir: str | Path) -> dict[str, dict[str, Any]]:
    """Read-only projection of Restore phases/resource progress from JSONL."""
    state = _secure_state_dir(str(state_dir), create=False)
    return _restore_operation_states(_read_records(state))


def _read_records(state: Path) -> list[dict[str, Any]]:
    path = state / "backup-operations.jsonl"
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise JournalError(f"cannot safely read operation journal: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise JournalError("operation journal is not a regular file owned by the effective user")
        if st.st_size > MAX_JOURNAL_BYTES:
            raise JournalError("operation journal exceeds the safety size limit")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    if data and not data.endswith(b"\n"):
        raise JournalError("operation journal has an incomplete trailing record; refusing recovery")
    records: list[dict[str, Any]] = []
    for number, line in enumerate(data.splitlines(), 1):
        if len(line) > MAX_LINE_BYTES:
            raise JournalError(f"journal record {number} exceeds the safety size limit")
        try:
            item = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise JournalError(f"journal record {number} is malformed; refusing recovery") from exc
        if not isinstance(item, dict) or item.get("schema") != 1:
            raise JournalError(f"journal record {number} has an unsupported schema")
        op = item.get("operation_id")
        event = item.get("event")
        if not isinstance(op, str) or not OP_RE.fullmatch(op):
            raise JournalError(f"journal record {number} has invalid operation_id")
        if event in RESTORE_EVENTS:
            _validate_restore_record(item, number)
        elif event in EVENTS:
            if item.get("operation_type") == "restore":
                raise JournalError(f"backup journal record {number} has a restore operation type")
            if not isinstance(item.get("plan_digest"), str) or not SHA_RE.fullmatch(item["plan_digest"]):
                raise JournalError(f"journal record {number} has invalid plan digest")
        else:
            raise JournalError(f"journal record {number} has an unknown event")
        records.append(item)
    _restore_operation_states(records)
    return records


def _staging_signature(st: os.stat_result) -> tuple[int, ...]:
    return (
        st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
        st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
    )


def _safe_owned_staging(
    raw: str,
    backup_dir: Path,
    operation_id: str,
    *,
    published_archive_name: str | None = None,
    max_size: int | None = MAX_STAGING_ARCHIVE_BYTES,
) -> tuple[Path, int, int, tuple[int, ...]] | None:
    """Open one operation-owned staging file without following its pathname.

    Returns (path, directory_fd, file_fd, stat_signature). The directory and
    file descriptors remain open until the caller closes them. A link count of
    two is accepted only when the second link is the verified final archive;
    this is the expected crash window after hard-link publication.
    """
    path = Path(raw)
    if not path.is_absolute() or path.parent != backup_dir or path.name != f".sd-backup-{operation_id}.tmp":
        raise JournalError(f"refusing to touch unowned staging path: {raw}")

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    dir_flags |= getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        directory_fd = os.open(backup_dir, dir_flags)
    except OSError as exc:
        raise JournalError(f"cannot safely open backup directory for staging recovery: {exc}") from exc

    file_fd = -1
    try:
        directory_st = os.fstat(directory_fd)
        directory_mode = stat.S_IMODE(directory_st.st_mode)
        if (
            not stat.S_ISDIR(directory_st.st_mode)
            or directory_st.st_uid != os.geteuid()
            or directory_mode & 0o077
            or directory_mode & 0o700 != 0o700
        ):
            raise JournalError("backup directory must be owned by the effective user and have private 0700 access")

        file_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        file_flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            file_fd = os.open(path.name, file_flags, dir_fd=directory_fd)
        except FileNotFoundError:
            os.close(directory_fd)
            return None
        except OSError as exc:
            raise JournalError(f"cannot safely open owned staging artifact {raw}: {exc}") from exc

        st = os.fstat(file_fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise JournalError(f"staging artifact is not a regular owned file: {raw}")
        if st.st_nlink == 2:
            if not published_archive_name:
                raise JournalError(f"staging artifact has an unexpected hard link: {raw}")
            try:
                published = os.stat(published_archive_name, dir_fd=directory_fd, follow_symlinks=False)
            except OSError as exc:
                raise JournalError(f"cannot verify staging hard-link peer for {raw}: {exc}") from exc
            if (
                not stat.S_ISREG(published.st_mode)
                or published.st_dev != st.st_dev
                or published.st_ino != st.st_ino
                or published.st_nlink != st.st_nlink
            ):
                raise JournalError(f"staging hard link is not bound to the published archive: {raw}")
        elif st.st_nlink != 1:
            raise JournalError(f"staging artifact has an unexpected link count: {raw}")

        if max_size is not None and (st.st_size < 0 or st.st_size > max_size):
            raise JournalError(
                f"staging artifact exceeds the safe archive size limit: {st.st_size} > {max_size}"
            )
        return path, directory_fd, file_fd, _staging_signature(st)
    except Exception:
        if file_fd >= 0:
            os.close(file_fd)
        os.close(directory_fd)
        raise


def _hash_staging_fd(file_fd: int, expected_signature: tuple[int, ...]) -> str:
    """Hash a pinned staging FD in bounded chunks and reject concurrent changes."""
    before = os.fstat(file_fd)
    if _staging_signature(before) != expected_signature:
        raise JournalError("staging artifact changed before its digest could be checked")
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_STAGING_ARCHIVE_BYTES:
        raise JournalError("staging artifact is not a bounded regular archive file")

    digest = hashlib.sha256()
    total = 0
    try:
        os.lseek(file_fd, 0, os.SEEK_SET)
        while True:
            chunk = os.read(file_fd, STAGING_HASH_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_STAGING_ARCHIVE_BYTES:
                raise JournalError("staging artifact expanded beyond the safe archive size limit")
            digest.update(chunk)
    except OSError as exc:
        raise JournalError(f"cannot read pinned staging artifact: {exc}") from exc

    after = os.fstat(file_fd)
    if _staging_signature(after) != expected_signature or total != before.st_size:
        raise JournalError("staging artifact changed while its digest was being checked")
    return digest.hexdigest()


def _unlink_owned_staging(
    path: Path,
    directory_fd: int,
    file_fd: int,
    expected_signature: tuple[int, ...],
) -> None:
    """Unlink only the same directory entry and file object that were opened."""
    opened = os.fstat(file_fd)
    try:
        named = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise JournalError(f"cannot re-check owned staging name before unlink: {exc}") from exc
    if _staging_signature(opened) != expected_signature or _staging_signature(named) != expected_signature:
        raise JournalError("staging pathname no longer names the verified opened file")
    try:
        os.unlink(path.name, dir_fd=directory_fd)
        os.fsync(directory_fd)
    except OSError as exc:
        raise JournalError(f"cannot unlink verified staging artifact: {exc}") from exc


def _close_owned_staging(item: tuple[Path, int, int, tuple[int, ...]]) -> None:
    _path, directory_fd, file_fd, _signature = item
    try:
        os.close(file_fd)
    finally:
        os.close(directory_fd)


def _validate_archive(validator: str, archive: Path, roots: list[str]) -> bool:
    result = subprocess.run(
        [sys.executable, validator, str(archive), *roots],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def reconcile(args: argparse.Namespace) -> int:
    state = _secure_state_dir(args.state_dir, create=False)
    backup_dir = Path(args.backup_dir)
    if not backup_dir.is_absolute() or backup_dir == Path("/") or backup_dir.is_symlink():
        raise JournalError("backup directory is not a safe absolute directory")
    records = _read_records(state)
    # Restore records share the append-only journal but are governed by a
    # separate transaction state machine. Backup reconciliation must never
    # interpret Restore events as Backup publication records or delete their
    # operation-scoped snapshot/staging evidence.
    restore_states = _restore_operation_states(records)
    restore_pending = sum(1 for item in restore_states.values() if not item["terminal"])

    operations: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record.get("event") in RESTORE_EVENTS:
            continue
        operations.setdefault(record["operation_id"], []).append(record)

    ambiguous = 0
    recovered = 0
    for operation_id, events in operations.items():
        latest = events[-1]
        if latest["event"] in TERMINAL:
            if latest["event"] == "ambiguous":
                ambiguous += 1
            continue
        start = events[0]
        if start["event"] != "started":
            raise JournalError(f"operation {operation_id} does not begin with started")
        archive_raw = latest.get("archive") or start.get("archive")
        staging_raw = next((e.get("staging") for e in reversed(events) if e.get("staging")), None)
        if not isinstance(archive_raw, str):
            raise JournalError(f"operation {operation_id} has no recorded final archive path")
        archive = Path(archive_raw)
        if not archive.is_absolute() or archive.parent != backup_dir:
            raise JournalError(f"operation {operation_id} archive path escapes backup directory")
        expected_sha = next((e.get("archive_sha256") for e in reversed(events) if e.get("archive_sha256")), None)
        if archive.exists() or archive.is_symlink():
            try:
                st = archive.lstat()
            except OSError as exc:
                raise JournalError(f"cannot inspect published archive for {operation_id}: {exc}") from exc
            actual_sha = None
            if stat.S_ISREG(st.st_mode) and not archive.is_symlink():
                digest = hashlib.sha256()
                with archive.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                actual_sha = digest.hexdigest()
            valid = (
                expected_sha is not None
                and actual_sha == expected_sha
                and _validate_archive(args.validator, archive, args.allowed_root)
            )
            staging_reconciled = valid
            if valid and staging_raw:
                try:
                    staging_item = _safe_owned_staging(
                        staging_raw, backup_dir, operation_id,
                        published_archive_name=archive.name,
                    )
                    if staging_item is not None:
                        staging_path, directory_fd, file_fd, signature = staging_item
                        try:
                            stage_hash = _hash_staging_fd(file_fd, signature)
                            if stage_hash == expected_sha:
                                _unlink_owned_staging(staging_path, directory_fd, file_fd, signature)
                            else:
                                staging_reconciled = False
                        finally:
                            _close_owned_staging(staging_item)
                except (JournalError, OSError):
                    # Keep unsafe or ambiguous staging evidence; never record a
                    # terminal verified event while an operation-owned artifact
                    # could not be reconciled.
                    staging_reconciled = False

            event = "verified" if valid and staging_reconciled else "ambiguous"
            _append(state, {
                "schema": 1, "operation_id": operation_id, "event": event,
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "plan_digest": start["plan_digest"], "destination": str(backup_dir),
                "archive": str(archive), **({"archive_sha256": actual_sha} if actual_sha else {}),
                "recovered": True,
            })
            if event == "verified":
                recovered += 1
            else:
                ambiguous += 1
            continue

        if staging_raw:
            staging_item = _safe_owned_staging(
                staging_raw, backup_dir, operation_id, max_size=None,
            )
            if staging_item is not None:
                staging_path, directory_fd, file_fd, signature = staging_item
                try:
                    _unlink_owned_staging(staging_path, directory_fd, file_fd, signature)
                finally:
                    _close_owned_staging(staging_item)
        _append(state, {
            "schema": 1, "operation_id": operation_id, "event": "interrupted",
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "plan_digest": start["plan_digest"], "destination": str(backup_dir),
            "archive": str(archive), "recovered": True,
        })
        recovered += 1

    print(
        "Backup journal reconciliation: "
        f"recovered={recovered}, ambiguous={ambiguous}, restore_pending={restore_pending}"
    )
    # A pending Restore is deliberately not auto-reconciled here. Return a
    # non-zero status so automation cannot mistake unresolved Restore state
    # for a fully quiescent system.
    return 2 if ambiguous or restore_pending else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--state-dir", required=True)
    append = sub.add_parser("append")
    append.add_argument("--state-dir", required=True)
    append.add_argument("--operation-id", required=True)
    append.add_argument("--event", required=True, choices=sorted(EVENTS))
    append.add_argument("--plan-digest", required=True)
    append.add_argument("--destination", required=True)
    append.add_argument("--archive", required=True)
    append.add_argument("--staging")
    append.add_argument("--archive-sha256")
    recover = sub.add_parser("reconcile")
    recover.add_argument("--state-dir", required=True)
    recover.add_argument("--backup-dir", required=True)
    recover.add_argument("--validator", required=True)
    recover.add_argument("--allowed-root", action="append", default=[])
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare_state(args)
            return 0
        if args.command == "append":
            append_event(args)
            return 0
        return reconcile(args)
    except (JournalError, OSError, ValueError) as exc:
        print(f"backup journal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
