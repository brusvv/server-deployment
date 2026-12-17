#!/usr/bin/env python3
"""Read-only, bounded host overview snapshot for management CLI/TUI.

This read-only provider composes bounded local inspectors into one typed snapshot.
Subsystems without sufficient structured evidence remain UNKNOWN; file presence
is never promoted to a health or ownership claim.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import platform
import subprocess
import os
import sys
from typing import Any

SCHEMA_VERSION = 1
COMMAND_TIMEOUT_SECONDS = 2.0
INSPECTOR_TIMEOUT_SECONDS = 4.0
ROOT = pathlib.Path(__file__).resolve().parents[1]
REMNAWAVE_CONTAINERS = {
    "remnawave-db": True,
    "remnawave-redis": True,
    "remnawave": True,
    "remnawave-nginx": False,
    "remnawave-subscription-page": False,
    "remnanode": False,
}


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
    value = (result.stdout or "").strip()
    return (value if value else "available"), None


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



def _run_json_command(argv: list[str], timeout: float = INSPECTOR_TIMEOUT_SECONDS) -> tuple[dict[str, Any] | None, str | None]:
    try:
        result = subprocess.run(
            argv, cwd=ROOT, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False, timeout=timeout,
        )
    except FileNotFoundError:
        return None, "command_not_installed"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "execution_error"
    if result.returncode:
        return None, "command_failed"
    try:
        value = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError):
        return None, "invalid_json"
    return (value, None) if isinstance(value, dict) else (None, "invalid_json")


def _run_json_report(argv: list[str], timeout: float = INSPECTOR_TIMEOUT_SECONDS) -> tuple[dict[str, Any] | None, str | None]:
    """Read a JSON report whose documented BLOCKED result may exit with code 1."""
    try:
        result = subprocess.run(
            argv, cwd=ROOT, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False, timeout=timeout,
        )
    except FileNotFoundError:
        return None, "command_not_installed"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError:
        return None, "execution_error"
    if result.returncode not in {0, 1}:
        return None, "command_failed"
    try:
        value = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError):
        return None, "invalid_json"
    return (value, None) if isinstance(value, dict) else (None, "invalid_json")


def _remnawave_compose_probe(command_runner) -> tuple[dict[str, Any], dict[str, Any] | None]:
    output, error = command_runner([
        "docker", "ps", "-a", "--filter", "label=com.docker.compose.project",
        "--format", "{{json .}}",
    ])
    if error:
        return _component(
            "remnawave.compose", "UNKNOWN", "UNKNOWN", [],
            [f"compose_container_probe_{error}"],
        ), None

    containers: dict[str, dict[str, str]] = {}
    try:
        for line in (output or "").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                continue
            name = str(row.get("Names") or "").lstrip("/")
            if name in REMNAWAVE_CONTAINERS:
                containers[name] = {
                    "state": str(row.get("State") or "").lower(),
                    "status": str(row.get("Status") or "").lower(),
                }
    except (TypeError, json.JSONDecodeError):
        return _component(
            "remnawave.compose", "UNKNOWN", "UNKNOWN", [],
            ["compose_container_probe_invalid_json"],
        ), None

    if not containers:
        return _component(
            "remnawave.compose", "UNKNOWN", "UNKNOWN", [],
            ["known_remnawave_compose_containers_not_detected"],
        ), {"detected": 0, "expected": len(REMNAWAVE_CONTAINERS)}

    missing = sorted(set(REMNAWAVE_CONTAINERS) - set(containers))
    stopped = sorted(name for name, row in containers.items() if row["state"] != "running")
    unhealthy = sorted(
        name for name, row in containers.items()
        if REMNAWAVE_CONTAINERS[name] and "(unhealthy)" in row["status"]
    )
    health_unknown = sorted(
        name for name, row in containers.items()
        if REMNAWAVE_CONTAINERS[name]
        and "(healthy)" not in row["status"]
        and "(unhealthy)" not in row["status"]
    )
    evidence = [
        f"compose_container:{name}:{row['state'] or 'unknown'}"
        for name, row in sorted(containers.items())
    ]
    warnings = []
    if missing:
        warnings.append("remnawave_compose_containers_missing:" + ",".join(missing))
    if stopped:
        warnings.append("remnawave_compose_containers_not_running:" + ",".join(stopped))
    if unhealthy:
        warnings.append("remnawave_compose_health_unhealthy:" + ",".join(unhealthy))
    if health_unknown:
        warnings.append("remnawave_compose_health_unknown:" + ",".join(health_unknown))

    complete = not missing
    running = not stopped
    observed = "ACTIVE" if complete and running else "DEGRADED"
    if stopped or unhealthy:
        health = "DEGRADED"
    elif complete and running and not health_unknown:
        health = "HEALTHY"
    else:
        health = "UNKNOWN"
    return _component("remnawave.compose", observed, health, evidence, warnings), {
        "detected": len(containers), "expected": len(REMNAWAVE_CONTAINERS),
        "missing": missing, "stopped": stopped, "unhealthy": unhealthy,
        "health_unknown": health_unknown,
    }


def _haproxy_bootstrap_probe(runner=_run_json_command) -> tuple[dict[str, Any], dict[str, Any] | None]:
    services_env = ROOT / "config" / "services.env"
    config = os.environ.get("HAPROXY_CONFIG", "/opt/mtproxyl/haproxy-custom.cfg")
    service = os.environ.get("HAPROXY_SERVICE", "mtproxyl-haproxy.service")
    payload, error = runner([
        sys.executable, str(ROOT / "lib" / "haproxy_bootstrap_manager.py"),
        "--services-env", str(services_env), "--config", config,
        "--service", service, "status", "--json",
    ])
    if error:
        return _component(
            "ingress.haproxy_bootstrap", "UNKNOWN", "UNKNOWN", [],
            [f"haproxy_bootstrap_inspector_{error}"],
        ), None
    state = str(payload.get("state") or "UNKNOWN").upper()
    observed = {"ACTIVE": "ACTIVE", "OFF": "INACTIVE", "DEGRADED": "DEGRADED", "CONFLICT": "CONFLICT"}.get(state, "UNKNOWN")
    health = {"ACTIVE": "HEALTHY", "OFF": "UNKNOWN", "DEGRADED": "DEGRADED", "CONFLICT": "DEGRADED"}.get(state, "UNKNOWN")
    evidence = [
        f"bootstrap_state:{state}",
        f"managed_block:{bool(payload.get('managed_block'))}",
        f"listener_present:{bool(payload.get('listener_present'))}",
        f"service_active:{bool(payload.get('service_active'))}",
    ]
    warnings = [str(item) for item in payload.get("details", []) if isinstance(item, str)]
    return _component("ingress.haproxy_bootstrap", observed, health, evidence, warnings), {
        "state": state,
        "bootstrap_port": payload.get("bootstrap_port"),
        "managed_block": payload.get("managed_block"),
        "listener_present": payload.get("listener_present"),
        "service_active": payload.get("service_active"),
    }


def _mtproxyl_runtime_probe(runner=_run_json_report) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Compose the MTProxyL native shared-WEB runtime inspector without asserting provider ownership."""
    settings = os.environ.get("MTPROXYL_SETTINGS", "/opt/mtproxyl/settings.conf")
    config = os.environ.get("HAPROXY_CONFIG", "/opt/mtproxyl/haproxy-custom.cfg")
    service = os.environ.get("HAPROXY_SERVICE", "mtproxyl-haproxy.service")
    binary = os.environ.get("HAPROXY_BIN", "/opt/mtproxyl-haproxy/sbin/haproxy")
    public_port = os.environ.get("PUBLIC_HTTPS_PORT", "443")
    if not public_port.isdigit() or not 1 <= int(public_port) <= 65535:
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          ["mtproxyl_runtime_invalid_public_port"]), None
    payload, error = runner([
        sys.executable, str(ROOT / "checks" / "mtproxyl-runtime-inspect.py"),
        "--settings", settings, "--config", config, "--service", service,
        "--binary", binary, "--target-public-port", public_port, "--json",
    ], timeout=INSPECTOR_TIMEOUT_SECONDS)
    if error:
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          [f"mtproxyl_runtime_inspector_{error}"]), None
    if payload.get("schema_version") != 1 or payload.get("inspector") != "mtproxyl.runtime.inspect":
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          ["mtproxyl_runtime_inspector_contract_mismatch"]), None
    counts = payload.get("counts")
    checks = payload.get("checks")
    if not isinstance(counts, dict) or not isinstance(checks, list):
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          ["mtproxyl_runtime_inspector_payload_invalid"]), None
    try:
        raw_counts = [counts.get(level, 0) for level in ("PASS", "WARN", "BLOCK")]
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 0
               for value in raw_counts):
            raise ValueError("invalid count values")
        passed, warned, blocked = raw_counts
        observed_counts = {"PASS": 0, "WARN": 0, "BLOCK": 0}
        for check in checks:
            if not isinstance(check, dict) or check.get("level") not in observed_counts:
                raise ValueError("invalid check record")
            observed_counts[check["level"]] += 1
        if observed_counts != counts or passed + warned + blocked != len(checks):
            raise ValueError("counts do not match check records")
    except (TypeError, ValueError):
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          ["mtproxyl_runtime_inspector_counts_invalid"]), None
    state = str(payload.get("status", "UNKNOWN")).upper()
    expected_state = "BLOCKED" if blocked else ("READY WITH WARNINGS" if warned else "READY")
    if state not in {"READY", "READY WITH WARNINGS", "BLOCKED"} or state != expected_state:
        return _component("ingress.mtproxyl_runtime", "UNKNOWN", "UNKNOWN", [],
                          ["mtproxyl_runtime_inspector_status_invalid"]), None
    observed = "ACTIVE" if state != "BLOCKED" else "DEGRADED"
    health = "HEALTHY" if state == "READY" else ("DEGRADED" if state == "BLOCKED" else "UNKNOWN")
    evidence = [f"runtime_inspector:{state}", f"checks_pass:{passed}",
                f"checks_warn:{warned}", f"checks_block:{blocked}"]
    warnings = ["runtime_inspector_is_specific_to_mtproxyl_native_shared_web_topology"]
    if warned:
        warnings.append(f"mtproxyl_runtime_warnings:{warned}")
    if blocked:
        warnings.append(f"mtproxyl_runtime_blocked_checks:{blocked}")
    summary = {"status": state, "counts": {"PASS": passed, "WARN": warned, "BLOCK": blocked},
               "checks": checks}
    return _component("ingress.mtproxyl_runtime", observed, health, evidence, warnings), summary


def _protection_readiness_probe(runner=_run_json_command) -> tuple[dict[str, Any] | None, str | None]:
    payload, error = runner([
        sys.executable, str(ROOT / "lib" / "routing" / "protection_manager.py"), "status",
    ])
    if error:
        return None, error
    return payload, None



def _ownership_ledger_probe(store_factory=None) -> tuple[dict[str, Any], dict[str, Any]]:
    library = str(ROOT / "lib")
    if library not in sys.path:
        sys.path.insert(0, library)
    try:
        from ownership.store import LedgerNotFoundError, LedgerStoreError, OwnershipLedgerStore
        store = store_factory() if store_factory is not None else OwnershipLedgerStore()
        document, _digest = store.load()
    except LedgerNotFoundError:
        return _component(
            "ownership.ledger", "MISSING", "UNKNOWN", [],
            ["ownership_ledger_not_initialized; no_automatic_initialization_or_adoption"],
        ), {"state": "MISSING", "resource_count": None}
    except LedgerStoreError as exc:
        return _component(
            "ownership.ledger", "UNKNOWN", "DEGRADED", [],
            [f"ownership_ledger_unavailable_or_untrusted:{type(exc).__name__}"],
        ), {"state": "UNAVAILABLE", "error_type": type(exc).__name__}
    except Exception as exc:
        return _component(
            "ownership.ledger", "UNKNOWN", "UNKNOWN", [],
            [f"ownership_ledger_probe_failed:{type(exc).__name__}"],
        ), {"state": "UNKNOWN", "error_type": type(exc).__name__}

    resources = document.get("resources")
    resource_count = len(resources) if isinstance(resources, list) else 0
    return _component(
        "ownership.ledger", "ACTIVE", "HEALTHY",
        [f"validated_resource_records:{resource_count}"],
        ["ledger_validity_does_not_attest_live_resource_state"],
    ), {"state": "VALID", "resource_count": resource_count}


def build_snapshot(
    *,
    os_release_path: pathlib.Path = pathlib.Path("/etc/os-release"),
    uptime_path: pathlib.Path = pathlib.Path("/proc/uptime"),
    systemd_runtime_path: pathlib.Path = pathlib.Path("/run/systemd/system"),
    command_runner=_command_version,
    inspector_runner=None,
    mtproxyl_runner=None,
    ownership_probe=_ownership_ledger_probe,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    inspector_runner = inspector_runner or _run_json_command
    mtproxyl_runner = mtproxyl_runner or _run_json_report
    hostname = platform.node() or None
    systemd_active = systemd_runtime_path.is_dir()
    docker_version, docker_error = command_runner(["docker", "info", "--format", "{{.ServerVersion}}"])
    compose_version, compose_error = command_runner(["docker", "compose", "version", "--short"])
    remnawave_component, remnawave_summary = (
        _remnawave_compose_probe(command_runner) if docker_version else (
            _component("remnawave.compose", "UNKNOWN", "UNKNOWN", [], ["docker_daemon_unavailable"]),
            None,
        )
    )
    bootstrap_component, bootstrap_summary = _haproxy_bootstrap_probe(inspector_runner)
    mtproxyl_component, mtproxyl_summary = _mtproxyl_runtime_probe(mtproxyl_runner)
    protection_payload, protection_error = _protection_readiness_probe(inspector_runner)
    ownership_component, ownership_summary = ownership_probe()

    protection_evidence = []
    protection_warnings = ["readiness_report_is_not_proof_of_enforced_protection"]
    protection_summary = None
    if protection_payload is not None:
        protection_summary = {}
        for key in ("ru_zone", "client_whitelist", "server_xray_guard", "nftables_guard"):
            section = protection_payload.get(key)
            if isinstance(section, dict):
                if key == "client_whitelist":
                    api = section.get("api_credentials")
                    protection_summary[key] = {
                        "manifest": section.get("manifest"),
                        "dlc_checkout": section.get("dlc_checkout"),
                        "generated_artifact": section.get("generated_artifact"),
                        "api_credentials": api.get("status") if isinstance(api, dict) else api,
                    }
                elif key == "server_xray_guard":
                    api = section.get("panel_api_token")
                    protection_summary[key] = {
                        "source": section.get("source"),
                        "panel_api_token": api.get("status") if isinstance(api, dict) else api,
                    }
                else:
                    protection_summary[key] = {
                        field: section.get(field)
                        for field in ("status", "table_exists", "table_owned")
                        if field in section
                    }
                status_value = section.get("status")
                if status_value is None and key == "client_whitelist":
                    status_value = section.get("manifest")
                if status_value is not None:
                    protection_evidence.append(f"{key}:{status_value}")
        protection_warnings.append("protection_readiness_only; enforcement_state_not_asserted")
    else:
        protection_warnings.append(f"protection_readiness_inspector_{protection_error or 'unavailable'}")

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
        remnawave_component,
        bootstrap_component,
        mtproxyl_component,
        _component(
            "ingress",
            "UNKNOWN",
            "UNKNOWN",
            [],
            ["overall_ingress_topology_not_yet_aggregated; bootstrap_and_mtproxyl_runtime_are_separate_modes"],
        ),
        _component(
            "protection",
            "UNKNOWN",
            "UNKNOWN",
            protection_evidence,
            protection_warnings,
        ),
        ownership_component,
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
        "inspections": {
            "remnawave_compose": remnawave_summary,
            "haproxy_bootstrap": bootstrap_summary,
            "mtproxyl_runtime": mtproxyl_summary,
            "protection_readiness": protection_summary,
            "ownership_ledger": ownership_summary,
        },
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
