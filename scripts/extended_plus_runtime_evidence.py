#!/usr/bin/env python3
"""Read-only Extended+ runtime evidence collector.

This tool records observations and never applies configuration, starts/stops
services, edits firewall rules, changes Panel profiles, or performs installs.
Creating the private evidence directory is its only filesystem write.
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Any, Callable

# The collector imports the project's API module and launches Python status
# helpers. Neither operation may leave __pycache__ artifacts in the project.
sys.dont_write_bytecode = True

SCHEMA_VERSION = "1.0"
DEFAULT_JOURNAL_PATH = (
    Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
    / "routing" / "extended-plus-journal.json"
)
EXPECTED_CONTAINERS = (
    "remnawave-db", "remnawave-redis", "remnawave",
    "remnawave-nginx", "remnawave-subscription-page", "remnanode",
)
PHASES = {
    "baseline", "post-source-preparation", "post-client-preview",
    "post-client-apply", "post-server-guard-preview", "post-server-guard-apply",
    "post-nftables-preview", "post-nftables-apply", "post-traffic",
    "post-reboot", "rollback",
}
ACCEPTANCE_STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT_READY", "SKIPPED", "NOT_RUN")
DOMAIN_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(token|password|passwd|secret|api[_-]?key|authorization)\b(\s*[:=]\s*)([^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/\-=]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")


def redact_text(value: str) -> str:
    """Redact common credential forms before evidence is persisted."""
    value = _BEARER.sub("Bearer [REDACTED]", value)
    value = _JWT.sub("[REDACTED_JWT]", value)
    return _SECRET_ASSIGNMENT.sub(lambda match: match.group(1) + match.group(2) + "[REDACTED]", value)


def _status(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("status", "UNKNOWN"))
    if isinstance(value, str):
        return value
    if value is None:
        return "MISSING"
    return "UNKNOWN"

def _credential_status(value: Any) -> str:
    """Return only credential presence/state; never echo a credential-valued string."""
    known_states = {
        "PRESENT", "NOT_CONFIGURED", "MISSING", "ABSENT",
        "INVALID", "BLOCKED", "UNAVAILABLE", "UNKNOWN",
    }
    if isinstance(value, dict):
        state = value.get("status")
        if isinstance(state, str) and state.upper() in known_states:
            return state.upper()
        return "PRESENT"
    if isinstance(value, str):
        normalized = value.strip().upper()
        return normalized if normalized in known_states else "PRESENT"
    return "PRESENT" if value is True else "MISSING"




def summarize_protection(data: Any) -> dict[str, Any]:
    """Project the manager status to non-secret acceptance fields only."""
    if not isinstance(data, dict):
        return {"capture_status": "INVALID", "detail": "status root is not an object"}
    client = data.get("client_whitelist") if isinstance(data.get("client_whitelist"), dict) else {}
    server = data.get("server_xray_guard") if isinstance(data.get("server_xray_guard"), dict) else {}
    nft = data.get("nftables_guard") if isinstance(data.get("nftables_guard"), dict) else {}
    zone = data.get("ru_zone")
    generation = client.get("generation_source") if isinstance(client.get("generation_source"), dict) else {}
    provider = client.get("source_provider") if isinstance(client.get("source_provider"), dict) else {}
    sources = client.get("domain_sources") if isinstance(client.get("domain_sources"), dict) else {}
    journal = data.get("extended_plus_journal")
    journal = journal if isinstance(journal, dict) else {}
    artifact = client.get("generated_artifact")
    if isinstance(artifact, dict):
        artifact_status = _status(artifact)
    else:
        artifact_status = _status(artifact)
    return {
        "ru_zone": {"status": _status(zone), "sha256": zone.get("sha256") if isinstance(zone, dict) else None,
                    "record_count": zone.get("raw_record_count") if isinstance(zone, dict) else None,
                    "unique_ipv4_count": zone.get("unique_network_count") if isinstance(zone, dict) else None},
        "client_whitelist": {
            "generation_source": generation.get("source"),
            "source_provider": {
                "provider_id": provider.get("provider_id"),
                "repository": provider.get("repository"),
                "ref": provider.get("ref"),
                "commit": provider.get("commit"),
            },
            "manifest": _status(client.get("manifest")),
            "dlc_checkout": _status(client.get("dlc_checkout")),
            "artifact": {"status": artifact_status},
            "api_credentials": _credential_status(client.get("api_credentials")),
            "domain_source_counts": {
                "dlc_tags": sources.get("dlc_tags"),
                "extra_domains": sources.get("extra_domains"),
                "extra_cidrs": sources.get("extra_cidrs"),
            },
        },
        "server_xray_guard": {
            "source": _status(server.get("source")),
            "api_credentials": _credential_status(server.get("panel_api_token")),
        },
        "nftables_guard": {
            "status": _status(nft.get("status")),
            "table_exists": nft.get("table_exists"),
            "table_owned": nft.get("table_owned"),
            "rules_file_exists": nft.get("rules_file_exists"),
            "hook_file_exists": nft.get("hook_file_exists"),
            "ipv6_policy": nft.get("ipv6_policy"),
        },
        "extended_plus_journal": {
            "status": _status(journal),
            "retained_runs": journal.get("retained_runs"),
            "unresolved_run_count": len(journal.get("unresolved_runs", []))
                if isinstance(journal.get("unresolved_runs"), list) else None,
            "latest_run": {
                "run_id": (journal.get("latest_run") or {}).get("run_id")
                    if isinstance(journal.get("latest_run"), dict) else None,
                "profile": (journal.get("latest_run") or {}).get("profile")
                    if isinstance(journal.get("latest_run"), dict) else None,
                "components": (journal.get("latest_run") or {}).get("components")
                    if isinstance(journal.get("latest_run"), dict) else None,
            },
        },
    }


def summarize_journal(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        return {"capture_status": "INVALID"}
    runs = data["runs"]
    terminal = {"APPLIED", "FAILED", "CANCELLED", "ROLLED_BACK", "SKIPPED"}
    unresolved = [run for run in runs if isinstance(run, dict) and run.get("status") not in terminal]
    latest = runs[-1] if runs and isinstance(runs[-1], dict) else {}
    components = latest.get("components", {}) if isinstance(latest, dict) else {}
    safe_components = {}
    if isinstance(components, dict):
        for name, value in components.items():
            if isinstance(value, dict):
                safe_components[str(name)] = {
                    "status": value.get("status"),
                    "started_at": value.get("started_at"),
                    "completed_at": value.get("completed_at"),
                }
    status = "RECOVERY_REQUIRED" if any(run.get("status") == "RECOVERY_REQUIRED" for run in unresolved) else (
        "IN_PROGRESS" if unresolved else latest.get("status", "EMPTY")
    )
    return {
        "status": status,
        "retained_runs": len(runs),
        "unresolved_run_count": len(unresolved),
        "latest_run": {
            "run_id": latest.get("run_id"),
            "profile": latest.get("profile"),
            "status": latest.get("status"),
            "components": safe_components,
        },
    }


def parse_domains_env(path: Path) -> dict[str, str]:
    """Parse only hostname assignments; never source or execute the file."""
    wanted = {"PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN"}
    found: dict[str, str] = {}
    try:
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return found
            content = stream.read(1024 * 1024 + 1)
        if len(content) > 1024 * 1024:
            return found
        lines = content.splitlines()
    except (OSError, UnicodeError):
        return found
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key not in wanted:
            continue
        value = value.strip().strip("\"'").lower()
        if DOMAIN_PATTERN.fullmatch(value):
            found[key] = value
    return found



_SHORT_UUID_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_ROUTE_COMPONENT = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def subscription_route_category(route: str | None) -> str | None:
    """Return an opaque category for supported subscription paths, never the path."""
    if not isinstance(route, str) or not route or route != route.strip():
        return None
    if (not route.startswith("/") or route.startswith("//") or route.endswith("/")
            or any(char in route for char in ("?", "#", "%", "\\", "\x00"))):
        return None
    parts = route[1:].split("/")
    if len(parts) == 1:
        return "short_uuid" if _SHORT_UUID_SEGMENT.fullmatch(parts[0]) else None
    if len(parts) == 2:
        if _SHORT_UUID_SEGMENT.fullmatch(parts[0]):
            return "short_uuid_client_type" if _ROUTE_COMPONENT.fullmatch(parts[1]) else None
        if _ROUTE_COMPONENT.fullmatch(parts[0]) and _SHORT_UUID_SEGMENT.fullmatch(parts[1]):
            return "prefixed_short_uuid"
        return None
    if (len(parts) == 3 and _ROUTE_COMPONENT.fullmatch(parts[0])
            and _SHORT_UUID_SEGMENT.fullmatch(parts[1])
            and _ROUTE_COMPONENT.fullmatch(parts[2])):
        return "prefixed_short_uuid_client_type"
    return None


def read_subscription_route_file(path: Path) -> str:
    """Read one private, non-symlink canary path without exposing its contents."""
    fd = -1
    try:
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
        info = os.fstat(fd)
        mode = stat.S_IMODE(info.st_mode)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or mode & 0o077 or not mode & 0o400 or info.st_size > 512):
            raise ValueError("unsafe route file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(513)
        if len(raw) > 512:
            raise ValueError("oversized route file")
        lines = raw.decode("ascii").splitlines()
        if len(lines) != 1 or subscription_route_category(lines[0]) is None:
            raise ValueError("invalid route file")
        return lines[0]
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("subscription route file is unsafe, unreadable, or malformed") from exc
    finally:
        if fd >= 0:
            os.close(fd)


def probe_subscription_route(
    domain: str,
    route: str | None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Probe a real canary route and emit aggregate evidence only."""
    category = subscription_route_category(route)
    if not domain:
        return {"status": "NOT_READY", "reason": "subscription domain is not configured"}
    if route is None or route == "":
        return {"status": "NOT_RUN", "reason": "subscription canary route was not supplied"}
    if category is None:
        return {"status": "BLOCKED", "reason": "canary path is not a valid Remnawave subscription route"}

    # Feed the request URL to curl over stdin, not argv/process listings.
    request_config = (
        f'url = "https://{domain}{route}"\n'
        "location\n"
        "max-redirs = 3\n"
        'proto = "=https"\n'
        'proto-redir = "=https"\n'
        "connect-timeout = 5\n"
        "max-time = 12\n"
        'output = "/dev/null"\n'
        'write-out = "%{http_code}|%{size_download}|%{time_total}"\n'
        "silent\n"
        "show-error\n"
    )
    try:
        child_env = os.environ.copy()
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = runner(
            ["curl", "--config", "-"],
            input=request_config,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=child_env,
        )
    except (OSError, subprocess.SubprocessError, TimeoutError):
        return {
            "status": "UNAVAILABLE",
            "route_category": category,
            "failure_category": "TRANSPORT",
            "reason": "subscription HTTPS request could not be completed",
        }

    if result.returncode != 0:
        stderr = str(result.stderr or "")
        tls_failure = result.returncode in {35, 51, 58, 59, 60, 64, 66, 77, 80, 82, 83, 90, 91} or bool(
            re.search(r"(?i)\b(ssl|tls|certificate|issuer|handshake)\b", stderr)
        )
        return {
            "status": "UNAVAILABLE",
            "route_category": category,
            "curl_exit_code": int(result.returncode),
            "failure_category": "TLS" if tls_failure else "TRANSPORT",
            "reason": "TLS validation or handshake failed" if tls_failure
                      else "subscription HTTPS transport failed",
        }

    output = str(result.stdout or "").strip()
    match = re.fullmatch(r"([0-9]{3})\|([0-9]+(?:\.[0-9]+)?)\|([0-9]+(?:\.[0-9]+)?)", output)
    if not match:
        return {
            "status": "UNAVAILABLE",
            "route_category": category,
            "curl_exit_code": 0,
            "failure_category": "INVALID_RESPONSE",
            "reason": "subscription probe returned invalid status metadata",
        }
    http_status = int(match.group(1))
    body_bytes = int(float(match.group(2)))
    elapsed_seconds = round(float(match.group(3)), 3)
    passed = http_status == 200 and body_bytes > 0
    return {
        "status": "PASS" if passed else "FAIL",
        "route_category": category,
        "http_status": http_status,
        "body_bytes": body_bytes,
        "elapsed_seconds": elapsed_seconds,
        "curl_exit_code": 0,
        "reason": "HTTP 200 with non-empty subscription response" if passed
                  else ("subscription response body is empty" if http_status == 200
                        else "subscription route returned an unexpected HTTP status"),
    }


def _run(
    argv: list[str],
    runner: Callable[..., Any],
    *,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        child_env = os.environ.copy()
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        if extra_env:
            child_env.update(extra_env)
        result = runner(
            argv, capture_output=True, text=True, timeout=30, check=False, env=child_env
        )
        stdout = redact_text(str(result.stdout or ""))[:100_000]
        stderr = redact_text(str(result.stderr or ""))[:20_000]
        return {
            "capture_status": "CAPTURED" if result.returncode == 0 else "UNAVAILABLE",
            "exit_code": int(result.returncode),
            "stdout": stdout,
            "stderr": stderr,
        }
    except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
        return {
            "capture_status": "UNAVAILABLE",
            "exit_code": 127,
            "stdout": "",
            "stderr": redact_text(str(exc))[:2000],
        }


def _json_stdout(record: dict[str, Any]) -> Any:
    if record.get("exit_code") != 0:
        return None
    try:
        return json.loads(record.get("stdout", ""))
    except (TypeError, json.JSONDecodeError):
        return None


def _file_metadata(path: Path) -> dict[str, Any]:
    try:
        flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        return {"status": "NOT_FOUND", "detail": redact_text(str(exc))}
    except OSError as exc:
        return {"status": "BLOCKED", "detail": redact_text(str(exc))}
    digest = hashlib.sha256()
    line_count = 0
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            return {"status": "BLOCKED", "detail": "not a regular non-symlink file"}
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            line_count += chunk.count(b"\n")
    return {
        "status": "PRESENT",
        "size_bytes": info.st_size,
        "mode": stat.S_IMODE(info.st_mode),
        "owner_uid": info.st_uid,
        "group_gid": info.st_gid,
        "mtime_utc": dt.datetime.fromtimestamp(info.st_mtime, tz=dt.timezone.utc).isoformat(),
        "sha256": digest.hexdigest(),
        "line_count": line_count,
    }



def collect_panel_identity(project_root: Path, api_module=None) -> dict[str, Any]:
    """Read Panel profile and Node identities without credential migration or writes."""
    try:
        # Be explicit here as callers may import this collector as a module;
        # Python's interpreter-wide flag must be set before the dynamic import.
        sys.dont_write_bytecode = True
        if api_module is None:
            library = str(project_root / "lib")
            if library not in sys.path:
                sys.path.insert(0, library)
            import remnawave_api as api_module  # type: ignore[no-redef]
        state = api_module.read_config()
    except Exception as exc:
        reason = type(exc).__name__
        return {
            "config_profiles": {"status": "UNAVAILABLE", "reason": reason, "items": []},
            "nodes": {"status": "UNAVAILABLE", "reason": reason, "items": []},
        }

    if not isinstance(state, dict) or state.get("tokenSource") != "server-deployment":
        unavailable = {"status": "TOKEN_STATE_UNAVAILABLE", "items": []}
        return {"config_profiles": unavailable, "nodes": dict(unavailable)}

    profile_result: dict[str, Any]
    node_result: dict[str, Any]
    try:
        api_module._assert_token_consumers(state, ("config-profiles",))
        payload = api_module.validate_panel_token(state, consumers=("config-profiles",))
        raw_profiles = payload.get("configProfiles") if isinstance(payload, dict) else None
        if not isinstance(raw_profiles, list):
            raise ValueError("config profile response is incompatible")
        profiles = [
            {"name": item.get("name"), "uuid": item.get("uuid").lower()}
            for item in raw_profiles
            if isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("uuid"), str)
        ]
        profile_result = {"status": "AVAILABLE", "items": profiles}
    except Exception as exc:
        profile_result = {"status": "UNAVAILABLE", "reason": type(exc).__name__, "items": []}

    try:
        api_module._assert_token_consumers(state, ("route-inspector",))
        payload = api_module.validate_panel_token(state, consumers=("route-inspector",))
        raw_nodes = payload.get("nodes") if isinstance(payload, dict) else None
        if not isinstance(raw_nodes, list):
            raise ValueError("Node response is incompatible")
        nodes = []
        for item in raw_nodes:
            if not isinstance(item, dict) or not isinstance(item.get("uuid"), str):
                continue
            nodes.append({
                "uuid": item["uuid"].lower(),
                "name": item.get("name") if isinstance(item.get("name"), str) else None,
                "isConnected": bool(item.get("isConnected")),
                "isDisabled": bool(item.get("isDisabled")),
            })
        node_result = {"status": "AVAILABLE", "items": nodes}
    except Exception as exc:
        node_result = {"status": "UNAVAILABLE", "reason": type(exc).__name__, "items": []}

    return {"config_profiles": profile_result, "nodes": node_result}


def collect_snapshot(project_dir: Path, phase: str,
                     runner: Callable[..., Any] = subprocess.run,
                     environ: dict[str, str] | None = None,
                     panel_api=None,
                     journal_path: str | Path | None = None,
                     subscription_route: str | None = None) -> dict[str, Any]:
    environ = os.environ if environ is None else environ
    root = project_dir.resolve()
    # Parse public domain settings as data before launching acceptance checks;
    # never source config/*.env in a shell process.
    domains = parse_domains_env(root / "config" / "domains.env")
    journal_file = Path(journal_path) if journal_path is not None else (
        Path(environ.get("STATE_DIR", str(DEFAULT_JOURNAL_PATH.parent.parent)))
        / "routing" / "extended-plus-journal.json"
    )
    checks: dict[str, Any] = {}

    commands = {
        "kernel": ["uname", "-srmo"],
        "cpu_memory": ["bash", "-c", "nproc; free -b; swapon --show --noheadings --bytes"],
        "disk_usage": ["df", "-B1", "-T", "/"],
        "network_addresses": ["ip", "-brief", "address"],
        "network_routes_ipv4": ["ip", "-4", "route", "show", "table", "all"],
        "network_routes_ipv6": ["ip", "-6", "route", "show", "table", "all"],
        "network_rules_ipv4": ["ip", "-4", "rule", "show"],
        "network_rules_ipv6": ["ip", "-6", "rule", "show"],
        "listeners_tcp_udp": ["ss", "-H", "-lntup"],
        "listeners_unix": ["ss", "-H", "-lxnp"],
        "docker_service": ["systemctl", "show", "docker.service", "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "-p", "MainPID"],
        "docker_version": ["docker", "version", "--format", "{{.Client.Version}}|{{.Server.Version}}"],
        "docker_compose_version": ["docker", "compose", "version", "--short"],
        "docker_info": ["docker", "info", "--format", "{{.ServerVersion}}|{{.DockerRootDir}}|{{.Driver}}"],
        "docker_networks": ["docker", "network", "ls", "--no-trunc", "--format",
                            "{{.ID}}|{{.Name}}|{{.Driver}}|{{.Scope}}"],
        "containers": ["docker", "ps", "-a", "--no-trunc", "--format",
                       "{{.Names}}|{{.Image}}|{{.ID}}|{{.Status}}|{{.Ports}}"],
        "image_digests": ["docker", "image", "ls", "--digests", "--no-trunc"],
        "nginx_syntax": ["docker", "exec", "remnawave-nginx", "nginx", "-t"],
        "xray_version": ["docker", "exec", "remnanode", "xray", "version"],
        "ufw_status": ["ufw", "status", "verbose"],
        "nftables_ruleset": ["nft", "list", "ruleset"],
        "systemd_services": ["systemctl", "list-units", "--all", "--type=service", "--no-legend", "--no-pager"],
        "systemd_unit_files": ["systemctl", "list-unit-files", "--type=service", "--no-legend", "--no-pager"],
        "ssh_service": ["systemctl", "show", "ssh.service", "-p", "LoadState", "-p", "ActiveState", "-p", "SubState", "-p", "MainPID"],
        "ssh_sessions": ["who", "-u"],
        "profile_acceptance": [sys.executable, str(root / "checks" / "profile_acceptance.py"),
                               "--profile", "remnawave-extended-plus"],
        "protection_status": [sys.executable, str(root / "lib" / "routing" / "protection_manager.py"),
                              "status", "--ru-zone", "/etc/nftables.d/ru.zone"],
        "extended_plus_journal": [sys.executable, str(root / "lib" / "routing" / "extended_plus_journal.py"),
                                  "--journal", str(journal_file), "status"],
    }
    for name, argv in commands.items():
        checks[name] = _run(
            argv, runner,
            extra_env=domains if name == "profile_acceptance" else None,
        )

    docker_network_details: dict[str, Any] = {}
    network_list = checks.get("docker_networks", {})
    if network_list.get("exit_code") == 0:
        network_inspect_format = (
            "{{.Name}}|{{.Driver}}|{{.Scope}}|"
            "{{range .IPAM.Config}}{{.Subnet}}|{{.Gateway}};{{end}}|"
            "{{json .Containers}}"
        )
        for row in network_list.get("stdout", "").splitlines():
            fields = row.split("|", 3)
            if len(fields) >= 2 and fields[0] and fields[1]:
                network_id, network_name = fields[0], fields[1]
                docker_network_details[network_id] = _run(
                    ["docker", "network", "inspect", "--format",
                     network_inspect_format, network_name], runner
                )
    checks["docker_network_details"] = docker_network_details

    inspect_format = (
        "{{.Name}}|{{.State.Status}}|"
        "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|"
        "{{.RestartCount}}|{{.Image}}|{{.Config.Image}}|{{json .NetworkSettings.Ports}}"
    )
    container_records: dict[str, Any] = {}
    image_records: dict[str, Any] = {}
    for container_name in EXPECTED_CONTAINERS:
        inspected = _run(
            ["docker", "inspect", "--format", inspect_format, container_name], runner
        )
        container_records[container_name] = inspected
        if inspected.get("exit_code") == 0:
            fields = inspected.get("stdout", "").strip().split("|", 6)
            if len(fields) >= 6 and fields[4]:
                image_records[container_name] = _run(
                    ["docker", "image", "inspect", "--format",
                     "{{.Id}}|{{json .RepoDigests}}", fields[4]], runner
                )
    checks["container_inspect"] = container_records
    checks["container_image_repo_digests"] = image_records

    os_release: dict[str, str] = {}
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                if key in {"PRETTY_NAME", "VERSION_ID", "VERSION_CODENAME", "ID"}:
                    os_release[key] = value.strip().strip("\"'")
        checks["os_release"] = {"capture_status": "CAPTURED", "exit_code": 0, "data": os_release}
    except OSError as exc:
        checks["os_release"] = {"capture_status": "UNAVAILABLE", "exit_code": 127, "stderr": redact_text(str(exc))}

    project = {
        "head": _run(["git", "-C", str(root), "rev-parse", "HEAD"], runner),
        "branch": _run(["git", "-C", str(root), "branch", "--show-current"], runner),
        "status": _run(["git", "-C", str(root), "status", "--short", "--branch"], runner),
    }
    evidence = {
        "schema_version": SCHEMA_VERSION,
        "collector": "server-deployment Extended+ read-only runtime evidence",
        "mode": "READ_ONLY_CAPTURE",
        "phase": phase,
        "captured_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "project_dir": str(root),
        "project": project,
        "ssh_session": {
            "present": bool(environ.get("SSH_CONNECTION")),
            "remote_address": environ.get("SSH_CONNECTION", "").split()[0]
                if len(environ.get("SSH_CONNECTION", "").split()) == 4 else None,
            "remote_port": environ.get("SSH_CONNECTION", "").split()[1]
                if len(environ.get("SSH_CONNECTION", "").split()) == 4 else None,
            "local_address": environ.get("SSH_CONNECTION", "").split()[2]
                if len(environ.get("SSH_CONNECTION", "").split()) == 4 else None,
            "local_port": environ.get("SSH_CONNECTION", "").split()[3]
                if len(environ.get("SSH_CONNECTION", "").split()) == 4 else None,
        },
        "checks": checks,
        "runtime_assertions": {
            name: {"status": "NOT_RUN", "reason": "collector records baseline observations only; separate acceptance evidence is required"}
            for name in (
                "panel_external_access", "subscription_external_access", "node_connected",
                "xray_core_healthy", "client_connection", "client_traffic",
                "client_whitelist_effective", "ru_zone_routing_effective",
                "xray_guard_preserves_access", "nftables_guard_preserves_ssh_and_docker",
                "ipv4_traffic", "ipv6_traffic", "no_critical_log_errors",
                "reboot_persistence", "rollback_recovery",
            )
        },
        "acceptance_statuses": ACCEPTANCE_STATUSES,
    }

    domains_path = root / "config" / "domains.env"
    evidence["configured_domains"] = domains
    evidence["domain_file"] = _file_metadata(domains_path)
    evidence["ru_zone_file"] = _file_metadata(Path("/etc/nftables.d/ru.zone"))

    # This helper reads the API state file directly and uses only GET operations.
    # It deliberately does not call get_managed_config/list_config_profiles,
    # because those helpers may migrate and delete legacy state files.
    panel_identity = collect_panel_identity(root, api_module=panel_api)
    evidence["config_profiles"] = panel_identity["config_profiles"]
    evidence["node_api_status"] = panel_identity["nodes"]

    protection_record = checks["protection_status"]
    protection_data = _json_stdout(protection_record)
    evidence["protection_summary"] = summarize_protection(protection_data)
    checks["protection_status"] = {
        "capture_status": protection_record.get("capture_status"),
        "exit_code": protection_record.get("exit_code"),
        "summary": evidence["protection_summary"],
    }

    journal_record = checks["extended_plus_journal"]
    journal_data = _json_stdout(journal_record)
    if journal_record.get("exit_code") != 0:
        journal_summary = {
            "status": "ERROR",
            "capture_status": journal_record.get("capture_status", "UNAVAILABLE"),
            "exit_code": journal_record.get("exit_code"),
        }
    elif journal_data is None:
        journal_summary = {"status": "INVALID", "capture_status": "INVALID"}
    else:
        journal_summary = summarize_journal(journal_data)
    evidence["journal_summary"] = journal_summary
    checks["extended_plus_journal"] = {
        "capture_status": journal_record.get("capture_status"),
        "exit_code": journal_record.get("exit_code"),
        "summary": evidence["journal_summary"],
    }

    # Panel root remains a hostname-level check. Subscription Page requires a
    # real short-UUID canary route; its root and unknown paths may destroy the
    # socket by design and are not valid end-to-end availability probes.
    probes = {}
    panel_domain = domains.get("PANEL_DOMAIN")
    if not panel_domain or not shutil.which("curl"):
        probes["PANEL_DOMAIN"] = {"status": "NOT_READY", "reason": "domain absent or curl unavailable"}
    else:
        panel_argv = [
            "curl", "--silent", "--show-error", "--location", "--max-redirs", "3",
            "--proto", "=https", "--proto-redir", "=https",
            "--connect-timeout", "5", "--max-time", "12",
            "--output", "/dev/null", "--write-out", "%{http_code}|%{remote_ip}|%{time_total}",
            "https://" + panel_domain + "/",
        ]
        probes["PANEL_DOMAIN"] = _run(panel_argv, runner)

    subscription_domain = domains.get("SUBSCRIPTION_DOMAIN")
    if not subscription_domain or not shutil.which("curl"):
        probes["SUBSCRIPTION_DOMAIN"] = {
            "status": "NOT_READY",
            "reason": "subscription domain absent or curl unavailable",
        }
    else:
        probes["SUBSCRIPTION_DOMAIN"] = probe_subscription_route(
            subscription_domain, subscription_route, runner=runner
        )
    evidence["https_probes"] = probes

    evidence["privacy"] = {
        "secret_values_serialized": False,
        "docker_environment_serialized": False,
        "compose_env_contents_serialized": False,
        "private_key_contents_serialized": False,
        "token_values_serialized": False,
        "subscription_route_serialized": False,
        "subscription_uuid_serialized": False,
        "note": "The private bundle may still contain hostnames, IP addresses, listener/process identities, profile UUIDs, routes and firewall policy. Redact before sharing.",
    }
    return evidence


class EvidenceValidationError(ValueError):
    """Raised when an evidence document violates the acceptance evidence contract."""


def validate_evidence_document(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["evidence root must be a JSON object"]
    required = {
        "schema_version", "collector", "mode", "phase", "captured_at_utc",
        "project", "checks", "runtime_assertions", "privacy",
    }
    missing = sorted(required - set(data))
    if missing:
        errors.append("missing required fields: " + ", ".join(missing))
    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append("unsupported evidence schema version")
    if data.get("mode") != "READ_ONLY_CAPTURE":
        errors.append("evidence mode must be READ_ONLY_CAPTURE")
    if data.get("phase") not in PHASES:
        errors.append("unknown evidence phase")
    assertions = data.get("runtime_assertions")
    if not isinstance(assertions, dict):
        errors.append("runtime_assertions must be an object")
    else:
        for name, item in assertions.items():
            if not isinstance(item, dict) or item.get("status") not in ACCEPTANCE_STATUSES:
                errors.append("invalid acceptance status for " + str(name))
    privacy = data.get("privacy")
    if not isinstance(privacy, dict):
        errors.append("privacy must be an object")
    else:
        for key in (
            "secret_values_serialized", "docker_environment_serialized",
            "compose_env_contents_serialized", "private_key_contents_serialized",
            "token_values_serialized", "subscription_route_serialized",
            "subscription_uuid_serialized",
        ):
            if privacy.get(key) is not False:
                errors.append("privacy control must be false: " + key)
    return errors


def load_evidence_file(path: Path | str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceValidationError("could not read evidence JSON: " + str(exc)) from exc
    errors = validate_evidence_document(data)
    if errors:
        raise EvidenceValidationError("; ".join(errors))
    return data


def write_bundle(evidence: dict[str, Any], output_dir: Path) -> Path:
    errors = validate_evidence_document(evidence)
    if errors:
        raise EvidenceValidationError("; ".join(errors))
    output_dir = Path(output_dir)
    if not output_dir.is_absolute():
        raise ValueError("evidence output directory must be absolute")
    parent = output_dir.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if output_dir.exists() or output_dir.is_symlink():
        raise FileExistsError("refusing to overwrite an existing evidence directory")
    output_dir.mkdir(mode=0o700)
    os.chmod(output_dir, 0o700)
    payload = json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    json_path = output_dir / "evidence.json"
    with json_path.open("x", encoding="utf-8") as stream:
        stream.write(redact_text(payload))
    os.chmod(json_path, 0o600)
    readme = (
        "Extended+ runtime evidence bundle\n"
        "Mode: READ_ONLY_CAPTURE. No install, service lifecycle, Panel profile write, "
        "Client Whitelist Apply, Xray Guard Apply, nftables Apply, Restore Apply, or reboot is run.\n"
        "Evidence is an observation bundle, not acceptance PASS. Runtime assertions default to NOT_RUN.\n"
        "The bundle can contain hostnames, IPs, listener owners, profile UUIDs and firewall policy. "
        "Keep private and redact before sharing.\n"
        "Secret values are not serialized. The existing Panel API token is read in memory only for scoped GET requests; Docker environment variables, Compose .env contents, private key contents, and the subscription canary route/short UUID are not read into evidence.\n"
    )
    readme_path = output_dir / "README.txt"
    with readme_path.open("x", encoding="utf-8") as stream:
        stream.write(readme)
    os.chmod(readme_path, 0o600)
    sums = []
    for path in sorted((json_path, readme_path), key=lambda item: item.name):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sums.append(f"{digest}  {path.name}")
    sums_path = output_dir / "SHA256SUMS"
    with sums_path.open("x", encoding="utf-8") as stream:
        stream.write("\n".join(sums) + "\n")
    os.chmod(sums_path, 0o600)
    return output_dir


def main(argv: list[str] | None = None, runner: Callable[..., Any] = subprocess.run) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=sorted(PHASES), required=True)
    parser.add_argument("--project-dir", type=Path, default=Path("/opt/server-deployment"))
    parser.add_argument("--output-dir", type=Path)
    route_group = parser.add_mutually_exclusive_group()
    route_group.add_argument(
        "--subscription-route-file", type=Path,
        help="read a one-line canary route from a private file owned by the current user (mode 0600)",
    )
    route_group.add_argument(
        "--prompt-subscription-route", action="store_true",
        help="read the canary route using hidden interactive input",
    )
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("ERROR: run read-only baseline collector as root for complete listener and firewall evidence.", file=sys.stderr)
        return 2
    if not args.project_dir.is_dir():
        print(f"ERROR: project directory is unavailable: {args.project_dir}", file=sys.stderr)
        return 2
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = args.output_dir or Path("/root/server-deployment-evidence") / f"{stamp}-extended-plus-{args.phase}"
    try:
        subscription_route = None
        if args.subscription_route_file is not None:
            subscription_route = read_subscription_route_file(args.subscription_route_file)
        elif args.prompt_subscription_route:
            if not sys.stdin.isatty():
                raise ValueError("hidden route input requires an interactive terminal")
            subscription_route = getpass.getpass("Subscription canary path (input hidden): ")
            if subscription_route_category(subscription_route) is None:
                raise ValueError("input is not a valid Remnawave subscription path")
        evidence = collect_snapshot(
            args.project_dir, args.phase, runner=runner,
            subscription_route=subscription_route,
        )
        write_bundle(evidence, output)
    except (OSError, ValueError, FileExistsError) as exc:
        print("ERROR: evidence capture failed: " + redact_text(str(exc)), file=sys.stderr)
        return 1
    print(f"Evidence captured: {output}")
    print("READ_ONLY_CAPTURE complete; review and redact before sharing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
