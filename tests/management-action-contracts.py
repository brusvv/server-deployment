#!/usr/bin/env python3
"""Unit tests for typed management ActionPlan and ActionResult contracts."""
from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib.management.action_contracts import (
    ActionContractError,
    ActionPlan,
    ActionPlanV3,
    ConfigFileObservation,
    ConfigFileState,
    ActionResult,
    ActionStatus,
    PlanTarget,
    ResourceOutcome,
    action_plan_from_dict,
)


def expect_error(callback, fragment: str) -> None:
    try:
        callback()
    except ActionContractError as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected ActionContractError containing {fragment!r}")


def main() -> None:
    contracts_tree = ast.parse((ROOT / "lib/management/action_contracts.py").read_text(encoding="utf-8"))
    resource_outcome_definitions = [
        node for node in contracts_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "ResourceOutcome"
    ]
    assert len(resource_outcome_definitions) == 1, (
        "action_contracts.py must define ResourceOutcome exactly once at module scope"
    )
    target = PlanTarget(
        "file:/etc/haproxy/haproxy.cfg",
        "managed",
        hashlib.sha256(b"before").hexdigest(),
    )
    plan = ActionPlan.build(
        "haproxy.bootstrap.enable",
        targets=[target],
        preconditions=["HAProxy provider is unambiguous", "Candidate passes syntax validation"],
        expected_effects=["Replace the managed configuration atomically", "Reload the selected HAProxy service"],
        confirmation_required=True,
        operation_id="0123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert plan.verify_digest()
    expect_error(
        lambda: ActionPlan(
            action_id=plan.action_id,
            operation_id=plan.operation_id,
            created_at=plan.created_at,
            targets=plan.targets,
            preconditions=plan.preconditions,
            expected_effects=("Delete the operator's unmanaged files",),
            confirmation_required=plan.confirmation_required,
            plan_sha256=plan.plan_sha256,
        ),
        "digest does not match",
    )
    document = plan.to_dict()
    assert document["schema_version"] == 1
    assert document["plan_sha256"] == plan.plan_sha256
    assert document["targets"][0]["expected_state_sha256"] == hashlib.sha256(b"before").hexdigest()

    # Plan identity is deterministic when all inputs are identical.
    repeated = ActionPlan.build(
        "haproxy.bootstrap.enable",
        targets=[target],
        preconditions=["HAProxy provider is unambiguous", "Candidate passes syntax validation"],
        expected_effects=["Replace the managed configuration atomically", "Reload the selected HAProxy service"],
        confirmation_required=True,
        operation_id="0123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert repeated.plan_sha256 == plan.plan_sha256

    # A different expected state must produce a different digest.
    changed_target = PlanTarget("file:/etc/haproxy/haproxy.cfg", "managed", hashlib.sha256(b"after").hexdigest())
    changed = ActionPlan.build(
        "haproxy.bootstrap.enable",
        targets=[changed_target],
        preconditions=["HAProxy provider is unambiguous"],
        expected_effects=["Replace the managed configuration atomically"],
        operation_id="0123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert changed.plan_sha256 != plan.plan_sha256

    verified = ActionResult.build(
        plan,
        ActionStatus.VERIFIED,
        message_code="HAPROXY_BOOTSTRAP_VERIFIED",
        message="Configuration and service state passed post-apply checks.",
        changed=True,
        verified_checks=["Candidate syntax", "Service reload", "Listener readiness"],
    )
    assert verified.exit_code == 0
    assert verified.to_dict()["status"] == "verified"

    cancelled = ActionResult.build(
        plan,
        ActionStatus.CANCELLED,
        message_code="OPERATION_CANCELLED",
        message="No changes were made.",
    )
    assert cancelled.exit_code == 130 and cancelled.changed is False

    failed = ActionResult.build(
        plan,
        ActionStatus.FAILED,
        message_code="APPLY_FAILED",
        message="The candidate could not be applied.",
        changed=False,
    )
    assert failed.exit_code == 1

    recovery = ActionResult.build(
        plan,
        ActionStatus.RECOVERY_REQUIRED,
        message_code="RECOVERY_REQUIRED",
        message="The operation stopped in an ambiguous state.",
        changed=True,
        recovery_reference="state/journal.jsonl#0123456789abcdef0123456789abcdef",
    )
    assert recovery.exit_code == 2

    expect_error(lambda: PlanTarget("../etc/passwd", "managed"), "resource_id")
    expect_error(lambda: PlanTarget("file:/etc/a", "unknown-owner-state"), "ownership")
    expect_error(lambda: ActionPlan.build("Invalid.Action"), "action_id")
    expect_error(
        lambda: ActionPlan.build("backup.create", preconditions=["Panel API token is present"]),
        "secret-like",
    )
    expect_error(
        lambda: ActionPlan.build("backup.create", created_at="2026-12-14T12:00:00"),
        "UTC and timezone-aware",
    )
    expect_error(
        lambda: ActionPlan.build("backup.create", created_at=123),
        "ISO-8601 timestamp",
    )
    expect_error(
        lambda: ActionPlan.build(
            "backup.create",
            targets=[target, target],
        ),
        "duplicate resource IDs",
    )
    expect_error(
        lambda: ActionResult.build(
            plan,
            ActionStatus.VERIFIED,
            message_code="VERIFY",
            message="Done.",
        ),
        "verified check",
    )
    expect_error(
        lambda: ActionResult.build(
            plan,
            ActionStatus.RECOVERY_REQUIRED,
            message_code="RECOVERY",
            message="Recovery is required.",
        ),
        "recovery_reference",
    )
    expect_error(
        lambda: ActionResult(
            action_id=plan.action_id,
            operation_id=plan.operation_id,
            status=ActionStatus.FAILED,
            message_code="FAILED",
            message="Failed.",
            changed=False,
            exit_code=0,
        ),
        "exit_code 1",
    )
    expect_error(
        lambda: ActionResult.build(
            plan,
            ActionStatus.FAILED,
            message_code="FAILED",
            message="API token rejected",
        ),
        "secret-like",
    )


    # v1 canonical representation is pinned by a golden digest. Adding v2 must
    # never silently change persisted v1 plan identity.
    assert plan.plan_sha256 == "06307bbf14f1a685c6868502e4f5c618d423b25c6c6338dd94d96676456b10cc"

    from lib.management.action_contracts import ActionPlanV2, ObservedResourceState, ResourceObservation

    generation = ResourceObservation(
        resource_id="checkout:generation",
        resource_kind="generation_snapshot",
        target_path="/var/lib/server-deployment/routing/generation-source-checkout",
        repository="https://github.com/example/routing-sources.git",
        requested_ref="main",
        desired_commit="a" * 40,
        observed_state=ObservedResourceState.PRESENT,
        observed_head="b" * 40,
        observed_origin="https://github.com/example/routing-sources.git",
        worktree_clean=True,
    )
    dlc = ResourceObservation(
        resource_id="checkout:dlc",
        resource_kind="pinned_dlc",
        target_path="/var/lib/server-deployment/routing/client-whitelist-dlc",
        repository="https://github.com/example/dlc.git",
        requested_ref="c" * 40,
        desired_commit="c" * 40,
        observed_state=ObservedResourceState.ABSENT,
    )
    v2 = ActionPlanV2.build(
        "routing.dlc.prepare",
        resources=[generation, dlc],
        preconditions=["Both checkout origins are allowed"],
        expected_effects=["Pin generation snapshot", "Prepare exact DLC commit"],
        operation_id="1123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert v2.verify_digest() and v2.to_dict()["schema_version"] == 2

    mixed_ownership = ActionPlanV2.build(
        "routing.dlc.prepare",
        resources=[generation, dlc],
        ownership_by_resource={
            "checkout:generation": "external",
            "checkout:dlc": "managed",
        },
        operation_id="2123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert {target.resource_id: target.ownership for target in mixed_ownership.targets} == {
        "checkout:generation": "external",
        "checkout:dlc": "managed",
    }
    assert action_plan_from_dict(mixed_ownership.to_dict()) == mixed_ownership
    expect_error(
        lambda: ActionPlanV2.build(
            "routing.dlc.prepare",
            resources=[generation, dlc],
            ownership_by_resource={"checkout:generation": "external"},
            operation_id="2123456789abcdef0123456789abcdef",
            created_at="2026-12-14T12:00:00+00:00",
        ),
        "match resource IDs exactly",
    )


    # v3 adds typed, digest-bound config observations while preserving v1/v2.
    config_present = ConfigFileObservation(
        config_id="generation.selector", path="/etc/server-deployment/generation-source.yaml",
        observed_state=ConfigFileState.PRESENT, content_sha256="d" * 64, mode=0o600, size_bytes=42,
    )
    config_absent = ConfigFileObservation(
        config_id="source.overrides", path="/var/lib/server-deployment/overrides.yaml",
        observed_state=ConfigFileState.ABSENT,
    )
    v3 = ActionPlanV3.build(
        "routing.dlc.prepare", resources=[generation, dlc],
        config_files=[config_present, config_absent],
        ownership_by_resource={"checkout:generation": "external", "checkout:dlc": "managed"},
        operation_id="3123456789abcdef0123456789abcdef",
        created_at="2026-12-15T12:00:00+00:00",
    )
    assert v3.verify_digest() and v3.to_dict()["schema_version"] == 3
    assert action_plan_from_dict(v3.to_dict()) == v3
    assert ActionResult.build(v3, ActionStatus.FAILED, message_code="CONFIG_STALE", message="A configuration file changed after preview.").exit_code == 1
    tampered_v3 = v3.to_dict()
    tampered_v3["config_files"][0]["content_sha256"] = "e" * 64
    expect_error(lambda: action_plan_from_dict(tampered_v3), "digest does not match")
    expect_error(lambda: ConfigFileObservation("bad", "/tmp/../secret", ConfigFileState.ABSENT), "normalized")
    expect_error(lambda: ConfigFileObservation("bad", "/tmp/file", ConfigFileState.ABSENT, content_sha256="a" * 64), "absent config observation")
    expect_error(lambda: ConfigFileObservation("bad", "/tmp/file", ConfigFileState.PRESENT, content_sha256="x", mode=0o600, size_bytes=1), "SHA-256")

    for bad_v3, fragment in [
        (v3.to_dict() | {"unexpected": "field"}, "unknown fields"),
        ({key: value for key, value in v3.to_dict().items() if key != "config_files"}, "missing required"),
        (v3.to_dict() | {"config_files": [v3.to_dict()["config_files"][0] | {"observed_state": "future"}, v3.to_dict()["config_files"][1]]}, "state is unknown"),
    ]:
        expect_error(lambda value=bad_v3: action_plan_from_dict(value), fragment)

    # Serialized plans dispatch only by explicit schema version. Parsing is a
    # strict round-trip: no unknown keys, silent migration or version downgrade.
    assert action_plan_from_dict(plan.to_dict()) == plan
    assert action_plan_from_dict(v2.to_dict()) == v2
    for bad_document, fragment in [
        (v2.to_dict() | {"schema_version": 4}, "unsupported"),
        (v2.to_dict() | {"schema_version": True}, "integer"),
        (v2.to_dict() | {"unexpected": "field"}, "unknown fields"),
        ({key: value for key, value in v2.to_dict().items() if key != "resources"}, "missing required"),
        (v2.to_dict() | {"resources": [v2.to_dict()["resources"][0] | {"observed_state": "future"}]}, "state is unknown"),
        (v2.to_dict() | {"plan_sha256": "0" * 64}, "digest does not match"),
        (plan.to_dict() | {"resources": []}, "unknown fields"),
        (v2.to_dict() | {"targets": [v2.to_dict()["targets"][0] | {"ownership": "unknown-owner"}] + v2.to_dict()["targets"][1:]}, "ownership"),
    ]:
        expect_error(lambda value=bad_document: action_plan_from_dict(value), fragment)

    # A v1 document retains its exact legacy digest after parse/serialize.
    parsed_v1 = action_plan_from_dict(plan.to_dict())
    assert isinstance(parsed_v1, ActionPlan)
    assert parsed_v1.to_dict() == plan.to_dict()
    assert parsed_v1.plan_sha256 == "06307bbf14f1a685c6868502e4f5c618d423b25c6c6338dd94d96676456b10cc"
    parsed_v2 = action_plan_from_dict(v2.to_dict())
    assert parsed_v2.to_dict() == v2.to_dict()
    assert len(v2.targets) == 2
    assert ActionResult.build(
        v2, ActionStatus.FAILED, message_code="STALE_PLAN",
        message="A checkout changed after preview.", changed=False,
    ).exit_code == 1

    partial = ActionResult.build(
        v2, ActionStatus.PARTIAL, message_code="PARTIAL_APPLY",
        message="Generation snapshot was updated; DLC checkout failed.", changed=True,
        resource_outcomes=(
            ResourceOutcome("checkout:generation", "succeeded", True, "SNAPSHOT_UPDATED"),
            ResourceOutcome("checkout:dlc", "failed", False, "DLC_UPDATE_FAILED"),
        ),
    )
    assert partial.exit_code == 3
    assert partial.to_dict()["schema_version"] == 2
    assert partial.to_dict()["resource_outcomes"][0]["resource_id"] == "checkout:generation"
    expect_error(
        lambda: ActionResult.build(
            v2, ActionStatus.PARTIAL, message_code="PARTIAL_APPLY",
            message="No mixed outcome.", changed=False,
            resource_outcomes=(ResourceOutcome("checkout:dlc", "failed", False, "DLC_FAILED"),),
        ),
        "both a successful and an unsuccessful",
    )
    expect_error(
        lambda: ResourceOutcome("checkout:dlc", "recovery_required", True, "DLC_RECOVERY"),
        "recovery_reference",
    )

    # Every identity and observation field is digest-bound.
    variants = [
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "resource_kind": "alternate_snapshot"})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "repository": "https://github.com/example/other.git"})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "requested_ref": "release"})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "desired_commit": "d" * 40})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "target_path": "/var/lib/other/snapshot"})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "observed_head": "e" * 40})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "observed_origin": "https://github.com/example/fork.git"})),
        ResourceObservation(**(generation.to_dict() | {"observed_state": generation.observed_state, "worktree_clean": False})),
    ]
    for changed_observation in variants:
        changed_plan = ActionPlanV2.build(
            "routing.dlc.prepare",
            resources=[changed_observation, dlc],
            operation_id="1123456789abcdef0123456789abcdef",
            created_at="2026-12-14T12:00:00+00:00",
        )
        assert changed_plan.plan_sha256 != v2.plan_sha256

    absent_variant = ResourceObservation(**(dlc.to_dict() | {
        "resource_kind": "pinned_dlc",
        "observed_state": ObservedResourceState.UNKNOWN,
    }))
    unknown_plan = ActionPlanV2.build(
        "routing.dlc.prepare", resources=[generation, absent_variant],
        operation_id="1123456789abcdef0123456789abcdef",
        created_at="2026-12-14T12:00:00+00:00",
    )
    assert unknown_plan.plan_sha256 != v2.plan_sha256

    expect_error(
        lambda: ResourceObservation(
            "checkout:bad", "generation_snapshot", "/tmp/../escape",
            "https://github.com/example/repo.git", "main", "a" * 40,
            ObservedResourceState.ABSENT,
        ),
        "normalized",
    )
    expect_error(
        lambda: ResourceObservation(
            "checkout:bad", "generation_snapshot", "/tmp/repo",
            "https://user:password@example.com/repo.git", "main", "a" * 40,
            ObservedResourceState.ABSENT,
        ),
        "credentials",
    )
    expect_error(
        lambda: ResourceObservation(
            "checkout:bad", "generation_snapshot", "/tmp/repo",
            "https://github.com/example/repo.git", "main", "a" * 40,
            ObservedResourceState.PRESENT, "b" * 40,
            "https://user:password@example.com/repo.git", True,
        ),
        "observed origin",
    )
    expect_error(
        lambda: ResourceObservation(
            "checkout:bad", "generation_snapshot", "/tmp/repo",
            "https://github.com/example/repo.git", "main", "not-a-commit",
            ObservedResourceState.ABSENT,
        ),
        "full lowercase commit SHA",
    )
    expect_error(
        lambda: ResourceObservation(
            "checkout:bad", "generation_snapshot", "/tmp/repo",
            "https://github.com/example/repo.git", "main", "a" * 40,
            ObservedResourceState.PRESENT,
        ),
        "observed HEAD",
    )
    expect_error(
        lambda: ActionPlanV2.build(
            "routing.dlc.prepare", resources=[generation, generation],
            operation_id="1123456789abcdef0123456789abcdef",
            created_at="2026-12-14T12:00:00+00:00",
        ),
        "duplicate resource IDs",
    )



if __name__ == "__main__":
    main()
