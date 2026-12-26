#!/usr/bin/env python3
"""Action registry and dispatcher for the Client Whitelist candidate lifecycle.

The registry is deliberately local to the routing domain. Menu/catalogue
metadata lives outside lib/routing and is not modified by this module.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable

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
    if action_id == "routing.clientwhitelist.recover":
        transaction_id = report.get("transaction_id")
        if not isinstance(transaction_id, str) or len(transaction_id) != 32:
            raise ClientWhitelistDispatchError("recovery preview has no valid transaction identity")
        preconditions.append(f"transaction_id:{transaction_id}")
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


def _observe_enable_inputs(
    expanded_list_path: str | Path,
    *,
    sidecar_file: str | Path,
    lifecycle_state_file: str | Path,
    template_plan_sha256: str,
    delivery_fingerprint: str,
    scope_mode: str,
    formats: Iterable[str],
) -> tuple[dict[str, Any], str]:
    from routing.client_whitelist_candidate import observe_file

    artifact_fp, _ = observe_file(
        "client_whitelist_artifact",
        Path(expanded_list_path).expanduser().absolute(),
        max_bytes=64 * 1024 * 1024,
    )
    provenance_path = Path(str(Path(expanded_list_path).expanduser().absolute()) + ".manifest.json")
    provenance_fp, _ = observe_file(
        "client_whitelist_artifact_provenance",
        provenance_path,
        max_bytes=4 * 1024 * 1024,
    )
    sidecar_fp, _ = observe_file(
        "client_whitelist_managed_sidecar",
        Path(sidecar_file).expanduser().absolute(),
        max_bytes=4 * 1024 * 1024,
    )
    lifecycle_fp, _ = observe_file(
        "client_whitelist_lifecycle_state",
        Path(lifecycle_state_file).expanduser().absolute(),
        max_bytes=1024 * 1024,
    )
    if artifact_fp.state != "present" or not artifact_fp.sha256:
        raise ClientWhitelistDispatchError("Client Whitelist artifact is missing or unreadable")
    if provenance_fp.state != "present" or not provenance_fp.sha256:
        raise ClientWhitelistDispatchError("Client Whitelist artifact provenance is missing or unreadable")
    if sidecar_fp.state not in {"present", "absent"}:
        raise ClientWhitelistDispatchError("Client Whitelist managed sidecar state is unreadable")
    if sidecar_fp.state == "present" and not sidecar_fp.sha256:
        raise ClientWhitelistDispatchError("Client Whitelist managed sidecar has no byte fingerprint")
    if not isinstance(template_plan_sha256, str) or len(template_plan_sha256) != 64:
        raise ClientWhitelistDispatchError("Client Whitelist template plan fingerprint is invalid")
    if not isinstance(delivery_fingerprint, str) or not delivery_fingerprint:
        raise ClientWhitelistDispatchError("Client Whitelist delivery fingerprint is missing")
    normalized_formats = tuple(formats)
    if not normalized_formats or len(set(normalized_formats)) != len(normalized_formats):
        raise ClientWhitelistDispatchError("Client Whitelist format scope is empty or duplicated")
    snapshot = {
        "artifact": {"state": artifact_fp.state, "sha256": artifact_fp.sha256},
        "artifact_provenance": {"state": provenance_fp.state, "sha256": provenance_fp.sha256},
        "managed_sidecar": {"state": sidecar_fp.state, "sha256": sidecar_fp.sha256},
        "lifecycle": {
            "state": lifecycle_fp.state,
            "sha256": lifecycle_fp.sha256,
        },
        "template_plan_sha256": template_plan_sha256,
        "delivery_fingerprint": delivery_fingerprint,
        "scope_mode": scope_mode,
        "formats": list(normalized_formats),
    }
    digest = hashlib.sha256(
        json.dumps(snapshot, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return snapshot, digest


def _preview_enable(
    *,
    _manager_module: Any = None,
    expanded_list_path: str | Path,
    formats: Iterable[str] | None = None,
    scope_mode: str = "EXPLICIT_API_FORMAT_SCOPE",
    subscription_settings_state_file: str | Path | None = None,
    client_whitelist_state_file: str | Path | None = None,
    host_inspector_state_file: str | Path | None = None,
    selectors_file: str | Path | None = None,
    sidecar_file: str | Path | None = None,
    lifecycle_state_file: str | Path | None = None,
    backup_dir: str | Path | None = None,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    overrides_path: str | Path | None = None,
    provider_config_path: str | Path | None = None,
    expected_plan_fingerprint: str | None = None,
    expected_delivery_fingerprint: str | None = None,
    expected_lifecycle_state_sha256: str | None = None,
    enforce_current_sources: bool = True,
    **_ignored: Any,
) -> dict[str, Any]:
    from routing import client_protection, client_whitelist_lifecycle
    from routing.whitelist import api as whitelist_api

    overrides_path = overrides_path or whitelist_api.DEFAULT_OVERRIDE_FILE
    provider_config_path = provider_config_path or whitelist_api.DEFAULT_PROVIDER_FILE
    subscription_settings_state_file = (
        subscription_settings_state_file or client_protection.DEFAULT_SUBSCRIPTION_SETTINGS_STATE
    )
    client_whitelist_state_file = client_whitelist_state_file or client_protection.DEFAULT_CLIENT_WHITELIST_STATE
    host_inspector_state_file = host_inspector_state_file or client_protection.DEFAULT_HOST_INSPECTOR_STATE
    selectors_file = selectors_file or client_protection.DEFAULT_SELECTORS_FILE
    sidecar_file = sidecar_file or client_protection.DEFAULT_SIDECAR_FILE
    lifecycle_state_file = lifecycle_state_file or client_whitelist_lifecycle.DEFAULT_STATE_FILE
    lifecycle_status = client_whitelist_lifecycle.status(lifecycle_state_file).get("status", "UNKNOWN")
    if lifecycle_status not in {"OFF", "ACTIVE"}:
        return {
            "mode": "LIFECYCLE_BLOCKED",
            "status": "BLOCKED",
            "error": (
                f"Client Whitelist lifecycle is {lifecycle_status}; inspect recovery before enabling."
            ),
            "panel_changed": False,
            "firewall_changed": False,
        }

    if formats is None:
        report = client_protection.preview_active_client_protection(
            expanded_list_path,
            subscription_settings_state_file=subscription_settings_state_file,
            client_whitelist_state_file=client_whitelist_state_file,
            host_inspector_state_file=host_inspector_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            subscription_api_call_fn=subscription_api_call_fn,
            template_api_call_fn=template_api_call_fn,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            enforce_current_sources=enforce_current_sources,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
        )
        if report.get("status") != "READY":
            return report
        template_preview = report.get("client_whitelist_preview")
        scope = report.get("protection_scope", {})
        resolved_formats = scope.get("formats_to_protect")
        resolved_scope = scope.get("mode")
        delivery_fingerprint = report.get("delivery_fingerprint")
        if not isinstance(template_preview, dict) or not isinstance(resolved_formats, list):
            raise ClientWhitelistDispatchError("active Client Whitelist preview is incomplete")
        if not isinstance(resolved_scope, str) or not resolved_scope.strip():
            raise ClientWhitelistDispatchError(
                "active Client Whitelist preview has no resolved protection scope mode"
            )
    else:
        resolved_formats = list(formats)
        if not resolved_formats or any(item not in whitelist_api.FORMATS for item in resolved_formats):
            raise ClientWhitelistDispatchError("explicit Client Whitelist format scope is invalid")
        if len(set(resolved_formats)) != len(resolved_formats):
            raise ClientWhitelistDispatchError("explicit Client Whitelist format scope contains duplicates")
        template_preview = whitelist_api.preview_client_whitelist(
            expanded_list_path,
            formats=resolved_formats,
            state_file=client_whitelist_state_file,
            host_state_file=host_inspector_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            api_call_fn=template_api_call_fn,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            enforce_current_sources=enforce_current_sources,
        )
        resolved_scope = scope_mode
        delivery_fingerprint = "EXPLICIT_ALL_FIVE_FORMATS"

    template_plan_sha256 = template_preview.get("plan_sha256")
    if not isinstance(template_plan_sha256, str) or len(template_plan_sha256) != 64:
        raise ClientWhitelistDispatchError("Client Whitelist preview has no valid template plan fingerprint")

    from routing.client_whitelist_candidate import observe_file
    lifecycle_fp, _ = observe_file(
        "client_whitelist_lifecycle_state",
        Path(lifecycle_state_file).expanduser().absolute(),
        max_bytes=1024 * 1024,
    )
    if expected_plan_fingerprint is not None and template_plan_sha256 != expected_plan_fingerprint:
        return {
            "mode": "STALE_PLAN",
            "status": "STALE",
            "error": "Panel template plan changed after the caller's confirmed candidate.",
            "panel_changed": False,
            "firewall_changed": False,
        }
    if expected_delivery_fingerprint is not None and delivery_fingerprint != expected_delivery_fingerprint:
        return {
            "mode": "STALE_DELIVERY",
            "status": "STALE",
            "error": "Subscription Settings delivery rules changed after the caller's confirmed candidate.",
            "panel_changed": False,
            "firewall_changed": False,
        }
    if expected_lifecycle_state_sha256 is not None and lifecycle_fp.sha256 != expected_lifecycle_state_sha256:
        return {
            "mode": "STALE_LIFECYCLE",
            "status": "STALE",
            "error": "Client Whitelist lifecycle state changed after the caller's confirmed candidate.",
            "panel_changed": False,
            "firewall_changed": False,
        }
    snapshot, snapshot_sha256 = _observe_enable_inputs(
        expanded_list_path,
        sidecar_file=sidecar_file,
        lifecycle_state_file=lifecycle_state_file,
        template_plan_sha256=template_plan_sha256,
        delivery_fingerprint=delivery_fingerprint,
        scope_mode=resolved_scope,
        formats=resolved_formats,
    )
    action_plan = ActionPlan.build(
        "routing.clientwhitelist.enable",
        targets=(
            PlanTarget(
                "client_whitelist.enable_snapshot",
                "managed",
                snapshot_sha256,
            ),
        ),
        preconditions=(
            f"artifact_sha256:{snapshot['artifact']['sha256']}",
            f"candidate_provenance_sha256:{snapshot['artifact_provenance']['sha256']}",
            "managed_sidecar_sha256:"
            + (snapshot["managed_sidecar"]["sha256"] or "ABSENT"),
            (
                "lifecycle_state_sha256:"
                + (snapshot["lifecycle"]["sha256"] or "ABSENT")
            ),
            f"template_plan_sha256:{template_plan_sha256}",
            f"delivery_fingerprint:{delivery_fingerprint}",
            f"scope_mode:{resolved_scope}",
        ),
        expected_effects=(
            "Apply the exact confirmed Client Whitelist template plan.",
            "Retain the original pre-Whitelist disable baseline.",
        ),
        confirmation_required=True,
    )
    return {
        **(report if formats is None else {}),
        "mode": "READ_ONLY_CLIENT_WHITELIST_ENABLE_PREVIEW",
        "status": "READY",
        "formats": list(resolved_formats),
        "scope_mode": resolved_scope,
        "delivery_fingerprint": delivery_fingerprint,
        "client_whitelist_preview": template_preview,
        "template_plan_sha256": template_plan_sha256,
        "candidate_artifact_sha256": snapshot["artifact"]["sha256"],
        "candidate_sidecar_sha256": snapshot["artifact_provenance"]["sha256"],
        "lifecycle_state_sha256": snapshot["lifecycle"]["sha256"],
        "lifecycle_state_absent": snapshot["lifecycle"]["state"] == "absent",
        "action_plan": action_plan.to_dict(),
        "operation_id": action_plan.operation_id,
        "plan_sha256": action_plan.plan_sha256,
        "panel_changed": False,
        "firewall_changed": False,
    }


def _precondition(plan: ActionPlan, prefix: str) -> str:
    matches = [
        item[len(prefix):]
        for item in plan.preconditions
        if item.startswith(prefix)
    ]
    if len(matches) != 1:
        raise ClientWhitelistDispatchError(f"confirmed Client Whitelist plan has invalid {prefix} binding")
    return matches[0]


def _apply_enable(
    *,
    _manager_module: Any = None,
    action_plan: dict[str, Any],
    expanded_list_path: str | Path,
    formats: Iterable[str] | None = None,
    scope_mode: str = "EXPLICIT_API_FORMAT_SCOPE",
    subscription_settings_state_file: str | Path | None = None,
    client_whitelist_state_file: str | Path | None = None,
    host_inspector_state_file: str | Path | None = None,
    selectors_file: str | Path | None = None,
    sidecar_file: str | Path | None = None,
    lifecycle_state_file: str | Path | None = None,
    backup_dir: str | Path | None = None,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    overrides_path: str | Path | None = None,
    provider_config_path: str | Path | None = None,
    expected_plan_fingerprint: str | None = None,
    expected_delivery_fingerprint: str | None = None,
    expected_lifecycle_state_sha256: str | None = None,
    enforce_current_sources: bool = True,
    before_apply_check: Callable[[], None] | None = None,
    **_ignored: Any,
) -> dict[str, Any]:
    from routing import client_protection, client_whitelist_lifecycle
    from routing.whitelist import api as whitelist_api

    plan = action_plan_from_dict(action_plan)
    if (
        plan.action_id != "routing.clientwhitelist.enable"
        or not plan.confirmation_required
        or len(plan.targets) != 1
        or plan.targets[0].resource_id != "client_whitelist.enable_snapshot"
    ):
        raise ClientWhitelistDispatchError("Client Whitelist enable ActionPlan is invalid")

    try:
        fresh = _preview_enable(
            expanded_list_path=expanded_list_path,
            formats=formats,
            scope_mode=scope_mode,
            subscription_settings_state_file=subscription_settings_state_file,
            client_whitelist_state_file=client_whitelist_state_file,
            host_inspector_state_file=host_inspector_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            lifecycle_state_file=lifecycle_state_file,
            subscription_api_call_fn=subscription_api_call_fn,
            template_api_call_fn=template_api_call_fn,
            expected_plan_fingerprint=expected_plan_fingerprint,
            expected_delivery_fingerprint=expected_delivery_fingerprint,
            expected_lifecycle_state_sha256=expected_lifecycle_state_sha256,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
            enforce_current_sources=enforce_current_sources,
        )
    except Exception as exc:
        raise ClientWhitelistDispatchError(
            "Client Whitelist template plan changed after preview or became invalid; "
            "no Panel mutation was attempted. " + str(exc)
        ) from exc
    if fresh.get("status") != "READY":
        raise ClientWhitelistDispatchError(
            "Client Whitelist candidate no longer has a READY template plan; no Panel mutation was attempted"
        )
    fresh_plan = action_plan_from_dict(fresh["action_plan"])
    if (
        fresh_plan.targets[0].expected_state_sha256 != plan.targets[0].expected_state_sha256
        or fresh.get("template_plan_sha256") != _precondition(plan, "template_plan_sha256:")
        or fresh.get("delivery_fingerprint") != _precondition(plan, "delivery_fingerprint:")
        or fresh.get("scope_mode") != _precondition(plan, "scope_mode:")
    ):
        raise ClientWhitelistDispatchError(
            "Client Whitelist artifact, provenance, lifecycle state, delivery rules or template plan changed after preview"
        )
    state_file = lifecycle_state_file or client_whitelist_lifecycle.DEFAULT_STATE_FILE
    lifecycle_state_sha = _precondition(plan, "lifecycle_state_sha256:")
    try:
        result = client_whitelist_lifecycle.enable_or_update(
            expanded_list_path,
            confirmed=True,
            expected_delivery_fingerprint=(
                fresh["delivery_fingerprint"] if formats is None else "EXPLICIT_ALL_FIVE_FORMATS"
            ),
            expected_plan_fingerprint=fresh["template_plan_sha256"],
            formats_override=list(fresh["formats"]) if formats is not None else None,
            scope_mode_override=fresh["scope_mode"],
            subscription_settings_state_file=(
                subscription_settings_state_file
                or client_protection.DEFAULT_SUBSCRIPTION_SETTINGS_STATE
            ),
            client_whitelist_state_file=(
                client_whitelist_state_file
                or client_protection.DEFAULT_CLIENT_WHITELIST_STATE
            ),
            host_inspector_state_file=(
                host_inspector_state_file
                or client_protection.DEFAULT_HOST_INSPECTOR_STATE
            ),
            selectors_file=selectors_file or client_protection.DEFAULT_SELECTORS_FILE,
            sidecar_file=sidecar_file or client_protection.DEFAULT_SIDECAR_FILE,
            backup_dir=backup_dir or whitelist_api.DEFAULT_BACKUP_DIR,
            state_file=state_file,
            subscription_api_call_fn=subscription_api_call_fn,
            template_api_call_fn=template_api_call_fn,
            expected_candidate_artifact_sha256=fresh["candidate_artifact_sha256"],
            expected_candidate_sidecar_sha256=fresh["candidate_sidecar_sha256"],
            overrides_path=overrides_path or whitelist_api.DEFAULT_OVERRIDE_FILE,
            provider_config_path=provider_config_path or whitelist_api.DEFAULT_PROVIDER_FILE,
            expected_managed_sidecar_sha256=(
                None if _precondition(plan, "managed_sidecar_sha256:") == "ABSENT"
                else _precondition(plan, "managed_sidecar_sha256:")
            ),
            expected_managed_sidecar_absent=(
                _precondition(plan, "managed_sidecar_sha256:") == "ABSENT"
            ),
            expected_lifecycle_state_sha256=(
                None if lifecycle_state_sha == "ABSENT" else lifecycle_state_sha
            ),
            expected_lifecycle_state_absent=(lifecycle_state_sha == "ABSENT"),
            before_apply_check=before_apply_check,
            enforce_current_sources=enforce_current_sources,
        )
    except Exception as exc:
        try:
            lifecycle_status = client_whitelist_lifecycle.status(state_file).get("status", "UNKNOWN")
        except Exception:
            lifecycle_status = "UNKNOWN"
        recovery_required = lifecycle_status in {
            "APPLYING", "DISABLING", "RECOVERY_REQUIRED", "UNKNOWN"
        }
        status = ActionStatus.RECOVERY_REQUIRED if recovery_required else ActionStatus.FAILED
        recovery_reference = str(state_file) if recovery_required else None
        typed = ActionResult.build(
            plan,
            status,
            message_code=(
                "CLIENT_WHITELIST_ENABLE_RECOVERY_REQUIRED"
                if recovery_required else "CLIENT_WHITELIST_ENABLE_FAILED"
            ),
            message=(
                "Client Whitelist Lifecycle outcome is uncertain; inspect the lifecycle recovery state."
                if recovery_required else
                "Client Whitelist enable did not complete; no successful Panel synchronization was verified."
            ),
            changed=lifecycle_status in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED"},
            recovery_reference=recovery_reference,
        ).to_dict()
        return {
            "mode": "RECOVERY_REQUIRED" if recovery_required else "FAILED",
            "status": "RECOVERY_REQUIRED" if recovery_required else "FAILED",
            "operation_id": plan.operation_id,
            "action_id": plan.action_id,
            "error": str(exc),
            "recovery_reference": recovery_reference,
            "action_result": typed,
            "panel_changed": None if recovery_required else False,
            "firewall_changed": False,
        }

    typed = ActionResult.build(
        plan,
        ActionStatus.VERIFIED,
        message_code="CLIENT_WHITELIST_ENABLED",
        message="The confirmed Client Whitelist template plan was applied and verified by Lifecycle.",
        changed=bool(result.get("panel_changed")),
        verified_checks=(
            "artifact_and_sidecar_fingerprints_revalidated",
            "delivery_and_template_plan_revalidated",
            "lifecycle_state_revalidated",
            "panel_template_read_back_verified",
        ),
    ).to_dict()
    return {
        **result,
        "operation_id": plan.operation_id,
        "action_id": plan.action_id,
        "template_plan_sha256": fresh["template_plan_sha256"],
        "candidate_artifact_sha256": fresh["candidate_artifact_sha256"],
        "candidate_sidecar_sha256": fresh["candidate_sidecar_sha256"],
        "action_result": typed,
    }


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


def _preview_recovery(*, _manager_module: Any = None, **kwargs: Any) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    report = client_whitelist_lifecycle.preview_recovery(**kwargs)
    if report.get("status") != "READY":
        return report
    return _lifecycle_preview(
        "routing.clientwhitelist.recover",
        report,
        "Compensate only exact transaction after-images back to the recorded before-images.",
    )


def _preview_recovery_resolution(
    *,
    _manager_module: Any = None,
    resource_id: str,
    reason: str,
    action: str = "PRESERVE_THIRD",
    **kwargs: Any,
) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    if action != "PRESERVE_THIRD":
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
            "status": "BLOCKED",
            "error": "Only PRESERVE_THIRD is currently supported.",
            "panel_changed": False,
        }
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 512:
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
            "status": "BLOCKED",
            "error": "A reason of 1-512 characters is required.",
            "panel_changed": False,
        }
    report = client_whitelist_lifecycle.preview_recovery(**kwargs)
    if not isinstance(report.get("state_sha256"), str) or not isinstance(report.get("transaction_id"), str):
        return {
            **report,
            "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
            "status": "BLOCKED",
            "error": "Recovery preview has no valid lifecycle or transaction identity.",
            "panel_changed": False,
        }
    observation = next(
        (item for item in report.get("resources", []) if item.get("resource") == resource_id),
        None,
    )
    if observation is None or observation.get("classification") != "THIRD":
        return {
            **report,
            "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
            "status": "BLOCKED",
            "error": "The selected resource is not currently classified as THIRD.",
            "panel_changed": False,
        }
    observed_sha256 = observation.get("current_sha256")
    if not isinstance(observed_sha256, str) or len(observed_sha256) != 64:
        return {
            **report,
            "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
            "status": "BLOCKED",
            "error": "The selected resource has no exact observed digest.",
            "panel_changed": False,
        }
    reason_sha256 = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
    plan = ActionPlan.build(
        "routing.clientwhitelist.resolve-recovery-drift",
        targets=(
            PlanTarget(
                "client_whitelist.recovery_resource",
                resource_id,
                observed_sha256,
            ),
        ),
        preconditions=(
            f"lifecycle_state_sha256:{report['state_sha256']}",
            f"transaction_id:{report['transaction_id']}",
            f"resource_id:{resource_id}",
            f"observed_sha256:{observed_sha256}",
            "action:PRESERVE_THIRD",
            f"reason_sha256:{reason_sha256}",
        ),
        expected_effects=(
            "Persist an immutable operator decision to preserve this exact THIRD resource image.",
            "Do not mutate Panel or Sidecar and keep lifecycle status RECOVERY_REQUIRED.",
        ),
        confirmation_required=True,
    )
    return {
        **report,
        "mode": "READ_ONLY_CLIENT_WHITELIST_OPERATOR_RESOLUTION_PREVIEW",
        "status": "READY",
        "action": "PRESERVE_THIRD",
        "resource_id": resource_id,
        "observed_sha256": observed_sha256,
        "reason_sha256": reason_sha256,
        "action_plan": plan.to_dict(),
        "operation_id": plan.operation_id,
        "plan_sha256": plan.plan_sha256,
        "panel_changed": False,
    }


def _apply_recovery_resolution(
    *,
    _manager_module: Any = None,
    action_plan: dict[str, Any],
    resource_id: str,
    reason: str,
    **kwargs: Any,
) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    plan = action_plan_from_dict(action_plan)
    if (
        plan.action_id != "routing.clientwhitelist.resolve-recovery-drift"
        or len(plan.targets) != 1
        or plan.targets[0].resource_id != "client_whitelist.recovery_resource"
        or plan.targets[0].scope != resource_id
        or plan.targets[0].expected_state_sha256 is None
        or plan.confirmation_required is not True
    ):
        raise ClientWhitelistDispatchError("operator recovery ActionPlan has an invalid resource binding")

    def precondition(prefix: str) -> str:
        matches = [
            item[len(prefix):] for item in plan.preconditions if item.startswith(prefix)
        ]
        if len(matches) != 1:
            raise ClientWhitelistDispatchError(f"operator recovery ActionPlan has invalid {prefix} binding")
        return matches[0]

    expected_transaction_id = precondition("transaction_id:")
    expected_resource_id = precondition("resource_id:")
    expected_digest = precondition("observed_sha256:")
    reason_digest = hashlib.sha256(reason.strip().encode("utf-8")).hexdigest()
    if (
        expected_resource_id != resource_id
        or precondition("action:") != "PRESERVE_THIRD"
        or precondition("reason_sha256:") != reason_digest
        or plan.targets[0].expected_state_sha256 != expected_digest
    ):
        raise ClientWhitelistDispatchError("operator recovery reason, resource, action or digest changed after preview")

    kwargs.pop("confirmed", None)
    kwargs.pop("expected_plan_sha256", None)
    result = client_whitelist_lifecycle.resolve_recovery_drift(
        confirmed=True,
        expected_state_sha256=precondition("lifecycle_state_sha256:"),
        expected_transaction_id=expected_transaction_id,
        resource_id=resource_id,
        expected_current_sha256=expected_digest,
        action="PRESERVE_THIRD",
        reason=reason,
        **kwargs,
    )
    verified = result.get("status") == "PRESERVED"
    typed = ActionResult.build(
        plan,
        ActionStatus.VERIFIED if verified else ActionStatus.RECOVERY_REQUIRED,
        message_code=(
            "CLIENT_WHITELIST_DRIFT_PRESERVED"
            if verified else "CLIENT_WHITELIST_DRIFT_RESOLUTION_STALE"
        ),
        message=(
            "The exact third-party resource image was recorded for preservation; lifecycle remains RECOVERY_REQUIRED."
            if verified else
            "The resource changed while recording the preservation decision; lifecycle remains RECOVERY_REQUIRED."
        ),
        changed=True,
        verified_checks=(
            "transaction_and_resource_identity_revalidated",
            "exact_current_digest_revalidated",
            "immutable_operator_resolution_record_created",
            "panel_and_sidecar_content_left_unchanged",
            "lifecycle_status_not_promoted",
        ) if verified else (),
    ).to_dict()
    return {
        **result,
        "operation_id": plan.operation_id,
        "action_id": plan.action_id,
        "action_result": typed,
    }


def _apply_recovery(
    *,
    _manager_module: Any = None,
    action_plan: dict[str, Any],
    **kwargs: Any,
) -> dict[str, Any]:
    from routing import client_whitelist_lifecycle

    plan = action_plan_from_dict(action_plan)
    if (
        plan.action_id != "routing.clientwhitelist.recover"
        or len(plan.targets) != 1
        or plan.targets[0].resource_id != "client_whitelist.lifecycle_state"
        or plan.targets[0].expected_state_sha256 is None
        or plan.confirmation_required is not True
    ):
        raise ClientWhitelistDispatchError("recovery ActionPlan targets an invalid lifecycle state")
    kwargs.pop("confirmed", None)
    kwargs.pop("expected_plan_sha256", None)
    expected_transaction_id = next(
        (
            item.split(":", 1)[1]
            for item in plan.preconditions
            if item.startswith("transaction_id:")
        ),
        None,
    )
    if not expected_transaction_id:
        raise ClientWhitelistDispatchError("recovery ActionPlan has no transaction identity")
    result = client_whitelist_lifecycle.recover_interrupted_lifecycle(
        confirmed=True,
        expected_state_sha256=plan.targets[0].expected_state_sha256,
        expected_transaction_id=expected_transaction_id,
        **kwargs,
    )
    return _result_from_lifecycle(
        plan,
        result,
        message_code="CLIENT_WHITELIST_RECOVERED",
        message="Interrupted Client Whitelist transaction was compensated to its recorded before-images and verified.",
        verified_checks=(
            "transaction_identity_and_journal_validated",
            "all_template_before_images_read_back",
            "sidecar_before_image_read_back",
            "prior_lifecycle_checkpoint_restored",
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
        action_id="routing.clientwhitelist.enable",
        aliases=("client-enable", "client-enable-active"),
        preview=_preview_enable,
        apply=_apply_enable,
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
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.recover",
        aliases=("client-recover-interrupted",),
        preview=_preview_recovery,
        apply=_apply_recovery,
    ),
    RegisteredClientWhitelistAction(
        action_id="routing.clientwhitelist.resolve-recovery-drift",
        aliases=("client-preserve-third-party",),
        preview=_preview_recovery_resolution,
        apply=_apply_recovery_resolution,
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
                    "Client Whitelist candidate apply requires a persisted candidate path"
                )
        else:
            raw_plan = arguments.get("action_plan")
            if not isinstance(raw_plan, dict):
                raise ClientWhitelistDispatchError("Client Whitelist mutation requires its confirmed ActionPlan")
            plan = action_plan_from_dict(raw_plan)
            if (
                plan.action_id != action.action_id
                or plan.plan_sha256 != digest
                or not plan.verify_digest()
                or plan.confirmation_required is not True
            ):
                raise ClientWhitelistDispatchError("Client Whitelist ActionPlan is invalid or stale")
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
