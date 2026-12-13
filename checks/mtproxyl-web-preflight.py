#!/usr/bin/env python3
"""Read-only preflight for the pinned MTProxyL 1.8.21 WEB shared-mode transition.

This check never invokes the upstream WEB enable command, changes settings,
writes files, restarts services, or edits firewall rules. It verifies that the
bootstrap state has been deliberately quiesced and that WEB prerequisites pass.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import pathlib
import re
import subprocess
import sys

# Share the exact compatibility policy with release discovery.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from mtproxyl_compatibility import CompatibilityRegistryError, load_registry, verified_version
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$",
    re.IGNORECASE,
)
IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


_LABELS_RU = {
    "WEB activation state": "Состояние активации WEB",
    "PROXY_MODE": "Режим PROXY_MODE",
    "Telemt WEB bind scope": "Адрес привязки WEB в Telemt",
    "WEB public A record": "Публичная A-запись WEB",
    "Bootstrap SNI config bind": "Привязка bootstrap SNI в конфигурации",
    "HAProxy syntax": "Синтаксис HAProxy",
    "systemd unit": "Юнит systemd",
    "systemd ExecStart": "Команда ExecStart systemd",
    "Selfmask backend port": "Порт backend Selfmask",
    "Configuration files": "Файлы конфигурации",
    "MTProxyL source files": "Исходные файлы MTProxyL",
    "MTProxyL version": "Версия MTProxyL",
    "MTProxyL commit marker": "Маркер commit MTProxyL",
    "Current Telemt state": "Состояние Telemt",
    "MTProxyL protection state": "Состояние защиты MTProxyL",
    "WEB / Selfmask SNI separation": "Разделение SNI WEB и Selfmask",
    "Selfmask / WEB port separation": "Разделение портов Selfmask и WEB",
    "WEB frontend topology": "Топология WEB frontend",
    "Telemt listener handover state": "Состояние переключения listener Telemt",
    "Temporary SNI listener": "Временный SNI listener",
    "WEB TLS certificate": "TLS-сертификат WEB",
    "SNI collision check": "Проверка конфликтов SNI",
    "Socket inventory": "Список TCP-сокетов",
    "Public Xray :443 preserved": "Публичный порт Xray :443 сохранён",
    "No premature HAProxy :443 bind": "HAProxy не занял :443 преждевременно",
    "Active HAProxy config": "Активная конфигурация HAProxy",
    "Active config public bind": "Публичная привязка активной конфигурации",
    "WEB DNS origin agreement": "Соответствие DNS WEB адресу VPS",
    "Public WEB SNI route": "Публичный SNI-маршрут WEB",
    "Public MTProto fallback": "Резервный маршрут MTProto",
    "Selfmask loopback-only bind": "Привязка Selfmask только к loopback",
    "Selfmask port agreement": "Соответствие порта Selfmask",
    "Selfmask bind port": "Порт привязки Selfmask",
    "PROXY_PORT change side effects": "Последствия изменения PROXY_PORT",
    "WEB public port prerequisite": "Проверка публичного порта WEB",
}


def _localized_label(label: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return label
    direct = _LABELS_RU.get(label)
    if direct:
        return direct
    if label.startswith("MTProxyL source integrity "):
        return "Целостность исходного файла MTProxyL " + label[len("MTProxyL source integrity "):]
    if label.endswith(" reservation"):
        return "Резервирование порта " + label[:-len(" reservation")]
    if label.startswith("systemd "):
        return "Параметр systemd " + label[len("systemd "):]
    if label.endswith(" routed to Xray"):
        return label[:-len(" routed to Xray")] + " направлен в Xray"
    return label


def _localized_detail(detail: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return detail
    exact = {
        "certificate expires within 30 days or cannot be parsed": "срок действия сертификата истекает менее чем через 30 дней или сертификат не читается",
        "OpenSSL could not read certificate SANs": "OpenSSL не смог прочитать SAN сертификата",
        "certificate and private key do not match": "сертификат и приватный ключ не совпадают",
        "WEB_DOMAIN and SELFMASK_DOMAIN must be distinct": "WEB_DOMAIN и SELFMASK_DOMAIN должны различаться",
        "unknown/non-WEB SNI falls through to mtproxyl_mtproto": "неизвестный или не-WEB SNI направляется в mtproxyl_mtproto",
        "required source files exist": "все необходимые исходные файлы присутствуют",
        "VERSION marker not found": "маркер VERSION не найден",
        "WEB is explicitly disabled; pre-enable gate is applicable": "WEB явно отключён; применима предварительная проверка перед включением",
        "PROXY_PORT=443 is staged in settings": "в настройках подготовлен PROXY_PORT=443",
        "WEB_DNS_CHECK=false; CDN/proxy routing and HTTP-01 forwarding require operator verification": "WEB_DNS_CHECK=false; маршрутизацию CDN/proxy и передачу HTTP-01 нужно проверить вручную",
        "matches reviewed upstream blob": "совпадает с проверенным upstream blob",
        "WEB_FRONTEND=haproxy-nginx selects the separate external-HAProxy/Nginx topology": "WEB_FRONTEND=haproxy-nginx выбирает отдельную схему с внешним HAProxy и Nginx",
        "native embedded HAProxy selected": "выбрана встроенная схема HAProxy",
        "geoblock, SYN limiter and Zapret2 are inactive; port staging will not migrate their firewall rules": "geoblock, SYN limiter и Zapret2 выключены; подготовка порта не будет переносить их правила firewall",
        "domains are distinct": "домены различаются",
        "WEB and Selfmask are outside the Remnawave SNI set": "домены WEB и Selfmask не входят в набор SNI Remnawave",
        "invalid WEB/Selfmask domains prevent certificate lookup": "некорректные домены WEB/Selfmask не позволяют проверить сертификат",
        "HAProxy must not own public :443 before the Xray handover": "до переключения с Xray порт :443 не должен принадлежать HAProxy",
        "current custom config already contains :443; refusing pre-cutover WEB preparation": "текущая пользовательская конфигурация уже содержит :443; подготовка WEB до переключения запрещена",
        "unit references the configured binary and active config": "юнит ссылается на указанный бинарный файл и активную конфигурацию",
        "domains must differ": "домены должны различаться",
    }
    direct = exact.get(detail)
    if direct:
        return direct
    if detail.startswith("expected ") and ", found " in detail:
        expected, found = detail[len("expected "):].split(", found ", 1)
        return f"ожидалось {expected}, обнаружено {found}"
    if detail.startswith("missing sections:"):
        return "отсутствуют секции: " + detail.split(":", 1)[1].strip()
    if detail.startswith("missing or symlinked:"):
        return "отсутствуют или являются symlink: " + detail.split(":", 1)[1].strip()
    if detail.startswith("MTProxyL source "):
        return "исходный файл MTProxyL " + detail[len("MTProxyL source "):]
    if detail.startswith("WEB_LISTEN_ADDR="):
        return detail.replace("; expected loopback-only", "; ожидается привязка только к loopback")
    if detail.startswith("mtproxyl_public routes "):
        return "mtproxyl_public направляет " + detail[len("mtproxyl_public routes "):]
    if detail.startswith("no IPv4 A answer for "):
        return "не получена IPv4 A-запись для " + detail[len("no IPv4 A answer for "):]
    if re.fullmatch(r"\d+ TCP listener\(s\)", detail):
        return "Количество TCP-сокетов: " + detail.split()[0]
    if detail.startswith("not a regular non-symlink file:"):
        return "ожидался обычный файл без symlink: " + detail.split(":", 1)[1].strip()
    if detail.startswith("missing .branch marker; expected "):
        return "маркер .branch не найден; ожидался commit " + detail.split("expected ", 1)[1]
    if detail.startswith("cannot stat certificate/key:"):
        return "не удалось получить сведения о сертификате/ключе: " + detail.split(":", 1)[1].strip()
    if detail.startswith("private key permissions are too broad:"):
        return "права приватного ключа слишком широкие: " + detail[len("private key permissions are too broad:"):].replace("expected no group/other access", "ожидаются права без доступа группы и остальных")
    if detail.startswith("valid certificate covers "):
        return "валидный сертификат покрывает " + detail[len("valid certificate covers "):]
    if detail.startswith("native embedded-HAProxy shared WEB requires PROXY_PORT=443;"):
        current = detail.split("current value is ", 1)[1].split(". Do not change", 1)[0] if "current value is " in detail else "unknown"
        return f"для встроенной схемы shared WEB с HAProxy требуется PROXY_PORT=443; текущее значение — {current}. Не меняй его при работающем Telemt: команда upstream settings set перезапускает движок."
    if detail.startswith("active protections would be migrated by upstream settings set:"):
        return "при активных мерах защиты upstream settings set перенесёт настройки: " + detail.split(":", 1)[1].strip()
    if detail.startswith("cannot verify nft-rules.conf:"):
        return "не удалось проверить nft-rules.conf: " + detail.split(":", 1)[1].strip()
    if detail.startswith("bootstrap layout still uses :"):
        return detail.replace("bootstrap layout still uses", "bootstrap-конфигурация использует").replace("; stop Telemt before staging PROXY_PORT=443", "; останови Telemt перед подготовкой PROXY_PORT=443")
    if detail.startswith("PROXY_PORT is staged to :"):
        return detail.replace("PROXY_PORT is staged to", "PROXY_PORT подготовлен к значению").replace("; the old direct Telemt listener :", "; старый прямой listener Telemt :").replace(" must be stopped", " должен быть остановлен")
    if detail.startswith("unexpected PROXY_PORT="):
        return "неожиданное значение PROXY_PORT=" + detail[len("unexpected PROXY_PORT="):].replace("; expected bootstrap :", "; ожидался bootstrap-порт :").replace(" or staged :443", " или подготовленное значение :443")
    if detail.startswith("project=") and "; MTProxyL effective=" in detail:
        return "проект=" + detail[len("project="):].replace("; MTProxyL effective=", "; эффективное значение MTProxyL=")
    if detail.startswith("project=") and "; MTProxyL=" in detail:
        return "проект=" + detail[len("project="):].replace("; MTProxyL=", "; значение MTProxyL=")
    if detail.startswith("DNS includes expected VPS IPv4 "):
        return "DNS содержит ожидаемый IPv4-адрес VPS " + detail[len("DNS includes expected VPS IPv4 "):]
    if detail.startswith("overlap: "):
        return "пересечение: " + detail[len("overlap: "):]
    if detail.startswith(":") and " is free for the future WEB/Telemt listener" in detail:
        return "порт " + detail[1:].replace(" is free for the future WEB/Telemt listener", " свободен для будущего listener WEB/Telemt")
    if detail.startswith("active HAProxy config contains :"):
        return detail.replace("active HAProxy config contains", "активная конфигурация HAProxy содержит")
    if detail.startswith("active HAProxy config does not contain configured bootstrap port :"):
        return detail.replace("active HAProxy config does not contain configured bootstrap port", "активная конфигурация HAProxy не содержит настроенный bootstrap-порт")
    if detail.startswith("cannot reconcile Telemt listener :"):
        return detail.replace("cannot reconcile Telemt listener", "не удалось согласовать listener Telemt").replace(" with PROXY_PORT=", " с PROXY_PORT=")
    if detail.startswith("cannot prove WEB A record matches VPS;"):
        return "не удалось подтвердить совпадение WEB A-записи с VPS; передай --server-public-ip (" + detail.split("(",1)[1]
    if detail.startswith("old direct Telemt listener :"):
        return detail.replace("old direct Telemt listener", "старый прямой listener Telemt").replace(" is stopped", " остановлен").replace(" is still owned by ", " всё ещё принадлежит ")
    if detail.startswith("expected only Xray owner hint "):
        return "ожидался только владелец Xray с признаком " + detail[len("expected only Xray owner hint "):]
    if detail.startswith("expected :") and " owned by HAProxy; found " in detail:
        return "ожидался listener " + detail[len("expected "):].replace(" owned by HAProxy; found ", " с владельцем HAProxy; обнаружено ")
    if detail.startswith(":") and " owned by " in detail:
        return "listener " + detail[1:].replace(" owned by ", " принадлежит ")
    if detail.startswith("invalid/duplicate port or already occupied by "):
        return "некорректный/повторяющийся порт или порт уже занят процессом " + detail[len("invalid/duplicate port or already occupied by "):]
    if detail.startswith("Selfmask :") and " conflicts with a WEB private listener" in detail:
        return detail.replace(" conflicts with a WEB private listener", " конфликтует с приватным listener WEB")
    if detail.startswith("Selfmask :") and " is distinct from WEB private ports" in detail:
        return detail.replace(" is distinct from WEB private ports", " не совпадает с приватными портами WEB")
    if detail.startswith("expected both "):
        return "ожидались оба пути: " + detail[len("expected both "):]
    if detail.startswith("expected loaded") or detail.startswith("expected active") or detail.startswith("expected running"):
        return "ожидалось: " + detail
    return "исходное сообщение диагностики: " + detail


class Report:
    def __init__(self) -> None:
        self.counts = {"PASS": 0, "WARN": 0, "BLOCK": 0}

    def add(self, level: str, label: str, detail: str) -> None:
        self.counts[level] += 1
        if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
            label = _localized_label(label)
            detail = _localized_detail(detail)
        print(f"[{level}] {label}: {detail}")

    def finish(self) -> int:
        p, w, b = (self.counts[k] for k in ("PASS", "WARN", "BLOCK"))
        state = "BLOCKED" if b else ("READY WITH WARNINGS" if w else "READY")
        summary = f"MTProxyL WEB preflight: {state} ({p} PASS, {w} WARN, {b} BLOCK)"
        russian_state = (
            f"БЛОКИРОВКА ({p} PASS, {w} WARN, {b} BLOCK)" if b else
            f"ГОТОВО С ПРЕДУПРЕЖДЕНИЯМИ ({p} PASS, {w} WARN, {b} BLOCK)" if w else
            f"ГОТОВО ({p} PASS, {w} WARN, {b} BLOCK)"
        )
        print(_operator_text(summary, f"Предварительная проверка MTProxyL WEB: {russian_state}"))
        # Warnings still require operator resolution before the mutation stage.
        return 1 if b or w else 0


def read_assignments(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(f"not a regular non-symlink file: {path}")
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = SETTING_RE.fullmatch(line)
        if match:
            result[match.group(1)] = next(
                value for value in match.groups()[1:] if value is not None
            )
    return result


def run(argv: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        check=False, timeout=timeout,
    )


def parse_systemd(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def parse_listener_line(line: str) -> tuple[str, int, set[str]] | None:
    fields = line.split()
    if len(fields) < 4 or fields[0] != "LISTEN":
        return None
    local = fields[3]
    if ":" not in local:
        return None
    host, raw_port = local.rsplit(":", 1)
    host = host.strip("[]")
    try:
        port = int(raw_port)
    except ValueError:
        return None
    owners = set(re.findall(r'users:\(\("([^"]+)"', line))
    return host, port, owners


def valid_domain(value: str) -> bool:
    return len(value) <= 253 and bool(DOMAIN_RE.fullmatch(value.rstrip(".")))


def dns_a(command: str, domain: str) -> set[str]:
    result = run([command, "ahostsv4", domain], timeout=8)
    if result.returncode:
        return set()
    found: set[str] = set()
    for line in result.stdout.splitlines():
        fields = line.split()
        if fields and IPV4_RE.fullmatch(fields[0]):
            try:
                ipaddress.IPv4Address(fields[0])
                found.add(fields[0])
            except ipaddress.AddressValueError:
                pass
    return found


def cert_sans(openssl: str, cert: pathlib.Path) -> set[str] | None:
    result = run([openssl, "x509", "-in", str(cert), "-noout", "-text"])
    if result.returncode:
        return None
    return {
        value.lower().rstrip(".")
        for value in re.findall(r"DNS:([^,\s]+)", result.stdout, re.IGNORECASE)
    }


def cert_is_current(openssl: str, cert: pathlib.Path) -> bool:
    result = run([openssl, "x509", "-in", str(cert), "-noout", "-checkend", "2592000"])
    return result.returncode == 0


def cert_key_match(openssl: str, cert: pathlib.Path, key: pathlib.Path) -> bool:
    cert_pub = run([openssl, "x509", "-in", str(cert), "-pubkey", "-noout"])
    key_pub = run([openssl, "pkey", "-in", str(key), "-pubout"])
    return (
        cert_pub.returncode == 0
        and key_pub.returncode == 0
        and cert_pub.stdout.strip() == key_pub.stdout.strip()
    )


def cert_pair(report: Report, openssl: str, cert_dir: pathlib.Path, domains: list[str], label: str) -> bool:
    cert = cert_dir / "fullchain.pem"
    key = cert_dir / "privkey.pem"
    if not cert.is_file() or not key.is_file():
        report.add("BLOCK", label, f"certificate/key pair is missing in {cert_dir}; provision a valid certificate before WEB enable")
        return False
    if not cert_is_current(openssl, cert):
        report.add("BLOCK", label, "certificate expires within 30 days or cannot be parsed")
        return False
    sans = cert_sans(openssl, cert)
    if sans is None:
        report.add("BLOCK", label, "OpenSSL could not read certificate SANs")
        return False
    missing = sorted(set(domains) - sans)
    if missing:
        report.add("BLOCK", label, "certificate lacks exact SAN(s): " + ", ".join(missing))
        return False
    if not cert_key_match(openssl, cert, key):
        report.add("BLOCK", label, "certificate and private key do not match")
        return False
    try:
        cert_mode = cert.stat().st_mode & 0o777
        key_mode = key.stat().st_mode & 0o777
    except OSError as exc:
        report.add("BLOCK", label, f"cannot stat certificate/key: {exc}")
        return False
    if key_mode & 0o077:
        report.add("BLOCK", label, f"private key permissions are too broad: {key_mode:04o}; expected no group/other access")
        return False
    report.add("PASS", label, f"valid certificate covers {', '.join(domains)}; cert mode {cert_mode:04o}, key mode {key_mode:04o}")
    return True


def all_bind_ports(config_text: str) -> set[int]:
    ports: set[int] = set()
    for raw in config_text.splitlines():
        line = raw.strip()
        if not line.startswith("bind "):
            continue
        token = line.split()[1]
        if ":" in token:
            try:
                ports.add(int(token.rsplit(":", 1)[1]))
            except ValueError:
                pass
    return ports


def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Read-only preflight for a registry-verified MTProxyL WEB shared-mode transition.",
        "Предварительная проверка перехода на общий WEB-режим проверенной версии MTProxyL (только чтение)."
    ))
    parser.add_argument("--mtproxyl-dir", type=pathlib.Path, required=True, help=_operator_text("MTProxyL installation directory", "Каталог установки MTProxyL"))
    parser.add_argument("--settings", type=pathlib.Path, required=True, help=_operator_text("MTProxyL settings.conf", "Файл settings.conf MTProxyL"))
    parser.add_argument("--domains", type=pathlib.Path, required=True, help=_operator_text("Server Deployment domains.env", "Файл domains.env Server Deployment"))
    parser.add_argument("--ports", type=pathlib.Path, required=True, help=_operator_text("Server Deployment ports.env", "Файл ports.env Server Deployment"))
    parser.add_argument("--services", type=pathlib.Path, required=True, help=_operator_text("Server Deployment services.env", "Файл services.env Server Deployment"))
    parser.add_argument("--haproxy-config", type=pathlib.Path, required=True, help=_operator_text("Active custom HAProxy config", "Активная пользовательская конфигурация HAProxy"))
    parser.add_argument("--haproxy-binary", type=pathlib.Path, required=True, help=_operator_text("Installed HAProxy binary", "Установленный бинарный файл HAProxy"))
    parser.add_argument("--systemd-unit", default="mtproxyl-haproxy.service", help=_operator_text("HAProxy systemd unit", "Юнит HAProxy в systemd"))
    parser.add_argument("--ss-command", default="ss", help=_operator_text("ss executable", "Исполняемый файл ss"))
    parser.add_argument("--systemctl-command", default="systemctl", help=_operator_text("systemctl executable", "Исполняемый файл systemctl"))
    parser.add_argument("--getent-command", default="getent", help=_operator_text("getent executable", "Исполняемый файл getent"))
    parser.add_argument("--openssl-command", default="openssl", help=_operator_text("OpenSSL executable", "Исполняемый файл OpenSSL"))
    parser.add_argument("--git-command", default="git", help=_operator_text("Git executable", "Исполняемый файл Git"))
    parser.add_argument("--server-public-ip", default="", help=_operator_text("Expected public IPv4 address", "Ожидаемый публичный IPv4-адрес"))
    parser.add_argument("--letsencrypt-dir", type=pathlib.Path, default=pathlib.Path("/etc/letsencrypt/live"), help=_operator_text("Let's Encrypt live certificate directory", "Каталог действующих сертификатов Let's Encrypt"))
    parser.add_argument("--nft-settings", type=pathlib.Path, help=_operator_text("MTProxyL nft-rules.conf path", "Путь к nft-rules.conf MTProxyL"))
    args = parser.parse_args()

    report = Report()
    try:
        settings = read_assignments(args.settings)
        domains = read_assignments(args.domains)
        ports = read_assignments(args.ports)
        services = read_assignments(args.services)
    except (OSError, UnicodeError) as exc:
        report.add("BLOCK", "Configuration files", str(exc))
        return report.finish()

    cli = args.mtproxyl_dir / "mtproxyl.sh"
    branch_file = args.mtproxyl_dir / ".branch"
    source_files = [
        cli, args.mtproxyl_dir / "lib" / "front.sh",
        args.mtproxyl_dir / "lib" / "web.sh",
        args.mtproxyl_dir / "lib" / "web_hosts.sh",
        args.mtproxyl_dir / "lib" / "selfmask.sh",
        args.mtproxyl_dir / "lib" / "settings.sh",
    ]
    missing = [str(path) for path in source_files if path.is_symlink() or not path.is_file()]
    report.add("PASS" if not missing else "BLOCK", "MTProxyL source files",
               "required source files exist" if not missing else "missing or symlinked: " + ", ".join(missing))
    if not missing:
        cli_text = cli.read_text(encoding="utf-8")
        version_match = re.search(r'^VERSION="([^"]+)"$', cli_text, re.MULTILINE)
        installed_version = version_match.group(1) if version_match else ""
        try:
            registry = load_registry()
            compatibility = verified_version(installed_version, registry)
            registry_error = ""
        except CompatibilityRegistryError as exc:
            compatibility = None
            registry_error = str(exc)
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL compatibility registry",
                   f"{installed_version}: Verified" if compatibility else
                   (registry_error or "VERSION marker not found; no compatibility decision available"))
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL version",
                   installed_version if compatibility else (installed_version or "VERSION marker not found"))
        try:
            branch = branch_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            branch = ""
        expected_commit = compatibility["commit"] if compatibility else ""
        report.add("PASS" if expected_commit and branch == expected_commit else "BLOCK",
                   "MTProxyL commit marker",
                   branch or ("missing .branch marker; expected " + expected_commit if expected_commit else
                              "no Verified commit is registered for this version"))
        expected_sources = compatibility["web_source_blobs"] if compatibility else {}
        required_sources = {"mtproxyl.sh", "lib/front.sh", "lib/web.sh", "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh"}
        for relative in sorted(required_sources):
            expected_blob = expected_sources.get(relative)
            if not expected_blob:
                report.add("BLOCK", f"MTProxyL source integrity {relative}", "no Verified source pin is registered for this version")
                continue
            try:
                digest = run([args.git_command, "-C", str(args.mtproxyl_dir), "hash-object", "--", relative])
                actual_blob = digest.stdout.strip() if digest.returncode == 0 else ""
                matches = actual_blob == expected_blob
                detail = f"expected {expected_blob}, found {actual_blob or digest.stdout.strip() or 'hash failed'}"
            except (OSError, subprocess.TimeoutExpired) as exc:
                matches, detail = False, str(exc)
            report.add("PASS" if matches else "BLOCK", f"MTProxyL source integrity {relative}",
                       "matches reviewed upstream blob" if matches else detail)
    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("SELFMASK_CERT_MODE", "letsencrypt"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        report.add("PASS" if actual.lower() == expected else "BLOCK",
                   key, f"expected {expected!r}, found {actual or '<missing>'!r}")

    web_enabled_value = settings.get("WEB_ENABLED", "").lower()
    report.add("PASS" if web_enabled_value == "false" else "BLOCK", "WEB activation state",
               "WEB is explicitly disabled; pre-enable gate is applicable" if web_enabled_value == "false"
               else f"expected explicit false before enable, found {web_enabled_value or '<missing>'!r}")
    mode = settings.get("PROXY_MODE", "").lower()
    report.add("PASS" if mode == "mtproto" else "BLOCK", "PROXY_MODE",
               f"expected mtproto before WEB activation, found {mode!r}")

    web_frontend = settings.get("WEB_FRONTEND", "").strip().lower()
    report.add("BLOCK" if web_frontend == "haproxy-nginx" else "PASS",
               "WEB frontend topology",
               "WEB_FRONTEND=haproxy-nginx selects the separate external-HAProxy/Nginx topology"
               if web_frontend == "haproxy-nginx"
               else f"native embedded HAProxy selected (WEB_FRONTEND={web_frontend or '<unset>'})")
    web_listen_addr = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip().lower()
    web_listen_ok = web_listen_addr in {"127.0.0.1", "::1", "localhost"}
    report.add("PASS" if web_listen_ok else "BLOCK", "Telemt WEB bind scope",
               f"WEB_LISTEN_ADDR={web_listen_addr or '<empty>'}; expected loopback-only")

    current_proxy_port = settings.get("PROXY_PORT", "")
    bootstrap_port = ports.get("MTPROXYL_BOOTSTRAP_PORT", services.get("MTPROXYL_BOOTSTRAP_PORT", "24443"))
    port_ok = current_proxy_port.isdigit() and int(current_proxy_port) == 443
    report.add("PASS" if port_ok else "BLOCK", "WEB public port prerequisite",
               "PROXY_PORT=443 is staged in settings" if port_ok else
               f"native embedded-HAProxy shared WEB requires PROXY_PORT=443; current value is {current_proxy_port or '<missing>'}. Do not change it while Telemt is running: upstream settings set restarts the engine.")

    if current_proxy_port == bootstrap_port:
        report.add("PASS", "Current Telemt state",
                   f"bootstrap layout still uses :{bootstrap_port}; stop Telemt before staging PROXY_PORT=443")
    elif port_ok:
        report.add("PASS", "Current Telemt state",
                   f"PROXY_PORT is staged to :443; the old direct Telemt listener :{bootstrap_port} must be stopped")
    else:
        report.add("BLOCK", "Current Telemt state",
                   f"unexpected PROXY_PORT={current_proxy_port!r}; expected bootstrap :{bootstrap_port} or staged :443")

    if args.nft_settings:
        try:
            nft_settings = read_assignments(args.nft_settings)
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "MTProxyL protection state", str(exc))
            nft_settings = {}
        nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
        zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
    else:
        nft_path = args.mtproxyl_dir / "nft-rules.conf"
        try:
            nft_settings = read_assignments(nft_path)
            nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
            zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
        except (OSError, UnicodeError) as exc:
            nft_settings = {}
            nft_enabled = zapret_enabled = False
            report.add("BLOCK", "MTProxyL protection state",
                       f"cannot verify nft-rules.conf: {exc}")
    countries = settings.get("BLOCKLIST_COUNTRIES", "").strip()
    protections_clear = not nft_enabled and not zapret_enabled and not countries
    report.add("PASS" if protections_clear else "BLOCK", "PROXY_PORT change side effects",
               "geoblock, SYN limiter and Zapret2 are inactive; port staging will not migrate their firewall rules"
               if protections_clear else
               f"active protections would be migrated by upstream settings set: NFT_ENABLED={nft_enabled}, ZAPRET2_APPLIED={zapret_enabled}, BLOCKLIST_COUNTRIES={countries or '<empty>'}")

    web_domain = domains.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    selfmask_domain = domains.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_web = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    if not saved_web and saved_selfmask:
        saved_web = "web." + saved_selfmask
    for label, value in (("WEB_DOMAIN", web_domain), ("SELFMASK_DOMAIN", selfmask_domain)):
        report.add("PASS" if valid_domain(value) else "BLOCK", label,
                   value or "missing or invalid FQDN")
    report.add("PASS" if web_domain and web_domain == saved_web else "BLOCK",
               "WEB domain agreement", f"project={web_domain or '<missing>'}; MTProxyL effective={saved_web or '<missing>'}")
    report.add("PASS" if selfmask_domain and selfmask_domain == saved_selfmask else "BLOCK",
               "Selfmask domain agreement", f"project={selfmask_domain or '<missing>'}; MTProxyL={saved_selfmask or '<missing>'}")
    report.add("PASS" if web_domain and selfmask_domain and web_domain != selfmask_domain else "BLOCK",
               "WEB / Selfmask SNI separation", "domains are distinct" if web_domain != selfmask_domain else "domains must differ")

    remnawave = {
        item.strip().lower().rstrip(".")
        for item in re.split(r"[\s,]+", domains.get("REMNAWAVE_SNI_DOMAINS", "").strip())
        if item.strip()
    }
    required = {
        key: domains.get(key, "").strip().lower().rstrip(".")
        for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN")
        if domains.get(key, "").strip()
    }
    for key, value in required.items():
        good = valid_domain(value) and value in remnawave
        report.add("PASS" if good else "BLOCK", f"{key} routed to Xray",
                   f"{value} {'is' if value in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS")
    collisions = sorted({web_domain, selfmask_domain} & remnawave)
    report.add("PASS" if not collisions else "BLOCK", "SNI collision check",
               "WEB and Selfmask are outside the Remnawave SNI set" if not collisions
               else "overlap: " + ", ".join(collisions))

    dns_values = dns_a(args.getent_command, web_domain) if valid_domain(web_domain) else set()
    report.add("PASS" if dns_values else "BLOCK", "WEB public A record",
               ", ".join(sorted(dns_values)) if dns_values else f"no IPv4 A answer for {web_domain or '<invalid>'}")
    dns_check = settings.get("WEB_DNS_CHECK", "true").lower() != "false"
    expected_ip = args.server_public_ip.strip()
    if not expected_ip:
        custom_ip = settings.get("CUSTOM_IP", "").strip()
        try:
            ipaddress.IPv4Address(custom_ip)
            expected_ip = custom_ip
        except ipaddress.AddressValueError:
            expected_ip = ""
    if dns_values and dns_check:
        try:
            ipaddress.IPv4Address(expected_ip)
            expected_ok = expected_ip in dns_values
        except ipaddress.AddressValueError:
            expected_ok = False
        report.add("PASS" if expected_ok else "BLOCK", "WEB DNS origin agreement",
                   f"DNS includes expected VPS IPv4 {expected_ip}" if expected_ok
                   else f"cannot prove WEB A record matches VPS; pass --server-public-ip (DNS={sorted(dns_values)}, expected={expected_ip or '<unset>'})")
    elif dns_values:
        report.add("WARN", "WEB DNS origin agreement",
                   "WEB_DNS_CHECK=false; CDN/proxy routing and HTTP-01 forwarding require operator verification")

    own_cert_dir = args.letsencrypt_dir / web_domain
    selfmask_cert_dir = args.letsencrypt_dir / selfmask_domain
    own_pair = (own_cert_dir / "fullchain.pem").is_file() and (own_cert_dir / "privkey.pem").is_file()
    cert_dir = own_cert_dir if own_pair else selfmask_cert_dir
    cert_domains = [web_domain] if own_pair else [selfmask_domain, web_domain]
    if valid_domain(web_domain) and valid_domain(selfmask_domain):
        cert_pair(report, args.openssl_command, cert_dir, cert_domains, "WEB TLS certificate")
    else:
        report.add("BLOCK", "WEB TLS certificate", "invalid WEB/Selfmask domains prevent certificate lookup")

    try:
        ss_result = run([args.ss_command, "-H", "-lntp"])
        listeners = []
        if ss_result.returncode:
            raise RuntimeError(ss_result.stdout.strip() or "ss failed")
        for line in ss_result.stdout.splitlines():
            item = parse_listener_line(line)
            if item:
                listeners.append(item)
        report.add("PASS", "Socket inventory", f"{len(listeners)} TCP listener(s)")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "Socket inventory", str(exc))
        listeners = []

    def owners_for(port: int) -> set[str]:
        return {owner for _host, p, owners in listeners if p == port for owner in owners}

    xray_hint = services.get("XRAY_LISTENER_PROCESS_HINT", services.get("XRAY_SERVICE_HINT", "rw-core"))
    public_owners = owners_for(443)
    xray_ok = bool(public_owners) and all(
        xray_hint in owner or "rw-core" in owner for owner in public_owners
    )
    report.add("PASS" if xray_ok else "BLOCK", "Public Xray :443 preserved",
               ", ".join(sorted(public_owners)) if xray_ok else
               f"expected only Xray owner hint {xray_hint!r}; found {sorted(public_owners)}")
    if any("haproxy" in owner for owner in public_owners):
        report.add("BLOCK", "No premature HAProxy :443 bind", "HAProxy must not own public :443 before the Xray handover")

    bootstrap_sni_port = services.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444")
    telemt_hint = services.get("MTPROXYL_LISTENER_PROCESS_HINT", "telemt").lower()
    found_telemt = owners_for(int(bootstrap_port)) if bootstrap_port.isdigit() else set()
    telemt_at_bootstrap = any(telemt_hint in owner.lower() or owner.lower() in telemt_hint
                              for owner in found_telemt)
    if current_proxy_port == bootstrap_port:
        telemt_state_ok = telemt_at_bootstrap
        telemt_detail = f"current Telemt bootstrap :{bootstrap_port} is owned by {sorted(found_telemt)}"
    elif port_ok:
        telemt_state_ok = not telemt_at_bootstrap
        telemt_detail = (
            f"old direct Telemt listener :{bootstrap_port} is stopped"
            if telemt_state_ok else
            f"old direct Telemt listener :{bootstrap_port} is still owned by {sorted(found_telemt)}"
        )
    else:
        telemt_state_ok = False
        telemt_detail = f"cannot reconcile Telemt listener :{bootstrap_port} with PROXY_PORT={current_proxy_port}"
    report.add("PASS" if telemt_state_ok else "BLOCK", "Telemt listener handover state", telemt_detail)

    valid = bootstrap_sni_port.isdigit() and 1 <= int(bootstrap_sni_port) <= 65535
    found = owners_for(int(bootstrap_sni_port)) if valid else set()
    sni_ok = any("haproxy" in owner.lower() for owner in found)
    report.add("PASS" if sni_ok else "BLOCK", "Temporary SNI listener",
               f":{bootstrap_sni_port} owned by {sorted(found)}" if sni_ok
               else f"expected :{bootstrap_sni_port} owned by HAProxy; found {sorted(found)}")

    web_private = {
        "WEB_MTPROXY_PORT": settings.get("WEB_MTPROXY_PORT", ports.get("MTPROTO_BACKEND_PORT", "15443")),
        "WEB_TLS_PORT": settings.get("WEB_TLS_PORT", ports.get("WEB_TLS_PORT", "15444")),
        "WEB_LISTEN_PORT": settings.get("WEB_LISTEN_PORT", ports.get("WEB_HTTP_PORT", "15080")),
    }
    private_numbers: set[int] = set()
    for key, raw in web_private.items():
        valid = raw.isdigit() and 1 <= int(raw) <= 65535
        value = int(raw) if valid else -1
        distinct = valid and value not in private_numbers and value not in {80, 443}
        if valid:
            private_numbers.add(value)
        found = owners_for(value) if valid else set()
        report.add("PASS" if distinct and not found else "BLOCK", f"{key} reservation",
                   f":{raw} is free for the future WEB/Telemt listener" if distinct and not found
                   else f"invalid/duplicate port or already occupied by {sorted(found)}")

    selfmask_port = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444")
    if selfmask_port.isdigit() and 1 <= int(selfmask_port) <= 65535:
        same_as_private = int(selfmask_port) in private_numbers
        report.add("BLOCK" if same_as_private else "PASS",
                   "Selfmask / WEB port separation",
                   f"Selfmask :{selfmask_port} conflicts with a WEB private listener"
                   if same_as_private else f"Selfmask :{selfmask_port} is distinct from WEB private ports")
    else:
        report.add("BLOCK", "Selfmask backend port", f"invalid TCP port {selfmask_port!r}")

    if args.haproxy_config.is_symlink() or not args.haproxy_config.is_file():
        report.add("BLOCK", "Active HAProxy config", f"not a regular non-symlink file: {args.haproxy_config}")
        config_text = ""
    else:
        try:
            config_text = args.haproxy_config.read_text(encoding="utf-8")
            report.add("PASS", "Active HAProxy config", str(args.haproxy_config))
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "Active HAProxy config", str(exc))
            config_text = ""

    current_binds = all_bind_ports(config_text)
    target_bootstrap = bootstrap_sni_port.isdigit() and int(bootstrap_sni_port) in current_binds
    report.add("PASS" if target_bootstrap else "BLOCK", "Bootstrap SNI config bind",
               f"active HAProxy config contains :{bootstrap_sni_port}" if target_bootstrap
               else f"active HAProxy config does not contain configured bootstrap port :{bootstrap_sni_port}")
    if 443 in current_binds:
        report.add("BLOCK", "Active config public bind", "current custom config already contains :443; refusing pre-cutover WEB preparation")

    try:
        syntax = run([str(args.haproxy_binary), "-c", "-q", "-f", str(args.haproxy_config)])
        report.add("PASS" if syntax.returncode == 0 else "BLOCK", "HAProxy syntax",
                   syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        unit = run([
            args.systemctl_command, "show", args.systemd_unit, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "ExecStart",
        ])
        if unit.returncode:
            raise RuntimeError(unit.stdout.strip() or "systemctl show failed")
        props = parse_systemd(unit.stdout)
        for key, expected in (("LoadState", "loaded"), ("ActiveState", "active"), ("SubState", "running")):
            actual = props.get(key, "")
            report.add("PASS" if actual == expected else "BLOCK", f"systemd {key}",
                       f"expected {expected}, found {actual or '<missing>'}")
        exec_start = props.get("ExecStart", "")
        exact = str(args.haproxy_binary) in exec_start and str(args.haproxy_config) in exec_start
        report.add("PASS" if exact else "BLOCK", "systemd ExecStart",
                   "unit references the configured binary and active config" if exact
                   else f"expected both {args.haproxy_binary} and {args.haproxy_config}")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "systemd unit", str(exc))

    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
, cli_text, re.MULTILINE)
        installed_version = version_match.group(1) if version_match else ""
        try:
            registry = load_registry()
            compatibility = verified_version(installed_version, registry)
            registry_error = ""
        except CompatibilityRegistryError as exc:
            compatibility = None
            registry_error = str(exc)
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL compatibility registry",
                   f"{installed_version}: Verified" if compatibility else
                   (registry_error or "VERSION marker not found; no compatibility decision available"))
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL version",
                   installed_version if compatibility else
                   (installed_version or "VERSION marker not found"))
        try:
            branch = branch_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            branch = ""
        expected_commit = compatibility["commit"] if compatibility else ""
        report.add("PASS" if expected_commit and branch == expected_commit else "BLOCK",
                   "MTProxyL commit marker",
                   branch or ("missing .branch marker; expected " + expected_commit if expected_commit else
                              "no Verified commit is registered for this version"))
        expected_sources = compatibility["web_source_blobs"] if compatibility else {}
        for relative in sorted(set(expected_sources) | {
            "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
            "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
        }):
            expected_blob = expected_sources.get(relative)
            if not expected_blob:
                report.add("BLOCK", f"MTProxyL source integrity {relative}",
                           "no Verified source pin is registered for this version")
                continue
            try:
                digest = run([
                    args.git_command, "-C", str(args.mtproxyl_dir),
                    "hash-object", "--", relative,
                ])
                actual_blob = digest.stdout.strip() if digest.returncode == 0 else ""
                matches = actual_blob == expected_blob
                detail = f"expected {expected_blob}, found {actual_blob or digest.stdout.strip() or 'hash failed'}"
            except (OSError, subprocess.TimeoutExpired) as exc:
                matches, detail = False, str(exc)
            report.add("PASS" if matches else "BLOCK",
                       f"MTProxyL source integrity {relative}",
                       "matches reviewed upstream blob" if matches else detail)

    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("SELFMASK_CERT_MODE", "letsencrypt"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        report.add("PASS" if actual.lower() == expected else "BLOCK",
                   key, f"expected {expected!r}, found {actual or '<missing>'!r}")

    web_enabled_value = settings.get("WEB_ENABLED", "").lower()
    report.add("PASS" if web_enabled_value == "false" else "BLOCK", "WEB activation state",
               "WEB is explicitly disabled; pre-enable gate is applicable" if web_enabled_value == "false"
               else f"expected explicit false before enable, found {web_enabled_value or '<missing>'!r}")
    mode = settings.get("PROXY_MODE", "").lower()
    report.add("PASS" if mode == "mtproto" else "BLOCK", "PROXY_MODE",
               f"expected mtproto before WEB activation, found {mode!r}")

    web_frontend = settings.get("WEB_FRONTEND", "").strip().lower()
    report.add("BLOCK" if web_frontend == "haproxy-nginx" else "PASS",
               "WEB frontend topology",
               "WEB_FRONTEND=haproxy-nginx selects the separate external-HAProxy/Nginx topology"
               if web_frontend == "haproxy-nginx"
               else f"native embedded HAProxy selected (WEB_FRONTEND={web_frontend or '<unset>'})")
    web_listen_addr = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip().lower()
    web_listen_ok = web_listen_addr in {"127.0.0.1", "::1", "localhost"}
    report.add("PASS" if web_listen_ok else "BLOCK", "Telemt WEB bind scope",
               f"WEB_LISTEN_ADDR={web_listen_addr or '<empty>'}; expected loopback-only")

    current_proxy_port = settings.get("PROXY_PORT", "")
    bootstrap_port = ports.get("MTPROXYL_BOOTSTRAP_PORT", services.get("MTPROXYL_BOOTSTRAP_PORT", "24443"))
    port_ok = current_proxy_port.isdigit() and int(current_proxy_port) == 443
    report.add("PASS" if port_ok else "BLOCK", "WEB public port prerequisite",
               "PROXY_PORT=443 is staged in settings" if port_ok else
               f"native embedded-HAProxy shared WEB requires PROXY_PORT=443; current value is {current_proxy_port or '<missing>'}. Do not change it while Telemt is running: upstream settings set restarts the engine.")

    if current_proxy_port == bootstrap_port:
        report.add("PASS", "Current Telemt state",
                   f"bootstrap layout still uses :{bootstrap_port}; stop Telemt before staging PROXY_PORT=443")
    elif port_ok:
        report.add("PASS", "Current Telemt state",
                   f"PROXY_PORT is staged to :443; the old direct Telemt listener :{bootstrap_port} must be stopped")
    else:
        report.add("BLOCK", "Current Telemt state",
                   f"unexpected PROXY_PORT={current_proxy_port!r}; expected bootstrap :{bootstrap_port} or staged :443")

    if args.nft_settings:
        try:
            nft_settings = read_assignments(args.nft_settings)
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "MTProxyL protection state", str(exc))
            nft_settings = {}
        nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
        zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
    else:
        nft_path = args.mtproxyl_dir / "nft-rules.conf"
        try:
            nft_settings = read_assignments(nft_path)
            nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
            zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
        except (OSError, UnicodeError) as exc:
            nft_settings = {}
            nft_enabled = zapret_enabled = False
            report.add("BLOCK", "MTProxyL protection state",
                       f"cannot verify nft-rules.conf: {exc}")
    countries = settings.get("BLOCKLIST_COUNTRIES", "").strip()
    protections_clear = not nft_enabled and not zapret_enabled and not countries
    report.add("PASS" if protections_clear else "BLOCK", "PROXY_PORT change side effects",
               "geoblock, SYN limiter and Zapret2 are inactive; port staging will not migrate their firewall rules"
               if protections_clear else
               f"active protections would be migrated by upstream settings set: NFT_ENABLED={nft_enabled}, ZAPRET2_APPLIED={zapret_enabled}, BLOCKLIST_COUNTRIES={countries or '<empty>'}")

    web_domain = domains.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    selfmask_domain = domains.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_web = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    if not saved_web and saved_selfmask:
        saved_web = "web." + saved_selfmask
    for label, value in (("WEB_DOMAIN", web_domain), ("SELFMASK_DOMAIN", selfmask_domain)):
        report.add("PASS" if valid_domain(value) else "BLOCK", label,
                   value or "missing or invalid FQDN")
    report.add("PASS" if web_domain and web_domain == saved_web else "BLOCK",
               "WEB domain agreement", f"project={web_domain or '<missing>'}; MTProxyL effective={saved_web or '<missing>'}")
    report.add("PASS" if selfmask_domain and selfmask_domain == saved_selfmask else "BLOCK",
               "Selfmask domain agreement", f"project={selfmask_domain or '<missing>'}; MTProxyL={saved_selfmask or '<missing>'}")
    report.add("PASS" if web_domain and selfmask_domain and web_domain != selfmask_domain else "BLOCK",
               "WEB / Selfmask SNI separation", "domains are distinct" if web_domain != selfmask_domain else "domains must differ")

    remnawave = {
        item.strip().lower().rstrip(".")
        for item in re.split(r"[\s,]+", domains.get("REMNAWAVE_SNI_DOMAINS", "").strip())
        if item.strip()
    }
    required = {
        key: domains.get(key, "").strip().lower().rstrip(".")
        for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN")
        if domains.get(key, "").strip()
    }
    for key, value in required.items():
        good = valid_domain(value) and value in remnawave
        report.add("PASS" if good else "BLOCK", f"{key} routed to Xray",
                   f"{value} {'is' if value in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS")
    collisions = sorted({web_domain, selfmask_domain} & remnawave)
    report.add("PASS" if not collisions else "BLOCK", "SNI collision check",
               "WEB and Selfmask are outside the Remnawave SNI set" if not collisions
               else "overlap: " + ", ".join(collisions))

    dns_values = dns_a(args.getent_command, web_domain) if valid_domain(web_domain) else set()
    report.add("PASS" if dns_values else "BLOCK", "WEB public A record",
               ", ".join(sorted(dns_values)) if dns_values else f"no IPv4 A answer for {web_domain or '<invalid>'}")
    dns_check = settings.get("WEB_DNS_CHECK", "true").lower() != "false"
    expected_ip = args.server_public_ip.strip()
    if not expected_ip:
        custom_ip = settings.get("CUSTOM_IP", "").strip()
        try:
            ipaddress.IPv4Address(custom_ip)
            expected_ip = custom_ip
        except ipaddress.AddressValueError:
            expected_ip = ""
    if dns_values and dns_check:
        try:
            ipaddress.IPv4Address(expected_ip)
            expected_ok = expected_ip in dns_values
        except ipaddress.AddressValueError:
            expected_ok = False
        report.add("PASS" if expected_ok else "BLOCK", "WEB DNS origin agreement",
                   f"DNS includes expected VPS IPv4 {expected_ip}" if expected_ok
                   else f"cannot prove WEB A record matches VPS; pass --server-public-ip (DNS={sorted(dns_values)}, expected={expected_ip or '<unset>'})")
    elif dns_values:
        report.add("WARN", "WEB DNS origin agreement",
                   "WEB_DNS_CHECK=false; CDN/proxy routing and HTTP-01 forwarding require operator verification")

    own_cert_dir = args.letsencrypt_dir / web_domain
    selfmask_cert_dir = args.letsencrypt_dir / selfmask_domain
    own_pair = (own_cert_dir / "fullchain.pem").is_file() and (own_cert_dir / "privkey.pem").is_file()
    cert_dir = own_cert_dir if own_pair else selfmask_cert_dir
    cert_domains = [web_domain] if own_pair else [selfmask_domain, web_domain]
    if valid_domain(web_domain) and valid_domain(selfmask_domain):
        cert_pair(report, args.openssl_command, cert_dir, cert_domains, "WEB TLS certificate")
    else:
        report.add("BLOCK", "WEB TLS certificate", "invalid WEB/Selfmask domains prevent certificate lookup")

    try:
        ss_result = run([args.ss_command, "-H", "-lntp"])
        listeners = []
        if ss_result.returncode:
            raise RuntimeError(ss_result.stdout.strip() or "ss failed")
        for line in ss_result.stdout.splitlines():
            item = parse_listener_line(line)
            if item:
                listeners.append(item)
        report.add("PASS", "Socket inventory", f"{len(listeners)} TCP listener(s)")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "Socket inventory", str(exc))
        listeners = []

    def owners_for(port: int) -> set[str]:
        return {owner for _host, p, owners in listeners if p == port for owner in owners}

    xray_hint = services.get("XRAY_LISTENER_PROCESS_HINT", services.get("XRAY_SERVICE_HINT", "rw-core"))
    public_owners = owners_for(443)
    xray_ok = bool(public_owners) and all(
        xray_hint in owner or "rw-core" in owner for owner in public_owners
    )
    report.add("PASS" if xray_ok else "BLOCK", "Public Xray :443 preserved",
               ", ".join(sorted(public_owners)) if xray_ok else
               f"expected only Xray owner hint {xray_hint!r}; found {sorted(public_owners)}")
    if any("haproxy" in owner for owner in public_owners):
        report.add("BLOCK", "No premature HAProxy :443 bind", "HAProxy must not own public :443 before the Xray handover")

    bootstrap_sni_port = services.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444")
    telemt_hint = services.get("MTPROXYL_LISTENER_PROCESS_HINT", "telemt").lower()
    found_telemt = owners_for(int(bootstrap_port)) if bootstrap_port.isdigit() else set()
    telemt_at_bootstrap = any(telemt_hint in owner.lower() or owner.lower() in telemt_hint
                              for owner in found_telemt)
    if current_proxy_port == bootstrap_port:
        telemt_state_ok = telemt_at_bootstrap
        telemt_detail = f"current Telemt bootstrap :{bootstrap_port} is owned by {sorted(found_telemt)}"
    elif port_ok:
        telemt_state_ok = not telemt_at_bootstrap
        telemt_detail = (
            f"old direct Telemt listener :{bootstrap_port} is stopped"
            if telemt_state_ok else
            f"old direct Telemt listener :{bootstrap_port} is still owned by {sorted(found_telemt)}"
        )
    else:
        telemt_state_ok = False
        telemt_detail = f"cannot reconcile Telemt listener :{bootstrap_port} with PROXY_PORT={current_proxy_port}"
    report.add("PASS" if telemt_state_ok else "BLOCK", "Telemt listener handover state", telemt_detail)

    valid = bootstrap_sni_port.isdigit() and 1 <= int(bootstrap_sni_port) <= 65535
    found = owners_for(int(bootstrap_sni_port)) if valid else set()
    sni_ok = any("haproxy" in owner.lower() for owner in found)
    report.add("PASS" if sni_ok else "BLOCK", "Temporary SNI listener",
               f":{bootstrap_sni_port} owned by {sorted(found)}" if sni_ok
               else f"expected :{bootstrap_sni_port} owned by HAProxy; found {sorted(found)}")

    web_private = {
        "WEB_MTPROXY_PORT": settings.get("WEB_MTPROXY_PORT", ports.get("MTPROTO_BACKEND_PORT", "15443")),
        "WEB_TLS_PORT": settings.get("WEB_TLS_PORT", ports.get("WEB_TLS_PORT", "15444")),
        "WEB_LISTEN_PORT": settings.get("WEB_LISTEN_PORT", ports.get("WEB_HTTP_PORT", "15080")),
    }
    private_numbers: set[int] = set()
    for key, raw in web_private.items():
        valid = raw.isdigit() and 1 <= int(raw) <= 65535
        value = int(raw) if valid else -1
        distinct = valid and value not in private_numbers and value not in {80, 443}
        if valid:
            private_numbers.add(value)
        found = owners_for(value) if valid else set()
        report.add("PASS" if distinct and not found else "BLOCK", f"{key} reservation",
                   f":{raw} is free for the future WEB/Telemt listener" if distinct and not found
                   else f"invalid/duplicate port or already occupied by {sorted(found)}")

    selfmask_port = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444")
    if selfmask_port.isdigit() and 1 <= int(selfmask_port) <= 65535:
        same_as_private = int(selfmask_port) in private_numbers
        report.add("BLOCK" if same_as_private else "PASS",
                   "Selfmask / WEB port separation",
                   f"Selfmask :{selfmask_port} conflicts with a WEB private listener"
                   if same_as_private else f"Selfmask :{selfmask_port} is distinct from WEB private ports")
    else:
        report.add("BLOCK", "Selfmask backend port", f"invalid TCP port {selfmask_port!r}")

    if args.haproxy_config.is_symlink() or not args.haproxy_config.is_file():
        report.add("BLOCK", "Active HAProxy config", f"not a regular non-symlink file: {args.haproxy_config}")
        config_text = ""
    else:
        try:
            config_text = args.haproxy_config.read_text(encoding="utf-8")
            report.add("PASS", "Active HAProxy config", str(args.haproxy_config))
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "Active HAProxy config", str(exc))
            config_text = ""

    current_binds = all_bind_ports(config_text)
    target_bootstrap = bootstrap_sni_port.isdigit() and int(bootstrap_sni_port) in current_binds
    report.add("PASS" if target_bootstrap else "BLOCK", "Bootstrap SNI config bind",
               f"active HAProxy config contains :{bootstrap_sni_port}" if target_bootstrap
               else f"active HAProxy config does not contain configured bootstrap port :{bootstrap_sni_port}")
    if 443 in current_binds:
        report.add("BLOCK", "Active config public bind", "current custom config already contains :443; refusing pre-cutover WEB preparation")

    try:
        syntax = run([str(args.haproxy_binary), "-c", "-q", "-f", str(args.haproxy_config)])
        report.add("PASS" if syntax.returncode == 0 else "BLOCK", "HAProxy syntax",
                   syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        unit = run([
            args.systemctl_command, "show", args.systemd_unit, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "ExecStart",
        ])
        if unit.returncode:
            raise RuntimeError(unit.stdout.strip() or "systemctl show failed")
        props = parse_systemd(unit.stdout)
        for key, expected in (("LoadState", "loaded"), ("ActiveState", "active"), ("SubState", "running")):
            actual = props.get(key, "")
            report.add("PASS" if actual == expected else "BLOCK", f"systemd {key}",
                       f"expected {expected}, found {actual or '<missing>'}")
        exec_start = props.get("ExecStart", "")
        exact = str(args.haproxy_binary) in exec_start and str(args.haproxy_config) in exec_start
        report.add("PASS" if exact else "BLOCK", "systemd ExecStart",
                   "unit references the configured binary and active config" if exact
                   else f"expected both {args.haproxy_binary} and {args.haproxy_config}")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "systemd unit", str(exc))

    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
, cli_text, re.MULTILINE)
        installed_version = version_match.group(1) if version_match else ""
        try:
            registry = load_registry()
            compatibility = verified_version(installed_version, registry)
            registry_error = ""
        except CompatibilityRegistryError as exc:
            compatibility = None
            registry_error = str(exc)
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL compatibility registry",
                   f"{installed_version}: Verified" if compatibility else
                   (registry_error or "VERSION marker not found; no compatibility decision available"))
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL version",
                   installed_version if compatibility else
                   (installed_version or "VERSION marker not found"))
        try:
            branch = branch_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            branch = ""
        expected_commit = compatibility["commit"] if compatibility else ""
        report.add("PASS" if expected_commit and branch == expected_commit else "BLOCK",
                   "MTProxyL commit marker",
                   branch or ("missing .branch marker; expected " + expected_commit if expected_commit else
                              "no Verified commit is registered for this version"))
        expected_sources = compatibility["web_source_blobs"] if compatibility else {}
        for relative in sorted(set(expected_sources) | {
            "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
            "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
        }):
            expected_blob = expected_sources.get(relative)
            if not expected_blob:
                report.add("BLOCK", f"MTProxyL source integrity {relative}",
                           "no Verified source pin is registered for this version")
                continue
            try:
                digest = run([
                    args.git_command, "-C", str(args.mtproxyl_dir),
                    "hash-object", "--", relative,
                ])
                actual_blob = digest.stdout.strip() if digest.returncode == 0 else ""
                matches = actual_blob == expected_blob
                detail = f"expected {expected_blob}, found {actual_blob or digest.stdout.strip() or 'hash failed'}"
            except (OSError, subprocess.TimeoutExpired) as exc:
                matches, detail = False, str(exc)
            report.add("PASS" if matches else "BLOCK",
                       f"MTProxyL source integrity {relative}",
                       "matches reviewed upstream blob" if matches else detail)
    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("SELFMASK_CERT_MODE", "letsencrypt"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        report.add("PASS" if actual.lower() == expected else "BLOCK",
                   key, f"expected {expected!r}, found {actual or '<missing>'!r}")

    web_enabled_value = settings.get("WEB_ENABLED", "").lower()
    report.add("PASS" if web_enabled_value == "false" else "BLOCK", "WEB activation state",
               "WEB is explicitly disabled; pre-enable gate is applicable" if web_enabled_value == "false"
               else f"expected explicit false before enable, found {web_enabled_value or '<missing>'!r}")
    mode = settings.get("PROXY_MODE", "").lower()
    report.add("PASS" if mode == "mtproto" else "BLOCK", "PROXY_MODE",
               f"expected mtproto before WEB activation, found {mode!r}")

    web_frontend = settings.get("WEB_FRONTEND", "").strip().lower()
    report.add("BLOCK" if web_frontend == "haproxy-nginx" else "PASS",
               "WEB frontend topology",
               "WEB_FRONTEND=haproxy-nginx selects the separate external-HAProxy/Nginx topology"
               if web_frontend == "haproxy-nginx"
               else f"native embedded HAProxy selected (WEB_FRONTEND={web_frontend or '<unset>'})")
    web_listen_addr = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip().lower()
    web_listen_ok = web_listen_addr in {"127.0.0.1", "::1", "localhost"}
    report.add("PASS" if web_listen_ok else "BLOCK", "Telemt WEB bind scope",
               f"WEB_LISTEN_ADDR={web_listen_addr or '<empty>'}; expected loopback-only")

    current_proxy_port = settings.get("PROXY_PORT", "")
    bootstrap_port = ports.get("MTPROXYL_BOOTSTRAP_PORT", services.get("MTPROXYL_BOOTSTRAP_PORT", "24443"))
    port_ok = current_proxy_port.isdigit() and int(current_proxy_port) == 443
    report.add("PASS" if port_ok else "BLOCK", "WEB public port prerequisite",
               "PROXY_PORT=443 is staged in settings" if port_ok else
               f"native embedded-HAProxy shared WEB requires PROXY_PORT=443; current value is {current_proxy_port or '<missing>'}. Do not change it while Telemt is running: upstream settings set restarts the engine.")

    if current_proxy_port == bootstrap_port:
        report.add("PASS", "Current Telemt state",
                   f"bootstrap layout still uses :{bootstrap_port}; stop Telemt before staging PROXY_PORT=443")
    elif port_ok:
        report.add("PASS", "Current Telemt state",
                   f"PROXY_PORT is staged to :443; the old direct Telemt listener :{bootstrap_port} must be stopped")
    else:
        report.add("BLOCK", "Current Telemt state",
                   f"unexpected PROXY_PORT={current_proxy_port!r}; expected bootstrap :{bootstrap_port} or staged :443")

    if args.nft_settings:
        try:
            nft_settings = read_assignments(args.nft_settings)
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "MTProxyL protection state", str(exc))
            nft_settings = {}
        nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
        zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
    else:
        nft_path = args.mtproxyl_dir / "nft-rules.conf"
        try:
            nft_settings = read_assignments(nft_path)
            nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
            zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
        except (OSError, UnicodeError) as exc:
            nft_settings = {}
            nft_enabled = zapret_enabled = False
            report.add("BLOCK", "MTProxyL protection state",
                       f"cannot verify nft-rules.conf: {exc}")
    countries = settings.get("BLOCKLIST_COUNTRIES", "").strip()
    protections_clear = not nft_enabled and not zapret_enabled and not countries
    report.add("PASS" if protections_clear else "BLOCK", "PROXY_PORT change side effects",
               "geoblock, SYN limiter and Zapret2 are inactive; port staging will not migrate their firewall rules"
               if protections_clear else
               f"active protections would be migrated by upstream settings set: NFT_ENABLED={nft_enabled}, ZAPRET2_APPLIED={zapret_enabled}, BLOCKLIST_COUNTRIES={countries or '<empty>'}")

    web_domain = domains.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    selfmask_domain = domains.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_web = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    if not saved_web and saved_selfmask:
        saved_web = "web." + saved_selfmask
    for label, value in (("WEB_DOMAIN", web_domain), ("SELFMASK_DOMAIN", selfmask_domain)):
        report.add("PASS" if valid_domain(value) else "BLOCK", label,
                   value or "missing or invalid FQDN")
    report.add("PASS" if web_domain and web_domain == saved_web else "BLOCK",
               "WEB domain agreement", f"project={web_domain or '<missing>'}; MTProxyL effective={saved_web or '<missing>'}")
    report.add("PASS" if selfmask_domain and selfmask_domain == saved_selfmask else "BLOCK",
               "Selfmask domain agreement", f"project={selfmask_domain or '<missing>'}; MTProxyL={saved_selfmask or '<missing>'}")
    report.add("PASS" if web_domain and selfmask_domain and web_domain != selfmask_domain else "BLOCK",
               "WEB / Selfmask SNI separation", "domains are distinct" if web_domain != selfmask_domain else "domains must differ")

    remnawave = {
        item.strip().lower().rstrip(".")
        for item in re.split(r"[\s,]+", domains.get("REMNAWAVE_SNI_DOMAINS", "").strip())
        if item.strip()
    }
    required = {
        key: domains.get(key, "").strip().lower().rstrip(".")
        for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN")
        if domains.get(key, "").strip()
    }
    for key, value in required.items():
        good = valid_domain(value) and value in remnawave
        report.add("PASS" if good else "BLOCK", f"{key} routed to Xray",
                   f"{value} {'is' if value in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS")
    collisions = sorted({web_domain, selfmask_domain} & remnawave)
    report.add("PASS" if not collisions else "BLOCK", "SNI collision check",
               "WEB and Selfmask are outside the Remnawave SNI set" if not collisions
               else "overlap: " + ", ".join(collisions))

    dns_values = dns_a(args.getent_command, web_domain) if valid_domain(web_domain) else set()
    report.add("PASS" if dns_values else "BLOCK", "WEB public A record",
               ", ".join(sorted(dns_values)) if dns_values else f"no IPv4 A answer for {web_domain or '<invalid>'}")
    dns_check = settings.get("WEB_DNS_CHECK", "true").lower() != "false"
    expected_ip = args.server_public_ip.strip()
    if not expected_ip:
        custom_ip = settings.get("CUSTOM_IP", "").strip()
        try:
            ipaddress.IPv4Address(custom_ip)
            expected_ip = custom_ip
        except ipaddress.AddressValueError:
            expected_ip = ""
    if dns_values and dns_check:
        try:
            ipaddress.IPv4Address(expected_ip)
            expected_ok = expected_ip in dns_values
        except ipaddress.AddressValueError:
            expected_ok = False
        report.add("PASS" if expected_ok else "BLOCK", "WEB DNS origin agreement",
                   f"DNS includes expected VPS IPv4 {expected_ip}" if expected_ok
                   else f"cannot prove WEB A record matches VPS; pass --server-public-ip (DNS={sorted(dns_values)}, expected={expected_ip or '<unset>'})")
    elif dns_values:
        report.add("WARN", "WEB DNS origin agreement",
                   "WEB_DNS_CHECK=false; CDN/proxy routing and HTTP-01 forwarding require operator verification")

    own_cert_dir = args.letsencrypt_dir / web_domain
    selfmask_cert_dir = args.letsencrypt_dir / selfmask_domain
    own_pair = (own_cert_dir / "fullchain.pem").is_file() and (own_cert_dir / "privkey.pem").is_file()
    cert_dir = own_cert_dir if own_pair else selfmask_cert_dir
    cert_domains = [web_domain] if own_pair else [selfmask_domain, web_domain]
    if valid_domain(web_domain) and valid_domain(selfmask_domain):
        cert_pair(report, args.openssl_command, cert_dir, cert_domains, "WEB TLS certificate")
    else:
        report.add("BLOCK", "WEB TLS certificate", "invalid WEB/Selfmask domains prevent certificate lookup")

    try:
        ss_result = run([args.ss_command, "-H", "-lntp"])
        listeners = []
        if ss_result.returncode:
            raise RuntimeError(ss_result.stdout.strip() or "ss failed")
        for line in ss_result.stdout.splitlines():
            item = parse_listener_line(line)
            if item:
                listeners.append(item)
        report.add("PASS", "Socket inventory", f"{len(listeners)} TCP listener(s)")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "Socket inventory", str(exc))
        listeners = []

    def owners_for(port: int) -> set[str]:
        return {owner for _host, p, owners in listeners if p == port for owner in owners}

    xray_hint = services.get("XRAY_LISTENER_PROCESS_HINT", services.get("XRAY_SERVICE_HINT", "rw-core"))
    public_owners = owners_for(443)
    xray_ok = bool(public_owners) and all(
        xray_hint in owner or "rw-core" in owner for owner in public_owners
    )
    report.add("PASS" if xray_ok else "BLOCK", "Public Xray :443 preserved",
               ", ".join(sorted(public_owners)) if xray_ok else
               f"expected only Xray owner hint {xray_hint!r}; found {sorted(public_owners)}")
    if any("haproxy" in owner for owner in public_owners):
        report.add("BLOCK", "No premature HAProxy :443 bind", "HAProxy must not own public :443 before the Xray handover")

    bootstrap_sni_port = services.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444")
    telemt_hint = services.get("MTPROXYL_LISTENER_PROCESS_HINT", "telemt").lower()
    found_telemt = owners_for(int(bootstrap_port)) if bootstrap_port.isdigit() else set()
    telemt_at_bootstrap = any(telemt_hint in owner.lower() or owner.lower() in telemt_hint
                              for owner in found_telemt)
    if current_proxy_port == bootstrap_port:
        telemt_state_ok = telemt_at_bootstrap
        telemt_detail = f"current Telemt bootstrap :{bootstrap_port} is owned by {sorted(found_telemt)}"
    elif port_ok:
        telemt_state_ok = not telemt_at_bootstrap
        telemt_detail = (
            f"old direct Telemt listener :{bootstrap_port} is stopped"
            if telemt_state_ok else
            f"old direct Telemt listener :{bootstrap_port} is still owned by {sorted(found_telemt)}"
        )
    else:
        telemt_state_ok = False
        telemt_detail = f"cannot reconcile Telemt listener :{bootstrap_port} with PROXY_PORT={current_proxy_port}"
    report.add("PASS" if telemt_state_ok else "BLOCK", "Telemt listener handover state", telemt_detail)

    valid = bootstrap_sni_port.isdigit() and 1 <= int(bootstrap_sni_port) <= 65535
    found = owners_for(int(bootstrap_sni_port)) if valid else set()
    sni_ok = any("haproxy" in owner.lower() for owner in found)
    report.add("PASS" if sni_ok else "BLOCK", "Temporary SNI listener",
               f":{bootstrap_sni_port} owned by {sorted(found)}" if sni_ok
               else f"expected :{bootstrap_sni_port} owned by HAProxy; found {sorted(found)}")

    web_private = {
        "WEB_MTPROXY_PORT": settings.get("WEB_MTPROXY_PORT", ports.get("MTPROTO_BACKEND_PORT", "15443")),
        "WEB_TLS_PORT": settings.get("WEB_TLS_PORT", ports.get("WEB_TLS_PORT", "15444")),
        "WEB_LISTEN_PORT": settings.get("WEB_LISTEN_PORT", ports.get("WEB_HTTP_PORT", "15080")),
    }
    private_numbers: set[int] = set()
    for key, raw in web_private.items():
        valid = raw.isdigit() and 1 <= int(raw) <= 65535
        value = int(raw) if valid else -1
        distinct = valid and value not in private_numbers and value not in {80, 443}
        if valid:
            private_numbers.add(value)
        found = owners_for(value) if valid else set()
        report.add("PASS" if distinct and not found else "BLOCK", f"{key} reservation",
                   f":{raw} is free for the future WEB/Telemt listener" if distinct and not found
                   else f"invalid/duplicate port or already occupied by {sorted(found)}")

    selfmask_port = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444")
    if selfmask_port.isdigit() and 1 <= int(selfmask_port) <= 65535:
        same_as_private = int(selfmask_port) in private_numbers
        report.add("BLOCK" if same_as_private else "PASS",
                   "Selfmask / WEB port separation",
                   f"Selfmask :{selfmask_port} conflicts with a WEB private listener"
                   if same_as_private else f"Selfmask :{selfmask_port} is distinct from WEB private ports")
    else:
        report.add("BLOCK", "Selfmask backend port", f"invalid TCP port {selfmask_port!r}")

    if args.haproxy_config.is_symlink() or not args.haproxy_config.is_file():
        report.add("BLOCK", "Active HAProxy config", f"not a regular non-symlink file: {args.haproxy_config}")
        config_text = ""
    else:
        try:
            config_text = args.haproxy_config.read_text(encoding="utf-8")
            report.add("PASS", "Active HAProxy config", str(args.haproxy_config))
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "Active HAProxy config", str(exc))
            config_text = ""

    current_binds = all_bind_ports(config_text)
    target_bootstrap = bootstrap_sni_port.isdigit() and int(bootstrap_sni_port) in current_binds
    report.add("PASS" if target_bootstrap else "BLOCK", "Bootstrap SNI config bind",
               f"active HAProxy config contains :{bootstrap_sni_port}" if target_bootstrap
               else f"active HAProxy config does not contain configured bootstrap port :{bootstrap_sni_port}")
    if 443 in current_binds:
        report.add("BLOCK", "Active config public bind", "current custom config already contains :443; refusing pre-cutover WEB preparation")

    try:
        syntax = run([str(args.haproxy_binary), "-c", "-q", "-f", str(args.haproxy_config)])
        report.add("PASS" if syntax.returncode == 0 else "BLOCK", "HAProxy syntax",
                   syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        unit = run([
            args.systemctl_command, "show", args.systemd_unit, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "ExecStart",
        ])
        if unit.returncode:
            raise RuntimeError(unit.stdout.strip() or "systemctl show failed")
        props = parse_systemd(unit.stdout)
        for key, expected in (("LoadState", "loaded"), ("ActiveState", "active"), ("SubState", "running")):
            actual = props.get(key, "")
            report.add("PASS" if actual == expected else "BLOCK", f"systemd {key}",
                       f"expected {expected}, found {actual or '<missing>'}")
        exec_start = props.get("ExecStart", "")
        exact = str(args.haproxy_binary) in exec_start and str(args.haproxy_config) in exec_start
        report.add("PASS" if exact else "BLOCK", "systemd ExecStart",
                   "unit references the configured binary and active config" if exact
                   else f"expected both {args.haproxy_binary} and {args.haproxy_config}")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "systemd unit", str(exc))

    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
, cli_text, re.MULTILINE)
        installed_version = version_match.group(1) if version_match else ""
        try:
            registry = load_registry()
            compatibility = verified_version(installed_version, registry)
            registry_error = ""
        except CompatibilityRegistryError as exc:
            compatibility = None
            registry_error = str(exc)
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL compatibility registry",
                   f"{installed_version}: Verified" if compatibility else
                   (registry_error or "VERSION marker not found; no compatibility decision available"))
        report.add("PASS" if compatibility else "BLOCK", "MTProxyL version",
                   installed_version if compatibility else
                   (installed_version or "VERSION marker not found"))
        try:
            branch = branch_file.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            branch = ""
        expected_commit = compatibility["commit"] if compatibility else ""
        report.add("PASS" if expected_commit and branch == expected_commit else "BLOCK",
                   "MTProxyL commit marker",
                   branch or ("missing .branch marker; expected " + expected_commit if expected_commit else
                              "no Verified commit is registered for this version"))
        expected_sources = compatibility["web_source_blobs"] if compatibility else {}
        for relative in sorted(set(expected_sources) | {
            "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
            "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
        }):
            expected_blob = expected_sources.get(relative)
            if not expected_blob:
                report.add("BLOCK", f"MTProxyL source integrity {relative}",
                           "no Verified source pin is registered for this version")
                continue
            try:
                digest = run([
                    args.git_command, "-C", str(args.mtproxyl_dir),
                    "hash-object", "--", relative,
                ])
                actual_blob = digest.stdout.strip() if digest.returncode == 0 else ""
                matches = actual_blob == expected_blob
                detail = f"expected {expected_blob}, found {actual_blob or digest.stdout.strip() or 'hash failed'}"
            except (OSError, subprocess.TimeoutExpired) as exc:
                matches, detail = False, str(exc)
            report.add("PASS" if matches else "BLOCK",
                       f"MTProxyL source integrity {relative}",
                       "matches reviewed upstream blob" if matches else detail)

    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("SELFMASK_CERT_MODE", "letsencrypt"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        report.add("PASS" if actual.lower() == expected else "BLOCK",
                   key, f"expected {expected!r}, found {actual or '<missing>'!r}")

    web_enabled_value = settings.get("WEB_ENABLED", "").lower()
    report.add("PASS" if web_enabled_value == "false" else "BLOCK", "WEB activation state",
               "WEB is explicitly disabled; pre-enable gate is applicable" if web_enabled_value == "false"
               else f"expected explicit false before enable, found {web_enabled_value or '<missing>'!r}")
    mode = settings.get("PROXY_MODE", "").lower()
    report.add("PASS" if mode == "mtproto" else "BLOCK", "PROXY_MODE",
               f"expected mtproto before WEB activation, found {mode!r}")

    web_frontend = settings.get("WEB_FRONTEND", "").strip().lower()
    report.add("BLOCK" if web_frontend == "haproxy-nginx" else "PASS",
               "WEB frontend topology",
               "WEB_FRONTEND=haproxy-nginx selects the separate external-HAProxy/Nginx topology"
               if web_frontend == "haproxy-nginx"
               else f"native embedded HAProxy selected (WEB_FRONTEND={web_frontend or '<unset>'})")
    web_listen_addr = settings.get("WEB_LISTEN_ADDR", "127.0.0.1").strip().lower()
    web_listen_ok = web_listen_addr in {"127.0.0.1", "::1", "localhost"}
    report.add("PASS" if web_listen_ok else "BLOCK", "Telemt WEB bind scope",
               f"WEB_LISTEN_ADDR={web_listen_addr or '<empty>'}; expected loopback-only")

    current_proxy_port = settings.get("PROXY_PORT", "")
    bootstrap_port = ports.get("MTPROXYL_BOOTSTRAP_PORT", services.get("MTPROXYL_BOOTSTRAP_PORT", "24443"))
    port_ok = current_proxy_port.isdigit() and int(current_proxy_port) == 443
    report.add("PASS" if port_ok else "BLOCK", "WEB public port prerequisite",
               "PROXY_PORT=443 is staged in settings" if port_ok else
               f"native embedded-HAProxy shared WEB requires PROXY_PORT=443; current value is {current_proxy_port or '<missing>'}. Do not change it while Telemt is running: upstream settings set restarts the engine.")

    if current_proxy_port == bootstrap_port:
        report.add("PASS", "Current Telemt state",
                   f"bootstrap layout still uses :{bootstrap_port}; stop Telemt before staging PROXY_PORT=443")
    elif port_ok:
        report.add("PASS", "Current Telemt state",
                   f"PROXY_PORT is staged to :443; the old direct Telemt listener :{bootstrap_port} must be stopped")
    else:
        report.add("BLOCK", "Current Telemt state",
                   f"unexpected PROXY_PORT={current_proxy_port!r}; expected bootstrap :{bootstrap_port} or staged :443")

    if args.nft_settings:
        try:
            nft_settings = read_assignments(args.nft_settings)
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "MTProxyL protection state", str(exc))
            nft_settings = {}
        nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
        zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
    else:
        nft_path = args.mtproxyl_dir / "nft-rules.conf"
        try:
            nft_settings = read_assignments(nft_path)
            nft_enabled = nft_settings.get("NFT_ENABLED", "false").lower() == "true"
            zapret_enabled = nft_settings.get("ZAPRET2_APPLIED", "false").lower() == "true"
        except (OSError, UnicodeError) as exc:
            nft_settings = {}
            nft_enabled = zapret_enabled = False
            report.add("BLOCK", "MTProxyL protection state",
                       f"cannot verify nft-rules.conf: {exc}")
    countries = settings.get("BLOCKLIST_COUNTRIES", "").strip()
    protections_clear = not nft_enabled and not zapret_enabled and not countries
    report.add("PASS" if protections_clear else "BLOCK", "PROXY_PORT change side effects",
               "geoblock, SYN limiter and Zapret2 are inactive; port staging will not migrate their firewall rules"
               if protections_clear else
               f"active protections would be migrated by upstream settings set: NFT_ENABLED={nft_enabled}, ZAPRET2_APPLIED={zapret_enabled}, BLOCKLIST_COUNTRIES={countries or '<empty>'}")

    web_domain = domains.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    selfmask_domain = domains.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    saved_web = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    if not saved_web and saved_selfmask:
        saved_web = "web." + saved_selfmask
    for label, value in (("WEB_DOMAIN", web_domain), ("SELFMASK_DOMAIN", selfmask_domain)):
        report.add("PASS" if valid_domain(value) else "BLOCK", label,
                   value or "missing or invalid FQDN")
    report.add("PASS" if web_domain and web_domain == saved_web else "BLOCK",
               "WEB domain agreement", f"project={web_domain or '<missing>'}; MTProxyL effective={saved_web or '<missing>'}")
    report.add("PASS" if selfmask_domain and selfmask_domain == saved_selfmask else "BLOCK",
               "Selfmask domain agreement", f"project={selfmask_domain or '<missing>'}; MTProxyL={saved_selfmask or '<missing>'}")
    report.add("PASS" if web_domain and selfmask_domain and web_domain != selfmask_domain else "BLOCK",
               "WEB / Selfmask SNI separation", "domains are distinct" if web_domain != selfmask_domain else "domains must differ")

    remnawave = {
        item.strip().lower().rstrip(".")
        for item in re.split(r"[\s,]+", domains.get("REMNAWAVE_SNI_DOMAINS", "").strip())
        if item.strip()
    }
    required = {
        key: domains.get(key, "").strip().lower().rstrip(".")
        for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN")
        if domains.get(key, "").strip()
    }
    for key, value in required.items():
        good = valid_domain(value) and value in remnawave
        report.add("PASS" if good else "BLOCK", f"{key} routed to Xray",
                   f"{value} {'is' if value in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS")
    collisions = sorted({web_domain, selfmask_domain} & remnawave)
    report.add("PASS" if not collisions else "BLOCK", "SNI collision check",
               "WEB and Selfmask are outside the Remnawave SNI set" if not collisions
               else "overlap: " + ", ".join(collisions))

    dns_values = dns_a(args.getent_command, web_domain) if valid_domain(web_domain) else set()
    report.add("PASS" if dns_values else "BLOCK", "WEB public A record",
               ", ".join(sorted(dns_values)) if dns_values else f"no IPv4 A answer for {web_domain or '<invalid>'}")
    dns_check = settings.get("WEB_DNS_CHECK", "true").lower() != "false"
    expected_ip = args.server_public_ip.strip()
    if not expected_ip:
        custom_ip = settings.get("CUSTOM_IP", "").strip()
        try:
            ipaddress.IPv4Address(custom_ip)
            expected_ip = custom_ip
        except ipaddress.AddressValueError:
            expected_ip = ""
    if dns_values and dns_check:
        try:
            ipaddress.IPv4Address(expected_ip)
            expected_ok = expected_ip in dns_values
        except ipaddress.AddressValueError:
            expected_ok = False
        report.add("PASS" if expected_ok else "BLOCK", "WEB DNS origin agreement",
                   f"DNS includes expected VPS IPv4 {expected_ip}" if expected_ok
                   else f"cannot prove WEB A record matches VPS; pass --server-public-ip (DNS={sorted(dns_values)}, expected={expected_ip or '<unset>'})")
    elif dns_values:
        report.add("WARN", "WEB DNS origin agreement",
                   "WEB_DNS_CHECK=false; CDN/proxy routing and HTTP-01 forwarding require operator verification")

    own_cert_dir = args.letsencrypt_dir / web_domain
    selfmask_cert_dir = args.letsencrypt_dir / selfmask_domain
    own_pair = (own_cert_dir / "fullchain.pem").is_file() and (own_cert_dir / "privkey.pem").is_file()
    cert_dir = own_cert_dir if own_pair else selfmask_cert_dir
    cert_domains = [web_domain] if own_pair else [selfmask_domain, web_domain]
    if valid_domain(web_domain) and valid_domain(selfmask_domain):
        cert_pair(report, args.openssl_command, cert_dir, cert_domains, "WEB TLS certificate")
    else:
        report.add("BLOCK", "WEB TLS certificate", "invalid WEB/Selfmask domains prevent certificate lookup")

    try:
        ss_result = run([args.ss_command, "-H", "-lntp"])
        listeners = []
        if ss_result.returncode:
            raise RuntimeError(ss_result.stdout.strip() or "ss failed")
        for line in ss_result.stdout.splitlines():
            item = parse_listener_line(line)
            if item:
                listeners.append(item)
        report.add("PASS", "Socket inventory", f"{len(listeners)} TCP listener(s)")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "Socket inventory", str(exc))
        listeners = []

    def owners_for(port: int) -> set[str]:
        return {owner for _host, p, owners in listeners if p == port for owner in owners}

    xray_hint = services.get("XRAY_LISTENER_PROCESS_HINT", services.get("XRAY_SERVICE_HINT", "rw-core"))
    public_owners = owners_for(443)
    xray_ok = bool(public_owners) and all(
        xray_hint in owner or "rw-core" in owner for owner in public_owners
    )
    report.add("PASS" if xray_ok else "BLOCK", "Public Xray :443 preserved",
               ", ".join(sorted(public_owners)) if xray_ok else
               f"expected only Xray owner hint {xray_hint!r}; found {sorted(public_owners)}")
    if any("haproxy" in owner for owner in public_owners):
        report.add("BLOCK", "No premature HAProxy :443 bind", "HAProxy must not own public :443 before the Xray handover")

    bootstrap_sni_port = services.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444")
    telemt_hint = services.get("MTPROXYL_LISTENER_PROCESS_HINT", "telemt").lower()
    found_telemt = owners_for(int(bootstrap_port)) if bootstrap_port.isdigit() else set()
    telemt_at_bootstrap = any(telemt_hint in owner.lower() or owner.lower() in telemt_hint
                              for owner in found_telemt)
    if current_proxy_port == bootstrap_port:
        telemt_state_ok = telemt_at_bootstrap
        telemt_detail = f"current Telemt bootstrap :{bootstrap_port} is owned by {sorted(found_telemt)}"
    elif port_ok:
        telemt_state_ok = not telemt_at_bootstrap
        telemt_detail = (
            f"old direct Telemt listener :{bootstrap_port} is stopped"
            if telemt_state_ok else
            f"old direct Telemt listener :{bootstrap_port} is still owned by {sorted(found_telemt)}"
        )
    else:
        telemt_state_ok = False
        telemt_detail = f"cannot reconcile Telemt listener :{bootstrap_port} with PROXY_PORT={current_proxy_port}"
    report.add("PASS" if telemt_state_ok else "BLOCK", "Telemt listener handover state", telemt_detail)

    valid = bootstrap_sni_port.isdigit() and 1 <= int(bootstrap_sni_port) <= 65535
    found = owners_for(int(bootstrap_sni_port)) if valid else set()
    sni_ok = any("haproxy" in owner.lower() for owner in found)
    report.add("PASS" if sni_ok else "BLOCK", "Temporary SNI listener",
               f":{bootstrap_sni_port} owned by {sorted(found)}" if sni_ok
               else f"expected :{bootstrap_sni_port} owned by HAProxy; found {sorted(found)}")

    web_private = {
        "WEB_MTPROXY_PORT": settings.get("WEB_MTPROXY_PORT", ports.get("MTPROTO_BACKEND_PORT", "15443")),
        "WEB_TLS_PORT": settings.get("WEB_TLS_PORT", ports.get("WEB_TLS_PORT", "15444")),
        "WEB_LISTEN_PORT": settings.get("WEB_LISTEN_PORT", ports.get("WEB_HTTP_PORT", "15080")),
    }
    private_numbers: set[int] = set()
    for key, raw in web_private.items():
        valid = raw.isdigit() and 1 <= int(raw) <= 65535
        value = int(raw) if valid else -1
        distinct = valid and value not in private_numbers and value not in {80, 443}
        if valid:
            private_numbers.add(value)
        found = owners_for(value) if valid else set()
        report.add("PASS" if distinct and not found else "BLOCK", f"{key} reservation",
                   f":{raw} is free for the future WEB/Telemt listener" if distinct and not found
                   else f"invalid/duplicate port or already occupied by {sorted(found)}")

    selfmask_port = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444")
    if selfmask_port.isdigit() and 1 <= int(selfmask_port) <= 65535:
        same_as_private = int(selfmask_port) in private_numbers
        report.add("BLOCK" if same_as_private else "PASS",
                   "Selfmask / WEB port separation",
                   f"Selfmask :{selfmask_port} conflicts with a WEB private listener"
                   if same_as_private else f"Selfmask :{selfmask_port} is distinct from WEB private ports")
    else:
        report.add("BLOCK", "Selfmask backend port", f"invalid TCP port {selfmask_port!r}")

    if args.haproxy_config.is_symlink() or not args.haproxy_config.is_file():
        report.add("BLOCK", "Active HAProxy config", f"not a regular non-symlink file: {args.haproxy_config}")
        config_text = ""
    else:
        try:
            config_text = args.haproxy_config.read_text(encoding="utf-8")
            report.add("PASS", "Active HAProxy config", str(args.haproxy_config))
        except (OSError, UnicodeError) as exc:
            report.add("BLOCK", "Active HAProxy config", str(exc))
            config_text = ""

    current_binds = all_bind_ports(config_text)
    target_bootstrap = bootstrap_sni_port.isdigit() and int(bootstrap_sni_port) in current_binds
    report.add("PASS" if target_bootstrap else "BLOCK", "Bootstrap SNI config bind",
               f"active HAProxy config contains :{bootstrap_sni_port}" if target_bootstrap
               else f"active HAProxy config does not contain configured bootstrap port :{bootstrap_sni_port}")
    if 443 in current_binds:
        report.add("BLOCK", "Active config public bind", "current custom config already contains :443; refusing pre-cutover WEB preparation")

    try:
        syntax = run([str(args.haproxy_binary), "-c", "-q", "-f", str(args.haproxy_config)])
        report.add("PASS" if syntax.returncode == 0 else "BLOCK", "HAProxy syntax",
                   syntax.stdout.strip() or f"exit {syntax.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "HAProxy syntax", str(exc))

    try:
        unit = run([
            args.systemctl_command, "show", args.systemd_unit, "--no-page",
            "-p", "LoadState", "-p", "ActiveState", "-p", "SubState",
            "-p", "UnitFileState", "-p", "ExecStart",
        ])
        if unit.returncode:
            raise RuntimeError(unit.stdout.strip() or "systemctl show failed")
        props = parse_systemd(unit.stdout)
        for key, expected in (("LoadState", "loaded"), ("ActiveState", "active"), ("SubState", "running")):
            actual = props.get(key, "")
            report.add("PASS" if actual == expected else "BLOCK", f"systemd {key}",
                       f"expected {expected}, found {actual or '<missing>'}")
        exec_start = props.get("ExecStart", "")
        exact = str(args.haproxy_binary) in exec_start and str(args.haproxy_config) in exec_start
        report.add("PASS" if exact else "BLOCK", "systemd ExecStart",
                   "unit references the configured binary and active config" if exact
                   else f"expected both {args.haproxy_binary} and {args.haproxy_config}")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        report.add("BLOCK", "systemd unit", str(exc))

    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
