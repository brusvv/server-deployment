#!/usr/bin/env python3
"""Regression tests for read-only Remnawave Config Profile inspection."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "remnawave_config_inspector", ROOT / "lib" / "remnawave_config_inspector.py"
)
inspector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inspector)


def profile(inbounds):
    return {
        "uuid": "profile-uuid",
        "name": "Production",
        "config": {"inbounds": inbounds},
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

print("Remnawave Config Profile inspector regressions passed.")
