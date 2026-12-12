#!/usr/bin/env python3
"""Render an offline MTProxyL 1.8.21 shared-WEB HAProxy candidate.

The tool invokes only the pinned upstream pure config renderer, the local
Server Deployment HAProxy patcher, read-only system inspection, and the exact
HAProxy binary in config-test mode. It never sources settings.conf, writes the
active config, invokes an MTProxyL lifecycle command, reloads a service, or
changes firewall state.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import importlib.util
import ipaddress
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PINNED_VERSION = "1.8.21"
PINNED_COMMIT = "10b789b29a079be295a3bf850660832716a8bb83"
PINNED_SOURCE_BLOBS = {
    "mtproxyl.sh": "a254dd5c74080972840b55e6b8b17e6f707eeadb",
    "lib/front.sh": "b38e88033fb096d0230354077f1f186b35459709",
    "lib/web.sh": "f83f0ceb9cc0f8cbae4845500e14734bca28dd5c",
    "lib/web_hosts.sh": "2523df418e48af32a7d13f139b3d3d1eecc7cb75",
    "lib/selfmask.sh": "c342d49508b2f3ae74f3b5eaf52eafe6c62d638b",
    "lib/settings.sh": "8b132745ca22ab325662f0ba953d00169057853e",
}
SETTING_RE = re.compile(
    r'''^\s*([A-Z][A-Z0-9_]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$'''
)
DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)
SECTION_RE = re.compile(r"^\s*(global|defaults|frontend|backend|listen)\s*(\S+)?\s*$")
SERVER_RE = re.compile(
    r"^(\s*server\s+([A-Za-z0-9_.-]+)\s+)(\[[^]]+\]|[^\s:]+):(\d+)(.*)$"
)
BOOTSTRAP_BEGIN = "# BEGIN SERVER-DEPLOYMENT SNI BOOTSTRAP"
BOOTSTRAP_END = "# END SERVER-DEPLOYMENT SNI BOOTSTRAP"
RESERVED_ENV = {
    "PATH", "HOME", "PWD", "OLDPWD", "IFS", "CDPATH", "BASH_ENV", "ENV",
    "SHELLOPTS", "BASHOPTS", "PROMPT_COMMAND", "PS4", "LD_PRELOAD",
    "LD_LIBRARY_PATH", "PYTHONPATH", "GIT_DIR", "GIT_WORK_TREE",
}


class PreflightError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


_LABELS_RU = {
    "MTProxyL version/commit": "Версия и commit MTProxyL",
    "Public bind address": "Адрес публичной привязки",
    "WEB fingerprint seed": "Seed fingerprint WEB",
    "Target mode/domains": "Режим и домены назначения",
    "Endpoint map": "Карта конечных точек",
    "Xray PROXY contract": "Контракт PROXY для Xray",
    "Certificate SAN/expiry/key": "SAN, срок действия и ключ сертификата",
    "Port ownership handoff": "Передача владения портами",
    "HAProxy runtime identity": "Идентификатор работающей службы HAProxy",
    "Pre-enable settings snapshot": "Снимок настроек до включения WEB",
    "Active config ownership": "Проверка принадлежности активной конфигурации",
    "Candidate topology": "Топология подготовленного кандидата",
    "HAProxy syntax": "Проверка синтаксиса HAProxy",
    "Read-only safety": "Проверка отсутствия изменений",
}


_DETAILS_RU = {
    "matches reviewed Git blob": "совпадает с проверенным Git blob",
    "saved seed": "используется сохранённый seed",
    "deterministic render-only seed; settings remain untouched": "используется детерминированный seed только для рендеринга; настройки не изменяются",
    "native shared WEB and Remnawave/Selfmask SNI sets are distinct": "наборы SNI для встроенного общего WEB, Remnawave и Selfmask не пересекаются",
    "the dedicated 127.0.0.1:1443 inbound has explicit PROXY confirmation flags": "для выделенного inbound 127.0.0.1:1443 явно подтверждены оба параметра PROXY",
    "Selfmask and WEB names are covered by current matching certificate pairs": "текущие пары сертификатов покрывают имена Selfmask и WEB",
    "old direct Telemt port stopped; WEB TLS receiver remains free until candidate apply": "старый прямой порт Telemt остановлен; TLS-приёмник WEB останется свободным до применения кандидата",
    "active config is byte-identical to the pre-WEB snapshot and its base matches pinned upstream": "активная конфигурация побайтно совпадает со снимком до WEB, а её базовая часть соответствует закреплённому upstream",
    "Remnawave → Xray, WEB → PROXY-aware TLS, MTProto → private Telemt, Selfmask and bootstrap retained": "Remnawave → Xray, WEB → TLS с поддержкой PROXY, MTProto → приватный Telemt; Selfmask и bootstrap сохранены",
    "the exact installed binary accepted the separate candidate": "точно установленный бинарный файл принял отдельную кандидатную конфигурацию",
    "active config, settings, services, firewall and running units were not modified": "активная конфигурация, настройки, службы, firewall и работающие процессы не изменялись",
}


def _localize_label(label: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return label
    if label.startswith("Upstream source "):
        return "Исходный файл MTProxyL " + label[len("Upstream source "):]
    return _LABELS_RU.get(label, label)


def _localize_detail(detail: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return detail
    direct = _DETAILS_RU.get(detail)
    if direct:
        return direct
    if detail.startswith("PROXY_BIND_IP="):
        return "PROXY_BIND_IP=" + detail.split("=", 1)[1]
    if detail.startswith("settings changed outside the supported WEB transition:"):
        return "внепланово изменены настройки, не относящиеся к переходу WEB: " + detail.split(":", 1)[1].strip()
    return detail


class Report:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, detail: str) -> None:
        self.passed += 1
        print(f"[PASS] {_localize_label(label)}: {_localize_detail(detail)}")


def read_values(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise PreflightError(f"not a regular non-symlink file: {path}")
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = SETTING_RE.fullmatch(raw)
        if not match:
            continue
        key = match.group(1)
        value = next((part for part in match.groups()[1:] if part is not None), "")
        if key in values:
            raise PreflightError(f"duplicate setting {key} in {path} (line {number})")
        if key in RESERVED_ENV:
            raise PreflightError(f"reserved environment key {key} is not accepted from {path}")
        values[key] = value
    return values


def verify_upstream(mtproxyl_dir: pathlib.Path, git_command: str, report: Report) -> None:
    cli = mtproxyl_dir / "mtproxyl.sh"
    branch_file = mtproxyl_dir / ".branch"
    for relative, expected in PINNED_SOURCE_BLOBS.items():
        path = mtproxyl_dir / relative
        if path.is_symlink() or not path.is_file():
            raise PreflightError(f"pinned MTProxyL source is missing or symlinked: {path}")
        result = subprocess.run(
            [git_command, "-C", str(mtproxyl_dir), "hash-object", "--", relative],
            text=True, capture_output=True, check=False, timeout=10,
        )
        actual = result.stdout.strip() if result.returncode == 0 else ""
        if actual != expected:
            raise PreflightError(
                f"MTProxyL source drift at {relative}: expected blob {expected}, got {actual or result.stderr.strip()}"
            )
        report.ok(f"Upstream source {relative}", "matches reviewed Git blob")
    if cli.is_symlink() or not cli.is_file():
        raise PreflightError("MTProxyL entrypoint is missing or symlinked")
    version_match = re.search(
        r'^VERSION="([^"]+)"$', cli.read_text(encoding="utf-8"), re.MULTILINE
    )
    if not version_match or version_match.group(1) != PINNED_VERSION:
        raise PreflightError(
            f"MTProxyL VERSION must be {PINNED_VERSION}; found "
            f"{version_match.group(1) if version_match else '<missing>'}"
        )
    if branch_file.is_symlink() or not branch_file.is_file():
        raise PreflightError("MTProxyL .branch marker is missing or symlinked")
    branch = branch_file.read_text(encoding="utf-8").strip()
    if branch != PINNED_COMMIT:
        raise PreflightError(f"MTProxyL .branch marker must be {PINNED_COMMIT}; found {branch!r}")
    report.ok("MTProxyL version/commit", f"{PINNED_VERSION} / {PINNED_COMMIT}")


def valid_domain(value: str) -> bool:
    return len(value) <= 253 and bool(DOMAIN_RE.fullmatch(value.rstrip(".")))


def parse_domain_set(raw: str, label: str) -> list[str]:
    items = [part.strip().lower().rstrip(".") for part in re.split(r"[\s,]+", raw.strip()) if part.strip()]
    if not items:
        raise PreflightError(f"{label} must not be empty")
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not valid_domain(item):
            raise PreflightError(f"invalid hostname in {label}: {item!r}")
        if item in seen:
            raise PreflightError(f"duplicate hostname in {label}: {item!r}")
        seen.add(item)
        result.append(item)
    return result


def parse_web_hosts(settings: dict[str, str], web_domain: str) -> list[str]:
    result = [web_domain]
    for item in [part.strip().lower().rstrip(".") for part in settings.get("WEB_HOSTS", "").split(",") if part.strip()]:
        # The pinned embedded-HAProxy renderer emits literal `req.ssl_sni -i`
        # values, not wildcard ACL patterns. Do not pretend a wildcard works.
        if "*" in item:
            raise PreflightError(
                f"WEB_HOSTS wildcard {item!r} is unsupported by the pinned native HAProxy SNI renderer"
            )
        if not valid_domain(item):
            raise PreflightError(f"invalid WEB_HOSTS hostname {item!r}")
        result.append(item)
    return list(dict.fromkeys(result))


def host_sets_overlap(web_names: list[str], remnawave_names: list[str]) -> list[str]:
    return sorted(set(web_names) & set(remnawave_names))


def port_value(label: str, value: str) -> int:
    if not value.isdigit() or not 1 <= int(value) <= 65535:
        raise PreflightError(f"{label} is not a valid TCP port: {value!r}")
    return int(value)


def assert_target_settings(settings: dict[str, str], domains: dict[str, str],
                           ports: dict[str, str], services: dict[str, str],
                           report: Report) -> dict[str, object]:
    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("SELFMASK_CERT_MODE", "letsencrypt"),
        ("WEB_ENABLED", "true"),
        ("WEB_LAYOUT", "shared"),
        ("PROXY_MODE", "combined"),
    ):
        actual = settings.get(key, "")
        if actual.lower() != expected:
            raise PreflightError(f"target settings require {key}={expected}; found {actual or '<missing>'}")
    if settings.get("WEB_FRONTEND", "").strip().lower() == "haproxy-nginx":
        raise PreflightError("WEB_FRONTEND=haproxy-nginx is not the embedded MTProxyL HAProxy topology")
    if settings.get("PROXY_PORT", "") != "443":
        raise PreflightError("native embedded shared-WEB candidate requires PROXY_PORT=443")
    listen_addr = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip().lower()
    if listen_addr != "127.0.0.1":
        raise PreflightError(f"WEB_LISTEN_ADDR must be 127.0.0.1 for this deployment; found {listen_addr!r}")
    if settings.get("PROXY_PROTOCOL", "false").lower() == "true":
        raise PreflightError("global PROXY_PROTOCOL=true is not supported by this renderer")
    bind_ip = settings.get("PROXY_BIND_IP", "").strip()
    if bind_ip:
        try:
            parsed_bind_ip = ipaddress.ip_address(bind_ip)
        except ValueError as exc:
            raise PreflightError(f"PROXY_BIND_IP is not a valid IP literal: {bind_ip!r}") from exc
        if parsed_bind_ip.is_unspecified or parsed_bind_ip.is_loopback or parsed_bind_ip.is_multicast or parsed_bind_ip.is_link_local:
            raise PreflightError(f"PROXY_BIND_IP must be a unicast interface address, found {bind_ip!r}")
    report.ok("Public bind address", f"PROXY_BIND_IP={bind_ip or '<wildcard>'}")
    for setting_key, port_key in (
        ("WEB_TLS_PORT", "WEB_TLS_PORT"),
        ("WEB_MTPROXY_PORT", "MTPROTO_BACKEND_PORT"),
        ("WEB_LISTEN_PORT", "WEB_HTTP_PORT"),
    ):
        saved = settings.get(setting_key, "")
        configured = ports.get(port_key, "")
        if saved and configured and saved != configured:
            raise PreflightError(f"port configuration drift: settings.{setting_key}={saved} but ports.env {port_key}={configured}")
    report.ok("WEB fingerprint seed", "saved seed" if settings.get("WEB_FP_SEED") else "deterministic render-only seed; settings remain untouched")

    web_domain = domains.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    selfmask_domain = domains.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_web = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    if not saved_web:
        saved_web = "web." + settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    if not valid_domain(web_domain) or web_domain != saved_web:
        raise PreflightError(f"WEB_DOMAIN mismatch: domains.env={web_domain!r}, MTProxyL={saved_web!r}")
    if not valid_domain(selfmask_domain) or selfmask_domain != saved_selfmask:
        raise PreflightError(f"SELFMASK_DOMAIN mismatch: domains.env={selfmask_domain!r}, MTProxyL={saved_selfmask!r}")
    if web_domain == selfmask_domain:
        raise PreflightError("WEB_DOMAIN and SELFMASK_DOMAIN must be distinct")

    remnawave = parse_domain_set(domains.get("REMNAWAVE_SNI_DOMAINS", ""), "REMNAWAVE_SNI_DOMAINS")
    for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN"):
        value = domains.get(key, "").strip().lower().rstrip(".")
        if value and value not in remnawave:
            raise PreflightError(f"{key}={value!r} is not present in REMNAWAVE_SNI_DOMAINS")
    if web_domain in remnawave or selfmask_domain in remnawave:
        raise PreflightError("WEB or Selfmask domain overlaps REMNAWAVE_SNI_DOMAINS")
    names = parse_web_hosts(settings, web_domain)
    conflicts = host_sets_overlap(names, remnawave)
    if conflicts:
        raise PreflightError("WEB host selector(s) overlap Remnawave SNI: " + ", ".join(conflicts))

    bootstrap_telemt = port_value(
        "MTPROXYL_BOOTSTRAP_PORT",
        ports.get("MTPROXYL_BOOTSTRAP_PORT", services.get("MTPROXYL_BOOTSTRAP_PORT", "24443")),
    )
    bootstrap_listener = port_value(
        "HAPROXY_SNI_BOOTSTRAP_PORT", services.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444")
    )
    mtproto = port_value("WEB_MTPROXY_PORT", settings.get("WEB_MTPROXY_PORT", ports.get("MTPROTO_BACKEND_PORT", "15443")))
    web_tls = port_value("WEB_TLS_PORT", settings.get("WEB_TLS_PORT", ports.get("WEB_TLS_PORT", "15444")))
    web_http = port_value("WEB_LISTEN_PORT", settings.get("WEB_LISTEN_PORT", ports.get("WEB_HTTP_PORT", "15080")))
    selfmask = port_value("SELFMASK_NGINX_BACKEND_PORT", settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444"))
    static_port = 15481  # pinned MTProxyL 1.8.21 FRONT_STATIC_PORT
    all_ports = [80, 443, 1443, bootstrap_telemt, bootstrap_listener,
                 mtproto, web_tls, web_http, selfmask, static_port]
    if len(set(all_ports)) != len(all_ports):
        raise PreflightError("HTTP/HTTPS, Xray, bootstrap, WEB private, Selfmask and static-service ports must all be distinct")
    if settings.get("XRAY_LOOPBACK_PORT", "1443") != "1443":
        raise PreflightError("this design expects the dedicated Xray inbound on TCP/1443")
    if services.get("XRAY_SEND_PROXY", "0") != "1" or services.get("XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED", "0") != "1":
        raise PreflightError("services.env must confirm XRAY_SEND_PROXY=1 and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1")

    report.ok("Target mode/domains", "native shared WEB and Remnawave/Selfmask SNI sets are distinct")
    report.ok("Endpoint map", f"WEB MTProto 127.0.0.1:{mtproto}; WEB TLS 127.0.0.1:{web_tls}; WEB HTTP 127.0.0.1:{web_http}; Selfmask 127.0.0.1:{selfmask}; bootstrap :{bootstrap_listener}")
    report.ok("Xray PROXY contract", "the dedicated 127.0.0.1:1443 inbound has explicit PROXY confirmation flags")
    return {
        "web_domain": web_domain,
        "selfmask_domain": selfmask_domain,
        "remnawave": remnawave,
        "web_names": names,
        "bootstrap_telemt": bootstrap_telemt,
        "bootstrap_listener": bootstrap_listener,
        "mtproto": mtproto,
        "web_tls": web_tls,
        "web_http": web_http,
        "selfmask": selfmask,
        "static": static_port,
    }


def san_covers(sans: set[str], hostname: str) -> bool:
    hostname = hostname.lower().rstrip(".")
    if hostname in sans:
        return True
    labels = hostname.split(".")
    if len(labels) < 2:
        return False
    wildcard = "*." + ".".join(labels[1:])
    return wildcard in sans


def verify_certificates(settings: dict[str, str], state: dict[str, object],
                        lets_encrypt_dir: pathlib.Path, openssl_command: str,
                        report: Report) -> list[pathlib.Path]:
    selfmask_dir = lets_encrypt_dir / str(state["selfmask_domain"])
    web_dir = lets_encrypt_dir / str(state["web_domain"])

    def check_pair(directory: pathlib.Path, required_names: list[str], label: str) -> None:
        cert = directory / "fullchain.pem"
        key = directory / "privkey.pem"
        if not cert.is_file() or not key.is_file():
            raise PreflightError(f"{label} certificate/key pair is missing: {directory}")
        key_mode = key.stat().st_mode & 0o777
        if key_mode & 0o077:
            raise PreflightError(f"{label} private key permissions are too broad: {key_mode:04o}; group/other access is forbidden")
        expiry = subprocess.run(
            [openssl_command, "x509", "-in", str(cert), "-noout", "-checkend", "2592000"],
            text=True, capture_output=True, check=False, timeout=10,
        )
        if expiry.returncode:
            raise PreflightError(f"{label} certificate expires within 30 days or cannot be parsed")
        detail = subprocess.run(
            [openssl_command, "x509", "-in", str(cert), "-noout", "-text"],
            text=True, capture_output=True, check=False, timeout=10,
        )
        if detail.returncode:
            raise PreflightError(f"OpenSSL could not inspect {label} certificate SANs")
        sans = {value.lower().rstrip(".") for value in re.findall(r"DNS:([^,\s]+)", detail.stdout, re.IGNORECASE)}
        missing = sorted(name for name in required_names if not san_covers(sans, name))
        if missing:
            raise PreflightError(f"{label} certificate lacks SAN(s): {', '.join(missing)}")
        cert_pub = subprocess.run(
            [openssl_command, "x509", "-in", str(cert), "-pubkey", "-noout"],
            text=True, capture_output=True, check=False, timeout=10,
        )
        key_pub = subprocess.run(
            [openssl_command, "pkey", "-in", str(key), "-pubout"],
            text=True, capture_output=True, check=False, timeout=10,
        )
        if cert_pub.returncode or key_pub.returncode or cert_pub.stdout.strip() != key_pub.stdout.strip():
            raise PreflightError(f"{label} certificate and private key do not match")

    check_pair(selfmask_dir, [str(state["selfmask_domain"])], "Selfmask")
    own_web_pair = (web_dir / "fullchain.pem").is_file() and (web_dir / "privkey.pem").is_file()
    if own_web_pair:
        check_pair(web_dir, list(state["web_names"]), "WEB")
        cert_paths = [selfmask_dir / "fullchain.pem", selfmask_dir / "privkey.pem",
                      web_dir / "fullchain.pem", web_dir / "privkey.pem"]
    else:
        check_pair(selfmask_dir, [str(state["selfmask_domain"])] + list(state["web_names"]), "Shared Selfmask/WEB")
        cert_paths = [selfmask_dir / "fullchain.pem", selfmask_dir / "privkey.pem"]
    report.ok("Certificate SAN/expiry/key", "Selfmask and WEB names are covered by current matching certificate pairs")
    return cert_paths


def marker_block(text: str) -> tuple[str, str]:
    starts = [m.start() for m in re.finditer(re.escape(BOOTSTRAP_BEGIN), text)]
    ends = [m.start() for m in re.finditer(re.escape(BOOTSTRAP_END), text)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise PreflightError("active config must contain exactly one complete managed bootstrap marker pair")
    end_line = text.find("\n", ends[0])
    end = len(text) if end_line < 0 else end_line + 1
    return text[starts[0]:end], text[:starts[0]] + text[end:]


def section_map(text: str) -> dict[tuple[str, str], list[str]]:
    result: dict[tuple[str, str], list[str]] = {}
    current: tuple[str, str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = SECTION_RE.fullmatch(line)
        if match:
            current = (match.group(1), match.group(2) or "")
            if current in result:
                raise PreflightError(f"duplicate HAProxy section {current[0]} {current[1]}")
            result[current] = []
        elif current:
            result[current].append(raw)
    return result


def section_rows(sections: dict[tuple[str, str], list[str]], kind: str, name: str) -> list[str]:
    if (kind, name) not in sections:
        raise PreflightError(f"missing HAProxy section {kind} {name}")
    return sections[(kind, name)]


def find_server(rows: list[str], name: str) -> tuple[int, re.Match[str]]:
    matches = []
    for index, row in enumerate(rows):
        match = SERVER_RE.match(row)
        if match and match.group(2) == name:
            matches.append((index, match))
    if len(matches) != 1:
        raise PreflightError(f"expected one server {name}; found {len(matches)}")
    return matches[0]


def parse_endpoint(match: re.Match[str]) -> tuple[str, int]:
    return match.group(3).strip("[]"), int(match.group(4))


def has_option(options: str, option: str) -> bool:
    return re.search(rf"(?:^|\s){re.escape(option)}(?:\s|$)", options) is not None


def retarget_bootstrap(block: str, port: int, old_telemt_port: int,
                       new_telemt_port: int, domains: list[str]) -> str:
    sections = section_map(block)
    frontend = section_rows(sections, "frontend", "sd_bootstrap_sni")
    xray_backend = section_rows(sections, "backend", "sd_bootstrap_xray")
    telemt_backend = section_rows(sections, "backend", "sd_bootstrap_telemt")
    for rows, label in ((xray_backend, "sd_bootstrap_xray"),
                        (telemt_backend, "sd_bootstrap_telemt")):
        modes = [match.group(1).lower() for row in rows
                 if (match := re.match(r"^\s*mode\s+(\S+)", row))]
        if modes != ["tcp"]:
            raise PreflightError(f"{label} must declare mode tcp; found {modes}")

    binds = [line for line in frontend if re.match(r"^\s*bind\s+", line)]
    if len(binds) != 1 or not re.search(rf":{port}(?:\s|$)", binds[0]):
        raise PreflightError(f"managed bootstrap frontend must bind exactly TCP/{port}")
    acl_lines = [line for line in frontend if re.match(r"^\s*acl\s+sd_remnawave_sni\b", line)]
    routes = [line for line in frontend if re.match(r"^\s*use_backend\s+sd_bootstrap_xray\s+if\s+sd_remnawave_sni\b", line)]
    defaults = [line for line in frontend if re.match(r"^\s*default_backend\s+sd_bootstrap_telemt\b", line)]
    if len(acl_lines) != 1 or len(routes) != 1 or len(defaults) != 1:
        raise PreflightError("managed bootstrap frontend must contain one SNI ACL, Xray route and Telemt default")
    if not (frontend.index(acl_lines[0]) < frontend.index(routes[0]) < frontend.index(defaults[0])):
        raise PreflightError("bootstrap SNI ACL, Xray route and Telemt default are out of order")
    if not any(re.match(r"^\s*mode\s+tcp\b", row) for row in frontend):
        raise PreflightError("managed bootstrap frontend must run in TCP mode")
    actual_domains = acl_lines[0].split("-i", 1)[-1].strip().split()
    if [item.lower() for item in actual_domains] != domains:
        raise PreflightError("bootstrap Remnawave SNI allowlist differs from domains.env")

    _, xray = find_server(xray_backend, "xray")
    if parse_endpoint(xray) != ("127.0.0.1", 1443) or not has_option(xray.group(5), "send-proxy"):
        raise PreflightError("bootstrap Xray backend must remain 127.0.0.1:1443 with send-proxy")

    telemt_index, telemt = find_server(telemt_backend, "telemt")
    if parse_endpoint(telemt) != ("127.0.0.1", old_telemt_port):
        raise PreflightError(f"bootstrap Telemt backend must still target 127.0.0.1:{old_telemt_port}")
    if has_option(telemt.group(5), "send-proxy") or has_option(telemt.group(5), "send-proxy-v2"):
        raise PreflightError("old direct Telemt backend unexpectedly already sends PROXY")
    raw_line = telemt_backend[telemt_index]
    # section_map() intentionally strips line endings; preserve the marker's
    # physical line boundary so the END marker cannot become a server option.
    newline = "\r\n" if "\r\n" in block else "\n"
    options = telemt.group(5).strip()
    comment = ""
    comment_match = re.search(r"(?:^|[ \t])(#.*)$", options)
    if comment_match:
        comment = " " + comment_match.group(1).strip()
        options = options[:comment_match.start()].rstrip()
    new_line = f"{telemt.group(1)}127.0.0.1:{new_telemt_port}"
    if options:
        new_line += " " + options
    new_line += " send-proxy" + comment + newline

    lines = block.splitlines(keepends=True)
    indexes = [i for i, line in enumerate(lines) if (m := SERVER_RE.match(line)) and m.group(2) == "telemt"]
    if len(indexes) != 1:
        raise PreflightError("could not uniquely locate the managed bootstrap Telemt server line")
    lines[indexes[0]] = new_line
    return "".join(lines)


def make_bash_env(settings: dict[str, str], domains: dict[str, str],
                  ports: dict[str, str], services: dict[str, str],
                  mtproxyl_dir: pathlib.Path, lets_encrypt_dir: pathlib.Path,
                  proxy_port: str) -> dict[str, str]:
    # A shell environment inherited from an interactive root session is not
    # part of the saved MTProxyL state. Use a tight execution environment so
    # ambient variables cannot silently alter the generated HAProxy policy.
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
        "HOME": "/root",
        "LC_ALL": "C",
        "LANG": "C",
        "TERM": "dumb",
        "BASH_ENV": "",
    }
    env.update(settings)
    env.update(domains)
    env.update(ports)
    env.update(services)
    env["INSTALL_DIR"] = str(mtproxyl_dir)
    env["MTPROXYL_DIR"] = str(mtproxyl_dir)
    env["LETSENCRYPT_LIVE_DIR"] = str(lets_encrypt_dir)
    env["PROXY_PORT"] = proxy_port
    env["MTPROXYL_MODE"] = "manager"
    env["RENDER_EXPECT_WEB"] = "true" if settings.get("WEB_ENABLED", "false").lower() == "true" else "false"
    if not env.get("WEB_FP_SEED"):
        env["WEB_FP_SEED"] = "server-deployment-offline-render-v1"
    env["LC_ALL"] = "C"
    env["BASH_ENV"] = ""
    return env


BASH_RENDER = r'''
set -euo pipefail
source "${INSTALL_DIR}/lib/selfmask.sh"
source "${INSTALL_DIR}/lib/web.sh"
source "${INSTALL_DIR}/lib/front.sh"

log_error() { printf '%s\n' "$*" >&2; }

# Upstream web_fp_seed() saves settings when the seed is missing. Keep the
# offline renderer pure by returning a saved or deterministic ephemeral value.
web_fp_seed() {
    [ -n "${WEB_FP_SEED:-}" ] || return 1
    printf '%s' "$WEB_FP_SEED"
}

# This deployment uses Telemt, not MTDD's native TLS mode.
web_mtdd_native_tls() { return 1; }

# Pure formatter for a configured specific bind address; no networking.
proxy_listen_endpoint() {
    local host="${PROXY_BIND_IP:-}"
    if [[ "$host" == *:* && "$host" != \[*\] ]]; then
        printf '[%s]:%s' "$host" "$1"
    else
        printf '%s:%s' "$host" "$1"
    fi
}

# Retain upstream certificate selection while allowing a testable certificate root.
_selfmask_cert_dir() {
    printf '%s/%s' "$LETSENCRYPT_LIVE_DIR" "$SELFMASK_DOMAIN"
}
web_own_cert_dir() {
    printf '%s/%s' "$LETSENCRYPT_LIVE_DIR" "$(web_domain)"
}

_front_context
[ "$_FC_SELFMASK" = "true" ] || { echo "Selfmask context is not enabled" >&2; exit 31; }
[ "$_FC_WEB" = "${RENDER_EXPECT_WEB:-true}" ] || { echo "WEB context does not match render mode" >&2; exit 32; }
[ -f "${_FC_CERT_DIR}/fullchain.pem" ] && [ -f "${_FC_CERT_DIR}/privkey.pem" ] || {
    echo "Selfmask certificate pair is missing" >&2
    exit 33
}
if [ "$_FC_WEB" = "true" ]; then
    [ -f "${_FC_WEB_CERT_DIR}/fullchain.pem" ] && [ -f "${_FC_WEB_CERT_DIR}/privkey.pem" ] || {
        echo "WEB certificate pair is missing" >&2
        exit 34
    }
fi
_front_haproxy_conf
'''


def render_upstream(mtproxyl_dir: pathlib.Path, settings: dict[str, str],
                    domains: dict[str, str], ports: dict[str, str],
                    services: dict[str, str], lets_encrypt_dir: pathlib.Path,
                    proxy_port: str) -> str:
    env = make_bash_env(settings, domains, ports, services, mtproxyl_dir, lets_encrypt_dir, proxy_port)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", BASH_RENDER],
        text=True, capture_output=True, check=False, env=env, timeout=30,
        cwd=str(mtproxyl_dir),
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise PreflightError(f"isolated upstream renderer failed (exit {result.returncode}): {detail}")
    if not result.stdout.startswith("# MTProxyL"):
        raise PreflightError("upstream renderer returned an unexpected or empty HAProxy config")
    return result.stdout


def import_patcher():
    path = ROOT / "lib" / "haproxy_config.py"
    spec = importlib.util.spec_from_file_location("server_deployment_haproxy_config", path)
    if not spec or not spec.loader:
        raise PreflightError(f"cannot load local HAProxy patcher: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assert_old_base_matches(active_without_marker: str, expected: str) -> None:
    if active_without_marker == expected:
        return
    diff = "".join(list(difflib.unified_diff(
        expected.splitlines(keepends=True),
        active_without_marker.splitlines(keepends=True),
        fromfile="pinned-upstream-bootstrap-base",
        tofile="active-config-with-managed-block-removed",
    ))[:100])
    raise PreflightError(
        "active HAProxy config contains unowned edits or does not match pinned MTProxyL output; "
        "refusing to overwrite it. First diff lines:\n" + diff
    )


def validate_candidate(text: str, state: dict[str, object]) -> None:
    sections = section_map(text)

    def require_mode(rows: list[str], expected: str, label: str) -> None:
        modes = [match.group(1).lower() for row in rows
                 if (match := re.match(r"^\s*mode\s+(\S+)", row))]
        if modes != [expected]:
            raise PreflightError(f"{label} must declare mode {expected}; found {modes}")

    public = section_rows(sections, "frontend", "mtproxyl_public")
    require_mode(public, "tcp", "mtproxyl_public")
    if not any(re.match(r"^\s*tcp-request\s+inspect-delay\b", row) for row in public):
        raise PreflightError("mtproxyl_public must inspect ClientHello before SNI routing")
    if not any(re.match(r"^\s*tcp-request\s+content\s+accept\s+if\s+\{\s*req\.ssl_hello_type\s+1\s*\}", row) for row in public):
        raise PreflightError("mtproxyl_public must accept a parsed TLS ClientHello")
    public_binds = [re.match(r"^\s*bind\s+(\S+)", row).group(1)
                    for row in public if re.match(r"^\s*bind\s+", row)]
    if not public_binds or any(not re.search(r":443(?:\s|$)", token) for token in public_binds):
        raise PreflightError("all mtproxyl_public binds must use public TCP/443")
    acl_line = next((row for row in public if re.match(r"^\s*acl\s+remnawave_sni\b", row)), "")
    route_line = next((row for row in public if re.match(r"^\s*use_backend\s+remnawave_xray\s+if\s+remnawave_sni\b", row)), "")
    web_routes = [row for row in public if re.match(
        r"^\s*use_backend\s+mtproxyl_web_tls\s+if\b", row
    ) and "req.ssl_sni" in row]
    web_line = web_routes[0] if len(web_routes) == 1 else ""
    default_line = next((row for row in public if re.match(r"^\s*default_backend\s+mtproxyl_mtproto\b", row)), "")
    if not all((acl_line, route_line, web_line, default_line)):
        raise PreflightError("public SNI frontend is missing the Remnawave, WEB or MTProto route")
    actual_web_names = [item.lower() for item in web_line.split("-i", 1)[-1].replace("}", " ").split()]
    if actual_web_names != state["web_names"]:
        raise PreflightError("rendered WEB SNI names differ from WEB_DOMAIN / WEB_HOSTS settings")
    if public.index(acl_line) >= public.index(route_line) or public.index(route_line) >= public.index(web_line):
        raise PreflightError("SNI precedence must be Remnawave first, WEB second, MTProto default last")
    if [x.lower() for x in acl_line.split("-i", 1)[-1].strip().split()] != state["remnawave"]:
        raise PreflightError("rendered Remnawave SNI ACL differs from domains.env")

    xray = section_rows(sections, "backend", "remnawave_xray")
    _, xray_server = find_server(xray, "remnawave")
    if parse_endpoint(xray_server) != ("127.0.0.1", 1443) or not has_option(xray_server.group(5), "send-proxy"):
        raise PreflightError("Remnawave Xray backend must target 127.0.0.1:1443 with send-proxy")

    mtproto = section_rows(sections, "backend", "mtproxyl_mtproto")
    require_mode(mtproto, "tcp", "mtproxyl_mtproto")
    _, mtproto_server = find_server(mtproto, "mtproto")
    if parse_endpoint(mtproto_server) != ("127.0.0.1", state["mtproto"]) or not has_option(mtproto_server.group(5), "send-proxy"):
        raise PreflightError("MTProto backend must target the private Telemt listener with send-proxy")

    web_tls = section_rows(sections, "backend", "mtproxyl_web_tls")
    require_mode(web_tls, "tcp", "mtproxyl_web_tls")
    _, web_tls_server = find_server(web_tls, "web_tls")
    if parse_endpoint(web_tls_server) != ("127.0.0.1", state["web_tls"]) or not has_option(web_tls_server.group(5), "send-proxy"):
        raise PreflightError("WEB TLS backend must send PROXY to the local accept-proxy frontend")
    web_front = section_rows(sections, "frontend", "mtproxyl_web")
    web_defaults = [row for row in web_front if re.match(r"^\s*default_backend\s+\S+", row)]
    if web_defaults != ["    default_backend mtproxyl_web_backend"]:
        raise PreflightError("WEB TLS frontend must route to mtproxyl_web_backend")
    web_tls_binds = [row for row in web_front if re.match(r"^\s*bind\s+", row)]
    if len(web_tls_binds) != 1 or not (
        re.search(rf"\bbind\s+127\.0\.0\.1:{state['web_tls']}\b", web_tls_binds[0])
        and has_option(web_tls_binds[0], "accept-proxy")
        and has_option(web_tls_binds[0], "ssl")
    ):
        raise PreflightError("WEB TLS frontend must have exactly one loopback bind and accept PROXY before SSL")

    web_backend = section_rows(sections, "backend", "mtproxyl_web_backend")
    _, web_server = find_server(web_backend, "web")
    if parse_endpoint(web_server) != ("127.0.0.1", state["web_http"]):
        raise PreflightError("WEB HTTP backend must target the private Telemt WEB listener")
    if has_option(web_server.group(5), "send-proxy") or has_option(web_server.group(5), "send-proxy-v2"):
        raise PreflightError("Telemt WEB HTTP listener must not receive a PROXY header")

    selfmask_front = section_rows(sections, "frontend", "mtproxyl_selfmask")
    if not any(re.match(r"^\s*default_backend\s+mtproxyl_site\s*$", row) for row in selfmask_front):
        raise PreflightError("Selfmask frontend must route to mtproxyl_site")
    selfmask_binds = [row for row in selfmask_front if re.match(r"^\s*bind\s+", row)]
    if len(selfmask_binds) != 1 or not re.search(rf"\bbind\s+127\.0\.0\.1:{state['selfmask']}\b", selfmask_binds[0]):
        raise PreflightError("Selfmask frontend must have exactly one loopback bind on its configured port")

    bootstrap = section_rows(sections, "frontend", "sd_bootstrap_sni")
    require_mode(bootstrap, "tcp", "sd_bootstrap_sni")
    bootstrap_acl = [row for row in bootstrap if re.match(r"^\s*acl\s+sd_remnawave_sni\b", row)]
    bootstrap_route = [row for row in bootstrap if re.match(r"^\s*use_backend\s+sd_bootstrap_xray\s+if\s+sd_remnawave_sni\b", row)]
    bootstrap_default = [row for row in bootstrap if re.match(r"^\s*default_backend\s+sd_bootstrap_telemt\s*$", row)]
    if len(bootstrap_acl) != 1 or len(bootstrap_route) != 1 or len(bootstrap_default) != 1:
        raise PreflightError("managed bootstrap SNI frontend is missing its unique ACL, Xray route or Telemt default")
    if not (bootstrap.index(bootstrap_acl[0]) < bootstrap.index(bootstrap_route[0]) < bootstrap.index(bootstrap_default[0])):
        raise PreflightError("bootstrap SNI ACL, Xray route and Telemt default are out of order")
    if [x.lower() for x in bootstrap_acl[0].split("-i", 1)[-1].split()] != state["remnawave"]:
        raise PreflightError("candidate bootstrap SNI allowlist differs from domains.env")
    if not any(re.search(rf"\bbind\s+\*:{state['bootstrap_listener']}\b", row) for row in bootstrap):
        raise PreflightError("managed SNI bootstrap frontend was not retained on its configured port")
    boot_xray = section_rows(sections, "backend", "sd_bootstrap_xray")
    require_mode(boot_xray, "tcp", "sd_bootstrap_xray")
    _, boot_xray_server = find_server(boot_xray, "xray")
    if parse_endpoint(boot_xray_server) != ("127.0.0.1", 1443) or not has_option(boot_xray_server.group(5), "send-proxy"):
        raise PreflightError("bootstrap Xray backend is not preserved with send-proxy")
    boot_telemt = section_rows(sections, "backend", "sd_bootstrap_telemt")
    require_mode(boot_telemt, "tcp", "sd_bootstrap_telemt")
    _, boot_telemt_server = find_server(boot_telemt, "telemt")
    if parse_endpoint(boot_telemt_server) != ("127.0.0.1", state["mtproto"]) or not has_option(boot_telemt_server.group(5), "send-proxy"):
        raise PreflightError("bootstrap Telemt backend was not migrated to the private PROXY-aware listener")

    site = section_rows(sections, "backend", "mtproxyl_site")
    _, site_server = find_server(site, "site")
    static = section_rows(sections, "backend", "mtproxyl_static")
    _, static_server = find_server(static, "static")
    expected_static = ("127.0.0.1", state["static"])
    if parse_endpoint(site_server) != expected_static or parse_endpoint(static_server) != expected_static:
        raise PreflightError("Selfmask site and HTTP static backends must share the pinned loopback static service")

    http = section_rows(sections, "frontend", "mtproxyl_http")
    if not any(re.match(r"^\s*default_backend\s+mtproxyl_static\s*$", row) for row in http):
        raise PreflightError("HTTP/ACME frontend must route challenges to mtproxyl_static")
    http_binds = [re.match(r"^\s*bind\s+(\S+)", row).group(1)
                  for row in http if re.match(r"^\s*bind\s+", row)]
    if not http_binds or any(not re.search(r":80(?:\s|$)", token) for token in http_binds):
        raise PreflightError("all Let's Encrypt HTTP frontend binds must use TCP/80")

    for (kind, name), rows in sections.items():
        if kind not in {"frontend", "listen"}:
            continue
        for row in rows:
            match = re.match(r"^\s*bind\s+(\S+)", row)
            if not match:
                continue
            target = match.group(1)
            port_match = re.search(r":(\d+)$", target)
            if not port_match:
                continue
            port = int(port_match.group(1))
            if port in {state["mtproto"], state["web_tls"], state["web_http"], state["selfmask"]}:
                if not target.startswith("127.0.0.1:") and not target.startswith("[::1]:"):
                    raise PreflightError(f"private port {port} is not loopback-bound in {kind} {name}")


def listener_snapshot(ss_command: str) -> list[tuple[str, int, set[str]]]:
    result = subprocess.run(
        [ss_command, "-H", "-lntp"], text=True, capture_output=True,
        check=False, timeout=10,
    )
    if result.returncode:
        raise PreflightError(f"ss listener inspection failed: {(result.stderr or result.stdout).strip()}")
    listeners = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0] != "LISTEN" or ":" not in fields[3]:
            continue
        host, raw_port = fields[3].rsplit(":", 1)
        try:
            port = int(raw_port)
        except ValueError:
            continue
        owners = set(re.findall(r'users:\(\("([^"]+)"', line))
        listeners.append((host.strip("[]"), port, owners))
    return listeners


def check_runtime_handoff(args: argparse.Namespace, services: dict[str, str], state: dict[str, object], report: Report) -> None:
    listeners = listener_snapshot(args.ss_command)

    def for_port(port: int):
        return [(host, owners) for host, value, owners in listeners if value == port]

    def owner_hint(port: int, hint: str, label: str, *,
                   loopback: bool = False, public: bool = False) -> None:
        found = for_port(port)

        def host_is_loopback(host: str) -> bool:
            try:
                return ipaddress.ip_address(host).is_loopback
            except ValueError:
                return host.lower() in {"localhost", "localhost."}

        ok = bool(found) and all(
            bool(owners) and all(hint.lower() in owner.lower() for owner in owners)
            and (not loopback or host_is_loopback(host))
            and (not public or not host_is_loopback(host))
            for host, owners in found
        )
        if not ok:
            scope = "loopback" if loopback else ("public/non-loopback" if public else "any bind scope")
            raise PreflightError(
                f"{label} on :{port} is not exclusively owned by {hint!r} at {scope}: {found}"
            )
        report.ok(label, f":{port} -> {hint}")

    xray_hint = services.get("XRAY_LISTENER_PROCESS_HINT", "rw-core")
    telemt_hint = services.get("MTPROXYL_LISTENER_PROCESS_HINT", "logwatchd")
    haproxy_hint = "haproxy"
    owner_hint(443, xray_hint, "Public Xray :443 remains owner", public=True)
    owner_hint(80, haproxy_hint, "HTTP/ACME frontend remains on HAProxy", public=True)
    owner_hint(1443, xray_hint, "Dedicated loopback Xray inbound", loopback=True)
    owner_hint(int(state["mtproto"]), telemt_hint, "Private Telemt MTProto listener", loopback=True)
    owner_hint(int(state["web_http"]), telemt_hint, "Private Telemt WEB HTTP listener", loopback=True)
    owner_hint(int(state["bootstrap_listener"]), haproxy_hint, "Temporary SNI bootstrap listener", public=True)
    owner_hint(int(state["selfmask"]), haproxy_hint, "Existing Selfmask frontend", loopback=True)
    owner_hint(int(state["static"]), "mtproxyl-static", "Selfmask static content listener", loopback=True)

    for port, label in (
        (int(state["bootstrap_telemt"]), "Old direct Telemt listener"),
        (int(state["web_tls"]), "Future WEB TLS receiver"),
    ):
        if for_port(port):
            raise PreflightError(f"{label} port :{port} must be free before candidate activation; found {for_port(port)}")
    report.ok("Port ownership handoff", "old direct Telemt port stopped; WEB TLS receiver remains free until candidate apply")

    unit = subprocess.run(
        [args.systemctl_command, "show", args.systemd_unit, "--no-page", "-p", "LoadState",
         "-p", "ActiveState", "-p", "SubState", "-p", "ExecStart"],
        text=True, capture_output=True, check=False, timeout=10,
    )
    if unit.returncode:
        raise PreflightError(f"systemd unit inspection failed: {(unit.stderr or unit.stdout).strip()}")
    props = dict(line.split("=", 1) for line in unit.stdout.splitlines() if "=" in line)
    if props.get("LoadState") != "loaded" or props.get("ActiveState") != "active" or props.get("SubState") != "running":
        raise PreflightError(f"{args.systemd_unit} must be loaded/active/running; found {props}")
    exec_start = props.get("ExecStart", "")
    if str(args.haproxy_binary) not in exec_start or str(args.active_config) not in exec_start:
        raise PreflightError("active systemd unit does not reference the supplied HAProxy binary and config")
    report.ok("HAProxy runtime identity", f"{args.systemd_unit} active with expected binary and active config")


def build_patch_args(patcher, source: pathlib.Path, target: pathlib.Path,
                     settings: dict[str, str], domains: dict[str, str],
                     state: dict[str, object]):
    from argparse import Namespace
    return Namespace(
        source=str(source), target=str(target),
        domains=" ".join(state["remnawave"]),
        web_domain=str(state["web_domain"]),
        redirect_domains="", acme_host="127.0.0.1", acme_port="18080",
        xray_send_proxy="1",
        http_port="80", https_port="443", xray_port="1443",
        mtproto_port=str(state["mtproto"]), web_tls_port=str(state["web_tls"]),
        web_http_port=str(state["web_http"]), static_port="15481",
        selfsteal_backend_port="15481", selfsteal_port=str(state["selfmask"]),
        xray_host="127.0.0.1", mtproto_host="127.0.0.1",
        web_tls_host="127.0.0.1", web_http_host="127.0.0.1",
        static_host="127.0.0.1", selfsteal_backend_host="127.0.0.1",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mtproxyl-dir", type=pathlib.Path, required=True)
    parser.add_argument("--settings", type=pathlib.Path, required=True)
    parser.add_argument("--domains", type=pathlib.Path, required=True)
    parser.add_argument("--ports", type=pathlib.Path, required=True)
    parser.add_argument("--services", type=pathlib.Path, required=True)
    parser.add_argument("--active-config", type=pathlib.Path, required=True)
    parser.add_argument("--baseline-config", type=pathlib.Path, required=True,
                        help="byte-for-byte copy of the custom config captured before WEB enable")
    parser.add_argument("--baseline-settings", type=pathlib.Path, required=True,
                        help="settings.conf snapshot captured in the WEB-disabled bootstrap state")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--haproxy-binary", type=pathlib.Path, required=True)
    parser.add_argument("--lets-encrypt-dir", type=pathlib.Path, default=pathlib.Path("/etc/letsencrypt/live"))
    parser.add_argument("--git-command", default="git")
    parser.add_argument("--ss-command", default="ss")
    parser.add_argument("--openssl-command", default="openssl")
    parser.add_argument("--systemctl-command", default="systemctl")
    parser.add_argument("--systemd-unit", default="mtproxyl-haproxy.service")
    parser.add_argument("--show-diff", action="store_true",
                        help="print a unified active-config vs candidate diff after successful validation")
    args = parser.parse_args()

    report = Report()
    try:
        mtproxyl_dir = args.mtproxyl_dir
        if mtproxyl_dir.is_symlink() or not mtproxyl_dir.is_dir():
            raise PreflightError(f"MTProxyL installation directory is missing or symlinked: {mtproxyl_dir}")
        verify_upstream(mtproxyl_dir, args.git_command, report)
        settings = read_values(args.settings)
        baseline_settings = read_values(args.baseline_settings)
        domains_env = read_values(args.domains)
        ports = read_values(args.ports)
        services = read_values(args.services)
        state = assert_target_settings(settings, domains_env, ports, services, report)

        # WEB enable changes three intended state keys; WEB_FP_SEED may also
        # be initialized by upstream. Require the pre-enable snapshot so the
        # old HAProxy baseline can be rendered from its actual saved settings.
        allowed_transition = {"WEB_ENABLED", "PROXY_MODE", "PROXY_PORT", "WEB_FP_SEED"}
        all_keys = set(settings) | set(baseline_settings)
        changed = {key for key in all_keys if settings.get(key) != baseline_settings.get(key)}
        unexpected = sorted(changed - allowed_transition)
        if unexpected:
            raise PreflightError("settings changed outside the supported WEB transition: " + ", ".join(unexpected))
        if baseline_settings.get("WEB_ENABLED", "").lower() != "false":
            raise PreflightError("baseline settings snapshot must have WEB_ENABLED=false")
        if baseline_settings.get("PROXY_MODE", "").lower() != "mtproto":
            raise PreflightError("baseline settings snapshot must have PROXY_MODE=mtproto")
        if baseline_settings.get("PROXY_PORT", "") != str(state["bootstrap_telemt"]):
            raise PreflightError("baseline settings PROXY_PORT does not match the old direct Telemt port")
        report.ok("Pre-enable settings snapshot", "only WEB_ENABLED / PROXY_MODE / PROXY_PORT (and optional WEB_FP_SEED initialization) changed")

        certificate_paths = verify_certificates(settings, state, args.lets_encrypt_dir, args.openssl_command, report)

        active = args.active_config
        output = args.output
        if active.is_symlink() or not active.is_file() or not os.access(active, os.R_OK):
            raise PreflightError(f"active config is not a readable regular file: {active}")
        if output.exists() or output.is_symlink():
            raise PreflightError(f"candidate output already exists; refusing overwrite: {output}")
        if not output.parent.is_dir() or output.parent.is_symlink():
            raise PreflightError(f"candidate output directory must already exist and not be a symlink: {output.parent}")
        if active.resolve() == output.resolve():
            raise PreflightError("candidate output must not be the active HAProxy config")
        if args.haproxy_binary.is_symlink() or not args.haproxy_binary.is_file() or not os.access(args.haproxy_binary, os.X_OK):
            raise PreflightError(f"HAProxy binary is not an executable regular file: {args.haproxy_binary}")

        baseline_config = args.baseline_config
        if baseline_config.is_symlink() or not baseline_config.is_file() or not os.access(baseline_config, os.R_OK):
            raise PreflightError(f"baseline HAProxy config is not a readable regular file: {baseline_config}")
        baseline_settings_path = args.baseline_settings
        baseline_bytes = baseline_config.read_bytes()
        active_bytes = active.read_bytes()
        if active_bytes != baseline_bytes:
            raise PreflightError("active custom HAProxy config differs from the pre-WEB snapshot; refuse rebase")
        active_digest = hashlib.sha256(active_bytes).hexdigest()
        watched_paths = [args.settings, args.baseline_settings, args.domains, args.ports,
                         args.services, active, baseline_config, mtproxyl_dir / ".branch"] + [
                             mtproxyl_dir / item for item in PINNED_SOURCE_BLOBS
                         ]
        watched_paths.extend(certificate_paths)
        watched_paths.append(args.haproxy_binary)
        watched_hashes = {path: sha256(path.read_bytes()) for path in watched_paths}
        active_text = active_bytes.decode("utf-8")
        baseline_text = baseline_bytes.decode("utf-8")
        bootstrap, baseline_base = marker_block(baseline_text)

        # Re-render from the saved WEB-disabled settings snapshot, not current
        # settings after WEB enable may have initialized WEB_FP_SEED.
        old_base = render_upstream(
            mtproxyl_dir, baseline_settings, domains_env, ports, services,
            args.lets_encrypt_dir, str(state["bootstrap_telemt"]),
        )
        assert_old_base_matches(baseline_base, old_base)
        report.ok("Active config ownership", "active config is byte-identical to the pre-WEB snapshot and its base matches pinned upstream")

        check_runtime_handoff(args, services, state, report)
        updated_bootstrap = retarget_bootstrap(
            bootstrap, int(state["bootstrap_listener"]), int(state["bootstrap_telemt"]),
            int(state["mtproto"]), state["remnawave"],
        )
        patcher = import_patcher()

        with tempfile.TemporaryDirectory(prefix="mtproxyl-offline-render-", dir=str(output.parent)) as tmpdir:
            temp = pathlib.Path(tmpdir)
            target_base = render_upstream(
                mtproxyl_dir, settings, domains_env, ports, services,
                args.lets_encrypt_dir, "443",
            )
            base_path = temp / "upstream-base.cfg"
            patched_path = temp / "patched-base.cfg"
            base_path.write_text(target_base, encoding="utf-8", newline="")
            patch_args = build_patch_args(patcher, base_path, patched_path, settings, domains_env, state)
            patcher.patch(patch_args)
            patched = patched_path.read_text(encoding="utf-8")
            candidate = patched
            if candidate and not candidate.endswith(("\n", "\r")):
                candidate += "\n"
            if candidate and not candidate.endswith("\n\n"):
                candidate += "\n"
            candidate += updated_bootstrap
            validate_candidate(candidate, state)
            report.ok("Candidate topology", "Remnawave → Xray, WEB → PROXY-aware TLS, MTProto → private Telemt, Selfmask and bootstrap retained")

            candidate_temp = temp / "candidate.cfg"
            candidate_temp.write_text(candidate, encoding="utf-8", newline="")
            syntax = subprocess.run(
                [str(args.haproxy_binary), "-c", "-q", "-f", str(candidate_temp)],
                text=True, capture_output=True, check=False, timeout=30,
            )
            if syntax.returncode:
                raise PreflightError(
                    f"HAProxy rejected offline candidate (exit {syntax.returncode}): "
                    f"{(syntax.stderr or syntax.stdout).strip()}"
                )
            report.ok("HAProxy syntax", "the exact installed binary accepted the separate candidate")

            # Fail closed if any source/config/certificate changed while the
            # candidate was being generated. This is not a filesystem lock,
            # but it detects ordinary concurrent edits before publishing.
            for watched, digest in watched_hashes.items():
                if sha256(watched.read_bytes()) != digest:
                    raise PreflightError(f"input changed during offline rendering: {watched}; candidate discarded")
            fd, temp_name = tempfile.mkstemp(prefix=f".{output.name}.", dir=str(output.parent))
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(candidate.encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temp_name, 0o600)
                try:
                    # link() is atomic and fails with EEXIST; unlike replace(),
                    # it can never overwrite a candidate another process made.
                    os.link(temp_name, output, follow_symlinks=False)
                except FileExistsError as exc:
                    raise PreflightError(f"candidate output appeared during render; refusing overwrite: {output}") from exc
            finally:
                try:
                    os.unlink(temp_name)
                except FileNotFoundError:
                    pass

        report.ok("Read-only safety", "active config, settings, services, firewall and running units were not modified")
        print(_operator_text(f"Active config SHA-256: {active_digest}",
                             f"SHA-256 активной конфигурации: {active_digest}"))
        candidate_digest = sha256(output.read_bytes())
        print(_operator_text(f"Candidate SHA-256: {candidate_digest}",
                             f"SHA-256 кандидатной конфигурации: {candidate_digest}"))
        if args.show_diff:
            diff = difflib.unified_diff(
                active_text.splitlines(keepends=True), output.read_text(encoding="utf-8").splitlines(keepends=True),
                fromfile=str(active), tofile=str(output),
            )
            print(_operator_text("--- Candidate diff ---", "--- Различия кандидатной конфигурации ---"))
            sys.stdout.writelines(diff)
        port_map = (f"public :443; bootstrap :{state['bootstrap_listener']}; "
                    f"WEB TLS 127.0.0.1:{state['web_tls']}; Telemt MTProto 127.0.0.1:{state['mtproto']}; "
                    f"Telemt WEB HTTP 127.0.0.1:{state['web_http']}")
        print(_operator_text(f"Candidate port map: {port_map}",
                             f"Карта портов кандидата: {port_map}"))
        print(_operator_text(
            f"CANDIDATE READY ({report.passed} checks passed); no service reload or public-port handover was performed.",
            f"КАНДИДАТ ГОТОВ ({report.passed} проверок пройдено); службы не перезапускались, публичный порт не переключался."
        ))
        return 0
    except (OSError, UnicodeError, ValueError, PreflightError, subprocess.TimeoutExpired) as exc:
        detail = _operator_text(
            f"Unable to prepare the HAProxy candidate: {exc}",
            f"Не удалось подготовить кандидатную конфигурацию HAProxy: {exc}",
        )
        print(_operator_text("ERROR:", "ОШИБКА:") + f" {detail}", file=sys.stderr)
        print(_operator_text(
            "MTProxyL offline renderer: BLOCKED; active configuration and services were not changed.",
            "Предпросмотр WEB не пройден: активная конфигурация и службы не изменялись."
        ))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
