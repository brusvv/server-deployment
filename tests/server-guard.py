#!/usr/bin/env python3
"""Mocked Remnawave API and fixtures for Server Xray RU Guard."""
from __future__ import annotations

import copy
import io
import importlib
import ipaddress
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import uuid as uuidlib
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
server_guard_cli = importlib.import_module('routing.server_guard')

import remnawave_api  # noqa: E402
import routing.server_guard as server_guard_cli  # noqa: E402
import routing.source_auto_update as source_auto_update  # noqa: E402
from routing.server_guard import (  # noqa: E402
    DEFAULT_SOURCE_FILE,
    PROFILE_LIST_PATH,
    PROFILE_PATCH_PATH,
    ServerGuardAPIError,
    ServerGuardApplyCancelled,
    ServerGuardError,
    ServerGuardDNSNameNotFound,
    apply_server_ru_guard,
    build_xray_guard_config,
    inspect_server_xray_config,
    inspect_server_xray_profile,
    list_server_guard_profiles,
    select_server_guard_profile,
    inspect_manual_allowlist,
    load_guard_source,
    load_ru_ipv6_zone,
    load_ru_zone,
    load_server_profile_selector,
    list_server_guard_backups,
    preview_server_ru_guard_rollback,
    rollback_server_ru_guard,
    preview_server_ru_guard,
    select_vps_a_outbound,
    validate_allow_domains,
)



# The default resolver is rcode-aware (classification is covered in
# tests/dns-preflight.py). An unreachable resolver is UNVERIFIED, never "missing".
with patch("routing.dns_preflight._exchange", side_effect=OSError("network unreachable")):
    with patch.dict("os.environ", {"SD_DNS_RESOLVERS": "192.0.2.53,192.0.2.54"}):
        unreachable = server_guard_cli._default_resolver("ggpht.ru")
assert (unreachable.a_status, unreachable.aaaa_status) == ("NETWORK_ERROR", "NETWORK_ERROR")
assert unreachable.status == "UNVERIFIED" and not unreachable.complete


# APPLY/ROLLBACK confirmations are read as raw terminal bytes. Malformed UTF-8
# must cancel safely instead of raising UnicodeDecodeError from input().
class _RawTerminalInput:
    def __init__(self, value: bytes):
        self.buffer = io.BytesIO(value)

_saved_stdin, _saved_stdout = server_guard_cli.sys.stdin, server_guard_cli.sys.stdout
try:
    server_guard_cli.sys.stdin = _RawTerminalInput(b"APPLY" + bytes([10]))
    server_guard_cli.sys.stdout = io.StringIO()
    assert server_guard_cli._read_ascii_confirmation("", "APPLY") is True
    server_guard_cli.sys.stdin = _RawTerminalInput(b"APPLY" + bytes([0xD0, 10]))
    assert server_guard_cli._read_ascii_confirmation("", "APPLY") is False
finally:
    server_guard_cli.sys.stdin, server_guard_cli.sys.stdout = _saved_stdin, _saved_stdout


# Ctrl+C while waiting for APPLY is a clean cancellation, not a traceback.
class _InteractiveBuffer(io.StringIO):
    def isatty(self):
        return True


_cancel_stdout = _InteractiveBuffer()
_cancel_stderr = io.StringIO()
with patch.dict(server_guard_cli.os.environ, {"SD_LANGUAGE": "en"}), patch("sys.stdin", _InteractiveBuffer()), patch("sys.stdout", _cancel_stdout), patch("sys.stderr", _cancel_stderr), patch("builtins.input", side_effect=KeyboardInterrupt), patch(
    "routing.server_guard.preview_server_ru_guard",
    return_value={
        "plan_fingerprint": "f" * 64,
        "allow_dns_preflight": {
            "domains": 16, "ipv4_addresses": 16, "ipv6_addresses": 0,
            "result": "passed", "manual_allow_ru_overlaps": [],
            "manual_allow_ru_overlap_count": 0,
            "apex_without_addresses": [], "apex_without_addresses_count": 0,
            "apex_not_found": [], "apex_not_found_count": 0,
        }
    },
):
    cancel_code = server_guard_cli.main(["apply", "--profile-name", "StealConfig"])
assert cancel_code == 130
assert "Cancelled before confirmation; no changes were applied." in _cancel_stderr.getvalue()
assert "Traceback" not in _cancel_stderr.getvalue()


# The public CLI must build its argument parser even for --help; this catches
# undefined defaults and import-time/argument-registration regressions.
cli_help = subprocess.run(
    [sys.executable, str(ROOT / "lib" / "routing" / "server_guard.py"), "--help"],
    capture_output=True,
    text=True,
    check=False,
)
assert cli_help.returncode == 0, cli_help.stderr
assert "--backup-dir" in cli_help.stdout
assert "select-vps-a" in cli_help.stdout
assert "--require-vps-a" in cli_help.stdout
assert "rollback-preview" in cli_help.stdout
assert "list-backups" in cli_help.stdout
assert "--backup" in cli_help.stdout
assert "--ru-zone-ipv6" in cli_help.stdout
assert "allowlist-status" in cli_help.stdout
assert "select-profile" in cli_help.stdout


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


def write_zone(path: Path, count: int = 1100) -> None:
    # Private/test-only RFC6598 networks, disjoint from the allow resolver fixture.
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, count + 1)
    ]
    path.write_text("# test RU zone\n" + "\n".join(rows) + "\n", encoding="utf-8")


def write_ipv6_zone(path: Path, count: int = 1100) -> None:
    rows = [f"2001:db8:{index:x}::/48" for index in range(1, count + 1)]
    path.write_text("# test IPv6 RU zone\n" + "\n".join(rows) + "\n", encoding="utf-8")


def fake_resolver(domain: str):
    # Unique globally-disjoint test-only documentation/benchmark addresses.
    last = (sum(domain.encode("utf-8")) % 200) + 1
    return [f"198.18.0.{last}", f"198.18.1.{last}"]


def profile_config() -> dict:
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [
            {
                "tag": "vless-in",
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": "PRIVATE-CLIENT-UUID"}]
                },
            }
        ],
        "outbounds": [
            {"tag": "DIRECT", "protocol": "freedom", "settings": {}},
            {"tag": "BLOCK", "protocol": "blackhole", "settings": {}},
            {"tag": "custom-out", "protocol": "freedom", "settings": {}},
            {"tag": "VPS-A", "protocol": "vless", "settings": {}},
        ],
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": [
                {
                    "type": "field",
                    "ip": ["geoip:private"],
                    "protocol": ["bittorrent"],
                    "outboundTag": "BLOCK",
                },
                {
                    "type": "field",
                    "domain": ["domain:operator.example"],
                    "outboundTag": "custom-out",
                },
                {
                    "type": "field",
                    "domain": ["domain:upstream.example"],
                    "outboundTag": "VPS-A",
                },
                {
                    "type": "field",
                    "network": "tcp,udp",
                    "outboundTag": "DIRECT",
                },
            ],
        },
    }


class FakePanel:
    def __init__(self):
        self.profile_uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "server-guard-test-profile"))
        self.profile_name = "Production Foreign Node"
        self.profiles = [{"uuid": self.profile_uuid, "name": self.profile_name}]
        self.config = profile_config()
        self.original_config = copy.deepcopy(self.config)
        self.calls = []
        self.profile_get_count = 0
        self.concurrent_change_on_second_get = False
        self.concurrent_change_done = False
        self.fail_after_commit = False
        self.fail_after_commit_used = False
        self.fail_rollback = False
        self.fail_profile_read_after_patch = False

    def __call__(self, panel, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        if method == "GET" and path == "/api/config-profiles":
            return {"configProfiles": copy.deepcopy(self.profiles)}
        if method == "GET" and path == PROFILE_LIST_PATH + "/" + self.profile_uuid:
            if self.fail_profile_read_after_patch and any(call[0] == "PATCH" for call in self.calls):
                raise remnawave_api.RemnawaveAPIError("simulated Config Profile read failure after PATCH")
            self.profile_get_count += 1
            if self.concurrent_change_on_second_get and self.profile_get_count == 2:
                self.config["routing"]["rules"].append({
                    "type": "field",
                    "domain": ["domain:operator-added.example"],
                    "outboundTag": "custom-out",
                })
                self.concurrent_change_done = True
            return {
                "uuid": self.profile_uuid,
                "name": self.profile_name,
                "config": copy.deepcopy(self.config),
            }
        if method == "PATCH" and path == PROFILE_PATCH_PATH:
            if not isinstance(body, dict) or set(body) != {"uuid", "config"}:
                raise AssertionError("Config Profile PATCH must contain only uuid/config")
            if body["uuid"] != self.profile_uuid or not isinstance(body["config"], dict):
                raise AssertionError("Config Profile PATCH UUID/config mismatch")
            if self.fail_rollback and self.fail_after_commit_used and body["config"] == self.original_config:
                raise remnawave_api.RemnawaveAPIError("simulated Config Profile rollback failure")
            self.config = copy.deepcopy(body["config"])
            if self.fail_after_commit and not self.fail_after_commit_used:
                self.fail_after_commit_used = True
                raise remnawave_api.RemnawaveAPIError("simulated timeout after Panel commit")
            return {"response": {"updated": True}}
        raise AssertionError((method, path, body))


def confirmed_fingerprint(profile_name, zone_path, **kwargs):
    """What an operator confirms: the fingerprint of a preview of the same inputs."""
    accepted = ("state_file", "source_path", "resolver", "ipv6_zone_path",
                "selector_file", "require_vps_a", "api_call_fn")
    fingerprint = preview_server_ru_guard(
        profile_name, zone_path, **{k: v for k, v in kwargs.items() if k in accepted},
    )["plan_fingerprint"]
    if "api_call_fn" in kwargs:
        kwargs["api_call_fn"].profile_get_count = 0
    return fingerprint


def approved_apply(profile_name, zone_path, **kwargs):
    kwargs.setdefault("expected_fingerprint", confirmed_fingerprint(profile_name, zone_path, **kwargs))
    return apply_server_ru_guard(profile_name, zone_path, **kwargs)


def setup_state(root: Path) -> Path:
    path = root / "state" / "remnawave" / "api.json"
    remnawave_api.save_config(
        {
            "url": "http://127.0.0.1:3000",
            "token": "test-token-not-a-real-secret",
            "tokenSource": "server-deployment",
        },
        path,
    )
    return path


# Numbered selection preserves UUID identity when Config Profile names repeat.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state = setup_state(root)
    fake = FakePanel()
    second_uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "server-guard-test-profile-second"))
    fake.profiles = [
        {"uuid": fake.profile_uuid, "name": fake.profile_name},
        {"uuid": second_uuid, "name": fake.profile_name},
    ]
    listed_profiles = list_server_guard_profiles(state, api_call_fn=fake)
    assert listed_profiles == [
        {"name": fake.profile_name, "uuid": fake.profile_uuid},
        {"name": fake.profile_name, "uuid": second_uuid},
    ]
    displayed = []
    selected = select_server_guard_profile(
        state, api_call_fn=fake, input_fn=lambda _prompt: "2",
        output_fn=displayed.append,
    )
    assert selected == {"name": fake.profile_name, "uuid": second_uuid}
    assert len(displayed) == 3 and second_uuid in displayed[2]
    assert select_server_guard_profile(
        state, api_call_fn=fake, input_fn=lambda _prompt: "0",
        output_fn=lambda _line: None,
    ) is None
    assert select_server_guard_profile(
        state, api_call_fn=fake,
        input_fn=lambda _prompt: (_ for _ in ()).throw(KeyboardInterrupt()),
        output_fn=lambda _line: None,
    ) is None
    for invalid_selection in ("3", "999999999999999999999", "١"):
        raises(
            ServerGuardAPIError,
            select_server_guard_profile,
            state,
            api_call_fn=fake,
            input_fn=lambda _prompt, value=invalid_selection: value,
            output_fn=lambda _line: None,
        )
    fake.profiles.append({"uuid": second_uuid, "name": "Duplicate UUID"})
    raises(ServerGuardAPIError, list_server_guard_profiles, state, api_call_fn=fake)
    assert all(method == "GET" for method, _path, _body in fake.calls)


# The CLI keeps the profile choice prompt on stderr and emits JSON only to stdout.
with tempfile.TemporaryDirectory() as temp:
    state = setup_state(Path(temp))

    class _TTYTextStream(io.StringIO):
        def isatty(self):
            return True

    previous_stdin, previous_stdout, previous_stderr = (
        server_guard_cli.sys.stdin,
        server_guard_cli.sys.stdout,
        server_guard_cli.sys.stderr,
    )
    server_guard_cli.sys.stdin = _TTYTextStream("1\n")
    server_guard_cli.sys.stdout = io.StringIO()
    server_guard_cli.sys.stderr = _TTYTextStream()

    def fake_cli_selection(**kwargs):
        kwargs["output_fn"]("CONFIG PROFILES")
        assert kwargs["input_fn"]("Select Config Profile: ") == "1"
        return {"name": "Production Foreign Node", "uuid": "550e8400-e29b-41d4-a716-446655440000"}

    try:
        with patch.object(server_guard_cli, "select_server_guard_profile", side_effect=fake_cli_selection):
            cli_code = server_guard_cli.main(["select-profile", "--state-file", str(state)])
        cli_stdout = server_guard_cli.sys.stdout.getvalue()
        cli_stderr = server_guard_cli.sys.stderr.getvalue()
    finally:
        server_guard_cli.sys.stdin = previous_stdin
        server_guard_cli.sys.stdout = previous_stdout
        server_guard_cli.sys.stderr = previous_stderr
    assert cli_code == 0
    assert json.loads(cli_stdout) == {
        "name": "Production Foreign Node",
        "uuid": "550e8400-e29b-41d4-a716-446655440000",
    }
    assert "CONFIG PROFILES" in cli_stderr and "Select Config Profile:" in cli_stderr

# Headless CLI use must cancel with status 10 and never emit non-JSON picker text to stdout.
previous_stdin, previous_stdout, previous_stderr = (
    server_guard_cli.sys.stdin,
    server_guard_cli.sys.stdout,
    server_guard_cli.sys.stderr,
)
server_guard_cli.sys.stdin = io.StringIO("1\\n")
server_guard_cli.sys.stdout = io.StringIO()
server_guard_cli.sys.stderr = io.StringIO()
try:
    with patch.object(server_guard_cli, "select_server_guard_profile") as select_mock:
        headless_code = server_guard_cli.main(["select-profile", "--state-file", str(state)])
        headless_stdout = server_guard_cli.sys.stdout.getvalue()
        headless_stderr = server_guard_cli.sys.stderr.getvalue()
        select_mock.assert_not_called()
finally:
    server_guard_cli.sys.stdin = previous_stdin
    server_guard_cli.sys.stdout = previous_stdout
    server_guard_cli.sys.stderr = previous_stderr
assert headless_code == 10
assert headless_stdout == ""
assert (
    "requires an interactive terminal" in headless_stderr
    or "интерактивного терминала" in headless_stderr
)

# Source migration and exact rule contract.
source = load_guard_source(DEFAULT_SOURCE_FILE)
assert len(source.ru_domain_rules) == 9
assert source.ru_domain_rules[0] == "geosite:category-ru"
assert "domain:xn--p1ai" in source.ru_domain_rules
assert len(source.allow_domains) == 16
assert "google.ru" in source.allow_domains
assert "lordserial.su" in source.allow_domains
assert "geoip:ru" in source.block_ip_tags

# A profile keeps user rules, inbound secrets and non-Guard outbounds. Only
# exact signatures from previous server_bh generations are replaced.
legacy_allow = {
    "type": "field",
    "domain": list(source.allow_domains),  # old source emitted bare domains
    "outboundTag": "DIRECT",
}
legacy_domain_block = {
    "type": "field",
    "domain": list(source.ru_domain_rules),
    "outboundTag": "BLOCK",
}
legacy_ip_block = {
    "type": "field",
    "ip": ["geoip:ru"],
    "outboundTag": "BLOCK",
}
legacy_similar_user_rule = {
    "type": "field",
    "domain": ["google.ru", "domain:operator.example"],
    "outboundTag": "DIRECT",
}
original = profile_config()
original["routing"]["rules"] = [
    legacy_allow,
    legacy_domain_block,
    legacy_ip_block,
    legacy_similar_user_rule,
    original["routing"]["rules"][0],
    original["routing"]["rules"][1],
    original["routing"]["rules"][2],
]
updated = build_xray_guard_config(original, source)
rules = updated["routing"]["rules"]
assert rules[0]["outboundTag"] == "DIRECT"
assert rules[0]["domain"] == ["domain:" + item for item in source.allow_domains]
assert rules[1]["domain"] == list(source.ru_domain_rules)
assert rules[1]["outboundTag"] == "BLOCK"
assert rules[2]["ip"] == ["geoip:ru"]
assert rules[2]["outboundTag"] == "BLOCK"
assert legacy_similar_user_rule in rules
assert original["routing"]["rules"][4] in rules  # geoip:private + bittorrent
assert original["routing"]["rules"][5] in rules  # user custom route
assert rules[-1] == original["routing"]["rules"][-1]  # DIRECT catch-all remains last
assert updated["inbounds"] == original["inbounds"]
assert updated["outbounds"] == original["outbounds"]
assert updated["routing"]["domainStrategy"] == "IPIfNonMatch"
assert build_xray_guard_config(updated, source) == updated

# Server Guard must preserve every inbound exactly, not only the common
# one-inbound profile. Exercise public, loopback and non-default inbounds.
multi_inbound_config = copy.deepcopy(original)
multi_inbound_config["inbounds"] = [
    {
        "tag": "public-vless-443",
        "listen": "0.0.0.0",
        "port": 443,
        "protocol": "vless",
        "settings": {"clients": [{"id": "PUBLIC-FIXTURE-UUID"}]},
        "streamSettings": {
            "network": "tcp",
            "security": "reality",
            "sockopt": {"tcpFastOpen": True, "tcpNoDelay": True},
        },
    },
    {
        "tag": "loopback-vless-1443",
        "listen": "127.0.0.1",
        "port": 1443,
        "protocol": "vless",
        "settings": {"clients": [{"id": "LOOPBACK-FIXTURE-UUID"}]},
        "streamSettings": {
            "network": "xhttp",
            "sockopt": {"acceptProxyProtocol": True, "mark": 17},
        },
    },
    {
        "tag": "legacy-shadowsocks-8443",
        "listen": "::",
        "port": 8443,
        "protocol": "shadowsocks",
        "settings": {"method": "2022-blake3-aes-128-gcm"},
        "sniffing": {"enabled": False, "destOverride": []},
    },
]
# Include additional supported Xray sections so the structural equality
# below verifies they are preserved too, not only the common listener fields.
multi_inbound_config["dns"] = {
    "servers": ["1.1.1.1", "8.8.8.8"],
    "queryStrategy": "UseIP",
}
multi_inbound_config["policy"] = {
    "levels": {"0": {"handshake": 4, "connIdle": 300}},
    "system": {"statsInboundUplink": True, "statsInboundDownlink": True},
}
multi_inbound_config["observatory"] = {
    "subjectSelector": ["VPS-A"],
    "probeURL": "https://www.google.com/generate_204",
    "probeInterval": "10m",
}
multi_inbound_config["stats"] = {}
multi_inbound_config["api"] = {"tag": "api", "services": ["StatsService"]}

expected_inbounds = copy.deepcopy(multi_inbound_config["inbounds"])
multi_inbound_result = build_xray_guard_config(multi_inbound_config, source)
assert multi_inbound_result["inbounds"] == expected_inbounds
assert multi_inbound_result["outbounds"] == multi_inbound_config["outbounds"]
assert multi_inbound_result["log"] == multi_inbound_config["log"]
assert multi_inbound_result["routing"]["domainStrategy"] == multi_inbound_config["routing"]["domainStrategy"]
assert multi_inbound_result["routing"]["rules"][:3] == [
    {
        "type": "field",
        "domain": ["domain:" + item for item in source.allow_domains],
        "outboundTag": "DIRECT",
    },
    {
        "type": "field",
        "domain": list(source.ru_domain_rules),
        "outboundTag": "BLOCK",
    },
    {
        "type": "field",
        "ip": list(source.block_ip_tags),
        "outboundTag": "BLOCK",
    },
]

# The only permitted structural delta is routing.rules. Every other top-level
# and nested field (including policy, DNS, observatory, inbounds and outbounds)
# must survive generation unchanged.
non_rules_before = copy.deepcopy(multi_inbound_config)
non_rules_after = copy.deepcopy(multi_inbound_result)
non_rules_before["routing"]["rules"] = non_rules_after["routing"]["rules"]
assert non_rules_after == non_rules_before

# Outbounds required by source policy must already exist and have safe protocols.
bad_outbounds = copy.deepcopy(original)
bad_outbounds["outbounds"][0]["protocol"] = "blackhole"
raises(ServerGuardError, build_xray_guard_config, bad_outbounds, source)
missing_block = copy.deepcopy(original)
missing_block["outbounds"] = [item for item in missing_block["outbounds"] if item["tag"] != "BLOCK"]
raises(ServerGuardError, build_xray_guard_config, missing_block, source)

# Dual-stack RU-zone and live DNS preflight: all 16 allow names must resolve;
# A answers are checked against ru.zone and AAAA answers against ru6.zone.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    zone = load_ru_zone(zone_path)
    assert zone.raw_record_count == 1100
    assert zone.unique_network_count == 1100
    resolved = validate_allow_domains(source.allow_domains, zone, resolver=fake_resolver)
    assert resolved.domain_count == 16
    assert resolved.address_count == 32
    assert resolved.ipv4_address_count == 32
    assert resolved.ipv6_address_count == 0
    assert resolved.ipv6_zone_sha256 is None
    assert len(resolved.dns_sha256) == 64
    assert all(item[1] == "RESOLVES" for item in resolved.domain_diagnostics)

    # Explicit ALLOW entries may resolve into RU-zone. Keep the exception,
    # but surface every overlap in the preflight report for operator review.
    ipv6_path = root / "ru6.zone"
    write_ipv6_zone(ipv6_path)
    ipv6_zone = load_ru_ipv6_zone(ipv6_path)
    assert ipv6_zone.raw_record_count == 1100
    assert ipv6_zone.unique_network_count == 1100
    dual_stack = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=lambda domain: ["198.18.0.7", "2606:4700:4700::1111"],
        ipv6_zone=ipv6_zone,
    )
    assert dual_stack.domain_count == 16
    assert dual_stack.address_count == 32
    assert dual_stack.ipv4_address_count == 16
    assert dual_stack.ipv6_address_count == 16
    assert dual_stack.ipv6_zone_sha256 == ipv6_zone.sha256

    ipv6_overlap = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=lambda domain: ["2001:db8:1::1"],
        ipv6_zone=ipv6_zone,
    )
    assert len(ipv6_overlap.ru_zone_overlaps) == 16
    assert ipv6_overlap.ru_zone_overlaps[0][2] == "2001:db8:1::/48"
    ipv4_overlap = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=lambda domain: ["100.64.0.1"],
    )
    assert len(ipv4_overlap.ru_zone_overlaps) == 16
    assert ipv4_overlap.ru_zone_overlaps[0][2] == "100.64.0.1/32"

    # A missing apex A/AAAA answer is reported but does not stop evaluation of
    # the remaining domains. This is important for suffix rules such as ggpht.ru.
    def apex_nodata(domain):
        return [] if domain == "ggpht.ru" else fake_resolver(domain)
    nodata = validate_allow_domains(source.allow_domains, zone, resolver=apex_nodata)
    assert nodata.domain_count == 16
    assert len(nodata.apex_without_addresses) == 1
    assert nodata.apex_without_addresses[0] == "ggpht.ru"
    assert nodata.address_count == 30
    assert next(item for item in nodata.domain_diagnostics if item[0] == "ggpht.ru")[1] == "NO_ADDRESS"
    all_nodata = validate_allow_domains(source.allow_domains, zone, resolver=lambda domain: [])
    assert len(all_nodata.apex_without_addresses) == 16
    assert all_nodata.address_count == 0

    # EAI_NONAME is kept distinct from EAI_NODATA and timeouts. It becomes a
    # visible missing-apex warning without hiding errors for other domains.
    def apex_nxdomain(domain):
        if domain == "googleapis.ru":
            raise ServerGuardDNSNameNotFound("googleapis.ru is not found")
        return fake_resolver(domain)
    missing_apex = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=apex_nxdomain,
    )
    assert missing_apex.apex_not_found == ("googleapis.ru",)
    assert missing_apex.apex_without_addresses == ()
    assert missing_apex.address_count == 30
    googleapis_diagnostic = next(item for item in missing_apex.domain_diagnostics if item[0] == "googleapis.ru")
    assert googleapis_diagnostic[1] == "NAME_NOT_FOUND"
    assert googleapis_diagnostic[2:] == ((), ())

    allowlist_status = inspect_manual_allowlist(
        source_path=DEFAULT_SOURCE_FILE,
        zone_path=zone_path,
        ipv6_zone_path=root / "missing-ru6.zone",
        resolver=apex_nxdomain,
    )
    assert allowlist_status["mode"] == "READ_ONLY_SERVER_GUARD_ALLOWLIST"
    assert allowlist_status["manual_allow_count"] == 16
    assert allowlist_status["manual_allow_routing_policy"]["priority"] == 1
    assert allowlist_status["manual_allow_routing_policy"]["outbound_tag"] == "DIRECT"
    assert allowlist_status["manual_allow_routing_policy"]["live_profile_verified"] is False
    assert allowlist_status["live_config_profile_inspected"] is False
    assert allowlist_status["panel_changed"] is False
    googleapis_row = next(
        row for row in allowlist_status["allow_dns_preflight"]["manual_allow_diagnostics"]
        if row["domain"] == "googleapis.ru"
    )
    assert googleapis_row["routing"]["priority"] == 1
    assert googleapis_row["routing"]["outbound_tag"] == "DIRECT"
    assert googleapis_row["dns"]["status"] == "NAME_NOT_FOUND"
    assert googleapis_row["ru_zone"]["status"] == "NOT_CHECKED"

    # The scheduled updater uses the same validated IPv6 parser and includes
    # ru6.zone in the new backup schema while retaining the legacy target set.
    download_path = root / "downloaded-ru6.zone"
    def fake_curl(command, **kwargs):
        assert source_auto_update.IPVERSE_IPV6 in command
        write_ipv6_zone(Path(command[-1]))
        return subprocess.CompletedProcess(command, 0, "", "")
    with patch("routing.source_auto_update.subprocess.run", side_effect=fake_curl):
        downloaded = source_auto_update.download_ipv6_zone(download_path)
    assert downloaded["records"] == 1100
    assert downloaded["unique_networks"] == 1100
    assert len(downloaded["sha256"]) == 64
    assert "ru6.zone" in source_auto_update._rollback_targets()
    assert "ru6.zone" not in source_auto_update._rollback_targets(include_ipv6=False)

    raises(
        ServerGuardError,
        validate_allow_domains,
        source.allow_domains,
        zone,
        resolver=lambda domain: ["2001:db8::1"],
    )
    # Temporary resolver failures must remain fatal rather than being silently
    # interpreted as missing apex records.
    def resolver_failure(domain):
        raise ServerGuardError(f"DNS resolution failed for ALLOW domain {domain}: temporary failure")
    raises(
        ServerGuardError,
        validate_allow_domains,
        source.allow_domains,
        zone,
        resolver=resolver_failure,
    )
    short = root / "short.zone"
    write_zone(short, count=10)
    raises(ServerGuardError, load_ru_zone, short)
    invalid = root / "invalid.zone"
    write_zone(invalid, count=1099)
    with invalid.open("a", encoding="utf-8") as handle:
        handle.write("not-a-cidr\n")
    raises(ServerGuardError, load_ru_zone, invalid)
    duplicate_only = root / "duplicate.zone"
    duplicate_only.write_text("100.64.0.1/32\n" * 1100, encoding="utf-8")
    raises(ServerGuardError, load_ru_zone, duplicate_only)

# Read-only preview discovers the exact Config Profile by name and does not PATCH.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    preview = preview_server_ru_guard(
        fake.profile_name,
        zone_path,
        state_file=state,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    assert preview["profile"]["name"] == fake.profile_name
    assert preview["generated_rules"] == {
        "allow_domains": 16,
        "ru_domain_rules": 9,
        "ru_ip_rules": 1,
    }
    assert preview["allow_dns_preflight"]["result"] == "passed"
    assert preview["allow_dns_preflight"]["manual_allow_ru_overlap_count"] == 0
    assert preview["allow_dns_preflight"]["apex_without_addresses_count"] == 0
    assert preview["allow_dns_preflight"]["ipv6_addresses"] == 0
    assert preview["preserved_ipv6_zone"]["available"] is False
    assert preview["allow_dns_preflight"]["scope"] == (
        "the listed active apex names only; arbitrary subdomain DNS is not exhaustively enumerable"
    )
    assert preview["allow_match"]["mode"] == "domain suffix"
    assert preview["manual_allow_routing_policy"]["priority"] == 1
    assert preview["manual_allow_routing_policy"]["outbound_tag"] == "DIRECT"
    preview_googleapis = next(
        row for row in preview["allow_dns_preflight"]["manual_allow_diagnostics"]
        if row["domain"] == "googleapis.ru"
    )
    assert preview_googleapis["routing"]["priority"] == 1
    assert preview_googleapis["dns"]["status"] == "RESOLVES"
    assert preview_googleapis["ru_zone"]["status"] == "NO_OVERLAP"
    assert preview["restart_required"] is True
    assert not any(call[0] == "PATCH" for call in fake.calls)

    overlap_preview = preview_server_ru_guard(
        fake.profile_name,
        zone_path,
        state_file=state,
        resolver=lambda domain: ["100.64.0.1"],
        api_call_fn=fake,
    )
    assert overlap_preview["allow_dns_preflight"]["result"] == "passed_with_warnings"
    assert overlap_preview["allow_dns_preflight"]["manual_allow_ru_overlap_count"] == 16
    assert overlap_preview["allow_dns_preflight"]["manual_allow_ru_overlaps"][0]["domain"] == "google.ru"
    assert not any(call[0] == "PATCH" for call in fake.calls)

    nodata_preview = preview_server_ru_guard(
        fake.profile_name,
        zone_path,
        state_file=state,
        resolver=lambda domain: [] if domain == "ggpht.ru" else fake_resolver(domain),
        api_call_fn=fake,
    )
    assert nodata_preview["allow_dns_preflight"]["result"] == "passed_with_warnings"
    assert nodata_preview["allow_dns_preflight"]["apex_without_addresses"] == ["ggpht.ru"]
    assert nodata_preview["allow_dns_preflight"]["apex_without_addresses_count"] == 1
    assert nodata_preview["allow_dns_preflight"]["addresses"] == 30
    assert not any(call[0] == "PATCH" for call in fake.calls)

    def preview_nxdomain(domain):
        if domain == "googleapis.ru":
            raise ServerGuardDNSNameNotFound("googleapis.ru is not found")
        return fake_resolver(domain)
    nxdomain_preview = preview_server_ru_guard(
        fake.profile_name,
        zone_path,
        state_file=state,
        resolver=preview_nxdomain,
        api_call_fn=fake,
    )
    assert nxdomain_preview["allow_dns_preflight"]["result"] == "passed_with_warnings"
    assert nxdomain_preview["allow_dns_preflight"]["apex_not_found"] == ["googleapis.ru"]
    assert nxdomain_preview["allow_dns_preflight"]["apex_not_found_count"] == 1
    assert nxdomain_preview["allow_dns_preflight"]["addresses"] == 30
    preview_missing_row = next(
        row for row in nxdomain_preview["allow_dns_preflight"]["manual_allow_diagnostics"]
        if row["domain"] == "googleapis.ru"
    )
    assert preview_missing_row["routing"]["priority"] == 1
    assert preview_missing_row["routing"]["outbound_tag"] == "DIRECT"
    assert preview_missing_row["dns"]["status"] == "NAME_NOT_FOUND"
    assert not any(call[0] == "PATCH" for call in fake.calls)

    # The full preview path also loads and records the explicit IPv6 snapshot.
    ipv6_path = root / "ru6-preview.zone"
    write_ipv6_zone(ipv6_path)
    dual_fake = FakePanel()
    dual_preview = preview_server_ru_guard(
        dual_fake.profile_name,
        zone_path,
        state_file=state,
        resolver=lambda domain: ["198.18.0.5", "2606:4700:4700::1111"],
        ipv6_zone_path=ipv6_path,
        api_call_fn=dual_fake,
    )
    assert dual_preview["allow_dns_preflight"]["ipv4_addresses"] == 16
    assert dual_preview["allow_dns_preflight"]["ipv6_addresses"] == 16
    assert dual_preview["preserved_ipv6_zone"]["sha256"] == load_ru_ipv6_zone(ipv6_path).sha256
    assert not any(call[0] == "PATCH" for call in dual_fake.calls)





# Xray balancers reference outbound tags through prefix selectors. A rule's
# balancerTag counts as a reference only when outboundTag is not also set,
# because Xray gives outboundTag precedence in that case.
balancer_config = profile_config()
vps_rule = next(
    rule for rule in balancer_config["routing"]["rules"]
    if rule.get("outboundTag") == "VPS-A"
)
vps_rule.pop("outboundTag")
vps_rule["balancerTag"] = "vps-a-pool"
balancer_config["routing"]["balancers"] = [
    {"tag": "vps-a-pool", "selector": ["VPS-"]}
]
balancer_candidate = next(
    item for item in inspect_server_xray_config(balancer_config)["vps_a_egress"]["candidates"]
    if item["tag"] == "VPS-A"
)
assert balancer_candidate["routing_references"] == {
    "outbound_tag": 0, "balancer_tag": 1, "default_outbound": 0, "total": 1
}

precedence_config = copy.deepcopy(balancer_config)
vps_rule = next(
    rule for rule in precedence_config["routing"]["rules"]
    if rule.get("balancerTag") == "vps-a-pool"
)
vps_rule["outboundTag"] = "DIRECT"
precedence_candidate = next(
    item for item in inspect_server_xray_config(precedence_config)["vps_a_egress"]["candidates"]
    if item["tag"] == "VPS-A"
)
assert precedence_candidate["routing_references"]["balancer_tag"] == 0
assert precedence_candidate["routing_references"]["total"] == 0

# Xray implicitly uses the first outbound if no routing rule matches. It is
# a valid default egress only when there is no universal catch-all or script.
default_config = profile_config()
default_config["outbounds"] = [
    item for item in default_config["outbounds"] if item["tag"] == "VPS-A"
] + [
    item for item in default_config["outbounds"] if item["tag"] != "VPS-A"
]
default_config["routing"]["rules"] = [
    {"type": "field", "domain": ["domain:specific.example"], "outboundTag": "DIRECT"}
]
default_candidate = next(
    item for item in inspect_server_xray_config(default_config)["vps_a_egress"]["candidates"]
    if item["tag"] == "VPS-A"
)
assert default_candidate["routing_references"] == {
    "outbound_tag": 0, "balancer_tag": 0, "default_outbound": 1, "total": 1
}

# A catch-all rule shadows later entries; a routing script overrides the
# static rule list entirely. Neither may be accepted as evidence for VPS-A.
shadowed_config = profile_config()
shadowed_config["routing"]["rules"] = [
    {"type": "field", "network": "tcp,udp", "outboundTag": "DIRECT"},
    {"type": "field", "domain": ["domain:late.example"], "outboundTag": "VPS-A"},
]
shadowed_candidate = next(
    item for item in inspect_server_xray_config(shadowed_config)["vps_a_egress"]["candidates"]
    if item["tag"] == "VPS-A"
)
assert shadowed_candidate["routing_references"]["total"] == 0

script_config = copy.deepcopy(default_config)
script_config["routing"]["script"] = "routing.lua"
script_config["routing"]["rules"] = [
    {"type": "field", "domain": ["domain:scripted.example"], "outboundTag": "VPS-A"}
]
script_candidate = next(
    item for item in inspect_server_xray_config(script_config)["vps_a_egress"]["candidates"]
    if item["tag"] == "VPS-A"
)
assert script_candidate["routing_references"]["total"] == 0

# A profile without a routing section also uses its first outbound by default.
no_routing_config = {
    "outbounds": [
        {"tag": "VPS-A", "protocol": "vless"},
        {"tag": "DIRECT", "protocol": "freedom"},
        {"tag": "BLOCK", "protocol": "blackhole"},
    ]
}
no_routing_candidate = inspect_server_xray_config(no_routing_config)["vps_a_egress"]["candidates"][0]
assert no_routing_candidate["routing_references"] == {
    "outbound_tag": 0, "balancer_tag": 0, "default_outbound": 1, "total": 1
}

# A candidate that is neither routed directly, selected by a balancer, nor
# the implicit default outbound cannot be recorded as the VPS-A path.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state = setup_state(root)
    fake = FakePanel()
    fake.config["routing"]["rules"] = [
        rule for rule in fake.config["routing"]["rules"]
        if rule.get("outboundTag") != "VPS-A"
    ]
    selector = root / "state" / "routing" / "server-profile-selectors.json"
    raw_answers = iter(["1", "YES"])
    raises(
        ServerGuardAPIError,
        select_vps_a_outbound,
        fake.profile_name,
        state_file=state,
        selector_file=selector,
        input_fn=lambda prompt: next(raw_answers),
        api_call_fn=fake,
    )
    assert not selector.exists()
    assert not any(call[0] == "PATCH" for call in fake.calls)

# Server-side inspection is independent from Client Subscription Template proxy
# resolution. VPS-A is selected from real transport outbounds, not from a tag
# named "proxy"; selection is persisted locally and does not PATCH the Panel.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    selector = root / "state" / "routing" / "server-profile-selectors.json"

    raw_answers = iter(["1", "YES"])
    selected = select_vps_a_outbound(
        fake.profile_name,
        state_file=state,
        selector_file=selector,
        input_fn=lambda prompt: next(raw_answers),
        api_call_fn=fake,
    )
    assert selected["mode"] == "SERVER_VPS_A_OUTBOUND_SELECTED"
    assert selected["vps_a_egress"]["status"] == "PASS"
    assert selected["vps_a_egress"]["selected_tag"] == "VPS-A"
    assert selected["vps_a_egress"]["routing_rule_references"] == {
        "outbound_tag": 1, "balancer_tag": 0, "default_outbound": 0, "total": 1
    }
    assert selected["panel_changed"] is False
    assert stat.S_IMODE(selector.stat().st_mode) == 0o600
    assert stat.S_IMODE(selector.parent.stat().st_mode) == 0o700
    saved_selector = load_server_profile_selector(selector)
    assert saved_selector["vps_a_outbound_tag"] == "VPS-A"

    server_report = inspect_server_xray_profile(
        fake.profile_name,
        state_file=state,
        selector_file=selector,
        api_call_fn=fake,
    )
    assert server_report["role"] == "SERVER_NODE_CONFIG_PROFILE"
    assert server_report["proxy_tag_required"] is False
    assert server_report["required_outbounds"]["DIRECT"]["valid"] is True
    assert server_report["required_outbounds"]["BLOCK"]["valid"] is True
    assert server_report["vps_a_egress"]["status"] == "PASS"
    assert server_report["vps_a_egress"]["selected_tag"] == "VPS-A"
    assert not any(item["tag"] == "proxy" for item in server_report["outbounds"])

    # The strict CLI preview path requires a selected VPS-A egress; the public
    # library API remains backward-compatible for non-cascade test callers.
    raises(
        ServerGuardAPIError,
        preview_server_ru_guard,
        fake.profile_name,
        zone_path,
        state_file=state,
        selector_file=root / "state" / "missing-selector.json",
        require_vps_a=True,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    strict_preview = preview_server_ru_guard(
        fake.profile_name,
        zone_path,
        state_file=state,
        selector_file=selector,
        require_vps_a=True,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    assert strict_preview["server_egress"]["vps_a_egress"]["status"] == "PASS"
    assert strict_preview["server_egress"]["vps_a_egress"]["routing_rule_references"] == {
        "outbound_tag": 1, "balancer_tag": 0, "default_outbound": 0, "total": 1
    }
    assert not any(call[0] == "PATCH" for call in fake.calls)

# Duplicate profile names are ambiguous and cannot reach PATCH.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    original_list = fake.__call__

    def duplicate_name_api(panel, method, path, body=None):
        if method == "GET" and path == PROFILE_LIST_PATH:
            response = original_list(panel, method, path, body)
            response["configProfiles"].append({
                "uuid": str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, "duplicate-profile")),
                "name": fake.profile_name,
            })
            return response
        return original_list(panel, method, path, body)

    raises(
        ServerGuardAPIError,
        preview_server_ru_guard,
        fake.profile_name,
        zone_path,
        state_file=state,
        resolver=fake_resolver,
        api_call_fn=duplicate_name_api,
    )
    assert not any(call[0] == "PATCH" for call in fake.calls)

# Explicit confirmation required. Apply writes only config, makes a private
# full-config backup, and the next invocation is idempotent.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    original_config = copy.deepcopy(fake.config)
    raises(
        ServerGuardApplyCancelled,
        apply_server_ru_guard,
        fake.profile_name,
        zone_path,
        confirmed=False,
        state_file=state,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    assert not any(call[0] == "PATCH" for call in fake.calls)

    # A Node binding lost while the plan was being built stops before the PATCH.
    checks = []

    def binding_moves():
        checks.append(len(fake.calls))
        if len(checks) > 1:
            raise server_guard_cli.ServerGuardAPIError("binding moved")

    try:
        approved_apply(
            fake.profile_name, zone_path, confirmed=True, state_file=state,
            backup_dir=root / "moved-backups", resolver=fake_resolver,
            api_call_fn=fake, revalidate=binding_moves,
        )
    except server_guard_cli.ServerGuardAPIError as exc:
        assert "stopped before PATCH" in str(exc) and "binding moved" in str(exc), str(exc)
    else:
        raise AssertionError("moved Node binding did not stop the apply")
    assert len(checks) == 2 and checks[1] > checks[0], checks
    assert not any(call[0] == "PATCH" for call in fake.calls)

    backup_dir = root / "backups"
    applied = approved_apply(
        fake.profile_name,
        zone_path,
        confirmed=True,
        state_file=state,
        backup_dir=backup_dir,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    assert applied["applied"] is True
    assert applied["restart_required"] is True
    assert fake.config["routing"]["rules"][:3] == build_xray_guard_config(
        original_config, source
    )["routing"]["rules"][:3]
    assert original_config["routing"]["rules"] == profile_config()["routing"]["rules"]
    assert fake.config["routing"]["rules"][-1] == {
        "type": "field", "network": "tcp,udp", "outboundTag": "DIRECT"
    }
    assert fake.config["inbounds"] == original_config["inbounds"]
    backup = Path(applied["backup"])
    assert backup.is_file()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup.parent.stat().st_mode) == 0o700
    saved = json.loads(backup.read_text(encoding="utf-8"))
    assert saved["config"] == original_config
    assert "test-token-not-a-real-secret" not in backup.read_text(encoding="utf-8")
    patches_before = len([call for call in fake.calls if call[0] == "PATCH"])
    second = approved_apply(
        fake.profile_name,
        zone_path,
        confirmed=True,
        state_file=state,
        backup_dir=backup_dir,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    patches_after = len([call for call in fake.calls if call[0] == "PATCH"])
    assert second["applied"] is False
    assert second["reason"] == "already_current"
    assert patches_after == patches_before

# Manual edits made in Remnawave after installation are the base for a later Guard apply.
# Preserve user-owned fields, outbounds and custom routing rules instead of restoring an old snapshot.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    manual_inbound = {"tag": "operator-inbound", "protocol": "dokodemo-door", "settings": {"network": "tcp"}}
    manual_outbound = {"tag": "operator-egress", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}}
    manual_rule = {"type": "field", "domain": ["domain:operator-added.example"], "outboundTag": "operator-egress"}
    fake.config["log"]["loglevel"] = "debug"
    fake.config["inbounds"].append(copy.deepcopy(manual_inbound))
    fake.config["outbounds"].append(copy.deepcopy(manual_outbound))
    fake.config["routing"]["rules"].insert(0, copy.deepcopy(manual_rule))
    panel_edit_before_apply = copy.deepcopy(fake.config)
    result = approved_apply(
        fake.profile_name, zone_path, confirmed=True, state_file=state,
        backup_dir=root / "backups", resolver=fake_resolver, api_call_fn=fake,
    )
    assert result["applied"] is True
    assert fake.config["log"] == panel_edit_before_apply["log"]
    assert manual_inbound in fake.config["inbounds"]
    assert manual_outbound in fake.config["outbounds"]
    assert manual_rule in fake.config["routing"]["rules"]
    saved = json.loads(Path(result["backup"]).read_text(encoding="utf-8"))
    assert saved["config"] == panel_edit_before_apply
    assert sum(call[0] == "PATCH" for call in fake.calls) == 1

# If another operator changes the profile after preview, do not overwrite or rollback them.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    fake.concurrent_change_on_second_get = True
    try:
        approved_apply(
            fake.profile_name,
            zone_path,
            confirmed=True,
            state_file=state,
            backup_dir=root / "backups",
            resolver=fake_resolver,
            api_call_fn=fake,
        )
    except ServerGuardAPIError as exc:
        assert "concurrent profile state was preserved" in str(exc)
    else:
        raise AssertionError("concurrent Config Profile edit was overwritten")
    assert fake.concurrent_change_done is True
    assert any(
        rule.get("domain") == ["domain:operator-added.example"]
        for rule in fake.config["routing"]["rules"]
    )
    assert not any(call[0] == "PATCH" for call in fake.calls)

# A timeout after Panel commit is treated as ambiguous; old config is PATCHed back.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    original_config = copy.deepcopy(fake.config)
    fake.fail_after_commit = True
    try:
        approved_apply(
            fake.profile_name,
            zone_path,
            confirmed=True,
            state_file=state,
            backup_dir=root / "backups",
            resolver=fake_resolver,
            api_call_fn=fake,
        )
    except ServerGuardAPIError as exc:
        assert "original Config Profile was restored" in str(exc)
    else:
        raise AssertionError("ambiguous Config Profile PATCH timeout was swallowed")
    assert fake.config == original_config
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 2


# If the ambiguous PATCH commits but the rollback GET is unavailable, do not
# overwrite state without a current read-back/CAS predicate. Preserve the
# recovery backup and surface an incomplete/unknown transaction.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    original_config = copy.deepcopy(fake.config)
    fake.fail_after_commit = True
    fake.fail_profile_read_after_patch = True
    try:
        approved_apply(
            fake.profile_name,
            zone_path,
            confirmed=True,
            state_file=state,
            backup_dir=root / "backups",
            resolver=fake_resolver,
            api_call_fn=fake,
        )
    except ServerGuardAPIError as exc:
        assert "rollback was incomplete" in str(exc)
        assert "refusing a rollback PATCH without a verified current state" in str(exc)
        assert "Recovery backup:" in str(exc)
    else:
        raise AssertionError("ambiguous update with unavailable read-back was reported as restored")
    assert fake.config != original_config
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 1
    assert list((root / "backups").glob("server-ru-guard-*.json"))


# If compensation itself fails, report incomplete rollback and point to recovery backup.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    fake.fail_after_commit = True
    fake.fail_rollback = True
    try:
        approved_apply(
            fake.profile_name,
            zone_path,
            confirmed=True,
            state_file=state,
            backup_dir=root / "backups",
            resolver=fake_resolver,
            api_call_fn=fake,
        )
    except ServerGuardAPIError as exc:
        assert "rollback was incomplete" in str(exc)
        assert "Recovery backup:" in str(exc)
    else:
        raise AssertionError("incomplete Config Profile rollback was swallowed")


# Manual rollback restores the full exact Config Profile snapshot from the
# private pre-apply backup, writes a recovery snapshot of the guarded config,
# and refuses to overwrite later operator changes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    original_config = copy.deepcopy(fake.config)
    backup_dir = root / "backups"
    applied = approved_apply(
        fake.profile_name,
        zone_path,
        confirmed=True,
        state_file=state,
        backup_dir=backup_dir,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    backup_path = applied["backup"]

    listed = list_server_guard_backups(
        fake.profile_name,
        backup_dir=backup_dir,
    )
    assert listed["mode"] == "READ_ONLY_SERVER_GUARD_BACKUPS"
    assert len(listed["backups"]) == 1
    assert listed["backups"][0]["path"] == backup_path
    assert listed["panel_changed"] is False
    listed_by_uuid = list_server_guard_backups(
        fake.profile_uuid,
        backup_dir=backup_dir,
    )
    assert len(listed_by_uuid["backups"]) == 1
    assert listed_by_uuid["backups"][0]["profile"]["uuid"] == fake.profile_uuid
    rollback_preview_by_uuid = preview_server_ru_guard_rollback(
        fake.profile_uuid,
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert rollback_preview_by_uuid["state"] == "READY_TO_ROLLBACK"
    assert rollback_preview_by_uuid["profile"]["uuid"] == fake.profile_uuid

    rollback_preview = preview_server_ru_guard_rollback(
        fake.profile_name,
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert rollback_preview["state"] == "READY_TO_ROLLBACK"
    assert rollback_preview["can_rollback"] is True
    assert rollback_preview["backup"]["path"] == backup_path
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 1

    raises(
        ServerGuardApplyCancelled,
        rollback_server_ru_guard,
        fake.profile_name,
        confirmed=False,
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 1

    restored = rollback_server_ru_guard(
        fake.profile_name,
        confirmed=True,
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert restored["mode"] == "SERVER_XRAY_GUARD_ROLLED_BACK"
    assert restored["rolled_back"] is True
    assert restored["restart_required"] is True
    assert restored["api_response_lost_but_restore_verified"] is False
    assert fake.config == original_config
    assert Path(restored["recovery_backup"]).is_file()
    assert stat.S_IMODE(Path(restored["recovery_backup"]).stat().st_mode) == 0o600
    recovery_doc = json.loads(Path(restored["recovery_backup"]).read_text(encoding="utf-8"))
    assert recovery_doc["kind"] == "server-deployment-xray-ru-guard-recovery"
    assert recovery_doc["config"] != original_config
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 2

    already_restored = preview_server_ru_guard_rollback(
        fake.profile_name,
        backup_path=backup_path,
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert already_restored["state"] == "ALREADY_RESTORED"
    assert already_restored["can_rollback"] is False
    listing_after = list_server_guard_backups(
        fake.profile_name,
        backup_dir=backup_dir,
    )
    assert len(listing_after["backups"]) == 1  # Recovery backups are not auto-selected as Guard backups.

# Manual rollback is fail-closed when the live profile diverges from the
# post-apply checksum, preserving operator edits rather than replacing them.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path = root / "ru.zone"
    write_zone(zone_path)
    state = setup_state(root)
    fake = FakePanel()
    backup_dir = root / "backups"
    applied = approved_apply(
        fake.profile_name,
        zone_path,
        confirmed=True,
        state_file=state,
        backup_dir=backup_dir,
        resolver=fake_resolver,
        api_call_fn=fake,
    )
    fake.config["routing"]["rules"].append({
        "type": "field",
        "domain": ["domain:operator-added-after-guard.example"],
        "outboundTag": "custom-out",
    })
    raises(
        ServerGuardAPIError,
        preview_server_ru_guard_rollback,
        fake.profile_name,
        backup_path=applied["backup"],
        state_file=state,
        backup_dir=backup_dir,
        api_call_fn=fake,
    )
    assert any(
        rule.get("domain") == ["domain:operator-added-after-guard.example"]
        for rule in fake.config["routing"]["rules"]
    )
    assert len([call for call in fake.calls if call[0] == "PATCH"]) == 1

_saved_language = server_guard_cli.os.environ.get("SD_LANGUAGE")
try:
    server_guard_cli.os.environ["SD_LANGUAGE"] = "ru"
    assert server_guard_cli._operator_text("Apply", "Применить") == "Применить"
    server_guard_cli.os.environ["SD_LANGUAGE"] = "en"
    assert server_guard_cli._operator_text("Apply", "Применить") == "Apply"
finally:
    if _saved_language is None:
        server_guard_cli.os.environ.pop("SD_LANGUAGE", None)
    else:
        server_guard_cli.os.environ["SD_LANGUAGE"] = _saved_language

# Direct CLI help is localized and the helper accepts regional Russian locales.
for locale, expected, forbidden in (
    ("ru", "Управление Xray Server RU Guard", "Manage Xray Server RU Guard"),
    ("ru_RU", "Управление Xray Server RU Guard", "Manage Xray Server RU Guard"),
    ("en", "Manage Xray Server RU Guard", "Управление Xray Server RU Guard"),
):
    env = server_guard_cli.os.environ.copy()
    env["SD_LANGUAGE"] = locale
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "server_guard.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

server_guard_cli.os.environ["SD_LANGUAGE"] = "ru_RU"
assert server_guard_cli._operator_text("Apply", "Применить") == "Применить"
# Preview/Apply contract: a confirmation authorizes exactly one plan.
import dataclasses  # noqa: E402

dns_preflight = server_guard_cli.dns_preflight


def dns_world(overrides=None):
    """A resolver whose per-domain answers a test can change after the preview."""
    answers = dict(overrides or {})

    def resolve(domain):
        status, ipv4, ipv6 = answers.get(domain, ("RESOLVED", ("198.18.0.1",), ("2001:db8:ffff::1",)))
        each = status if status != "RESOLVED" else "RESOLVED"
        return dns_preflight.DomainReport(domain, each, each, ipv4, ipv6, status, ())

    return answers, resolve


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone_path, zone6_path = root / "ru.zone", root / "ru6.zone"
    state = setup_state(root)
    real_source = server_guard_cli.load_guard_source(server_guard_cli.DEFAULT_SOURCE_FILE)
    first, second_domain = real_source.allow_domains[:2]

    def scenario(change, expected=server_guard_cli.ServerGuardPlanChanged):
        write_zone(zone_path)
        write_ipv6_zone(zone6_path)
        fake = FakePanel()
        answers, resolve = dns_world()
        kwargs = dict(state_file=state, resolver=resolve, ipv6_zone_path=zone6_path, api_call_fn=fake)
        fingerprint = confirmed_fingerprint(fake.profile_name, zone_path, **kwargs)
        assert fingerprint == confirmed_fingerprint(fake.profile_name, zone_path, **kwargs)
        extra = change(fake, answers) or {}
        try:
            apply_server_ru_guard(
                fake.profile_name, zone_path, confirmed=True, backup_dir=root / "plan-backups",
                **{**kwargs, "expected_fingerprint": fingerprint, **extra},
            )
        except expected:
            pass
        else:
            raise AssertionError(f"stale confirmation was applied: {change.__name__}")
        assert not any(call[0] == "PATCH" for call in fake.calls), change.__name__

    def a_changed(fake, answers):
        answers[first] = ("RESOLVED", ("198.18.0.2",), ("2001:db8:ffff::1",))

    def aaaa_changed(fake, answers):
        answers[first] = ("RESOLVED", ("198.18.0.1",), ("2001:db8:ffff::2",))

    def became_nxdomain(fake, answers):
        answers[first] = ("NXDOMAIN", (), ())

    def became_unverified(fake, answers):
        answers[first] = ("UNVERIFIED", ("198.18.0.1",), ())

    def resolver_gone(fake, answers):
        return {"resolver": lambda domain: dns_preflight.lookup(domain, resolvers=())}

    def recheck_failed(fake, answers):
        zone_path.write_text("not-a-zone\n", encoding="utf-8")

    def ru_zone_changed(fake, answers):
        write_zone(zone_path, count=1101)

    def ru6_zone_changed(fake, answers):
        write_ipv6_zone(zone6_path, count=1101)

    def profile_changed(fake, answers):
        fake.config["routing"]["rules"].insert(0, {"type": "field", "domain": ["domain:new.example"], "outboundTag": "BLOCK"})

    def binding_changed(fake, answers):
        def revalidate():
            raise server_guard_cli.ServerGuardAPIError("Node binding changed")
        return {"revalidate": revalidate}

    def wrong_fingerprint(fake, answers):
        return {"expected_fingerprint": "0" * 64}

    def no_fingerprint(fake, answers):
        return {"expected_fingerprint": None}

    for change in (a_changed, aaaa_changed, became_nxdomain, ru_zone_changed,
                   ru6_zone_changed, profile_changed, wrong_fingerprint):
        scenario(change)
    scenario(became_unverified, ServerGuardError)
    scenario(resolver_gone, ServerGuardError)
    scenario(recheck_failed, ServerGuardError)
    scenario(binding_changed, ServerGuardAPIError)
    scenario(no_fingerprint, server_guard_cli.ServerGuardApplyCancelled)

    def domain_set_changed(fake, answers):
        patcher = patch.object(server_guard_cli, "load_guard_source", return_value=dataclasses.replace(
            real_source, allow_domains=real_source.allow_domains[1:]))
        patcher.start()
        patchers.append(patcher)

    patchers = []
    try:
        scenario(domain_set_changed)
    finally:
        for patcher in patchers:
            patcher.stop()

    # An UNVERIFIED preview cannot be confirmed either.
    write_zone(zone_path)
    write_ipv6_zone(zone6_path)
    fake = FakePanel()
    answers, resolve = dns_world({second_domain: ("UNVERIFIED", (), ())})
    raises(
        ServerGuardError, approved_apply, fake.profile_name, zone_path, confirmed=True,
        state_file=state, resolver=resolve, ipv6_zone_path=zone6_path, api_call_fn=fake,
    )
    assert not any(call[0] == "PATCH" for call in fake.calls)

    # An edit made while the Node binding is rechecked is preserved.
    write_zone(zone_path)
    fake = FakePanel()
    answers, resolve = dns_world()

    rechecks = []

    def edit_during_recheck():
        rechecks.append(1)
        if len(rechecks) == 2:  # the check that runs after the plan was built
            fake.config["log"]["loglevel"] = "error"

    fake_kwargs = dict(state_file=state, resolver=resolve, ipv6_zone_path=zone6_path, api_call_fn=fake)
    fingerprint = confirmed_fingerprint(fake.profile_name, zone_path, **fake_kwargs)
    try:
        apply_server_ru_guard(
            fake.profile_name, zone_path, confirmed=True, expected_fingerprint=fingerprint,
            backup_dir=root / "edit-backups", revalidate=edit_during_recheck, **fake_kwargs,
        )
    except ServerGuardAPIError as exc:
        assert "concurrent profile state was preserved" in str(exc), str(exc)
    else:
        raise AssertionError("edit made during revalidation was overwritten")
    assert fake.config["log"]["loglevel"] == "error"
    assert not any(call[0] == "PATCH" for call in fake.calls)

    # Each confirmed input changes the fingerprint on its own.
    write_zone(zone_path)
    fake = FakePanel()
    plan = server_guard_cli.build_guard_plan(
        {"url": "http://127.0.0.1:3000", "token": "t"}, fake.profile_name, zone_path,
        resolver=dns_world()[1], ipv6_zone_path=zone6_path, api_call_fn=fake,
    )
    report = plan.allow_resolution.dns_reports[0]
    item = dns_preflight.ResolverResult("192.0.2.1", "A", "RESOLVED", 1, ())

    def with_dns(**changes):
        return dataclasses.replace(plan, allow_resolution=dataclasses.replace(plan.allow_resolution, **changes))

    variants = {
        "profile uuid": dataclasses.replace(plan, profile_uuid="x"),
        "profile name": dataclasses.replace(plan, profile_name="x"),
        "before": dataclasses.replace(plan, before_sha256="x"),
        "after": dataclasses.replace(plan, after_sha256="x"),
        "source": dataclasses.replace(plan, source=dataclasses.replace(plan.source, source_sha256="x")),
        "allow domains": dataclasses.replace(plan, source=dataclasses.replace(plan.source, allow_domains=("x",))),
        "ru zone": dataclasses.replace(plan, zone=dataclasses.replace(plan.zone, sha256="x")),
        "ru6 zone": dataclasses.replace(plan, ipv6_zone=None),
        "require vps-a": dataclasses.replace(plan, require_vps_a=True),
        "vps-a status": dataclasses.replace(plan, server_egress={"vps_a_egress": {"status": "x"}}),
        "dns addresses": with_dns(dns_sha256="x"),
        "dns statuses": with_dns(dns_reports=(dataclasses.replace(report, a_status="x"),)),
        "resolvers": with_dns(dns_reports=(
            dataclasses.replace(report, resolver_results=(item,)), *plan.allow_resolution.dns_reports[1:])),
        "overlaps": with_dns(ru_zone_overlaps=(("d", "a", "n", "IPv4"),)),
        "no address": with_dns(apex_without_addresses=("x",)),
        "not found": with_dns(apex_not_found=("x",)),
    }
    for label, variant in variants.items():
        assert variant.fingerprint != plan.fingerprint, label

    # The CLI shows the new plan and needs a new APPLY; only then does it PATCH.
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    real_preview, real_apply = preview_server_ru_guard, apply_server_ru_guard

    def cli(rotations):
        fake = FakePanel()
        answers, resolve = dns_world()
        prompts = []

        def confirm(prompt, word):
            prompts.append(prompt)
            if len(prompts) <= rotations:
                answers[first] = ("RESOLVED", (f"198.18.0.{10 + len(prompts)}",), ())
            assert not any(call[0] == "PATCH" for call in fake.calls)
            return True

        extra = dict(api_call_fn=fake, resolver=resolve)
        screen, errors = Terminal(), io.StringIO()
        with patch.object(server_guard_cli, "preview_server_ru_guard",
                          side_effect=lambda *a, **k: real_preview(*a, **{**k, **extra})), \
                patch.object(server_guard_cli, "apply_server_ru_guard",
                             side_effect=lambda *a, **k: real_apply(*a, **{**k, **extra})), \
                patch.object(server_guard_cli, "_read_ascii_confirmation", side_effect=confirm), \
                patch.dict("os.environ", {"SD_LANGUAGE": "en"}), patch("sys.stdin", Terminal()), \
                patch("sys.stdout", screen), patch("sys.stderr", errors):
            code = server_guard_cli.main([
                "apply", "--profile-name", fake.profile_name, "--ru-zone", str(zone_path),
                "--ru-zone-ipv6", str(zone6_path), "--state-file", str(state),
                "--backup-dir", str(root / "cli-backups"),
            ])
        patches = sum(call[0] == "PATCH" for call in fake.calls)
        return code, len(prompts), patches, screen.getvalue(), errors.getvalue()

    code, prompts, patches, screen, _ = cli(rotations=1)
    assert (code, prompts, patches) == (0, 2, 1), (code, prompts, patches)
    assert "changed after it was confirmed" in screen and "198.18.0.11" in screen
    code, prompts, patches, _, errors = cli(rotations=99)
    assert (code, prompts, patches) == (1, 3, 0), (code, prompts, patches)
    assert "kept changing" in errors

print("Server Xray RU Guard source, DNS, Config Profile and rollback tests passed.")
