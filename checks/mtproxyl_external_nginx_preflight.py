#!/usr/bin/env python3
"""Read-only preflight for the separate MTProxyL external-HAProxy -> Nginx topology.

This gate validates installed source identity, local settings and a generated
upstream fragment. It never writes settings, config, firewall rules or services.
It does not claim that public traffic, ACME renewal or a live cutover works.
"""
from __future__ import annotations

import argparse
import hashlib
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
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
VERSION_RE = re.compile(r'^VERSION="([^"]+)"$', re.MULTILINE)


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


def git_blob_sha(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def inspect_external_nginx(
    *, source_root: pathlib.Path, settings_path: pathlib.Path,
    fragment_path: pathlib.Path, registry_path: pathlib.Path,
) -> dict[str, Any]:
    checks: list[dict[str, str]] = []

    def add(level: str, name: str, detail: str) -> None:
        checks.append({"status": level, "check": name, "detail": detail})

    try:
        settings = read_assignments(settings_path)
    except (OSError, UnicodeError, ValueError) as exc:
        add("BLOCK", "MTProxyL settings", str(exc))
        return {"status": "BLOCKED", "checks": checks}

    cli_path = source_root / "mtproxyl.sh"
    source_data: dict[str, bytes] = {}
    missing: list[str] = []
    for rel in SOURCE_PATHS:
        path = source_root / rel
        if path.is_symlink() or not path.is_file():
            missing.append(rel)
            continue
        try:
            source_data[rel] = path.read_bytes()
        except OSError:
            missing.append(rel)
    add("PASS" if not missing else "BLOCK", "Pinned source files",
        "all six required source files are regular files" if not missing else "missing or symlinked: " + ", ".join(missing))

    version = ""
    if "mtproxyl.sh" in source_data:
        try:
            cli_text = source_data["mtproxyl.sh"].decode("utf-8")
            match = VERSION_RE.search(cli_text)
            version = match.group(1) if match else ""
        except UnicodeDecodeError:
            pass
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        entry = registry.get("versions", {}).get(version) if isinstance(registry, dict) else None
        if not isinstance(entry, dict):
            add("BLOCK", "Compatibility registry", f"no registry entry for installed version {version or 'UNKNOWN'}")
        else:
            status = entry.get("status")
            add("PASS" if status == "verified" else "BLOCK", "Compatibility registry",
                f"MTProxyL {version} registry status is {status!r}; only 'verified' permits progression")
            expected = entry.get("web_source_blobs")
            if not isinstance(expected, dict) or set(expected) != set(SOURCE_PATHS):
                add("BLOCK", "Source pin set", "registry does not contain exactly the six required WEB source pins")
            elif not missing:
                mismatches = [rel for rel in SOURCE_PATHS if git_blob_sha(source_data[rel]) != expected.get(rel)]
                add("PASS" if not mismatches else "BLOCK", "Source blob integrity",
                    "all six installed source blobs match the registry" if not mismatches else "blob mismatch: " + ", ".join(mismatches))
            else:
                add("BLOCK", "Source blob integrity", "cannot verify pins while source files are missing")
            marker = source_root / ".branch"
            expected_commit = entry.get("commit")
            if marker.is_symlink() or not marker.is_file():
                add("BLOCK", "Upstream commit marker", "regular .branch marker is missing")
            else:
                actual = marker.read_text(encoding="utf-8").strip()
                add("PASS" if actual == expected_commit else "BLOCK", "Upstream commit marker",
                    "installed upstream commit matches registry" if actual == expected_commit else "installed commit marker does not match registry")
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError) as exc:
        add("BLOCK", "Compatibility registry", f"cannot read or validate registry: {exc}")

    required = {
        "WEB_ENABLED": "true",
        "WEB_FRONTEND": "haproxy-nginx",
        "FRONT_SERVER": "nginx",
        "WEB_LAYOUT": "shared",
        "WEB_LISTEN_ADDR": "127.0.0.1",
        "WEB_TLS_PORT": "15444",
        "WEB_MTPROXY_PORT": "15443",
    }
    mismatches = [f"{key}={settings.get(key, '<unset>')} (expected {value})"
                  for key, value in required.items() if settings.get(key) != value]
    add("PASS" if not mismatches else "BLOCK", "External-Nginx settings",
        "WEB is enabled with the expected haproxy-nginx/shared loopback topology" if not mismatches else "; ".join(mismatches))

    try:
        if fragment_path.is_symlink() or not fragment_path.is_file():
            raise OSError(f"not a regular non-symlink file: {fragment_path}")
        fragment = fragment_path.read_text(encoding="utf-8")
        validation = validate_external_nginx_fragment(fragment)
        add("PASS" if validation.get("status") == "READY" else "BLOCK", "Generated HAProxy fragment",
            "upstream external-nginx fragment is structurally valid" if validation.get("status") == "READY"
            else "; ".join(validation.get("errors", ["fragment validation failed"])))
    except (OSError, UnicodeError) as exc:
        add("BLOCK", "Generated HAProxy fragment", str(exc))

    add("WARN", "Live Nginx/ACME/runtime", "not inspected by this offline gate; service health, certificate renewal and public traffic require separate disposable-VM acceptance")
    blocked = any(item["status"] == "BLOCK" for item in checks)
    warned = any(item["status"] == "WARN" for item in checks)
    return {"status": "BLOCKED" if blocked else ("READY_WITH_WARNINGS" if warned else "READY"), "version": version, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only External-Nginx MTProxyL preflight")
    parser.add_argument("--source-root", type=pathlib.Path, default=pathlib.Path("/opt/mtproxyl"))
    parser.add_argument("--settings", type=pathlib.Path, default=pathlib.Path("/opt/mtproxyl/settings.conf"))
    parser.add_argument("--fragment", type=pathlib.Path, required=True, help="Saved output of 'mtproxyl web haproxy-config'")
    parser.add_argument("--registry", type=pathlib.Path, default=ROOT / "config/mtproxyl-compatibility.json")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args()
    result = inspect_external_nginx(source_root=args.source_root, settings_path=args.settings,
                                    fragment_path=args.fragment, registry_path=args.registry)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for item in result["checks"]:
            print(f"[{item['status']}] {item['check']}: {item['detail']}")
        print(f"External-Nginx preflight: {result['status']}")
    return 0 if result["status"] == "READY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
