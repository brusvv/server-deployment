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
                "Client Whitelist apply requires explicit confirmation"
            )
        if not isinstance(arguments.get("candidate_file"), str) and not hasattr(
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
        result = action.apply(_manager_module=manager_module, **arguments)
        if not isinstance(result, dict):
            raise ClientWhitelistDispatchError(
                "Client Whitelist apply handler returned an invalid result"
            )
        return result

__all__ = [
    "ClientWhitelistDispatchError",
    "RegisteredClientWhitelistAction",
    "registered_actions",
    "resolve_action",
    "dispatch",
]
