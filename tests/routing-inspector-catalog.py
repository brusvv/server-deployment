#!/usr/bin/env python3
"""Offline tests for the read-only Remnawave Route Inspector catalog."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from routing.inspector_catalog import (  # noqa: E402
    load_panel_catalog,
    load_profile_config_snapshot,
)

profile_uuid = "11111111-1111-4111-8111-111111111111"
node_uuid = "22222222-2222-4222-8222-222222222222"
calls = []


def fake_managed(path, *, consumers):
    assert consumers == ("route-inspector",)
    return {
        "url": "https://panel.example",
        "token": "not-a-real-token",
        "scopes": ["nodes:list", "config-profiles:list", "users:list"],
    }


def fake_api(panel, method, path):
    calls.append((method, path))
    if path == "/api/nodes":
        return [{
            "uuid": node_uuid, "name": "Local Exit", "address": "exit.example",
            "countryCode": "NL", "isConnected": True, "isDisabled": False,
            "configProfile": {
                "activeConfigProfileUuid": profile_uuid,
                "activeInbounds": [{
                    "uuid": "33333333-3333-4333-8333-333333333333",
                    "tag": "vless-in", "type": "VLESS", "network": "tcp", "security": "reality",
                }],
            },
        }]
    if path == "/api/config-profiles":
        return {"configProfiles": [{"uuid": profile_uuid, "name": "Exit Profile"}]}
    if path == "/api/users":
        return {"total": 2, "users": [
            {"username": "alice", "email": "alice@example.test", "status": "ACTIVE"},
            {"username": "disabled", "status": "DISABLED"},
        ]}
    raise AssertionError(path)


catalog = load_panel_catalog(api_call_fn=fake_api, managed_config_fn=fake_managed)
assert [node["name"] for node in catalog["nodes"]] == ["Local Exit"]
node = catalog["nodes"][0]
assert node["profile"] == {"uuid": profile_uuid, "name": "Exit Profile"}
assert node["activeInbounds"][0]["tag"] == "vless-in"
assert [user["username"] for user in catalog["users"]] == ["alice"]
assert catalog["user_count_returned"] == 2
assert calls == [("GET", "/api/nodes"), ("GET", "/api/config-profiles"), ("GET", "/api/users")]

# A missing users:list permission must not prevent Node/Inbound selection.
def no_users_api(panel, method, path):
    if path == "/api/users":
        raise RuntimeError("HTTP 403")
    return fake_api(panel, method, path)


optional_catalog = load_panel_catalog(api_call_fn=no_users_api, managed_config_fn=fake_managed)
assert optional_catalog["nodes"][0]["activeInbounds"][0]["tag"] == "vless-in"
assert optional_catalog["users"] == []
assert optional_catalog["users_available"] is False


# Existing list-only token: selection works, and no profile detail endpoint is called.
list_only_panel = {
    "url": "https://panel.example",
    "token": "not-a-real-token",
    "scopes": ["nodes:list", "config-profiles:list", "users:list"],
}
detail_calls = []


def list_only_managed(path, *, consumers):
    assert consumers == ("route-inspector",)
    return list_only_panel


def should_not_fetch_detail(panel, method, path):
    detail_calls.append(path)
    raise AssertionError(f"list-only token must not call {path}")


missing_detail = load_profile_config_snapshot(
    profile_uuid,
    api_call_fn=should_not_fetch_detail,
    managed_config_fn=list_only_managed,
)
assert missing_detail["available"] is False
assert missing_detail["status"] == "MISSING_SCOPE"
assert detail_calls == []


# If both exact detail scopes exist, prefer the computed effective config.
scoped_panel = {
    **list_only_panel,
    "scopes": [
        "nodes:list", "config-profiles:list", "config-profiles:get",
        "config-profiles:get-computed",
    ],
}
computed_calls = []


def computed_managed(path, *, consumers):
    assert consumers == ("route-inspector",)
    return scoped_panel


def computed_api(panel, method, path):
    computed_calls.append((method, path))
    assert method == "GET"
    assert path == f"/api/config-profiles/{profile_uuid}/computed-config"
    return {
        "uuid": profile_uuid,
        "name": "Exit Profile",
        "config": {
            "outbounds": [{"tag": "DIRECT", "protocol": "freedom"}],
            "routing": {"rules": [{"type": "field", "domain": ["domain:example.org"], "outboundTag": "DIRECT"}]},
        },
    }


computed = load_profile_config_snapshot(
    profile_uuid,
    api_call_fn=computed_api,
    managed_config_fn=computed_managed,
)
assert computed["available"] is True
assert computed["status"] == "LOADED"
assert computed["source"] == "COMPUTED_CONFIG"
assert computed["config"]["outbounds"][0]["tag"] == "DIRECT"
assert computed_calls == [("GET", f"/api/config-profiles/{profile_uuid}/computed-config")]


# If only config-profiles:get exists, use the regular profile-detail endpoint.
detail_panel = {
    **list_only_panel,
    "scopes": ["nodes:list", "config-profiles:list", "config-profiles:get"],
}


def detail_managed(path, *, consumers):
    assert consumers == ("route-inspector",)
    return detail_panel


def detail_api(panel, method, path):
    assert method == "GET"
    assert path == f"/api/config-profiles/{profile_uuid}"
    return {
        "uuid": profile_uuid,
        "name": "Exit Profile",
        "config": {"outbounds": [{"tag": "DIRECT", "protocol": "freedom"}]},
    }


detail = load_profile_config_snapshot(
    profile_uuid,
    api_call_fn=detail_api,
    managed_config_fn=detail_managed,
)
assert detail["available"] is True
assert detail["source"] == "CONFIG_PROFILE"
assert detail["config"]["outbounds"][0]["tag"] == "DIRECT"


invalid_uuid_calls = []
invalid = load_profile_config_snapshot(
    "not-a-uuid",
    api_call_fn=lambda *args: invalid_uuid_calls.append(args),
    managed_config_fn=detail_managed,
)
assert invalid["status"] == "INVALID_PROFILE_UUID"
assert invalid_uuid_calls == []

print("Route Inspector Panel catalog tests passed.")
