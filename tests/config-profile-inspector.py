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
    make_profile([make_inbound(listen="0.0.0.0")]), loopback_host="0.0.0.0"
)["status"] == "NOT_READY"
assert remnawave_config_inspector.inspect_profile(
    make_profile([make_inbound(listen="192.0.2.10")]), loopback_host="192.0.2.10"
)["status"] == "NOT_READY"
assert remnawave_config_inspector.inspect_profile(
    make_profile([make_inbound()]), loopback_port=2443
)["status"] == "NOT_READY"
assert remnawave_config_inspector.inspect_profile(
    make_profile([make_inbound()]), loopback_port=True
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


# Exercise the shared API helper and numbered CLI selection with mocked GETs only.
import remnawave_api  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402

api_profile = make_profile([make_inbound()])
api_profile["inbounds"] = [{"tag": "xray-loopback-1443", "uuid": "inbound-fixture"}]
api_uuid = api_profile["uuid"]
api_calls = []


def mocked_api_call(panel_data, method, path, *, http_json_fn):
    api_calls.append((method, path))
    assert method == "GET"
    assert http_json_fn is not None
    if path == remnawave_api.PROFILE_LIST_PATH + "/" + api_uuid:
        return copy.deepcopy(api_profile)
    raise AssertionError(f"unexpected Config Profile API path: {path}")


with patch.object(remnawave_api, "get_managed_config", return_value=panel), patch.object(
    remnawave_api, "api_call", side_effect=mocked_api_call
):
    loaded = remnawave_api.get_config_profile(api_uuid, "unused-state.json")
    assert loaded["uuid"] == api_uuid
    inspected = remnawave_api.inspect_config_profile(api_uuid, "unused-state.json")
assert inspected["status"] == "PASS", inspected
assert api_calls == [
    ("GET", remnawave_api.PROFILE_LIST_PATH + "/" + api_uuid),
    ("GET", remnawave_api.PROFILE_LIST_PATH + "/" + api_uuid),
]
assert "FIXTURE_SECRET_MUST_NOT_LEAK" not in repr(inspected)

for invalid_uuid in ("", "not-a-uuid", "550e8400-e29b-41d4-a716-446655440000/../users"):
    try:
        remnawave_api.get_config_profile(invalid_uuid, "unused-state.json")
    except remnawave_api.RemnawaveAPIError:
        pass
    else:
        raise AssertionError(f"invalid Config Profile UUID was accepted: {invalid_uuid!r}")

# Exercise the real shared API call URL/method/headers path using a mocked transport.
# The selected profile is addressed by UUID and the details request remains GET with no body.
wire_requests = []

def fake_http_json(url, method, headers, body=None):
    wire_requests.append((url, method, body))
    return {"response": copy.deepcopy(api_profile)}

with patch.object(remnawave_api, "get_managed_config", return_value=panel):
    wire_loaded = remnawave_api.get_config_profile(
        api_uuid, "unused-state.json", http_json_fn=fake_http_json
    )
assert wire_loaded["uuid"] == api_uuid
assert len(wire_requests) == 1, wire_requests
wire_url, wire_method, wire_body = wire_requests[0]
assert wire_url == panel["url"] + remnawave_api.PROFILE_LIST_PATH + "/" + api_uuid
assert wire_method == "GET" and wire_body is None

# The details endpoint must reject identity drift and incomplete DTO shapes.
malformed_profiles = (
    {"uuid": "550e8400-e29b-41d4-a716-446655440001", "name": "Production",
     "config": {"inbounds": []}, "inbounds": []},
    {"uuid": api_uuid, "name": "Production", "config": {}, "inbounds": []},
    {"uuid": api_uuid, "name": "Production", "config": {"inbounds": []}},
    {"uuid": api_uuid, "name": "Production", "config": {"inbounds": []},
     "inbounds": [], "nodes": "not-a-list"},
)
for malformed in malformed_profiles:
    with patch.object(remnawave_api, "get_managed_config", return_value=panel), patch.object(
        remnawave_api, "api_call", return_value=malformed
    ) as api_mock:
        try:
            remnawave_api.get_config_profile(api_uuid, "unused-state.json")
        except remnawave_api.RemnawaveAPIError:
            pass
        else:
            raise AssertionError("malformed or mismatched Config Profile response was accepted")
        api_mock.assert_called_once()
        assert api_mock.call_args.args[1] == "GET"

def raise_eof(_):
    raise EOFError

def raise_keyboard_interrupt(_):
    raise KeyboardInterrupt

for cancelled_input in (raise_eof, raise_keyboard_interrupt):
    with patch.object(remnawave_api, "list_config_profiles", return_value=[
        {"name": "Production", "uuid": api_uuid}
    ]), patch.object(remnawave_api, "inspect_config_profile") as inspect_mock:
        assert remnawave_api.print_config_profile_inspection(
            "unused-state.json", input_fn=cancelled_input
        ) == 10
        inspect_mock.assert_not_called()

with patch.object(remnawave_api, "list_config_profiles", return_value=[
    {"name": "Production", "uuid": api_uuid}
]), patch.object(remnawave_api, "inspect_config_profile", return_value={"status": "PASS"}):
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        result = remnawave_api.print_config_profile_inspection(
            "unused-state.json", input_fn=lambda _: "1"
        )
    assert result == 0
    assert f"Production [{api_uuid}]" in stream.getvalue()

# Duplicate display names remain distinguishable through their stable UUIDs.
second_api_uuid = "550e8400-e29b-41d4-a716-446655440099"
duplicate_name_profiles = [
    {"name": "Production", "uuid": api_uuid},
    {"name": "Production", "uuid": second_api_uuid},
]
with patch.object(remnawave_api, "list_config_profiles", return_value=duplicate_name_profiles), patch.object(
    remnawave_api, "inspect_config_profile", return_value={"status": "PASS"}
) as inspect_mock:
    stream = io.StringIO()
    with contextlib.redirect_stdout(stream):
        result = remnawave_api.print_config_profile_inspection(
            "unused-state.json", input_fn=lambda _: "2"
        )
    assert result == 0
    output = stream.getvalue()
    assert f"1. Production [{api_uuid}]" in output
    assert f"2. Production [{second_api_uuid}]" in output
    inspect_mock.assert_called_once()
    assert inspect_mock.call_args.args[0] == second_api_uuid

# The real list helper accepts duplicate names but rejects malformed or duplicated identities.
with patch.object(remnawave_api, "get_managed_config", return_value=panel), patch.object(
    remnawave_api, "api_call", return_value={"configProfiles": duplicate_name_profiles}
) as api_mock:
    listed = remnawave_api.list_config_profiles("unused-state.json")
    assert listed == duplicate_name_profiles
    api_mock.assert_called_once()
    assert api_mock.call_args.args[1] == "GET"

malformed_profile_lists = (
    [None],
    [{"name": "Production"}],
    [{"name": "Production", "uuid": "not-a-uuid"}],
    [{"name": "Production", "uuid": api_uuid}, {"name": "Other", "uuid": api_uuid.upper()}],
    [{"name": "Production\\nInjected", "uuid": api_uuid}],
)
for malformed_list in malformed_profile_lists:
    with patch.object(remnawave_api, "get_managed_config", return_value=panel), patch.object(
        remnawave_api, "api_call", return_value={"configProfiles": malformed_list}
    ) as api_mock:
        try:
            remnawave_api.list_config_profiles("unused-state.json")
        except remnawave_api.RemnawaveAPIError:
            pass
        else:
            raise AssertionError(f"malformed Config Profile list was accepted: {malformed_list!r}")
        api_mock.assert_called_once()
        assert api_mock.call_args.args[1] == "GET"

with patch.object(remnawave_api, "list_config_profiles", return_value=[
    {"name": "Production", "uuid": api_uuid}
]):
    try:
        remnawave_api.print_config_profile_inspection(
            "unused-state.json", input_fn=lambda _: "999"
        )
    except remnawave_api.RemnawaveAPIError:
        pass
    else:
        raise AssertionError("out-of-range Config Profile selection was accepted")

with patch.object(remnawave_api, "list_config_profiles", return_value=[]):
    assert remnawave_api.print_config_profile_inspection("unused-state.json") == 10

print("Read-only Config Profile loopback inspector tests passed.")
