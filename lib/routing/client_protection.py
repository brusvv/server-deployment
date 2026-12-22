#!/usr/bin/env python3
"""Bind active Remnawave Response Rules to protected client template formats.

The module is local Server Deployment code. It reads two independent Panel API
consumers: Subscription Settings and Client Whitelist. It never calls eGamesAPI.
Server Xray RU Guard remains a separate Config Profile protection plane.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing import subscription_settings  # noqa: E402
from routing import client_whitelist_lifecycle  # noqa: E402
from routing import client_whitelist_actions as client_whitelist_actions_module  # noqa: E402
from routing.whitelist import api as whitelist_api  # noqa: E402

DEFAULT_EXPANDED_LIST = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "generated" / "client-whitelist.txt"
)
DEFAULT_SUBSCRIPTION_SETTINGS_STATE = remnawave_api.DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE
DEFAULT_CLIENT_WHITELIST_STATE = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE
DEFAULT_HOST_INSPECTOR_STATE = remnawave_api.DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE
DEFAULT_SELECTORS_FILE = whitelist_api.DEFAULT_SELECTORS_FILE
DEFAULT_SIDECAR_FILE = whitelist_api.DEFAULT_SIDECAR_FILE
DEFAULT_BACKUP_DIR = whitelist_api.DEFAULT_BACKUP_DIR
FORMATS = whitelist_api.FORMATS


class ClientProtectionError(RuntimeError):
    """Client protection scope or apply could not be validated safely."""


def _operator_text(english: str, russian: str) -> str:
    """Select operator-facing CLI text without translating product identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def _fingerprint(settings: dict[str, Any]) -> str:
    """Fingerprint every Subscription Settings field that affects format selection."""
    relevant = {
        "responseRules": settings.get("responseRules"),
        "serveJsonAtBaseSubscription": settings.get("serveJsonAtBaseSubscription") is True,
    }
    encoded = json.dumps(
        relevant, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def resolve_protection_scope(settings: dict[str, Any]) -> dict[str, Any]:
    """Resolve the minimum safe template set from response rules and bypass paths.

    Explicit Response Rules select individual formats. Any feature that can
    bypass that mapping widens the target to all five templates.
    """
    delivery = subscription_settings.delivery_map(settings)
    active_formats = set(delivery.get("template_formats_reachable", []))
    if active_formats - set(FORMATS):
        raise ClientProtectionError("Response Rules delivery map contains an unsupported template format")

    response_rules = settings.get("responseRules")
    rule_settings = (
        response_rules.get("settings", {})
        if isinstance(response_rules, dict) else {}
    )
    if not isinstance(rule_settings, dict):
        raise ClientProtectionError("Response Rules settings are not an object")
    paths_blocked = rule_settings.get("disableSubscriptionAccessByPath") is True
    paths_accessible = not paths_blocked
    json_at_base = settings.get("serveJsonAtBaseSubscription") is True

    widen_reasons: list[str] = []
    manual_review_reasons: list[str] = []
    if paths_accessible:
        widen_reasons.append(
            "additional subscription paths are not explicitly blocked; non-rule format paths may remain reachable"
        )
    if delivery.get("subscription_template_overrides"):
        widen_reasons.append(
            "Response Rule subscriptionTemplate overrides are present and their final target cannot be resolved safely"
        )
        manual_review_reasons.append(
            "resolve each Response Rule subscriptionTemplate override to an actual Panel template before applying protection"
        )
    if delivery.get("unsupported_response_types"):
        widen_reasons.append(
            "one or more enabled Response Rules use an unrecognized response type"
        )
        manual_review_reasons.append(
            "identify the target format for every unrecognized Response Rule responseType before applying protection"
        )
    if delivery.get("template_resolution_modifiers"):
        widen_reasons.append(
            "Response Rule modifiers can change which Host or base-URL template is used"
        )
        manual_review_reasons.append(
            "resolve ignoreHostXrayJsonTemplate and ignoreServeJsonAtBaseSubscription effects before applying protection"
        )

    if json_at_base:
        active_formats.add("xray")

    if widen_reasons:
        target_formats = list(FORMATS)
        scope_mode = "ALL_FIVE_FORMATS_CONSERVATIVE"
    else:
        target_formats = [fmt for fmt in FORMATS if fmt in active_formats]
        scope_mode = "ACTIVE_RESPONSE_RULE_FORMATS"

    rows = []
    for fmt in FORMATS:
        rows.append({
            "format": fmt,
            "selected_by_response_rules": fmt in set(delivery.get("template_formats_reachable", [])),
            "required_by_base_json_setting": fmt == "xray" and json_at_base,
            "included_in_protection_scope": fmt in target_formats,
            "reason": (
                "selected by active Response Rules"
                if fmt in set(delivery.get("template_formats_reachable", []))
                else (
                    "JSON at base subscription URL"
                    if fmt == "xray" and json_at_base
                    else (
                        "conservative inclusion because a bypass/override makes the effective format uncertain"
                        if widen_reasons and fmt in target_formats
                        else "not selected by the current delivery rules"
                    )
                )
            ),
        })

    return {
        "delivery_map": delivery,
        "scope_mode": scope_mode,
        "selected_by_response_rules": [fmt for fmt in FORMATS if fmt in set(delivery.get("template_formats_reachable", []))],
        "formats_to_protect": target_formats,
        "formats_not_in_scope": [fmt for fmt in FORMATS if fmt not in target_formats],
        "extra_paths_blocked": paths_blocked,
        "extra_paths_accessible_or_unknown": paths_accessible,
        "json_at_base_subscription": json_at_base,
        "widen_reasons": widen_reasons,
        "manual_review_reasons": manual_review_reasons,
        "apply_allowed": not manual_review_reasons,
        "formats": rows,
    }


def _load_settings_snapshot(
    state_file: str | Path,
    *,
    api_call_fn: Callable | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    panel = subscription_settings.load_panel(
        state_file, api_call_fn=api_call_fn
    )
    settings = subscription_settings.get_settings(
        panel, api_call_fn=api_call_fn
    )
    return panel, settings


def preview_active_client_protection(
    expanded_list_path: str | Path = DEFAULT_EXPANDED_LIST,
    *,
    subscription_settings_state_file: str | Path = DEFAULT_SUBSCRIPTION_SETTINGS_STATE,
    client_whitelist_state_file: str | Path = DEFAULT_CLIENT_WHITELIST_STATE,
    host_inspector_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    enforce_current_sources: bool = True,
    overrides_path: str | Path = whitelist_api.DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = whitelist_api.DEFAULT_PROVIDER_FILE,
) -> dict[str, Any]:
    """Read-only combined view of Response Rules and selected client templates."""
    _settings_panel, settings = _load_settings_snapshot(
        subscription_settings_state_file,
        api_call_fn=subscription_api_call_fn,
    )
    scope = resolve_protection_scope(settings)
    formats = scope["formats_to_protect"]
    delivery_fingerprint = _fingerprint(settings)

    report: dict[str, Any] = {
        "mode": "READ_ONLY_ACTIVE_CLIENT_PROTECTION_COMPATIBILITY",
        "status": "NO_CLIENT_TEMPLATE_FORMATS_SELECTED" if not formats else "PENDING_TEMPLATE_PREVIEW",
        "delivery": {
            "enabled_response_rule_count": scope["delivery_map"]["enabled_rule_count"],
            "template_formats_reachable": scope["delivery_map"]["template_formats_reachable"],
            "generic_xray_base64_rule_count": scope["delivery_map"]["generic_xray_base64_rule_count"],
            "browser_rule_count": scope["delivery_map"]["browser_rule_count"],
            "subscription_template_overrides": scope["delivery_map"]["subscription_template_overrides"],
            "template_resolution_modifiers": scope["delivery_map"]["template_resolution_modifiers"],
            "unsupported_response_types": scope["delivery_map"]["unsupported_response_types"],
            "extra_paths_blocked": scope["extra_paths_blocked"],
            "json_at_base_subscription": scope["json_at_base_subscription"],
        },
        "protection_scope": {
            "mode": scope["scope_mode"],
            "formats_to_protect": formats,
            "formats_not_in_scope": scope["formats_not_in_scope"],
            "widen_reasons": scope["widen_reasons"],
            "manual_review_reasons": scope["manual_review_reasons"],
            "apply_allowed": scope["apply_allowed"],
            "formats": scope["formats"],
        },
        "templates": [],
        "client_whitelist_preview": None,
        "server_xray_guard": {
            "scope": "SERVER_CONFIG_PROFILE_ONLY",
            "relationship": "independent from client Subscription Template renderers",
        },
        "delivery_fingerprint": delivery_fingerprint,
        "panel_changed": False,
        "notes": [
            "The compatibility report is generated by Server Deployment; no eGamesAPI service is contacted.",
            "Template renderers update client routing in the subscription configs. Server Xray RU Guard updates a Config Profile and is a separate protection layer.",
            "Host bindings, per-user External Squad overrides and real-client HTTP delivery still require live acceptance.",
        ],
    }

    if not formats:
        report["status"] = "NO_CLIENT_TEMPLATE_FORMATS_SELECTED"
        report["templates"] = [
            {
                **row,
                "template": None,
                "whitelist_preview": "NOT_REQUIRED",
            }
            for row in scope["formats"]
        ]
        return report

    plan = whitelist_api.preview_client_whitelist(
        expanded_list_path,
        formats=formats,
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
    plan_by_format = {
        item["format"]: item for item in plan.get("templates", [])
        if isinstance(item, dict) and isinstance(item.get("format"), str)
    }
    for row in scope["formats"]:
        fmt = row["format"]
        operation = plan_by_format.get(fmt)
        if operation is None:
            template_state = "NOT_SELECTED"
            template = None
        else:
            template_state = "RENDERED" if not operation.get("changed") else "WILL_CHANGE"
            template = {
                "name": operation.get("name"),
                "uuid": operation.get("uuid"),
                "template_type": operation.get("template_type"),
                "changed": operation.get("changed") is True,
                "before_sha256": operation.get("before_sha256"),
                "after_sha256": operation.get("after_sha256"),
            }
        report["templates"].append({
            **row,
            "template_state": template_state,
            "template": template,
        })
    report["client_whitelist_preview"] = plan
    if plan.get("total_templates") != len(formats):
        report["status"] = "INCOMPLETE"
    elif not scope["apply_allowed"]:
        report["status"] = "MANUAL_REVIEW_REQUIRED"
    else:
        report["status"] = "READY"
    return report


def apply_active_client_protection(
    expanded_list_path: str | Path = DEFAULT_EXPANDED_LIST,
    *,
    confirmed: bool = False,
    expected_delivery_fingerprint: str | None = None,
    subscription_settings_state_file: str | Path = DEFAULT_SUBSCRIPTION_SETTINGS_STATE,
    client_whitelist_state_file: str | Path = DEFAULT_CLIENT_WHITELIST_STATE,
    host_inspector_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Apply Client Whitelist only to the currently reachable template formats."""
    if confirmed is not True:
        raise ClientProtectionError(
            "active client protection apply requires explicit operator confirmation"
        )
    if not isinstance(expected_delivery_fingerprint, str) or len(expected_delivery_fingerprint) != 64:
        raise ClientProtectionError(
            "active client protection apply requires the fingerprint from a displayed read-only preview"
        )

    _settings_panel, before = _load_settings_snapshot(
        subscription_settings_state_file,
        api_call_fn=subscription_api_call_fn,
    )
    scope = resolve_protection_scope(before)
    formats = scope["formats_to_protect"]
    if not scope["apply_allowed"]:
        raise ClientProtectionError(
            "client protection apply is blocked pending manual template mapping: "
            + "; ".join(scope["manual_review_reasons"])
        )
    if not formats:
        raise ClientProtectionError(
            "no format-specific client templates are selected by Response Rules; "
            "no Subscription Template will be patched"
        )

    expected_fingerprint = _fingerprint(before)
    if (
        expected_delivery_fingerprint is not None
        and expected_fingerprint != expected_delivery_fingerprint
    ):
        raise ClientProtectionError(
            "Subscription Settings changed after the displayed preview; "
            "rerun preview before applying client protection"
        )

    def verify_delivery_rules_unchanged() -> None:
        _latest_panel, latest = _load_settings_snapshot(
            subscription_settings_state_file,
            api_call_fn=subscription_api_call_fn,
        )
        if _fingerprint(latest) != expected_fingerprint:
            raise ClientProtectionError(
                "Subscription Settings changed while the template protection plan was being prepared; "
                "no template PATCH was attempted"
            )

    result = whitelist_api.apply_client_whitelist(
        expanded_list_path,
        confirmed=True,
        formats=formats,
        state_file=client_whitelist_state_file,
        host_state_file=host_inspector_state_file,
        selectors_file=selectors_file,
        sidecar_file=sidecar_file,
        backup_dir=backup_dir,
        api_call_fn=template_api_call_fn,
        before_apply_check=verify_delivery_rules_unchanged,
    )
    return {
        "mode": "ACTIVE_CLIENT_PROTECTION_APPLIED",
        "scope_mode": scope["scope_mode"],
        "formats": formats,
        "delivery_fingerprint": expected_fingerprint,
        "template_apply": result,
        "panel_changed": True if result.get("applied") else False,
        "notes": [
            "Only the formats reachable through the verified Subscription Settings snapshot were rendered and applied.",
            "A final Subscription Settings read-back was performed immediately before the template PATCH sequence.",
            "The Client Whitelist template transaction has its own backup, read-back and rollback; the two Panel API resources are not one atomic transaction.",
        ],
    }



def sync_active_client_whitelist(
    expanded_list_path: str | Path = DEFAULT_EXPANDED_LIST,
    *,
    confirm_fn: Callable[[dict[str, Any]], bool] | None = None,
    expected_plan_fingerprint: str | None = None,
    expected_delivery_fingerprint: str | None = None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    expected_lifecycle_state_sha256: str | None = None,
    enforce_current_sources: bool = True,
    overrides_path: str | Path = whitelist_api.DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = whitelist_api.DEFAULT_PROVIDER_FILE,
    subscription_settings_state_file: str | Path = DEFAULT_SUBSCRIPTION_SETTINGS_STATE,
    client_whitelist_state_file: str | Path = DEFAULT_CLIENT_WHITELIST_STATE,
    host_inspector_state_file: str | Path = DEFAULT_HOST_INSPECTOR_STATE,
    selectors_file: str | Path = DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    lifecycle_state_file: str | Path = client_whitelist_lifecycle.DEFAULT_STATE_FILE,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Synchronize an already-active Client Whitelist without enabling an OFF one.

    Callers decide whether the operation is authorized (interactive menu action
    or explicitly enabled scheduled source refresh). Template changes still go
    through the lifecycle manager, which preserves the original baseline and
    verifies Response Rules, template ownership, backups and read-back.
    """
    lifecycle_report = client_whitelist_lifecycle.status(lifecycle_state_file)
    current_status = lifecycle_report.get("status")
    if current_status == "OFF":
        return {
            "mode": "SKIPPED_INACTIVE",
            "status": "OFF",
            "reason": "Client Whitelist is OFF; source generation must not enable it implicitly",
            "changed_templates": 0,
            "panel_changed": False,
        }
    if current_status != "ACTIVE":
        raise ClientProtectionError(
            "cannot synchronize Client Whitelist while lifecycle state is "
            f"{current_status!r}; inspect recovery/status before updating sources"
        )

    scope_mode = lifecycle_report.get("scope_mode")
    explicit_all_formats = scope_mode in {
        "EXPLICIT_ALL_FIVE_FORMATS",
        "ALL_FIVE_FORMATS_INSTALL_PROFILE",
    }
    if explicit_all_formats:
        formats = lifecycle_report.get("formats")
        if (
            not isinstance(formats, list)
            or not formats
            or any(item not in whitelist_api.FORMATS for item in formats)
            or len(set(formats)) != len(formats)
            or set(formats) != set(whitelist_api.FORMATS)
        ):
            raise ClientProtectionError(
                "explicit Client Whitelist lifecycle has an invalid managed format list"
            )
        plan = whitelist_api.preview_client_whitelist(
            expanded_list_path,
            formats=formats,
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
        if plan.get("total_templates") != len(formats):
            raise ClientProtectionError(
                "not every explicitly managed Extended+ template could be previewed; no update was attempted"
            )
        preview = {
            "status": "READY",
            "delivery_fingerprint": "EXPLICIT_ALL_FIVE_FORMATS",
            "protection_scope": {
                "mode": scope_mode,
                "formats_to_protect": formats,
                "apply_allowed": True,
                "manual_review_reasons": [],
            },
            "templates": plan.get("templates", []),
            "client_whitelist_preview": plan,
        }
    else:
        preview = preview_active_client_protection(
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
        if preview.get("status") != "READY":
            reasons = preview.get("protection_scope", {}).get("manual_review_reasons", [])
            detail = "; ".join(str(item) for item in reasons) or str(preview.get("status"))
            raise ClientProtectionError(
                "automatic Client Whitelist synchronization is blocked by the active "
                f"Response Rules/template mapping: {detail}"
            )
        formats = preview["protection_scope"]["formats_to_protect"]

    plan = preview.get("client_whitelist_preview")
    if not isinstance(plan, dict) or not isinstance(plan.get("plan_sha256"), str):
        raise ClientProtectionError("active Client Whitelist preview did not produce a valid template plan")
    changed_templates = plan.get("changed_templates")
    if type(changed_templates) is not int or changed_templates < 0:
        raise ClientProtectionError("active Client Whitelist preview returned an invalid change count")
    if (
        expected_plan_fingerprint is not None
        and plan["plan_sha256"] != expected_plan_fingerprint
    ):
        raise ClientProtectionError(
            "Panel template plan changed after the confirmed Client Whitelist candidate; "
            "no template PATCH was attempted"
        )
    if (
        expected_delivery_fingerprint is not None
        and preview["delivery_fingerprint"] != expected_delivery_fingerprint
    ):
        raise ClientProtectionError(
            "Subscription Settings delivery rules changed after the confirmed Client Whitelist candidate; "
            "no template PATCH was attempted"
        )

    if changed_templates and confirm_fn is not None and not confirm_fn(preview):
        return {
            "mode": "CANCELLED",
            "status": "ACTIVE",
            "changed_templates": changed_templates,
            "panel_changed": False,
        }

    action_preview = client_whitelist_actions_module.dispatch(
        "routing.clientwhitelist.enable",
        "preview",
        expanded_list_path=expanded_list_path,
        formats=formats if explicit_all_formats else None,
        scope_mode=scope_mode if explicit_all_formats else "EXPLICIT_API_FORMAT_SCOPE",
        subscription_settings_state_file=subscription_settings_state_file,
        client_whitelist_state_file=client_whitelist_state_file,
        host_inspector_state_file=host_inspector_state_file,
        selectors_file=selectors_file,
        sidecar_file=sidecar_file,
        lifecycle_state_file=lifecycle_state_file,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
        expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
        expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
        expected_plan_fingerprint=expected_plan_fingerprint,
        expected_delivery_fingerprint=expected_delivery_fingerprint,
        expected_lifecycle_state_sha256=expected_lifecycle_state_sha256,
        enforce_current_sources=enforce_current_sources,
    )
    if (
        action_preview.get("status") != "READY"
        or action_preview.get("template_plan_sha256") != plan["plan_sha256"]
        or action_preview.get("delivery_fingerprint") != preview["delivery_fingerprint"]
    ):
        raise ClientProtectionError(
            "Client Whitelist action registry preview no longer matches the verified candidate; no Panel PATCH was attempted"
        )
    result = client_whitelist_actions_module.dispatch(
        "routing.clientwhitelist.enable",
        "apply",
        confirmed=True,
        action_plan=action_preview["action_plan"],
        expected_plan_sha256=action_preview["plan_sha256"],
        expanded_list_path=expanded_list_path,
        formats=formats if explicit_all_formats else None,
        scope_mode=scope_mode if explicit_all_formats else "EXPLICIT_API_FORMAT_SCOPE",
        subscription_settings_state_file=subscription_settings_state_file,
        client_whitelist_state_file=client_whitelist_state_file,
        host_inspector_state_file=host_inspector_state_file,
        selectors_file=selectors_file,
        sidecar_file=sidecar_file,
        lifecycle_state_file=lifecycle_state_file,
        backup_dir=backup_dir,
        subscription_api_call_fn=subscription_api_call_fn,
        template_api_call_fn=template_api_call_fn,
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
        expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
        expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
        expected_plan_fingerprint=expected_plan_fingerprint,
        expected_delivery_fingerprint=expected_delivery_fingerprint,
        expected_lifecycle_state_sha256=expected_lifecycle_state_sha256,
        enforce_current_sources=enforce_current_sources,
    )
    if result.get("action_result", {}).get("status") != "verified":
        raise ClientProtectionError(
            str(result.get("action_result", {}).get("message") or "Client Whitelist lifecycle did not verify synchronization")
        )
    template_apply = result.get("template_apply", {})
    return {
        "mode": "SYNCHRONIZED",
        "status": "ACTIVE",
        "changed_templates": changed_templates,
        "template_update": result,
        "panel_changed": bool(result.get("panel_changed")),
        "notes": [
            (
                "The explicitly managed template formats from Extended+ were synchronized."
                if explicit_all_formats
                else "Only template formats selected by the current verified Response Rules were synchronized."
            ),
            "The original pre-Whitelist template baseline was retained for exact disable/restore.",
            "A private backup, read-back verification and compensating rollback were handled by the lifecycle manager.",
            "No templates are PATCHed when the rendered plan is already current.",
        ],
    }

def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Manage Client Whitelist lifecycle against Remnawave subscription templates.",
        "Управление жизненным циклом Client Whitelist для шаблонов подписок Remnawave.",
    ))
    parser.add_argument("action", choices=("preview", "apply", "status", "disable-preview", "disable", "install-preview", "install-enable", "list-templates", "select-templates"))
    parser.add_argument("--expanded-list", default=str(DEFAULT_EXPANDED_LIST))
    parser.add_argument("--subscription-settings-state", default=str(DEFAULT_SUBSCRIPTION_SETTINGS_STATE))
    parser.add_argument("--client-whitelist-state", default=str(DEFAULT_CLIENT_WHITELIST_STATE))
    parser.add_argument("--host-inspector-state", default=str(DEFAULT_HOST_INSPECTOR_STATE))
    parser.add_argument("--selectors-file", default=str(DEFAULT_SELECTORS_FILE))
    parser.add_argument("--sidecar-file", default=str(DEFAULT_SIDECAR_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    parser.add_argument("--lifecycle-state", default=None)
    args = parser.parse_args(argv)
    try:
        options = {
            "subscription_settings_state_file": args.subscription_settings_state,
            "client_whitelist_state_file": args.client_whitelist_state,
            "host_inspector_state_file": args.host_inspector_state,
            "selectors_file": args.selectors_file,
            "sidecar_file": args.sidecar_file,
        }
        lifecycle = client_whitelist_lifecycle
        lifecycle_state = args.lifecycle_state or str(lifecycle.DEFAULT_STATE_FILE)
        if args.action == "list-templates":
            result = whitelist_api.list_template_candidates(
                state_file=args.client_whitelist_state,
                selectors_file=args.selectors_file,
            )
            _print_json(result)
            return 0
        if args.action == "select-templates":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ClientProtectionError(_operator_text("select-templates requires an interactive TTY.", "select-templates требует интерактивного терминала."))
            result = whitelist_api.configure_template_selectors_interactive(
                state_file=args.client_whitelist_state,
                selectors_file=args.selectors_file,
            )
            _print_json(result)
            return 0
        if args.action in {"install-preview", "install-enable"}:
            install_preview = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.enable",
                "preview",
                expanded_list_path=args.expanded_list,
                formats=list(whitelist_api.FORMATS),
                scope_mode="ALL_FIVE_FORMATS_INSTALL_PROFILE",
                client_whitelist_state_file=args.client_whitelist_state,
                host_inspector_state_file=args.host_inspector_state,
                selectors_file=args.selectors_file,
                sidecar_file=args.sidecar_file,
                lifecycle_state_file=lifecycle_state,
            )
            _print_json({
                "mode": "EXTENDED_PLUS_ALL_FORMATS_TEMPLATE_PREVIEW",
                "formats": list(whitelist_api.FORMATS),
                "client_whitelist_preview": install_preview,
                "lifecycle": lifecycle.status(lifecycle_state),
                "panel_changed": False,
            })
            if args.action == "install-preview":
                return 0
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ClientProtectionError(_operator_text("install-enable requires an interactive TTY.", "install-enable требует интерактивного терминала."))
            print(_operator_text("Extended+ applies Whitelist-only to all five supported client formats.", "Extended+ включает режим Whitelist-only для всех пяти поддерживаемых форматов клиентов."))
            print(_operator_text("The original template contents are stored so the operation can be reversed later.", "Исходное содержимое шаблонов сохраняется для последующего точного восстановления."))
            if input(_operator_text("Type APPLY to enable Client Whitelist for all five formats: ", "Введи APPLY, чтобы включить Client Whitelist для всех пяти форматов: ")).strip() != "APPLY":
                print(_operator_text("Cancelled; no Panel template was changed.", "Отменено; шаблоны Panel не изменены."))
                return 10
            result = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.enable",
                "apply",
                confirmed=True,
                action_plan=install_preview["action_plan"],
                expected_plan_sha256=install_preview["plan_sha256"],
                expanded_list_path=args.expanded_list,
                formats=list(whitelist_api.FORMATS),
                scope_mode="ALL_FIVE_FORMATS_INSTALL_PROFILE",
                backup_dir=args.backup_dir,
                lifecycle_state_file=lifecycle_state,
                client_whitelist_state_file=args.client_whitelist_state,
                host_inspector_state_file=args.host_inspector_state,
                selectors_file=args.selectors_file,
                sidecar_file=args.sidecar_file,
            )
            _print_json(result)
            return 0
        if args.action == "status":
            _print_json(lifecycle.status(lifecycle_state))
            return 0
        if args.action == "disable-preview":
            _print_json(client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.disable",
                "preview",
                client_whitelist_state_file=args.client_whitelist_state,
                sidecar_file=args.sidecar_file,
                state_file=lifecycle_state,
            ))
            return 0
        if args.action == "preview":
            preview = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.enable",
                "preview",
                expanded_list_path=args.expanded_list,
                formats=None,
                subscription_settings_state_file=args.subscription_settings_state,
                client_whitelist_state_file=args.client_whitelist_state,
                host_inspector_state_file=args.host_inspector_state,
                selectors_file=args.selectors_file,
                sidecar_file=args.sidecar_file,
                lifecycle_state_file=lifecycle_state,
            )
            preview["client_whitelist_lifecycle"] = lifecycle.status(lifecycle_state)
            _print_json(preview)
            return 0

        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ClientProtectionError(_operator_text(f"{args.action} requires an interactive TTY.", f"{args.action} требует интерактивного терминала."))

        if args.action == "disable":
            preview = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.disable",
                "preview",
                client_whitelist_state_file=args.client_whitelist_state,
                sidecar_file=args.sidecar_file,
                state_file=lifecycle_state,
            )
            _print_json(preview)
            if preview.get("status") == "ALREADY_OFF":
                print(_operator_text("Client Whitelist is already OFF; no Panel changes were needed.", "Client Whitelist уже выключен; изменения в Panel не требуются."))
                return 0
            if not preview.get("can_disable"):
                print(_operator_text("Disable is blocked; resolve the conflicts shown above first.", "Отключение заблокировано; сначала устрани перечисленные выше конфликты."))
                return 10
            print(_operator_text("This restores the exact pre-Whitelist template payloads and sidecar.", "Будут восстановлены точные исходные данные шаблонов и sidecar до включения Whitelist."))
            if input(_operator_text("Type DISABLE to continue: ", "Введи DISABLE, чтобы продолжить: ")).strip() != "DISABLE":
                print(_operator_text("Cancelled; no Panel template was changed.", "Отменено; шаблоны Panel не изменены."))
                return 10
            result = client_whitelist_actions_module.dispatch(
                "routing.clientwhitelist.disable",
                "apply",
                confirmed=True,
                action_plan=preview["action_plan"],
                expected_plan_sha256=preview["plan_sha256"],
                client_whitelist_state_file=args.client_whitelist_state,
                sidecar_file=args.sidecar_file,
                backup_dir=args.backup_dir,
                state_file=lifecycle_state,
            )
            _print_json(result)
            return 0

        preview = client_whitelist_actions_module.dispatch(
            "routing.clientwhitelist.enable",
            "preview",
            expanded_list_path=args.expanded_list,
            formats=None,
            subscription_settings_state_file=args.subscription_settings_state,
            client_whitelist_state_file=args.client_whitelist_state,
            host_inspector_state_file=args.host_inspector_state,
            selectors_file=args.selectors_file,
            sidecar_file=args.sidecar_file,
            lifecycle_state_file=lifecycle_state,
        )
        _print_json(preview)
        formats = preview["protection_scope"]["formats_to_protect"]
        if not formats:
            print(_operator_text("No client template formats need protection; no Panel write was attempted.", "Защита не требуется ни для одного формата клиентских шаблонов; запись в Panel не выполнялась."))
            return 10
        if not preview["protection_scope"]["apply_allowed"]:
            print(_operator_text("Apply is blocked pending manual mapping:", "Применение заблокировано до ручного сопоставления:"))
            for reason in preview["protection_scope"]["manual_review_reasons"]:
                print("  - " + reason)
            return 10
        print(_operator_text("Only the formats listed above will be patched. Full Tunnel defaults targeting the known proxy are changed to DIRECT.", "PATCH затронет только перечисленные выше форматы. Настройки Full Tunnel, направленные на известный прокси, будут изменены на DIRECT."))
        print(_operator_text("The original template contents are stored for a later exact restore.", "Исходное содержимое шаблонов сохраняется для последующего точного восстановления."))
        if input(_operator_text("Type APPLY to enable/update Client Whitelist: ", "Введи APPLY, чтобы включить или обновить Client Whitelist: ")).strip() != "APPLY":
            print(_operator_text("Cancelled; no Panel template was changed.", "Отменено; шаблоны Panel не изменены."))
            return 10
        result = client_whitelist_actions_module.dispatch(
            "routing.clientwhitelist.enable",
            "apply",
            confirmed=True,
            action_plan=preview["action_plan"],
            expected_plan_sha256=preview["plan_sha256"],
            expanded_list_path=args.expanded_list,
            formats=None,
            subscription_settings_state_file=args.subscription_settings_state,
            client_whitelist_state_file=args.client_whitelist_state,
            host_inspector_state_file=args.host_inspector_state,
            selectors_file=args.selectors_file,
            sidecar_file=args.sidecar_file,
            lifecycle_state_file=lifecycle_state,
            backup_dir=args.backup_dir,
        )
        _print_json(result)
        return 0
    except KeyboardInterrupt:
        print(_operator_text("INFO: operation cancelled; no further changes requested.", "ИНФО: операция отменена; дальнейшие изменения не запрашивались."), file=sys.stderr)
        return 130
    except (
        ClientProtectionError,
        subscription_settings.SubscriptionSettingsError,
        whitelist_api.WhitelistAPIError,
        whitelist_api.RendererError,
        remnawave_api.RemnawaveAPIError,
        lifecycle.ClientWhitelistLifecycleError,
        client_whitelist_actions_module.ClientWhitelistDispatchError,
    ) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
