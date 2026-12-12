#!/usr/bin/env python3
"""Unit tests for the read-only Domain Route Inspector and Core adapter."""
from __future__ import annotations

import argparse
import base64
import importlib.util
import ipaddress
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from contextlib import redirect_stdout
import io

# Existing baseline assertions below expect the English renderer.
os.environ.setdefault("SD_LANGUAGE", "en")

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

# The Route Inspector's operator text is bilingual while ordinary yes/no
# confirmation remains ASCII-only, even in the Russian interface.
_original_language = os.environ.get("SD_LANGUAGE")
try:
    os.environ["SD_LANGUAGE"] = "ru_RU"
    assert mod._operator_text("Status", "Состояние") == "Состояние"
    assert mod._report_text("Source IP was not supplied; source-address rules may produce a different result.") == "IP источника не задан; правила по адресу источника могут дать другой результат."
    quick_i18n = {
        "target": {"value": "example.com", "port": 443, "network": "tcp", "kind": "domain"},
        "panelSelection": {"node": "Local Node", "nodeUuid": "node-local", "configProfile": "Production"},
        "decision": {"status": "CORE_CONFIRMED", "reason": "matched", "outboundTag": "DIRECT"},
        "context": {"protocol": "tls", "inboundTag": "Steal", "user": "admin"},
        "runtime": {"coreApi": "RESPONDED"},
        "dns": {"A": ["192.0.2.10"], "AAAA": []},
    }
    quick_i18n_output = io.StringIO()
    with redirect_stdout(quick_i18n_output):
        mod.render_quick(quick_i18n)
    quick_i18n_text = quick_i18n_output.getvalue()
    assert "БЫСТРАЯ ПРОВЕРКА МАРШРУТА" in quick_i18n_text
    assert "Назначение:" in quick_i18n_text
    assert "Результат: СОВПАЛО" in quick_i18n_text
    assert "Core API : доступен" in quick_i18n_text
    assert "Входящий Inbound: Steal" in quick_i18n_text
    assert "Пользователь: admin" in quick_i18n_text

    full_i18n_report = {
        "target": {"value": "example.com", "kind": "domain", "network": "tcp", "port": 443},
        "runtime": {"version": "Xray test", "process": True, "coreApi": "RESPONDED"},
        "context": {"inboundTag": "Steal", "sourceIP": None, "user": None, "protocol": None, "attributes": {}},
        "decision": {
            "status": "DEFAULT_OUTBOUND",
            "reason": "No explicit Xray routing rule matched (common.ErrNoClue). Normal Xray dispatch uses the default (first configured) outbound. TestRoute does not return that fallback outbound's tag.",
            "fallback": {"firstOutboundCandidate": None},
            "limitations": [
                "InboundTag was not supplied; rules constrained to a particular inbound may produce a different result.",
                "No TargetIPs were supplied. TestRoute does not resolve DNS; IP/CIDR/GeoIP-based rules are not represented.",
                "Source IP was not supplied; source-address rules may produce a different result.",
                "The RPC does not open a connection, test outbound reachability, or verify a cascade's next hop.",
            ],
        },
        "dns": {
            "A": ["192.0.2.10"], "AAAA": [],
            "note": "System resolver does not expose DNS TTL. These A/AAAA answers are passed to TestRoute as TargetIPs; the Core may use a different DNS resolver or resolve a different address during real traffic.",
        },
        "checks": [{
            "id": "XRAY_ROUTE_TEST", "status": "WARNING",
            "message": "No explicit routing rule matched. Xray's normal dispatcher uses the default (first configured) outbound. Its tag is not exposed by TestRoute.",
        }],
    }
    full_i18n_output = io.StringIO()
    with redirect_stdout(full_i18n_output):
        mod.render(full_i18n_report)
    full_i18n_text = full_i18n_output.getvalue()
    # This fixture has no local config snapshot, so the full renderer
    # must show the selected routing context without inventing an inbound inventory.
    assert "Входящие Inbound:" not in full_i18n_text
    for expected in (
        "Тег Inbound: Steal",
        "IP источника: не задан",
        "Решение: DEFAULT_OUTBOUND — Явное правило маршрутизации Xray не совпало",
        "Контекст и ограничения проверки:",
        "Ответы A/AAAA передаются в TestRoute как TargetIPs",
        "Тег резервного outbound: TestRoute не возвращает его значение",
        "Проверки:",
    ):
        assert expected in full_i18n_text, (expected, full_i18n_text)
    for untranslated in (
        "InboundTag was not supplied",
        "No TargetIPs were supplied",
        "Source IP was not supplied",
        "The RPC does not open a connection",
        "No explicit Xray routing rule matched",
    ):
        assert untranslated not in full_i18n_text, (untranslated, full_i18n_text)
    # Localization is presentation-only; machine-readable result values stay unchanged.
    assert full_i18n_report["decision"]["status"] == "DEFAULT_OUTBOUND"
    assert full_i18n_report["decision"]["reason"].startswith("No explicit Xray routing rule matched")

    with patch("builtins.input", return_value="y"):
        assert mod._interactive_show_details() is True
    with patch("builtins.input", return_value="да"):
        assert mod._interactive_show_details() is False
finally:
    if _original_language is None:
        os.environ.pop("SD_LANGUAGE", None)
    else:
        os.environ["SD_LANGUAGE"] = _original_language


# Docker container discovery uses a strict container identifier and read-only inspect.
with patch.dict(os.environ, {"SD_XRAY_CONTAINER": "remnanode"}, clear=False), \
     patch.object(mod.shutil, "which", return_value="/usr/bin/docker"), \
     patch.object(
         mod.subprocess, "run",
         return_value=type("Result", (), {"returncode": 0, "stdout": "true", "stderr": ""})(),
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

# Test the exact protobuf context fields and Network enum values sent to Xray.
context_args = argparse.Namespace(
    network="tcp",
    port=443,
    inbound_tag="vless-in",
    target_ip=["203.0.113.8", "2001:db8::8"],
    source_ip="192.0.2.10",
    source_port=52344,
    user="user@example",
    protocol="tls",
    attribute=["tls.server_name=ozon.ru"],
)
context = mod.build_routing_context(context_args, "ozon.ru", "domain")
assert context["Network"] == 2  # xray.common.net.Network.TCP
assert context["TargetDomain"] == "ozon.ru"
assert [ipaddress.ip_address(base64.b64decode(v)) for v in context["TargetIPs"]] == [
    ipaddress.ip_address("203.0.113.8"),
    ipaddress.ip_address("2001:db8::8"),
]
assert ipaddress.ip_address(base64.b64decode(context["SourceIPs"][0])) == ipaddress.ip_address("192.0.2.10")
assert context["InboundTag"] == "vless-in"
assert context["User"] == "user@example"
assert context["Protocol"] == "tls"
assert context["Attributes"] == {"tls.server_name": "ozon.ru"}

udp_context = mod.build_routing_context(
    argparse.Namespace(network="udp", port=53, target_ip=[], source_port=0),
    "203.0.113.53",
    "ip",
)
assert udp_context["Network"] == 3  # xray.common.net.Network.UDP
assert udp_context["TargetDomain"] == ""
assert ipaddress.ip_address(base64.b64decode(udp_context["TargetIPs"][0])) == ipaddress.ip_address("203.0.113.53")

for kwargs in (
    {"network": "icmp"},
    {"port": 70000},
    {"source_port": 70000},
    {"target_ip": ["not-an-ip"]},
    {"attribute": ["missing-equals"]},
):
    values = {"network": "tcp", "port": 443, "target_ip": [], "source_port": 0, "attribute": []}
    values.update(kwargs)
    try:
        mod.build_routing_context(argparse.Namespace(**values), "ozon.ru", "domain")
    except mod.InspectorError:
        pass
    else:
        raise AssertionError(f"invalid routing context accepted: {kwargs!r}")

# The adapter passes the context to the in-container SDK and parses Core's reply.
seen = {}
def fake_exec_input(container, payload, **_kwargs):
    seen["container"] = container
    seen["payload"] = json.loads(payload)
    return subprocess.CompletedProcess(
        args=["docker", "exec"], returncode=0,
        stdout=json.dumps({
            "ok": True,
            "result": {
                "outboundTag": "proxy-out",
                "outboundGroupTags": ["proxy-balancer"],
                "targetDomain": "ozon.ru",
                "targetPort": 443,
                "network": 2,
            },
        }),
        stderr="",
    )

with patch.object(mod, "_docker_exec_input", side_effect=fake_exec_input):
    route = mod.core_route_test("remnanode", context)
assert route["ok"] is True
assert route["outboundTag"] == "proxy-out"
assert route["outboundGroupTags"] == ["proxy-balancer"]
assert seen["container"] == "remnanode"
assert seen["payload"]["Network"] == 2
assert seen["payload"]["TargetDomain"] == "ozon.ru"

with patch.object(
    mod, "_docker_exec_input",
    return_value=subprocess.CompletedProcess(
        args=["docker", "exec"], returncode=0,
        stdout=json.dumps({"ok": False, "error": {"message": "Unavailable", "code": 14}}),
        stderr="",
    ),
):
    failed_route = mod.core_route_test("remnanode", context)
assert failed_route["ok"] is False
assert "Unavailable" in failed_route["error"]
assert "14" in failed_route["error"]

# Malformed SDK error envelopes must return a diagnostic instead of crashing.
for envelope in (
    {"ok": False, "error": "plain SDK error"},
    {"ok": False, "error": None},
    {"ok": False},
):
    with patch.object(
        mod,
        "_docker_exec_input",
        return_value=subprocess.CompletedProcess(
            args=["docker", "exec"], returncode=0,
            stdout=json.dumps(envelope), stderr="",
        ),
    ):
        malformed = mod.core_route_test("remnanode", context)
    assert malformed["ok"] is False
    assert isinstance(malformed["error"], str) and malformed["error"]


with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    os.chmod(path, 0o600)
    args = argparse.Namespace(
        destination="ozon.ru", network="tcp", port=443, config=str(path),
        inbound_tag="vless-in", target_ip=["203.0.113.8"], source_ip=None,
        source_port=0, user="test@example", protocol="tls", attribute=[],
    )
    with patch.object(
        mod,
        "runtime_xray",
        return_value={"binary": "/usr/local/bin/rw-core", "version": "Xray test", "process": True, "container": "remnanode"},
    ), patch.object(
        mod, "_docker_container", return_value="remnanode"
    ), patch.object(
        mod,
        "core_route_test",
        return_value={
            "ok": True,
            "outboundTag": "direct",
            "outboundGroupTags": [],
            "targetDomain": "ozon.ru",
            "targetPort": 443,
            "network": 2,
        },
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
    assert report["decision"]["status"] == "CORE_CONFIRMED"
    assert report["decision"]["outboundTag"] == "direct"
    assert report["decision"]["matchedRuleTag"] is None
    assert report["snapshot"]["sha256"]
    assert report["snapshot"]["routing"]["ruleCount"] == 2
    assert any(
        item["id"] == "XRAY_ROUTE_TEST" and item["status"] == "PASS"
        for item in report["checks"]
    )
    assert report["decision"]["limitations"]  # missing source IP / attrs are explicit

    snapshot_no_match_args = argparse.Namespace(
        destination="spotify.com", network="tcp", port=443, config=str(path),
        inbound_tag="vless-in", target_ip=["203.0.113.8"], source_ip=None,
        source_port=0, user="admin", protocol="tls", attribute=[],
    )
    with patch.object(
        mod,
        "runtime_xray",
        return_value={"binary": "/usr/local/bin/rw-core", "version": "Xray test", "process": True, "container": "remnanode"},
    ), patch.object(
        mod, "_docker_container", return_value="remnanode"
    ), patch.object(
        mod,
        "core_route_test",
        return_value={
            "ok": False,
            "error": "common: not enough information for making a decision (gRPC code: 2)",
            "rpc_responded": True,
        },
    ), patch.object(
        mod, "resolve_dns", return_value={"status": "RESOLVED", "A": [], "AAAA": [], "ttl": None}
    ):
        snapshot_default = mod.inspect(snapshot_no_match_args)
    assert snapshot_default["decision"]["status"] == "DEFAULT_OUTBOUND"
    assert snapshot_default["decision"]["outboundTag"] is None
    assert snapshot_default["decision"]["fallback"]["firstOutboundCandidate"] == {
        "tag": "direct",
        "protocol": "freedom",
        "source": str(path),
        "sourceType": "LOCAL_CONFIG_SNAPSHOT",
        "profileName": None,
        "runtimeVerified": False,
    }

# Current RemnaNode may not persist the assembled Xray JSON file. The
# abstract-socket Route Test must still run when the container exists.
dynamic_args = argparse.Namespace(
    destination="ozon.ru", network="tcp", port=443, config=None,
    inbound_tag="vless-in", target_ip=[], source_ip=None, source_port=0,
    user="", protocol="", attribute=[],
)
with patch.object(mod, "discover_config", return_value=(None, "remnanode")), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch.object(mod, "runtime_xray", return_value={"binary": "rw-core", "version": "Xray current", "process": True, "container": "remnanode"}), \
     patch.object(mod, "core_route_test", return_value={"ok": True, "outboundTag": "direct", "outboundGroupTags": []}), \
     patch.object(mod, "resolve_dns", return_value={"status": "RESOLVED", "A": [], "AAAA": [], "ttl": None}):
    dynamic_report = mod.inspect(dynamic_args)
assert "snapshot" not in dynamic_report
assert dynamic_report["decision"]["status"] == "CORE_CONFIRMED"
assert dynamic_report["runtime"]["process"] is True
assert dynamic_report["runtime"]["processEvidence"] == "RoutingService.TestRoute responded"
assert any(item["id"] == "XRAY_CONFIG_DISCOVERY" and item["status"] == "WARNING" for item in dynamic_report["checks"])

# A missing Node/container or a failed RPC must never be treated as DIRECT.
with patch.object(mod, "discover_config", return_value=(None, None)), \
     patch.object(mod, "_docker_container", return_value=None), \
     patch.object(mod, "runtime_xray", return_value={"binary": None, "version": None, "process": False, "container": None}), \
     patch.object(mod, "resolve_dns", return_value={"status": "FAILED", "A": [], "AAAA": []}):
    blocked_report = mod.inspect(dynamic_args)
assert blocked_report["decision"]["status"] == "BLOCKED"
assert blocked_report["decision"]["outboundTag"] is None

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

# Source contract: the container helper must use the live SDK, never a public port.
assert "RoutingService.TestRoute" in mod.NODE_ROUTE_TEST_SCRIPT or "testRoute" in mod.NODE_ROUTE_TEST_SCRIPT
assert "PublishResult: false" in mod.NODE_ROUTE_TEST_SCRIPT
assert "unix-abstract:///" in mod.NODE_ROUTE_TEST_SCRIPT


# The interactive batch runner issues one independent inspection per selected
# inbound and keeps each inbound tag attached to its own JSON result.
import contextlib
import io

class _InteractiveInput(io.StringIO):
    def isatty(self):
        return True

batch_answers = iter(["2ip.ru", "1", ""])
batch_calls = []
def fake_inspect(args):
    batch_calls.append(args.inbound_tag)
    return {
        "target": {"value": args.destination},
        "context": {"inboundTag": args.inbound_tag},
        "decision": {"status": "CORE_CONFIRMED"},
        "runtime": {},
        "checks": [],
    }

batch_selection = {
    "node_name": "Local Node",
    "node_uuid": "node-local",
    "node_verification": "OPERATOR_CONFIRMED",
    "profile_name": "Production",
    "inbound_tags": ["vless-reality", "trojan-tls"],
    "inbounds_selected": "ALL",
    "user": "",
}
batch_output = io.StringIO()
with patch.object(mod, "select_panel_context", return_value=batch_selection), \
     patch.object(mod, "inspect", side_effect=fake_inspect), \
     patch("builtins.input", side_effect=lambda prompt: next(batch_answers)), \
     patch.object(mod.sys, "stdin", _InteractiveInput("")), \
     contextlib.redirect_stdout(batch_output):
    assert mod.main(["--json"]) == 0
batch_report = json.loads(batch_output.getvalue())
assert batch_calls == ["vless-reality", "trojan-tls"]
assert [item["context"]["inboundTag"] for item in batch_report["reports"]] == batch_calls
assert all(item["panelSelection"]["nodeVerification"] == "OPERATOR_CONFIRMED" for item in batch_report["reports"])


# --quick uses a compact 3x-ui-style form: destination, port, network,
# protocol, then Node + its active Config Profile; it skips source-IP prompts.
quick_answers_main = iter(["spotify.com", "", "1", "2", "n"])
quick_prompts_main = []


def quick_main_input(prompt):
    quick_prompts_main.append(prompt)
    return next(quick_answers_main)


quick_selection_main = {
    "node_name": "Steal",
    "node_uuid": "node-local",
    "node_verification": "OPERATOR_CONFIRMED",
    "profile_name": "StealConfig",
    "profile_uuid": "11111111-1111-4111-8111-111111111111",
    "profile_snapshot": None,
    "profile_snapshot_status": "MISSING_SCOPE",
    "inbound_tags": ["Steal"],
    "inbounds_selected": "SINGLE",
    "user": "admin",
}
quick_main_calls = []


def quick_main_inspect(args):
    quick_main_calls.append(args)
    return {
        "target": {
            "value": args.destination, "kind": "domain",
            "network": args.network, "port": args.port,
        },
        "context": {
            "inboundTag": args.inbound_tag, "user": args.user,
            "protocol": args.protocol, "sourceIP": None, "attributes": {},
        },
        "runtime": {"coreApi": "RESPONDED"},
        "decision": {"status": "CORE_CONFIRMED", "outboundTag": "warp-masque", "outboundGroupTags": []},
        "checks": [],
    }


quick_main_output = io.StringIO()
with patch.object(mod, "select_panel_context", return_value=quick_selection_main) as quick_selector, \
     patch.object(mod, "inspect", side_effect=quick_main_inspect), \
     patch("builtins.input", side_effect=quick_main_input), \
     patch.object(mod.sys, "stdin", _InteractiveInput("")), \
     contextlib.redirect_stdout(quick_main_output):
    assert mod.main(["--quick"]) == 0
assert len(quick_main_calls) == 1
assert quick_main_calls[0].destination == "spotify.com"
assert quick_main_calls[0].port == 443
assert quick_main_calls[0].network == "tcp"
assert quick_main_calls[0].protocol == "tls"
assert quick_main_calls[0].inbound_tag == "Steal"
assert quick_main_calls[0].user == "admin"
quick_selector.assert_called_once_with(
    destination="spotify.com", quick=True, all_inbounds=False
)
assert "QUICK ROUTE CHECK" in quick_main_output.getvalue()
assert "Outbound: warp-masque" in quick_main_output.getvalue()
assert any("Show the full diagnostic report?" in prompt for prompt in quick_prompts_main)
assert not any("Client source IP" in prompt for prompt in quick_prompts_main)


# Interactive selector runs the local container test, supports all Inbounds,
# and returns only tags/labels (never client UUIDs).
selector_catalog = {
    "nodes": [{
        "uuid": "node-local",
        "name": "Local Node",
        "address": "local.example",
        "countryCode": "NL",
        "isConnected": True,
        "isDisabled": False,
        "profile": {"uuid": "11111111-1111-4111-8111-111111111111", "name": "Production"},
        "profileUuid": "11111111-1111-4111-8111-111111111111",
        "activeInbounds": [
            {"tag": "vless-reality", "type": "VLESS", "network": "tcp", "security": "reality"},
            {"tag": "trojan-tls", "type": "TROJAN", "network": "tcp", "security": "tls"},
        ],
    }],
    "users": [{"username": "alice", "email": "alice@example.test"}],
    "users_available": True,
    "user_count_returned": 1,
}
answers = iter(["1", "1", "0", "1"])
with patch.object(mod, "load_panel_catalog", return_value=selector_catalog), \
     patch.object(
         mod, "load_profile_config_snapshot",
         return_value={
             "available": True,
             "status": "LOADED",
             "profileUuid": "11111111-1111-4111-8111-111111111111",
             "profileName": "Production",
             "source": "COMPUTED_CONFIG",
             "config": {
                 "inbounds": [{"tag": "entry", "sniffing": {"enabled": True}}],
                 "outbounds": [{
                     "tag": "DIRECT", "protocol": "freedom",
                     "settings": {"privateKey": "must-not-appear"},
                 }],
                 "routing": {
                     "rules": [{
                         "type": "field", "domain": ["domain:example.org"],
                         "outboundTag": "DIRECT", "attrs": {"host": "example.org"},
                     }],
                 },
             },
         },
     ), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch("builtins.input", side_effect=lambda prompt: next(answers)):
    selected = mod.select_panel_context(destination="2ip.ru")
assert selected["inbound_tags"] == ["vless-reality", "trojan-tls"]
assert selected["inbounds_selected"] == "ALL"
assert selected["user"] == "alice"
assert selected["node_name"] == "Local Node"
assert selected["profile_name"] == "Production"
assert selected["node_verification"] == "OPERATOR_CONFIRMED"
assert selected["node_uuid"] == "node-local"
assert selected["profile_snapshot"]["source"] == "COMPUTED_CONFIG"
assert selected["profile_snapshot"]["routing"]["outbounds"] == [
    {"tag": "DIRECT", "protocol": "freedom"}
]
assert "privateKey" not in json.dumps(selected["profile_snapshot"])
assert selected["profile_snapshot_status"] == "LOADED"



print("Domain Route Inspector tests passed (Core TestRoute adapter mocked; live Node not contacted).")


# DNS A/AAAA answers are passed into Xray TestRoute automatically.
auto_dns_args = argparse.Namespace(
    destination="2ip.ru", network="tcp", port=443, config=None,
    inbound_tag="vless-in", target_ip=[], source_ip=None, source_port=0,
    user="admin", protocol="tls", attribute=[],
)
seen_context = {}
def fake_not_enough(_container, context):
    seen_context.update(context)
    return {
        "ok": False,
        "error": "common: not enough information for making a decision (gRPC code: 2)",
        "rpc_responded": True,
    }

with patch.object(mod, "discover_config", return_value=(None, "remnanode")), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch.object(mod, "runtime_xray", return_value={"binary": "rw-core", "version": "Xray test", "process": False, "container": "remnanode"}), \
     patch.object(mod, "core_route_test", side_effect=fake_not_enough), \
     patch.object(mod, "resolve_dns", return_value={
         "status": "RESOLVED", "A": ["188.40.167.82"], "AAAA": [], "ttl": None,
         "note": "System resolver A/AAAA answers are passed to TestRoute as TargetIPs.",
     }):
    insufficient = mod.inspect(auto_dns_args)
assert insufficient["decision"]["status"] == "DEFAULT_OUTBOUND"
assert insufficient["decision"]["confidence"] == "PARTIAL"
assert insufficient["decision"]["matchedRule"] is False
assert insufficient["decision"]["fallback"]["strategy"] == "FIRST_OUTBOUND"
assert insufficient["decision"]["fallback"]["outboundTag"] is None
assert insufficient["decision"]["fallback"]["firstOutboundCandidate"] is None
assert any(
    "does not return the default outbound tag" in item
    for item in insufficient["decision"]["limitations"]
)
assert insufficient["runtime"]["coreApi"] == "RESPONDED"
assert insufficient["runtime"]["process"] is True
assert seen_context["TargetIPs"]
assert ipaddress.ip_address(base64.b64decode(seen_context["TargetIPs"][0])) == ipaddress.ip_address("188.40.167.82")
assert seen_context["User"] == "admin"
assert seen_context["Protocol"] == "tls"
assert seen_context["Attributes"] == {}
assert insufficient["context"]["attributes"] == {}
assert insufficient["context"]["user"] == "admin"
assert insufficient["context"]["sourceIP"] is None
assert "passed to TestRoute as TargetIPs" in insufficient["dns"]["note"]
assert any("Source IP was not supplied" in item for item in insufficient["decision"]["limitations"])
assert any(item["id"] == "XRAY_ROUTE_TEST" and item["status"] == "WARNING" for item in insufficient["checks"])
render_output = io.StringIO()
with contextlib.redirect_stdout(render_output):
    mod.render(insufficient)
assert mod._operator_text("User: admin", "Пользователь: admin") in render_output.getvalue()
assert mod._operator_text("Protocol: tls", "Протокол: tls") in render_output.getvalue()
assert mod._operator_text("Source IP   : not supplied", "IP источника: не задан") in render_output.getvalue()
assert "Fallback    : first configured outbound (Xray default)" in render_output.getvalue()
assert "Fallback tag: not exposed by TestRoute" in render_output.getvalue()

# A Panel computed-config snapshot may provide a fallback candidate when no
# persisted local Xray config exists, but it must remain explicitly unverified.
auto_dns_args.panel_profile_snapshot = {
    "profileUuid": "11111111-1111-4111-8111-111111111111",
    "profileName": "Production",
    "source": "COMPUTED_CONFIG",
    "runtimeVerified": False,
    "routing": {
        "ruleCount": 1,
        "outbounds": [{"tag": "DIRECT", "protocol": "freedom"}],
    },
}
auto_dns_args.panel_profile_snapshot_status = "LOADED"
with patch.object(mod, "discover_config", return_value=(None, "remnanode")), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch.object(mod, "runtime_xray", return_value={"binary": "rw-core", "version": "Xray test", "process": False, "container": "remnanode"}), \
     patch.object(mod, "core_route_test", side_effect=fake_not_enough), \
     patch.object(mod, "resolve_dns", return_value={
         "status": "RESOLVED", "A": ["188.40.167.82"], "AAAA": [], "ttl": None,
         "note": "System resolver A/AAAA answers are passed to TestRoute as TargetIPs.",
     }):
    panel_fallback = mod.inspect(auto_dns_args)
candidate = panel_fallback["decision"]["fallback"]["firstOutboundCandidate"]
assert candidate["tag"] == "DIRECT"
assert candidate["sourceType"] == "PANEL_PROFILE_SNAPSHOT"
assert candidate["runtimeVerified"] is False
panel_render = io.StringIO()
with contextlib.redirect_stdout(panel_render):
    mod.render({
        **panel_fallback,
        "panelSelection": {"node": "Local Node", "nodeUuid": "node-local", "configProfile": "Production"},
    })
assert "COMPUTED_CONFIG; snapshot, not runtime-confirmed" in panel_render.getvalue()
assert "First tag   : DIRECT (freedom) — Remnawave COMPUTED_CONFIG; not runtime-confirmed" in panel_render.getvalue()

# The protocol menu mirrors 3x-ui's HTTP/TLS/QUIC/BitTorrent choices
# and supplies only Protocol, never undocumented TLS-SNI or HTTP-host attrs.
for answer, expected_protocol in (
    ("1", "http"), ("2", "tls"), ("3", "quic"),
    ("4", "bittorrent"), ("5", ""),
):
    protocol_args = argparse.Namespace(destination="spotify.com", attribute=[])
    with patch("builtins.input", return_value=answer):
        mod._interactive_protocol(protocol_args)
    assert protocol_args.protocol == expected_protocol
    assert protocol_args.attribute == []

# Quick form defaults to TCP/443, accepts an alternate port and UDP, and validates ranges.
port_args = argparse.Namespace(port=443)
with patch("builtins.input", return_value=""):
    mod._interactive_port(port_args)
assert port_args.port == 443
with patch("builtins.input", return_value="8443"):
    mod._interactive_port(port_args)
assert port_args.port == 8443
with patch("builtins.input", return_value="1"):
    mod._interactive_network(port_args)
assert port_args.network == "tcp"
with patch("builtins.input", return_value="2"):
    mod._interactive_network(port_args)
assert port_args.network == "udp"
for bad_port in ("-1", "65536", "https"):
    try:
        with patch("builtins.input", return_value=bad_port):
            mod._interactive_port(port_args)
    except mod.InspectorError as exc:
        assert "0 to 65535" in str(exc)
    else:
        raise AssertionError(f"invalid quick-test port accepted: {bad_port!r}")

# Quick selection binds the selected Node to its active Config Profile.
quick_answers = iter(["1", "1", "0", "0"])
with patch.object(mod, "load_panel_catalog", return_value=selector_catalog), \
     patch.object(
         mod, "load_profile_config_snapshot",
         return_value={
             "available": True, "status": "LOADED",
             "profileUuid": "11111111-1111-4111-8111-111111111111",
             "profileName": "Production", "source": "COMPUTED_CONFIG",
             "config": {"outbounds": [{"tag": "DIRECT", "protocol": "freedom"}]},
         },
     ), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch("builtins.input", side_effect=lambda prompt: next(quick_answers)):
    quick_selected = mod.select_panel_context(destination="spotify.com", quick=True)
assert quick_selected["profile_name"] == "Production"
assert quick_selected["inbounds_selected"] == "NONE"
assert quick_selected["inbound_tags"] == [""] 
assert quick_selected["user"] == ""

# The separate batch quick-check option selects every active inbound with one
# Node/Profile selection and does not prompt for an individual inbound.
all_inbound_answers = iter(["1", "1", "0"])
with patch.object(mod, "load_panel_catalog", return_value=selector_catalog), \
     patch.object(
         mod, "load_profile_config_snapshot",
         return_value={"available": False, "status": "MISSING_SCOPE"},
     ), \
     patch.object(mod, "_docker_container", return_value="remnanode"), \
     patch("builtins.input", side_effect=lambda prompt: next(all_inbound_answers)):
    all_selected = mod.select_panel_context(
        destination="spotify.com", quick=True, all_inbounds=True
    )
assert all_selected["inbounds_selected"] == "ALL"
assert all_selected["inbound_tags"] == ["vless-reality", "trojan-tls"]

# Quick output is intentionally concise and does not imply that a Panel
# snapshot proves the active Core outbound order.
quick_report = {
    "target": {"value": "spotify.com", "kind": "domain", "network": "tcp", "port": 443},
    "context": {
        "inboundTag": "vless-reality", "user": "alice", "protocol": "tls",
        "sourceIP": None, "attributes": {},
    },
    "runtime": {"coreApi": "RESPONDED"},
    "decision": {
        "status": "DEFAULT_OUTBOUND", "reason": "No explicit rule matched",
        "fallback": {
            "firstOutboundCandidate": {
                "tag": "DIRECT", "protocol": "freedom",
                "source": "Remnawave COMPUTED_CONFIG", "runtimeVerified": False,
            },
        },
    },
    "dns": {"A": ["203.0.113.10"], "AAAA": []},
    "panelSelection": {
        "node": "Steal", "nodeUuid": "node-local", "configProfile": "StealConfig",
    },
}
quick_render_output = io.StringIO()
with contextlib.redirect_stdout(quick_render_output):
    mod.render_quick(quick_report)
quick_rendered = quick_render_output.getvalue()
assert "QUICK ROUTE CHECK" in quick_rendered
assert "Result   : DEFAULT OUTBOUND" in quick_rendered
assert "Candidate: DIRECT (freedom)" in quick_rendered
assert "not runtime-confirmed" in quick_rendered
assert "Coverage : source IP omitted; attributes omitted" in quick_rendered
assert "no explicit routing rule matched" in quick_rendered

# A successful Core route displays the exact selected outbound and balancer chain.
matched_quick = {
    **quick_report,
    "decision": {
        "status": "CORE_CONFIRMED", "outboundTag": "warp-masque",
        "outboundGroupTags": ["proxy-auto", "exit-eu"],
    },
}
matched_render_output = io.StringIO()
with contextlib.redirect_stdout(matched_render_output):
    mod.render_quick(matched_quick)
assert "Result   : MATCHED" in matched_render_output.getvalue()
assert mod._operator_text("Outbound: warp-masque", "Outbound: warp-masque") in matched_render_output.getvalue()
assert "Balancer : proxy-auto → exit-eu" in matched_render_output.getvalue()


# DIRECT is green and BLOCK is red only on interactive terminals.
class _TTYBuffer(io.StringIO):
    def isatty(self):
        return True


with patch.dict(os.environ):
    os.environ.pop("NO_COLOR", None)
    assert mod._format_outbound_tag("DIRECT", stream=_TTYBuffer()) == "\033[32mDIRECT\033[0m"
    assert mod._format_outbound_tag("direct", stream=_TTYBuffer()) == "\033[32mdirect\033[0m"
    assert mod._format_outbound_tag("BLOCK", stream=_TTYBuffer()) == "\033[31mBLOCK\033[0m"
    assert mod._format_outbound_tag("warp-masque", stream=_TTYBuffer()) == "warp-masque"
    assert mod._format_outbound_tag("DIRECT", stream=io.StringIO()) == "DIRECT"
    with patch.dict(os.environ, {"NO_COLOR": ""}):
        assert mod._format_outbound_tag("BLOCK", stream=_TTYBuffer()) == "BLOCK"

# The same colors are used for quick candidates, matched routes, full-report
# Panel snapshots and locally discovered outbound lists.
quick_tty = _TTYBuffer()
with patch.dict(os.environ):
    os.environ.pop("NO_COLOR", None)
    with contextlib.redirect_stdout(quick_tty):
        mod.render_quick(quick_report)
quick_tty_text = quick_tty.getvalue()
assert "\033[32mDIRECT\033[0m" in quick_tty_text

blocked_quick = {
    **matched_quick,
    "decision": {
        "status": "CORE_CONFIRMED", "outboundTag": "BLOCK",
        "outboundGroupTags": ["DIRECT"],
    },
}
blocked_tty = _TTYBuffer()
with patch.dict(os.environ):
    os.environ.pop("NO_COLOR", None)
    with contextlib.redirect_stdout(blocked_tty):
        mod.render_quick(blocked_quick)
blocked_tty_text = blocked_tty.getvalue()
assert "Outbound : \033[31mBLOCK\033[0m" in blocked_tty_text
assert "Balancer : \033[32mDIRECT\033[0m" in blocked_tty_text

full_color_report = {
    **panel_fallback,
    "panelProfileSnapshot": {
        **panel_fallback["panelProfileSnapshot"],
        "routing": {
            **panel_fallback["panelProfileSnapshot"]["routing"],
            "outbounds": [
                {"tag": "DIRECT", "protocol": "freedom"},
                {"tag": "BLOCK", "protocol": "blackhole"},
            ],
        },
    },
    "decision": {
        "status": "CORE_CONFIRMED",
        "confidence": "HIGH",
        "reason": "Matched explicit rule",
        "outboundTag": "BLOCK",
        "outboundGroupTags": ["DIRECT"],
        "matchedRuleTag": None,
        "limitations": [],
    },
}
full_tty = _TTYBuffer()
with patch.dict(os.environ):
    os.environ.pop("NO_COLOR", None)
    with contextlib.redirect_stdout(full_tty):
        mod.render(full_color_report)
full_tty_text = full_tty.getvalue()
assert "Panel outbounds: \033[32mDIRECT\033[0m (freedom), \033[31mBLOCK\033[0m (blackhole)" in full_tty_text
assert "Outbound    : \033[31mBLOCK\033[0m" in full_tty_text
assert "Balancer    : \033[32mDIRECT\033[0m" in full_tty_text

# Interactive source IP input is optional, validates IPv4/IPv6, and normalizes it.
source_args = argparse.Namespace(source_ip=None)
with patch("builtins.input", return_value=" 203.0.113.9 "):
    mod._interactive_source_ip(source_args)
assert source_args.source_ip == "203.0.113.9"
skip_source_args = argparse.Namespace(source_ip=None)
with patch("builtins.input", return_value=""):
    mod._interactive_source_ip(skip_source_args)
assert skip_source_args.source_ip is None
bad_source_args = argparse.Namespace(source_ip=None)
with patch("builtins.input", return_value="not-an-ip"):
    try:
        mod._interactive_source_ip(bad_source_args)
    except mod.InspectorError as exc:
        assert "IPv4 or IPv6" in str(exc)
    else:
        raise AssertionError("invalid interactive source IP was accepted")
