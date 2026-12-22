#!/usr/bin/env python3
"""Read-only loopback Config Profile inspection and GET-only Panel regressions."""
from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import remnawave_config_inspector  # noqa: E402
import routing.server_guard as server_guard  # noqa: E402


def make_inbound(*, listen="127.0.0.1", port=1443, accept=True):
    return {
        "tag": "xray-loopback-1443",
        "protocol": "vless",
        "listen": listen,
        "port": port,
        "settings": {"clients": [{"id": "FIXTURE_SECRET_MUST_NOT_LEAK"}]},
        "streamSettings": {"sockopt": {"acceptProxyProtocol": accept}},
    }


def make_profile(inbounds):
    return {
        "uuid": "550e8400-e29b-41d4-a716-446655440000",
        "name": "Production",
        "nodes": [{"name": "Foreign Node", "countryCode": "DE"}],
        "config": {
            "inbounds": inbounds,
            "outbounds": [
                {"tag": "DIRECT", "protocol": "freedom"},
                {"tag": "BLOCK", "protocol": "blackhole"},
                {"tag": "VPS-A", "protocol": "vless"},
            ],
            "routing": {
                "rules": [{"type": "field", "outboundTag": "VPS-A"}],
            },
        },
    }


good_profile = make_profile([make_inbound()])
good = remnawave_config_inspector.inspect_profile(good_profile)
assert good["status"] == "PASS", good
assert good["profile"] == {
    "name": "Production",
    "uuid": "550e8400-e29b-41d4-a716-446655440000",
    "nodes": [{"name": "Foreign Node", "countryCode": "DE"}],
}
assert good["inbound"]["tag"] == "xray-loopback-1443"
assert "FIXTURE_SECRET_MUST_NOT_LEAK" not in repr(good)

for malformed in (
    make_profile([make_inbound(listen="0.0.0.0")]),
    make_profile([make_inbound(accept=False)]),
    make_profile([make_inbound(accept=None)]),
    make_profile([make_inbound(), make_inbound()]),
    make_profile([make_inbound(port=443)]),
    make_profile([make_inbound(port=True)]),
    {"uuid": "profile-uuid", "name": "Production", "config": {}},
    {"uuid": "profile-uuid", "name": "Production"},
    {"uuid": "profile-uuid", "name": "Production", "config": {"inbounds": "bad"}},
):
    assert remnawave_config_inspector.inspect_profile(malformed)["status"] == "NOT_READY", malformed

assert remnawave_config_inspector.inspect_profile(
    make_profile([make_inbound()]), loopback_host="::1"
)["status"] == "NOT_READY"
assert remnawave_config_inspector.inspect_profile(
    make_profile([make_inbound()]), loopback_port=2443
)["status"] == "NOT_READY"

# Exercise the integrated Server Guard inspector using only mocked Panel GETs.
profile = make_profile([make_inbound()])
calls = []
panel = {"url": "http://127.0.0.1:3000", "token": "fixture-token"}


def fake_panel_api(panel_data, method, path, body=None):
    calls.append((method, path, copy.deepcopy(body)))
    if method != "GET" or body is not None:
        raise AssertionError("Config Profile inspection must remain GET-only")
    if path == server_guard.PROFILE_LIST_PATH:
        return {"configProfiles": [{"uuid": profile["uuid"], "name": profile["name"]}]}
    if path == server_guard.PROFILE_BY_UUID_PATH + profile["uuid"]:
        return copy.deepcopy(profile)
    raise AssertionError(f"unexpected Panel API path: {path}")


with tempfile.TemporaryDirectory(prefix="config-profile-inspector-") as temp:
    selector = Path(temp) / "selector.json"
    with patch.object(server_guard, "_load_panel_credentials", return_value=panel):
        report = server_guard.inspect_server_xray_profile(
            "Production",
            selector_file=selector,
            api_call_fn=fake_panel_api,
        )

assert report["mode"] == "READ_ONLY_SERVER_CONFIG_PROFILE"
assert report["loopback_inbound"]["status"] == "PASS", report
assert report["loopback_inbound"]["inbound"]["port"] == 1443
assert report["vps_a_egress"]["status"] == "NOT_SELECTED"
assert report["panel_changed"] is False
assert len(calls) == 2, calls
assert all(method == "GET" and body is None for method, _, body in calls)
assert "FIXTURE_SECRET_MUST_NOT_LEAK" not in repr(report)

# A profile with a public bind still returns a diagnostic, never a false PASS.
profile["config"]["inbounds"] = [make_inbound(listen="0.0.0.0")]
calls.clear()
with tempfile.TemporaryDirectory(prefix="config-profile-inspector-invalid-") as temp:
    with patch.object(server_guard, "_load_panel_credentials", return_value=panel):
        report = server_guard.inspect_server_xray_profile(
            "Production",
            selector_file=Path(temp) / "selector.json",
            api_call_fn=fake_panel_api,
        )
assert report["loopback_inbound"]["status"] == "NOT_READY"
assert all(method == "GET" and body is None for method, _, body in calls)

print("Read-only Config Profile loopback inspector tests passed.")
