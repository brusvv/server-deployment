#!/usr/bin/env python3
"""Read-only, provider-neutral discovery of HAProxy units and TCP listeners.

Discovery is evidence collection only: it never selects/adopts a provider,
changes a service, edits configuration, or transfers a public listener.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ipaddress
import pathlib
import re
import subprocess
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.ingress.provider_contract import assess_providers
from lib.ingress.runtime_evidence import assess_mtproxyl_runtime_report

SCHEMA_VERSION = 1
PROPERTY_NAMES = ("LoadState", "ActiveState", "SubState", "MainPID", "ExecStart", "ControlGroup")
UNIT_RE = re.compile(r"^[A-Za-z0-9_.@:-]*haproxy[A-Za-z0-9_.@:-]*\.service$", re.I)
PID_RE = re.compile(r"\bpid=(\d+)\b")
PROCESS_RE = re.compile(r'users:\(\("([^"]+)"')


def parse_properties(output: str) -> dict[str, str]:
    result = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def parse_units(output: str) -> list[str]:
    units = []
    for line in output.splitlines():
        fields = line.split()
        if fields and UNIT_RE.fullmatch(fields[0]) and fields[0] not in units:
            units.append(fields[0])
    return sorted(units)


def cgroup_memberships(text: str) -> set[str]:
    paths = set()
    for line in text.splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3 and fields[2].startswith("/"):
            paths.add(fields[2].rstrip("/") or "/")
    return paths


def extract_execstart_paths(exec_start: str) -> tuple[str | None, list[str]]:
    binary_match = re.search(r"(?:path=|argv\[\]=)(/[^ ;}]+)", exec_start)
    binary = binary_match.group(1) if binary_match else None
    configs = []
    for match in re.finditer(r'(?:^|\s)-f\s+("[^"]+"|[^ ;}]+)', exec_start):
        configs.append(match.group(1).strip('"'))
    return binary, sorted(set(configs))


def classify_provider(unit: str, props: dict[str, str]) -> tuple[str, list[str]]:
    exec_start = props.get("ExecStart", "")
    cgroup = props.get("ControlGroup", "")
    evidence = []
    lowered = " ".join((unit, exec_start, cgroup)).lower()
    binary_path, config_paths = extract_execstart_paths(exec_start)
    if binary_path and pathlib.PurePosixPath(binary_path).name == "haproxy":
        evidence.append(f"ExecStart references {binary_path}")
    if config_paths:
        evidence.append("ExecStart config paths: " + ", ".join(config_paths))
    if cgroup:
        evidence.append(f"systemd ControlGroup is {cgroup}")
    if "/opt/mtproxyl" in lowered or unit.lower().startswith("mtproxyl-"):
        evidence.append("unit or execution path contains MTProxyL-specific identity")
        if binary_path and pathlib.PurePosixPath(binary_path).name == "haproxy":
            return "MTPROXYL_MANAGED_CANDIDATE", evidence
        evidence.append("MTProxyL identity exists, but HAProxy executable is not proven")
        return "UNKNOWN", evidence
    if binary_path and pathlib.PurePosixPath(binary_path).name == "haproxy":
        evidence.append("HAProxy executable is identified outside known MTProxyL paths")
        return "EXTERNAL_HAPROXY_CANDIDATE", evidence
    evidence.append("insufficient evidence to classify provider")
    return "UNKNOWN", evidence

def read_selected_provider(path: pathlib.Path) -> dict[str, str]:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return {"value": "UNKNOWN", "source": "not_configured"}
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r'\s*INGRESS_PROVIDER\s*=\s*["\']?([A-Za-z0-9_-]+)["\']?\s*(?:#.*)?', raw)
            if match:
                value = match.group(1).upper()
                if value in {"MTPROXYL_MANAGED", "EXTERNAL_HAPROXY"}:
                    return {"value": value, "source": str(path)}
                return {"value": "UNKNOWN", "source": f"invalid_value:{value}"}
    except (OSError, UnicodeError):
        return {"value": "UNKNOWN", "source": "unreadable"}
    return {"value": "UNKNOWN", "source": "not_configured"}


def evaluate_selection(selected: dict[str, str], providers: list[dict[str, Any]]) -> dict[str, Any]:
    value = selected.get("value", "UNKNOWN")
    source = selected.get("source", "not_configured")
    if source.startswith("invalid_value:"):
        state = "INVALID_SELECTION"
    elif source == "unreadable":
        state = "CONFIG_UNREADABLE"
    elif value not in {"MTPROXYL_MANAGED", "EXTERNAL_HAPROXY"}:
        state = "UNCONFIGURED"
    else:
        state = ""
    if state:
        return {"state": state, "matching_units": [], "adoption": "NOT_PERFORMED"}
    candidate = f"{value}_CANDIDATE"
    matches = [row for row in providers if row["provider_candidate"] == candidate]
    active = [row for row in matches if row["active_state"] == "active"]
    if not matches:
        state = "NO_MATCHING_CANDIDATE"
    elif len(matches) > 1:
        state = "AMBIGUOUS_CANDIDATES"
    elif not active:
        state = "INACTIVE_CANDIDATE"
    else:
        state = "CANDIDATE_PRESENT_NOT_ADOPTED"
    return {
        "state": state,
        "matching_units": sorted(row["unit"] for row in matches),
        "adoption": "NOT_PERFORMED",
    }


def is_public_bind(host: str) -> bool:
    if host in {"", "*", "0.0.0.0", "::"}:
        return True
    try:
        return not ipaddress.ip_address(host.split("%", 1)[0].strip("[]")).is_loopback
    except ValueError:
        return True


def parse_listeners(output: str) -> list[dict[str, Any]]:
    listeners = []
    for raw in output.splitlines():
        fields = raw.split(None, 5)
        if len(fields) < 5 or fields[0] != "LISTEN":
            continue
        address = fields[3]
        if address.startswith("[") and "]:" in address:
            host, port_text = address[1:].rsplit("]:", 1)
        elif ":" in address:
            host, port_text = address.rsplit(":", 1)
        else:
            continue
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            continue
        tail = fields[5] if len(fields) > 5 else ""
        listeners.append({
            "host": host or "*",
            "port": int(port_text),
            "processes": sorted(set(PROCESS_RE.findall(tail))),
            "pids": sorted({int(pid) for pid in PID_RE.findall(tail)}),
        })
    return listeners


def run(argv: list[str], timeout: float) -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False, timeout=timeout)
    except FileNotFoundError:
        return None, "command_not_installed"
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as exc:
        return None, f"execution_error:{type(exc).__name__}"
    if result.returncode:
        return None, f"command_failed:{result.returncode}"
    return result.stdout or "", None


def load_runtime_report(path_value: str | None) -> tuple[Any, str | None]:
    """Load an operator-supplied report without following symlinks."""
    if path_value is None:
        return None, None
    path = pathlib.Path(path_value)
    try:
        if path.is_symlink() or not path.is_file():
            return None, "runtime_report_not_regular_file"
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return None, "runtime_report_not_json_object"
        return value, None
    except json.JSONDecodeError:
        return None, "runtime_report_invalid_json"
    except (OSError, UnicodeError):
        return None, "runtime_report_unreadable"


def current_mtproxyl_config_binding(providers: list[dict[str, Any]]) -> tuple[dict[str, str] | None, str | None]:
    candidates = [row for row in providers
                  if row.get("provider_candidate") == "MTPROXYL_MANAGED_CANDIDATE"]
    if len(candidates) != 1:
        return None, "runtime_config_binding_requires_one_mtproxyl_candidate"
    config_paths = candidates[0].get("config_paths", [])
    if not isinstance(config_paths, list) or len(config_paths) != 1:
        return None, "runtime_config_binding_requires_one_config_path"
    path = pathlib.Path(config_paths[0])
    try:
        if path.is_symlink() or not path.is_file():
            return None, "runtime_config_binding_config_not_regular_file"
        resolved = path.resolve(strict=True)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, RuntimeError):
        return None, "runtime_config_binding_config_unreadable"
    return {"path": str(resolved), "sha256": digest}, None


def discover(args: argparse.Namespace) -> dict[str, Any]:
    warnings = []
    runtime_report, runtime_report_error = load_runtime_report(getattr(args, "runtime_report", None))
    if runtime_report_error:
        warnings.append(runtime_report_error)
    units_output, units_error = run(
        [args.systemctl, "list-units", "--all", "--type=service", "--no-legend", "--plain", "--no-pager"],
        args.timeout,
    )
    if units_error:
        warnings.append(f"systemd_unit_discovery_{units_error}")
        units = []
    else:
        units = parse_units(units_output)

    ss_output, ss_error = run([args.ss, "-H", "-lntp"], args.timeout)
    if ss_error:
        warnings.append(f"listener_discovery_{ss_error}")
        listeners = []
    else:
        listeners = parse_listeners(ss_output or "")

    proc_root = pathlib.Path(args.proc_root)
    pid_memberships_by_listener = []
    discovered_units = set(units)
    for listener in listeners:
        pid_memberships = {}
        for pid in listener["pids"]:
            try:
                memberships = sorted(cgroup_memberships(
                    (proc_root / str(pid) / "cgroup").read_text(encoding="utf-8")
                ))
            except (OSError, UnicodeError):
                memberships = []
            pid_memberships[str(pid)] = memberships
            if "haproxy" in listener["processes"]:
                for membership in memberships:
                    for part in membership.split("/"):
                        if part.endswith(".service"):
                            discovered_units.add(part)
        pid_memberships_by_listener.append(pid_memberships)

    providers = []
    unit_records = []
    for unit in sorted(discovered_units):
        output, error = run(
            [args.systemctl, "show", unit, "--no-page"] +
            [arg for name in PROPERTY_NAMES for arg in ("-p", name)],
            args.timeout,
        )
        if error:
            warnings.append(f"systemd_unit_show_{unit}_{error}")
            continue
        props = parse_properties(output or "")
        classification, evidence = classify_provider(unit, props)
        record = {
            "unit": unit,
            "load_state": props.get("LoadState", "UNKNOWN"),
            "active_state": props.get("ActiveState", "UNKNOWN"),
            "sub_state": props.get("SubState", "UNKNOWN"),
            "main_pid": int(props["MainPID"]) if props.get("MainPID", "").isdigit() else None,
            "exec_start": props.get("ExecStart", ""),
            "binary_path": extract_execstart_paths(props.get("ExecStart", ""))[0],
            "config_paths": extract_execstart_paths(props.get("ExecStart", ""))[1],
            "control_group": props.get("ControlGroup", ""),
            "provider_candidate": classification,
            "evidence": evidence,
        }
        providers.append(record)
        unit_records.append((unit, record))

    for listener, pid_memberships in zip(listeners, pid_memberships_by_listener):
        matched_units = []
        for memberships in pid_memberships.values():
            for unit, record in unit_records:
                cgroup = record["control_group"].rstrip("/")
                if cgroup and any(path == cgroup or path.startswith(cgroup + "/")
                                  for path in memberships):
                    matched_units.append(unit)
        matched_units = sorted(set(matched_units))
        listener["pid_cgroups"] = pid_memberships
        listener["owner_units"] = matched_units
        if not listener["pids"] or any(not paths for paths in pid_memberships.values()):
            listener["ownership_state"] = "UNKNOWN"
        elif len(matched_units) == 1:
            owner_cgroup = next(
                (record["control_group"].rstrip("/")
                 for unit, record in unit_records if unit == matched_units[0]),
                "",
            )
            all_pids_match = bool(owner_cgroup) and all(
                any(path == owner_cgroup or path.startswith(owner_cgroup + "/")
                    for path in memberships)
                for memberships in pid_memberships.values()
            )
            listener["ownership_state"] = (
                "VERIFIED_SYSTEMD_CGROUP" if all_pids_match else "UNMATCHED"
            )
        elif len(matched_units) > 1:
            listener["ownership_state"] = "CONFLICT"
        else:
            listener["ownership_state"] = "UNMATCHED"
        listener["provider_candidates"] = sorted({
            record["provider_candidate"]
            for unit, record in unit_records if unit in matched_units
        })

    conflicts = []
    by_port: dict[int, list[dict[str, Any]]] = {}
    for listener in listeners:
        by_port.setdefault(listener["port"], []).append(listener)
    for port, records in sorted(by_port.items()):
        if not any(is_public_bind(row["host"]) for row in records):
            continue
        owners = sorted({unit for row in records for unit in row["owner_units"]})
        if len(owners) > 1 or any(row["ownership_state"] in {"CONFLICT", "UNMATCHED", "UNKNOWN"} for row in records):
            conflicts.append({"port": port, "owner_units": owners, "reason": "multiple_or_unverified_listener_owners"})

    selected = read_selected_provider(pathlib.Path(args.services_env))
    runtime_config_binding = None
    if runtime_report is not None:
        runtime_config_binding, runtime_config_binding_error = current_mtproxyl_config_binding(providers)
        if runtime_config_binding_error:
            warnings.append(runtime_config_binding_error)
    status = (
        "PARTIAL_WITH_CONFLICTS" if warnings and conflicts else
        "PARTIAL" if warnings else
        "CONFLICTS_DETECTED" if conflicts else
        "DISCOVERED"
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "inspector": "ingress.provider.discovery",
        "status": status,
        "selected_provider": selected,
        "selection_evaluation": evaluate_selection(selected, providers),
        "providers": assess_providers(selected, providers, listeners, warnings,
                                     runtime_report=runtime_report,
                                     runtime_config_binding=runtime_config_binding),
        "provider_candidates": providers,
        "listeners": listeners,
        "conflicts": conflicts,
        "warnings": warnings,
        "runtime_report": {
            "supplied": getattr(args, "runtime_report", None) is not None,
            "valid": runtime_report is not None and runtime_report_error is None,
            "freshness": (
                assess_mtproxyl_runtime_report(runtime_report, runtime_config_binding)["freshness"]
                if runtime_report is not None and runtime_report_error is None else "UNKNOWN"
            ),
            "config_binding_status": (
                assess_mtproxyl_runtime_report(runtime_report, runtime_config_binding)["config_binding_status"]
                if runtime_report is not None and runtime_report_error is None else "UNKNOWN"
            ),
            "error": runtime_report_error,
            "applied_to": (
                "MTPROXYL_MANAGED"
                if runtime_report is not None
                and assess_mtproxyl_runtime_report(runtime_report, runtime_config_binding)["applicable"]
                else None
            ),
        },
        "safety": {
            "read_only": True,
            "provider_adoption_performed": False,
            "listener_changes_performed": False,
            "provider_selection_inferred": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--systemctl", default="systemctl")
    parser.add_argument("--ss", default="ss")
    parser.add_argument("--proc-root", default="/proc")
    parser.add_argument("--services-env", default=str(pathlib.Path(__file__).resolve().parents[1] / "config/services.env"))
    parser.add_argument("--runtime-report", help="existing MTProxyL runtime-inspector JSON report; never invokes the inspector")
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = discover(args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    else:
        print(f"Ingress provider discovery: {result['status']}")
        print(f"Selected provider: {result['selected_provider']['value']} ({result['selected_provider']['source']})")
        for provider in result["provider_candidates"]:
            print(f"[{provider['provider_candidate']}] {provider['unit']} "
                  f"({provider['active_state']}/{provider['sub_state']})")
        for assessment in result["providers"]:
            caps = assessment["capabilities"]
            print(f"[{assessment['provider_id']}] {assessment['status']} "
                  f"selection={assessment['selection_state']} ownership={assessment['ownership']} "
                  f"config={caps['configuration_validity']} backend={caps['backend_readiness']} "
                  f"proxy-protocol={caps['proxy_protocol_compatibility']} traffic={caps['traffic_acceptance']}")
        if result["runtime_report"]["supplied"]:
            print(f"Runtime report: valid={result['runtime_report']['valid']} "
                  f"freshness={result['runtime_report']['freshness']} "
                  f"config_binding={result['runtime_report']['config_binding_status']} "
                  f"applied_to={result['runtime_report']['applied_to'] or 'none'} "
                  f"error={result['runtime_report']['error'] or 'none'}")
        for listener in result["listeners"]:
            print(f"[{listener['ownership_state']}] {listener['host']}:{listener['port']} "
                  f"pids={listener['pids']} units={listener['owner_units']}")
        for conflict in result["conflicts"]:
            print(f"[CONFLICT] TCP :{conflict['port']} owners={conflict['owner_units']} "
                  f"reason={conflict['reason']}")
        for warning in result["warnings"]:
            print(f"[WARN] {warning}")
    return 0 if not result["warnings"] and not result["conflicts"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
