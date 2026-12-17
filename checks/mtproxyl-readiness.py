#!/usr/bin/env python3
"""Read-only readiness check for the MTProxyL-managed WEB + Selfmask HAProxy layout.

The MTProxyL settings file is parsed as data. It is never sourced or executed.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys

DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
SECTION_RE = re.compile(r"^\s*(frontend|backend)\s+(\S+)\s*(?:#.*)?$")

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
    """Translate readiness labels when Russian output is selected."""
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return label
    direct = _LABELS_RU.get(label)
    if direct:
        return direct
    if label.endswith(" syntax"):
        return "Синтаксис " + label[:-len(" syntax")]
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
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return detail
    direct = _DETAILS_RU.get(detail)
    if direct:
        return direct
    if detail == "unique":
        return "дубликатов нет"
    if detail == "separate":
        return "домен не совпадает с другими SNI"
    if detail.startswith("duplicate domain "):
        return "домен повторяется: " + detail[len("duplicate domain "):]
    if detail.startswith("frontend mtproxyl_selfmask has exactly one bind on "):
        return "frontend mtproxyl_selfmask должен иметь ровно одну привязку на " + detail.rsplit(" on ", 1)[1]
    match = re.fullmatch(r"mtproxyl_public routes (\S+) to (\S+)", detail)
    if match:
        return f"mtproxyl_public направляет {match.group(1)} в {match.group(2)}"
    match = re.fullmatch(r"(.+) is (not )?in REMNAWAVE_SNI_DOMAINS", detail)
    if match:
        state = "не входит в" if match.group(2) else "входит в"
        return f"{match.group(1)} {state} REMNAWAVE_SNI_DOMAINS"
    if detail.startswith("domains.env=") and "; MTProxyL=" in detail:
        configured, saved = detail.split("; MTProxyL=", 1)
        return configured.replace("domains.env=", "domains.env: ") + "; значение MTProxyL: " + saved
    if detail.startswith("expected ") and ", found " in detail:
        expected, found = detail[len("expected "):].split(", found ", 1)
        return f"ожидалось {expected}, обнаружено {found}"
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
        match = SETTING_RE.fullmatch(line)
        if match:
            values[match.group(1)] = next(
                value for value in match.groups()[1:] if value is not None
            )
    return values


def split_domains(raw: str) -> list[str]:
    return [item for item in re.split(r"[\s,]+", raw.strip()) if item]


def normalized_domain(value: str, label: str, result: Readiness) -> str:
    value = value.strip().rstrip(".")
    valid = bool(DOMAIN_RE.fullmatch(value))
    result.check(valid, f"{label} syntax", value if value else "value is empty")
    return value.lower() if valid else ""


def extract_section(lines: list[str], kind: str, name: str) -> list[str]:
    starts = [
        index for index, line in enumerate(lines)
        if (match := SECTION_RE.match(line))
        and match.group(1) == kind and match.group(2) == name
    ]
    if len(starts) != 1:
        return []
    start = starts[0]
    end = next(
        (
            index for index in range(start + 1, len(lines))
            if SECTION_RE.match(lines[index])
        ),
        len(lines),
    )
    return lines[start:end]


def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Read-only readiness check for the MTProxyL WEB + Selfmask HAProxy layout.",
        "Проверка готовности схемы MTProxyL WEB + Selfmask с HAProxy (только чтение)."
    ))
    parser.add_argument("--settings", required=True, type=pathlib.Path,
                        help=_operator_text("Path to MTProxyL settings.conf", "Путь к settings.conf MTProxyL"))
    parser.add_argument("--config", required=True, type=pathlib.Path,
                        help=_operator_text("Path to the active custom HAProxy config", "Путь к активной пользовательской конфигурации HAProxy"))
    parser.add_argument("--web-domain", required=True, help=_operator_text("Configured WEB hostname", "Домен WEB из конфигурации проекта"))
    parser.add_argument("--selfmask-domain", required=True, help=_operator_text("Configured Selfmask hostname", "Домен Selfmask из конфигурации проекта"))
    parser.add_argument("--selfmask-port", default="8444", help=_operator_text("Loopback Selfmask backend port", "Порт backend Selfmask на loopback"))
    parser.add_argument("--remnawave-sni-domains", default="", help=_operator_text("Space/comma-separated Remnawave SNI hostnames", "Список SNI-доменов Remnawave через пробел или запятую"))
    parser.add_argument("--panel-domain", default="", help=_operator_text("Panel hostname", "Домен Panel"))
    parser.add_argument("--subscription-domain", default="", help=_operator_text("Subscription hostname", "Домен подписок"))
    parser.add_argument("--selfsteal-domain", default="", help=_operator_text("Node/SelfSteal hostname", "Домен Node/SelfSteal"))
    args = parser.parse_args()

    result = Readiness()
    try:
        settings = read_settings(args.settings)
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
        result.check(
            actual.lower() == expected,
            key,
            f"expected {expected!r}, found {actual!r}",
        )

    configured_selfmask = normalized_domain(
        args.selfmask_domain, "domains.env SELFMASK_DOMAIN", result
    )
    saved_selfmask = normalized_domain(
        settings.get("SELFMASK_DOMAIN", ""), "MTProxyL SELFMASK_DOMAIN", result
    )
    result.check(
        bool(configured_selfmask) and configured_selfmask == saved_selfmask,
        "Selfmask domain agreement",
        f"domains.env={configured_selfmask or '<invalid>'}; "
        f"MTProxyL={saved_selfmask or '<invalid>'}",
    )

    configured_web = normalized_domain(args.web_domain, "domains.env WEB_DOMAIN", result)
    saved_web_raw = settings.get("WEB_DOMAIN", "").strip()
    if not saved_web_raw and saved_selfmask:
        saved_web_raw = f"web.{saved_selfmask}"
    saved_web = normalized_domain(saved_web_raw, "MTProxyL effective WEB domain", result)
    result.check(
        bool(configured_web) and configured_web == saved_web,
        "WEB domain agreement",
        f"domains.env={configured_web or '<invalid>'}; "
        f"MTProxyL={saved_web or '<invalid>'}",
    )

    remnawave_raw = split_domains(args.remnawave_sni_domains)
    remnawave: set[str] = set()
    for domain in remnawave_raw:
        normalized = normalized_domain(domain, "REMNAWAVE_SNI_DOMAINS entry", result)
        if normalized:
            if normalized in remnawave:
                result.check(False, "Remnawave SNI uniqueness", f"duplicate domain {domain}")
            remnawave.add(normalized)
    result.check(
        bool(remnawave),
        "Remnawave SNI allowlist",
        "contains at least one hostname" if remnawave else "list is empty",
    )

    required_remnawave = {
        label: value.strip().lower().rstrip(".")
        for label, value in (
            ("PANEL_DOMAIN", args.panel_domain),
            ("SUBSCRIPTION_DOMAIN", args.subscription_domain),
            ("SELFSTEAL_DOMAIN (Node)", args.selfsteal_domain),
        )
        if value.strip()
    }
    for label, domain in required_remnawave.items():
        valid = bool(DOMAIN_RE.fullmatch(domain))
        result.check(valid, f"{label} syntax", domain if valid else "invalid hostname")
        if valid:
            result.check(
                domain in remnawave,
                f"{label} routed to Xray",
                f"{domain} {'is' if domain in remnawave else 'is not'} in REMNAWAVE_SNI_DOMAINS",
            )

    if configured_web:
        result.check(
            configured_web not in remnawave,
            "WEB SNI separation",
            "WEB_DOMAIN is outside REMNAWAVE_SNI_DOMAINS",
        )
    if configured_selfmask:
        result.check(
            configured_selfmask not in remnawave,
            "Selfmask SNI separation",
            "SELFMASK_DOMAIN is outside REMNAWAVE_SNI_DOMAINS",
        )
    result.check(
        bool(configured_web and configured_selfmask and configured_web != configured_selfmask),
        "WEB / Selfmask separation",
        "WEB_DOMAIN and SELFMASK_DOMAIN are distinct",
    )

    try:
        if args.config.is_symlink() or not args.config.is_file():
            raise OSError(f"not a regular non-symlink file: {args.config}")
        config_text = args.config.read_text(encoding="utf-8")
        sections = {
            (match.group(1), match.group(2))
            for line in config_text.splitlines()
            if (match := SECTION_RE.match(line))
        }
        missing = sorted(REQUIRED_SECTIONS - sections)
        missing_web_backend = not (
            ("backend", "mtproxyl_web") in sections
            or ("backend", "mtproxyl_web_backend") in sections
        )
        result.check(
            not missing and not missing_web_backend,
            "MTProxyL HAProxy config structure",
            "required WEB, Selfmask, MTProto and public frontends are present"
            if not missing and not missing_web_backend
            else "missing sections: "
            + ", ".join(f"{kind} {name}" for kind, name in missing + ([("backend", "mtproxyl_web|mtproxyl_web_backend")] if missing_web_backend else [])),
        )

        port_valid = args.selfmask_port.isdigit() and 1 <= int(args.selfmask_port) <= 65535
        result.check(
            port_valid,
            "Selfmask bind port",
            args.selfmask_port if port_valid else "must be a TCP port from 1 to 65535",
        )
        if port_valid:
            saved_selfmask_port = settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444").strip()
            result.check(
                saved_selfmask_port.isdigit() and int(saved_selfmask_port) == int(args.selfmask_port),
                "Selfmask port agreement",
                f"project SELFSTEAL_PORT={args.selfmask_port}; MTProxyL SELFMASK_NGINX_BACKEND_PORT={saved_selfmask_port or '<missing>'}",
            )
            lines = config_text.splitlines()
            selfmask_frontend = extract_section(lines, "frontend", "mtproxyl_selfmask")
            selfmask_binds = [
                line for line in selfmask_frontend if re.match(r"^\s*bind\s+", line)
            ]
            expected_selfmask_bind = re.compile(
                rf"^\s*bind\s+127\.0\.0\.1:{int(args.selfmask_port)}(?:\s|$)"
            )
            result.check(
                len(selfmask_binds) == 1
                and expected_selfmask_bind.search(selfmask_binds[0]),
                "Selfmask loopback-only bind",
                f"frontend mtproxyl_selfmask has exactly one bind on 127.0.0.1:{int(args.selfmask_port)}",
            )

            public_frontend = extract_section(lines, "frontend", "mtproxyl_public")
            web_sni_route = any(
                "use_backend mtproxyl_web_tls" in line
                and "req.ssl_sni" in line
                and configured_web
                and configured_web in line.lower()
                for line in public_frontend
            )
            result.check(
                web_sni_route,
                "Public WEB SNI route",
                f"mtproxyl_public routes {configured_web or '<invalid>'} to mtproxyl_web_tls",
            )
            result.check(
                any(re.match(r"^\s*default_backend\s+mtproxyl_mtproto\b", line)
                    for line in public_frontend),
                "Public MTProto fallback",
                "unknown/non-WEB SNI falls through to mtproxyl_mtproto",
            )

            web_frontend = extract_section(lines, "frontend", "mtproxyl_web")
            web_binds = [
                line for line in web_frontend if re.match(r"^\s*bind\s+", line)
            ]
            web_bind = (
                len(web_binds) == 1
                and re.search(r"\bbind\s+127\.0\.0\.1:\d+\s+accept-proxy\b", web_binds[0])
            )
            result.check(
                bool(web_bind),
                "WEB TLS PROXY receiver",
                "shared WEB TLS frontend has one loopback bind and accepts PROXY protocol",
            )

            web_tls_backend = extract_section(lines, "backend", "mtproxyl_web_tls")
            web_tls_servers = [
                line for line in web_tls_backend if re.match(r"^\s*server\s+web_tls\b", line)
            ]
            web_tls_send_proxy = (
                len(web_tls_servers) == 1
                and re.search(r"\bsend-proxy(?:-v2)?(?:\s|$)", web_tls_servers[0])
            )
            result.check(
                web_tls_send_proxy,
                "WEB TLS PROXY sender",
                "public SNI frontend sends PROXY protocol to WEB TLS frontend",
            )
    except (OSError, UnicodeError) as exc:
        result.check(False, "MTProxyL HAProxy config", str(exc))

    return result.finish()


if __name__ == "__main__":
    sys.exit(main())
