#!/usr/bin/env python3
"""Readiness checks for the pinned MTProxyL 1.8.21 WEB + Selfmask HAProxy layout."""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys

REQUIRED_SECTIONS = {
    ("frontend", "mtproxyl_http"),
    ("frontend", "mtproxyl_public"),
    ("frontend", "mtproxyl_selfmask"),
    ("frontend", "mtproxyl_web"),
    ("backend", "mtproxyl_mtproto"),
    ("backend", "mtproxyl_web_tls"),
    ("backend", "mtproxyl_site"),
    ("backend", "mtproxyl_static"),
}


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


_LABELS_RU = {
    "MTProxyL settings": "Настройки MTProxyL",
    "Selfmask domain agreement": "Совпадение домена Selfmask",
    "WEB domain agreement": "Совпадение домена WEB",
    "Remnawave SNI uniqueness": "Уникальность SNI Remnawave",
    "Remnawave SNI allowlist": "Список разрешённых SNI Remnawave",
    "WEB SNI separation": "Отделение SNI WEB",
    "Selfmask SNI separation": "Отделение SNI Selfmask",
    "WEB / Selfmask separation": "Разделение WEB и Selfmask",
    "MTProxyL HAProxy config structure": "Структура конфигурации HAProxy MTProxyL",
    "Selfmask bind port": "Порт привязки Selfmask",
    "Selfmask port agreement": "Совпадение порта Selfmask",
    "Selfmask loopback-only bind": "Привязка Selfmask только к loopback",
    "Public WEB SNI route": "Публичный SNI-маршрут WEB",
    "Public MTProto fallback": "Резервный маршрут MTProto",
    "WEB TLS PROXY receiver": "Приём PROXY для WEB TLS",
    "WEB TLS PROXY sender": "Отправка PROXY для WEB TLS",
}


def _localized_label(label: str) -> str:
    """Translate a known readiness label when Russian output is selected."""
    if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return _LABELS_RU.get(label, label)
    return label


_DETAILS_RU = {
    "value is empty": "значение не задано",
    "invalid hostname": "некорректное доменное имя",
    "list is empty": "список пуст",
    "contains at least one hostname": "содержит как минимум одно доменное имя",
    "WEB_DOMAIN is outside REMNAWAVE_SNI_DOMAINS": "WEB_DOMAIN не входит в REMNAWAVE_SNI_DOMAINS",
    "SELFMASK_DOMAIN is outside REMNAWAVE_SNI_DOMAINS": "SELFMASK_DOMAIN не входит в REMNAWAVE_SNI_DOMAINS",
    "WEB_DOMAIN and SELFMASK_DOMAIN are distinct": "WEB_DOMAIN и SELFMASK_DOMAIN различаются",
    "required WEB, Selfmask, MTProto and public frontends are present": "обязательные frontend WEB, Selfmask, MTProto и публичный frontend присутствуют",
    "must be a TCP port from 1 to 65535": "должен быть TCP-портом от 1 до 65535",
    "shared WEB TLS frontend has one loopback bind and accepts PROXY protocol": "общий WEB TLS frontend имеет одну loopback-привязку и принимает PROXY protocol",
    "public SNI frontend sends PROXY protocol to WEB TLS frontend": "публичный SNI frontend отправляет PROXY protocol в WEB TLS frontend",
    "unknown/non-WEB SNI falls through to mtproxyl_mtproto": "неизвестный или не-WEB SNI направляется в mtproxyl_mtproto",
}


def _localized_detail(detail: str) -> str:
    if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return _DETAILS_RU.get(detail, detail)
    return detail


class Readiness:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passes: list[str] = []

    def check(self, ok: bool, label: str, detail: str) -> None:
        if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
            label = _localized_label(label)
            detail = _localized_detail(detail)
        line = f"[{'PASS' if ok else 'BLOCK'}] {label}: {detail}"
        print(line)
        (self.passes if ok else self.failures).append(line)

    def finish(self) -> int:
        if self.failures:
            print(_operator_text(
                f"MTProxyL WEB + Selfmask HAProxy readiness: NOT READY ({len(self.failures)} blocker(s), {len(self.passes)} passed check(s))",
                f"Проверка готовности MTProxyL WEB + Selfmask HAProxy: НЕ ГОТОВО ({len(self.failures)} блокирующих проблем, пройдено проверок: {len(self.passes)})"
            ))
            return 1
        print(_operator_text(
            f"MTProxyL WEB + Selfmask HAProxy readiness: READY ({len(self.passes)} checks passed)",
            f"Проверка готовности MTProxyL WEB + Selfmask HAProxy: ГОТОВО (пройдено проверок: {len(self.passes)})"
        ))
        return 0


def read_settings(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise OSError(_operator_text(
            f"not a regular non-symlink file: {path}",
            f"ожидался обычный файл без symlink: {path}"
        ))
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"""([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")s*""", line)
        if match:
            values[match.group(1)] = next(value for value in match.groups()[1:] if value is not None)
    return values


def parse_sections(text: str) -> set[tuple[str, str]]:
    sections: set[tuple[str, str]] = set()
    for line in text.splitlines():
        match = re.match(r"^s*(frontend|backend)s+([A-Za-z0-9_.-]+)", line)
        if match:
            sections.add((match.group(1), match.group(2)))
    return sections


def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Read-only readiness checks for MTProxyL WEB + Selfmask HAProxy.",
        "Проверка готовности схемы MTProxyL WEB + Selfmask (только чтение)."
    ))
    parser.add_argument("--settings", type=pathlib.Path, required=True, help=_operator_text("Path to MTProxyL settings.conf", "Путь к settings.conf MTProxyL"))
    parser.add_argument("--config", type=pathlib.Path, required=True, help=_operator_text("Path to custom HAProxy config", "Путь к пользовательской конфигурации HAProxy"))
    parser.add_argument("--web-domain", required=True, help=_operator_text("Configured WEB domain", "Домен WEB из конфигурации"))
    parser.add_argument("--selfmask-domain", required=True, help=_operator_text("Configured Selfmask domain", "Домен Selfmask из конфигурации"))
    parser.add_argument("--selfmask-port", default="8444", help=_operator_text("Selfmask loopback port", "Loopback-порт Selfmask"))
    parser.add_argument("--remnawave-sni-domains", default="", help=_operator_text("Whitespace-separated Remnawave SNI hostnames", "Домены SNI Remnawave через пробел"))
    parser.add_argument("--panel-domain", default="", help=_operator_text("Panel hostname", "Домен панели"))
    parser.add_argument("--subscription-domain", default="", help=_operator_text("Subscription hostname", "Домен подписок"))
    parser.add_argument("--selfsteal-domain", default="", help=_operator_text("Node Selfsteal hostname", "Домен Selfsteal узла Node"))
    args = parser.parse_args()
    result = Readiness()
    try:
        settings = read_settings(args.settings)
        config = args.config
        if config.is_symlink() or not config.is_file():
            raise OSError(_operator_text(
                f"not a regular non-symlink file: {config}",
                f"ожидался обычный файл без symlink: {config}"
            ))
        config_text = config.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        result.check(False, "MTProxyL settings", str(exc))
        return result.finish()

    for key, expected in (
        ("FRONT_SERVER", "haproxy"),
        ("NGINX_CUSTOM_ENABLED", "true"),
        ("SELFMASK_ENABLED", "true"),
        ("WEB_ENABLED", "true"),
        ("WEB_LAYOUT", "shared"),
    ):
        actual = settings.get(key, "")
        result.check(actual.lower() == expected, key, f"expected {expected!r}, found {actual!r}")

    configured_selfmask = args.selfmask_domain.lower()
    saved_selfmask = settings.get("SELFMASK_DOMAIN", "").lower()
    result.check(bool(configured_selfmask) and configured_selfmask == saved_selfmask,
                 "Selfmask domain agreement", f"configured {configured_selfmask!r}, found {saved_selfmask!r}")
    configured_web = args.web_domain.lower()
    saved_web = settings.get("WEB_DOMAIN", "").lower()
    result.check(bool(configured_web) and configured_web == saved_web,
                 "WEB domain agreement", f"configured {configured_web!r}, found {saved_web!r}")
    remnawave = args.remnawave_sni_domains.split()
    remnawave_lower = [item.lower() for item in remnawave]
    result.check(len(remnawave_lower) == len(set(remnawave_lower)),
                 "Remnawave SNI uniqueness", "contains duplicate hostnames" if len(remnawave_lower) != len(set(remnawave_lower)) else "unique")
    result.check(bool(remnawave_lower), "Remnawave SNI allowlist",
                 "list is empty" if not remnawave_lower else "contains at least one hostname")
    result.check(configured_web not in remnawave_lower, "WEB SNI separation",
                 "WEB_DOMAIN is outside REMNAWAVE_SNI_DOMAINS" if configured_web in remnawave_lower else "separate")
    result.check(configured_selfmask not in remnawave_lower, "Selfmask SNI separation",
                 "SELFMASK_DOMAIN is outside REMNAWAVE_SNI_DOMAINS" if configured_selfmask in remnawave_lower else "separate")
    result.check(configured_web != configured_selfmask,
                 "WEB / Selfmask separation", "WEB_DOMAIN and SELFMASK_DOMAIN are distinct")

    sections = parse_sections(config_text)
    result.check(REQUIRED_SECTIONS.issubset(sections), "MTProxyL HAProxy config structure",
                 "required WEB, Selfmask, MTProto and public frontends are present")
    # Remaining checks are intentionally conservative. The exact upstream
    # WEB/Selfmask frontend names and bind scope are validated from config data.
    selfmask_port = str(args.selfmask_port)
    try:
        if not 1 <= int(selfmask_port) <= 65535:
            raise ValueError()
    except ValueError:
        result.check(False, "Selfmask bind port", f"must be a TCP port from 1 to 65535")
        return result.finish()

    selfmask_section = re.search(r"frontends+mtproxyl_selfmask(.*?)(?=^S|Z)", config_text, re.M | re.S)
    selfmask_binds = re.findall(r"^s*binds+(S+)", selfmask_section.group(1), re.M) if selfmask_section else []
    bind_ok = len(selfmask_binds) == 1 and selfmask_binds[0] == f"127.0.0.1:{selfmask_port}"
    result.check(bind_ok, "Selfmask loopback-only bind",
                 "loopback-only" if bind_ok else "must bind exactly once to 127.0.0.1 on the configured Selfmask port")
    public = re.search(r"frontends+mtproxyl_public(.*?)(?=^S|Z)", config_text, re.M | re.S)
    public_body = public.group(1) if public else ""
    web_route = re.search(r"use_backends+mtproxyl_web_tlss+ifs+{s*req.ssl_snis+-is+([^}]+)}", public_body)
    web_route_ok = bool(web_route and configured_web in web_route.group(1).lower().split())
    result.check(web_route_ok, "Public WEB SNI route",
                 "routes the configured WEB domain" if web_route_ok else "configured WEB domain is not routed")
    fallback = re.search(r"default_backends+mtproxyl_mtproto", public_body)
    result.check(bool(fallback), "Public MTProto fallback",
                 "unknown/non-WEB SNI falls through to mtproxyl_mtproto" if fallback else "default backend is not mtproxyl_mtproto")
    web_tls_section = re.search(r"frontends+mtproxyl_web(.*?)(?=^S|Z)", config_text, re.M | re.S)
    web_tls_body = web_tls_section.group(1) if web_tls_section else ""
    web_bind = re.search(r"^s*binds+127.0.0.1:d+s+accept-proxy", web_tls_body, re.M)
    result.check(bool(web_bind), "WEB TLS PROXY receiver",
                 "shared WEB TLS frontend has one loopback bind and accepts PROXY protocol" if web_bind else "missing loopback accept-proxy bind")
    web_backend = re.search(r"backends+mtproxyl_web_tls(.*?)(?=^S|Z)", config_text, re.M | re.S)
    web_backend_body = web_backend.group(1) if web_backend else ""
    web_send_proxy = re.search(r"^s*servers+S+s+S+s+.*send-proxy", web_backend_body, re.M)
    result.check(bool(web_send_proxy), "WEB TLS PROXY sender",
                 "public SNI frontend sends PROXY protocol to WEB TLS frontend" if web_send_proxy else "missing send-proxy on WEB TLS backend")
    return result.finish()


if __name__ == "__main__":
    sys.exit(main())
