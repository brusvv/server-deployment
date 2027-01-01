#!/usr/bin/env python3
"""Read-only capability preflight for MTProxyL external-HAProxy -> Nginx.

No fixed release allowlist is used. A release is assessed by its SemVer marker,
the installed source capability contract, current settings and the actual
upstream-generated HAProxy fragment. Release provenance/integrity is checked
by the dynamic release-discovery/bootstrap workflow, not by a version table.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lib.external_haproxy_config import validate_external_nginx_fragment

SOURCE_PATHS = (
    "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
    "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
)
VERSION_RE = re.compile(
    r'^VERSION="((?:0|[1-9][0-9]*)[.](?:0|[1-9][0-9]*)[.](?:0|[1-9][0-9]*))"$',
    re.MULTILINE,
)
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
SOURCE_CAPABILITIES = {
    "mtproxyl.sh": ("handle_web_command",),
    "lib/front.sh": ("front_switch()",),
    "lib/web.sh": (
        "web_frontend_is_haproxy_nginx",
        "web_haproxy_config",
        "send-proxy",
    ),
    "lib/web_hosts.sh": ("web_haproxy_host_acl",),
    "lib/selfmask.sh": ("proxy_protocol",),
    "lib/settings.sh": ("WEB_FRONTEND", "WEB_TLS_PORT", "WEB_MTPROXY_PORT"),
}


def read_assignments(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(f"not a regular non-symlink file: {path}")
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = SETTING_RE.fullmatch(line)
        if match:
            key = match.group(1)
            if key in values:
                raise ValueError(f"duplicate setting key: {key}")
            values[key] = match.group(2) if match.group(2) is not None else match.group(3)
    return values


def _port(settings: dict[str, str], key: str) -> int:
    value = settings.get(key, "")
    if not re.fullmatch(r"[0-9]{1,5}", value):
        raise ValueError(f"{key} must be an integer TCP port")
    result = int(value)
    if not 1 <= result <= 65535:
        raise ValueError(f"{key} is outside 1..65535")
    return result


def inspect_external_nginx(
    *, source_root: pathlib.Path, settings_path: pathlib.Path,
    fragment_path: pathlib.Path,
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(level: str, name: str, detail: str) -> None:
        checks.append({"status": level, "check": name, "detail": detail})

    if source_root.is_symlink() or not source_root.is_dir():
        add("BLOCK", "MTProxyL source root", "source root is missing, not a directory or is a symlink")
        return {"status": "BLOCKED", "checks": checks}

    try:
        settings = read_assignments(settings_path)
    except (OSError, UnicodeError, ValueError) as exc:
        add("BLOCK", "MTProxyL settings", str(exc))
        return {"status": "BLOCKED", "checks": checks}

    source_data: dict[str, str] = {}
    missing: list[str] = []
    for rel in SOURCE_PATHS:
        path = source_root / rel
        if path.is_symlink() or not path.is_file():
            missing.append(rel)
            continue
        try:
            source_data[rel] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            missing.append(rel)
    add("PASS" if not missing else "BLOCK", "Installed source files",
        "all six required source files are regular UTF-8 files" if not missing
        else "missing, unreadable or symlinked: " + ", ".join(missing))

    version = ""
    if "mtproxyl.sh" in source_data:
        match = VERSION_RE.search(source_data["mtproxyl.sh"])
        version = match.group(1) if match else ""
    add("PASS" if version else "BLOCK", "Installed MTProxyL version",
        f"detected stable semantic version {version}" if version
        else "missing or malformed VERSION marker; no version allowlist is applied")

    capability_errors: list[str] = []
    for rel, required in SOURCE_CAPABILITIES.items():
        text = source_data.get(rel)
        if text is None:
            continue
        for marker in required:
            if marker not in text:
                capability_errors.append(f"{rel}: missing capability marker {marker!r}")
    add("PASS" if not missing and not capability_errors else "BLOCK",
        "External-Nginx source capability contract",
        "installed source exposes the required external-nginx, SNI, PROXY and settings capabilities"
        if not missing and not capability_errors else
        "; ".join(capability_errors) if capability_errors else "source files are incomplete")

    required = {
        "WEB_ENABLED": "true",
        "WEB_FRONTEND": "haproxy-nginx",
        "FRONT_SERVER": "nginx",
        "WEB_LAYOUT": "shared",
        "WEB_LISTEN_ADDR": "127.0.0.1",
    }
    mismatches = [f"{key}={settings.get(key, '<unset>')} (expected {value})"
                  for key, value in required.items() if settings.get(key) != value]
    try:
        web_tls_port = _port(settings, "WEB_TLS_PORT")
        mtproto_port = _port(settings, "WEB_MTPROXY_PORT")
        if web_tls_port in {80, 443} or mtproto_port in {80, 443}:
            mismatches.append("private backend ports must not use public TCP/80 or TCP/443")
        if web_tls_port == mtproto_port:
            mismatches.append("WEB_TLS_PORT and WEB_MTPROXY_PORT must be distinct")
    except ValueError as exc:
        mismatches.append(str(exc))
        web_tls_port, mtproto_port = 15444, 15443
    proxy_mode = settings.get("PROXY_MODE")
    if proxy_mode and proxy_mode != "mtproto":
        mismatches.append(f"PROXY_MODE={proxy_mode} (expected mtproto for shared MTProto/WEB)")
    add("PASS" if not mismatches else "BLOCK", "External-Nginx settings",
        "WEB is enabled with shared haproxy-nginx and loopback-only backends"
        if not mismatches else "; ".join(mismatches))

    try:
        if fragment_path.is_symlink() or not fragment_path.is_file():
            raise OSError(f"not a regular non-symlink file: {fragment_path}")
        fragment = fragment_path.read_text(encoding="utf-8")
        validation = validate_external_nginx_fragment(
            fragment, public_port=443,
            web_backend_port=web_tls_port,
            mtproto_backend_port=mtproto_port,
        )
        add("PASS" if validation.get("status") == "READY" else "BLOCK",
            "Generated HAProxy fragment",
            "upstream external-nginx fragment matches the configured ports and is structurally valid"
            if validation.get("status") == "READY"
            else "; ".join(validation.get("errors", ["fragment validation failed"])))
    except (OSError, UnicodeError, ValueError) as exc:
        add("BLOCK", "Generated HAProxy fragment", str(exc))

    add("WARN", "Live Nginx/ACME/runtime",
        "not inspected by this read-only gate; service health, certificate renewal and public traffic require disposable-VM acceptance")
    blocked = any(item["status"] == "BLOCK" for item in checks)
    return {
        "status": "BLOCKED" if blocked else "READY_WITH_WARNINGS",
        "version": version,
        "version_policy": "dynamic-semver-capability-check",
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only External-Nginx MTProxyL preflight")
    parser.add_argument("--source-root", type=pathlib.Path, default=pathlib.Path("/opt/mtproxyl"))
    parser.add_argument("--settings", type=pathlib.Path, default=pathlib.Path("/opt/mtproxyl/settings.conf"))
    parser.add_argument("--fragment", type=pathlib.Path, required=True,
                        help="Saved output of 'mtproxyl web haproxy-config'")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args()
    result = inspect_external_nginx(
        source_root=args.source_root, settings_path=args.settings, fragment_path=args.fragment
    )
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for item in result["checks"]:
            print(f"[{item['status']}] {item['check']}: {item['detail']}")
        print(f"External-Nginx preflight: {result['status']}")
    return 1 if result["status"] == "BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
