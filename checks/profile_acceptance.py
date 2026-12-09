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
        checks["network_adapter"] = result(
            "MANUAL_REQUIRED",
            "the installer offers an optional GET-only Config Profile inspection when the API token is configured; "
            "this acceptance command does not persist the selection or prove the Node loaded it, so verify the live listener",
        )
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
    overall = "PASS" if statuses and all(s == "PASS" for s in statuses) else "NOT_READY"
    return {
        "mode": "READ_ONLY_PROFILE_ACCEPTANCE",
        "profile": profile,
        "overall": overall,
        "checks": checks,
        "limitations": [
            "No configuration, service, firewall, Panel or subscription state is modified.",
            "PASS covers only the automated local checks listed; it is not proof of live client traffic, reboot persistence, IPv4 packet policy or external reachability.",
            "Extended, Extended+ and Cascade Exit remain NOT_READY until the Network Adapter runtime hand-off is independently completed and verified; a stored-profile API inspection alone is insufficient.",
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
