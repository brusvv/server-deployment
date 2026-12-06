#!/usr/bin/env python3
"""Offline tests for the read-only Remnawave Route Inspector catalog."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from routing.inspector_catalog import load_panel_catalog  # noqa: E402

profile_uuid = "11111111-1111-4111-8111-111111111111"
node_uuid = "22222222-2222-4222-8222-222222222222"
calls = []

def fake_managed(path, *, consumers):
    assert consumers == ("route-inspector",)
    return {"url": "https://panel.example", "token": "not-a-real-token"}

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
print("Route Inspector Panel catalog tests passed.")
