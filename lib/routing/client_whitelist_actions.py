#!/usr/bin/env python3
"""Action registry and dispatcher for the Client Whitelist candidate lifecycle.

The registry is deliberately local to the routing domain. Menu/catalogue
metadata lives outside lib/routing and is not modified by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from management.action_contracts import (
    ActionPlan,
    ActionResult,
    ActionStatus,
    PlanTarget,
    action_plan_from_dict,
)


class ClientWhitelistDispatchError(RuntimeError):
    """Unknown, malformed or incorrectly phased Client Whitelist action."""


@dataclass(frozen=True, slots=True)
class RegisteredClientWhitelistAction:
    action_id: str
    aliases: tuple[str, ...]
    preview: Callable[..., dict[str, Any]]
    apply: Callable[..., dict[str, Any]]


def _manager_module(supplied: Any = None) -> Any:
    if supplied is not None:
        return supplied
    # Delayed import avoids a module cycle: protection_manager fingerprints
    # this registry as part of the immutable candidate's implementation set.
    from routing import protection_manager

    return protection_manager


def _manager_preview(*, _manager_module: Any = None, **kwargs: Any) -> dict[str, Any]:
    return _manager_module_or_import(_manager_module).preview_whitelist_candidate(**kwargs)


def _manager_apply(*, _manager_module: Any = None, **kwargs: Any) -> dict[str, Any]:
    return _manager_module_or_import(_manager_module)._apply_whitelist_candidate(**kwargs)


def _manager_module_or_import(supplied: Any = None) -> Any:
    return _manager_module(supplied)


def _lifecycle_preview(action_id: str, report: dict[str, Any], effect: str) -> dict[str, Any]:
    if report.get("status") != "READY":
        return report
    state_sha = report.get("state_sha256")
    if not isinstance(state_sha, str) or len(state_sha) != 64:
        raise ClientWhitelistDispatchError("lifecycle preview has no state fingerprint")
    preconditions = [f"lifecycle_state_sha256:{state_sha}"]
    reconcile_sha = report.get("reconcile_sha256")
    if action_id == "routing.clientwhitelist.reconcile":
        if not isinstance(reconcile_sha, str) or len(reconcile_sha) != 64:
            raise ClientWhitelistDispatchError("reconcile preview has no reconciliation fingerprint")
        preconditions.append(f"reconcile_sha256:{reconcile_sha}")
    plan = ActionPlan.build(
        action_id,
        targets=(PlanTarget("client_whitelist.lifecycle_state", "managed", state_sha),),
        preconditions=tuple(preconditions),
        expected_effects=(effect,),
        confirmation_required=True,
    )
    return {
        **report,
        "action_plan": plan.to_dict(),
        "operation_id": plan.operation_id,
        "plan_sha256": plan.plan_sha256,
    }


def _preview_disable(*, _manager_module: Any = None, **kwargs: Any) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    report = client_whitelist_lifecycle.preview_disable(**kwargs)
    return _lifecycle_preview(
        "routing.clientwhitelist.disable",
        report,
        "Restore exact pre-Whitelist template payloads and baseline ownership sidecar.",
    )


def _preview_reconcile(*, _manager_module: Any = None, **kwargs: Any) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    report = client_whitelist_lifecycle.preview_managed_state_reconcile(**kwargs)
    return _lifecycle_preview(
        "routing.clientwhitelist.reconcile",
        report,
        "Adopt only verified current Client Whitelist-owned template and sidecar state.",
    )


def _result_from_lifecycle(
    plan: ActionPlan,
    lifecycle_result: dict[str, Any],
    *,
    message_code: str,
    message: str,
    verified_checks: tuple[str, ...],
) -> dict[str, Any]:
    typed = ActionResult.build(
        plan,
        ActionStatus.VERIFIED,
        message_code=message_code,
        message=message,
        changed=lifecycle_result.get("mode") not in {"NO_CHANGE", "ALREADY_OFF"},
        verified_checks=verified_checks,
    ).to_dict()
    return {
        **lifecycle_result,
        "operation_id": plan.operation_id,
        "action_id": plan.action_id,
        "action_result": typed,
    }


def _apply_disable(
    *,
    _manager_module: Any = None,
    action_plan: dict[str, Any],
    **kwargs: Any,
) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    plan = action_plan_from_dict(action_plan)
    if (
        plan.action_id != "routing.clientwhitelist.disable"
        or len(plan.targets) != 1
        or plan.targets[0].resource_id != "client_whitelist.lifecycle_state"
        or plan.targets[0].expected_state_sha256 is None
        or plan.confirmation_required is not True
    ):
        raise ClientWhitelistDispatchError("disable ActionPlan targets an invalid lifecycle state")
    kwargs.pop("confirmed", None)
    kwargs.pop("expected_plan_sha256", None)
    expected_state = plan.targets[0].expected_state_sha256
    result = client_whitelist_lifecycle.disable(
        confirmed=True,
        expected_state_sha256=expected_state,
        **kwargs,
    )
    return _result_from_lifecycle(
        plan,
        result,
        message_code="CLIENT_WHITELIST_DISABLED",
        message="The original template payloads and baseline sidecar were restored and verified.",
        verified_checks=(
            "template_payload_restore_read_back_verified",
            "baseline_sidecar_restore_verified",
            "lifecycle_state_off_verified",
        ),
    )


def _apply_reconcile(
    *,
    _manager_module: Any = None,
    action_plan: dict[str, Any],
    **kwargs: Any,
) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    plan = action_plan_from_dict(action_plan)
    if (
        plan.action_id != "routing.clientwhitelist.reconcile"
        or len(plan.targets) != 1
        or plan.targets[0].resource_id != "client_whitelist.lifecycle_state"
        or plan.targets[0].expected_state_sha256 is None
        or plan.confirmation_required is not True
    ):
        raise ClientWhitelistDispatchError("reconcile ActionPlan targets an invalid lifecycle state")
    kwargs.pop("confirmed", None)
    kwargs.pop("expected_plan_sha256", None)
    reconcile_digest = next(
        (
            item.split(":", 1)[1]
            for item in plan.preconditions
            if item.startswith("reconcile_sha256:")
        ),
        None,
    )
    result = client_whitelist_lifecycle.reconcile_managed_state(
        confirmed=True,
        expected_state_sha256=plan.targets[0].expected_state_sha256,
        expected_reconcile_sha256=reconcile_digest,
        **kwargs,
    )
    return _result_from_lifecycle(
        plan,
        result,
        message_code="CLIENT_WHITELIST_RECONCILED",
        message="The verified Client Whitelist-owned state was adopted; original disable baseline remains unchanged.",
        verified_checks=(
            "template_and_sidecar_reconcile_fingerprint_revalidated",
            "lifecycle_state_read_back_verified",
            "original_disable_baseline_preserved",
        ),
    )


_REGISTRY = (
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.apply",
        aliases=("routing.client_whitelist.update", "client-update"),
        preview=_manager_preview,
        apply=_manager_apply,
    ),
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.disable",
        aliases=("client-disable",),
        preview=_preview_disable,
        apply=_apply_disable,
    ),
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.reconcile",
        aliases=("client-reconcile-state",),
        preview=_preview_reconcile,
        apply=_apply_reconcile,
    ),
)

_BY_NAME = {
    name: action
    for action in _REGISTRY
    for name in (action.action_id, *action.aliases)
}


def registered_actions() -> tuple[RegisteredClientWhitelistAction, ...]:
    """Return the immutable set of supported routing mutation actions."""
    return _REGISTRY


def resolve_action(action_id: str) -> RegisteredClientWhitelistAction:
    if not isinstance(action_id, str) or not action_id.strip():
        raise ClientWhitelistDispatchError("Client Whitelist action ID is required")
    try:
        return _BY_NAME[action_id]
    except KeyError as exc:
        raise ClientWhitelistDispatchError(
            f"Client Whitelist action is not registered: {action_id}"
        ) from exc


def dispatch(
    action_id: str,
    phase: str,
    *,
    manager_module: Any = None,
    **arguments: Any,
) -> dict[str, Any]:
    """Run one registered action phase and validate its plan/result contract."""
    action = resolve_action(action_id)
    if phase == "preview":
        result = action.preview(_manager_module=manager_module, **arguments)
        if result.get("status") == "READY":
            raw_plan = result.get("action_plan")
            if not isinstance(raw_plan, dict):
                raise ClientWhitelistDispatchError(
                    "ready Client Whitelist preview has no typed ActionPlan"
                )
            plan = action_plan_from_dict(raw_plan)
            if (
                plan.action_id != action.action_id
                or plan.operation_id != result.get("operation_id")
                or not plan.verify_digest()
            ):
                raise ClientWhitelistDispatchError(
                    "Client Whitelist preview ActionPlan is invalid or bound to another operation"
                )
        return result

    if phase == "apply":
        if arguments.get("confirmed") is not True:
            raise ClientWhitelistDispatchError(
                "Client Whitelist mutation requires explicit confirmation"
            )
        digest = arguments.get("expected_plan_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise ClientWhitelistDispatchError(
                "Client Whitelist mutation requires the confirmed plan digest"
            )
        if action.action_id == "routing.clientwhitelist.apply":
            if not isinstance(arguments.get("candidate_file"), str) and not hasattr(
                arguments.get("candidate_file"), "__fspath__"
            ):
                raise ClientWhitelistDispatchError(
                    "Client Whitelist apply requires a persisted candidate path"
                )
            if arguments.get("expected_plan_sha256") != digest:
                raise ClientWhitelistDispatchError("candidate plan digest is invalid")
        else:
            raw_plan = arguments.get("action_plan")
            if not isinstance(raw_plan, dict):
                raise ClientWhitelistDispatchError("lifecycle mutation requires its confirmed ActionPlan")
            plan = action_plan_from_dict(raw_plan)
            if (
                plan.action_id != action.action_id
                or plan.plan_sha256 != digest
                or not plan.verify_digest()
                or plan.confirmation_required is not True
            ):
                raise ClientWhitelistDispatchError("lifecycle ActionPlan is invalid or stale")
        result = action.apply(_manager_module=manager_module, **arguments)
        if not isinstance(result, dict):
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply handler returned an invalid result"
            )
        typed_result = result.get("action_result")
        if (
            not isinstance(typed_result, dict)
            or typed_result.get("action_id") != action.action_id
            or not isinstance(typed_result.get("operation_id"), str)
            or typed_result.get("operation_id") != result.get("operation_id")
            or typed_result.get("status") not in {
                "succeeded", "verified", "cancelled", "failed", "recovery_required", "partial"
            }
            or not isinstance(typed_result.get("message_code"), str)
            or not isinstance(typed_result.get("message"), str)
        ):
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply did not return a matching typed ActionResult"
            )
        return result

    raise ClientWhitelistDispatchError(f"unsupported Client Whitelist action phase: {phase}")


__all__ = [
    "ClientWhitelistDispatchError",
    "RegisteredClientWhitelistAction",
    "registered_actions",
    "resolve_action",
    "dispatch",
]
