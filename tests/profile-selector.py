#!/usr/bin/env python3
"""Local Node -> Config Profile selection against Panel-shaped fixtures."""
from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import remnawave_api  # noqa: E402
from routing import profile_selector as ps  # noqa: E402
from routing import server_guard as sg  # noqa: E402

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"
N1 = "33333333-3333-4333-8333-333333333333"
N2 = "44444444-4444-4444-8444-444444444444"
TEMPLATE = "55555555-5555-4555-8555-555555555555"
LOCAL = "8.8.4.4"
XRAY = {
    "inbounds": [{"tag": "in", "protocol": "vless", "port": 1443}],
    "outbounds": [{"tag": "DIRECT", "protocol": "freedom"}, {"tag": "BLOCK", "protocol": "blackhole"}],
}
SINGBOX = {"inbounds": [{"type": "vless"}], "outbounds": [{"type": "direct"}], "route": {}}


def node(uuid, address, profile, disabled=False):
    return {"uuid": uuid, "name": "n", "address": address, "isDisabled": disabled,
            "configProfile": {"activeConfigProfileUuid": profile, "activeInbounds": []}}


class Panel:
    def __init__(self):
        self.profiles = {A: {"name": "Default", "config": copy.deepcopy(XRAY)},
                         B: {"name": "Default", "config": copy.deepcopy(XRAY)}}
        self.nodes = [node(N1, LOCAL, B)]
        self.hosts = [{"isDisabled": False, "isHidden": False, "xrayJsonTemplateUuid": TEMPLATE,
                       "inbound": {"configProfileUuid": A}}]
        self.methods: list[str] = []

    def __call__(self, panel, method, path, body=None):
        self.methods.append(method)
        assert method == "GET", "selection must never write"
        if path == "/api/config-profiles":
            return {"configProfiles": [{"uuid": k, "name": v["name"]} for k, v in self.profiles.items()]}
        if path == "/api/nodes":
            return copy.deepcopy(self.nodes)
        if path == "/api/hosts":
            return copy.deepcopy(self.hosts)
        if path.startswith("/api/config-profiles/"):
            uuid = path.rsplit("/", 1)[1]
            return {"uuid": uuid, **copy.deepcopy(self.profiles[uuid])}
        raise AssertionError(path)


def managed(state_file, **kwargs):
    assert set(kwargs.get("consumers", ("config-profiles",))) <= set(ps.CONSUMERS)
    return {"url": "https://panel.example.test", "token": "t"}


def run(panel, answer=None, local=(LOCAL,), env=""):
    def ask(prompt):
        assert answer is not None, "operator must not be asked"
        return answer
    lines: list[str] = []
    with patch.object(remnawave_api, "get_managed_config", managed), \
            patch.dict(os.environ, {"SD_LANGUAGE": "en", ps.NODE_OVERRIDE_ENV: env}):
        result = ps.select(
            input_fn=ask, output_fn=lines.append, api_call_fn=panel,
            local_addresses=set(local),
            resolve=lambda host: {host} if host[0].isdigit() else {"9.9.9.9"},
        )
    return result, "\n".join(lines)


def fails(panel, expected, **kwargs):
    try:
        run(panel, **kwargs)
    except (ps.ProfileSelectionError, sg.ServerGuardAPIError) as exc:
        assert expected in str(exc), str(exc)
    else:
        raise AssertionError("selection must fail closed: " + expected)


# Two profiles named Default: only the one active on the local Node is chosen,
# even though the Host points at the other one.
panel = Panel()
result, output = run(panel)
assert (result["uuid"], result["name"], result["format"]) == (B, "Default", "XRAY_JSON")
assert result["candidate_uuids"] == [B] and result["enabled_visible_hosts"] == 0
assert B in output and "XRAY_JSON" in output and LOCAL in output
assert set(panel.methods) == {"GET"}

# Disabled or hidden Hosts are not evidence; template UUIDs stay separate.
panel = Panel()
panel.hosts = [dict(panel.hosts[0], inbound={"configProfileUuid": B}),
               dict(panel.hosts[0], inbound={"configProfileUuid": B}, isDisabled=True),
               dict(panel.hosts[0], inbound={"configProfileUuid": B}, isHidden=True)]
result, _ = run(panel)
assert result["enabled_visible_hosts"] == 1 and result["host_template_uuids"] == [TEMPLATE]

panel = Panel()
panel.profiles[B]["config"] = SINGBOX
fails(panel, "SINGBOX")
assert ps.classify_config_format({"proxies": []}) == "MIHOMO_OR_CLASH"
assert ps.classify_config_format({"inbounds": [], "outbounds": []}) == "UNKNOWN"

panel = Panel()
panel.profiles[B]["config"]["outbounds"] = [{"tag": "DIRECT", "protocol": "freedom"}]
fails(panel, "BLOCK")

panel = Panel()
panel.nodes = [node(N1, "1.1.1.1", B)]
fails(panel, "not proven to be this server")
panel.nodes = [node(N1, LOCAL, B, disabled=True)]
fails(panel, "disabled")
panel.nodes = [node(N1, LOCAL, None)]
fails(panel, "no active Config Profile")
# A docker-bridge address does not identify this host when the Panel is remote.
panel.nodes = [node(N1, "172.17.0.1", B)]
fails(panel, "not proven", local=("172.17.0.1",))
# NAT: only an explicit exact Node UUID helps.
panel.nodes = [node(N1, "1.1.1.1", B)]
assert run(panel, env=N1)[0]["uuid"] == B

panel = Panel()
panel.nodes = [node(N1, LOCAL, A), node(N2, LOCAL, B)]
result, output = run(panel, answer="2")
assert result["uuid"] == B and result["candidate_uuids"] == [A, B]
assert f"1. Default [{A}]" in output and f"2. Default [{B}]" in output
assert run(panel, answer="0")[0] is None
assert run(panel, answer="3")[0] is None

panel = Panel()
panel.profiles = {"not-a-uuid": panel.profiles[A]}
fails(panel, "invalid UUID")
panel = Panel()
duplicate = panel.__call__


def duplicated(*args, **kwargs):
    value = duplicate(*args, **kwargs)
    if args[2] == "/api/config-profiles":
        value["configProfiles"] *= 2
    return value


fails(duplicated, "duplicate UUID")

# Verification rejects stale selections: rename, format, assignment, new ambiguity.
panel = Panel()
chosen, _ = run(panel)


def verify(current):
    with patch.object(remnawave_api, "get_managed_config", managed), \
            patch.dict(os.environ, {ps.NODE_OVERRIDE_ENV: ""}):
        return ps.verify(
            profile_uuid=chosen["uuid"], name=chosen["name"], config_format=chosen["format"],
            candidate_bindings=chosen["candidate_bindings"], api_call_fn=current,
            local_addresses={LOCAL}, resolve=lambda host: {host} if host[0].isdigit() else {"9.9.9.9"},
        )


assert verify(panel)["uuid"] == B
for change in (
    lambda p: p.profiles[B].update(name="Renamed"),
    lambda p: p.profiles[B].update(config=SINGBOX),
    lambda p: setattr(p, "nodes", [node(N1, LOCAL, A)]),
    lambda p: p.nodes.append(node(N2, LOCAL, A)),
    lambda p: setattr(p, "nodes", [node(N2, LOCAL, B)]),
    lambda p: p.nodes.append(node(N2, LOCAL, B)),
):
    current = Panel()
    change(current)
    try:
        verify(current)
    except ps.ProfileSelectionError as exc:
        assert "stale" in str(exc) or "устарел" in str(exc)
    else:
        raise AssertionError("stale selection was accepted")

# CLI writes the four-line result only on success.
with tempfile.TemporaryDirectory() as temp:
    target = Path(temp) / "result"
    with patch.object(ps, "select", return_value={**chosen}):
        assert ps.main(["select", "--result-file", str(target)]) == 0
    assert target.read_text().splitlines() == [B, "Default", "XRAY_JSON", f"{B}@{N1}"]
    target.unlink()
    errors = io.StringIO()
    with patch.object(ps, "select", side_effect=ps.ProfileSelectionError("no proof")), redirect_stderr(errors):
        assert ps.main(["select", "--result-file", str(target)]) == 1
    assert not target.exists() and "no proof" in errors.getvalue()

print("profile selector tests passed.")

# Server Guard apply revalidates after confirmation and before touching the Panel.
import argparse  # noqa: E402

args = argparse.Namespace(
    expected_profile_name="Default", expected_profile_format="XRAY_JSON",
    expected_candidates=B, profile_name=B, state_file="/nonexistent",
)
import subprocess  # noqa: E402

expected_command = [
    sys.executable, str(ROOT / "lib" / "routing" / "profile_selector.py"), "verify",
    "--state-file", "/nonexistent", "--uuid", B, "--name", "Default",
    "--format", "XRAY_JSON", "--candidates", B,
]
for outcome in (subprocess.CompletedProcess([], 1), subprocess.TimeoutExpired("verify", 180)):
    untouched = Panel()
    with patch.object(sg.subprocess, "run", side_effect=[outcome]) as runner:
        try:
            sg.apply_server_ru_guard(
                B, "/nonexistent", confirmed=True, expected_fingerprint="0" * 64, api_call_fn=untouched,
                revalidate=sg._local_binding_check(args),
            )
        except sg.ServerGuardAPIError:
            pass
        else:
            raise AssertionError("unverified selection must stop apply")
    assert untouched.methods == []
    runner.assert_called_once_with(expected_command, check=False, timeout=180)
with patch.object(sg.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
    sg._local_binding_check(args)()

# The command that server_guard builds is accepted by the real selector CLI.
with patch.object(ps, "verify") as verifier:
    assert ps.main(expected_command[2:]) == 0
verifier.assert_called_once_with(
    profile_uuid=B, name="Default", config_format="XRAY_JSON",
    candidate_bindings=[B], state_file="/nonexistent",
)
args.expected_profile_name = None
assert sg._local_binding_check(args) is None
print("profile revalidation before apply passed.")
