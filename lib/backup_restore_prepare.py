#!/usr/bin/env python3
"""Prepare a Restore operation through journaled snapshot and private staging.

This coordinator stops at PREPARED. It never writes to destination roots,
publishes staged files, changes ownership/modes, or authorizes apply.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

from backup_operation_journal import (
    JournalError,
    acquire_operation_lock,
    append_restore_event,
)
from backup_restore import RestoreStageError, STAGE_PREFIX, stage_archive_fd
from backup_restore_plan import RestorePlanError, revalidate_restore_plan
from backup_restore_snapshot import (
    RestoreSnapshotError,
    SNAPSHOT_PREFIX,
    create_current_state_snapshot,
)


OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class RestorePrepareError(RuntimeError):
    """Preparation failed; any journaled artifacts remain for manual recovery."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _root_specs(allowed_roots: list[dict[str, str]]) -> list[dict[str, str]]:
    if not isinstance(allowed_roots, list) or not allowed_roots:
        raise RestorePrepareError("Restore requires an explicit non-empty destination root list")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for root in allowed_roots:
        if not isinstance(root, dict):
            raise RestorePrepareError("each destination root must declare path and kind")
        path, kind = root.get("path"), root.get("kind")
        if not isinstance(path, str) or not path.startswith("/") or kind not in ("directory", "file"):
            raise RestorePrepareError("destination root must have an absolute path and explicit directory/file kind")
        if path in seen:
            raise RestorePrepareError(f"duplicate destination root: {path}")
        seen.add(path)
        result.append({"path": path, "kind": kind})
    return sorted(result, key=lambda item: (item["path"], item["kind"]))


def _assert_private_parent(fd: int, label: str) -> os.stat_result:
    try:
        st = os.fstat(fd)
    except OSError as exc:
        raise RestorePrepareError(f"cannot inspect {label} descriptor: {exc}") from exc
    if (
        not stat.S_ISDIR(st.st_mode)
        or st.st_uid != os.geteuid()
        or stat.S_IMODE(st.st_mode) != 0o700
    ):
        raise RestorePrepareError(f"{label} must be an owned directory with mode 0700")
    return st


def _journal(
    state_dir: str | os.PathLike[str],
    plan: dict[str, Any],
    event: str,
    snapshot_name: str,
    staging_name: str,
    root_identities_sha256: str,
    **details: Any,
) -> dict[str, Any]:
    return append_restore_event(
        state_dir=state_dir,
        operation_id=plan["operation_id"],
        event=event,
        plan_digest=plan["plan_sha256"],
        archive_sha256=plan["archive"]["sha256"],
        member_manifest_sha256=plan["manifest_sha256"],
        snapshot_name=snapshot_name,
        staging_name=staging_name,
        root_identities_sha256=root_identities_sha256,
        **details,
    )


def _mark_recovery_required(
    state_dir: str | os.PathLike[str],
    plan: dict[str, Any],
    snapshot_name: str,
    staging_name: str,
    root_identities_sha256: str,
    reason: str,
) -> None:
    try:
        _journal(
            state_dir,
            plan,
            "restore_phase",
            snapshot_name,
            staging_name,
            root_identities_sha256,
            phase="RECOVERY_REQUIRED",
        )
    except (JournalError, OSError) as journal_exc:
        raise RestorePrepareError(
            f"{reason}; additionally could not append RECOVERY_REQUIRED to the journal: {journal_exc}"
        ) from journal_exc


def prepare_restore_operation(
    archive_fd: int,
    allowed_roots: list[dict[str, str]],
    plan: dict[str, Any],
    state_dir: str | os.PathLike[str],
    snapshot_parent_fd: int,
    staging_parent_fd: int,
) -> dict[str, Any]:
    """Journal and verify the snapshot/stage artifacts, stopping at PREPARED.

    The same shared Backup/Restore operation lock is held from initial plan
    revalidation through both artifact verifications and the PREPARED record.
    On a failure after restore_started, RECOVERY_REQUIRED is appended where
    possible; partial snapshot/staging directories are never removed.
    """
    if not isinstance(plan, dict) or plan.get("schema") != 1:
        raise RestorePrepareError("unsupported or malformed Restore plan")
    operation_id = plan.get("operation_id")
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestorePrepareError("invalid Restore operation_id")
    if plan.get("apply_ready") is not False:
        raise RestorePrepareError("Restore preparation accepts only a non-applicable read-only plan")
    roots = _root_specs(allowed_roots)
    if roots != plan.get("roots"):
        raise RestorePrepareError("allowed destination roots differ from the immutable Restore plan")

    snapshot_name = f"{SNAPSHOT_PREFIX}{operation_id}"
    staging_name = f"{STAGE_PREFIX}{operation_id}"
    root_identities = plan.get("root_identities")
    if not isinstance(root_identities, list):
        raise RestorePrepareError("Restore plan has no canonical destination root identity list")
    root_identities_sha256 = _sha256(root_identities)
    # Reject unusable artifact parents before creating a journaled operation.
    _assert_private_parent(snapshot_parent_fd, "snapshot parent")
    _assert_private_parent(staging_parent_fd, "staging parent")
    lock_fd: int | None = None
    started = False

    try:
        lock_fd = acquire_operation_lock(state_dir, nonblocking=True)
        try:
            revalidated = revalidate_restore_plan(
                archive_fd, roots, plan, plan.get("filesystem_root")
            )
        except (RestorePlanError, OSError, KeyError) as exc:
            raise RestorePrepareError(f"Restore plan is stale before journal start: {exc}") from exc
        if not revalidated.get("revalidated") or revalidated.get("plan_sha256") != plan.get("plan_sha256"):
            raise RestorePrepareError("Restore plan revalidation did not confirm the requested immutable plan")

        _journal(
            state_dir, plan, "restore_started",
            snapshot_name, staging_name, root_identities_sha256,
        )
        started = True

        try:
            snapshot = create_current_state_snapshot(
                archive_fd, roots, plan, snapshot_parent_fd
            )
            if (
                snapshot.get("verified") is not True
                or snapshot.get("operation_id") != operation_id
                or snapshot.get("snapshot_name") != snapshot_name
                or snapshot.get("resource_count") != len(plan["resources"])
                or not isinstance(snapshot.get("total_file_bytes"), int)
                or isinstance(snapshot.get("total_file_bytes"), bool)
                or snapshot.get("total_file_bytes") < 0
                or snapshot.get("retained") is not True
                or not re.fullmatch(r"[0-9a-f]{64}", str(snapshot.get("snapshot_sha256", "")))
                or not re.fullmatch(r"[0-9a-f]{64}", str(snapshot.get("manifest_file_sha256", "")))
            ):
                raise RestorePrepareError("current-state snapshot did not return a verified, operation-bound result")
            _journal(
                state_dir, plan, "restore_snapshot",
                snapshot_name, staging_name, root_identities_sha256,
                snapshot_sha256=snapshot["snapshot_sha256"],
                snapshot_manifest_file_sha256=snapshot["manifest_file_sha256"],
                resource_count=snapshot["resource_count"],
                total_file_bytes=snapshot["total_file_bytes"],
            )
        except Exception as exc:
            reason = f"Restore snapshot preparation failed: {exc}"
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256, reason,
            )
            raise RestorePrepareError(f"{reason}; operation marked RECOVERY_REQUIRED") from exc

        try:
            staged = stage_archive_fd(
                archive_fd,
                staging_parent_fd,
                operation_id,
                [root["path"] for root in roots],
                plan["manifest_sha256"],
            )
            expected_file_count = sum(1 for resource in plan["resources"] if resource["type"] == "file")
            expected_total_bytes = sum(
                resource["expected_size"] for resource in plan["resources"]
                if resource["type"] == "file"
            )
            if (
                staged.get("verified") is not True
                or staged.get("operation_id") != operation_id
                or staged.get("staging_name") != staging_name
                or staged.get("manifest_sha256") != plan["manifest_sha256"]
                or staged.get("files") != expected_file_count
                or staged.get("total_bytes") != expected_total_bytes
            ):
                raise RestorePrepareError("Restore staging did not return a verified, plan-bound result")
            _journal(
                state_dir, plan, "restore_stage",
                snapshot_name, staging_name, root_identities_sha256,
                staged_manifest_sha256=staged["manifest_sha256"],
                file_count=staged["files"],
                total_file_bytes=staged["total_bytes"],
            )
        except Exception as exc:
            reason = f"Restore archive staging failed: {exc}"
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256, reason,
            )
            raise RestorePrepareError(f"{reason}; operation marked RECOVERY_REQUIRED") from exc

        _journal(
            state_dir, plan, "restore_phase",
            snapshot_name, staging_name, root_identities_sha256,
            phase="PREPARED",
        )
        return {
            "operation_id": operation_id,
            "phase": "PREPARED",
            "plan_sha256": plan["plan_sha256"],
            "snapshot": snapshot,
            "staging": staged,
            "prepared": True,
            "apply_ready": False,
            "blockers": list(plan.get("blockers", [])),
        }
    except (JournalError, OSError) as exc:
        if started:
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256, f"Restore preparation journal/lock failure: {exc}",
            )
        raise RestorePrepareError(f"Restore preparation refused: {exc}") from exc
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


if __name__ == "__main__":
    raise SystemExit("This module is a library and has no standalone CLI.")
