#!/usr/bin/env python3
"""Build a temporary SNI passthrough frontend for the current MTProxyL-only layout.

The generated bootstrap listener is separate from the existing public MTProto
listener. It sends configured Remnawave SNI names to the loopback Xray inbound
and forwards all other TCP payloads unchanged to the existing Telemt listener.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


def _operator_error(message: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return message
    exact = {
        "REMNAWAVE_SNI_DOMAINS must contain at least one hostname": "REMNAWAVE_SNI_DOMAINS должен содержать хотя бы одно доменное имя",
        "managed SNI bootstrap block is not present": "управляемый блок SNI bootstrap отсутствует",
        "managed SNI bootstrap markers are incomplete or duplicated": "маркеры управляемого блока SNI отсутствуют, неполны или продублированы",
        "MTProxyL / HAProxy ports must be decimal integers": "порты MTProxyL и HAProxy должны быть целыми десятичными числами",
        "bootstrap port must be distinct from public 80/443, Telemt, Xray and Selfmask ports": "bootstrap-порт должен отличаться от публичных 80/443, портов Telemt, Xray и Selfmask",
        "MTProxyL PROXY_PROTOCOL is enabled; a separate Telemt PROXY-protocol plan is required": "в MTProxyL включён PROXY_PROTOCOL; для Telemt требуется отдельный план работы с PROXY protocol",
        "Selfmask domain must not also be routed to Xray": "домен Selfmask не должен маршрутизироваться в Xray",
        "configured WEB domain must not also be routed to Xray": "домен WEB из конфигурации не должен маршрутизироваться в Xray",
        "Xray PROXY protocol is not confirmed. Set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 and XRAY_SEND_PROXY=1 only after verifying acceptProxyProtocol=true on the dedicated 127.0.0.1 Xray inbound.": "использование PROXY protocol в Xray не подтверждено. Устанавливай XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 и XRAY_SEND_PROXY=1 только после проверки acceptProxyProtocol=true на выделенном inbound Xray 127.0.0.1",
    }
    direct = exact.get(message)
    if direct:
        return direct
    if message.startswith("settings are not a regular non-symlink file:"):
        return "settings MTProxyL должен быть обычным файлом без symlink: " + message.split(":", 1)[1].strip()
    if message.startswith("invalid Remnawave SNI hostname:"):
        return "некорректный домен SNI Remnawave: " + message.split(":", 1)[1].strip()
    if message.startswith("duplicate Remnawave SNI hostname:"):
        return "домен SNI Remnawave указан повторно: " + message.split(":", 1)[1].strip()
    if message.startswith("MTProxyL "):
        key, rest = message[len("MTProxyL "):].split(" ", 1)
        if " must be " in rest and "; found " in rest:
            expected, actual = rest.split("; found ", 1)
            return f"параметр MTProxyL {key} {expected.replace('must be', 'должен быть').replace(' for bootstrap-only mode', ' для режима только bootstrap')}; обнаружено {actual}"
    if message.startswith("PROXY_PORT is outside "):
        return "PROXY_PORT " + message[len("PROXY_PORT is outside "):]
    if message.startswith("Selfmask backend port is outside "):
        return "порт backend Selfmask " + message[len("Selfmask backend port is outside "):]
    if message.startswith("bootstrap port is outside "):
        return "bootstrap-порт " + message[len("bootstrap port is outside "):]
    if message.startswith("Xray loopback port is outside "):
        return "порт loopback Xray " + message[len("Xray loopback port is outside "):]
    if message.startswith("Telemt backend port "):
        return message.replace("Telemt backend port ", "порт backend Telemt ").replace(" does not match MTProxyL PROXY_PORT ", " не совпадает с MTProxyL PROXY_PORT ")
    if message.startswith("MTProxyL PROXY_BIND_IP must be "):
        return message.replace("MTProxyL PROXY_BIND_IP must be ", "MTProxyL PROXY_BIND_IP должен быть ").replace(" so the loopback HAProxy backend can reach Telemt", ", чтобы loopback backend HAProxy мог подключиться к Telemt")
    if message.startswith(("PANEL_DOMAIN ", "SUBSCRIPTION_DOMAIN ", "SELFSTEAL_DOMAIN ")) and " is missing from REMNAWAVE_SNI_DOMAINS" in message:
        key, value = message.split(" ", 1)
        value = value.split(" is missing from", 1)[0]
        return f"домен {key} {value} отсутствует в REMNAWAVE_SNI_DOMAINS"
    if message.startswith("active HAProxy config is not a regular non-symlink file:"):
        return "активная конфигурация HAProxy должна быть обычным файлом без symlink: " + message.split(":", 1)[1].strip()
    if message.startswith("current MTProxyL Selfmask config is missing required sections:"):
        return "в текущей конфигурации Selfmask MTProxyL отсутствуют обязательные секции: " + message.split(":", 1)[1].strip()
    if message.startswith("Selfmask must keep exactly one loopback bind on "):
        return "Selfmask должен иметь ровно одну привязку loopback на " + message[len("Selfmask must keep exactly one loopback bind on "):]
    if message.startswith("bootstrap port ") and " is already used by another bind in the active config" in message:
        return message.replace("bootstrap port ", "bootstrap-порт ").replace(" is already used by another bind in the active config", " уже используется другой привязкой в активной конфигурации")
    if message.startswith("unmanaged HAProxy section already exists:"):
        return "неуправляемая секция HAProxy уже существует: " + message.split(":", 1)[1].strip()
    if message.startswith("required unless --remove-bootstrap is used:"):
        return "обязательные параметры, если не используется --remove-bootstrap: " + message.split(":", 1)[1].strip()
    return "ошибка подготовки SNI bootstrap: " + message


BEGIN = "# BEGIN SERVER-DEPLOYMENT SNI BOOTSTRAP"
END = "# END SERVER-DEPLOYMENT SNI BOOTSTRAP"
DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)
SETTING_RE = re.compile(r"""^([A-Z][A-Z0-9_]*)=(?:'([^']*)'|"([^"]*)")\s*$""")
SECTION_RE = re.compile(r"^\s*(global|defaults|frontend|backend|listen)\b")


def read_settings(path: pathlib.Path) -> dict[str, str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"settings are not a regular non-symlink file: {path}")
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        match = SETTING_RE.fullmatch(raw.strip())
        if match:
            values[match.group(1)] = next(
                value for value in match.groups()[1:] if value is not None
            )
    return values


def parse_domains(raw: str) -> list[str]:
    domains = [item for item in re.split(r"[\s,]+", raw.strip()) if item]
    if not domains:
        raise ValueError("REMNAWAVE_SNI_DOMAINS must contain at least one hostname")
    result: list[str] = []
    seen: set[str] = set()
    for domain in domains:
        if not DOMAIN_RE.fullmatch(domain):
            raise ValueError(f"invalid Remnawave SNI hostname: {domain!r}")
        key = domain.lower()
        if key in seen:
            raise ValueError(f"duplicate Remnawave SNI hostname: {domain!r}")
        seen.add(key)
        result.append(key)
    return result


def sections(lines: list[str]) -> dict[tuple[str, str], list[str]]:
    result: dict[tuple[str, str], list[str]] = {}
    current: tuple[str, str] | None = None
    for line in lines:
        match = SECTION_RE.match(line)
        if match:
            parts = line.strip().split()
            current = (parts[0], parts[1]) if len(parts) > 1 else (parts[0], "")
            result.setdefault(current, []).append(line)
        elif current is not None:
            result[current].append(line)
    return result


def remove_managed_block(text: str, *, required: bool = False) -> str:
    starts = [m.start() for m in re.finditer(re.escape(BEGIN), text)]
    ends = [m.start() for m in re.finditer(re.escape(END), text)]
    if not starts and not ends:
        if required:
            raise ValueError("managed SNI bootstrap block is not present")
        return text
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise ValueError("managed SNI bootstrap markers are incomplete or duplicated")
    end_match = re.search(r"\r?\n", text[ends[0]:])
    end = ends[0] + (end_match.end() if end_match else len(text[ends[0]:]))
    return text[:starts[0]] + text[end:]


def bind_uses_port(line: str, port: int) -> bool:
    if not re.match(r"^\s*bind\s+", line):
        return False
    return bool(re.search(rf":{port}(?:\s|$)", line))


def patch(args: argparse.Namespace) -> None:
    settings = read_settings(args.settings)
    expected = {
        "FRONT_SERVER": "haproxy",
        "NGINX_CUSTOM_ENABLED": "true",
        "SELFMASK_ENABLED": "true",
        "WEB_ENABLED": "false",
    }
    for key, wanted in expected.items():
        actual = settings.get(key, "").lower()
        if actual != wanted:
            raise ValueError(
                f"MTProxyL {key} must be {wanted!r} for bootstrap-only mode; "
                f"found {actual or '<missing>'!r}"
            )

    try:
        proxy_port = int(settings.get("PROXY_PORT", ""))
        selfmask_port = int(settings.get("SELFMASK_NGINX_BACKEND_PORT", "8444"))
        listener_port = int(args.port)
        xray_port = int(args.xray_port)
    except ValueError as exc:
        raise ValueError("MTProxyL / HAProxy ports must be decimal integers") from exc

    for name, value in (
        ("PROXY_PORT", proxy_port),
        ("Selfmask backend port", selfmask_port),
        ("bootstrap port", listener_port),
        ("Xray loopback port", xray_port),
    ):
        if not 1 <= value <= 65535:
            raise ValueError(f"{name} is outside the valid TCP port range")

    if proxy_port != int(args.telemt_port):
        raise ValueError(
            f"Telemt backend port {args.telemt_port} does not match MTProxyL PROXY_PORT {proxy_port}"
        )
    if listener_port in {80, 443, proxy_port, xray_port, selfmask_port}:
        raise ValueError(
            "bootstrap port must be distinct from public 80/443, Telemt, Xray and Selfmask ports"
        )
    if settings.get("PROXY_PROTOCOL", "false").lower() == "true":
        raise ValueError(
            "MTProxyL PROXY_PROTOCOL is enabled; a separate Telemt PROXY-protocol plan is required"
        )
    proxy_bind_ip = settings.get("PROXY_BIND_IP", "").strip()
    if proxy_bind_ip not in {"", "0.0.0.0", "127.0.0.1"}:
        raise ValueError(
            "MTProxyL PROXY_BIND_IP must be empty, 0.0.0.0 or 127.0.0.1 "
            "so the loopback HAProxy backend can reach Telemt"
        )

    domains = parse_domains(args.domains)
    selfmask_domain = settings.get("SELFMASK_DOMAIN", "").strip().lower().rstrip(".")
    web_domain = settings.get("WEB_DOMAIN", "").strip().lower().rstrip(".")
    if selfmask_domain and selfmask_domain in domains:
        raise ValueError("Selfmask domain must not also be routed to Xray")
    if web_domain and web_domain in domains:
        raise ValueError("configured WEB domain must not also be routed to Xray")
    for key in ("PANEL_DOMAIN", "SUBSCRIPTION_DOMAIN", "SELFSTEAL_DOMAIN"):
        value = args.__dict__.get(key.lower(), "").strip().lower().rstrip(".")
        if value and value not in domains:
            raise ValueError(f"{key} {value!r} is missing from REMNAWAVE_SNI_DOMAINS")

    if args.xray_send_proxy != "1":
        raise ValueError(
            "Xray PROXY protocol is not confirmed. Set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 "
            "and XRAY_SEND_PROXY=1 only after verifying acceptProxyProtocol=true on the "
            "dedicated 127.0.0.1 Xray inbound."
        )

    source = args.source
    target = args.target
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"active HAProxy config is not a regular non-symlink file: {source}")
    text = source.read_text(encoding="utf-8")
    text = remove_managed_block(text)
    lines = text.splitlines()
    found = sections(lines)

    required = {
        ("frontend", "mtproxyl_http"),
        ("frontend", "mtproxyl_selfmask"),
        ("backend", "mtproxyl_site"),
        ("backend", "mtproxyl_static"),
    }
    missing = sorted(required - found.keys())
    if missing:
        labels = ", ".join(f"{kind} {name}" for kind, name in missing)
        raise ValueError(f"current MTProxyL Selfmask config is missing required sections: {labels}")

    selfmask_section = found[("frontend", "mtproxyl_selfmask")]
    selfmask_binds = [
        line for line in selfmask_section if re.match(r"^\s*bind\s+", line)
    ]
    if (
        len(selfmask_binds) != 1
        or not re.search(rf"\b127\.0\.0\.1:{selfmask_port}(?:\s|$)", selfmask_binds[0])
    ):
        raise ValueError(
            f"Selfmask must keep exactly one loopback bind on 127.0.0.1:{selfmask_port}"
        )

    for line in lines:
        if bind_uses_port(line, listener_port):
            raise ValueError(
                f"bootstrap port {listener_port} is already used by another bind in the active config"
            )
    for name in ("sd_bootstrap_sni", "sd_bootstrap_xray", "sd_bootstrap_telemt"):
        kind = "frontend" if name == "sd_bootstrap_sni" else "backend"
        if (kind, name) in found:
            raise ValueError(f"unmanaged HAProxy section already exists: {kind} {name}")

    newline = "\r\n" if "\r\n" in source.read_text(encoding="utf-8") else "\n"
    block = [
        BEGIN,
        "frontend sd_bootstrap_sni",
        f"    bind *:{listener_port}",
        "    mode tcp",
        "    tcp-request inspect-delay 5s",
        "    tcp-request content accept if { req.ssl_hello_type 1 }",
        f"    acl sd_remnawave_sni req.ssl_sni -i {' '.join(domains)}",
        "    use_backend sd_bootstrap_xray if sd_remnawave_sni",
        "    default_backend sd_bootstrap_telemt",
        "",
        "backend sd_bootstrap_xray",
        "    mode tcp",
        f"    server xray {args.xray_host}:{xray_port} send-proxy",
        "",
        "backend sd_bootstrap_telemt",
        "    mode tcp",
        f"    server telemt {args.telemt_host}:{proxy_port}",
        END,
        "",
    ]
    suffix = "" if not text or text.endswith(("\n", "\r")) else newline
    result = text + suffix + newline.join(block)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result, encoding="utf-8")


def remove_patch(source: pathlib.Path, target: pathlib.Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"active HAProxy config is not a regular non-symlink file: {source}")
    text = source.read_text(encoding="utf-8")
    result = remove_managed_block(text, required=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Prepare or remove the temporary SNI bootstrap block in a custom HAProxy config.",
        "Подготовить или удалить временный блок SNI bootstrap в пользовательской конфигурации HAProxy."
    ))
    parser.add_argument("source", type=pathlib.Path, help=_operator_text("Active HAProxy config (read-only input)", "Активная конфигурация HAProxy (только чтение)"))
    parser.add_argument("target", type=pathlib.Path, help=_operator_text("Candidate config output path", "Путь для сохранения кандидатной конфигурации"))
    parser.add_argument("--remove-bootstrap", action="store_true", help=_operator_text("Remove the managed bootstrap block", "Удалить управляемый блок bootstrap"))
    parser.add_argument("--settings", type=pathlib.Path, help=_operator_text("MTProxyL settings.conf path", "Путь к settings.conf MTProxyL"))
    parser.add_argument("--port", help=_operator_text("Temporary SNI bootstrap listener port", "Порт временного SNI bootstrap listener"))
    parser.add_argument("--xray-host", default="127.0.0.1", help=_operator_text("Loopback Xray host", "Адрес loopback Xray"))
    parser.add_argument("--xray-port", default="1443", help=_operator_text("Dedicated loopback Xray inbound port", "Порт выделенного loopback inbound Xray"))
    parser.add_argument("--telemt-host", default="127.0.0.1", help=_operator_text("Telemt backend host", "Адрес backend Telemt"))
    parser.add_argument("--telemt-port", help=_operator_text("Telemt PROXY_PORT backend port", "Порт backend PROXY_PORT Telemt"))
    parser.add_argument("--domains", help=_operator_text("Remnawave SNI hostnames", "SNI-домены Remnawave"))
    parser.add_argument("--xray-send-proxy", choices=("0", "1"), default="0",
                        help=_operator_text("Send PROXY protocol to the dedicated Xray inbound", "Передавать PROXY protocol в выделенный inbound Xray"))
    for key in ("panel-domain", "subscription-domain", "selfsteal-domain"):
        parser.add_argument(f"--{key}", default="", help=_operator_text(f"Expected {key.removeprefix('--')} in Remnawave SNI set", f"Ожидаемое значение {key.removeprefix('--')} в списке SNI Remnawave"))
    args = parser.parse_args()
    try:
        if args.remove_bootstrap:
            remove_patch(args.source, args.target)
        else:
            missing = [name for name in ("settings", "port", "telemt_port", "domains") if getattr(args, name) is None]
            if missing:
                parser.error(_operator_error("required unless --remove-bootstrap is used: " + ", ".join("--" + name.replace("_", "-") for name in missing)))
            patch(args)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {_operator_error(str(exc))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
