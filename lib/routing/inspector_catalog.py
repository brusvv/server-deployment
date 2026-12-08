#!/usr/bin/env python3
"""Read-only Remnawave catalog for Domain Route Inspector selections."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import uuid as uuidlib
import urllib.parse

import remnawave_api

DEFAULT_STATE_FILE = remnawave_api.DEFAULT_ROUTE_INSPECTOR_STATE_FILE
NODES_PATH = "/api/nodes"
PROFILES_PATH = "/api/config-profiles"
USERS_PATH = "/api/users"
PROFILE_DETAIL_PATH = "/api/config-profiles/{uuid}"
PROFILE_COMPUTED_CONFIG_PATH = "/api/config-profiles/{uuid}/computed-config"


class InspectorCatalogError(RuntimeError):
    """The Panel catalog is unavailable or incompatible."""


def _items(payload: Any, keys: tuple[str, ...], label: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        raw = payload
    elif isinstance(payload, dict):
        raw = next((payload[key] for key in keys if isinstance(payload.get(key), list)), None)
    else:
        raw = None
    if not isinstance(raw, list) or any(not isinstance(item, dict) for item in raw):
        raise InspectorCatalogError(f"Remnawave returned an incompatible {label} list")
    return raw


def _safe_profile(profile: dict[str, Any]) -> dict[str, Any]:
    uuid, name = profile.get("uuid"), profile.get("name")
    if not isinstance(uuid, str) or not uuid or not isinstance(name, str) or not name:
        raise InspectorCatalogError("A Config Profile is missing its UUID or name")
    return {"uuid": uuid, "name": name}


def _safe_inbound(inbound: dict[str, Any]) -> dict[str, Any]:
    tag = inbound.get("tag")
    if not isinstance(tag, str) or not tag.strip():
        raise InspectorCatalogError("An active inbound is missing its tag")
    return {
        "uuid": inbound.get("uuid") if isinstance(inbound.get("uuid"), str) else None,
        "tag": tag,
        "type": str(inbound.get("type") or "unknown"),
        "network": str(inbound.get("network") or ""),
        "security": str(inbound.get("security") or ""),
    }


def _safe_user(user: dict[str, Any]) -> dict[str, Any] | None:
    username = user.get("username")
    if not isinstance(username, str) or not username.strip():
        return None
    status = str(user.get("status") or "").upper()
    return {"username": username, "email": str(user.get("email") or ""), "status": status}


def load_panel_catalog(*, state_file: str | Path = DEFAULT_STATE_FILE, api_call_fn=None, managed_config_fn=None) -> dict[str, Any]:
    """Fetch Nodes, Config Profiles and users with a dedicated read-only token."""
    managed_config = managed_config_fn or remnawave_api.get_managed_config
    api_call = api_call_fn or remnawave_api.api_call
    try:
        panel = managed_config(state_file, consumers=("route-inspector",))
    except Exception as exc:
        raise InspectorCatalogError(f"Route Inspector API credentials are unavailable: {exc}") from None
    if not isinstance(panel, dict) or not panel.get("token"):
        raise InspectorCatalogError(
            "Route Inspector API token is not configured. In Manage server choose "
            "'Configure read-only Route Inspector API token' first."
        )
    try:
        nodes_payload = api_call(panel, "GET", NODES_PATH)
        profiles_payload = api_call(panel, "GET", PROFILES_PATH)
    except Exception as exc:
        raise InspectorCatalogError(f"Could not load required Remnawave selection data: {exc}") from None
    try:
        users_payload = api_call(panel, "GET", USERS_PATH)
    except Exception:
        users_payload = None  # Optional user context.

    nodes_raw = _items(nodes_payload, ("nodes",), "Node")
    if not isinstance(profiles_payload, dict) or not isinstance(profiles_payload.get("configProfiles"), list):
        raise InspectorCatalogError("Remnawave returned an incompatible Config Profile list")
    try:
        users_raw = _items(users_payload, ("users",), "user")
    except InspectorCatalogError:
        users_raw = []
    profiles = {}
    for item in profiles_payload["configProfiles"]:
        if isinstance(item, dict) and isinstance(item.get("uuid"), str):
            profiles[item["uuid"]] = _safe_profile(item)

    nodes = []
    for item in nodes_raw:
        if not isinstance(item.get("uuid"), str):
            continue
        node_profile = item.get("configProfile") if isinstance(item.get("configProfile"), dict) else {}
        profile_uuid = node_profile.get("activeConfigProfileUuid")
        raw_active = node_profile.get("activeInbounds")
        inbounds = [_safe_inbound(entry) for entry in raw_active if isinstance(entry, dict)] if isinstance(raw_active, list) else []
        nodes.append({
            "uuid": item["uuid"],
            "name": str(item.get("name") or item["uuid"]),
            "address": str(item.get("address") or ""),
            "countryCode": str(item.get("countryCode") or ""),
            "isConnected": bool(item.get("isConnected")),
            "isDisabled": bool(item.get("isDisabled")),
            "profile": profiles.get(profile_uuid) if isinstance(profile_uuid, str) else None,
            "profileUuid": profile_uuid if isinstance(profile_uuid, str) else None,
            "activeInbounds": inbounds,
        })

    users = []
    for item in users_raw:
        safe = _safe_user(item)
        if safe and (not safe["status"] or safe["status"] == "ACTIVE"):
            users.append(safe)
    users.sort(key=lambda item: item["username"].casefold())
    return {
        "nodes": sorted(nodes, key=lambda item: (not item["isConnected"], item["name"].casefold())),
        "profiles": list(profiles.values()),
        "users": users,
        "user_count_returned": len(users_raw),
        "user_count_selectable": len(users),
        "users_available": users_payload is not None,
    }


def load_profile_config_snapshot(
    profile_uuid: str,
    *,
    state_file: str | Path = DEFAULT_STATE_FILE,
    api_call_fn=None,
    managed_config_fn=None,
) -> dict[str, Any]:
    """Read one selected profile's config when an exact optional GET scope exists.

    Prefer Remnawave's computed-config endpoint. The returned config is raw
    only inside this process; callers must summarize it before adding it to a
    report because profile configs can contain credentials and private keys.
    """
    try:
        normalized_uuid = str(uuidlib.UUID(profile_uuid))
    except (ValueError, TypeError, AttributeError):
        return {"available": False, "status": "INVALID_PROFILE_UUID"}

    managed_config = managed_config_fn or remnawave_api.get_managed_config
    api_call = api_call_fn or remnawave_api.api_call
    try:
        panel = managed_config(state_file, consumers=("route-inspector",))
    except Exception:
        return {"available": False, "status": "API_CREDENTIALS_UNAVAILABLE"}
    if not isinstance(panel, dict) or not panel.get("token"):
        return {"available": False, "status": "API_CREDENTIALS_UNAVAILABLE"}

    scopes = panel.get("scopes")
    scopes = {item for item in scopes if isinstance(item, str)} if isinstance(scopes, list) else set()
    if "config-profiles:get-computed" in scopes:
        source = "COMPUTED_CONFIG"
        path = PROFILE_COMPUTED_CONFIG_PATH.format(
            uuid=urllib.parse.quote(normalized_uuid, safe="")
        )
    elif "config-profiles:get" in scopes:
        source = "CONFIG_PROFILE"
        path = PROFILE_DETAIL_PATH.format(
            uuid=urllib.parse.quote(normalized_uuid, safe="")
        )
    else:
        return {
            "available": False,
            "status": "MISSING_SCOPE",
            "requiredScopes": ["config-profiles:get", "config-profiles:get-computed"],
        }

    try:
        payload = api_call(panel, "GET", path)
    except Exception:
        return {"available": False, "status": "PROFILE_REQUEST_FAILED", "source": source}

    if isinstance(payload, dict) and isinstance(payload.get("configProfile"), dict):
        payload = payload["configProfile"]
    config = payload.get("config") if isinstance(payload, dict) else None
    if not isinstance(config, dict):
        return {"available": False, "status": "PROFILE_RESPONSE_INCOMPATIBLE", "source": source}
    returned_uuid = payload.get("uuid")
    if isinstance(returned_uuid, str) and returned_uuid != normalized_uuid:
        return {"available": False, "status": "PROFILE_UUID_MISMATCH", "source": source}

    return {
        "available": True,
        "status": "LOADED",
        "profileUuid": normalized_uuid,
        "profileName": str(payload.get("name") or ""),
        "source": source,
        "config": config,
    }


__all__ = ["DEFAULT_STATE_FILE", "InspectorCatalogError", "load_panel_catalog", "load_profile_config_snapshot"]
