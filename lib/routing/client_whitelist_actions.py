#!/usr/bin/env python3
"""Action registry and dispatcher for the Client Whitelist candidate lifecycle.

The registry is deliberately local to the routing domain. Menu/catalogue
metadata lives outside lib/routing and is not modified by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from management.action_contracts import action_plan_from_dict


class ClientWhitelistDispatchError(RuntimeError):
    """Unknown, malformed or incorrectly phased Client Whitelist action."""


@dataclass(frozen=True, slots=True)
class RegisteredClientWhitelistAction:
    action_id: str
    aliases: tuple[str, ...]
    preview: Callable[..., dict[str, Any]]
    apply: Callable[..., dict[str, Any]]


def _manager_preview(**kwargs: Any) -> dict[str, Any]:
    # Delayed import avoids a module cycle: protection_manager fingerprints
    # this registry as part of the immutable candidate's implementation set.
    from routing import protection_manager

    return protection_manager.preview_whitelist_candidate(**kwargs)


def _manager_apply(**kwargs: Any) -> dict[str, Any]:
    from routing import protection_manager

    return protection_manager._apply_whitelist_candidate(**kwargs)


_REGISTRY = (
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.apply",
        aliases=(
            "routing.client_whitelist.update",
            "client-update",
        ),
        preview=_manager_preview,
        apply=_manager_apply,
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
    **arguments: Any,
) -> dict[str, Any]:
    """Run one registered action phase and validate its plan/result contract."""
    action = resolve_action(action_id)
    if phase == "preview":
        result = action.preview(**arguments)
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
                "Client Whitelist apply requires explicit confirmation"
            )
        if not isinstance(arguments.get("candidate_file"), (str, bytes)) and not hasattr(
            arguments.get("candidate_file"), "__fspath__"
        ):
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply requires a persisted candidate path"
            )
        digest = arguments.get("expected_plan_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply requires the confirmed candidate plan digest"
            )
        result = action.apply(**arguments)
        if not isinstance(result, dict):
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply handler returned an invalid result"
            )
        if result.get("operation_id") and result.get("operation_id") != PathOperationId(arguments["candidate_file"]):
            # Candidate paths are content-independent opaque handles; the
            # authoritative operation/digest validation happens in the manager.
            pass
        return result

    raise ClientWhitelistDispatchError(
        f"unsupported Client Whitelist action phase: {phase}"
    )


def PathOperationId(_candidate_file: Any) -> str | None:
    """Compatibility placeholder; operation identity is validated by apply."""
    return None


__all__ = [
    "ClientWhitelistDispatchError",
    "RegisteredClientWhitelistAction",
    "registered_actions",
    "resolve_action",
    "dispatch",
]
