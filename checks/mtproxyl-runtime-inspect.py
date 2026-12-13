#!/usr/bin/env python3
"""Read-only runtime inspection for MTProxyL-managed HAProxy.

No files are changed, no units are restarted/reloaded, no firewall rules are
modified, and only loopback backend addresses are actively TCP-probed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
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
    pids: tuple[int, ...]


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


_LABELS_RU = {
    "MTProxyL settings": "Настройки MTProxyL",
    "Active HAProxy config": "Активная конфигурация HAProxy",
    "systemd unit": "Юнит systemd",
    "HAProxy config read": "Чтение конфигурации HAProxy",
    "Remnawave SNI route": "Маршрут Remnawave по SNI",
    "SNI route precedence": "Приоритет маршрутов SNI",
    "backend remnawave_xray": "backend remnawave_xray",
    "WEB TLS PROXY receiver": "Приём PROXY для WEB TLS",
    "WEB TLS backend target": "Целевой backend WEB TLS",
    "MTProto backend target": "Целевой backend MTProto",
    "WEB HTTP backend target": "Целевой backend WEB HTTP",
    "Selfmask frontend": "Frontend Selfmask",
    "Selfmask site route": "Маршрут сайта Selfmask",
    "Selfmask static backend": "Статический backend Selfmask",
    "Xray loopback target": "Loopback-адрес Xray",
    "HAProxy config": "Конфигурация HAProxy",
    "HAProxy binary": "Исполняемый файл HAProxy",
    "systemd enabled state": "Состояние автозапуска systemd",
    "systemd MainPID": "Основной PID systemd",
    "systemd ExecStart": "Команда запуска systemd",
    "systemd LoadState": "Состояние загрузки systemd",
    "systemd ActiveState": "Состояние активности systemd",
    "systemd SubState": "Подсостояние systemd",
    "Public SNI frontend mode": "Режим публичного SNI frontend",
    "TLS ClientHello inspection": "Проверка TLS ClientHello",
    "MTProto fallback": "Резервный маршрут MTProto",
    "WEB SNI route": "Маршрут WEB по SNI",
    "HTTP/ACME route": "Маршрут HTTP/ACME",
    "PROXY_PORT agreement": "Согласование PROXY_PORT",
    "HTTPS cutover gate": "Проверка готовности переключения HTTPS",
    "Xray PROXY sender": "Отправка PROXY в Xray",
    "PROXY Protocol negotiation": "Согласование PROXY Protocol",
    "HAProxy syntax": "Проверка синтаксиса HAProxy",
    "Socket inventory": "Список TCP-сокетов",
}
_DETAILS_RU = {
    "not a readable regular file": "файл недоступен для чтения или не является обычным файлом",
    "not executable": "файл не имеет права на выполнение",
    "systemctl show failed": "команда systemctl show завершилась ошибкой",
    "TCP connect succeeded": "TCP-соединение установлено",
    "HAProxy owns the listener": "listener принадлежит HAProxy",
    "listener exists; ss did not expose process ownership": "listener существует; ss не показал владельца процесса",
    "no matching TCP listener": "подходящий TCP listener не найден",
    "not probed: non-loopback destination": "проверка не выполнялась: адрес не loopback",
    "PROXY_PORT is not recorded in MTProxyL settings": "PROXY_PORT не указан в настройках MTProxyL",
    "backend sends PROXY v1": "backend отправляет заголовок PROXY v1",
    "configuration directives are inspected; no PROXY preamble handshake or end-to-end client traffic is performed": "проверены только директивы конфигурации; рукопожатие PROXY и сквозной клиентский трафик не проверяются",
    "public frontend waits for a TLS ClientHello": "публичный frontend ожидает TLS ClientHello",
    "default_backend mtproxyl_mtproto": "резервный backend — mtproxyl_mtproto",
    "remnawave_sni ACL -> remnawave_xray": "ACL remnawave_sni направляет трафик в remnawave_xray",
    "Remnawave route precedes WEB route": "маршрут Remnawave расположен перед маршрутом WEB",
    "TCP connect failed": "не удалось установить TCP-соединение",
}


def _localize_label(label: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return label
    direct = _LABELS_RU.get(label)
    if direct:
        return direct
    if label.startswith("frontend "):
        return "Frontend HAProxy " + label[len("frontend "):]
    if label.startswith("backend TCP "):
        return "TCP-проверка backend " + label[len("backend TCP "):]
    if label.startswith("backend "):
        return "Backend HAProxy " + label[len("backend "):]
    if label.startswith("listener "):
        return "Listener HAProxy " + label[len("listener "):]
    return label


def _localize_detail(detail: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return detail
    direct = _DETAILS_RU.get(detail)
    if direct:
        return direct
    if detail.startswith("expected ") and ", found " in detail:
        expected, found = detail[len("expected "):].split(", found ", 1)
        return f"ожидалось {expected}, обнаружено {found}"
    if re.fullmatch(r"\d+ bind\(s\)", detail):
        return detail.replace(" bind(s)", " привязок")
    if detail.startswith("not a regular non-symlink file:"):
        return "файл отсутствует или является symlink: " + detail.split(":", 1)[1].strip()
    if detail.startswith("not a readable regular file:"):
        return "файл недоступен для чтения или не является обычным: " + detail.split(":", 1)[1].strip()
    if detail.startswith("not executable:"):
        return "файл не имеет права на выполнение: " + detail.split(":", 1)[1].strip()
    if detail.startswith("owned by ") and ", not HAProxy" in detail:
        owner = detail[len("owned by "):].split(", not HAProxy", 1)[0]
        return f"владелец — {owner}; это не HAProxy"
    if detail.startswith("HAProxy uses "):
        return detail.replace("HAProxy uses ", "HAProxy использует ", 1).replace(
            "; target :", "; целевой порт :"
        ).replace(". No change attempted.", ". Изменения не выполнялись.")
    if detail.startswith("TCP connect failed:"):
        return "не удалось установить TCP-соединение: " + detail.split(":", 1)[1].strip()
    return detail


def generated_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Report:
    def __init__(self, json_mode: bool = False):
        self.counts = {"PASS": 0, "WARN": 0, "BLOCK": 0}
        self.json_mode = json_mode
        self.checks: list[dict[str, str]] = []
        self.config_binding: dict[str, str] | None = None

    def add(self, level: str, label: str, detail: str):
        self.counts[level] += 1
        self.checks.append({"level": level, "label": label, "detail": detail})
        if not self.json_mode:
            rendered_label = _localize_label(label)
            print(f"[{level}] {rendered_label}: {_localize_detail(detail)}")

    def finish(self) -> int:
        blocked = self.counts["BLOCK"]
        warned = self.counts["WARN"]
        state = "BLOCKED" if blocked else ("READY WITH WARNINGS" if warned else "READY")
        if self.json_mode:
            print(json.dumps({
                "schema_version": 2,
                "inspector": "mtproxyl.runtime.inspect",
                "generated_at": generated_at(),
                "config_binding": self.config_binding,
                "status": state,
                "counts": self.counts,
                "checks": self.checks,
            }, ensure_ascii=False, separators=(",", ":")))
            return 1 if blocked else 0
        rendered_state = state
        if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
            rendered_state = {
                "BLOCKED": "НЕ ГОТОВО",
                "READY WITH WARNINGS": "ГОТОВО С ПРЕДУПРЕЖДЕНИЯМИ",
                "READY": "ГОТОВО",
            }[state]
        print(_operator_text("MTProxyL runtime inspection", "Проверка состояния MTProxyL") + ": "
              f"{rendered_state} ({self.counts['PASS']} PASS, {warned} WARN, {blocked} BLOCK)")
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


def backend_server_entry(sections, name: str, server_name: str) -> tuple[Endpoint, str]:
    rows = one_section(sections, "backend", name)
    matches = []
    for raw in rows:
        match = SERVER.match(raw)
        if match and match.group(1) == server_name:
            matches.append((endpoint(match.group(2) + ":" + match.group(3)), match.group(4).strip()))
    if len(matches) != 1:
        raise ValueError(f"expected one server {server_name} in backend {name}, found {len(matches)}")
    return matches[0]


def backend_server(sections, name: str, server_name: str) -> Endpoint:
    return backend_server_entry(sections, name, server_name)[0]


def has_option(options: str, expected: str) -> bool:
    return re.search(rf"(?:^|\s){re.escape(expected)}(?:\s|$)", options) is not None


def frontend_has_directive(sections, kind: str, name: str, pattern: str) -> bool:
    rows = one_section(sections, kind, name)
    return any(re.search(pattern, row.strip(), re.IGNORECASE) for row in rows)


def expected_web_connect_host(settings: dict[str, str]) -> str:
    value = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip()
    return "127.0.0.1" if value in {"", "0.0.0.0"} else value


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
        pids = tuple(sorted({int(value) for value in re.findall(r'\bpid=(\d+)\b', tail)}))
        result.append(Listener(target.host, target.port, owners, pids))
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


def cgroup_paths(text: str) -> set[str]:
    paths = set()
    for line in text.splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3 and fields[2].startswith("/"):
            paths.add(fields[2].rstrip("/") or "/")
    return paths


def pid_in_unit_cgroup(pid: int, unit_cgroup: str, proc_root: pathlib.Path) -> tuple[bool, str]:
    expected = unit_cgroup.rstrip("/") or "/"
    if not expected.startswith("/") or expected == "/":
        return False, f"invalid or unscoped systemd ControlGroup {unit_cgroup!r}"
    path = proc_root / str(pid) / "cgroup"
    try:
        actual_paths = cgroup_paths(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        return False, f"cannot read {path}: {exc}"
    if not actual_paths:
        return False, f"no cgroup membership found for PID {pid}"
    matched = any(actual == expected or actual.startswith(expected + "/")
                  for actual in actual_paths)
    return matched, (f"PID {pid} belongs to {expected}" if matched else
                     f"PID {pid} cgroup {sorted(actual_paths)} is outside {expected}")


def inspect(args) -> int:
    report = Report(json_mode=getattr(args, "json", False))
    try:
        settings = read_settings(pathlib.Path(args.settings))
    except (OSError, UnicodeError) as exc:
        report.add("BLOCK", "MTProxyL settings", str(exc))
        return report.finish()

    # This inspector targets MTProxyL's native HAProxy holder. In this mode
    # the same HAProxy service owns public SNI, the loopback WEB TLS frontend,
    # and the loopback Selfmask frontend. WEB_FRONTEND=haproxy-nginx is a
    # different external-HAProxy topology and is intentionally not accepted.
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
        resolved_cfg = cfg.resolve(strict=True)
        initial_config_sha256 = hashlib.sha256(cfg.read_bytes()).hexdigest()
        report.config_binding = {
            "path": str(resolved_cfg),
            "sha256": initial_config_sha256,
        }
    except (OSError, RuntimeError) as exc:
        report.add("BLOCK", "HAProxy config fingerprint", str(exc))
        return report.finish()

    try:
        unit = command([
            args.systemctl, "show", args.service, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "MainPID", "-p", "ExecStart", "-p", "ControlGroup",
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
    unit_cgroup = props.get("ControlGroup", "")
    cgroup_valid = unit_cgroup.startswith("/") and unit_cgroup != "/"
    report.add("PASS" if cgroup_valid else "BLOCK", "systemd ControlGroup",
               unit_cgroup or "missing or unscoped ControlGroup")

    try:
        sections = parse_sections(cfg.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        report.add("BLOCK", "HAProxy config read", str(exc))
        return report.finish()

    parsed_binds = {}
    frontend_names = ["mtproxyl_public", "mtproxyl_web", "mtproxyl_selfmask"]
    if settings.get("SELFMASK_CERT_MODE", "letsencrypt").lower() != "selfsigned":
        frontend_names.insert(0, "mtproxyl_http")
    for name in frontend_names:
        try:
            parsed_binds[name] = frontend_binds(sections, name)
            report.add("PASS", f"frontend {name}", f"{len(parsed_binds[name])} bind(s)")
        except ValueError as exc:
            report.add("BLOCK", f"frontend {name}", str(exc))
            parsed_binds[name] = []

    backends: dict[str, Endpoint] = {}
    for name, server_name in (
        ("mtproxyl_mtproto", "mtproto"),
        ("mtproxyl_web_tls", "web_tls"),
        ("mtproxyl_site", "site"),
        ("mtproxyl_static", "static"),
        ("mtproxyl_web", "web"),
    ):
        try:
            backends[name] = backend_server(sections, name, server_name)
            report.add("PASS", f"backend {name}",
                       f"{backends[name].host}:{backends[name].port}")
        except ValueError as exc:
            report.add("BLOCK", f"backend {name}", str(exc))

    public_lines = [line.lower() for line in sections.get(("frontend", "mtproxyl_public"), [])]
    web_domain = settings.get("WEB_DOMAIN", "").strip().lower()
    if not web_domain and settings.get("SELFMASK_DOMAIN"):
        web_domain = "web." + settings["SELFMASK_DOMAIN"].strip().lower()

    public_tcp = any(re.match(r"^\s*mode\s+tcp\b", line) for line in public_lines)
    report.add("PASS" if public_tcp else "BLOCK", "Public SNI frontend mode",
               "mtproxyl_public runs in TCP mode" if public_tcp else "missing mode tcp")
    hello_inspection = any("req.ssl_hello_type" in line and "tcp-request content accept" in line
                           for line in public_lines)
    report.add("PASS" if hello_inspection else "BLOCK", "TLS ClientHello inspection",
               "public frontend waits for a TLS ClientHello" if hello_inspection
               else "missing tcp-request content accept if req.ssl_hello_type 1")

    mtproto_default = any(re.match(r"^\s*default_backend\s+mtproxyl_mtproto\b", line)
                          for line in public_lines)
    report.add("PASS" if mtproto_default else "BLOCK", "MTProto fallback",
               "default_backend mtproxyl_mtproto" if mtproto_default else "missing MTProto default backend")

    web_route_indexes = [
        index for index, line in enumerate(public_lines)
        if re.search(r"\buse_backend\s+mtproxyl_web_tls\s+if\b", line)
        and "req.ssl_sni" in line and web_domain and web_domain in line
    ]
    report.add("PASS" if web_route_indexes else "BLOCK", "WEB SNI route",
               f"{web_domain} -> mtproxyl_web_tls" if web_route_indexes
               else f"missing SNI route for {web_domain or '<unset>'}")

    # Server Deployment adds the Remnawave route to the same public TCP
    # frontend. Keep it before WEB and the MTProto default route.
    remnawave_route_index = None
    xray_options = ""
    if args.require_xray:
        acl = any(re.match(r"^\s*acl\s+remnawave_sni\s+req\.ssl_sni\b", line)
                  for line in public_lines)
        route_indexes = [
            index for index, line in enumerate(public_lines)
            if re.match(r"^\s*use_backend\s+remnawave_xray\s+if\s+remnawave_sni\b", line)
        ]
        remnawave_route_index = route_indexes[0] if route_indexes else None
        route_ok = acl and remnawave_route_index is not None
        report.add("PASS" if route_ok else "BLOCK", "Remnawave SNI route",
                   "remnawave_sni ACL -> remnawave_xray"
                   if route_ok else "missing Remnawave SNI ACL or route")
        if route_ok and web_route_indexes:
            precedence_ok = remnawave_route_index < web_route_indexes[0]
            report.add("PASS" if precedence_ok else "BLOCK", "SNI route precedence",
                       "Remnawave route precedes WEB route" if precedence_ok
                       else "Remnawave route must precede WEB route")
        try:
            backends["remnawave_xray"], xray_options = backend_server_entry(
                sections, "remnawave_xray", "remnawave"
            )
            report.add("PASS", "backend remnawave_xray",
                       f"{backends['remnawave_xray'].host}:{backends['remnawave_xray'].port}")
            xray_proxy_ok = has_option(xray_options, "send-proxy")
            report.add("PASS" if xray_proxy_ok else "BLOCK", "Xray PROXY sender",
                       "backend sends PROXY v1" if xray_proxy_ok
                       else "remnawave server is missing send-proxy")
        except ValueError as exc:
            report.add("BLOCK", "backend remnawave_xray", str(exc))

    # Verify the exact MTProxyL 1.8.21 shared-WEB topology rather than merely
    # matching section names. HAProxy sends PROXY v1 to its own loopback WEB
    # TLS frontend; that frontend must accept PROXY before TLS termination.
    tls_port = settings.get("WEB_TLS_PORT", "15444").strip()
    mtproto_port = settings.get("WEB_MTPROXY_PORT", "15443").strip()
    web_http_port = settings.get("WEB_LISTEN_PORT", "15080").strip()
    web_connect_host = expected_web_connect_host(settings)

    web_front = parsed_binds.get("mtproxyl_web", [])
    if len(web_front) == 1:
        target, options = web_front[0]
        receiver_ok = (target.host == "127.0.0.1" and tls_port.isdigit()
                       and target.port == int(tls_port)
                       and has_option(options, "accept-proxy")
                       and has_option(options, "ssl"))
        report.add("PASS" if receiver_ok else "BLOCK", "WEB TLS PROXY receiver",
                   f"127.0.0.1:{target.port} accepts PROXY before TLS"
                   if receiver_ok else
                   f"expected 127.0.0.1:{tls_port} with accept-proxy ssl; found {target.host}:{target.port} {options}")
    else:
        report.add("BLOCK", "WEB TLS PROXY receiver",
                   f"expected exactly one loopback bind, found {len(web_front)}")

    try:
        web_tls_target, web_tls_options = backend_server_entry(
            sections, "mtproxyl_web_tls", "web_tls"
        )
        web_tls_ok = (web_tls_target.host == "127.0.0.1" and tls_port.isdigit()
                      and web_tls_target.port == int(tls_port)
                      and has_option(web_tls_options, "send-proxy"))
        report.add("PASS" if web_tls_ok else "BLOCK", "WEB TLS backend target",
                   f"127.0.0.1:{tls_port} send-proxy -> mtproxyl_web"
                   if web_tls_ok else
                   f"expected 127.0.0.1:{tls_port} send-proxy; found "
                   f"{web_tls_target.host}:{web_tls_target.port} {web_tls_options}")
    except ValueError as exc:
        report.add("BLOCK", "WEB TLS backend target", str(exc))

    try:
        mtproto_target, mtproto_options = backend_server_entry(
            sections, "mtproxyl_mtproto", "mtproto"
        )
        mtproto_ok = (mtproto_port.isdigit() and mtproto_target.host == web_connect_host
                      and mtproto_target.port == int(mtproto_port)
                      and has_option(mtproto_options, "send-proxy"))
        report.add("PASS" if mtproto_ok else "BLOCK", "MTProto backend target",
                   f"{web_connect_host}:{mtproto_port} send-proxy"
                   if mtproto_ok else
                   f"expected {web_connect_host}:{mtproto_port} send-proxy; found "
                   f"{mtproto_target.host}:{mtproto_target.port} {mtproto_options}")
    except ValueError as exc:
        report.add("BLOCK", "MTProto backend target", str(exc))

    try:
        web_http_target, web_http_options = backend_server_entry(
            sections, "mtproxyl_web", "web"
        )
        web_http_ok = (web_http_port.isdigit() and web_http_target.host == web_connect_host
                       and web_http_target.port == int(web_http_port)
                       and not has_option(web_http_options, "send-proxy"))
        report.add("PASS" if web_http_ok else "BLOCK", "WEB HTTP backend target",
                   f"{web_connect_host}:{web_http_port} without PROXY header"
                   if web_http_ok else
                   f"expected {web_connect_host}:{web_http_port} without send-proxy; found "
                   f"{web_http_target.host}:{web_http_target.port} {web_http_options}")
    except ValueError as exc:
        report.add("BLOCK", "WEB HTTP backend target", str(exc))

    # Selfmask stays inside the same HAProxy instance on its loopback-only
    # TLS frontend. The site and static backends must share the upstream's
    # loopback static-file service endpoint.
    selfmask = parsed_binds.get("mtproxyl_selfmask", [])
    configured_selfmask = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444").strip()
    if len(selfmask) == 1:
        target, options = selfmask[0]
        ok = (target.host == "127.0.0.1" and configured_selfmask.isdigit()
              and target.port == int(configured_selfmask) and has_option(options, "ssl"))
        report.add("PASS" if ok else "BLOCK", "Selfmask frontend",
                   f"127.0.0.1:{target.port} TLS" if ok else
                   f"expected 127.0.0.1:{configured_selfmask} ssl; found {target.host}:{target.port} {options}")
        selfmask_routes_to_site = frontend_has_directive(
            sections, "frontend", "mtproxyl_selfmask",
            r"^default_backend\s+mtproxyl_site\b"
        )
        report.add("PASS" if selfmask_routes_to_site else "BLOCK", "Selfmask site route",
                   "default_backend mtproxyl_site" if selfmask_routes_to_site
                   else "missing default_backend mtproxyl_site")
    else:
        report.add("BLOCK", "Selfmask frontend",
                   f"expected exactly one loopback bind, found {len(selfmask)}")

    if "mtproxyl_site" in backends and "mtproxyl_static" in backends:
        static_consistent = (backends["mtproxyl_site"].host == "127.0.0.1"
                             and backends["mtproxyl_static"] == backends["mtproxyl_site"])
        report.add("PASS" if static_consistent else "BLOCK", "Selfmask static backend",
                   f"both backends use 127.0.0.1:{backends['mtproxyl_site'].port}"
                   if static_consistent else "site/static backends must use the same loopback endpoint")

    if "mtproxyl_http" in parsed_binds:
        http_lines = [row.strip().lower() for row in sections.get(("frontend", "mtproxyl_http"), [])]
        http_route_ok = any(re.match(r"^default_backend\s+mtproxyl_static\b", line)
                            for line in http_lines)
        report.add("PASS" if http_route_ok else "BLOCK", "HTTP/ACME route",
                   "mtproxyl_http -> mtproxyl_static" if http_route_ok
                   else "missing default_backend mtproxyl_static")

    try:
        syntax = command([str(binary), "-c", "-f", str(cfg)], args.timeout)
        report.add("PASS" if syntax.returncode == 0 else "BLOCK",
                   "HAProxy syntax", syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        current_config_sha256 = hashlib.sha256(cfg.read_bytes()).hexdigest()
        if current_config_sha256 != initial_config_sha256:
            report.add("BLOCK", "HAProxy config stability",
                       "configuration changed during inspection; fingerprint discarded")
            report.config_binding = None
    except OSError as exc:
        report.add("BLOCK", "HAProxy config stability", str(exc))
        report.config_binding = None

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
                report.add("PASS", label, "HAProxy process name reported by ss")
                listener_pids = sorted({pid for listener in found for pid in listener.pids})
                if not listener_pids:
                    report.add("BLOCK", f"{label} cgroup",
                               "ss did not expose a PID; unit ownership cannot be verified")
                elif not cgroup_valid:
                    report.add("BLOCK", f"{label} cgroup",
                               "systemd ControlGroup is unavailable or unscoped")
                else:
                    for listener_pid in listener_pids:
                        belongs, evidence = pid_in_unit_cgroup(
                            listener_pid, unit_cgroup, pathlib.Path(args.proc_root)
                        )
                        report.add("PASS" if belongs else "BLOCK",
                                   f"{label} cgroup PID {listener_pid}", evidence)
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

    if args.require_xray and "remnawave_xray" in backends:
        target = backends["remnawave_xray"]
        ok = loopback(target.host) and target.host == args.xray_host and target.port == args.xray_port
        report.add("PASS" if ok else "BLOCK", "Xray loopback target",
                   f"{target.host}:{target.port}" if ok else
                   f"expected {args.xray_host}:{args.xray_port}; found {target.host}:{target.port}")

    # Do not probe arbitrary remote backends; only loopback backend addresses are contacted.
    # TCP reachability is a transport check, not proof of PROXY-protocol negotiation
    # or actual VLESS/REALITY, WEB/MTProto client acceptance.
    probed_endpoints: dict[tuple[str, int], tuple[str, bool, str]] = {}
    for name, target in backends.items():
        label = f"backend TCP {name} {target.host}:{target.port}"
        if not loopback(target.host):
            report.add("WARN", label, "not probed: non-loopback destination")
            continue
        endpoint_key = (target.host.strip("[]").lower(), target.port)
        previous = probed_endpoints.get(endpoint_key)
        if previous is not None:
            previous_name, previous_ok, previous_detail = previous
            report.add("PASS" if previous_ok else "BLOCK", label,
                       f"shared endpoint already checked for {previous_name}: {previous_detail}")
            continue
        try:
            with socket.create_connection((target.host, target.port), timeout=args.timeout):
                pass
            probed_endpoints[endpoint_key] = (name, True, "TCP connect succeeded")
            report.add("PASS", label, "TCP connect succeeded")
        except OSError as exc:
            detail = f"TCP connect failed: {exc}"
            probed_endpoints[endpoint_key] = (name, False, detail)
            report.add("BLOCK", label, detail)

    # Static send-proxy/accept-proxy directives do not prove that the
    # receiving process parses the PROXY preamble or accepts real application
    # traffic. Keep this explicit warning in every runtime report.
    report.add(
        "WARN",
        "PROXY Protocol negotiation",
        "configuration directives are inspected; no PROXY preamble handshake or end-to-end client traffic is performed",
    )

    return report.finish()

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", default=os.environ.get("MTPROXYL_SETTINGS", "/opt/mtproxyl/settings.conf"))
    parser.add_argument("--config", default=os.environ.get("HAPROXY_CONFIG", "/opt/mtproxyl/haproxy-custom.cfg"))
    parser.add_argument("--service", default=os.environ.get("HAPROXY_SERVICE", "mtproxyl-haproxy.service"))
    parser.add_argument("--binary", default=os.environ.get("HAPROXY_BIN", "/opt/mtproxyl-haproxy/sbin/haproxy"))
    parser.add_argument("--systemctl", default="systemctl")
    parser.add_argument("--ss", default="ss")
    parser.add_argument("--proc-root", default="/proc",
                        help="procfs root used for read-only listener PID cgroup verification")
    parser.add_argument("--target-public-port", type=int, default=443)
    parser.add_argument("--xray-host", default=os.environ.get("XRAY_LOOPBACK_HOST", "127.0.0.1"))
    parser.add_argument("--xray-port", type=int, default=int(os.environ.get("XRAY_LOOPBACK_PORT", "1443")))
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--allow-missing-xray", action="store_true")
    parser.add_argument("--json", action="store_true", help="emit structured JSON report")
    args = parser.parse_args()
    if not 1 <= args.target_public_port <= 65535 or not 1 <= args.xray_port <= 65535:
        if args.json:
            print(json.dumps({
                "schema_version": 2,
                "inspector": "mtproxyl.runtime.inspect",
                "generated_at": generated_at(),
                "status": "BLOCKED",
                "counts": {"PASS": 0, "WARN": 0, "BLOCK": 1},
                "checks": [{"level": "BLOCK", "label": "port range", "detail": "invalid port range"}],
            }, separators=(",", ":")))
        else:
            print(_operator_text("[BLOCK] invalid port range", "[BLOCK] некорректный диапазон портов"))
        return 1
    args.require_xray = not args.allow_missing_xray
    try:
        return inspect(args)
    except subprocess.TimeoutExpired as exc:
        if args.json:
            print(json.dumps({
                "schema_version": 2,
                "inspector": "mtproxyl.runtime.inspect",
                "generated_at": generated_at(),
                "status": "BLOCKED",
                "counts": {"PASS": 0, "WARN": 0, "BLOCK": 1},
                "checks": [{"level": "BLOCK", "label": "command timeout", "detail": str(exc.cmd)}],
            }, ensure_ascii=False, separators=(",", ":")))
        else:
            print(_operator_text(f"[BLOCK] command timeout: {exc.cmd}",
                                 f"[BLOCK] превышено время ожидания команды: {exc.cmd}"))
        return 1


if __name__ == "__main__":
    sys.exit(main())