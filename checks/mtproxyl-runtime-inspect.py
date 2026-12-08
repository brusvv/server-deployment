#!/usr/bin/env python3
"""Read-only runtime inspection for MTProxyL-managed HAProxy.

No files are changed, no units are restarted/reloaded, no firewall rules are
modified, and only loopback backend addresses are actively TCP-probed.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import pathlib
import re
import socket
import subprocess
import sys
from dataclasses import dataclass

HEADER = re.compile(r"^(global|defaults|frontend|backend|listen)(?:\s+(\S+))?\s*$")
SETTING = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
SERVER = re.compile(r"^\s*server\s+(\S+)\s+(\[[^]]+\]|[^\s:]+):(\d+)\b(.*)$")
BIND = re.compile(r"^\s*bind\s+(\S+)(.*)$")


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int


@dataclass(frozen=True)
class Listener:
    host: str
    port: int
    owners: tuple[str, ...]


class Report:
    def __init__(self):
        self.counts = {"PASS": 0, "WARN": 0, "BLOCK": 0}

    def add(self, level: str, label: str, detail: str):
        self.counts[level] += 1
        print(f"[{level}] {label}: {detail}")

    def finish(self) -> int:
        blocked = self.counts["BLOCK"]
        warned = self.counts["WARN"]
        state = "BLOCKED" if blocked else ("READY WITH WARNINGS" if warned else "READY")
        print("MTProxyL runtime inspection: "
              f"{state} ({self.counts['PASS']} PASS, {warned} WARN, {blocked} BLOCK)")
        return 1 if blocked else 0


def read_settings(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(f"not a regular non-symlink file: {path}")
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = SETTING.fullmatch(line)
        if match:
            values[match.group(1)] = next(v for v in match.groups()[1:] if v is not None)
    return values


def parse_sections(text: str) -> dict[tuple[str, str], list[str]]:
    sections: dict[tuple[str, str], list[str]] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = HEADER.fullmatch(line)
        if match:
            kind, name = match.groups()
            current = (kind, name or "")
            sections.setdefault(current, [])
        elif current:
            sections[current].append(raw)
    return sections


def one_section(sections, kind: str, name: str) -> list[str]:
    found = [rows for (k, n), rows in sections.items() if k == kind and n == name]
    if len(found) != 1:
        raise ValueError(f"expected one {kind} {name}, found {len(found)}")
    return found[0]


def endpoint(token: str) -> Endpoint:
    token = token.strip()
    if token.startswith("["):
        end = token.find("]")
        if end < 0 or token[end + 1:end + 2] != ":":
            raise ValueError(f"invalid endpoint {token!r}")
        host, port_text = token[1:end], token[end + 2:]
    else:
        if ":" not in token:
            raise ValueError(f"endpoint has no port: {token!r}")
        host, port_text = token.rsplit(":", 1)
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        raise ValueError(f"invalid port in endpoint {token!r}")
    return Endpoint(host or "*", int(port_text))


def frontend_binds(sections, name: str):
    rows = one_section(sections, "frontend", name)
    binds = []
    for raw in rows:
        match = BIND.match(raw)
        if match:
            binds.append((endpoint(match.group(1)), match.group(2)))
    if not binds:
        raise ValueError(f"frontend {name} has no TCP bind")
    return binds


def backend_server(sections, name: str, server_name: str) -> Endpoint:
    rows = one_section(sections, "backend", name)
    matches = []
    for raw in rows:
        match = SERVER.match(raw)
        if match and match.group(1) == server_name:
            matches.append(endpoint(match.group(2) + ":" + match.group(3)))
    if len(matches) != 1:
        raise ValueError(f"expected one server {server_name} in backend {name}, found {len(matches)}")
    return matches[0]


def parse_ss(text: str) -> list[Listener]:
    result = []
    for raw in text.splitlines():
        fields = raw.split(None, 5)
        if len(fields) < 5 or fields[0] != "LISTEN":
            continue
        try:
            target = endpoint(fields[3])
        except ValueError:
            continue
        tail = fields[5] if len(fields) > 5 else ""
        owners = tuple(re.findall(r'users:\(\("([^"]+)"', tail))
        result.append(Listener(target.host, target.port, owners))
    return result


def matches_host(expected: str, actual: str) -> bool:
    expected, actual = expected.strip("[]").lower(), actual.strip("[]").lower()
    if expected in {"", "*", "0.0.0.0", "::"}:
        return actual in {"*", "0.0.0.0", "::"}
    if expected == "localhost":
        return actual in {"localhost", "127.0.0.1", "::1"}
    return expected == actual


def loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def command(argv: list[str], timeout: float):
    return subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, check=False,
                          timeout=timeout, env=os.environ.copy())


def systemd_properties(text: str) -> dict[str, str]:
    values = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    return values


def inspect(args) -> int:
    report = Report()
    try:
        settings = read_settings(pathlib.Path(args.settings))
    except (OSError, UnicodeError) as exc:
        report.add("BLOCK", "MTProxyL settings", str(exc))
        return report.finish()

    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("WEB_ENABLED", "true"),
        ("WEB_LAYOUT", "shared"),
        ("SELFMASK_ENABLED", "true"),
    ):
        actual = settings.get(key, "")
        report.add("PASS" if actual.lower() == expected else "BLOCK",
                   key, f"expected {expected!r}, found {actual!r}")

    cfg, binary = pathlib.Path(args.config), pathlib.Path(args.binary)
    if cfg.is_symlink() or not cfg.is_file() or not os.access(cfg, os.R_OK):
        report.add("BLOCK", "HAProxy config", f"not a readable regular file: {cfg}")
        return report.finish()
    if binary.is_symlink() or not binary.is_file() or not os.access(binary, os.X_OK):
        report.add("BLOCK", "HAProxy binary", f"not executable: {binary}")
        return report.finish()
    report.add("PASS", "Active HAProxy config", str(cfg))
    report.add("PASS", "HAProxy binary", str(binary))

    try:
        unit = command([
            args.systemctl, "show", args.service, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "MainPID", "-p", "ExecStart",
        ], args.timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "systemd unit", str(exc))
        return report.finish()
    if unit.returncode:
        report.add("BLOCK", "systemd unit", unit.stdout.strip() or "systemctl show failed")
        return report.finish()
    props = systemd_properties(unit.stdout)
    for key, expected in (("LoadState", "loaded"), ("ActiveState", "active"), ("SubState", "running")):
        actual = props.get(key, "")
        report.add("PASS" if actual == expected else "BLOCK",
                   f"systemd {key}", f"expected {expected!r}, found {actual or '<missing>'!r}")
    unit_state = props.get("UnitFileState", "")
    report.add("PASS" if unit_state in {"enabled", "enabled-runtime"} else "WARN",
               "systemd enabled state", unit_state or "unknown; reboot persistence unverified")
    pid = props.get("MainPID", "")
    report.add("PASS" if pid.isdigit() and int(pid) > 1 else "BLOCK",
               "systemd MainPID", pid or "missing")
    exec_start = props.get("ExecStart", "")
    same_unit = str(binary) in exec_start and str(cfg) in exec_start
    report.add("PASS" if same_unit else "BLOCK", "systemd ExecStart",
               "unit references configured binary and config" if same_unit
               else f"expected both {binary} and {cfg}; got {exec_start or '<missing>'}")

    try:
        sections = parse_sections(cfg.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        report.add("BLOCK", "HAProxy config read", str(exc))
        return report.finish()

    parsed_binds = {}
    backends = {}
    for name in ("mtproxyl_http", "mtproxyl_public", "mtproxyl_web", "mtproxyl_selfmask"):
        try:
            parsed_binds[name] = frontend_binds(sections, name)
            report.add("PASS", f"frontend {name}", f"{len(parsed_binds[name])} bind(s)")
        except ValueError as exc:
            report.add("BLOCK", f"frontend {name}", str(exc))

    for name, server_name in (
        ("mtproxyl_mtproto", "mtproto"),
        ("mtproxyl_web_tls", "web_tls"),
        ("mtproxyl_site", "site"),
        ("mtproxyl_static", "static"),
    ):
        try:
            backends[name] = backend_server(sections, name, server_name)
            report.add("PASS", f"backend {name}", f"{backends[name].host}:{backends[name].port}")
        except ValueError as exc:
            report.add("BLOCK", f"backend {name}", str(exc))

    web_backend = "mtproxyl_web_backend" if ("backend", "mtproxyl_web_backend") in sections else "mtproxyl_web"
    try:
        backends[web_backend] = backend_server(sections, web_backend, "web")
        report.add("PASS", "WEB HTTP backend", f"{web_backend} -> {backends[web_backend].host}:{backends[web_backend].port}")
    except ValueError as exc:
        report.add("BLOCK", "WEB HTTP backend", str(exc))

    public_lines = [line.lower() for line in sections.get(("frontend", "mtproxyl_public"), [])]
    mtproto_default = any(re.match(r"^\s*default_backend\s+mtproxyl_mtproto\b", line) for line in public_lines)
    report.add("PASS" if mtproto_default else "BLOCK", "MTProto fallback",
               "default_backend mtproxyl_mtproto" if mtproto_default else "missing MTProto default backend")

    web_domain = settings.get("WEB_DOMAIN", "").strip()
    if not web_domain and settings.get("SELFMASK_DOMAIN"):
        web_domain = "web." + settings["SELFMASK_DOMAIN"].strip()
    web_route = any("use_backend mtproxyl_web_tls" in line and "req.ssl_sni" in line
                    and web_domain.lower() in line for line in public_lines)
    report.add("PASS" if web_route else "BLOCK", "WEB SNI route",
               f"{web_domain} -> mtproxyl_web_tls" if web_route else f"missing route for {web_domain or '<unset>'}")

    if args.require_xray:
        acl = any(re.match(r"^\s*acl\s+remnawave_sni\s+req\.ssl_sni\b", line) for line in public_lines)
        route = any(re.match(r"^\s*use_backend\s+remnawave_xray\s+if\s+remnawave_sni\b", line) for line in public_lines)
        report.add("PASS" if acl and route else "BLOCK", "Remnawave SNI route",
                   "remnawave_sni ACL -> remnawave_xray" if acl and route else "missing ACL or route")
        try:
            backends["remnawave_xray"] = backend_server(sections, "remnawave_xray", "remnawave")
            report.add("PASS", "backend remnawave_xray",
                       f"{backends['remnawave_xray'].host}:{backends['remnawave_xray'].port}")
        except ValueError as exc:
            report.add("BLOCK", "backend remnawave_xray", str(exc))

    try:
        syntax = command([str(binary), "-c", "-f", str(cfg)], args.timeout)
        report.add("PASS" if syntax.returncode == 0 else "BLOCK",
                   "HAProxy syntax", syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        ss_result = command([args.ss, "-H", "-lntp"], args.timeout)
        if ss_result.returncode:
            raise RuntimeError(ss_result.stdout.strip() or "ss failed")
        listeners = parse_ss(ss_result.stdout)
        report.add("PASS", "Socket inventory", f"{len(listeners)} TCP listener(s)")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "Socket inventory", str(exc))
        listeners = []

    for frontend, binds in parsed_binds.items():
        for target, _options in binds:
            found = [item for item in listeners
                     if item.port == target.port and matches_host(target.host, item.host)]
            label = f"listener {frontend} {target.host}:{target.port}"
            if not found:
                report.add("BLOCK", label, "no matching TCP listener")
                continue
            owners = {owner for item in found for owner in item.owners}
            if "haproxy" in owners:
                report.add("PASS", label, "HAProxy owns the listener")
            elif owners:
                report.add("BLOCK", label, f"owned by {', '.join(sorted(owners))}, not HAProxy")
            else:
                report.add("WARN", label, "listener exists; ss did not expose process ownership")

    public_ports = {item.port for item, _ in parsed_binds.get("mtproxyl_public", [])}
    configured_proxy_port = settings.get("PROXY_PORT", "").strip()
    if configured_proxy_port:
        proxy_port_matches = configured_proxy_port.isdigit() and public_ports == {int(configured_proxy_port)}
        report.add("PASS" if proxy_port_matches else "BLOCK", "PROXY_PORT agreement",
                   f"settings and HAProxy both use :{configured_proxy_port}" if proxy_port_matches else
                   f"settings PROXY_PORT={configured_proxy_port!r}; HAProxy public bind port(s)={sorted(public_ports)}")
    else:
        report.add("WARN", "PROXY_PORT agreement", "PROXY_PORT is not recorded in MTProxyL settings")
    if public_ports and args.target_public_port not in public_ports:
        occupants = [item for item in listeners if item.port == args.target_public_port]
        owners = sorted({owner for item in occupants for owner in item.owners})
        owner_text = ", ".join(owners) if owners else ("occupied; owner unknown" if occupants else "free")
        report.add("WARN", "HTTPS cutover gate",
                   f"HAProxy uses {sorted(public_ports)}; target :{args.target_public_port} is {owner_text}. No change attempted.")
    elif public_ports:
        report.add("PASS", "HTTPS cutover gate", f"HAProxy config binds target :{args.target_public_port}")

    selfmask = parsed_binds.get("mtproxyl_selfmask", [])
    configured_selfmask = settings.get("SELFMASK_NGINX_BACKEND_PORT", "")
    if len(selfmask) == 1:
        target = selfmask[0][0]
        ok = target.host == "127.0.0.1" and configured_selfmask.isdigit() and target.port == int(configured_selfmask)
        report.add("PASS" if ok else "BLOCK", "Selfmask bind",
                   f"127.0.0.1:{target.port}" if ok else
                   f"expected 127.0.0.1:{configured_selfmask or '<unset>'}, found {target.host}:{target.port}")
    elif selfmask:
        report.add("BLOCK", "Selfmask bind", "expected exactly one loopback bind")

    web = parsed_binds.get("mtproxyl_web", [])
    web_tls = backends.get("mtproxyl_web_tls")
    if len(web) == 1 and web_tls:
        target, opts = web[0]
        ok = target.host == "127.0.0.1" and target.port == web_tls.port and "accept-proxy" in opts
        report.add("PASS" if ok else "BLOCK", "WEB PROXY receiver",
                   "loopback bind matches WEB TLS backend and accepts PROXY" if ok else "bind, backend port or accept-proxy mismatch")

    if args.require_xray and "remnawave_xray" in backends:
        target = backends["remnawave_xray"]
        ok = loopback(target.host) and target.host == args.xray_host and target.port == args.xray_port
        report.add("PASS" if ok else "BLOCK", "Xray loopback target",
                   f"{target.host}:{target.port}" if ok else
                   f"expected {args.xray_host}:{args.xray_port}; found {target.host}:{target.port}")

    # Do not probe arbitrary remote backends; only loopback TCP endpoints are contacted.
    for name, target in backends.items():
        label = f"backend TCP {name} {target.host}:{target.port}"
        if not loopback(target.host):
            report.add("WARN", label, "not probed: non-loopback destination")
            continue
        try:
            with socket.create_connection((target.host, target.port), timeout=args.timeout):
                pass
            report.add("PASS", label, "TCP connect succeeded")
        except OSError as exc:
            report.add("BLOCK", label, f"TCP connect failed: {exc}")

    return report.finish()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", default=os.environ.get("MTPROXYL_SETTINGS", "/opt/mtproxyl/settings.conf"))
    parser.add_argument("--config", default=os.environ.get("HAPROXY_CONFIG", "/opt/mtproxyl/haproxy-custom.cfg"))
    parser.add_argument("--service", default=os.environ.get("HAPROXY_SERVICE", "mtproxyl-haproxy.service"))
    parser.add_argument("--binary", default=os.environ.get("HAPROXY_BIN", "/opt/mtproxyl-haproxy/sbin/haproxy"))
    parser.add_argument("--systemctl", default="systemctl")
    parser.add_argument("--ss", default="ss")
    parser.add_argument("--target-public-port", type=int, default=443)
    parser.add_argument("--xray-host", default=os.environ.get("XRAY_LOOPBACK_HOST", "127.0.0.1"))
    parser.add_argument("--xray-port", type=int, default=int(os.environ.get("XRAY_LOOPBACK_PORT", "1443")))
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--allow-missing-xray", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.target_public_port <= 65535 or not 1 <= args.xray_port <= 65535:
        print("[BLOCK] invalid port range")
        return 1
    args.require_xray = not args.allow_missing_xray
    try:
        return inspect(args)
    except subprocess.TimeoutExpired as exc:
        print(f"[BLOCK] command timeout: {exc.cmd}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
