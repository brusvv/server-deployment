#!/usr/bin/env python3
"""Read-only discovery of HAProxy systemd units, processes and TCP listeners."""
from __future__ import annotations
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable

DEFAULT_UNITS = ("mtproxyl-haproxy.service", "server-deployment-haproxy.service", "haproxy.service")
PROPERTIES = ("LoadState", "ActiveState", "SubState", "FragmentPath", "DropInPaths",
              "ExecStart", "ExecStartPre", "ExecReload", "EnvironmentFiles", "MainPID")
PID_RE = re.compile(r"\bpid=(\d+)\b")
PROCESS_RE = re.compile(r'users:\(\("([^"]+)"')
ARGV_RE = re.compile(r"argv\[\]=(.*?)(?=\s*;\s*(?:ignore_errors|start_time|stop_time|pid|code|status)=|\s*})")
FLAGS = ("-f", "--config")


class DiscoveryError(RuntimeError):
    """Runtime discovery could not produce trustworthy evidence."""


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=5)
    if result.returncode:
        raise DiscoveryError(result.stderr.strip() or f"{command[0]} exited {result.returncode}")
    return result.stdout


def _properties(output: str) -> dict[str, str]:
    result = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            result[key] = value
    return result


def _argv_from_execstart(value: str) -> list[str]:
    match = ARGV_RE.search(value)
    if not match:
        return []
    try:
        return shlex.split(match.group(1).strip())
    except ValueError:
        return []


def _config_paths(argv: Iterable[str]) -> list[str]:
    args, found, index = list(argv), [], 0
    while index < len(args):
        arg = args[index]
        if arg in FLAGS and index + 1 < len(args):
            found.append(args[index + 1])
            index += 1
        elif arg.startswith("-f") and len(arg) > 2:
            found.append(arg[2:])
        elif arg.startswith("--config="):
            found.append(arg.split("=", 1)[1])
        index += 1
    return list(dict.fromkeys(found))


def _process(pid: int, proc_root: Path) -> dict[str, Any]:
    root = proc_root / str(pid)
    try:
        executable = os.readlink(root / "exe")
        argv = [x.decode("utf-8", "replace") for x in (root / "cmdline").read_bytes().split(b"\0") if x]
        cgroups = [x.rsplit(":", 1)[-1] for x in (root / "cgroup").read_text(
            encoding="utf-8", errors="replace").splitlines() if ":" in x]
    except (OSError, UnicodeError) as exc:
        return {"available": False, "reason": f"process evidence unavailable: {exc}"}
    return {"available": True, "executable": executable,
            "config_paths": _config_paths(argv), "cgroups": cgroups}


def _command_summary(value: str) -> dict[str, Any] | None:
    argv = _argv_from_execstart(value)
    if not argv:
        return None
    return {"executable": argv[0], "config_paths": _config_paths(argv)}


def _listeners(output: str) -> list[dict[str, Any]]:
    result = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0] != "LISTEN":
            continue
        host, sep, port = fields[3].rpartition(":")
        if not sep or not port.isdigit():
            continue
        family = "ipv6" if host.startswith("[") or ":" in host else "ipv4"
        host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
        process = PROCESS_RE.search(line)
        result.append({"protocol": "tcp", "family": family, "address": host,
                       "port": int(port), "process_name": process.group(1) if process else None,
                       "pids": sorted({int(x) for x in PID_RE.findall(line)}), "raw": line})
    return result


def _owned_by(unit: str, main_pid: int, listener: dict[str, Any],
              process_map: dict[int, dict[str, Any]]) -> bool:
    if main_pid and main_pid in listener["pids"]:
        return True
    suffix = "/" + unit
    return any(
        any(cgroup.endswith(suffix) or suffix + "/" in cgroup
            for cgroup in process_map.get(pid, {}).get("cgroups", []))
        for pid in listener["pids"]
    )


def discover_haproxy_runtime(*, units: Iterable[str] = DEFAULT_UNITS,
                             runner: Callable[[list[str]], str] | None = None,
                             proc_root: str | Path = "/proc") -> dict[str, Any]:
    """Collect systemd, /proc and ss evidence; never changes host state."""
    run, root = runner or _run, Path(proc_root)
    try:
        listeners = _listeners(run(["ss", "-H", "-lntp"]))
    except (DiscoveryError, OSError, subprocess.SubprocessError) as exc:
        raise DiscoveryError(f"TCP listener inventory unavailable: {exc}") from exc
    process_map: dict[int, dict[str, Any]] = {}
    for listener in listeners:
        for pid in listener["pids"]:
            if pid not in process_map:
                process_map[pid] = _process(pid, root)

    records = []
    for unit in units:
        command = ["systemctl", "show", "--no-pager", "--property=" + ",".join(PROPERTIES), unit]
        try:
            props = _properties(run(command))
        except (DiscoveryError, OSError, subprocess.SubprocessError) as exc:
            records.append({"unit": unit, "status": "UNKNOWN", "evidence": [f"systemd query failed: {exc}"]})
            continue
        load = props.get("LoadState", "unknown")
        if load == "not-found":
            records.append({"unit": unit, "status": "NOT_FOUND", "load_state": load, "listeners": []})
            continue
        pid_text = props.get("MainPID", "0")
        pid = int(pid_text) if pid_text.isdigit() else 0
        process = _process(pid, root) if pid else {"available": False, "reason": "unit has no MainPID"}
        unit_argv = _argv_from_execstart(props.get("ExecStart", ""))
        unit_paths = _config_paths(unit_argv)
        process_paths = process.get("config_paths", [])
        unit_binary = unit_argv[0] if unit_argv else ""
        process_binary = process.get("executable", "")
        binding = ("UNIT_PROCESS_MISMATCH" if process_paths and unit_paths and process_paths != unit_paths
                   else "PROCESS" if process_paths else "UNIT_DECLARATION_ONLY" if unit_paths else "UNKNOWN")
        canonical_unit_binary = os.path.realpath(unit_binary) if unit_binary.startswith("/") else unit_binary
        binary_binding = ("UNIT_PROCESS_MISMATCH" if process_binary and canonical_unit_binary
                          and process_binary != canonical_unit_binary
                          else "MATCH" if process_binary and canonical_unit_binary else
                          "UNIT_DECLARATION_ONLY" if unit_binary else "UNKNOWN")
        owned = []
        for listener in listeners:
            if _owned_by(unit, pid, listener, process_map):
                owned.append({
                    **listener,
                    "processes": [
                        {"pid": process_pid,
                         "executable": process_map.get(process_pid, {}).get("executable"),
                         "cgroups": process_map.get(process_pid, {}).get("cgroups", [])}
                        for process_pid in listener["pids"]
                    ],
                })
        active = props.get("ActiveState", "unknown")
        records.append({
            "unit": unit, "status": "ACTIVE" if active == "active" else active.upper(),
            "load_state": load, "active_state": active, "sub_state": props.get("SubState", "unknown"),
            "fragment_path": props.get("FragmentPath", ""), "drop_in_paths": props.get("DropInPaths", ""),
            "environment_files": props.get("EnvironmentFiles", ""), "main_pid": pid,
            "process": process, "unit_binary": unit_binary,
            "process_binary": process_binary, "binary_binding": binary_binding,
            "unit_config_paths": unit_paths,
            "effective_config_paths": process_paths or unit_paths, "config_binding": binding,
            "exec_start_pre": _command_summary(props.get("ExecStartPre", "")),
            "exec_reload": _command_summary(props.get("ExecReload", "")),
            "listeners": owned,
            "evidence": ["systemd properties and /proc identity are read-only observations",
                         "no service or configuration mutation was attempted"],
        })
    return {
        "schema_version": 1, "read_only": True, "listener_inventory_status": "OBSERVED",
        "known_units_only": True,
        "listeners": listeners, "units": records,
        "limitations": [
            "unit declarations do not prove the running process command line",
            "listener ownership uses MainPID or process cgroup where available",
            "wildcard IPv4/IPv6 overlap and dual-stack behavior need separate policy evaluation",
            "this report does not validate HAProxy syntax or backend health",
        ],
    }


def main() -> int:
    try:
        report = discover_haproxy_runtime()
    except DiscoveryError as exc:
        print(json.dumps({"schema_version": 1, "read_only": True, "status": "UNKNOWN", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
