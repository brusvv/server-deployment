#!/usr/bin/env python3
"""Regression tests for read-only Remnawave Config Profile inspection."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "remnawave_config_inspector", ROOT / "lib" / "remnawave_config_inspector.py"
)
inspector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inspector)

API_SPEC = importlib.util.spec_from_file_location("remnawave_api", ROOT / "lib" / "remnawave_api.py")
api = importlib.util.module_from_spec(API_SPEC)
sys.modules[API_SPEC.name] = api
API_SPEC.loader.exec_module(api)


def profile(inbounds):
    return {
        "uuid": "profile-uuid",
        "name": "Production",
        "config": {"inbounds": inbounds},
        "inbounds": [
            {
                "uuid": "550e8400-e29b-41d4-a716-446655440001",
                "profileUuid": "550e8400-e29b-41d4-a716-446655440000",
                "tag": "vless-reality-in",
                "type": "VLESS",
                "network": "tcp",
                "security": "reality",
                "port": 1443,
            }
        ],
        "nodes": [{"name": "Node RU", "countryCode": "RU"}],
    }


def inbound(*, listen="127.0.0.1", port=1443, accept=True):
    return {
        "tag": "vless-reality-in",
        "protocol": "vless",
        "listen": listen,
        "port": port,
        "streamSettings": {"sockopt": {"acceptProxyProtocol": accept}},
    }


good = inspector.inspect_profile(profile([inbound()]))
assert good["status"] == "PASS", good
assert good["profile"]["name"] == "Production"
assert good["profile"]["nodes"] == [{"name": "Node RU", "countryCode": "RU"}]
assert good["inbound"]["tag"] == "vless-reality-in"

for bad in (
    profile([inbound(listen="0.0.0.0")]),
    profile([inbound(accept=False)]),
    profile([inbound(accept=None)]),
    profile([inbound(), inbound()]),
    profile([inbound(port=443)]),
    {"uuid": "profile-uuid", "name": "Production", "config": {}},
    {"uuid": "profile-uuid", "name": "Production"},
):
    assert inspector.inspect_profile(bad)["status"] == "NOT_READY", bad

# Missing/ambiguous or malformed inbound settings never become a false PASS.
assert inspector.inspect_profile(profile([{"port": 1443}]))["status"] == "NOT_READY"
assert inspector.inspect_profile(profile([inbound()]), loopback_host="::1")["status"] == "NOT_READY"
assert inspector.inspect_profile(profile([inbound()]), loopback_port=2443)["status"] == "NOT_READY"

# The Panel detail endpoint is GET-only here; no PATCH/POST is issued.
panel = {"url": "http://127.0.0.1:3000", "token": "fixture-token"}
profile_data = {
    "uuid": "550e8400-e29b-41d4-a716-446655440000",
    "name": "Production",
    "config": {"inbounds": [inbound()]},
    "inbounds": [
        {
            "uuid": "550e8400-e29b-41d4-a716-446655440001",
            "profileUuid": "550e8400-e29b-41d4-a716-446655440000",
            "tag": "vless-reality-in",
            "type": "VLESS",
            "network": "tcp",
            "security": "reality",
            "port": 1443,
        }
    ],
}
requests = []
def fake_http(url, method, headers, body=None):
    requests.append((url, method, body))
    return {"response": profile_data}

with patch.object(api, "get_managed_config", return_value=panel):
    fetched = api.get_config_profile(
        profile_data["uuid"], http_json_fn=fake_http
    )
    report = api.inspect_config_profile(
        profile_data["uuid"], http_json_fn=fake_http
    )
assert fetched["name"] == "Production"
assert fetched["inbounds"] == profile_data["inbounds"]
assert fetched["config"]["inbounds"] == profile_data["config"]["inbounds"]
assert report["status"] == "PASS"

# The API helper validates both independent inbound arrays in the Config
# Profile response: normalized top-level metadata and raw config.inbounds.
for malformed in (
    {**profile_data, "inbounds": None},
    {key: value for key, value in profile_data.items() if key != "inbounds"},
    {**profile_data, "inbounds": "not-a-list"},
):
    with (
        patch.object(api, "get_managed_config", return_value=panel),
        patch.object(api, "api_call", return_value=malformed),
    ):
        try:
            api.get_config_profile(profile_data["uuid"], http_json_fn=fake_http)
        except api.RemnawaveAPIError:
            pass
        else:
            raise AssertionError("malformed top-level Config Profile inbounds were accepted")

for invalid_config in ({}, {"inbounds": None}, {"inbounds": "not-a-list"}, []):
    malformed = {**profile_data, "config": invalid_config}
    with (
        patch.object(api, "get_managed_config", return_value=panel),
        patch.object(api, "api_call", return_value=malformed),
    ):
        try:
            api.get_config_profile(profile_data["uuid"], http_json_fn=fake_http)
        except api.RemnawaveAPIError:
            pass
        else:
            raise AssertionError(
                f"malformed nested Config Profile inbounds were accepted: {invalid_config!r}"
            )
assert requests and all(method == "GET" and body is None for _, method, body in requests)
assert all(url.endswith("/api/config-profiles/" + profile_data["uuid"]) for url, _, _ in requests)

with patch.object(api, "get_managed_config", return_value=panel):
    try:
        api.get_config_profile("../not-a-uuid", http_json_fn=fake_http)
    except api.RemnawaveAPIError:
        pass
    else:
        raise AssertionError("invalid UUID was accepted")

print("Remnawave Config Profile inspector regressions passed.")
