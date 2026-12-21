#!/usr/bin/env python3
"""Read-only verification of journaled Restore snapshot and staging artifacts.

This module does not resume apply, roll back resources, clean up artifacts, or
mutate destination paths. It only verifies that a non-terminal operation's
recorded parents and operation directories still identify the exact private
snapshot/staging artifacts that were prepared.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from backup_archive import (
    ArchiveValidationError,
    inspect_archive_fd,
)
from backup_operation_journal import (
    JournalError,
    inspect_restore_operations,
)
from backup_restore_inputs import (
    RestoreInputsError,
    open_verified_restore_inputs,
)
from backup_restore import (
    RestoreStageError,
    STAGE_PREFIX,
    _manifest_tree,
    _verify_stage_directory,
)
from backup_restore_plan import (
    RestorePlanError,
    revalidate_restore_plan,
)

OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SNAPSHOT_PREFIX = ".sd-restore-before-"
SNAPSHOT_MANIFEST_MAX_BYTES = 64 * 1024 * 1024
SNAPSHOT_BLOB_MAX_BYTES = 1024 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
DIR_IDENTITY_FIELDS = ("device", "inode", "mode", "uid", "gid")


class RestoreRecoveryInspectionError(RuntimeError):
    """The journaled artifacts cannot be safely re-opened or verified."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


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


def _identity(st: os.stat_result) -> dict[str, int]:
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
    }


def _validate_identity(value: Any, label: str) -> dict[str, int]:
    if not isinstance(value, dict) or set(value) != set(DIR_IDENTITY_FIELDS):
        raise RestoreRecoveryInspectionError(f"journal has an invalid {label} identity")
    result: dict[str, int] = {}
    for field in DIR_IDENTITY_FIELDS:
        item = value.get(field)
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            raise RestoreRecoveryInspectionError(f"journal has an invalid {label} identity field {field}")
        result[field] = item
    if result["inode"] == 0 or result["mode"] != 0o700 or result["uid"] != os.geteuid():
        raise RestoreRecoveryInspectionError(f"journal {label} identity is not a private owned directory")
    return result


def _open_absolute_private_directory(path: str, expected: dict[str, int], label: str) -> int:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path == "/"
        or chr(0) in path
        or chr(92) in path
        or os.path.normpath(path) != path
    ):
        raise RestoreRecoveryInspectionError(f"journal {label} path is not a canonical absolute non-root path")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        current_fd = os.open("/", flags)
    except OSError as exc:
        raise RestoreRecoveryInspectionError(f"cannot open filesystem root for {label}: {exc}") from exc
    try:
        for component in path.split("/")[1:]:
            if not component or component in (".", ".."):
                raise RestoreRecoveryInspectionError(f"journal {label} path has an unsafe component")
            try:
                child_fd = os.open(component, flags, dir_fd=current_fd)
            except OSError as exc:
                raise RestoreRecoveryInspectionError(
                    f"cannot safely reopen {label} path component {component!r}: {exc}"
                ) from exc
            os.close(current_fd)
            current_fd = child_fd

        opened = os.fstat(current_fd)
        actual = _identity(opened)
        if (
            not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or actual != expected
        ):
            raise RestoreRecoveryInspectionError(
                f"{label} path no longer resolves to its journaled directory identity"
            )
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _open_artifact_directory(
    parent_fd: int,
    name: str,
    expected_identity: dict[str, int],
    label: str,
) -> int:
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or chr(92) in name
        or chr(0) in name
    ):
        raise RestoreRecoveryInspectionError(f"journal {label} artifact name is not a safe basename")
    try:
        visible = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except OSError as exc:
        raise RestoreRecoveryInspectionError(f"cannot inspect {label} artifact entry: {exc}") from exc
    if not stat.S_ISDIR(visible.st_mode):
        raise RestoreRecoveryInspectionError(f"{label} artifact entry is not a real directory")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        child_fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreRecoveryInspectionError(f"cannot safely open {label} artifact directory: {exc}") from exc
    try:
        opened = os.fstat(child_fd)
        if (
            not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or _identity(visible) != expected_identity
            or _identity(opened) != expected_identity
            or opened.st_dev != os.fstat(parent_fd).st_dev
        ):
            raise RestoreRecoveryInspectionError(
                f"{label} artifact directory was replaced or differs from its journaled identity"
            )
        return child_fd
    except Exception:
        os.close(child_fd)
        raise


def _read_regular_file(
    parent_fd: int,
    name: str,
    label: str,
    *,
    max_bytes: int,
    expected_mode: int = 0o600,
) -> tuple[bytes, dict[str, int]]:
    if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
        raise RestoreRecoveryInspectionError(f"invalid {label} basename")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreRecoveryInspectionError(f"cannot safely open {label}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_nlink != 1
            or stat.S_IMODE(st.st_mode) != expected_mode
            or st.st_size < 0
            or st.st_size > max_bytes
        ):
            raise RestoreRecoveryInspectionError(f"{label} has unsafe type, owner, mode, link count or size")
        data = bytearray()
        offset = 0
        while offset < st.st_size:
            chunk = os.pread(fd, min(CHUNK_SIZE, st.st_size - offset), offset)
            if not chunk:
                raise RestoreRecoveryInspectionError(f"{label} was truncated while reading")
            data.extend(chunk)
            offset += len(chunk)
        if os.pread(fd, 1, st.st_size):
            raise RestoreRecoveryInspectionError(f"{label} grew while reading")
        after = os.fstat(fd)
        if _identity(after) != _identity(st) or after.st_size != st.st_size:
            raise RestoreRecoveryInspectionError(f"{label} changed while being inspected")
        return bytes(data), _identity(st)
    finally:
        os.close(fd)


def _digest_regular_file(
    parent_fd: int,
    name: str,
    label: str,
    *,
    max_bytes: int,
    expected_mode: int = 0o600,
) -> tuple[int, str]:
    if not isinstance(name, str) or not name or "/" in name or name in (".", ".."):
        raise RestoreRecoveryInspectionError(f"invalid {label} basename")
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreRecoveryInspectionError(f"cannot safely open {label}: {exc}") from exc
    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != expected_mode
            or before.st_size < 0
            or before.st_size > max_bytes
        ):
            raise RestoreRecoveryInspectionError(f"{label} has unsafe type, owner, mode, link count or size")
        digest = hashlib.sha256()
        offset = 0
        while offset < before.st_size:
            chunk = os.pread(fd, min(CHUNK_SIZE, before.st_size - offset), offset)
            if not chunk:
                raise RestoreRecoveryInspectionError(f"{label} was truncated while hashing")
            digest.update(chunk)
            offset += len(chunk)
        if os.pread(fd, 1, before.st_size):
            raise RestoreRecoveryInspectionError(f"{label} grew while hashing")
        after = os.fstat(fd)
        if (
            _identity(after) != _identity(before)
            or after.st_size != before.st_size
            or after.st_mtime_ns != before.st_mtime_ns
            or after.st_ctime_ns != before.st_ctime_ns
        ):
            raise RestoreRecoveryInspectionError(f"{label} changed while being hashed")
        return before.st_size, digest.hexdigest()
    finally:
        os.close(fd)


def _verify_snapshot(
    snapshot_fd: int,
    event: dict[str, Any],
    plan: dict[str, Any],
) -> dict[str, Any]:
    payload, manifest_stat = _read_regular_file(
        snapshot_fd,
        "manifest.json",
        "snapshot manifest",
        max_bytes=SNAPSHOT_MANIFEST_MAX_BYTES,
    )
    manifest_file_sha = _sha256(payload)
    if manifest_file_sha != event.get("snapshot_manifest_file_sha256"):
        raise RestoreRecoveryInspectionError("snapshot manifest file digest differs from the journal")

    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RestoreRecoveryInspectionError(f"snapshot manifest is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(document, dict) or _canonical_json(document) != payload:
        raise RestoreRecoveryInspectionError("snapshot manifest is not canonical JSON")

    recorded_snapshot_sha = document.get("snapshot_sha256")
    unsigned = {key: value for key, value in document.items() if key != "snapshot_sha256"}
    calculated_snapshot_sha = _sha256(_canonical_json(unsigned))
    if (
        recorded_snapshot_sha != event.get("snapshot_sha256")
        or calculated_snapshot_sha != recorded_snapshot_sha
    ):
        raise RestoreRecoveryInspectionError("snapshot manifest digest differs from the verified journal digest")

    expected_fields = {
        "schema": 1,
        "operation_id": plan["operation_id"],
        "plan_sha256": plan["plan_sha256"],
        "archive_sha256": plan["archive"]["sha256"],
        "member_manifest_sha256": plan["manifest_sha256"],
        "filesystem_root": plan["filesystem_root"],
        "filesystem_root_identity": plan["filesystem_root_identity"],
        "root_identities": plan["root_identities"],
    }
    for key, value in expected_fields.items():
        if document.get(key) != value:
            raise RestoreRecoveryInspectionError(f"snapshot manifest differs from confirmed plan at {key}")

    resources = document.get("resources")
    if not isinstance(resources, list) or len(resources) != len(plan["resources"]):
        raise RestoreRecoveryInspectionError("snapshot manifest resource inventory differs from the plan")
    if len(resources) != event.get("resource_count"):
        raise RestoreRecoveryInspectionError("snapshot manifest resource count differs from the journal")

    expected_blobs: set[str] = {"manifest.json"}
    total_bytes = 0
    file_count = 0
    for index, (entry, planned) in enumerate(zip(resources, plan["resources"]), 1):
        if not isinstance(entry, dict):
            raise RestoreRecoveryInspectionError("snapshot manifest contains a malformed resource record")
        if (
            entry.get("path") != planned.get("path")
            or entry.get("type") != planned.get("type")
            or entry.get("state") != planned.get("before", {}).get("state")
            or entry.get("before") != planned.get("before")
        ):
            raise RestoreRecoveryInspectionError(
                f"snapshot resource {index} no longer matches the confirmed target fingerprint"
            )

        blob_name = entry.get("blob")
        if blob_name is None:
            if planned["type"] == "file" and planned["before"]["state"] == "present":
                raise RestoreRecoveryInspectionError(f"snapshot lacks a before-state blob for {planned['path']}")
            continue

        expected_blob = f"resource-{index:06d}.blob"
        if blob_name != expected_blob or blob_name in expected_blobs:
            raise RestoreRecoveryInspectionError(f"snapshot has an unsafe or duplicate blob reference: {blob_name!r}")
        expected_blobs.add(blob_name)
        blob_size, blob_digest = _digest_regular_file(
            snapshot_fd,
            blob_name,
            f"snapshot blob {blob_name}",
            max_bytes=SNAPSHOT_BLOB_MAX_BYTES,
        )
        size = entry.get("size")
        digest = entry.get("content_sha256")
        if (
            not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or size != blob_size
            or not isinstance(digest, str)
            or blob_digest != digest
            or digest != planned["before"].get("content_sha256")
        ):
            raise RestoreRecoveryInspectionError(f"snapshot blob {blob_name} does not match the recorded before-state")
        total_bytes += size
        file_count += 1

    if total_bytes != document.get("total_file_bytes") or total_bytes != event.get("total_file_bytes"):
        raise RestoreRecoveryInspectionError("snapshot blob byte total differs from the journal/manifest")
    if set(os.listdir(snapshot_fd)) != expected_blobs:
        raise RestoreRecoveryInspectionError("snapshot operation directory contains missing or unplanned files")

    return {
        "verified": True,
        "snapshot_sha256": calculated_snapshot_sha,
        "manifest_file_sha256": manifest_file_sha,
        "resource_count": len(resources),
        "file_count": file_count,
        "total_file_bytes": total_bytes,
        "manifest_stat": manifest_stat,
    }


def inspect_restore_operation(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    archive_fd: int,
    allowed_roots: list[dict[str, str]],
    plan: dict[str, Any],
    *,
    revalidate_targets: bool = True,
    archive_is_durable_copy: bool = False,
) -> dict[str, Any]:
    """Read-only verify journaled parents, snapshot and staging evidence.

    The caller must supply the original/confirmed archive FD, explicit typed
    allowlist and immutable plan. No filesystem mutation, cleanup, publication,
    apply or rollback is performed.
    """
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreRecoveryInspectionError("invalid Restore operation_id")
    if not isinstance(plan, dict) or plan.get("operation_id") != operation_id:
        raise RestoreRecoveryInspectionError("supplied Restore plan does not match operation_id")
    try:
        states = inspect_restore_operations(state_dir)
    except (JournalError, OSError) as exc:
        raise RestoreRecoveryInspectionError(f"cannot read Restore operation journal: {exc}") from exc
    state = states.get(operation_id)
    if state is None:
        raise RestoreRecoveryInspectionError("Restore operation is not present in the journal")
    events = state.get("events", [])
    if not events or events[0].get("event") != "restore_started":
        raise RestoreRecoveryInspectionError("Restore operation does not begin with restore_started")
    started = events[0]

    if (
        plan.get("apply_ready") is not False
        or started.get("plan_digest") != plan.get("plan_sha256")
        or started.get("archive_sha256") != plan.get("archive", {}).get("sha256")
        or started.get("member_manifest_sha256") != plan.get("manifest_sha256")
        or started.get("root_identities_sha256") != _sha256(_canonical_json(plan.get("root_identities")))
        or started.get("roots") not in (None, plan.get("roots"))
    ):
        raise RestoreRecoveryInspectionError("journaled Restore identity does not match the supplied immutable plan")

    if state.get("terminal"):
        return {
            "operation_id": operation_id,
            "phase": state["phase"],
            "terminal": True,
            "snapshot_verified": bool(state.get("snapshot_verified")),
            "stage_verified": bool(state.get("stage_verified")),
            "recoverable_evidence_verified": False,
            "apply_ready": False,
            "blockers": ["operation-is-terminal", "no-recovery-or-apply-performed"],
        }

    try:
        if revalidate_targets:
            revalidated = revalidate_restore_plan(
                archive_fd,
                allowed_roots,
                plan,
                plan.get("filesystem_root"),
                preserve_confirmed_archive_identity=archive_is_durable_copy,
            )
        else:
            unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
            if (
                not isinstance(plan.get("plan_sha256"), str)
                or _sha256(_canonical_json(unsigned)) != plan.get("plan_sha256")
            ):
                raise RestorePlanError("immutable Restore plan digest is invalid")
            revalidated = {"revalidated": True, "plan_sha256": plan["plan_sha256"]}
        manifest = inspect_archive_fd(
            archive_fd,
            [root["path"] for root in allowed_roots],
            plan.get("filesystem_root", "/"),
        )
    except (ArchiveValidationError, RestorePlanError, OSError, KeyError) as exc:
        raise RestoreRecoveryInspectionError(f"archive/plan revalidation failed: {exc}") from exc
    if (
        not revalidated.get("revalidated")
        or revalidated.get("plan_sha256") != plan.get("plan_sha256")
        or manifest.get("archive", {}).get("sha256") != plan.get("archive", {}).get("sha256")
        or manifest.get("archive", {}).get("size") != plan.get("archive", {}).get("size")
        or not _archive_members_match_plan(manifest, plan)
    ):
        raise RestoreRecoveryInspectionError("archive content, member inventory or destination plan is stale")

    snapshot_parent_fd = _open_absolute_private_directory(
        started["snapshot_parent_path"],
        _validate_identity(started["snapshot_parent_identity"], "snapshot parent"),
        "snapshot parent",
    )
    staging_parent_fd: int | None = None
    snapshot_fd: int | None = None
    staging_fd: int | None = None
    try:
        staging_parent_fd = _open_absolute_private_directory(
            started["staging_parent_path"],
            _validate_identity(started["staging_parent_identity"], "staging parent"),
            "staging parent",
        )

        snapshot_event = next((e for e in events if e.get("event") == "restore_snapshot"), None)
        stage_event = next((e for e in events if e.get("event") == "restore_stage"), None)

        snapshot_result: dict[str, Any] | None = None
        stage_result: dict[str, Any] | None = None

        if snapshot_event is not None:
            snapshot_identity = _validate_identity(
                snapshot_event.get("snapshot_root_identity"), "snapshot operation root"
            )
            snapshot_fd = _open_artifact_directory(
                snapshot_parent_fd,
                started["snapshot_name"],
                snapshot_identity,
                "snapshot",
            )
            snapshot_result = _verify_snapshot(snapshot_fd, snapshot_event, plan)
            final_snapshot_fd = _open_artifact_directory(
                snapshot_parent_fd,
                started["snapshot_name"],
                snapshot_identity,
                "snapshot",
            )
            try:
                final_snapshot_result = _verify_snapshot(final_snapshot_fd, snapshot_event, plan)
                if (
                    final_snapshot_result["snapshot_sha256"] != snapshot_result["snapshot_sha256"]
                    or final_snapshot_result["manifest_file_sha256"] != snapshot_result["manifest_file_sha256"]
                    or final_snapshot_result["total_file_bytes"] != snapshot_result["total_file_bytes"]
                ):
                    raise RestoreRecoveryInspectionError(
                        "snapshot evidence changed during recovery inspection"
                    )
            finally:
                os.close(final_snapshot_fd)

        if stage_event is not None:
            stage_identity = _validate_identity(
                stage_event.get("staging_root_identity"), "staging operation root"
            )
            staging_fd = _open_artifact_directory(
                staging_parent_fd,
                started["staging_name"],
                stage_identity,
                "staging",
            )
            if stage_event.get("staged_manifest_sha256") != plan.get("manifest_sha256"):
                raise RestoreRecoveryInspectionError("staging event manifest digest differs from the confirmed plan")
            expected_tree = _manifest_tree(manifest["members"])
            try:
                file_count, total_bytes = _verify_stage_directory(
                    staging_fd, expected_tree, device=os.fstat(staging_fd).st_dev
                )
            except (OSError, RestoreStageError) as exc:
                raise RestoreRecoveryInspectionError(f"staging tree verification failed: {exc}") from exc
            expected_file_count = sum(1 for member in manifest["members"] if member["type"] == "file")
            expected_total_bytes = sum(
                member["size"] for member in manifest["members"] if member["type"] == "file"
            )
            if (
                file_count != expected_file_count
                or total_bytes != expected_total_bytes
                or file_count != stage_event.get("file_count")
                or total_bytes != stage_event.get("total_file_bytes")
            ):
                raise RestoreRecoveryInspectionError("staging inventory totals differ from the journal/archive")
            stage_result = {
                "verified": True,
                "manifest_sha256": plan["manifest_sha256"],
                "file_count": file_count,
                "total_file_bytes": total_bytes,
                "root_identity": _identity(os.fstat(staging_fd)),
            }
            final_staging_fd = _open_artifact_directory(
                staging_parent_fd,
                started["staging_name"],
                stage_identity,
                "staging",
            )
            try:
                final_file_count, final_total_bytes = _verify_stage_directory(
                    final_staging_fd,
                    expected_tree,
                    device=os.fstat(final_staging_fd).st_dev,
                )
                if (
                    final_file_count != file_count
                    or final_total_bytes != total_bytes
                ):
                    raise RestoreRecoveryInspectionError(
                        "staging evidence changed during recovery inspection"
                    )
            except (OSError, RestoreStageError) as exc:
                raise RestoreRecoveryInspectionError(
                    f"staging tree changed or failed second verification: {exc}"
                ) from exc
            finally:
                os.close(final_staging_fd)

        # Re-open both absolute parent paths at the end so a parent substitution
        # during this read-only inspection is also detected.
        _recheck_parent_path(
            started["snapshot_parent_path"],
            started["snapshot_parent_identity"],
            snapshot_parent_fd,
            "snapshot parent",
        )
        _recheck_parent_path(
            started["staging_parent_path"],
            started["staging_parent_identity"],
            staging_parent_fd,
            "staging parent",
        )
        if revalidate_targets:
            final_plan = revalidate_restore_plan(
                archive_fd,
                allowed_roots,
                plan,
                plan.get("filesystem_root"),
                preserve_confirmed_archive_identity=archive_is_durable_copy,
            )
            if not final_plan.get("revalidated") or final_plan.get("plan_sha256") != plan.get("plan_sha256"):
                raise RestoreRecoveryInspectionError("destination plan changed during artifact inspection")

        try:
            final_states = inspect_restore_operations(state_dir)
        except (JournalError, OSError) as exc:
            raise RestoreRecoveryInspectionError(
                f"cannot re-read Restore journal after artifact inspection: {exc}"
            ) from exc
        final_state = final_states.get(operation_id)
        if final_state is None or final_state.get("events") != events:
            raise RestoreRecoveryInspectionError(
                "Restore journal changed while artifact inspection was in progress"
            )

        snapshot_ok = snapshot_result is not None
        stage_ok = stage_result is not None
        complete = snapshot_ok and stage_ok and state.get("phase") in ("PREPARED", "RECOVERY_REQUIRED")
        blockers: list[str] = []
        if not snapshot_ok:
            blockers.append("verified-snapshot-event-missing")
        if not stage_ok:
            blockers.append("verified-staging-event-missing")
        blockers.append("recovery-executor-not-implemented")
        if not revalidate_targets:
            blockers.append("destination-state-not-classified-by-read-only-inspector")
        return {
            "operation_id": operation_id,
            "phase": state.get("phase"),
            "terminal": False,
            "snapshot": snapshot_result,
            "staging": stage_result,
            "snapshot_verified": snapshot_ok,
            "stage_verified": stage_ok,
            "recoverable_evidence_verified": complete,
            "apply_ready": False,
            "blockers": blockers,
        }
    finally:
        for fd in (snapshot_fd, staging_fd, snapshot_parent_fd, staging_parent_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def inspect_restore_recovery_evidence(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    plan: dict[str, Any],
) -> dict[str, Any]:
    """Verify durable archive/plan and before-state snapshot without staging.

    This is a rollback-only evidence path. It never opens or trusts staged
    replacement bytes. The executor must independently classify destination
    and swap identities before every rollback mutation.
    """
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreRecoveryInspectionError("invalid Restore operation_id")
    if not isinstance(plan, dict) or plan.get("operation_id") != operation_id:
        raise RestoreRecoveryInspectionError("rollback-only plan does not match operation_id")
    try:
        states = inspect_restore_operations(state_dir)
    except (JournalError, OSError) as exc:
        raise RestoreRecoveryInspectionError(f"cannot read Restore operation journal: {exc}") from exc
    state = states.get(operation_id)
    if state is None or state.get("terminal"):
        raise RestoreRecoveryInspectionError("Restore operation is absent or already terminal")
    events = state.get("events", [])
    started = events[0] if events and events[0].get("event") == "restore_started" else None
    if started is None:
        raise RestoreRecoveryInspectionError("Restore operation has no restore_started record")
    snapshot_event = next((e for e in events if e.get("event") == "restore_snapshot"), None)
    if snapshot_event is None:
        raise RestoreRecoveryInspectionError("verified before-state snapshot event is missing")

    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    if (
        plan.get("apply_ready") is not False
        or not isinstance(plan.get("plan_sha256"), str)
        or _sha256(_canonical_json(unsigned)) != plan.get("plan_sha256")
        or plan.get("plan_sha256") != started.get("plan_digest")
        or plan.get("archive", {}).get("sha256") != started.get("archive_sha256")
        or plan.get("manifest_sha256") != started.get("member_manifest_sha256")
        or started.get("root_identities_sha256")
            != _sha256(_canonical_json(plan.get("root_identities")))
    ):
        raise RestoreRecoveryInspectionError("durable plan/archive identity differs from restore_started")

    verified_archive_fd: int | None = None
    snapshot_parent_fd: int | None = None
    snapshot_fd: int | None = None
    try:
        verified_archive_fd, durable_plan = open_verified_restore_inputs(
            started["snapshot_parent_path"],
            started["snapshot_parent_identity"],
            started,
            operation_id,
        )
        if durable_plan != plan:
            raise RestoreRecoveryInspectionError("caller plan differs from the verified durable plan")
        if state.get("phase") not in ("APPLYING", "RECOVERY_REQUIRED"):
            raise RestoreRecoveryInspectionError("rollback-only evidence requires APPLYING or RECOVERY_REQUIRED")
        snapshot_parent_fd = _open_absolute_private_directory(
            started["snapshot_parent_path"],
            _validate_identity(started["snapshot_parent_identity"], "snapshot parent"),
            "snapshot parent",
        )
        snapshot_identity = _validate_identity(
            snapshot_event.get("snapshot_root_identity"), "snapshot operation root"
        )
        snapshot_fd = _open_artifact_directory(
            snapshot_parent_fd,
            started["snapshot_name"],
            snapshot_identity,
            "snapshot",
        )
        snapshot_result = _verify_snapshot(snapshot_fd, snapshot_event, plan)
        final_fd = _open_artifact_directory(
            snapshot_parent_fd,
            started["snapshot_name"],
            snapshot_identity,
            "snapshot",
        )
        try:
            final_snapshot = _verify_snapshot(final_fd, snapshot_event, plan)
            if (
                final_snapshot.get("snapshot_sha256") != snapshot_result.get("snapshot_sha256")
                or final_snapshot.get("manifest_file_sha256") != snapshot_result.get("manifest_file_sha256")
                or final_snapshot.get("total_file_bytes") != snapshot_result.get("total_file_bytes")
            ):
                raise RestoreRecoveryInspectionError("snapshot changed during rollback evidence verification")
        finally:
            os.close(final_fd)

        _recheck_parent_path(
            started["snapshot_parent_path"],
            started["snapshot_parent_identity"],
            snapshot_parent_fd,
            "snapshot parent",
        )
        final_states = inspect_restore_operations(state_dir)
        final_state = final_states.get(operation_id)
        if final_state is None or final_state.get("events") != events:
            raise RestoreRecoveryInspectionError("Restore journal changed during rollback evidence verification")
        return {
            "operation_id": operation_id,
            "phase": state.get("phase"),
            "snapshot": snapshot_result,
            "snapshot_verified": True,
            "stage_checked": False,
            "stage_verified": None,
            "staging_trusted": False,
            "rollback_only": True,
            "apply_ready": False,
        }
    except RestoreRecoveryInspectionError:
        raise
    except (OSError, KeyError, TypeError, ValueError, RestoreInputsError, JournalError) as exc:
        raise RestoreRecoveryInspectionError(
            f"rollback-only durable evidence verification failed: {exc}"
        ) from exc
    finally:
        for fd in (snapshot_fd, snapshot_parent_fd, verified_archive_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def rediscover_restore_operation(
    state_dir: str | os.PathLike[str],
    operation_id: str,
) -> dict[str, Any]:
    """Re-open durable plan/archive inputs and inspect an operation after restart.

    This API does not depend on the caller's original archive FD or in-memory
    plan. For PREPARED operations it also revalidates the original destination
    fingerprints. For later/incomplete phases it verifies immutable inputs and
    snapshot/stage evidence without treating changed destinations as stale;
    actual per-resource crash classification/execution remains unimplemented.
    """
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreRecoveryInspectionError("invalid Restore operation_id")
    try:
        states = inspect_restore_operations(state_dir)
    except (JournalError, OSError) as exc:
        raise RestoreRecoveryInspectionError(f"cannot read Restore operation journal: {exc}") from exc
    state = states.get(operation_id)
    if state is None:
        raise RestoreRecoveryInspectionError("Restore operation is not present in the journal")
    events = state.get("events", [])
    if not events or events[0].get("event") != "restore_started":
        raise RestoreRecoveryInspectionError("Restore operation does not begin with restore_started")
    started = events[0]
    phase = state.get("phase")

    def unavailable(reason: str) -> dict[str, Any]:
        try:
            final_states = inspect_restore_operations(state_dir)
        except (JournalError, OSError) as exc:
            raise RestoreRecoveryInspectionError(
                f"cannot re-read Restore journal after incomplete rediscovery: {exc}"
            ) from exc
        final_state = final_states.get(operation_id)
        if final_state is None or final_state.get("events") != events:
            raise RestoreRecoveryInspectionError("Restore journal changed during incomplete rediscovery")
        return {
            "operation_id": operation_id,
            "phase": phase,
            "terminal": bool(state.get("terminal")),
            "inputs_verified": False,
            "archive_sha256": started.get("archive_sha256"),
            "archive_size": started.get("source_archive_size"),
            "plan_sha256": started.get("plan_digest"),
            "manifest_sha256": started.get("member_manifest_sha256"),
            "resource_steps": dict(state.get("resource_steps", {})),
            "inspection": None,
            "apply_ready": False,
            "blockers": ["durable-input-bundle-unavailable-or-invalid", reason],
        }

    if state.get("input_bundle") is None:
        return unavailable("durable input metadata is absent from restore_started")

    archive_fd: int | None = None
    try:
        try:
            archive_fd, plan = open_verified_restore_inputs(
                started["snapshot_parent_path"],
                started["snapshot_parent_identity"],
                started,
                operation_id,
            )
        except (RestoreInputsError, OSError, KeyError, TypeError) as exc:
            return unavailable(str(exc))
        verify_original_targets = phase == "PREPARED" and not state.get("resource_steps")
        inspection = inspect_restore_operation(
            state_dir,
            operation_id,
            archive_fd,
            plan.get("roots", []),
            plan,
            revalidate_targets=verify_original_targets,
            archive_is_durable_copy=True,
        )
        try:
            final_states = inspect_restore_operations(state_dir)
        except (JournalError, OSError) as exc:
            raise RestoreRecoveryInspectionError(
                f"cannot re-read Restore journal after rediscovery: {exc}"
            ) from exc
        final_state = final_states.get(operation_id)
        if final_state is None or final_state.get("events") != events:
            raise RestoreRecoveryInspectionError("Restore journal changed during restart rediscovery")
        return {
            "operation_id": operation_id,
            "phase": phase,
            "terminal": bool(state.get("terminal")),
            "inputs_verified": True,
            "archive_sha256": started["archive_sha256"],
            "archive_size": started["source_archive_size"],
            "plan_sha256": plan["plan_sha256"],
            "manifest_sha256": plan["manifest_sha256"],
            "resource_steps": dict(state.get("resource_steps", {})),
            "inspection": inspection,
            "apply_ready": False,
            "blockers": (
                list(inspection.get("blockers", []))
                if not state.get("terminal")
                else ["operation-is-terminal", "no-recovery-or-apply-performed"]
            ),
        }
    except (OSError, KeyError, TypeError) as exc:
        raise RestoreRecoveryInspectionError(f"durable Restore rediscovery failed: {exc}") from exc
    finally:
        if archive_fd is not None:
            os.close(archive_fd)


def _recheck_parent_path(
    path: str,
    identity: dict[str, int],
    pinned_fd: int,
    label: str,
) -> None:
    reopened = _open_absolute_private_directory(path, _validate_identity(identity, label), label)
    try:
        if _identity(os.fstat(reopened)) != _identity(os.fstat(pinned_fd)):
            raise RestoreRecoveryInspectionError(f"{label} was replaced during recovery inspection")
    finally:
        os.close(reopened)


