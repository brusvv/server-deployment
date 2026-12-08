#!/usr/bin/env python3
"""Tests for Response Rules-aware selective Client Whitelist protection."""
from __future__ import annotations

import copy
import importlib.util
import json
import stat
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

# Active protection is synchronized through the lifecycle manager, using both
# fingerprints from a fresh read-only plan; no redundant confirmation callback
# is needed for an explicitly authorized source refresh.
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
with patch.object(lifecycle, "status", return_value={"status": "ACTIVE"}), \
     patch.object(module, "preview_active_client_protection", return_value=ready_preview), \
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
    assert result["changed_templates"] == 2
    assert result["panel_changed"] is True
    args, kwargs = update.call_args
    assert args == ("generated-list.txt",)
    assert kwargs["confirmed"] is True
    assert kwargs["expected_delivery_fingerprint"] == "d" * 64
    assert kwargs["expected_plan_fingerprint"] == "e" * 64
    assert kwargs["state_file"] == "lifecycle.json"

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


print("Response Rules-aware Client Whitelist scope, concurrency and lifecycle state tests passed.")
