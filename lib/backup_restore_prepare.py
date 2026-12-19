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
import stat
from typing import Any

from backup_operation_journal import (
    JournalError,
    acquire_operation_lock,
    append_restore_event,
)
from backup_restore import STAGE_PREFIX, stage_archive_fd
from backup_restore_plan import RestorePlanError, revalidate_restore_plan
from backup_restore_inputs import (
    RestoreInputsError,
    create_restore_inputs_directory,
    describe_restore_inputs,
    open_verified_restore_inputs,
    persist_restore_inputs,
)
from backup_restore_snapshot import (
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


def _open_absolute_private_directory(path: str, label: str) -> int:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path == "/"
        or chr(0) in path
        or chr(92) in path
        or os.path.normpath(path) != path
    ):
        raise RestorePrepareError(f"{label} path must be a canonical absolute non-root path")

    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        current_fd = os.open("/", flags)
    except OSError as exc:
        raise RestorePrepareError(f"cannot open filesystem root while resolving {label}: {exc}") from exc

    try:
        for component in path.split("/")[1:]:
            if not component or component in (".", ".."):
                raise RestorePrepareError(f"{label} path contains a non-canonical component")
            try:
                child_fd = os.open(component, flags, dir_fd=current_fd)
            except OSError as exc:
                raise RestorePrepareError(
                    f"cannot safely open {label} path component {component!r}: {exc}"
                ) from exc
            os.close(current_fd)
            current_fd = child_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _parent_identity(st: os.stat_result) -> dict[str, int]:
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
    }


def _assert_private_parent(
    fd: int,
    label: str,
    path: str,
    expected_identity: dict[str, int] | None = None,
) -> dict[str, int]:
    path_fd = _open_absolute_private_directory(path, label)
    try:
        try:
            descriptor_st = os.fstat(fd)
            path_st = os.fstat(path_fd)
        except OSError as exc:
            raise RestorePrepareError(f"cannot inspect {label} identity: {exc}") from exc

        for st in (descriptor_st, path_st):
            if (
                not stat.S_ISDIR(st.st_mode)
                or st.st_uid != os.geteuid()
                or stat.S_IMODE(st.st_mode) != 0o700
            ):
                raise RestorePrepareError(f"{label} must be an owned directory with mode 0700")

        descriptor_identity = _parent_identity(descriptor_st)
        path_identity = _parent_identity(path_st)
        if descriptor_identity != path_identity:
            raise RestorePrepareError(
                f"{label} path does not resolve to the caller-supplied pinned directory descriptor"
            )
        if expected_identity is not None and descriptor_identity != expected_identity:
            raise RestorePrepareError(f"{label} path or directory identity changed during preparation")
        return descriptor_identity
    finally:
        os.close(path_fd)


def _private_directory_identity(value: Any, label: str) -> dict[str, int]:
    fields = ("device", "inode", "mode", "uid", "gid")
    if not isinstance(value, dict) or set(value) != set(fields):
        raise RestorePrepareError(f"{label} identity is missing or malformed")
    result: dict[str, int] = {}
    for field in fields:
        item = value.get(field)
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            raise RestorePrepareError(f"{label} identity has an invalid {field}")
        result[field] = item
    if (
        result["inode"] == 0
        or result["mode"] != 0o700
        or result["uid"] != os.geteuid()
    ):
        raise RestorePrepareError(f"{label} identity is not a private effective-user-owned directory")
    return result


def _assert_private_artifact_directory(
    parent_fd: int,
    name: str,
    expected_identity: dict[str, int],
    label: str,
) -> None:
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or chr(92) in name
        or chr(0) in name
    ):
        raise RestorePrepareError(f"{label} artifact name is not a safe basename")
    try:
        visible = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except OSError as exc:
        raise RestorePrepareError(f"cannot inspect visible {label} directory entry: {exc}") from exc
    if not stat.S_ISDIR(visible.st_mode):
        raise RestorePrepareError(f"visible {label} artifact is not a real directory")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        artifact_fd = os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        raise RestorePrepareError(f"cannot safely open {label} artifact directory: {exc}") from exc
    try:
        opened = os.fstat(artifact_fd)
        visible_identity = _parent_identity(visible)
        opened_identity = _parent_identity(opened)
        if (
            not stat.S_ISDIR(opened.st_mode)
            or opened.st_uid != os.geteuid()
            or stat.S_IMODE(opened.st_mode) != 0o700
            or visible_identity != expected_identity
            or opened_identity != expected_identity
        ):
            raise RestorePrepareError(
                f"{label} artifact directory was replaced or no longer matches its journaled identity"
            )
    finally:
        os.close(artifact_fd)


def _journal(
    state_dir: str | os.PathLike[str],
    plan: dict[str, Any],
    event: str,
    snapshot_name: str,
    staging_name: str,
    root_identities_sha256: str,
    snapshot_parent_path: str,
    snapshot_parent_identity: dict[str, int],
    staging_parent_path: str,
    staging_parent_identity: dict[str, int],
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
        snapshot_parent_path=snapshot_parent_path,
        snapshot_parent_identity=snapshot_parent_identity,
        staging_parent_path=staging_parent_path,
        staging_parent_identity=staging_parent_identity,
        **details,
    )


def _mark_recovery_required(
    state_dir: str | os.PathLike[str],
    plan: dict[str, Any],
    snapshot_name: str,
    staging_name: str,
    root_identities_sha256: str,
    snapshot_parent_path: str,
    snapshot_parent_identity: dict[str, int],
    staging_parent_path: str,
    staging_parent_identity: dict[str, int],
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
            snapshot_parent_path,
            snapshot_parent_identity,
            staging_parent_path,
            staging_parent_identity,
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
    snapshot_parent_path: str,
    staging_parent_path: str,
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
    # Pin the caller-supplied descriptors to canonical, no-symlink absolute
    # paths. Persist these paths and stable identities so a future recovery
    # process can reopen and verify the exact same parent directories.
    snapshot_parent_identity = _assert_private_parent(
        snapshot_parent_fd, "snapshot parent", snapshot_parent_path
    )
    staging_parent_identity = _assert_private_parent(
        staging_parent_fd, "staging parent", staging_parent_path
    )
    lock_fd: int | None = None
    inputs_fd: int | None = None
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

        # The operation-scoped input directory is pinned before the first
        # journal event. A crash before restore_started leaves only an
        # unreferenced private directory; a crash after it leaves a journaled
        # identity and expected digests for restart rediscovery.
        input_metadata = describe_restore_inputs(archive_fd, plan)
        inputs_name, inputs_fd, inputs_root_identity = create_restore_inputs_directory(
            snapshot_parent_fd, operation_id
        )
        if inputs_name != input_metadata["inputs_name"]:
            raise RestorePrepareError("durable input directory name differs from operation identity")
        started_event = _journal(
            state_dir, plan, "restore_started",
            snapshot_name, staging_name, root_identities_sha256,
            snapshot_parent_path, snapshot_parent_identity,
            staging_parent_path, staging_parent_identity,
            inputs_name=inputs_name,
            inputs_root_identity=inputs_root_identity,
            plan_file_sha256=input_metadata["plan_file_sha256"],
            plan_file_size=input_metadata["plan_file_size"],
            source_archive_sha256=input_metadata["source_archive_sha256"],
            source_archive_size=input_metadata["source_archive_size"],
        )
        started = True

        try:
            persisted_inputs = persist_restore_inputs(
                inputs_fd, archive_fd, plan, input_metadata
            )
            if persisted_inputs.get("verified") is not True:
                raise RestorePrepareError("durable Restore input bundle did not verify")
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
            snapshot_root_identity = _private_directory_identity(
                snapshot.get("snapshot_root"), "snapshot operation root"
            )
            _journal(
                state_dir, plan, "restore_snapshot",
                snapshot_name, staging_name, root_identities_sha256,
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                snapshot_sha256=snapshot["snapshot_sha256"],
                snapshot_manifest_file_sha256=snapshot["manifest_file_sha256"],
                snapshot_root_identity=snapshot_root_identity,
                resource_count=snapshot["resource_count"],
                total_file_bytes=snapshot["total_file_bytes"],
            )
            _assert_private_artifact_directory(
                snapshot_parent_fd, snapshot_name, snapshot_root_identity,
                "snapshot",
            )
        except Exception as exc:
            reason = f"Restore snapshot preparation failed: {exc}"
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256,
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                reason,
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
            staging_root_identity = _private_directory_identity(
                staged.get("root"), "staging operation root"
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
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                staged_manifest_sha256=staged["manifest_sha256"],
                staging_root_identity=staging_root_identity,
                file_count=staged["files"],
                total_file_bytes=staged["total_bytes"],
            )
            _assert_private_artifact_directory(
                staging_parent_fd, staging_name, staging_root_identity,
                "staging",
            )
        except Exception as exc:
            reason = f"Restore archive staging failed: {exc}"
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256,
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                reason,
            )
            raise RestorePrepareError(f"{reason}; operation marked RECOVERY_REQUIRED") from exc

        try:
            _assert_private_artifact_directory(
                snapshot_parent_fd, inputs_name, inputs_root_identity,
                "durable input",
            )
            verified_archive_fd, verified_plan = open_verified_restore_inputs(
                snapshot_parent_path,
                snapshot_parent_identity,
                started_event,
                operation_id,
            )
            try:
                if verified_plan != plan:
                    raise RestorePrepareError("durable input plan differs from the in-memory confirmed plan")
            finally:
                os.close(verified_archive_fd)
            final_revalidated = revalidate_restore_plan(
                archive_fd, roots, plan, plan.get("filesystem_root")
            )
            if (
                not final_revalidated.get("revalidated")
                or final_revalidated.get("plan_sha256") != plan.get("plan_sha256")
            ):
                raise RestorePrepareError("destination state changed during preparation; refusing PREPARED")
            _assert_private_artifact_directory(
                snapshot_parent_fd, inputs_name, inputs_root_identity,
                "durable input",
            )
            _assert_private_parent(
                snapshot_parent_fd, "snapshot parent", snapshot_parent_path,
                snapshot_parent_identity,
            )
            _assert_private_parent(
                staging_parent_fd, "staging parent", staging_parent_path,
                staging_parent_identity,
            )
            _assert_private_artifact_directory(
                snapshot_parent_fd, snapshot_name, snapshot_root_identity,
                "snapshot",
            )
            _assert_private_artifact_directory(
                staging_parent_fd, staging_name, staging_root_identity,
                "staging",
            )
        except (RestorePrepareError, RestoreInputsError, RestorePlanError, OSError) as exc:
            reason = f"Restore final preparation revalidation failed: {exc}"
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256,
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                reason,
            )
            raise RestorePrepareError(f"{reason}; operation marked RECOVERY_REQUIRED") from exc

        _journal(
            state_dir, plan, "restore_phase",
            snapshot_name, staging_name, root_identities_sha256,
            snapshot_parent_path, snapshot_parent_identity,
            staging_parent_path, staging_parent_identity,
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
    except (JournalError, RestoreInputsError, OSError) as exc:
        if started:
            _mark_recovery_required(
                state_dir, plan, snapshot_name, staging_name,
                root_identities_sha256,
                snapshot_parent_path, snapshot_parent_identity,
                staging_parent_path, staging_parent_identity,
                f"Restore preparation journal/lock failure: {exc}",
            )
        raise RestorePrepareError(f"Restore preparation refused: {exc}") from exc
    finally:
        if inputs_fd is not None:
            os.close(inputs_fd)
        if lock_fd is not None:
            os.close(lock_fd)


if __name__ == "__main__":
    raise SystemExit("This module is a library and has no standalone CLI.")
