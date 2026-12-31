#!/usr/bin/env python3
"""Explicit, recoverable Xray Subscription Template -> Host binding workflow.

The Panel has no multi-resource transaction/CAS. This workflow therefore
captures a private before-image, checks both resources immediately before
writing, verifies each PATCH by read-back, and compensates only while the
live field still equals this operation's exact after-image.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
import uuid as uuidlib
import json

from routing.whitelist import api as whitelist_api
import remnawave_api

TEMPLATE_PATH = "/api/subscription-templates"
HOSTS_PATH = "/api/hosts"
BACKUP_KIND = "server-deployment-xray-host-binding"


def _uuid(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise whitelist_api.WhitelistAPIError(f"{label} is missing or is not a UUID")
    try:
        normalized = str(uuidlib.UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise whitelist_api.WhitelistAPIError(f"{label} is invalid") from exc
    if normalized != value.lower():
        raise whitelist_api.WhitelistAPIError(f"{label} is not canonical")
    return normalized


def _get_host(panel: dict[str, Any], host_uuid: str, *, api_call_fn=None) -> dict[str, Any]:
    hosts = whitelist_api._api_call(panel, "GET", HOSTS_PATH, api_call_fn=api_call_fn)
    if not isinstance(hosts, list):
        raise whitelist_api.WhitelistAPIError("Panel API response is incompatible; expected GET /api/hosts list")
    matches = [item for item in hosts if isinstance(item, dict) and item.get("uuid") == host_uuid]
    if len(matches) != 1:
        raise whitelist_api.WhitelistAPIError(
            f"Host {host_uuid} is missing or duplicated in the Panel Host inventory"
        )
    return matches[0]


def build_plan(
    config_profile_uuid: str,
    *,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    selectors_file: str | Path = whitelist_api.DEFAULT_SELECTORS_FILE,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Discover exactly one eligible Host by its selected server Config Profile."""
    profile_uuid = _uuid(config_profile_uuid, "selected Config Profile UUID")
    template_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="subscription-templates", api_call_fn=api_call_fn
    )
    selectors = whitelist_api.load_template_selectors(selectors_file)
    discovered = whitelist_api.discover_templates(
        template_panel, selectors=selectors, formats=("xray",), api_call_fn=api_call_fn
    )
    target = discovered["xray"]
    template = whitelist_api._get_template(template_panel, target, api_call_fn=api_call_fn)
    template_json = template.get("templateJson")
    if not isinstance(template_json, dict):
        raise whitelist_api.WhitelistAPIError("selected Xray Subscription Template has no object templateJson")
    outbounds = template_json.get("outbounds")
    if not isinstance(outbounds, list):
        raise whitelist_api.WhitelistAPIError("selected Xray Subscription Template has no outbounds array")
    directives = template_json.get("remnawave")
    if directives is not None and not isinstance(directives, dict):
        raise whitelist_api.WhitelistAPIError("Xray template root remnawave directive must be an object")
    directives = directives if isinstance(directives, dict) else {}
    add_virtual_host = directives.get("addVirtualHostAsOutbound") is True
    inject_hosts = directives.get("injectHosts", [])
    if not isinstance(inject_hosts, list):
        raise whitelist_api.WhitelistAPIError("Xray remnawave.injectHosts must be an array when present")
    effective_proxy_tag = whitelist_api.load_xray_proxy_tag(selectors_file) or "proxy"
    injected_proxy_tag = any(
        isinstance(group, dict) and group.get("tagPrefix") == effective_proxy_tag
        for group in inject_hosts
    )
    static_proxy = any(
        isinstance(item, dict) and item.get("tag") == effective_proxy_tag
        for item in outbounds
    )
    if static_proxy and injected_proxy_tag:
        raise whitelist_api.WhitelistAPIError(
            f"Xray template has multiple sources for proxy tag {effective_proxy_tag!r}; "
            "refusing to create duplicate generated outbound tags"
        )
    if static_proxy and not injected_proxy_tag:
        if effective_proxy_tag == "proxy" and add_virtual_host:
            raise whitelist_api.WhitelistAPIError(
                "Xray template has both a static 'proxy' outbound and addVirtualHostAsOutbound; "
                "refusing duplicate proxy tags"
            )
        return {
            "status": "NOT_REQUIRED",
            "config_profile_uuid": profile_uuid,
            "template": {"uuid": target.uuid, "name": target.name},
            "host": None,
            "changed": False,
            "plan_sha256": whitelist_api._sha256({
                "status": "NOT_REQUIRED", "profile": profile_uuid,
                "template_uuid": target.uuid,
                "static_proxy_tag": effective_proxy_tag,
                "template_sha256": whitelist_api._sha256(template_json),
            }),
            "panel_changed": False,
        }
    if effective_proxy_tag != "proxy":
        raise whitelist_api.WhitelistAPIError(
            f"Remnawave addVirtualHostAsOutbound creates the fixed 'proxy' tag, "
            f"but the selected Client Whitelist proxy tag is {effective_proxy_tag!r}; "
            "configure a matching static outbound or restore the default proxy tag"
        )
    # Remnawave supports addVirtualHostAsOutbound together with injectHosts,
    # including tagPrefix="proxy": the virtual Host receives "proxy" and the
    # injected group is ordered after it by the Panel.
    after_template_json = deepcopy(template_json)
    after_directives = deepcopy(directives)
    after_directives["addVirtualHostAsOutbound"] = True
    after_template_json["remnawave"] = after_directives

    host_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="client-host-manager", api_call_fn=api_call_fn
    )
    hosts = whitelist_api._api_call(host_panel, "GET", HOSTS_PATH, api_call_fn=api_call_fn)
    if not isinstance(hosts, list):
        raise whitelist_api.WhitelistAPIError("Panel API response is incompatible; expected GET /api/hosts list")
    candidates: list[dict[str, Any]] = []
    for index, host in enumerate(hosts):
        if not isinstance(host, dict):
            raise whitelist_api.WhitelistAPIError(f"Panel hosts[{index}] is not an object")
        inbound = host.get("inbound")
        if isinstance(inbound, dict) and inbound.get("configProfileUuid") == profile_uuid:
            candidates.append(host)
    if len(candidates) != 1:
        raise whitelist_api.WhitelistAPIError(
            f"expected exactly one Host for Config Profile {profile_uuid}; found {len(candidates)}"
        )
    host = candidates[0]
    host_uuid = _uuid(host.get("uuid"), "matching Host UUID")
    if host.get("isDisabled") is not False:
        raise whitelist_api.WhitelistAPIError("matching Host is disabled or its enabled state is unknown")
    if host.get("isHidden") is not False:
        raise whitelist_api.WhitelistAPIError("matching Host is hidden or its visibility state is unknown")
    inbound = host.get("inbound")
    if not isinstance(inbound, dict):
        raise whitelist_api.WhitelistAPIError("matching Host has no inbound binding")
    _uuid(inbound.get("configProfileUuid"), "Host inbound Config Profile UUID")
    _uuid(inbound.get("configProfileInboundUuid"), "Host inbound UUID")
    exclusions = host.get("excludeFromSubscriptionTypes")
    if not isinstance(exclusions, list) or any(not isinstance(item, str) or not item for item in exclusions):
        raise whitelist_api.WhitelistAPIError("Host subscription exclusions are missing or malformed")
    if "XRAY_JSON" in exclusions:
        raise whitelist_api.WhitelistAPIError("matching Host is excluded from XRAY_JSON subscriptions")
    if "xrayJsonTemplateUuid" not in host:
        raise whitelist_api.WhitelistAPIError("Host response omits xrayJsonTemplateUuid; refusing an unknown before-image")
    current_template_uuid = host.get("xrayJsonTemplateUuid")
    if current_template_uuid is not None:
        current_template_uuid = _uuid(current_template_uuid, "Host current Xray template UUID")

    before_payload = {"templateJson": deepcopy(template_json)}
    after_payload = {"templateJson": after_template_json}
    plan_core = {
        "config_profile_uuid": profile_uuid,
        "template": {"uuid": target.uuid, "name": target.name},
        "host": {
            "uuid": host_uuid,
            "remark": host.get("remark") if isinstance(host.get("remark"), str) else None,
            "current_template_uuid": current_template_uuid,
            "target_template_uuid": target.uuid,
        },
        "template_before_sha256": whitelist_api._sha256(before_payload),
        "template_after_sha256": whitelist_api._sha256(after_payload),
        "host_before_sha256": whitelist_api._sha256({"xrayJsonTemplateUuid": current_template_uuid}),
        "host_snapshot_sha256": whitelist_api._sha256(host),
        "host_after_sha256": whitelist_api._sha256({"xrayJsonTemplateUuid": target.uuid}),
    }
    plan_sha256 = whitelist_api._sha256(plan_core)
    return {
        **plan_core,
        "plan_sha256": plan_sha256,
        "template_before": before_payload,
        "template_after": after_payload,
        "host_before": {"xrayJsonTemplateUuid": current_template_uuid},
        "host_before_object": deepcopy(host),
        "host_after": {"xrayJsonTemplateUuid": target.uuid},
        "changed": (
            before_payload != after_payload or current_template_uuid != target.uuid
        ),
        "panel_changed": False,
    }


def preview(config_profile_uuid: str, **kwargs: Any) -> dict[str, Any]:
    plan = build_plan(config_profile_uuid, **kwargs)
    return {
        "mode": "READ_ONLY_XRAY_HOST_BINDING_PREVIEW",
        "status": plan.get("status", "READY"),
        "config_profile_uuid": plan["config_profile_uuid"],
        "template": plan["template"],
        "host": plan.get("host"),
        "template_before_sha256": plan.get("template_before_sha256"),
        "template_after_sha256": plan.get("template_after_sha256"),
        "host_before_sha256": plan.get("host_before_sha256"),
        "host_snapshot_sha256": plan.get("host_snapshot_sha256"),
        "host_after_sha256": plan.get("host_after_sha256"),
        "changed": plan["changed"],
        "plan_sha256": plan["plan_sha256"],
        "user_squad_access": "NOT_VERIFIED",
        "generated_subscription_runtime": "NOT_RUN",
        "panel_changed": False,
    }


def _compensate(
    template_panel: dict[str, Any],
    host_panel: dict[str, Any],
    plan: dict[str, Any],
    *,
    api_call_fn: Callable | None,
    template_attempted: bool,
    host_attempted: bool,
) -> list[str]:
    errors: list[str] = []
    host_uuid = plan["host"]["uuid"]
    template_uuid = plan["template"]["uuid"]
    if host_attempted:
        try:
            current_host = _get_host(host_panel, host_uuid, api_call_fn=api_call_fn)
            current_value = current_host.get("xrayJsonTemplateUuid")
            before = plan["host_before"]["xrayJsonTemplateUuid"]
            after = plan["host_after"]["xrayJsonTemplateUuid"]
            if current_value == after:
                whitelist_api._api_call(
                    host_panel, "PATCH", HOSTS_PATH,
                    {"uuid": host_uuid, "xrayJsonTemplateUuid": before},
                    api_call_fn=api_call_fn,
                )
                restored = _get_host(host_panel, host_uuid, api_call_fn=api_call_fn)
                if restored.get("xrayJsonTemplateUuid") != before:
                    raise whitelist_api.WhitelistAPIError("Host rollback read-back mismatch")
            elif current_value != before:
                errors.append("Host changed concurrently; content-CAS refused rollback")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Host compensation failed: {type(exc).__name__}: {exc}")
    if template_attempted:
        try:
            target = whitelist_api.DiscoveredTemplate(
                format="xray", uuid=template_uuid,
                name=plan["template"]["name"], template_type="XRAY_JSON",
            )
            current_template = whitelist_api._get_template(
                template_panel, target, api_call_fn=api_call_fn
            )
            current_value = {"templateJson": current_template.get("templateJson")}
            before, after = plan["template_before"], plan["template_after"]
            if current_value == after:
                whitelist_api._api_call(
                    template_panel, "PATCH", TEMPLATE_PATH,
                    {"uuid": template_uuid, **before},
                    api_call_fn=api_call_fn,
                )
                restored = whitelist_api._get_template(
                    template_panel, target, api_call_fn=api_call_fn
                )
                if restored.get("templateJson") != before["templateJson"]:
                    raise whitelist_api.WhitelistAPIError("Xray template rollback read-back mismatch")
            elif current_value != before:
                errors.append("Xray template changed concurrently; content-CAS refused rollback")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Xray template compensation failed: {type(exc).__name__}: {exc}")
    return errors


def apply(
    config_profile_uuid: str,
    *,
    confirmed: bool = False,
    expected_plan_sha256: str | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    selectors_file: str | Path = whitelist_api.DEFAULT_SELECTORS_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
    result_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise whitelist_api.WhitelistApplyCancelled(
            "Xray Host binding requires explicit APPLY confirmation"
        )
    plan = build_plan(
        config_profile_uuid, state_file=state_file,
        selectors_file=selectors_file, api_call_fn=api_call_fn,
    )
    if expected_plan_sha256 is not None and expected_plan_sha256 != plan["plan_sha256"]:
        raise whitelist_api.WhitelistAPIError(
            "Xray Host binding plan changed after preview; no Panel writes were attempted"
        )
    if plan.get("status") == "NOT_REQUIRED" or not plan["changed"]:
        return {
            "mode": "XRAY_HOST_BINDING_NOT_REQUIRED" if plan.get("status") == "NOT_REQUIRED" else "XRAY_HOST_BINDING_ALREADY_CURRENT",
            "applied": False,
            "plan_sha256": plan["plan_sha256"],
            "panel_changed": False,
        }

    template_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="subscription-templates", api_call_fn=api_call_fn
    )
    host_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="client-host-manager", api_call_fn=api_call_fn
    )
    backup_doc = {
        "schema_version": 1,
        "kind": BACKUP_KIND,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "plan_sha256": plan["plan_sha256"],
        "config_profile_uuid": plan["config_profile_uuid"],
        "template": {
            **plan["template"],
            "before": plan["template_before"],
            "after": plan["template_after"],
            "before_sha256": plan["template_before_sha256"],
            "after_sha256": plan["template_after_sha256"],
        },
        "host": {
            **plan["host"],
            "before": plan["host_before"],
            "before_object": plan["host_before_object"],
            "snapshot_sha256": plan["host_snapshot_sha256"],
            "after": plan["host_after"],
            "before_sha256": plan["host_before_sha256"],
            "after_sha256": plan["host_after_sha256"],
        },
    }
    backup_path = whitelist_api._write_unique_backup(backup_dir, backup_doc, prefix="xray-host-binding")
    whitelist_api._require_private_file(backup_path, "Xray Host binding recovery backup")
    try:
        persisted_backup = json.loads(backup_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise whitelist_api.WhitelistAPIError(
            f"Xray Host binding recovery backup could not be read back: {exc}"
        ) from exc
    if persisted_backup != backup_doc:
        raise whitelist_api.WhitelistAPIError(
            "Xray Host binding recovery backup read-back differs from the exact before-image"
        )
    # Persist the backup reference to the caller before the first Panel PATCH.
    if result_callback is not None:
        result_callback(str(backup_path))

    template_attempted = False
    host_attempted = False
    try:
        target = whitelist_api.DiscoveredTemplate(
            format="xray", uuid=plan["template"]["uuid"],
            name=plan["template"]["name"], template_type="XRAY_JSON",
        )
        current_template = whitelist_api._get_template(
            template_panel, target, api_call_fn=api_call_fn
        )
        if {"templateJson": current_template.get("templateJson")} != plan["template_before"]:
            raise whitelist_api.WhitelistAPIError("Xray template changed after preview; refusing stale PATCH")
        current_host = _get_host(host_panel, plan["host"]["uuid"], api_call_fn=api_call_fn)
        if {"xrayJsonTemplateUuid": current_host.get("xrayJsonTemplateUuid")} != plan["host_before"]:
            raise whitelist_api.WhitelistAPIError("Host changed after preview; refusing stale PATCH")

        latest_template = whitelist_api._get_template(
            template_panel, target, api_call_fn=api_call_fn
        )
        if {"templateJson": latest_template.get("templateJson")} != plan["template_before"]:
            raise whitelist_api.WhitelistAPIError(
                "Xray template changed immediately before PATCH; refusing stale write"
            )
        template_attempted = True
        whitelist_api._api_call(
            template_panel, "PATCH", TEMPLATE_PATH,
            {"uuid": plan["template"]["uuid"], **plan["template_after"]},
            api_call_fn=api_call_fn,
        )
        template_readback = whitelist_api._get_template(
            template_panel, target, api_call_fn=api_call_fn
        )
        if template_readback.get("templateJson") != plan["template_after"]["templateJson"]:
            raise whitelist_api.WhitelistAPIError("Xray Subscription Template read-back mismatch")

        latest_host = _get_host(host_panel, plan["host"]["uuid"], api_call_fn=api_call_fn)
        if latest_host.get("xrayJsonTemplateUuid") != plan["host_before"]["xrayJsonTemplateUuid"]:
            raise whitelist_api.WhitelistAPIError(
                "Host changed immediately before PATCH; refusing stale write"
            )
        host_attempted = True
        whitelist_api._api_call(
            host_panel, "PATCH", HOSTS_PATH,
            {"uuid": plan["host"]["uuid"], **plan["host_after"]},
            api_call_fn=api_call_fn,
        )
        host_readback = _get_host(host_panel, plan["host"]["uuid"], api_call_fn=api_call_fn)
        if host_readback.get("xrayJsonTemplateUuid") != plan["template"]["uuid"]:
            raise whitelist_api.WhitelistAPIError("Host Xray template binding read-back mismatch")
    except Exception as exc:  # noqa: BLE001
        compensation_errors = _compensate(
            template_panel, host_panel, plan, api_call_fn=api_call_fn,
            template_attempted=template_attempted, host_attempted=host_attempted,
        )
        suffix = (
            "; compensation incomplete: " + "; ".join(compensation_errors)
            if compensation_errors else "; before-images restored or unchanged"
        )
        failure = whitelist_api.WhitelistAPIError(
            f"Xray Host binding failed; recovery backup retained at {backup_path}: "
            f"{type(exc).__name__}: {exc}{suffix}"
        )
        failure.backup_path = str(backup_path)
        failure.effect_state = (
            "UNKNOWN" if compensation_errors
            else ("ROLLED_BACK" if template_attempted or host_attempted else "NO_CHANGE")
        )
        raise failure from exc

    return {
        "mode": "XRAY_HOST_BINDING_APPLIED",
        "applied": True,
        "plan_sha256": plan["plan_sha256"],
        "backup": str(backup_path),
        "template_uuid": plan["template"]["uuid"],
        "host_uuid": plan["host"]["uuid"],
        "read_back_verified": True,
        "user_squad_access": "NOT_VERIFIED",
        "generated_subscription_runtime": "NOT_RUN",
        "panel_changed": True,
    }


def _load_recovery_backup(backup_path: str | Path) -> dict[str, Any]:
    target = Path(backup_path)
    whitelist_api._require_private_file(target, "Xray Host binding recovery backup")
    try:
        document = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise whitelist_api.WhitelistAPIError(
            f"Xray Host binding recovery backup is unreadable: {exc}"
        ) from exc
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 1
        or document.get("kind") != BACKUP_KIND
        or not isinstance(document.get("plan_sha256"), str)
    ):
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup schema is invalid")
    template = document.get("template")
    host = document.get("host")
    if not isinstance(template, dict) or not isinstance(host, dict):
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup resources are malformed")
    template_uuid = _uuid(template.get("uuid"), "backup Xray template UUID")
    host_uuid = _uuid(host.get("uuid"), "backup Host UUID")
    profile_uuid = _uuid(document.get("config_profile_uuid"), "backup Config Profile UUID")
    if not isinstance(template.get("name"), str) or not template["name"].strip():
        raise whitelist_api.WhitelistAPIError("backup Xray template name is missing")
    before_template = template.get("before")
    after_template = template.get("after")
    before_host = host.get("before")
    after_host = host.get("after")
    before_host_object = host.get("before_object")
    if (
        not isinstance(before_template, dict)
        or not isinstance(after_template, dict)
        or not isinstance(before_template.get("templateJson"), dict)
        or not isinstance(after_template.get("templateJson"), dict)
        or not isinstance(before_host, dict)
        or set(before_host) != {"xrayJsonTemplateUuid"}
        or not isinstance(after_host, dict)
        or set(after_host) != {"xrayJsonTemplateUuid"}
        or not isinstance(before_host_object, dict)
        or before_host_object.get("uuid") != host_uuid
        or before_host_object.get("xrayJsonTemplateUuid") != before_host["xrayJsonTemplateUuid"]
        or host.get("snapshot_sha256") != whitelist_api._sha256(before_host_object)
    ):
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup before/after images are malformed")
    before_host_uuid = before_host["xrayJsonTemplateUuid"]
    if before_host_uuid is not None:
        _uuid(before_host_uuid, "backup Host before-image template UUID")
    if after_host["xrayJsonTemplateUuid"] != template_uuid:
        raise whitelist_api.WhitelistAPIError("backup Host after-image does not target its saved Xray template")
    saved_inbound = before_host_object.get("inbound")
    if (
        not isinstance(saved_inbound, dict)
        or saved_inbound.get("configProfileUuid") != profile_uuid
        or before_host_object.get("isDisabled") is not False
        or before_host_object.get("isHidden") is not False
        or not isinstance(before_host_object.get("excludeFromSubscriptionTypes"), list)
        or "XRAY_JSON" in before_host_object.get("excludeFromSubscriptionTypes", [])
    ):
        raise whitelist_api.WhitelistAPIError("backup Host before-image no longer satisfies the binding eligibility contract")
    _uuid(saved_inbound.get("configProfileInboundUuid"), "backup Host inbound UUID")
    after_directives = after_template["templateJson"].get("remnawave")
    if not isinstance(after_directives, dict) or after_directives.get("addVirtualHostAsOutbound") is not True:
        raise whitelist_api.WhitelistAPIError("backup Xray template after-image lacks addVirtualHostAsOutbound")
    if (
        template.get("before_sha256") != whitelist_api._sha256(before_template)
        or template.get("after_sha256") != whitelist_api._sha256(after_template)
        or host.get("before_sha256") != whitelist_api._sha256(before_host)
        or host.get("after_sha256") != whitelist_api._sha256(after_host)
    ):
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup image digest mismatch")
    plan_core = {
        "config_profile_uuid": profile_uuid,
        "template": {"uuid": template_uuid, "name": template["name"]},
        "host": {
            "uuid": host_uuid,
            "remark": host.get("remark"),
            "current_template_uuid": host.get("current_template_uuid"),
            "target_template_uuid": host.get("target_template_uuid"),
        },
        "template_before_sha256": template["before_sha256"],
        "template_after_sha256": template["after_sha256"],
        "host_before_sha256": host["before_sha256"],
        "host_snapshot_sha256": host["snapshot_sha256"],
        "host_after_sha256": host["after_sha256"],
    }
    if whitelist_api._sha256(plan_core) != document["plan_sha256"]:
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup plan fingerprint mismatch")
    if (
        not isinstance(document["plan_sha256"], str)
        or len(document["plan_sha256"]) != 64
        or any(char not in "0123456789abcdef" for char in document["plan_sha256"])
    ):
        raise whitelist_api.WhitelistAPIError("Xray Host binding recovery backup plan digest is malformed")
    return document


def rollback(
    backup_path: str | Path,
    *,
    confirmed: bool = False,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Idempotently restore the saved before-images using field-level content-CAS."""
    if confirmed is not True:
        raise whitelist_api.WhitelistApplyCancelled(
            "Xray Host binding rollback requires explicit ROLLBACK confirmation"
        )
    document = _load_recovery_backup(backup_path)
    template_record = document["template"]
    host_record = document["host"]
    template_uuid = template_record["uuid"]
    host_uuid = host_record["uuid"]
    template_before = template_record["before"]
    template_after = template_record["after"]
    host_before = host_record["before"]["xrayJsonTemplateUuid"]
    host_after = host_record["after"]["xrayJsonTemplateUuid"]
    target = whitelist_api.DiscoveredTemplate(
        format="xray", uuid=template_uuid,
        name=template_record["name"], template_type="XRAY_JSON",
    )
    template_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="subscription-templates", api_call_fn=api_call_fn
    )
    host_panel = whitelist_api._load_panel_credentials(
        state_file, consumer="client-host-manager", api_call_fn=api_call_fn
    )

    current_template = whitelist_api._get_template(
        template_panel, target, api_call_fn=api_call_fn
    )
    current_template_payload = {"templateJson": current_template.get("templateJson")}
    current_host = _get_host(host_panel, host_uuid, api_call_fn=api_call_fn)
    current_host_value = current_host.get("xrayJsonTemplateUuid")
    if current_template_payload not in (template_before, template_after):
        raise whitelist_api.WhitelistAPIError(
            "Xray template no longer matches either saved before-image or operation after-image; "
            "refusing rollback to preserve concurrent operator changes"
        )
    if current_host_value not in (host_before, host_after):
        raise whitelist_api.WhitelistAPIError(
            "Host no longer matches either saved before-image or operation after-image; "
            "refusing rollback to preserve concurrent operator changes"
        )
    if current_template_payload == template_before and current_host_value == host_before:
        return {
            "mode": "XRAY_HOST_BINDING_ALREADY_ROLLED_BACK",
            "rolled_back": False,
            "backup": str(backup_path),
            "panel_changed": False,
        }

    try:
        if current_host_value == host_after:
            latest_host = _get_host(host_panel, host_uuid, api_call_fn=api_call_fn)
            if latest_host.get("xrayJsonTemplateUuid") != host_after:
                raise whitelist_api.WhitelistAPIError(
                    "Host changed after rollback preflight; refusing stale restore"
                )
            whitelist_api._api_call(
                host_panel, "PATCH", HOSTS_PATH,
                {"uuid": host_uuid, "xrayJsonTemplateUuid": host_before},
                api_call_fn=api_call_fn,
            )
            restored_host = _get_host(host_panel, host_uuid, api_call_fn=api_call_fn)
            if restored_host.get("xrayJsonTemplateUuid") != host_before:
                raise whitelist_api.WhitelistAPIError("Host rollback read-back mismatch")

        latest_template = whitelist_api._get_template(
            template_panel, target, api_call_fn=api_call_fn
        )
        latest_template_payload = {"templateJson": latest_template.get("templateJson")}
        if latest_template_payload == template_after:
            whitelist_api._api_call(
                template_panel, "PATCH", TEMPLATE_PATH,
                {"uuid": template_uuid, **template_before},
                api_call_fn=api_call_fn,
            )
            restored_template = whitelist_api._get_template(
                template_panel, target, api_call_fn=api_call_fn
            )
            if {"templateJson": restored_template.get("templateJson")} != template_before:
                raise whitelist_api.WhitelistAPIError("Xray template rollback read-back mismatch")
        elif latest_template_payload != template_before:
            raise whitelist_api.WhitelistAPIError(
                "Xray template changed after rollback preflight; refusing stale restore"
            )
    except Exception as exc:  # noqa: BLE001
        raise whitelist_api.WhitelistAPIError(
            f"Xray Host binding rollback is incomplete; retain backup {backup_path} and retry after inspection: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    return {
        "mode": "XRAY_HOST_BINDING_ROLLED_BACK",
        "rolled_back": True,
        "backup": str(backup_path),
        "template_uuid": template_uuid,
        "host_uuid": host_uuid,
        "read_back_verified": True,
        "panel_changed": True,
    }
