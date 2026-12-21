#!/usr/bin/env python3
"""Journal-driven, fail-closed Restore Apply and rollback recovery executor.

This module is intentionally not imported by the CLI, menu or action registry.
Callers must supply an explicit confirmation boolean. It supports only
existing regular single-link file targets and unchanged existing directories.
Absent targets, partial swaps and unrecognized external state fail closed.

Recovery policy is rollback-to-before-state, never blind resume. It classifies
the durable journal and current destination/swap pair after process restart,
then rolls back proven applied resources in reverse resource order.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, Callable

from backup_operation_journal import (
    JournalError,
    acquire_operation_lock,
    append_restore_event,
    inspect_restore_operations,
)
import backup_restore_publication as publication
from backup_restore_inputs import (
    RestoreInputsError,
    open_verified_restore_inputs,
)
from backup_restore_plan import (
    RestorePlanError,
    _open_absolute_directory,
)
from backup_restore_recovery import (
    RestoreRecoveryInspectionError,
    _open_absolute_private_directory,
    _open_artifact_directory,
    inspect_restore_operation,
    inspect_restore_recovery_evidence,
)

FaultHook = Callable[[str, int | None], None]


class RestoreExecutionError(RuntimeError):
    """Apply/recovery refused or stopped without claiming transaction success."""


def _require_unprivileged_restore_principal() -> None:
    """Fail closed for root or processes holding Linux capabilities.

    UID exclusivity itself is a deployment invariant and cannot be proven from
    inside a process: another process with the same UID remains in the threat
    model. The service must therefore use a dedicated non-login UID.
    """
    if os.geteuid() == 0:
        raise RestoreExecutionError("Restore Apply/Recovery is prohibited under the root effective UID")
    try:
        status = Path("/proc/self/status").read_text(encoding="ascii")
    except OSError as exc:
        raise RestoreExecutionError(
            f"cannot verify Restore process capabilities from /proc/self/status: {exc}"
        ) from exc
    capability_values: dict[str, int] = {}
    for line in status.splitlines():
        name, separator, raw_value = line.partition(":")
        if separator and name in ("CapEff", "CapPrm", "CapAmb"):
            try:
                capability_values[name] = int(raw_value.strip(), 16)
            except ValueError as exc:
                raise RestoreExecutionError(
                    f"cannot parse Restore process capability field {name}"
                ) from exc
    if set(capability_values) != {"CapEff", "CapPrm", "CapAmb"}:
        raise RestoreExecutionError("cannot verify all Restore process capability sets")
    if any(capability_values.values()):
        raise RestoreExecutionError(
            "Restore Apply/Recovery refuses a process with effective, permitted or ambient Linux capabilities"
        )


def _identity(st: os.stat_result) -> dict[str, int]:
    return publication._identity(st)


def _stable_identity(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = ("device", "inode", "mode", "uid", "gid")
    return (
        isinstance(left, dict)
        and isinstance(right, dict)
        and all(left.get(key) == right.get(key) for key in keys)
    )


def _fault(hook: FaultHook | None, point: str, resource_index: int | None) -> None:
    if hook is not None:
        hook(point, resource_index)


def _started_event(state: dict[str, Any]) -> dict[str, Any]:
    events = state.get("events")
    if not isinstance(events, list) or not events or events[0].get("event") != "restore_started":
        raise RestoreExecutionError("Restore journal has no durable restore_started record")
    return events[0]


def _event_args(started: dict[str, Any]) -> tuple[Any, ...]:
    return (
        started["operation_id"],
        started["plan_digest"],
        started["archive_sha256"],
        started["member_manifest_sha256"],
        started["snapshot_name"],
        started["staging_name"],
        started["root_identities_sha256"],
        started["snapshot_parent_path"],
        started["snapshot_parent_identity"],
        started["staging_parent_path"],
        started["staging_parent_identity"],
    )


def _append_phase(state_dir: str | os.PathLike[str], started: dict[str, Any], phase: str) -> None:
    append_restore_event(
        state_dir,
        *_event_args(started)[:1],
        "restore_phase",
        *_event_args(started)[1:],
        phase=phase,
    )


def _append_resource(
    state_dir: str | os.PathLike[str],
    started: dict[str, Any],
    plan: dict[str, Any],
    resource_index: int,
    resource: dict[str, Any],
    parent_identity: dict[str, int],
    *,
    step: str,
    classification: str,
    expected_identity: dict[str, int] | None = None,
    observed_identity: dict[str, int] | None = None,
    counterpart_identity: dict[str, int] | None = None,
) -> None:
    before = resource.get("before", {})
    if resource.get("type") != "file" or before.get("state") != "present":
        raise RestoreExecutionError("per-resource journal writes currently require an existing file target")
    temporary_name = publication.resource_temp_name(plan["operation_id"], resource_index)
    snapshot_blob = f"resource-{resource_index + 1:06d}.blob"
    action = (
        "apply" if step in ("apply_intent", "apply_ready", "applied")
        else "rollback" if step in ("rollback_intent", "rolled_back")
        else "recovery"
    )
    append_restore_event(
        state_dir,
        *_event_args(started)[:1],
        "restore_resource",
        *_event_args(started)[1:],
        resource_index=resource_index,
        resource_path=resource["path"],
        resource_type="file",
        step=step,
        before_state="present",
        before_sha256=before["content_sha256"],
        after_sha256=resource["expected_sha256"],
        snapshot_blob=snapshot_blob,
        action=action,
        before_identity=before["metadata"],
        parent_identity=parent_identity,
        expected_identity=expected_identity,
        observed_identity=observed_identity,
        counterpart_identity=counterpart_identity,
        expected_size=resource["expected_size"],
        temporary_name=temporary_name,
        classification=classification,
    )


def _verify_journal_resource_bindings(
    state: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    """Require every journal resource to bind to the immutable planned member."""
    planned_files = {
        index: resource
        for index, resource in enumerate(plan.get("resources", []))
        if isinstance(resource, dict) and resource.get("type") == "file"
    }
    progress_map = state.get("resource_progress", {})
    steps = state.get("resource_steps", {})
    if not isinstance(progress_map, dict) or not isinstance(steps, dict):
        raise RestoreExecutionError("Restore journal resource projection is malformed")
    if set(steps) - set(progress_map):
        raise RestoreExecutionError("Restore journal has resource steps without resource evidence")

    for raw_index, progress in progress_map.items():
        if (
            not isinstance(raw_index, int)
            or isinstance(raw_index, bool)
            or raw_index not in planned_files
            or not isinstance(progress, dict)
        ):
            raise RestoreExecutionError(
                f"Restore journal resource index {raw_index!r} is not a planned file member"
            )
        planned = planned_files[raw_index]
        before = planned.get("before", {})
        expected_fields = {
            "resource_path": planned.get("path"),
            "resource_type": "file",
            "before_state": "present",
            "before_identity": before.get("metadata"),
            "before_sha256": before.get("content_sha256"),
            "after_sha256": planned.get("expected_sha256"),
            "expected_size": planned.get("expected_size"),
            "snapshot_blob": f"resource-{raw_index + 1:06d}.blob",
            "temporary_name": publication.resource_temp_name(plan["operation_id"], raw_index),
        }
        mismatched = [
            field for field, expected in expected_fields.items()
            if progress.get(field) != expected
        ]
        if mismatched:
            raise RestoreExecutionError(
                f"Restore journal resource {raw_index} differs from its immutable plan at: "
                f"{', '.join(mismatched)}"
            )


def _load_operation(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    *,
    revalidate_targets: bool,
) -> tuple[int, dict[str, Any], dict[str, Any], dict[str, Any]]:
    try:
        states = inspect_restore_operations(state_dir)
    except (JournalError, OSError) as exc:
        raise RestoreExecutionError(f"cannot read Restore operation journal: {exc}") from exc
    state = states.get(operation_id)
    if state is None:
        raise RestoreExecutionError("Restore operation is not present in the journal")
    if state.get("terminal"):
        raise RestoreExecutionError("Restore operation is already terminal")
    started = _started_event(state)
    try:
        archive_fd, plan = open_verified_restore_inputs(
            started["snapshot_parent_path"],
            started["snapshot_parent_identity"],
            started,
            operation_id,
        )
        if revalidate_targets:
            inspection = inspect_restore_operation(
                state_dir,
                operation_id,
                archive_fd,
                plan.get("roots", []),
                plan,
                revalidate_targets=True,
                archive_is_durable_copy=True,
            )
        else:
            inspection = inspect_restore_recovery_evidence(state_dir, operation_id, plan)
    except (
        RestoreInputsError,
        RestoreRecoveryInspectionError,
        RestorePlanError,
        JournalError,
        OSError,
        KeyError,
        TypeError,
    ) as exc:
        try:
            if "archive_fd" in locals():
                os.close(archive_fd)
        except OSError:
            pass
        raise RestoreExecutionError(f"durable Restore evidence verification failed: {exc}") from exc

    if inspection.get("snapshot_verified") is not True:
        os.close(archive_fd)
        raise RestoreExecutionError("Restore before-state snapshot evidence is incomplete or unverified")
    if revalidate_targets and inspection.get("stage_verified") is not True:
        os.close(archive_fd)
        raise RestoreExecutionError("Restore staging evidence is incomplete or unverified")
    if not revalidate_targets and inspection.get("rollback_only") is not True:
        os.close(archive_fd)
        raise RestoreExecutionError("Restore rollback-only evidence contract was not satisfied")
    try:
        refreshed = inspect_restore_operations(state_dir)
        final_state = refreshed.get(operation_id)
        if final_state is None or final_state.get("events") != state.get("events"):
            raise RestoreExecutionError("Restore journal changed while loading the transaction")
        _verify_journal_resource_bindings(final_state, plan)
    except RestoreExecutionError:
        os.close(archive_fd)
        raise
    except (JournalError, OSError) as exc:
        os.close(archive_fd)
        raise RestoreExecutionError(f"cannot confirm stable Restore journal: {exc}") from exc
    return archive_fd, plan, final_state, inspection


def _open_chain(
    base_fd: int,
    components: list[str],
    expected_chain: list[dict[str, Any]] | None = None,
) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current_fd = os.dup(base_fd)
    try:
        for index, component in enumerate(components):
            if not component or component in (".", "..") or "/" in component or "\\" in component:
                raise RestoreExecutionError("destination path contains an unsafe component")
            child_fd = os.open(component, flags, dir_fd=current_fd)
            child_st = os.fstat(child_fd)
            if not stat.S_ISDIR(child_st.st_mode):
                os.close(child_fd)
                raise RestoreExecutionError("destination parent component is not a real directory")
            if child_st.st_uid != os.geteuid() or stat.S_IMODE(child_st.st_mode) & 0o022:
                os.close(child_fd)
                raise RestoreExecutionError(
                    "destination namespace component is not exclusively controlled by the Restore effective user"
                )
            if expected_chain is not None:
                if index >= len(expected_chain) or not _stable_identity(
                    _identity(child_st), expected_chain[index]
                ):
                    os.close(child_fd)
                    raise RestoreExecutionError("destination parent chain differs from the immutable plan")
            os.close(current_fd)
            current_fd = child_fd
        if expected_chain is not None and len(components) != len(expected_chain):
            raise RestoreExecutionError("destination parent chain length differs from the immutable plan")
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _resource_root(
    plan: dict[str, Any],
    resource: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    root_specs = {item["path"]: item for item in plan["roots"]}
    root_identities = {item["path"]: item for item in plan["root_identities"]}
    root_path = resource.get("root")
    spec = root_specs.get(root_path)
    identity = root_identities.get(root_path)
    if spec is None or identity is None or spec.get("kind") != resource.get("root_kind"):
        raise RestoreExecutionError("Restore resource refers to an unknown or mismatched destination root")
    return spec, identity


def _open_resource_parent(
    plan: dict[str, Any],
    resource: dict[str, Any],
) -> tuple[int, str, str, dict[str, int]]:
    """Reopen a target's parent by descriptor and verify planned stable identities."""
    spec, root_identity = _resource_root(plan, resource)
    fs_root_path = plan["filesystem_root"]
    fs_root_fd = _open_absolute_directory(fs_root_path)
    try:
        fs_root_st = os.fstat(fs_root_fd)
        if not _stable_identity(_identity(fs_root_st), plan["filesystem_root_identity"]):
            raise RestoreExecutionError("filesystem_root identity differs from the immutable plan")
        if fs_root_st.st_uid != os.geteuid() or stat.S_IMODE(fs_root_st.st_mode) & 0o022:
            raise RestoreExecutionError(
                "filesystem_root is not exclusively controlled by the Restore effective user"
            )
        root_parts = spec["path"].strip("/").split("/")
        root_relative = "/".join(root_parts)
        before = resource["before"]

        if spec["kind"] == "directory":
            root_fd = _open_chain(fs_root_fd, root_parts, root_identity.get("chain", []))
            try:
                if not _stable_identity(_identity(os.fstat(root_fd)), root_identity.get("identity")):
                    raise RestoreExecutionError("configured destination root changed")
                relative = resource["path"][len(root_relative):].lstrip("/")
                if not relative:
                    raise RestoreExecutionError("resource is the configured directory root and has no file parent")
                relative_parts = relative.split("/")
                if any(part in ("", ".", "..") for part in relative_parts):
                    raise RestoreExecutionError("resource path is not canonical relative to its root")
                parent_parts = relative_parts[:-1]
                before_chain = before.get("parent_chain")
                if not isinstance(before_chain, list) or len(before_chain) != len(parent_parts) + 1:
                    raise RestoreExecutionError("resource lacks its complete planned parent-chain identity")
                expected_root = before_chain[0].get("metadata", {})
                if not _stable_identity(_identity(os.fstat(root_fd)), expected_root):
                    raise RestoreExecutionError("resource root differs from its planned parent chain")
                expected_nested = [entry.get("metadata", {}) for entry in before_chain[1:]]
                parent_fd = _open_chain(root_fd, parent_parts, expected_nested)
            finally:
                os.close(root_fd)
            parent_actual = _identity(os.fstat(parent_fd))
            expected_parent = before_chain[-1].get("metadata", {})
            if not _stable_identity(parent_actual, expected_parent):
                os.close(parent_fd)
                raise RestoreExecutionError("destination parent identity differs from the immutable plan")
            parent_relative = "/".join([root_relative, *parent_parts])
            parent_path = os.path.normpath(os.path.join(fs_root_path, parent_relative))
            return parent_fd, relative_parts[-1], parent_path, parent_actual

        if resource["path"] != root_relative or resource.get("type") != "file":
            raise RestoreExecutionError("file destination root only supports its exact regular-file resource")
        parent_parts = root_parts[:-1]
        parent_fd = _open_chain(fs_root_fd, parent_parts, root_identity.get("chain", []))
        parent_actual = _identity(os.fstat(parent_fd))
        if not _stable_identity(parent_actual, root_identity.get("parent_identity")):
            os.close(parent_fd)
            raise RestoreExecutionError("file-root parent identity differs from the immutable plan")
        parent_relative = "/".join(parent_parts)
        parent_path = os.path.normpath(os.path.join(fs_root_path, parent_relative))
        return parent_fd, root_parts[-1], parent_path, parent_actual
    finally:
        os.close(fs_root_fd)


def _verify_directory_resource(plan: dict[str, Any], resource: dict[str, Any]) -> None:
    spec, root_identity = _resource_root(plan, resource)
    expected = resource.get("before", {}).get("metadata")
    if resource.get("before", {}).get("state") != "present" or not isinstance(expected, dict):
        raise RestoreExecutionError(f"directory target was absent before Restore: {resource['path']}")
    if spec["kind"] == "directory" and resource["path"] == "/".join(spec["path"].strip("/").split("/")):
        fs_fd = _open_absolute_directory(plan["filesystem_root"])
        try:
            root_fd = _open_chain(fs_fd, spec["path"].strip("/").split("/"), root_identity.get("chain", []))
            try:
                if not _stable_identity(_identity(os.fstat(root_fd)), expected):
                    raise RestoreExecutionError(f"directory target changed: {resource['path']}")
            finally:
                os.close(root_fd)
        finally:
            os.close(fs_fd)
        return

    parent_fd, basename, _parent_path, _parent_identity = _open_resource_parent(plan, resource)
    try:
        try:
            visible = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
        except OSError as exc:
            raise RestoreExecutionError(f"cannot inspect directory target {resource['path']}: {exc}") from exc
        if not stat.S_ISDIR(visible.st_mode):
            raise RestoreExecutionError(f"directory target changed type: {resource['path']}")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        target_fd = os.open(basename, flags, dir_fd=parent_fd)
        try:
            if not _stable_identity(_identity(os.fstat(target_fd)), expected):
                raise RestoreExecutionError(f"directory target changed identity: {resource['path']}")
        finally:
            os.close(target_fd)
    finally:
        os.close(parent_fd)


def _verify_file_before(
    parent_fd: int,
    basename: str,
    resource: dict[str, Any],
) -> dict[str, int]:
    before = resource["before"]
    if before.get("state") != "present" or before.get("type") != "file":
        raise RestoreExecutionError(f"absent or non-file destination remains blocked: {resource['path']}")
    publication._require_exclusive_file_writer(before["metadata"])
    observed = publication._read_regular_at(parent_fd, basename)
    if (
        observed.get("state") != "regular"
        or not publication._same_object(observed.get("identity", {}), before.get("metadata"))
        or observed.get("sha256") != before.get("content_sha256")
    ):
        raise RestoreExecutionError(f"destination target changed after Observe/Plan: {resource['path']}")
    return observed["identity"]


def _open_staging_root(started: dict[str, Any], state: dict[str, Any]) -> tuple[int, int]:
    stage_event = next((item for item in state["events"] if item.get("event") == "restore_stage"), None)
    if stage_event is None:
        raise RestoreExecutionError("Restore staging journal event is missing")
    parent_fd = _open_absolute_private_directory(
        started["staging_parent_path"],
        started["staging_parent_identity"],
        "staging parent",
    )
    try:
        stage_fd = _open_artifact_directory(
            parent_fd,
            started["staging_name"],
            stage_event["staging_root_identity"],
            "staging",
        )
    except Exception:
        os.close(parent_fd)
        raise
    return parent_fd, stage_fd


def _record_recovery_required_phase(
    state_dir: str | os.PathLike[str],
    started: dict[str, Any],
) -> None:
    try:
        states = inspect_restore_operations(state_dir)
        state = states.get(started["operation_id"])
        if state is not None and not state.get("terminal") and state.get("phase") != "RECOVERY_REQUIRED":
            _append_phase(state_dir, started, "RECOVERY_REQUIRED")
    except Exception:
        # The durable non-terminal APPLYING state itself is sufficient to force
        # restart recovery. Never disguise a journal write failure as success.
        pass


def _resource_details(
    plan: dict[str, Any],
    index: int,
    resource: dict[str, Any],
    parent_identity: dict[str, int],
    progress: dict[str, Any] | None,
) -> dict[str, Any]:
    before = resource["before"]
    return {
        "parent_identity": (
            progress.get("parent_identity", parent_identity)
            if progress is not None
            else parent_identity
        ),
        "expected_identity": (
            progress.get("expected_identity")
            if progress is not None
            else None
        ),
        "before_identity": before["metadata"],
        "before_sha256": before["content_sha256"],
        "after_sha256": resource["expected_sha256"],
        "snapshot_blob": f"resource-{index + 1:06d}.blob",
        "expected_size": resource["expected_size"],
        "temporary_name": publication.resource_temp_name(plan["operation_id"], index),
    }


def _append_observation(
    state_dir: str | os.PathLike[str],
    started: dict[str, Any],
    plan: dict[str, Any],
    index: int,
    resource: dict[str, Any],
    details: dict[str, Any],
    classification: str,
    target_identity: dict[str, int] | None,
    counterpart_identity: dict[str, int] | None,
) -> None:
    _append_resource(
        state_dir, started, plan, index, resource, details["parent_identity"],
        step="recovery_observed",
        classification=classification,
        expected_identity=details.get("expected_identity"),
        observed_identity=target_identity,
        counterpart_identity=counterpart_identity,
    )


def _recognize_unjournaled_prepared_swap(
    parent_fd: int,
    target_name: str,
    temporary_name: str,
    resource: dict[str, Any],
) -> dict[str, Any]:
    """Recognize a fully written/read-back swap whose apply_ready append was interrupted.

    A digest/size/metadata match is required. Any incomplete or unexpected
    entry remains partial/ambiguous and is never deleted or overwritten.
    """
    before = resource["before"]
    target = publication._read_regular_at(parent_fd, target_name)
    temporary = publication._read_regular_at(parent_fd, temporary_name)
    target_is_before = (
        target.get("state") == "regular"
        and publication._same_object(target.get("identity", {}), before["metadata"])
        and target.get("sha256") == before["content_sha256"]
    )
    if not target_is_before:
        return {"classification": "conflict", "target": target, "temporary": temporary}
    if temporary.get("state") == "absent":
        return {"classification": "not_applied", "target": target, "temporary": temporary}
    if temporary.get("state") != "regular":
        return {"classification": "partial", "target": target, "temporary": temporary}
    identity = temporary.get("identity", {})
    valid = (
        identity.get("device") == before["metadata"].get("device")
        and identity.get("uid") == before["metadata"].get("uid")
        and identity.get("gid") == before["metadata"].get("gid")
        and identity.get("mode") == before["metadata"].get("mode")
        and identity.get("nlink") == 1
        and identity.get("size") == resource["expected_size"]
        and temporary.get("sha256") == resource["expected_sha256"]
    )
    return {
        "classification": "prepared" if valid else "partial",
        "target": target,
        "temporary": temporary,
        "expected_identity": identity if valid else None,
    }


def _classify_resource(
    parent_fd: int,
    parent_path: str,
    current_parent_identity: dict[str, int],
    index: int,
    plan: dict[str, Any],
    resource: dict[str, Any],
    expected_identity: dict[str, int] | None,
) -> dict[str, Any]:
    return publication.classify_file_exchange(
        parent_fd,
        parent_path,
        current_parent_identity,
        resource["path"].rsplit("/", 1)[-1],
        publication.resource_temp_name(plan["operation_id"], index),
        before_state="present",
        before_identity=resource["before"]["metadata"],
        before_sha256=resource["before"]["content_sha256"],
        expected_identity=expected_identity,
        after_sha256=resource["expected_sha256"],
        expected_size=resource["expected_size"],
    )


def _publication_fault_adapter(
    fault_hook: FaultHook | None,
    resource_index: int,
) -> Callable[[str, int, int], None] | None:
    if fault_hook is None:
        return None

    def forward(point: str, offset: int, total: int) -> None:
        _fault(fault_hook, f"publication_{point}", resource_index)

    return forward


def run_restore_apply(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    *,
    confirmed: bool = False,
    fault_hook: FaultHook | None = None,
) -> dict[str, Any]:
    """Apply a PREPARED operation using durable intents and per-resource results.

    This is an internal library API only. It is not wired to CLI/menu/action
    registry. Explicit caller confirmation is mandatory. Any normal exception
    after APPLYING is journaled as RECOVERY_REQUIRED where possible; abrupt
    BaseException/process termination leaves a rediscoverable APPLYING window.
    """
    if confirmed is not True:
        raise RestoreExecutionError("explicit Restore confirmation is required")
    _require_unprivileged_restore_principal()
    lock_fd: int | None = None
    archive_fd: int | None = None
    staging_parent_fd: int | None = None
    staging_fd: int | None = None
    started: dict[str, Any] | None = None
    applying = False
    try:
        lock_fd = acquire_operation_lock(state_dir, nonblocking=True)
        try:
            states = inspect_restore_operations(state_dir)
        except (JournalError, OSError) as exc:
            raise RestoreExecutionError(f"cannot read Restore operation journal: {exc}") from exc
        state = states.get(operation_id)
        if state is None:
            raise RestoreExecutionError("Restore operation is not present in the journal")
        if state.get("terminal"):
            return {
                "operation_id": operation_id,
                "phase": state.get("phase"),
                "already_terminal": True,
                "apply_ready": False,
            }
        if state.get("phase") != "PREPARED":
            raise RestoreExecutionError(
                f"Apply requires PREPARED; current phase is {state.get('phase')}. Use recovery for non-terminal APPLYING."
            )

        archive_fd, plan, state, inspection = _load_operation(
            state_dir, operation_id, revalidate_targets=True
        )
        started = _started_event(state)
        remaining_blockers = [
            blocker for blocker in plan.get("blockers", [])
            if blocker != "destination-publication-apply-and-recovery-not-implemented"
        ]
        if remaining_blockers:
            raise RestoreExecutionError(f"Restore plan contains unsupported blockers: {remaining_blockers}")

        # Preflight every target before the first destination mutation. No
        # absent target or absent parent is created by this executor.
        for resource_index, resource in enumerate(plan["resources"]):
            before = resource.get("before", {})
            if before.get("state") != "present":
                raise RestoreExecutionError(
                    f"absent target remains blocked by policy: {resource['path']}"
                )
            if resource["type"] == "dir":
                _verify_directory_resource(plan, resource)
                continue
            if resource["type"] != "file":
                raise RestoreExecutionError(f"unsupported Restore resource type: {resource['type']}")
            parent_fd, basename, parent_path, parent_identity = _open_resource_parent(plan, resource)
            try:
                _verify_file_before(parent_fd, basename, resource)
                publication._require_safe_parent(parent_fd, parent_path, parent_identity)
                temporary = publication._read_regular_at(
                    parent_fd,
                    publication.resource_temp_name(operation_id, resource_index),
                )
                if temporary.get("state") != "absent":
                    raise RestoreExecutionError(
                        f"operation swap path already exists or is unsafe; preserving it: {resource['path']}"
                    )
            finally:
                os.close(parent_fd)

        staging_parent_fd, staging_fd = _open_staging_root(started, state)
        _append_phase(state_dir, started, "APPLYING")
        applying = True
        file_resources = [
            (index, resource)
            for index, resource in enumerate(plan["resources"])
            if resource["type"] == "file"
        ]
        for index, resource in file_resources:
            parent_fd, basename, parent_path, current_parent_identity = _open_resource_parent(plan, resource)
            staged_fd: int | None = None
            try:
                before_identity = _verify_file_before(parent_fd, basename, resource)
                details = _resource_details(plan, index, resource, current_parent_identity, None)
                _fault(fault_hook, "before_apply_intent", index)
                _append_resource(
                    state_dir, started, plan, index, resource, details["parent_identity"],
                    step="apply_intent",
                    classification="intent",
                )
                _fault(fault_hook, "after_apply_intent", index)

                relative_stage_path = resource["path"]
                staged_fd = publication.open_staged_regular_file(staging_fd, relative_stage_path)
                prepared = publication.prepare_destination_file(
                    staged_fd,
                    parent_fd,
                    parent_path,
                    current_parent_identity,
                    operation_id,
                    index,
                    target_name=basename,
                    before_identity=before_identity,
                    before_sha256=resource["before"]["content_sha256"],
                    after_sha256=resource["expected_sha256"],
                    expected_size=resource["expected_size"],
                    fault_hook=_publication_fault_adapter(fault_hook, index),
                )
                _fault(fault_hook, "after_swap_created_before_ready", index)
                _append_resource(
                    state_dir, started, plan, index, resource, details["parent_identity"],
                    step="apply_ready",
                    classification="ready",
                    expected_identity=prepared["expected_identity"],
                    observed_identity=prepared["observed_identity"],
                    counterpart_identity=None,
                )
                _fault(fault_hook, "after_apply_ready", index)

                published = publication.exchange_prepared_file(
                    parent_fd,
                    parent_path,
                    current_parent_identity,
                    basename,
                    prepared["temporary_name"],
                    before_state="present",
                    before_identity=before_identity,
                    before_sha256=resource["before"]["content_sha256"],
                    expected_identity=prepared["expected_identity"],
                    after_sha256=resource["expected_sha256"],
                    expected_size=resource["expected_size"],
                )
                _fault(fault_hook, "after_publication_readback", index)
                observed = _classify_resource(
                    parent_fd, parent_path, current_parent_identity,
                    index, plan, resource, prepared["expected_identity"],
                )
                if published.get("classification") != "applied" or observed.get("classification") != "applied":
                    _append_resource(
                        state_dir, started, plan, index, resource, details["parent_identity"],
                        step="recovery_required",
                        classification="recovery_required",
                        expected_identity=prepared["expected_identity"],
                        observed_identity=observed.get("target", {}).get("identity"),
                        counterpart_identity=observed.get("temporary", {}).get("identity"),
                    )
                    _append_phase(state_dir, started, "RECOVERY_REQUIRED")
                    applying = False
                    return {
                        "operation_id": operation_id,
                        "phase": "RECOVERY_REQUIRED",
                        "applied_resources": index,
                        "blockers": ["publication-read-back-ambiguous"],
                        "apply_ready": False,
                    }
                _append_resource(
                    state_dir, started, plan, index, resource, details["parent_identity"],
                    step="applied",
                    classification="applied",
                    expected_identity=prepared["expected_identity"],
                    observed_identity=observed["target"]["identity"],
                    counterpart_identity=observed["temporary"]["identity"],
                )
                _fault(fault_hook, "after_applied", index)
            finally:
                if staged_fd is not None:
                    os.close(staged_fd)
                os.close(parent_fd)

        # Final independent pass: no earlier resource may have drifted while
        # later resources were being published.
        states = inspect_restore_operations(state_dir)
        final_state = states[operation_id]
        for index, resource in enumerate(plan["resources"]):
            if resource["type"] == "dir":
                try:
                    _verify_directory_resource(plan, resource)
                except RestoreExecutionError as exc:
                    _record_recovery_required_phase(state_dir, started)
                    applying = False
                    return {
                        "operation_id": operation_id,
                        "phase": "RECOVERY_REQUIRED",
                        "blockers": [str(exc)],
                        "apply_ready": False,
                    }
                continue
            parent_fd, basename, parent_path, current_parent_identity = _open_resource_parent(plan, resource)
            try:
                progress = final_state.get("resource_progress", {}).get(index)
                expected_identity = progress.get("expected_identity") if progress else None
                observed = _classify_resource(
                    parent_fd, parent_path, current_parent_identity,
                    index, plan, resource, expected_identity,
                )
                if observed.get("classification") != "applied":
                    if progress is not None:
                        _append_resource(
                            state_dir, started, plan, index, resource,
                            progress["parent_identity"],
                            step="recovery_required",
                            classification="recovery_required",
                            expected_identity=expected_identity,
                            observed_identity=observed.get("target", {}).get("identity"),
                            counterpart_identity=observed.get("temporary", {}).get("identity"),
                        )
                    _record_recovery_required_phase(state_dir, started)
                    applying = False
                    return {
                        "operation_id": operation_id,
                        "phase": "RECOVERY_REQUIRED",
                        "blockers": [f"final resource verification failed: {resource['path']}"],
                        "apply_ready": False,
                    }
            finally:
                os.close(parent_fd)

        _fault(fault_hook, "before_transaction_commit", None)
        _append_phase(state_dir, started, "COMMITTED")
        applying = False
        return {
            "operation_id": operation_id,
            "phase": "COMMITTED",
            "applied_resources": len(file_resources),
            "apply_ready": False,
            "snapshot_retained": True,
            "staging_retained": True,
        }
    except Exception as exc:
        if applying and started is not None:
            _record_recovery_required_phase(state_dir, started)
        if isinstance(exc, RestoreExecutionError):
            raise
        raise RestoreExecutionError(f"Restore Apply stopped without success: {exc}") from exc
    finally:
        for fd in (staging_fd, staging_parent_fd, archive_fd, lock_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def recover_restore_operation(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    *,
    confirmed: bool = False,
    fault_hook: FaultHook | None = None,
) -> dict[str, Any]:
    """Rediscover a non-terminal transaction and roll back proven changes.

    Recovery never resumes Apply. It classifies every resource from the durable
    plan/journal and current target/swap pair, then restores the before-state
    in reverse manifest order. Unknown/partial/external states are retained.
    """
    if confirmed is not True:
        raise RestoreExecutionError("explicit Restore recovery confirmation is required")
    _require_unprivileged_restore_principal()
    lock_fd: int | None = None
    archive_fd: int | None = None
    blockers: list[str] = []
    started: dict[str, Any] | None = None
    try:
        lock_fd = acquire_operation_lock(state_dir, nonblocking=True)
        try:
            states = inspect_restore_operations(state_dir)
        except (JournalError, OSError) as exc:
            raise RestoreExecutionError(f"cannot read Restore operation journal: {exc}") from exc
        state = states.get(operation_id)
        if state is None:
            raise RestoreExecutionError("Restore operation is not present in the journal")
        if state.get("terminal"):
            return {
                "operation_id": operation_id,
                "phase": state.get("phase"),
                "already_terminal": True,
                "already_rolled_back": state.get("phase") == "ROLLED_BACK",
                "apply_ready": False,
            }
        if state.get("phase") == "PREPARED":
            return {
                "operation_id": operation_id,
                "phase": "PREPARED",
                "no_destination_mutations": True,
                "blockers": ["operation-was-not-applied"],
                "apply_ready": False,
            }
        if state.get("phase") not in ("APPLYING", "RECOVERY_REQUIRED"):
            raise RestoreExecutionError(f"operation cannot be recovered from phase {state.get('phase')}")

        archive_fd, plan, state, inspection = _load_operation(
            state_dir, operation_id, revalidate_targets=False
        )
        started = _started_event(state)
        if state.get("phase") == "APPLYING":
            _append_phase(state_dir, started, "RECOVERY_REQUIRED")

        file_resources = [
            (index, resource)
            for index, resource in reversed(list(enumerate(plan["resources"])))
            if resource["type"] == "file"
        ]
        for index, resource in file_resources:
            progress = state.get("resource_progress", {}).get(index)
            try:
                parent_fd, basename, parent_path, current_parent_identity = _open_resource_parent(plan, resource)
            except Exception as exc:
                blockers.append(f"{resource['path']}: cannot reopen pinned destination parent: {exc}")
                if progress is not None and progress.get("step") != "rolled_back":
                    details = _resource_details(
                        plan, index, resource, progress["parent_identity"], progress
                    )
                    _append_observation(
                        state_dir, started, plan, index, resource, details,
                        "conflict", None, None,
                    )
                    _append_resource(
                        state_dir, started, plan, index, resource, details["parent_identity"],
                        step="recovery_required",
                        classification="recovery_required",
                        expected_identity=progress.get("expected_identity"),
                    )
                continue

            try:
                details = _resource_details(
                    plan, index, resource, current_parent_identity, progress
                )
                expected_identity = progress.get("expected_identity") if progress else None
                observed = _classify_resource(
                    parent_fd, parent_path, current_parent_identity,
                    index, plan, resource, expected_identity,
                )

                # If preparation completed/read-back succeeded but the
                # apply_ready event was interrupted, reconstruct its identity
                # from the deterministic private swap, exact digest and
                # metadata policy. Never infer readiness from intent alone.
                if (
                    progress is not None
                    and progress.get("step") in ("apply_intent", "recovery_required")
                    and expected_identity is None
                    and observed.get("classification") == "partial"
                ):
                    recognized = _recognize_unjournaled_prepared_swap(
                        parent_fd,
                        basename,
                        details["temporary_name"],
                        resource,
                    )
                    if recognized.get("classification") == "prepared":
                        expected_identity = recognized["expected_identity"]
                        _append_resource(
                            state_dir, started, plan, index, resource, details["parent_identity"],
                            step="apply_ready",
                            classification="ready",
                            expected_identity=expected_identity,
                            observed_identity=recognized["target"]["identity"],
                            counterpart_identity=None,
                        )
                        observed = _classify_resource(
                            parent_fd, parent_path, current_parent_identity,
                            index, plan, resource, expected_identity,
                        )
                        progress = {
                            "step": "apply_ready",
                            "expected_identity": expected_identity,
                            "parent_identity": details["parent_identity"],
                        }
                    else:
                        observed = recognized

                classification = observed.get("classification")
                target_identity = observed.get("target", {}).get("identity")
                counterpart_identity = observed.get("temporary", {}).get("identity")
                current_details = _resource_details(
                    plan, index, resource, current_parent_identity, progress
                )
                _append_observation(
                    state_dir, started, plan, index, resource, current_details,
                    classification or "unknown",
                    target_identity,
                    counterpart_identity,
                )
                _fault(fault_hook, "after_recovery_observation", index)

                if progress is not None and progress.get("step") == "rolled_back":
                    if classification == "prepared":
                        continue
                    blockers.append(f"{resource['path']}: previously rolled-back resource no longer matches its before-state")
                    continue

                if classification == "not_applied":
                    current_step = progress.get("step") if progress is not None else None
                    if (
                        expected_identity is None
                        and current_step in (None, "apply_intent", "recovery_required")
                    ):
                        # No publication was performed. Persist a concrete
                        # before-state observation rather than leaving this
                        # resource at INTENT when the transaction terminates.
                        _append_resource(
                            state_dir, started, plan, index, resource,
                            current_details["parent_identity"],
                            step="not_applied",
                            classification="not_applied",
                            observed_identity=target_identity,
                            counterpart_identity=None,
                        )
                    elif (
                        expected_identity is not None
                        and current_step in (
                            "apply_ready", "applied", "rollback_intent",
                            "recovery_required",
                        )
                    ):
                        # The target inode/content/metadata match the original
                        # before-state and the operation swap is absent. This
                        # independently verifies rollback completion even when
                        # an external actor removed the counterpart evidence.
                        _append_resource(
                            state_dir, started, plan, index, resource,
                            current_details["parent_identity"],
                            step="before_state_verified",
                            classification="unchanged",
                            expected_identity=expected_identity,
                            observed_identity=target_identity,
                            counterpart_identity=None,
                        )
                    continue
                if classification not in ("prepared", "applied"):
                    blockers.append(f"{resource['path']}: ambiguous state {classification}; preserved without mutation")
                    if progress is None or progress.get("step") != "rolled_back":
                        _append_resource(
                            state_dir, started, plan, index, resource, current_details["parent_identity"],
                            step="recovery_required",
                            classification="recovery_required",
                            expected_identity=expected_identity,
                            observed_identity=target_identity,
                            counterpart_identity=counterpart_identity,
                        )
                    continue

                if progress is None or progress.get("step") != "rollback_intent":
                    # For a prepared-but-not-published swap, target and
                    # counterpart identities are still present and proven.
                    _append_resource(
                        state_dir, started, plan, index, resource, current_details["parent_identity"],
                        step="rollback_intent",
                        classification="intent",
                        expected_identity=expected_identity,
                        observed_identity=target_identity,
                        counterpart_identity=counterpart_identity,
                    )
                _fault(fault_hook, "after_rollback_intent", index)

                rollback_result = publication.rollback_file_exchange(
                    parent_fd,
                    parent_path,
                    current_parent_identity,
                    basename,
                    details["temporary_name"],
                    before_state="present",
                    before_identity=resource["before"]["metadata"],
                    before_sha256=resource["before"]["content_sha256"],
                    expected_identity=expected_identity,
                    after_sha256=resource["expected_sha256"],
                    expected_size=resource["expected_size"],
                )
                _fault(fault_hook, "after_rollback_readback", index)
                after = _classify_resource(
                    parent_fd, parent_path, current_parent_identity,
                    index, plan, resource, expected_identity,
                )
                if after.get("classification") != "prepared":
                    blockers.append(f"{resource['path']}: rollback read-back is ambiguous; evidence preserved")
                    _append_resource(
                        state_dir, started, plan, index, resource, current_details["parent_identity"],
                        step="recovery_required",
                        classification="recovery_required",
                        expected_identity=expected_identity,
                        observed_identity=after.get("target", {}).get("identity"),
                        counterpart_identity=after.get("temporary", {}).get("identity"),
                    )
                    continue
                _append_resource(
                    state_dir, started, plan, index, resource, current_details["parent_identity"],
                    step="rolled_back",
                    classification="rolled_back",
                    expected_identity=expected_identity,
                    observed_identity=after["target"]["identity"],
                    counterpart_identity=after["temporary"]["identity"],
                )
                _fault(fault_hook, "after_rolled_back", index)
            except Exception as exc:
                blockers.append(f"{resource['path']}: {exc}")
                try:
                    refreshed = inspect_restore_operations(state_dir)
                    current_progress = refreshed[operation_id].get("resource_progress", {}).get(index)
                    if current_progress is None or current_progress.get("step") not in ("rolled_back",):
                        latest_expected = (
                            current_progress.get("expected_identity")
                            if current_progress else expected_identity
                        )
                        _append_resource(
                            state_dir, started, plan, index, resource,
                            current_progress["parent_identity"] if current_progress else details["parent_identity"],
                            step="recovery_required",
                            classification="recovery_required",
                            expected_identity=latest_expected,
                        )
                except Exception:
                    pass
            finally:
                os.close(parent_fd)

        # Existing directories are never modified by Apply; verify their
        # stable inode/owner/mode identities after all file rollback work.
        for resource in plan["resources"]:
            if resource["type"] == "dir":
                try:
                    _verify_directory_resource(plan, resource)
                except Exception as exc:
                    blockers.append(f"{resource['path']}: directory state is not the confirmed pre-state: {exc}")

        # An independent final sweep must prove every file is at its before
        # fingerprint. A known staged swap may remain as retained evidence.
        refreshed = inspect_restore_operations(state_dir)
        final_state = refreshed[operation_id]
        for index, resource in enumerate(plan["resources"]):
            if resource["type"] != "file":
                continue
            progress = final_state.get("resource_progress", {}).get(index)
            expected_identity = progress.get("expected_identity") if progress else None
            try:
                parent_fd, basename, parent_path, current_parent_identity = _open_resource_parent(plan, resource)
                try:
                    final = _classify_resource(
                        parent_fd, parent_path, current_parent_identity,
                        index, plan, resource, expected_identity,
                    )
                finally:
                    os.close(parent_fd)
            except Exception as exc:
                blockers.append(f"{resource['path']}: final destination inspection failed: {exc}")
                continue
            if final.get("classification") not in ("not_applied", "prepared"):
                blockers.append(f"{resource['path']}: final state is {final.get('classification')}, not the confirmed before-state")

        if blockers:
            current = inspect_restore_operations(state_dir)[operation_id]
            if current.get("phase") != "RECOVERY_REQUIRED":
                _append_phase(state_dir, started, "RECOVERY_REQUIRED")
            return {
                "operation_id": operation_id,
                "phase": "RECOVERY_REQUIRED",
                "rolled_back_resources": sum(
                    1 for value in current.get("resource_progress", {}).values()
                    if value.get("step") == "rolled_back"
                ),
                "blockers": blockers,
                "apply_ready": False,
            }

        current = inspect_restore_operations(state_dir)[operation_id]
        if current.get("phase") == "RECOVERY_REQUIRED":
            _append_phase(state_dir, started, "APPLYING")
        _fault(fault_hook, "before_rollback_terminal", None)
        _append_phase(state_dir, started, "ROLLED_BACK")
        return {
            "operation_id": operation_id,
            "phase": "ROLLED_BACK",
            "rolled_back_resources": sum(
                1 for value in current.get("resource_progress", {}).values()
                if value.get("step") == "rolled_back"
            ),
            "apply_ready": False,
            "snapshot_retained": True,
            "staging_retained": True,
            "staging_verified": False,
            "staging_used_for_rollback": False,
        }
    except Exception as exc:
        if started is not None:
            _record_recovery_required_phase(state_dir, started)
        if isinstance(exc, RestoreExecutionError):
            raise
        raise RestoreExecutionError(f"Restore recovery stopped without success: {exc}") from exc
    finally:
        if archive_fd is not None:
            try:
                os.close(archive_fd)
            except OSError:
                pass
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:
                pass


def rollback_restore_operation(
    state_dir: str | os.PathLike[str],
    operation_id: str,
    *,
    confirmed: bool = False,
    fault_hook: FaultHook | None = None,
) -> dict[str, Any]:
    """Explicit spelling for recovery's conservative rollback-to-before policy."""
    return recover_restore_operation(
        state_dir,
        operation_id,
        confirmed=confirmed,
        fault_hook=fault_hook,
    )
