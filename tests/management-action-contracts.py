#!/usr/bin/env python3
"""Unit tests for typed management ActionPlan and ActionResult contracts."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib.management.action_contracts import (
    ActionContractError,
    ActionPlan,
    ActionResult,
    ActionStatus,
    PlanTarget,
)


def expect_error(callback, fragment: str) -> None:
    try:
        callback()
    except ActionContractError as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected ActionContractError containing {fragment!r}")


def main() -> None:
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


if __name__ == "__main__":
    main()
