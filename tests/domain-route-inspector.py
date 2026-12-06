#!/usr/bin/env python3
"""Unit tests for the read-only Domain Route Inspector MVP."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "domain_route_inspector", ROOT / "lib" / "domain_route_inspector.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

assert mod.normalize_target(" OZON.RU. ") == ("ozon.ru", "domain")
assert mod.normalize_target("пример.рф") == ("xn--e1afmkfd.xn--p1ai", "domain")
assert mod.normalize_target("203.0.113.8") == ("203.0.113.8", "ip")
assert mod.normalize_target("2001:db8::1") == ("2001:db8::1", "ip")

# Docker container discovery uses a strict container identifier and read-only inspect.
with patch.dict(os.environ, {"SD_XRAY_CONTAINER": "remnanode"}, clear=False), \
     patch.object(mod.shutil, "which", return_value="/usr/bin/docker"), \
     patch.object(
         mod.subprocess, "run",
         return_value=type("Result", (), {"returncode": 0, "stdout": "true\\n", "stderr": ""})(),
     ):
    assert mod._docker_container() == "remnanode"

with patch.dict(os.environ, {"SD_XRAY_CONTAINER": "../../etc"}, clear=False):
    try:
        mod._docker_container()
    except mod.InspectorError:
        pass
    else:
        raise AssertionError("unsafe Docker container name accepted")

for bad in ("", "https://ozon.ru", "ozon.ru/path", "user@ozon.ru", "*.ozon.ru", "-bad.example"):
    try:
        mod.normalize_target(bad)
    except mod.InspectorError:
        pass
    else:
        raise AssertionError(f"invalid destination accepted: {bad!r}")

config = {
    "inbounds": [{"tag": "vless-in", "sniffing": {"enabled": True}}],
    "outbounds": [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "proxy", "protocol": "vless"},
    ],
    "routing": {
        "domainStrategy": "IPIfNonMatch",
        "rules": [
            {"type": "field", "domain": ["domain:ozon.ru"], "outboundTag": "direct"},
            {
                "type": "field",
                "ip": ["geoip:ru"],
                "outboundTag": "proxy",
                "user": ["test@example"],
            },
        ],
        "balancers": [
            {"tag": "auto", "selector": ["proxy-"], "fallbackTag": "direct"}
        ],
    },
}
inv = mod.inventory(config)
assert inv["inbounds"] == ["vless-in"]
assert inv["domainStrategy"] == "IPIfNonMatch"
assert inv["rules"][0]["outboundTag"] == "direct"
assert inv["rules"][1]["user"] == ["test@example"]
assert inv["balancers"][0]["fallbackTag"] == "direct"

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    os.chmod(path, 0o600)
    args = argparse.Namespace(
        destination="ozon.ru", network="tcp", port=443, config=str(path)
    )
    with patch.object(
        mod,
        "runtime_xray",
        return_value={"binary": "/usr/bin/xray", "version": "Xray test", "process": True},
    ), patch.object(
        mod,
        "resolve_dns",
        return_value={
            "status": "RESOLVED",
            "A": ["203.0.113.1"],
            "AAAA": [],
            "ttl": None,
        },
    ):
        report = mod.inspect(args)
    assert report["decision"]["status"] == "BLOCKED"
    assert report["decision"]["outboundTag"] is None
    assert report["snapshot"]["sha256"]
    assert report["snapshot"]["routing"]["ruleCount"] == 2
    assert any(
        item["id"] == "XRAY_ROUTE_TEST" and item["status"] == "BLOCKED"
        for item in report["checks"]
    )

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "unsafe.json"
    path.write_text("{}", encoding="utf-8")
    os.chmod(path, 0o644)
    try:
        mod._safe_json(path)
    except mod.InspectorError as exc:
        assert "permissions" in str(exc)
    else:
        raise AssertionError("world-readable Xray config accepted")

print("Domain Route Inspector unit tests passed (read-only MVP; no Core routing claim).")
