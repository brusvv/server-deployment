#!/usr/bin/env python3
"""Read-only, profile-aware post-install acceptance checks.

Exit 0 only when every required automated check passes. MANUAL_REQUIRED is
intentionally non-zero: a human hand-off is not evidence of a configured
Remnawave Config Profile.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    "remnawave-standard": {"remnawave": True, "adapter": False, "protection": False},
    "remnawave-extended": {"remnawave": True, "adapter": True, "protection": False},
    "remnawave-extended-plus": {"remnawave": True, "adapter": True, "protection": True},
    "remnawave-cascade-entry": {"remnawave": False, "adapter": False, "protection": False, "entry": True},
    "remnawave-cascade-exit-panel": {"remnawave": True, "adapter": True, "protection": False},
}
REQUIRED_CONTAINERS = (
    "remnawave-db", "remnawave-redis", "remnawave", "remnawave-nginx",
    "remnawave-subscription-page", "remnanode",
)
HEALTH_REQUIRED = {"remnawave-db", "remnawave-redis", "remnawave"}


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def result(status: str, detail: str) -> dict[str, str]:
    return {"status": status, "detail": detail}


def check_docker() -> dict[str, Any]:
    if not shutil.which("docker"):
        return result("NOT_READY", "Docker CLI is unavailable")
    checks: dict[str, Any] = {}
    for name in REQUIRED_CONTAINERS:
        p = run(["docker", "inspect", "--format",
                 "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}", name])
        if p.returncode:
            checks[name] = result("NOT_READY", "container is missing or cannot be inspected")
            continue
        state, _, health = p.stdout.strip().partition("|")
        if state != "running":
            checks[name] = result("NOT_READY", f"container state is {state or 'unknown'}")
        elif name in HEALTH_REQUIRED and health != "healthy":
            checks[name] = result("NOT_READY", f"health state is {health}; healthy is required")
        else:
            checks[name] = result("PASS", f"running; health={health}")
    return checks


def check_domains(env: dict[str, str]) -> dict[str, Any]:
    names = {
        "PANEL_DOMAIN": env.get("PANEL_DOMAIN", ""),
        "SUBSCRIPTION_DOMAIN": env.get("SUBSCRIPTION_DOMAIN", env.get("SUB_DOMAIN", "")),
        "SELFSTEAL_DOMAIN": env.get("SELFSTEAL_DOMAIN", ""),
    }
    checks: dict[str, Any] = {}
    for key, domain in names.items():
        if not domain:
            checks[key] = result("NOT_READY", "required domain is not configured")
            continue
        try:
            socket.getaddrinfo(domain, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            checks[key] = result("NOT_READY", f"{domain} does not resolve: {exc}")
        else:
            checks[key] = result("PASS", f"{domain} resolves")
    return checks


def check_protection() -> dict[str, Any]:
    manager = ROOT / "lib/routing/protection_manager.py"
    p = run([sys.executable, str(manager), "status"])
    if p.returncode:
        return result("NOT_READY", f"Routing & Protection status command failed: {p.stderr.strip()}")
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        return result("NOT_READY", "Routing & Protection returned invalid JSON")
    client = data.get("client_whitelist", {})
    server = data.get("server_xray_guard", {})
    nft = data.get("nftables_guard", {})
    journal = data.get("extended_plus_journal", {})
    checks = {
        "ru_zone": result("PASS" if data.get("ru_zone", {}).get("status") == "PASS" else "NOT_READY",
                          str(data.get("ru_zone", {}).get("status", "missing"))),
        "client_manifest": result("PASS" if client.get("manifest") == "PASS" else "NOT_READY",
                                  str(client.get("manifest", "missing"))),
        "client_dlc_checkout": result("PASS" if client.get("dlc_checkout") == "PASS" else "NOT_READY",
                                      str(client.get("dlc_checkout", "missing"))),
        "client_artifact": result("PASS" if isinstance(client.get("generated_artifact"), dict)
                                  and client["generated_artifact"].get("status") == "PASS" else "NOT_READY",
                                  str(client.get("generated_artifact", {}).get("status", "missing"))),
        "client_api_token": result("PASS" if isinstance(client.get("api_credentials"), dict)
                                   and client["api_credentials"].get("status") == "PRESENT" else "NOT_READY",
                                   str(client.get("api_credentials", {}).get("status", "missing"))),
        "server_guard_source": result("PASS" if server.get("source") == "PASS" else "NOT_READY",
                                      str(server.get("source", "missing"))),
        "server_guard_api_token": result("PASS" if isinstance(server.get("panel_api_token"), dict)
                                         and server["panel_api_token"].get("status") == "PRESENT" else "NOT_READY",
                                         str(server.get("panel_api_token", "missing"))),
        "nftables_guard": result("PASS" if nft.get("status") == "PASS" and nft.get("table_owned") is True
                                and nft.get("table_exists") is True else "NOT_READY",
                                f"status={nft.get('status')}; owned={nft.get('table_owned')}; exists={nft.get('table_exists')}"),
        "extended_plus_journal": result("PASS" if journal.get("status") == "APPLIED" else "NOT_READY",
                                        str(journal.get("status", "missing"))),
    }
    # A PASS here proves local prerequisites/state only. It does not prove live
    # client traffic, remote API behavior, reboot persistence or IPv4 packet policy.
    return checks



def _parse_services_env(path: Path) -> dict[str, str]:
    """Read only simple KEY=value settings; never execute the shell file."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("config/services.env is missing or is not a regular file")
    pattern = re.compile(r"""^\s*([A-Za-z][A-Za-z0-9_]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$""")
    values: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = pattern.match(line)
        if not match:
            raise ValueError(f"unsupported services.env syntax at line {number}")
        key = match.group(1)
        if key in values:
            raise ValueError(f"duplicate {key} setting in services.env at line {number}")
        values[key] = next((value for value in match.groups()[1:] if value is not None), "")
    return values


def check_network_adapter(
    root: Path = ROOT,
    runner=run,
) -> dict[str, str]:
    """Accept the optional proxy adapter only after durable SNI + live Xray evidence."""
    root = Path(root)
    services_env = root / "config" / "services.env"
    try:
        values = _parse_services_env(services_env)
        mtproxyl_dir = Path(values.get("MTProxyL_DIR", "/opt/mtproxyl"))
        if not mtproxyl_dir.is_absolute():
            raise ValueError("MTProxyL_DIR must be absolute")
        mtproxyl_cli = mtproxyl_dir / "mtproxyl.sh"
        settings = Path(values.get("MTPROXYL_SETTINGS", str(mtproxyl_dir / "settings.conf")))
        haproxy_config = Path(values.get("HAPROXY_CONFIG", str(mtproxyl_dir / "haproxy-custom.cfg")))
        haproxy_bin = Path(values.get("HAPROXY_BIN", "/opt/mtproxyl-haproxy/sbin/haproxy"))
        service = values.get("HAPROXY_SERVICE", "mtproxyl-haproxy.service")
        if any(not path.is_absolute() for path in (settings, haproxy_config, haproxy_bin)):
            raise ValueError("MTProxyL settings, HAProxy config and binary paths must be absolute")
        if not service:
            raise ValueError("HAPROXY_SERVICE is empty")
    except (OSError, UnicodeError, ValueError) as exc:
        return result("NOT_READY", f"could not safely read proxy configuration: {exc}")

    paths = (mtproxyl_cli, settings, haproxy_bin, haproxy_config)
    present = tuple(path.exists() or path.is_symlink() for path in paths)
    if not any(present):
        send_proxy = values.get("XRAY_SEND_PROXY", "0")
        accept_confirmed = values.get("XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED", "0")
        if send_proxy != "0" or accept_confirmed != "0":
            return result("NOT_READY", "proxy stack is absent but Xray PROXY guard flags are not both OFF")
        return result("SKIPPED", "optional MTProxyL/HAProxy proxy stack is not installed and Xray PROXY guard flags are OFF")
    if not all(present):
        return result("NOT_READY", "partial MTProxyL/HAProxy footprint; inspect and resume recovery before acceptance")

    for path in paths:
        if path.is_symlink() or not path.is_file():
            return result("NOT_READY", f"proxy component path is not a regular non-symlink file: {path}")
    if not os.access(mtproxyl_cli, os.X_OK) or not os.access(haproxy_bin, os.X_OK):
        return result("NOT_READY", "MTProxyL CLI or HAProxy binary is not executable")

    manager = root / "lib" / "haproxy_bootstrap_manager.py"
    if manager.is_symlink() or not manager.is_file():
        return result("NOT_READY", "SNI bootstrap lifecycle manager is missing or unsafe")
    manager_result = runner([
        sys.executable, str(manager),
        "--services-env", str(services_env),
        "--config", str(haproxy_config),
        "--service", service,
        "status", "--json",
    ])
    if manager_result.returncode != 0:
        return result("NOT_READY", "SNI bootstrap lifecycle status could not be inspected")
    try:
        status = json.loads(manager_result.stdout)
    except (TypeError, json.JSONDecodeError):
        return result("NOT_READY", "SNI bootstrap lifecycle returned invalid JSON")
    if not isinstance(status, dict):
        return result("NOT_READY", "SNI bootstrap lifecycle result is not an object")

    required_true = ("managed_block", "marker_valid", "service_active", "unit_identity_verified", "listener_unit_verified")
    if status.get("state") != "ACTIVE" or any(status.get(key) is not True for key in required_true):
        return result("NOT_READY", f"SNI bootstrap lifecycle is not independently ACTIVE ({status.get('state', 'UNKNOWN')})")
    if status.get("xray_send_proxy") != "1" or status.get("xray_accept_proxy_protocol_confirmed") != "1":
        return result("NOT_READY", "PROXY protocol guard flags are not both confirmed")

    host = values.get("XRAY_LOOPBACK_HOST", "127.0.0.1")
    port_text = values.get("XRAY_LOOPBACK_PORT", "1443")
    process_hint = values.get("XRAY_LISTENER_PROCESS_HINT", "rw-core")
    if not isinstance(port_text, str) or re.fullmatch(r"[0-9]{1,5}", port_text) is None:
        return result("NOT_READY", "XRAY_LOOPBACK_PORT is not a canonical TCP port")
    port = int(port_text, 10)
    if host != "127.0.0.1" or not 1 <= port <= 65535 or not process_hint:
        return result("NOT_READY", "Xray adapter target is not the expected loopback endpoint")

    listener = runner(["ss", "-H", "-lntp", f"( sport = :{port} )"])
    if listener.returncode != 0:
        return result("NOT_READY", "could not inspect the live Xray loopback listener")
    output = listener.stdout or ""
    expected_owner = f'users:(("{process_hint}",pid='
    if f"{host}:{port}" not in output or expected_owner not in output:
        return result("NOT_READY", f"live Xray listener {host}:{port} with process {process_hint} is not verified")
    return result("PASS", "SNI lifecycle ACTIVE, PROXY flags confirmed, HAProxy listener owned by its service, and live Xray loopback listener verified")


def evaluate(profile: str, env: dict[str, str] | None = None) -> dict[str, Any]:
    if profile not in PROFILES:
        raise ValueError(f"unsupported profile: {profile}")
    env = dict(os.environ if env is None else env)
    spec = PROFILES[profile]
    checks: dict[str, Any] = {}
    if spec.get("entry"):
        for command in ("ss", "nft", "curl", "git", "python3"):
            checks[f"host_tool:{command}"] = result(
                "PASS" if shutil.which(command) else "NOT_READY",
                "available" if shutil.which(command) else "not found",
            )
    if spec["remnawave"]:
        checks["remnawave_containers"] = check_docker()
        checks["required_domains"] = check_domains(env)
    if spec["adapter"]:
        checks["network_adapter"] = check_network_adapter(ROOT, run)
    if spec["protection"]:
        checks["routing_protection"] = check_protection()

    def flatten(value: Any):
        if isinstance(value, dict):
            if "status" in value:
                yield value["status"]
            else:
                for nested in value.values():
                    yield from flatten(nested)
    statuses = list(flatten(checks))
    # SKIPPED is valid only for optional components that are genuinely absent.
    # A partial proxy footprint or inactive hand-off remains NOT_READY.
    overall = "PASS" if statuses and all(s in {"PASS", "SKIPPED"} for s in statuses) else "NOT_READY"
    return {
        "mode": "READ_ONLY_PROFILE_ACCEPTANCE",
        "profile": profile,
        "overall": overall,
        "checks": checks,
        "limitations": [
            "No configuration, service, firewall, Panel or subscription state is modified.",
            "PASS covers only the automated local checks listed; it is not proof of live client traffic, reboot persistence, IPv4 packet policy or external reachability.",
            "For Extended, Extended+ and Cascade Exit, an absent optional MTProxyL/HAProxy stack is SKIPPED; an installed stack requires persisted SNI lifecycle ACTIVE state, confirmed PROXY flags, an HAProxy listener owned by its systemd unit, and a live 127.0.0.1 Xray listener. A stored-profile API inspection alone is insufficient.",
            "Extended+ protection checks verify local readiness and journal completion; they do not exercise real client traffic.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=tuple(PROFILES))
    args = parser.parse_args()
    report = evaluate(args.profile)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["overall"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
