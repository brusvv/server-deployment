#!/usr/bin/env python3
"""Read-only, bounded host overview snapshot for management CLI/TUI.

This first slice deliberately reports only host facts it can prove locally.
Subsystems without structured inspector contracts remain UNKNOWN; file presence
is never promoted to a health or ownership claim.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import platform
import subprocess
import sys
from typing import Any

SCHEMA_VERSION = 1
COMMAND_TIMEOUT_SECONDS = 2.0


def _read_os_release(path: pathlib.Path = pathlib.Path("/etc/os-release")) -> str | None:
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            if raw.startswith("PRETTY_NAME="):
                value = raw.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    value = value[1:-1]
                return value or None
    except (OSError, UnicodeError):
        pass
    return None


def _uptime_seconds(path: pathlib.Path = pathlib.Path("/proc/uptime")) -> int | None:
    try:
        value = path.read_text(encoding="ascii").split()[0]
        return max(0, int(float(value)))
    except (OSError, UnicodeError, ValueError, IndexError):
        return None


def _command_version(argv: list[str]) -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(
            argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False, timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return None, "command_not_installed"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "execution_error"
    if result.returncode:
        return None, "command_failed"
    value = (result.stdout or "").strip().splitlines()
    return (value[0] if value else "available"), None


def _component(
    component_id: str,
    observed_state: str,
    health: str,
    evidence: list[str],
    warnings: list[str] | None = None,
    ownership_state: str = "UNKNOWN",
) -> dict[str, Any]:
    return {
        "component_id": component_id,
        "desired_state": "UNKNOWN",
        "observed_state": observed_state,
        "ownership_state": ownership_state,
        "health": health,
        "evidence": evidence,
        "warnings": warnings or [],
        "last_operation_id": None,
    }


def build_snapshot(
    *,
    os_release_path: pathlib.Path = pathlib.Path("/etc/os-release"),
    uptime_path: pathlib.Path = pathlib.Path("/proc/uptime"),
    systemd_runtime_path: pathlib.Path = pathlib.Path("/run/systemd/system"),
    command_runner=_command_version,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    hostname = platform.node() or None
    systemd_active = systemd_runtime_path.is_dir()
    docker_version, docker_error = command_runner(["docker", "info", "--format", "{{.ServerVersion}}"])
    compose_version, compose_error = command_runner(["docker", "compose", "version", "--short"])

    components = [
        _component(
            "host.systemd",
            "ACTIVE" if systemd_active else "INACTIVE",
            "HEALTHY" if systemd_active else "DEGRADED",
            ["/run/systemd/system" if systemd_active else "systemd runtime directory absent"],
            [] if systemd_active else ["systemd_runtime_not_detected"],
        ),
        _component(
            "runtime.docker",
            "ACTIVE" if docker_version else ("INACTIVE" if docker_error == "command_not_installed" else "UNKNOWN"),
            "HEALTHY" if docker_version else "UNKNOWN",
            [f"docker_server_version:{docker_version}"] if docker_version else [],
            [] if docker_version else [f"docker_{docker_error or 'unavailable'}"],
        ),
        _component(
            "runtime.docker_compose",
            "ACTIVE" if compose_version else ("INACTIVE" if compose_error == "command_not_installed" else "UNKNOWN"),
            "HEALTHY" if compose_version else "UNKNOWN",
            [f"docker_compose_version:{compose_version}"] if compose_version else [],
            [] if compose_version else [f"docker_compose_{compose_error or 'unavailable'}"],
        ),
        _component(
            "remnawave.compose",
            "UNKNOWN",
            "UNKNOWN",
            [],
            ["compose_project_health_not_yet_provided_by_a_structured_inspector"],
        ),
        _component(
            "ingress",
            "UNKNOWN",
            "UNKNOWN",
            [],
            ["ingress_inspector_aggregation_not_yet_implemented"],
        ),
        _component(
            "protection",
            "UNKNOWN",
            "UNKNOWN",
            [],
            ["protection_inspector_aggregation_not_yet_implemented"],
        ),
    ]

    warnings = [
        "overview_v1_is_partial; UNKNOWN_components_are_not_assumed_healthy_or_owned",
    ]
    if not systemd_active:
        warnings.append("systemd_runtime_not_detected")
    if not docker_version:
        warnings.append(f"docker_{docker_error or 'unavailable'}")
    if not compose_version:
        warnings.append(f"docker_compose_{compose_error or 'unavailable'}")

    # A partial overview cannot claim overall HEALTHY while key inspectors are
    # not yet composed. Keep the aggregate explicitly UNKNOWN for this slice.
    timestamp = now or dt.datetime.now(dt.timezone.utc)
    if timestamp.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return {
        "schema_version": SCHEMA_VERSION,
        "action_id": "system.overview.inspect",
        "generated_at": timestamp.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": "UNKNOWN",
        "host": {
            "hostname": hostname,
            "os": _read_os_release(os_release_path),
            "kernel": platform.release() or None,
            "uptime_seconds": _uptime_seconds(uptime_path),
        },
        "installation": {
            "profile": None,
            "version": None,
            "installation_id": None,
        },
        "components": components,
        "warnings": warnings,
        "errors": [],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only management overview")
    parser.add_argument("--json", action="store_true", help="emit one JSON snapshot")
    args = parser.parse_args(argv)
    if not args.json:
        parser.error("--json is required")
    try:
        snapshot = build_snapshot()
    except Exception as exc:  # defensive boundary: return machine-readable failure
        snapshot = {
            "schema_version": SCHEMA_VERSION,
            "action_id": "system.overview.inspect",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
            "status": "UNKNOWN",
            "host": {"hostname": None, "os": None, "kernel": None, "uptime_seconds": None},
            "installation": {"profile": None, "version": None, "installation_id": None},
            "components": [],
            "warnings": [],
            "errors": [f"overview_provider_error:{type(exc).__name__}"],
        }
    json.dump(snapshot, sys.stdout, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
