#!/usr/bin/env python3
"""Tests for Response Rules-aware selective Client Whitelist protection."""
from __future__ import annotations

import copy
import importlib.util
import json
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "client_protection", ROOT / "lib" / "routing" / "client_protection.py"
)
module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)

UUID = "550e8400-e29b-41d4-a716-446655440000"


def settings(response_types=(), *, paths_blocked=True, json_at_base=False, override=False):
    rules = []
    for index, response_type in enumerate(response_types):
        item = {
            "name": f"rule-{index}",
            "enabled": True,
            "operator": "AND",
            "conditions": [],
            "responseType": response_type,
        }
        if override and index == 0:
            item["responseModifications"] = {"subscriptionTemplate": "operator-override"}
        rules.append(item)
    return {
        "uuid": UUID,
        "serveJsonAtBaseSubscription": json_at_base,
        "responseRules": {
            "version": "1",
            "settings": {"disableSubscriptionAccessByPath": paths_blocked},
            "rules": rules,
        },
        "hwidSettings": {"enabled": False, "fallbackDeviceLimit": 3},
    }


# A closed-path strict preset selects only formats actually reachable by rules.
strict = settings(
    ["XRAY_JSON", "MIHOMO", "SINGBOX", "BROWSER", "STATUS_CODE_404"]
)
scope = module.resolve_protection_scope(strict)
assert scope["scope_mode"] == "ACTIVE_RESPONSE_RULE_FORMATS"
assert scope["apply_allowed"] is True
assert scope["formats_to_protect"] == ["xray", "singbox", "mihomo"]
assert scope["formats_not_in_scope"] == ["stash", "clash"]
assert scope["extra_paths_blocked"] is True

# If additional paths are open or cannot be proven blocked, all five templates are protected.
open_paths = settings(["XRAY_JSON"], paths_blocked=False)
scope = module.resolve_protection_scope(open_paths)
assert scope["scope_mode"] == "ALL_FIVE_FORMATS_CONSERVATIVE"
assert scope["formats_to_protect"] == list(module.FORMATS)
assert scope["widen_reasons"]

unknown = settings(["XRAY_JSON", "FUTURE_RESPONSE_TYPE"])
unknown_scope = module.resolve_protection_scope(unknown)
assert unknown_scope["formats_to_protect"] == list(module.FORMATS)
assert unknown_scope["apply_allowed"] is False
assert unknown_scope["manual_review_reasons"]

override = settings(["XRAY_JSON"], override=True)
override_scope = module.resolve_protection_scope(override)
assert override_scope["formats_to_protect"] == list(module.FORMATS)
assert override_scope["apply_allowed"] is False
assert override_scope["manual_review_reasons"]

# Per-rule modifiers can override the ordinary Xray template/base-JSON path.
modified = settings(["XRAY_JSON"])
modified["responseRules"]["rules"][0]["responseModifications"] = {
    "ignoreHostXrayJsonTemplate": True,
    "ignoreServeJsonAtBaseSubscription": True,
}
modified_scope = module.resolve_protection_scope(modified)
assert modified_scope["formats_to_protect"] == list(module.FORMATS)
assert modified_scope["apply_allowed"] is False
assert len(modified_scope["delivery_map"]["template_resolution_modifiers"]) == 2

# Base JSON at the root URL is a separate way to reach Xray JSON.
base_json = settings(["MIHOMO"], json_at_base=True)
scope = module.resolve_protection_scope(base_json)
assert scope["formats_to_protect"] == ["xray", "mihomo"]
assert scope["formats"][0]["required_by_base_json_setting"] is True

# With all paths blocked and only browser/base64/404 responses, no format template is reached.
no_templates = settings(["BROWSER", "XRAY_BASE64", "STATUS_CODE_404"])
assert module.resolve_protection_scope(no_templates)["formats_to_protect"] == []

# Preview joins the Panel rule snapshot to the existing five-template renderer plan.
strict_settings = settings(["XRAY_JSON", "MIHOMO", "SINGBOX"])
template_plan = {
    "templates": [
        {
            "format": fmt,
            "template_type": fmt.upper(),
            "name": f"test-{fmt}",
            "uuid": f"uuid-{fmt}",
            "changed": True,
            "before_sha256": "a" * 64,
            "after_sha256": "b" * 64,
        }
        for fmt in ("xray", "singbox", "mihomo")
    ],
    "changed_templates": 3,
    "total_templates": 3,
}
with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, strict_settings)), \
     patch.object(module.whitelist_api, "preview_client_whitelist", return_value=template_plan) as preview:
    report = module.preview_active_client_protection("generated-list.txt")
    assert report["status"] == "READY"
    assert report["protection_scope"]["formats_to_protect"] == ["xray", "singbox", "mihomo"]
    assert report["delivery"]["template_formats_reachable"] == ["mihomo", "singbox", "xray"]
    assert [item["format"] for item in report["templates"] if item.get("template")] == [
        "xray", "singbox", "mihomo"
    ]
    assert report["templates"][0]["template_state"] == "WILL_CHANGE"
    assert report["templates"][3]["template_state"] == "NOT_SELECTED"
    assert report["panel_changed"] is False
    assert report["protection_scope"]["apply_allowed"] is True
    assert report["protection_scope"]["manual_review_reasons"] == []
    assert preview.call_args.kwargs["formats"] == ["xray", "singbox", "mihomo"]

# An unresolved override remains visible in preview and is explicitly non-applicable.
all_format_template_plan = {
    "templates": [
        {
            "format": fmt,
            "template_type": fmt.upper(),
            "name": f"test-{fmt}",
            "uuid": f"uuid-{fmt}",
            "changed": True,
            "before_sha256": "a" * 64,
            "after_sha256": "b" * 64,
        }
        for fmt in module.FORMATS
    ],
    "changed_templates": len(module.FORMATS),
    "total_templates": len(module.FORMATS),
}
with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, override)), patch.object(module.whitelist_api, "preview_client_whitelist", return_value=all_format_template_plan):
    report = module.preview_active_client_protection("generated-list.txt")
    assert report["status"] == "MANUAL_REVIEW_REQUIRED"
    assert report["protection_scope"]["apply_allowed"] is False
    assert report["protection_scope"]["manual_review_reasons"]
    assert report["panel_changed"] is False

# A browser/Base64-only setup with all extra paths blocked does not query or PATCH a template.
with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, no_templates)), \
     patch.object(module.whitelist_api, "preview_client_whitelist") as preview:
    report = module.preview_active_client_protection("generated-list.txt")
    assert report["status"] == "NO_CLIENT_TEMPLATE_FORMATS_SELECTED"
    assert report["templates"][0]["whitelist_preview"] == "NOT_REQUIRED"
    preview.assert_not_called()

# A custom Response Rule template override widens preview scope but blocks automatic apply.
with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, override)), \
     patch.object(module.whitelist_api, "apply_client_whitelist") as apply:
    try:
        module.apply_active_client_protection(
            "generated-list.txt",
            confirmed=True,
            expected_delivery_fingerprint=module._fingerprint(override),
        )
    except module.ClientProtectionError as exc:
        assert "manual template mapping" in str(exc)
    else:
        raise AssertionError("unresolved subscriptionTemplate override was auto-applied")
    apply.assert_not_called()

# Apply requires the fingerprint returned by the displayed read-only preview.
with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, strict_settings)), \
     patch.object(module.whitelist_api, "apply_client_whitelist") as apply:
    try:
        module.apply_active_client_protection("generated-list.txt", confirmed=True)
    except module.ClientProtectionError as exc:
        assert "requires the fingerprint from a displayed" in str(exc)
    else:
        raise AssertionError("active-template apply without a preview fingerprint was accepted")
    apply.assert_not_called()

# Apply is forbidden without explicit confirmation.
try:
    module.apply_active_client_protection("generated-list.txt", confirmed=False)
except module.ClientProtectionError as exc:
    assert "explicit operator confirmation" in str(exc)
else:
    raise AssertionError("unconfirmed active-template protection apply was accepted")

# Apply is scoped to the displayed preview and runs a final rules fingerprint check before PATCH.
initial = copy.deepcopy(strict_settings)
captured = {}


def fake_apply(*args, **kwargs):
    captured.update(kwargs)
    kwargs["before_apply_check"]()
    return {"applied": True, "changed_templates": 3, "total_templates": 3}


with patch.object(module, "_load_settings_snapshot", return_value=({"token": "hidden"}, initial)), \
     patch.object(module.whitelist_api, "apply_client_whitelist", side_effect=fake_apply):
    result = module.apply_active_client_protection(
        "generated-list.txt",
        confirmed=True,
        expected_delivery_fingerprint=module._fingerprint(initial),
    )
assert captured["formats"] == ["xray", "singbox", "mihomo"]
assert captured["confirmed"] is True
assert result["mode"] == "ACTIVE_CLIENT_PROTECTION_APPLIED"
assert result["panel_changed"] is True

# A rule change between the displayed preview and the apply step aborts before the template API is called.
changed = copy.deepcopy(strict_settings)
changed["responseRules"]["rules"][0]["enabled"] = False
calls = []


def changed_snapshot(*args, **kwargs):
    calls.append(1)
    return {"token": "hidden"}, changed


with patch.object(module, "_load_settings_snapshot", side_effect=changed_snapshot), \
     patch.object(module.whitelist_api, "apply_client_whitelist") as apply:
    try:
        module.apply_active_client_protection(
            "generated-list.txt",
            confirmed=True,
            expected_delivery_fingerprint=module._fingerprint(strict_settings),
        )
    except module.ClientProtectionError as exc:
        assert "changed after the displayed preview" in str(exc)
    else:
        raise AssertionError("stale Response Rules preview was accepted")
    apply.assert_not_called()

# A change after the initial apply snapshot but before template PATCH is also rejected.
snapshots = [copy.deepcopy(strict_settings), copy.deepcopy(changed)]


def racing_snapshot(*args, **kwargs):
    return {"token": "hidden"}, snapshots.pop(0)


with patch.object(module, "_load_settings_snapshot", side_effect=racing_snapshot), \
     patch.object(module.whitelist_api, "apply_client_whitelist", side_effect=fake_apply) as apply:
    try:
        module.apply_active_client_protection(
            "generated-list.txt",
            confirmed=True,
            expected_delivery_fingerprint=module._fingerprint(strict_settings),
        )
    except module.ClientProtectionError as exc:
        assert "changed while the template protection plan" in str(exc)
    else:
        raise AssertionError("Response Rules race before PATCH was not detected")
    assert apply.call_count == 1


# Lifecycle state is private, checksummed, and defaults to OFF without a state file.
from routing import client_whitelist_lifecycle as lifecycle
from routing.whitelist import api

with tempfile.TemporaryDirectory() as temp:
    state_path = Path(temp) / "routing" / "client-whitelist-lifecycle.json"
    assert lifecycle.status(state_path)["status"] == "OFF"
    state_path.parent.mkdir(mode=0o700)
    state_path.parent.chmod(0o700)
    state_document = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "formats": ["mihomo"],
        "templates": [{"format": "mihomo", "uuid": UUID}],
        "artifact_sha256": "a" * 64,
        "delivery_fingerprint": "b" * 64,
    }
    lifecycle._write_state(state_path, state_document)
    lifecycle_report = lifecycle.status(state_path)
    assert lifecycle_report["status"] == "ACTIVE"
    assert lifecycle_report["managed_template_count"] == 1
    assert (state_path.stat().st_mode & 0o777) == 0o600
    state_path.write_text(state_path.read_text(encoding="utf-8").replace('"ACTIVE"', '"OFF"'), encoding="utf-8")
    state_path.chmod(0o600)
    try:
        lifecycle.status(state_path)
    except lifecycle.ClientWhitelistLifecycleError as exc:
        assert "checksum mismatch" in str(exc)
    else:
        raise AssertionError("tampered lifecycle state must fail checksum validation")


# The unified source updater never turns an OFF whitelist on implicitly.
with patch.object(lifecycle, "status", return_value={"status": "OFF"}), \
     patch.object(module, "preview_active_client_protection") as preview, \
     patch.object(lifecycle, "enable_or_update") as update:
    result = module.sync_active_client_whitelist(
        "generated-list.txt", lifecycle_state_file="lifecycle.json"
    )
    assert result["mode"] == "SKIPPED_INACTIVE"
    assert result["panel_changed"] is False
    preview.assert_not_called()
    update.assert_not_called()

# Active source synchronization uses the real typed dispatcher contract.
# Only the Panel transport and the renderer plan are isolated; dedicated
# Subscription Settings credentials are loaded and validated by production code.
ready_preview = {
    "status": "READY",
    "delivery_fingerprint": "d" * 64,
    "protection_scope": {
        "formats_to_protect": ["mihomo", "xray"],
        "apply_allowed": True,
    },
    "client_whitelist_preview": {
        "plan_sha256": "e" * 64,
        "changed_templates": 2,
        "total_templates": 2,
    },
}

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    expanded_file = root / "generated-list.txt"
    expanded_file.write_text("domain:example.org\n", encoding="utf-8")
    expanded_file.chmod(0o600)
    provenance_file = Path(str(expanded_file) + ".manifest.json")
    provenance_file.write_text('{"schema_version": 2}\n', encoding="utf-8")
    provenance_file.chmod(0o600)

    subscription_state_file = root / "subscription-settings-api.json"
    token_scopes = [
        endpoint[2]
        for endpoint in module.remnawave_api.TOKEN_SCOPE_REQUIREMENTS[
            "subscription-settings"
        ]["endpoints"]
    ]
    module.remnawave_api.save_config(
        {
            "tokenSource": "server-deployment",
            "url": "https://panel.example.test",
            "token": "temporary-dedicated-subscription-settings-token",
            "consumers": ["subscription-settings"],
            "scopes": token_scopes,
        },
        subscription_state_file,
    )

    strict_settings = settings(["XRAY_JSON", "MIHOMO", "SINGBOX"])
    delivery_fingerprint = module._fingerprint(strict_settings)
    template_plan = {
        "templates": [
            {
                "format": fmt,
                "template_type": fmt.upper(),
                "name": f"test-{fmt}",
                "uuid": template_uuid,
                "changed": True,
                "before_sha256": "a" * 64,
                "after_sha256": "b" * 64,
            }
            for fmt, template_uuid in (
                ("xray", "11111111-1111-4111-8111-111111111111"),
                ("singbox", "22222222-2222-4222-8222-222222222222"),
                ("mihomo", "33333333-3333-4333-8333-333333333333"),
            )
        ],
        "changed_templates": 3,
        "total_templates": 3,
        "plan_sha256": "e" * 64,
    }

    panel_calls = []

    def subscription_panel_transport(panel, method, path, body=None):
        assert panel["token"] == "temporary-dedicated-subscription-settings-token"
        assert method == "GET"
        assert path == "/api/subscription-settings"
        panel_calls.append((method, path))
        return copy.deepcopy(strict_settings)

    lifecycle_state_file = root / "client-whitelist-lifecycle.json"
    lifecycle_state_file.parent.mkdir(mode=0o700, exist_ok=True)
    lifecycle_state = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "scope_mode": "ACTIVE_RESPONSE_RULE_FORMATS",
        "formats": ["xray", "singbox", "mihomo"],
        "templates": [
            {"format": fmt, "uuid": item["uuid"]}
            for fmt, item in zip(
                ("xray", "singbox", "mihomo"), template_plan["templates"]
            )
        ],
        "artifact_sha256": "c" * 64,
        "delivery_fingerprint": delivery_fingerprint,
    }
    lifecycle._write_state(lifecycle_state_file, lifecycle_state)

    original_dispatch = module.client_whitelist_actions_module.dispatch
    original_observe_inputs = module.client_whitelist_actions_module._observe_enable_inputs
    original_preview_enable = module.client_whitelist_actions_module._preview_enable
    dispatch_results = []
    input_snapshots = []
    preview_reports = []

    def recording_observe_inputs(*args, **kwargs):
        snapshot, digest = original_observe_inputs(*args, **kwargs)
        input_snapshots.append((copy.deepcopy(snapshot), digest))
        return snapshot, digest

    def recording_preview_enable(*args, **kwargs):
        report = original_preview_enable(*args, **kwargs)
        raw_plan = report.get("action_plan")
        target_sha = (
            raw_plan.get("targets", [{}])[0].get("expected_state_sha256")
            if isinstance(raw_plan, dict) else None
        )
        preview_reports.append({
            "status": report.get("status"),
            "target_sha256": target_sha,
            "plan_sha256": report.get("plan_sha256"),
        })
        return report

    def recording_dispatch(*args, **kwargs):
        try:
            dispatch_result = original_dispatch(*args, **kwargs)
        except Exception:
            if args[:2] == ("routing.clientwhitelist.enable", "apply"):
                raw_preview = next(
                    (item[2] for item in reversed(dispatch_results)
                     if item[0][:2] == ("routing.clientwhitelist.enable", "preview")),
                    None,
                )
                supplied_plan = kwargs.get("action_plan")
                apply_report = preview_reports[-1] if preview_reports else None
                supplied_target = (
                    supplied_plan.get("targets", [{}])[0].get("expected_state_sha256")
                    if isinstance(supplied_plan, dict) else None
                )
                preview_target = (
                    raw_preview.get("action_plan", {}).get("targets", [{}])[0].get("expected_state_sha256")
                    if isinstance(raw_preview, dict) else None
                )
                print(
                    "Client Whitelist typed ActionPlan diagnostic: "
                    + json.dumps(
                        {
                            "preview_plan_sha256": raw_preview.get("plan_sha256") if isinstance(raw_preview, dict) else None,
                            "apply_supplied_plan_sha256": supplied_plan.get("plan_sha256") if isinstance(supplied_plan, dict) else None,
                            "preview_target_sha256": preview_target,
                            "apply_supplied_target_sha256": supplied_target,
                            "apply_fresh_target_sha256": apply_report.get("target_sha256") if apply_report else None,
                            "preview_template_plan_sha256": raw_preview.get("template_plan_sha256") if isinstance(raw_preview, dict) else None,
                            "apply_template_plan_sha256": apply_report.get("template_plan_sha256") if apply_report else None,
                            "preview_delivery_fingerprint": raw_preview.get("delivery_fingerprint") if isinstance(raw_preview, dict) else None,
                            "apply_delivery_fingerprint": apply_report.get("delivery_fingerprint") if apply_report else None,
                            "preview_scope_mode": raw_preview.get("scope_mode") if isinstance(raw_preview, dict) else None,
                            "apply_scope_mode": apply_report.get("scope_mode") if apply_report else None,
                            "preconditions": supplied_plan.get("preconditions") if isinstance(supplied_plan, dict) else None,
                            "preview_action_plan": raw_preview.get("action_plan") if isinstance(raw_preview, dict) else None,
                        },
                        sort_keys=True,
                    )
                )
            raise
        dispatch_results.append((args, copy.deepcopy(kwargs), copy.deepcopy(dispatch_result)))
        return dispatch_result

    with patch.object(
        module.whitelist_api,
        "preview_client_whitelist",
        side_effect=lambda *args, **kwargs: copy.deepcopy(template_plan),
    ) as renderer_preview, \
         patch.object(
             lifecycle,
             "enable_or_update",
             return_value={
                 "mode": "CLIENT_WHITELIST_UPDATED",
                 "status": "ACTIVE",
                 "panel_changed": True,
                 "template_apply": {"applied": True, "changed_templates": 3},
             },
         ) as lifecycle_apply, \
         patch.object(
             module.client_whitelist_actions_module,
             "dispatch",
             side_effect=recording_dispatch,
         ), \
         patch.object(
             module.client_whitelist_actions_module,
             "_observe_enable_inputs",
             side_effect=recording_observe_inputs,
         ), \
         patch.object(
             module.client_whitelist_actions_module,
             "_preview_enable",
             side_effect=recording_preview_enable,
         ):
        result = module.sync_active_client_whitelist(
            str(expanded_file),
            subscription_settings_state_file=str(subscription_state_file),
            client_whitelist_state_file=str(root / "client-whitelist-api.json"),
            host_inspector_state_file=str(root / "host-inspector-api.json"),
            selectors_file=str(root / "selectors.json"),
            sidecar_file=str(root / "managed-sidecar.json"),
            backup_dir=str(root / "backups"),
            lifecycle_state_file=str(lifecycle_state_file),
            subscription_api_call_fn=subscription_panel_transport,
            template_api_call_fn=subscription_panel_transport,
        )

    assert result["mode"] == "SYNCHRONIZED"
    assert result["changed_templates"] == 3
    assert result["panel_changed"] is True
    assert len(panel_calls) >= 2
    assert renderer_preview.call_count >= 3
    assert lifecycle_apply.call_count == 1
    assert len(dispatch_results) == 2

    preview_args, preview_kwargs, action_preview = dispatch_results[0]
    apply_args, apply_kwargs, action_apply = dispatch_results[1]
    assert preview_args == ("routing.clientwhitelist.enable", "preview")
    assert apply_args == ("routing.clientwhitelist.enable", "apply")
    assert action_preview["status"] == "READY"
    assert action_preview["template_plan_sha256"] == template_plan["plan_sha256"]
    assert action_preview["delivery_fingerprint"] == delivery_fingerprint
    assert action_preview["plan_sha256"] == action_preview["action_plan"]["plan_sha256"]
    assert apply_kwargs["action_plan"] == action_preview["action_plan"]
    assert apply_kwargs["expected_plan_sha256"] == action_preview["plan_sha256"]
    assert action_apply["action_result"]["status"] == "verified"
    assert action_apply["template_plan_sha256"] == action_preview["template_plan_sha256"]
    assert lifecycle_apply.call_args.kwargs["expected_plan_fingerprint"] == template_plan["plan_sha256"]
    assert lifecycle_apply.call_args.kwargs["expected_delivery_fingerprint"] == delivery_fingerprint
    assert lifecycle_apply.call_args.kwargs["expected_lifecycle_state_sha256"] == (
        action_preview["lifecycle_state_sha256"]
    )

# Absence of the dedicated Subscription Settings token remains fail-closed.
with tempfile.TemporaryDirectory() as temp:
    missing_token_state = Path(temp) / "missing-subscription-settings-api.json"
    with patch.object(lifecycle, "status", return_value={"status": "ACTIVE"}), \
         patch.object(module.client_whitelist_actions_module, "dispatch") as dispatch:
        try:
            module.sync_active_client_whitelist(
                "generated-list.txt",
                subscription_settings_state_file=missing_token_state,
                lifecycle_state_file=Path(temp) / "lifecycle.json",
            )
        except module.subscription_settings.SubscriptionSettingsError as exc:
            assert "dedicated Subscription Settings API token is not configured" in str(exc)
        else:
            raise AssertionError("active source synchronization must reject a missing dedicated token")
        dispatch.assert_not_called()

# Extended+ explicit all-format installation keeps its original five-format scope.
explicit_formats = list(module.whitelist_api.FORMATS)
explicit_plan = {
    "plan_sha256": "f" * 64,
    "changed_templates": len(explicit_formats),
    "total_templates": len(explicit_formats),
    "templates": [{"format": item} for item in explicit_formats],
}
with patch.object(lifecycle, "status", return_value={
    "status": "ACTIVE",
    "scope_mode": "ALL_FIVE_FORMATS_INSTALL_PROFILE",
    "formats": explicit_formats,
}), \
     patch.object(module.whitelist_api, "preview_client_whitelist", return_value=explicit_plan) as preview, \
     patch.object(module, "preview_active_client_protection") as response_rules_preview, \
     patch.object(lifecycle, "enable_or_update", return_value={
         "mode": "CLIENT_WHITELIST_UPDATED",
         "panel_changed": True,
         "template_apply": {"applied": True},
     }) as update:
    result = module.sync_active_client_whitelist(
        "generated-list.txt",
        lifecycle_state_file="lifecycle.json",
    )
    assert result["mode"] == "SYNCHRONIZED"
    preview.assert_called_once()
    response_rules_preview.assert_not_called()
    _, kwargs = update.call_args
    assert kwargs["formats_override"] == explicit_formats
    assert kwargs["scope_mode_override"] == "ALL_FIVE_FORMATS_INSTALL_PROFILE"
    assert kwargs["expected_plan_fingerprint"] == "f" * 64
    assert "expected_delivery_fingerprint" not in kwargs

# If a human-facing update is requested, cancellation prevents any write.
with patch.object(lifecycle, "status", return_value={"status": "ACTIVE"}), \
     patch.object(module, "preview_active_client_protection", return_value=ready_preview), \
     patch.object(lifecycle, "enable_or_update") as update:
    result = module.sync_active_client_whitelist(
        "generated-list.txt",
        confirm_fn=lambda _preview: False,
        lifecycle_state_file="lifecycle.json",
    )
    assert result["mode"] == "CANCELLED"
    assert result["panel_changed"] is False
    update.assert_not_called()

# A manual-review preview cannot be silently promoted by an automatic source refresh.
blocked_preview = copy.deepcopy(ready_preview)
blocked_preview["status"] = "MANUAL_REVIEW_REQUIRED"
blocked_preview["protection_scope"]["manual_review_reasons"] = ["unsupported response type"]
with patch.object(lifecycle, "status", return_value={"status": "ACTIVE"}), \
     patch.object(module, "preview_active_client_protection", return_value=blocked_preview), \
     patch.object(lifecycle, "enable_or_update") as update:
    try:
        module.sync_active_client_whitelist("generated-list.txt", lifecycle_state_file="lifecycle.json")
    except module.ClientProtectionError as exc:
        assert "blocked" in str(exc)
    else:
        raise AssertionError("manual-review-required protection was auto-synchronized")
    update.assert_not_called()



# Managed-state reconciliation strips only reserved Client Whitelist-owned rules.
import base64

xray_uuid = "11111111-1111-4111-8111-111111111111"
xray_record = {
    "format": "xray", "name": "Default", "uuid": xray_uuid,
    "template_type": "XRAY_JSON", "field": "templateJson",
}
xray_old_owned = {
    "type": "field", "domain": ["domain:old.example"],
    "outboundTag": "proxy",
    "ruleTag": "server-deployment:client-whitelist:v1:domains",
}
xray_current_owned = copy.deepcopy(xray_old_owned)
xray_current_owned["domain"] = ["domain:old.example", "domain:new.example"]
xray_user_rule = {"type": "field", "domain": ["domain:internal.example"], "outboundTag": "direct"}
xray_old_payload = {"templateJson": {"routing": {
    "domainStrategy": "IPOnDemand", "rules": [xray_old_owned, xray_user_rule]
}}}
xray_current_payload = {"templateJson": {"routing": {
    "domainStrategy": "IPOnDemand", "rules": [xray_current_owned, xray_user_rule]
}}}
empty_sidecar = {"schema_version": 1, "templates": {}}
old_view, _ = lifecycle._unmanaged_template_view(
    xray_record, xray_old_payload, empty_sidecar
)
current_view, _ = lifecycle._unmanaged_template_view(
    xray_record, xray_current_payload, empty_sidecar
)
assert old_view == current_view
xray_with_user_change = copy.deepcopy(xray_current_payload)
xray_with_user_change["templateJson"]["routing"]["rules"].append(
    {"type": "field", "domain": ["manual.example"], "outboundTag": "direct"}
)
changed_view, _ = lifecycle._unmanaged_template_view(
    xray_record, xray_with_user_change, empty_sidecar
)
assert changed_view != old_view

# Sing-box reconciliation uses its sidecar to identify exact owned rule instances.
singbox_uuid = "22222222-2222-4222-8222-222222222222"
singbox_record = {
    "format": "singbox", "name": "Default", "uuid": singbox_uuid,
    "template_type": "SINGBOX", "field": "templateJson",
}
singbox_old_owned = {"action": "route", "outbound": "proxy", "domain_suffix": ["old.example"]}
singbox_current_owned = {"action": "route", "outbound": "proxy", "domain_suffix": ["old.example", "new.example"]}
singbox_user_rule = {"action": "route", "outbound": "direct", "domain_suffix": ["internal.example"]}
singbox_old_sidecar = {"schema_version": 1, "templates": {singbox_uuid: [singbox_old_owned]}}
singbox_current_sidecar = {"schema_version": 1, "templates": {singbox_uuid: [singbox_current_owned]}}
singbox_old_payload = {"templateJson": {"route": {
    "rules": [singbox_old_owned, singbox_user_rule], "final": "direct"
}}}
singbox_current_payload = {"templateJson": {"route": {
    "rules": [singbox_current_owned, singbox_user_rule], "final": "direct"
}}}
old_view, _ = lifecycle._unmanaged_template_view(
    singbox_record, singbox_old_payload, singbox_old_sidecar
)
current_view, _ = lifecycle._unmanaged_template_view(
    singbox_record, singbox_current_payload, singbox_current_sidecar
)
assert old_view == current_view
try:
    lifecycle._unmanaged_template_view(
        singbox_record, singbox_current_payload, singbox_old_sidecar
    )
except lifecycle.ClientWhitelistLifecycleError as exc:
    assert "missing from its template" in str(exc)
else:
    raise AssertionError("Sing-box sidecar with missing owned rules must be rejected")

# YAML reconciliation removes only the Client Whitelist marker block, not RU-direct content.
def encoded_yaml(domain, ru_domain="ru.example", user_target="DIRECT", include_ru_block=True):
    raw = (
        'mode: rule\n'
        'proxy-groups:\n'
        '  - name: "→ Remnawave"\n'
        '    type: select\n'
        '    proxies: [DIRECT]\n'
        'rules:\n'
        '# rw-whitelist-start\n'
        f'  - DOMAIN-SUFFIX,{domain},→ Remnawave\n'
        '# rw-whitelist-end\n'
        + (
            '# rw-ru-direct-start\n'
            + f'  - DOMAIN-SUFFIX,{ru_domain},DIRECT\n'
            + '# rw-ru-direct-end\n'
            if include_ru_block else ''
        )
        + f'  - MATCH,{user_target}\n'
    )
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")

yaml_record = {
    "format": "mihomo", "name": "Default", "uuid": "33333333-3333-4333-8333-333333333333",
    "template_type": "MIHOMO", "field": "encodedTemplateYaml",
}
yaml_old = {"encodedTemplateYaml": encoded_yaml("old.example")}
yaml_current = {"encodedTemplateYaml": encoded_yaml("new.example")}
yaml_old_view, _ = lifecycle._unmanaged_template_view(yaml_record, yaml_old, empty_sidecar)
yaml_current_view, _ = lifecycle._unmanaged_template_view(yaml_record, yaml_current, empty_sidecar)
assert yaml_old_view == yaml_current_view
yaml_without_legacy_block = {"encodedTemplateYaml": encoded_yaml("current.example", include_ru_block=False)}
yaml_without_legacy_view, yaml_without_legacy_stats = lifecycle._unmanaged_template_view(yaml_record, yaml_without_legacy_block, empty_sidecar)
assert yaml_without_legacy_stats["managed_rules"] == 1
yaml_ru_marker_change = {"encodedTemplateYaml": encoded_yaml("new.example", "changed-ru.example")}
yaml_ru_view, _ = lifecycle._unmanaged_template_view(yaml_record, yaml_ru_marker_change, empty_sidecar)
assert yaml_ru_view == yaml_old_view
yaml_user_change = {"encodedTemplateYaml": encoded_yaml("new.example", "ru.example", "OtherGroup")}
yaml_changed_view, _ = lifecycle._unmanaged_template_view(yaml_record, yaml_user_change, empty_sidecar)
assert yaml_changed_view != yaml_old_view

# Full reconciliation is read-only against Panel and preserves the original disable baseline.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_path = root / "routing" / "client-whitelist-lifecycle.json"
    sidecar_path = root / "routing" / "client-whitelist-sidecar.json"
    state_path.parent.mkdir(mode=0o700)
    state_path.parent.chmod(0o700)

    lifecycle_document = {
        "schema_version": lifecycle.STATE_SCHEMA,
        "kind": lifecycle.STATE_KIND,
        "status": "ACTIVE",
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-07T00:00:00+00:00",
        "scope_mode": "ALL_FIVE_FORMATS_CONSERVATIVE",
        "formats": ["xray"],
        "templates": [{
            **xray_record,
            "original_payload": {"templateJson": {"routing": {"rules": [xray_user_rule]}}},
            "original_sha256": api._sha256({"templateJson": {"routing": {"rules": [xray_user_rule]}}}),
            "managed_payload": xray_old_payload,
            "managed_sha256": api._sha256(xray_old_payload),
        }],
        "artifact_sha256": "a" * 64,
        "delivery_fingerprint": "b" * 64,
        "plan_sha256": "c" * 64,
        "baseline_sidecar": empty_sidecar,
        "baseline_sidecar_existed": False,
        "managed_sidecar": empty_sidecar,
        "managed_sidecar_existed": False,
    }
    lifecycle._write_state(state_path, lifecycle_document)

    with patch.object(
        lifecycle.whitelist_api, "_load_panel_credentials",
        return_value={"token": "hidden"},
    ), patch.object(
        lifecycle, "_read_payload", return_value=xray_with_user_change
    ):
        conflict_preview = lifecycle.preview_managed_state_reconcile(
            sidecar_file=sidecar_path, state_file=state_path
        )
        assert conflict_preview["status"] == "CONFLICT"
        assert any("non-Whitelist" in item for item in conflict_preview["conflicts"])

    with patch.object(
        lifecycle.whitelist_api, "_load_panel_credentials",
        return_value={"token": "hidden"},
    ), patch.object(
        lifecycle, "_read_payload", return_value=xray_current_payload
    ):
        preview = lifecycle.preview_managed_state_reconcile(
            sidecar_file=sidecar_path, state_file=state_path
        )
        assert preview["status"] == "READY"
        assert preview["can_reconcile"] is True
        result = lifecycle.reconcile_managed_state(
            confirmed=True,
            expected_state_sha256=preview["state_sha256"],
            expected_reconcile_sha256=preview["reconcile_sha256"],
            sidecar_file=sidecar_path,
            state_file=state_path,
            backup_dir=root / "backups",
        )

    assert result["mode"] == "CLIENT_WHITELIST_LIFECYCLE_RECONCILED"
    assert result["panel_changed"] is False
    assert Path(result["backup"]).is_file()
    reconciled_state = lifecycle._load_state(state_path)
    assert reconciled_state["status"] == "ACTIVE"
    assert reconciled_state["templates"][0]["managed_payload"] == xray_current_payload
    assert reconciled_state["templates"][0]["original_payload"] == lifecycle_document["templates"][0]["original_payload"]
    assert reconciled_state["baseline_sidecar"] == empty_sidecar
    assert reconciled_state["baseline_sidecar_existed"] is False
    assert reconciled_state["last_reconciliation"]["backup"] == result["backup"]

_saved_language = module.os.environ.get("SD_LANGUAGE")
try:
    module.os.environ["SD_LANGUAGE"] = "ru"
    assert module._operator_text("Status", "Состояние") == "Состояние"
    module.os.environ["SD_LANGUAGE"] = "en"
    assert module._operator_text("Status", "Состояние") == "Status"
finally:
    if _saved_language is None:
        module.os.environ.pop("SD_LANGUAGE", None)
    else:
        module.os.environ["SD_LANGUAGE"] = _saved_language

# The direct helper CLI must describe itself in the selected operator language.
for locale, expected, forbidden in (
    ("ru", "Управление жизненным циклом Client Whitelist", "Manage Client Whitelist lifecycle"),
    ("ru_RU", "Управление жизненным циклом Client Whitelist", "Manage Client Whitelist lifecycle"),
    ("en", "Manage Client Whitelist lifecycle", "Управление жизненным циклом"),
):
    env = module.os.environ.copy()
    env["SD_LANGUAGE"] = locale
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "client_protection.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

module.os.environ["SD_LANGUAGE"] = "ru_RU"
assert module._operator_text("Status", "Состояние") == "Состояние"

print("Response Rules-aware Client Whitelist scope, concurrency and lifecycle state tests passed.")
