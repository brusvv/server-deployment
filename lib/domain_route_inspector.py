#!/usr/bin/env python3
"""Read-only Domain Route Inspector using RemnaNode's local Xray Route Test.

The tool submits a caller-supplied RoutingContext to Xray RoutingService.TestRoute
inside the existing remnanode container. It does not open a destination connection,
publish routing statistics, or modify Panel, Node, Xray, or firewall configuration.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import base64
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from routing.inspector_catalog import (  # noqa: E402
    InspectorCatalogError,
    load_panel_catalog,
    load_profile_config_snapshot,
)


DEFAULT_CONFIG_CANDIDATES = (
    Path("/opt/remnanode/config.json"),
    Path("/opt/remnawave/xray/config.json"),
    Path("/usr/local/etc/xray/config.json"),
    Path("/etc/xray/config.json"),
)
DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


class InspectorError(ValueError):
    """Invalid query or unsafe local configuration state."""


def _operator_text(english: str, russian: str) -> str:
    """Localize CLI text while preserving product, protocol and API identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


_REPORT_TEXT_RU = {
    "InboundTag was not supplied; rules constrained to a particular inbound may produce a different result.": "InboundTag не задан; правила, ограниченные конкретным inbound, могут дать другой результат.",
    "No TargetIPs were supplied. TestRoute does not resolve DNS; IP/CIDR/GeoIP-based rules are not represented.": "TargetIPs не заданы. TestRoute не выполняет DNS-разрешение; правила по IP, CIDR и GeoIP в этой проверке не учитываются.",
    "User was not supplied; rules constrained to an inbound user may produce a different result.": "Пользователь не задан; правила, ограниченные пользователем inbound, могут дать другой результат.",
    "Protocol was not supplied; protocol-based rules may produce a different result.": "Протокол не задан; правила, зависящие от протокола, могут дать другой результат.",
    "Source IP was not supplied; source-address rules may produce a different result.": "IP источника не задан; правила по адресу источника могут дать другой результат.",
    "No attributes were supplied; attrs-based sniffing rules may produce a different result.": "Атрибуты не заданы; правила, зависящие от attrs и sniffing, могут дать другой результат.",
    "A live Core Route Test has not completed.": "Проверка маршрута через работающее ядро ещё не завершена.",
    "Selected outbound returned by the running Xray RoutingService.TestRoute for the supplied RoutingContext. This is a route decision, not a connectivity test.": "Работающий Xray RoutingService.TestRoute вернул outbound для переданного RoutingContext. Это решение маршрутизации, а не проверка доступности соединения.",
    "Xray TestRoute does not expose the matched ruleTag; matchedRuleTag is intentionally null.": "Xray TestRoute не возвращает matched ruleTag; поэтому matchedRuleTag намеренно остаётся null.",
    "The RPC does not open a connection, test outbound reachability, or verify a cascade's next hop.": "RPC не открывает соединение, не проверяет доступность outbound и не подтверждает следующий узел каскада.",
    "RoutingService.TestRoute confirms that no explicit rule matched but does not return the default outbound tag.": "RoutingService.TestRoute подтвердил, что явное правило не совпало, но не вернул тег outbound по умолчанию.",
    "The first outbound candidate comes from the selected Remnawave Config Profile snapshot; it is not confirmed as the active runtime outbound order.": "Первый outbound-кандидат взят из снимка выбранного Config Profile Remnawave; его порядок не подтверждён в работающем ядре.",
    "The first outbound candidate comes from the local config snapshot only; it is not confirmed as the active runtime outbound order.": "Первый outbound-кандидат взят только из локального снимка конфигурации; его порядок не подтверждён в работающем ядре.",
    "No explicit Xray routing rule matched (common.ErrNoClue). Normal Xray dispatch uses the default (first configured) outbound. TestRoute does not return that fallback outbound's tag.": "Явное правило маршрутизации Xray не совпало (common.ErrNoClue). При обычной обработке Xray использует outbound по умолчанию — первый в конфигурации. TestRoute не возвращает его тег.",
    "No explicit routing rule matched. Xray's normal dispatcher uses the default (first configured) outbound. Its tag is not exposed by TestRoute.": "Явное правило маршрутизации не совпало. Обычно Xray использует outbound по умолчанию — первый в конфигурации. TestRoute не возвращает его тег.",
    "System DNS A/AAAA answers are included as TargetIPs when available. The Core may use a different DNS resolver; pass --target-ip to override them.": "Ответы A/AAAA системного DNS передаются в TargetIPs, если они доступны. Core может использовать другой DNS-резолвер; для переопределения передай --target-ip.",
    "System resolver A/AAAA answers are passed to TestRoute as TargetIPs.": "Ответы A/AAAA системного DNS-резолвера передаются в TestRoute как TargetIPs.",
    "System resolver does not expose DNS TTL. These A/AAAA answers are passed to TestRoute as TargetIPs; the Core may use a different DNS resolver or resolve a different address during real traffic.": "Системный DNS-резолвер не предоставляет TTL. Ответы A/AAAA передаются в TestRoute как TargetIPs; Core может использовать другой DNS-резолвер или получить другой адрес при реальном трафике.",
    "No running remnanode container was discovered; Core Route Test is unavailable.": "Работающий контейнер remnanode не найден; проверка маршрута через Core недоступна.",
    "Core Route Test response has no routing result": "Ответ Core Route Test не содержит результата маршрутизации.",
}


def _report_text(value: Any) -> str:
    """Translate known operator explanations while preserving raw upstream errors."""
    text = str(value or "")
    if not os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru"):
        return text
    direct = _REPORT_TEXT_RU.get(text)
    if direct is not None:
        return direct
    snapshot_prefix = "Read-only config snapshot parsed from "
    if text.startswith(snapshot_prefix):
        return "Снимок конфигурации, доступный только для чтения, разобран: " + text[len(snapshot_prefix):]
    route_prefix = "RoutingService.TestRoute selected outbound "
    if text.startswith(route_prefix) and text.endswith("; PublishResult=false."):
        outbound = text[len(route_prefix):-len("; PublishResult=false.")]
        return f"RoutingService.TestRoute выбрал outbound {outbound}; PublishResult=false."
    if text.startswith("No persisted config file was found."):
        return ("Сохранённый файл конфигурации не найден. Текущая RemnaNode может динамически формировать "
                "эффективную конфигурацию Xray через API; фактическое решение будет проверено через RoutingService.TestRoute.")
    if text.startswith("No known local Xray config path found."):
        return "Известный локальный путь конфигурации Xray не найден. Задай SD_XRAY_CONFIG или передай --config."
    if text.startswith("Core Route Test returned"):
        return "Ответ Core Route Test: " + text
    if "gRPC code:" in text or text.startswith("common:"):
        return "Ответ Core: " + text
    return text


def normalize_target(raw: str) -> tuple[str, str]:
    value = raw.strip()
    if not value:
        raise InspectorError(_operator_text("Destination is empty.", "Не указано целевое имя или IP-адрес."))
    if any(ch in value for ch in "/\\?#@") or "://" in value:
        raise InspectorError(
            _operator_text("Enter a hostname or IP only, without scheme, path, query or credentials.", "Укажи только домен или IP без схемы, пути, query-параметров и учётных данных.")
        )
    try:
        addr = ipaddress.ip_address(value.strip("[]"))
        return str(addr), "ip"
    except ValueError:
        pass
    if ":" in value:
        raise InspectorError(_operator_text("Colon is valid only inside an IPv6 address.", "Двоеточие допустимо только внутри IPv6-адреса."))
    value = value.rstrip(".").lower()
    try:
        value = value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise InspectorError(_operator_text("Invalid IDNA hostname.", "Некорректное доменное имя IDNA.")) from exc
    if not DOMAIN_RE.fullmatch(value):
        raise InspectorError(_operator_text("Invalid hostname syntax.", "Некорректный формат доменного имени."))
    return value, "domain"


def _safe_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise InspectorError(_operator_text(f"Refusing non-regular or symlinked config: {path}", f"Отказ: конфигурация не является обычным файлом или представляет собой symlink: {path}"))
    if path.stat().st_mode & 0o077:
        raise InspectorError(_operator_text(f"Unsafe permissions on {path}; expected 0600 or stricter.", f"Небезопасные права доступа к {path}; требуется 0600 или строже."))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InspectorError(_operator_text(f"Cannot parse Xray config {path}: {exc}", f"Не удалось разобрать конфигурацию Xray {path}: {exc}")) from None
    if not isinstance(data, dict):
        raise InspectorError(_operator_text(f"Xray config root must be an object: {path}", f"Корневой объект конфигурации Xray должен быть объектом JSON: {path}"))
    return data


def _docker_container() -> str | None:
    configured = os.environ.get("SD_XRAY_CONTAINER", "remnanode").strip()
    if not configured:
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", configured):
        raise InspectorError(_operator_text("Unsafe SD_XRAY_CONTAINER name.", "Недопустимое значение SD_XRAY_CONTAINER."))
    docker = shutil.which("docker")
    if not docker:
        return None
    try:
        proc = subprocess.run(
            [docker, "inspect", "--format", "{{.State.Running}}", configured],
            capture_output=True, text=True, timeout=4, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return configured if proc.returncode == 0 and proc.stdout.strip() == "true" else None


def _docker_exec(container: str, *argv: str, timeout: int = 5) -> subprocess.CompletedProcess:
    docker = shutil.which("docker")
    if not docker:
        raise InspectorError(_operator_text("Docker CLI is required to inspect the remnanode container.", "Для проверки контейнера remnanode требуется Docker CLI."))
    try:
        return subprocess.run(
            [docker, "exec", container, *argv],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InspectorError(_operator_text(f"Could not inspect remnanode container: {exc}", f"Не удалось проверить контейнер remnanode: {exc}")) from None


def discover_config(explicit: str | None) -> tuple[Path | None, str | None]:
    if explicit:
        return Path(explicit), None
    env = os.environ.get("SD_XRAY_CONFIG")
    candidates = ([Path(env)] if env else []) + list(DEFAULT_CONFIG_CANDIDATES)
    for candidate in candidates:
        if candidate.exists() and not candidate.is_symlink():
            return candidate, None

    # server-manager-1 runs Xray inside remnanode with host networking.
    # Inspect the canonical container without changing its state. We only
    # read a config after proving it is a regular, non-symlink file.
    container = _docker_container()
    if container:
        for candidate in (
            "/etc/xray/config.json",
            "/usr/local/etc/xray/config.json",
            "/app/config.json",
            "/opt/remnanode/config.json",
        ):
            check = _docker_exec(
                container, "sh", "-c",
                'test -f "$1" && test ! -L "$1" && stat -c "%a" "$1"',
                "sh", candidate,
            )
            if check.returncode != 0:
                continue
            mode = check.stdout.strip().splitlines()[-1] if check.stdout.strip() else ""
            try:
                permissions = int(mode, 8)
            except ValueError:
                continue
            if permissions & 0o077:
                raise InspectorError(
                    f"Unsafe permissions on {container}:{candidate}; expected 0600 or stricter"
                )
            return Path(candidate), container
    # Current RemnaNode builds its live Xray API config dynamically; it is
    # not necessarily persisted to one of the legacy JSON paths above.
    # Preserve the container handle so RoutingService.TestRoute can still run.
    return None, container


def read_config(path: Path, container: str | None) -> dict[str, Any]:
    if container:
        proc = _docker_exec(container, "cat", str(path), timeout=5)
        if proc.returncode != 0:
            raise InspectorError(_operator_text(f"Cannot read Xray config from {container}:{path}", f"Не удалось прочитать конфигурацию Xray из {container}:{path}"))
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise InspectorError(_operator_text(f"Cannot parse Xray config in {container}:{path}: {exc}", f"Не удалось разобрать конфигурацию Xray в {container}:{path}: {exc}")) from None
        if not isinstance(data, dict):
            raise InspectorError(_operator_text("Xray config root must be an object.", "Корневой объект конфигурации Xray должен быть JSON-объектом."))
        return data
    return _safe_json(path)


def runtime_xray(container: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "binary": None, "version": None, "process": False, "container": container,
    }
    if container:
        for binary in (
            "rw-core", "/usr/local/bin/rw-core",
            "xray", "/usr/local/bin/xray", "/usr/bin/xray",
        ):
            proc = _docker_exec(container, binary, "version", timeout=4)
            if proc.returncode == 0:
                lines = (proc.stdout or proc.stderr).strip().splitlines()
                result["binary"] = binary
                result["version"] = lines[0][:200] if lines else None
                break
        process = _docker_exec(
            container, "sh", "-c",
            "pgrep -x xray >/dev/null 2>&1 || pgrep -x rw-core >/dev/null 2>&1 || pgrep -f '[x]ray run' >/dev/null 2>&1",
            timeout=3,
        )
        result["process"] = process.returncode == 0
        return result

    binary = shutil.which("rw-core") or shutil.which("xray")
    if binary:
        result["binary"] = binary
        try:
            proc = subprocess.run(
                [binary, "version"], capture_output=True, text=True,
                timeout=3, check=False,
            )
            version = (proc.stdout or proc.stderr).strip().splitlines()
            result["version"] = version[0][:200] if version else None
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        proc = subprocess.run(
            ["sh", "-c", "pgrep -x xray >/dev/null 2>&1 || pgrep -x rw-core >/dev/null 2>&1"], capture_output=True, text=True,
            timeout=2, check=False,
        )
        result["process"] = proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pass
    return result


def _str_list(items: Any, key: str) -> list[str]:
    if not isinstance(items, list):
        return []
    return [
        str(item.get(key))
        for item in items
        if isinstance(item, dict) and item.get(key)
    ]


def inventory(config: dict[str, Any]) -> dict[str, Any]:
    routing = config.get("routing")
    routing = routing if isinstance(routing, dict) else {}
    rules = routing.get("rules")
    rule_summary: list[dict[str, Any]] = []
    if isinstance(rules, list):
        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                rule_summary.append({
                    "index": index,
                    "state": "INVALID",
                    "note": "Rule is not an object",
                })
                continue
            rule_summary.append({
                "index": index,
                "type": rule.get("type"),
                "outboundTag": rule.get("outboundTag"),
                "balancerTag": rule.get("balancerTag"),
                "domains": rule.get("domain", []),
                "ips": rule.get("ip", []),
                "network": rule.get("network"),
                "inboundTag": rule.get("inboundTag", []),
                "protocol": rule.get("protocol", []),
                "port": rule.get("port"),
                "source": rule.get("source", []),
                "sourcePort": rule.get("sourcePort"),
                "user": rule.get("user", []),
                "attrs": rule.get("attrs", {}),
                "remarks": rule.get("remarks") or rule.get("comment"),
            })
    outbounds = config.get("outbounds", [])
    balancers = routing.get("balancers", [])
    inbounds = config.get("inbounds", [])
    return {
        "domainStrategy": routing.get("domainStrategy", "AsIs"),
        "ruleCount": len(rules) if isinstance(rules, list) else 0,
        "rules": rule_summary,
        "inbounds": _str_list(inbounds, "tag"),
        "outbounds": [
            {"tag": item.get("tag"), "protocol": item.get("protocol")}
            for item in outbounds if isinstance(item, dict)
        ] if isinstance(outbounds, list) else [],
        "balancers": [
            {
                "tag": item.get("tag"),
                "selector": item.get("selector"),
                "strategy": item.get("strategy"),
                "fallbackTag": item.get("fallbackTag"),
            }
            for item in balancers if isinstance(item, dict)
        ] if isinstance(balancers, list) else [],
        "hasRoutingScript": bool(routing.get("script")),
        "hasSniffingDependentRouting": any(
            isinstance(item, dict) and bool(item.get("sniffing"))
            for item in inbounds if isinstance(inbounds, list)
        ),
    }


def resolve_dns(host: str) -> dict[str, Any]:
    started = time.time()
    try:
        infos = socket.getaddrinfo(
            host, None, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        return {"status": "FAILED", "error": str(exc), "A": [], "AAAA": []}
    addresses = sorted({item[4][0] for item in infos})
    v4, v6 = [], []
    for address in addresses:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
        (v4 if parsed.version == 4 else v6).append(address)
    return {
        "status": "RESOLVED",
        "resolverContext": "system resolver on this server (not asserted to equal Xray DNS)",
        "A": v4,
        "AAAA": v6,
        "observedAt": int(started),
        "ttl": None,
        "note": (
            "System resolver does not expose DNS TTL. These A/AAAA answers are "
            "passed to TestRoute as TargetIPs; the Core may use a different DNS "
            "resolver or resolve a different address during real traffic."
        ),
    }



# RemnaNode 2.8+ exposes the Xray gRPC API through a dynamically named
# abstract Unix socket. Run the SDK call inside the existing container.
NODE_ROUTE_TEST_SCRIPT = r"""
const fs = require('node:fs');
const { createRequire } = require('node:module');

(async () => {
  let api;
  try {
    const input = JSON.parse(fs.readFileSync(0, 'utf8'));
    const appRequire = createRequire(input.nodeEntry || '/opt/app/dist/main.js');
    const { experimental } = appRequire('@grpc/grpc-js');
    const { ChannelCredentials } = appRequire('nice-grpc');
    const { XtlsApi } = appRequire('@remnawave/xtls-sdk');

    class AbstractUdsResolver {
      constructor(target, listener) {
        this.endpoints = experimental.statusOrFromValue([
          { addresses: [{ path: '\0' + target.path }] },
        ]);
        this.hasReturned = false;
        this.listener = listener;
      }
      updateResolution() {
        if (!this.hasReturned) {
          this.hasReturned = true;
          process.nextTick(() => this.listener(this.endpoints, {}, null, ''));
        }
      }
      destroy() {
        this.hasReturned = false;
      }
      static getDefaultAuthority() {
        return 'localhost';
      }
    }

    experimental.registerResolver('unix-abstract', AbstractUdsResolver);

    const socketPath = fs.readFileSync(
      '/run/s6/container_environment/XTLS_API_SOCKET_PATH', 'utf8'
    ).trim();
    if (!socketPath) throw new Error('XTLS_API_SOCKET_PATH is empty');

    api = new XtlsApi({
      connectionUrl: 'unix-abstract:///' + socketPath,
      credentials: ChannelCredentials.createInsecure(),
      options: { 'grpc.max_receive_message_length': 100000000 },
    });

    if (!api.router || !api.router.rawClient ||
        typeof api.router.rawClient.testRoute !== 'function') {
      throw new Error('RoutingService.TestRoute is unavailable in the bundled XTLS SDK');
    }

    const context = {
      InboundTag: input.InboundTag || '',
      Network: input.Network,
      SourceIPs: (input.SourceIPs || []).map((value) => Buffer.from(value, 'base64')),
      TargetIPs: (input.TargetIPs || []).map((value) => Buffer.from(value, 'base64')),
      SourcePort: input.SourcePort || 0,
      TargetPort: input.TargetPort,
      TargetDomain: input.TargetDomain || '',
      Protocol: input.Protocol || '',
      User: input.User || '',
      Attributes: input.Attributes || {},
      OutboundGroupTags: [],
      OutboundTag: '',
      LocalIPs: [],
      LocalPort: 0,
      VlessRoute: 0,
    };

    const route = await api.router.rawClient.testRoute(
      {
        RoutingContext: context,
        FieldSelectors: [],
        PublishResult: false,
      },
      { deadline: Date.now() + 7000 },
    );

    process.stdout.write(JSON.stringify({
      ok: true,
      result: {
        outboundTag: route.OutboundTag || null,
        outboundGroupTags: route.OutboundGroupTags || [],
        targetDomain: route.TargetDomain || '',
        targetPort: route.TargetPort || 0,
        network: route.Network || 0,
      },
    }) + '\n');
  } catch (error) {
    process.stdout.write(JSON.stringify({
      ok: false,
      error: {
        message: error && error.message ? error.message : String(error),
        code: error && error.code !== undefined ? error.code : null,
        details: error && error.details ? error.details : null,
        rpcResponded: Boolean(error && error.code !== undefined),
      },
    }) + '\n');
  } finally {
    if (api && api.channel && typeof api.channel.close === 'function') {
      api.channel.close();
    }
  }
})().catch((error) => {
  process.stdout.write(JSON.stringify({
    ok: false,
    error: { message: error && error.message ? error.message : String(error) },
  }) + '\n');
});
"""


def _ip_to_base64(value: str, field: str) -> str:
    try:
        packed = ipaddress.ip_address(value.strip()).packed
    except ValueError as exc:
        raise InspectorError(_operator_text(f"Invalid {field} address: {value!r}", f"Некорректный адрес {field}: {value!r}")) from exc
    return base64.b64encode(packed).decode("ascii")


def build_routing_context(
    args: argparse.Namespace,
    destination: str,
    kind: str,
    *,
    target_ips_override: list[str] | None = None,
) -> dict[str, Any]:
    network = getattr(args, "network", "tcp")
    if network not in {"tcp", "udp"}:
        raise InspectorError(_operator_text("Network must be tcp or udp.", "Network должен быть tcp или udp."))

    port = getattr(args, "port", 443)
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise InspectorError(_operator_text("Port must be from 1 to 65535.", "Порт должен быть в диапазоне от 1 до 65535."))

    source_port = getattr(args, "source_port", 0) or 0
    if not isinstance(source_port, int) or not 0 <= source_port <= 65535:
        raise InspectorError(_operator_text("Source port must be from 0 to 65535.", "Source port должен быть в диапазоне от 0 до 65535."))

    target_values = list(
        target_ips_override
        if target_ips_override is not None
        else (getattr(args, "target_ip", None) or [])
    )
    if kind == "ip":
        target_values.insert(0, destination)
    target_ips = list(dict.fromkeys(
        _ip_to_base64(value, "target IP") for value in target_values
    ))

    source_ip = getattr(args, "source_ip", None)
    source_ips = [_ip_to_base64(source_ip, "source IP")] if source_ip else []

    attributes: dict[str, str] = {}
    for raw in getattr(args, "attribute", None) or []:
        if "=" not in raw:
            raise InspectorError(_operator_text(f"Invalid attribute {raw!r}; expected key=value.", f"Некорректный атрибут {raw!r}; ожидается формат key=value."))
        key, value = raw.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key:
            raise InspectorError(_operator_text("Routing attribute key cannot be empty.", "Ключ атрибута маршрутизации не может быть пустым."))
        attributes[key] = value

    return {
        "InboundTag": (getattr(args, "inbound_tag", None) or "").strip(),
        "Network": 2 if network == "tcp" else 3,
        "SourceIPs": source_ips,
        "TargetIPs": target_ips,
        "SourcePort": source_port,
        "TargetPort": port,
        "TargetDomain": destination if kind == "domain" else "",
        "Protocol": (getattr(args, "protocol", None) or "").strip(),
        "User": (getattr(args, "user", None) or "").strip(),
        "Attributes": attributes,
    }


def _docker_exec_input(
    container: str, payload: str, *, timeout: int = 12
) -> subprocess.CompletedProcess:
    docker = shutil.which("docker")
    if not docker:
        raise InspectorError(_operator_text("Docker CLI is required for the RemnaNode Core Route Test.", "Для проверки маршрута через Core RemnaNode требуется Docker CLI."))
    workdir = os.environ.get("SD_XRAY_NODE_WORKDIR", "/opt/app").strip() or "/opt/app"
    if not workdir.startswith("/"):
        raise InspectorError(_operator_text("SD_XRAY_NODE_WORKDIR must be an absolute path.", "SD_XRAY_NODE_WORKDIR должен содержать абсолютный путь."))
    try:
        return subprocess.run(
            [
                docker, "exec", "-i", "--workdir", workdir, container,
                "node", "-e", NODE_ROUTE_TEST_SCRIPT,
            ],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InspectorError(_operator_text(f"Could not call the local Xray RoutingService: {exc}", f"Не удалось вызвать локальный Xray RoutingService: {exc}")) from None


def core_route_test(container: str, context: dict[str, Any]) -> dict[str, Any]:
    workdir = os.environ.get("SD_XRAY_NODE_WORKDIR", "/opt/app").strip() or "/opt/app"
    node_entry = os.environ.get("SD_XRAY_NODE_ENTRY", f"{workdir.rstrip('/')}/dist/main.js")
    payload = json.dumps(
        {**context, "nodeEntry": node_entry},
        ensure_ascii=True,
        separators=(",", ":"),
    )
    proc = _docker_exec_input(container, payload)
    if proc.returncode != 0:
        details = (proc.stderr or proc.stdout).strip()[-1200:]
        return {"ok": False, "error": details or f"docker exec exited {proc.returncode}"}
    output_lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not output_lines:
        return {"ok": False, "error": (proc.stderr or "Empty response from Core Route Test").strip()}
    try:
        result = json.loads(output_lines[-1])
    except json.JSONDecodeError:
        return {"ok": False, "error": "Core Route Test returned non-JSON output"}
    if not isinstance(result, dict) or result.get("ok") is not True:
        error = result.get("error", {}) if isinstance(result, dict) else {}
        code = None
        rpc_responded = False
        if isinstance(error, dict):
            message = error.get("message") or "Core Route Test returned an unspecified error"
            code = error.get("code")
            rpc_responded = bool(error.get("rpcResponded")) or code is not None
            if code is not None:
                message = f"{message} (gRPC code: {code})"
            details = error.get("details")
            if details and str(details) not in message:
                message = f"{message}: {str(details)[:500]}"
        else:
            message = str(error).strip() or "Core Route Test returned an unspecified error"
        return {"ok": False, "error": message, "rpc_responded": rpc_responded}
    route = result.get("result")
    if not isinstance(route, dict):
        return {"ok": False, "error": "Core Route Test response has no routing result"}
    return {"ok": True, "rpc_responded": True, **route}


def context_limitations(context: dict[str, Any], kind: str) -> list[str]:
    limitations: list[str] = []
    if not context["InboundTag"]:
        limitations.append(
            "InboundTag was not supplied; rules constrained to a particular inbound may produce a different result."
        )
    if kind == "domain" and not context["TargetIPs"]:
        limitations.append(
            "No TargetIPs were supplied. TestRoute does not resolve DNS; IP/CIDR/GeoIP-based rules are not represented."
        )
    if not context["User"]:
        limitations.append(
            "User was not supplied; rules constrained to an inbound user may produce a different result."
        )
    if not context["Protocol"]:
        limitations.append(
            "Protocol was not supplied; protocol-based rules may produce a different result."
        )
    if not context["SourceIPs"]:
        limitations.append(
            "Source IP was not supplied; source-address rules may produce a different result."
        )
    if not context["Attributes"]:
        limitations.append(
            "No attributes were supplied; attrs-based sniffing rules may produce a different result."
        )
    return limitations


def inspect(args: argparse.Namespace) -> dict[str, Any]:
    destination, kind = normalize_target(args.destination)
    network = getattr(args, "network", "tcp")
    port = getattr(args, "port", 443)
    dns_report = resolve_dns(destination) if kind == "domain" else None
    supplied_target_ips = list(getattr(args, "target_ip", None) or [])
    effective_target_ips = supplied_target_ips or (
        (dns_report.get("A", []) + dns_report.get("AAAA", []))
        if dns_report and dns_report.get("status") == "RESOLVED" else []
    )
    context = build_routing_context(
        args, destination, kind, target_ips_override=effective_target_ips
    )
    path, config_container = discover_config(getattr(args, "config", None))
    # A config file may be absent on current RemnaNode versions because the
    # effective Xray config is generated dynamically. The container is still
    # needed for the local abstract-socket RoutingService API.
    container = config_container or _docker_container()
    runtime = runtime_xray(container)
    limitations = context_limitations(context, kind)
    report: dict[str, Any] = {
        "schemaVersion": 4,
        "tool": "domain-route-inspector",
        "mode": "ACTIVE_READ_ONLY",
        "target": {
            "value": destination,
            "kind": kind,
            "network": network,
            "port": port,
            "targetIPs": effective_target_ips,
        },
        "context": {
            "inboundTag": context["InboundTag"] or None,
            "sourceIP": getattr(args, "source_ip", None),
            "sourcePort": context["SourcePort"],
            "user": context["User"] or None,
            "protocol": context["Protocol"] or None,
            "attributes": context["Attributes"],
            "completeness": "PARTIAL" if limitations else "EXPLICIT",
        },
        "runtime": runtime,
        "decision": {
            "status": "BLOCKED",
            "confidence": "BLOCKED",
            "outboundTag": None,
            "outboundGroupTags": [],
            "matchedRuleTag": None,
            "reason": "A live Core Route Test has not completed.",
            "limitations": limitations,
        },
        "checks": [],
    }
    panel_profile_snapshot = getattr(args, "panel_profile_snapshot", None)
    if isinstance(panel_profile_snapshot, dict):
        report["panelProfileSnapshot"] = panel_profile_snapshot
    panel_profile_status = getattr(args, "panel_profile_snapshot_status", None)
    if isinstance(panel_profile_status, str):
        report["panelProfileSnapshotStatus"] = panel_profile_status

    if path is not None:
        config = read_config(path, config_container)
        raw_for_hash = json.dumps(
            config, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        config_hash = hashlib.sha256(raw_for_hash).hexdigest()
        config_label = f"{config_container}:{path}" if config_container else str(path)
        report["snapshot"] = {
            "configPath": config_label,
            "source": "docker-container" if config_container else "host-file",
            "sha256": config_hash,
            "routing": inventory(config),
        }
        report["checks"].append({
            "id": "XRAY_CONFIG_READ",
            "status": "PASS",
            "message": f"Read-only config snapshot parsed from {config_label}.",
        })
    else:
        report["checks"].append({
            "id": "XRAY_CONFIG_DISCOVERY",
            "status": "WARNING" if container else "BLOCKED",
            "message": (
                "No persisted config file was found. Current RemnaNode can build "
                "the effective Xray API config dynamically; live routing will be "
                "confirmed by RoutingService.TestRoute."
                if container else
                "No known local Xray config path found. Set SD_XRAY_CONFIG or pass --config."
            ),
        })

    if container:
        try:
            route = core_route_test(container, context)
        except InspectorError as exc:
            route = {"ok": False, "error": str(exc)}
    else:
        route = {
            "ok": False,
            "error": "No running remnanode container was discovered; Core Route Test is unavailable.",
        }

    if route.get("ok"):
        # A successful RoutingService.TestRoute RPC is direct evidence that
        # the live Xray Core answered, even when the container's minimal
        # process-inspection utilities cannot identify rw-core by process name.
        runtime["process"] = True
        runtime["processEvidence"] = "RoutingService.TestRoute responded"
        runtime["coreApi"] = "RESPONDED"
        outbound_tag = route.get("outboundTag")
        report["decision"] = {
            "status": "CORE_CONFIRMED",
            "confidence": "CORE_CONFIRMED",
            "outboundTag": outbound_tag,
            "outboundGroupTags": route.get("outboundGroupTags", []),
            # TestRoute returns the selected routing context but not the
            # matching rule's ruleTag; do not infer it from the outbound.
            "matchedRuleTag": None,
            "reason": (
                "Selected outbound returned by the running Xray RoutingService.TestRoute "
                "for the supplied RoutingContext. This is a route decision, not a connectivity test."
            ),
            "limitations": limitations + [
                "Xray TestRoute does not expose the matched ruleTag; matchedRuleTag is intentionally null.",
                "The RPC does not open a connection, test outbound reachability, or verify a cascade's next hop.",
            ],
            "coreResponse": {
                "targetDomain": route.get("targetDomain", ""),
                "targetPort": route.get("targetPort", port),
                "network": route.get("network", 0),
            },
        }
        report["checks"].append({
            "id": "XRAY_ROUTE_TEST",
            "status": "PASS",
            "message": (
                f"RoutingService.TestRoute selected outbound "
                f"{outbound_tag or '(empty)'}; PublishResult=false."
            ),
        })
    else:
        error_text = route.get("error", "Core Route Test failed.")
        no_rule_match = "not enough information" in error_text.casefold()
        rpc_responded = bool(route.get("rpc_responded"))
        if rpc_responded:
            runtime["coreApi"] = "RESPONDED"
            runtime["process"] = True
            runtime["processEvidence"] = "RoutingService.TestRoute RPC returned a gRPC response"
        if no_rule_match and rpc_responded:
            # Follow the same user-facing contract as 3x-ui: an Xray
            # ErrNoClue means no explicit rule matched, so normal dispatch
            # uses the first configured outbound. TestRoute does not return
            # that default outbound's tag.
            fallback: dict[str, Any] = {
                "strategy": "FIRST_OUTBOUND",
                "outboundTag": None,
                "tagEvidence": "NOT_RETURNED_BY_TEST_ROUTE",
                "firstOutboundCandidate": None,
            }
            snapshot = report.get("snapshot") or {}
            snapshot_routing = snapshot.get("routing") or {}
            snapshot_outbounds = snapshot_routing.get("outbounds") or []
            candidate_source = snapshot.get("configPath")
            candidate_source_type = "LOCAL_CONFIG_SNAPSHOT"
            candidate_profile_name = None
            if not isinstance(snapshot_outbounds, list) or not snapshot_outbounds:
                panel_snapshot = report.get("panelProfileSnapshot") or {}
                panel_routing = panel_snapshot.get("routing") or {}
                panel_outbounds = panel_routing.get("outbounds") or []
                if isinstance(panel_outbounds, list) and panel_outbounds:
                    snapshot_outbounds = panel_outbounds
                    candidate_source = "Remnawave " + str(panel_snapshot.get("source") or "profile")
                    candidate_source_type = "PANEL_PROFILE_SNAPSHOT"
                    candidate_profile_name = panel_snapshot.get("profileName")
            if isinstance(snapshot_outbounds, list) and snapshot_outbounds:
                first_outbound = snapshot_outbounds[0]
                if isinstance(first_outbound, dict) and first_outbound.get("tag"):
                    fallback["firstOutboundCandidate"] = {
                        "tag": first_outbound["tag"],
                        "protocol": first_outbound.get("protocol"),
                        "source": candidate_source,
                        "sourceType": candidate_source_type,
                        "profileName": candidate_profile_name,
                        "runtimeVerified": False,
                    }

            report["decision"]["status"] = "DEFAULT_OUTBOUND"
            # The Core confirms the no-rule result and Xray's fallback policy;
            # the concrete outbound tag is not part of the TestRoute response.
            report["decision"]["confidence"] = "PARTIAL"
            report["decision"]["matchedRule"] = False
            report["decision"]["fallback"] = fallback
            report["decision"]["reason"] = (
                "No explicit Xray routing rule matched (common.ErrNoClue). "
                "Normal Xray dispatch uses the default (first configured) outbound. "
                "TestRoute does not return that fallback outbound's tag."
            )
            report["decision"]["limitations"] = report["decision"]["limitations"] + [
                "RoutingService.TestRoute confirms that no explicit rule matched but does not return the default outbound tag."
            ]
            if fallback["firstOutboundCandidate"]:
                candidate = fallback["firstOutboundCandidate"]
                if candidate.get("sourceType") == "PANEL_PROFILE_SNAPSHOT":
                    report["decision"]["limitations"].append(
                        "The first outbound candidate comes from the selected Remnawave Config Profile snapshot; "
                        "it is not confirmed as the active runtime outbound order."
                    )
                else:
                    report["decision"]["limitations"].append(
                        "The first outbound candidate comes from the local config snapshot only; "
                        "it is not confirmed as the active runtime outbound order."
                    )
            check_message = (
                "No explicit routing rule matched. Xray's normal dispatcher uses the default "
                "(first configured) outbound. Its tag is not exposed by TestRoute."
            )
            check_status = "WARNING"
        else:
            report["decision"]["status"] = "BLOCKED"
            report["decision"]["confidence"] = "BLOCKED"
            report["decision"]["reason"] = error_text
            check_message = error_text
            check_status = "BLOCKED"
        report["checks"].append({
            "id": "XRAY_ROUTE_TEST",
            "status": check_status,
            "message": check_message,
        })

    if kind == "domain":
        report["dns"] = dns_report
        report["checks"].append({
            "id": "DNS_CONTEXT",
            "status": "WARNING",
            "message": (
                "System DNS A/AAAA answers are included as TargetIPs when available. "
                "The Core may use a different DNS resolver; pass --target-ip to override them."
            ),
        })
    return report


def _format_outbound_tag(tag: Any, *, stream=None) -> str:
    """Color DIRECT green and BLOCK red only on an interactive terminal."""
    value = str(tag or "")
    output = stream if stream is not None else sys.stdout
    if not value or os.environ.get("NO_COLOR") is not None:
        return value
    try:
        interactive = bool(output.isatty())
    except (AttributeError, OSError):
        interactive = False
    if not interactive:
        return value
    color = {"DIRECT": "\033[32m", "BLOCK": "\033[31m"}.get(value.upper())
    return f"{color}{value}\033[0m" if color else value


def render(report: dict[str, Any]) -> None:
    target = report["target"]
    print("\n" + _operator_text("DOMAIN ROUTE INSPECTOR — READ ONLY", "ПРОВЕРКА МАРШРУТА ДОМЕНА — ТОЛЬКО ЧТЕНИЕ"))
    print("=" * 54)
    print(f"{_operator_text('Destination', 'Назначение')}: {target['value']}")
    print(f"{_operator_text('Network', 'Сеть')}: {target['network'].upper()} / {target['port']}")
    selection = report.get("panelSelection")
    if selection:
        print(f"{_operator_text('Panel Node', 'Node в Panel')}: {selection['node']} ({selection.get('nodeUuid') or _operator_text('UUID unavailable', 'UUID недоступен')})")
        print(f"{_operator_text('Profile', 'Профиль')}: {selection['configProfile']}")
        print(
            _operator_text(
                "Node match  : operator-confirmed only; local TestRoute does not prove that this Panel Node is the local container.",
                "Проверка Node: подтверждена оператором; локальный TestRoute не доказывает, что выбранная Node в Panel соответствует локальному контейнеру."
            )
        )
    panel_profile = report.get("panelProfileSnapshot")
    if panel_profile:
        print(
            _operator_text(
                f"Panel config: {panel_profile.get('profileName') or selection.get('configProfile')} ({panel_profile.get('source')}; snapshot, not runtime-confirmed)",
                f"Конфигурация Panel: {panel_profile.get('profileName') or selection.get('configProfile')} ({panel_profile.get('source')}; снимок, не подтверждён в работающем ядре)"
            )
        )
        panel_routing = panel_profile.get("routing") or {}
        print(
            _operator_text(
                "Panel rules : ",
                "Правила Panel: "
            ) + f"{panel_routing.get('ruleCount', 0)}; {_operator_text('Panel outbounds', 'outbound в Panel')}: "
            + ", ".join(
                f"{_format_outbound_tag(item.get('tag'))} ({item.get('protocol') or 'unknown'})"
                for item in panel_routing.get("outbounds", [])
                if isinstance(item, dict) and item.get("tag")
            )
        )
    elif report.get("panelProfileSnapshotStatus") == "MISSING_SCOPE":
        print(
            _operator_text(
                "Panel config: not fetched; token has list-only access. Optional scopes: config-profiles:get / config-profiles:get-computed",
                "Конфигурация Panel не получена: токен имеет только право чтения списка. Дополнительные права: config-profiles:get / config-profiles:get-computed"
            )
        )
    print(f"{_operator_text('Runtime', 'Среда выполнения')}: {report['runtime'].get('version') or _operator_text('not detected', 'не обнаружена')}")
    api_status = report["runtime"].get("coreApi")
    if api_status == "RESPONDED":
        print(_operator_text("Core API    : responded to TestRoute", "Core API    : TestRoute ответил"))
    elif api_status == "UNAVAILABLE":
        print(_operator_text("Core API    : unavailable", "Core API    : недоступен"))
    else:
        print(_operator_text(
            f"Core process: {'detected' if report['runtime']['process'] else 'not detected by process probe'}",
            f"Процесс Core: {'обнаружен' if report['runtime']['process'] else 'не обнаружен проверкой процессов'}"
        ))
    snapshot = report.get("snapshot")
    if snapshot:
        routing = snapshot["routing"]
        print(f"{_operator_text('Config', 'Конфигурация')}: {snapshot['configPath']}")
        print(f"{_operator_text('SHA-256', 'SHA-256')}: {snapshot['sha256']}")
        print(f"{_operator_text('Inbounds', 'Входящие Inbound')}: {', '.join(routing['inbounds']) or _operator_text('(none detected)', '(не обнаружены)')}")
        print(
            _operator_text("Outbounds", "Outbounds") + "   : "
            + (", ".join(_format_outbound_tag(x["tag"]) for x in routing["outbounds"]) or _operator_text("(none)", "(нет)"))
        )
        print(f"{_operator_text('Rules', 'Правила')}: {routing['ruleCount']} ({_operator_text('listed in JSON report', 'полный список в JSON-отчёте')})")
        print(f"{_operator_text('Strategy', 'Стратегия')}: {routing['domainStrategy']}")
    dns = report.get("dns")
    if dns:
        print(f"{_operator_text('DNS A', 'DNS A')}: {', '.join(dns['A']) or _operator_text('(none)', '(нет)')}")
        print(f"{_operator_text('DNS AAAA', 'DNS AAAA')}: {', '.join(dns['AAAA']) or _operator_text('(none)', '(нет)')}")
        print(f"{_operator_text('DNS note', 'Примечание DNS')}: {_report_text(dns.get('note', ''))}")
    decision = report["decision"]
    print(f"{_operator_text('Decision', 'Решение')}: {decision['status']} — {_report_text(decision['reason'])}")
    fallback = decision.get("fallback")
    if fallback:
        print(_operator_text("Fallback    : first configured outbound (Xray default)", "Резервный маршрут: первый настроенный outbound (по умолчанию Xray)"))
        candidate = fallback.get("firstOutboundCandidate")
        if candidate:
            candidate_protocol = candidate.get("protocol") or "protocol unknown"
            print(
                _operator_text(
                    f"First tag   : {_format_outbound_tag(candidate['tag'])} ({candidate_protocol}) — {candidate.get('source') or 'config snapshot'}; not runtime-confirmed",
                    f"Первый тег : {_format_outbound_tag(candidate['tag'])} ({candidate_protocol}) — {candidate.get('source') or 'снимок конфигурации'}; не подтверждён в работающем ядре"
                )
            )
        else:
            print(_operator_text("Fallback tag: not exposed by TestRoute", "Тег резервного outbound: TestRoute не возвращает его значение"))
    elif decision.get("outboundTag"):
        print(f"{_operator_text('Outbound', 'Outbound')}: {_format_outbound_tag(decision['outboundTag'])}")
    if decision.get("outboundGroupTags"):
        print(
            _operator_text("Balancer", "Балансировщик") + " : "
            + ", ".join(_format_outbound_tag(tag) for tag in decision["outboundGroupTags"])
        )
    if decision.get("matchedRuleTag") is None and decision["status"] == "CORE_CONFIRMED":
        print(_operator_text("Rule tag    : not exposed by Xray TestRoute", "Тег правила: не возвращается Xray TestRoute"))
    context = report.get("context", {})
    if context.get("inboundTag"):
        print(f"{_operator_text('Inbound tag', 'Тег Inbound')}: {context['inboundTag']}")
    if context.get("user"):
        print(f"{_operator_text('User', 'Пользователь')}: {context['user']}")
    if context.get("protocol"):
        print(f"{_operator_text('Protocol', 'Протокол')}: {context['protocol']}")
    if context.get("sourceIP"):
        print(f"{_operator_text('Source IP', 'IP источника')}: {context['sourceIP']}")
    else:
        print(_operator_text("Source IP   : not supplied", "IP источника: не задан"))
    if context.get("attributes"):
        print(_operator_text("Attributes", "Атрибуты") + " : " + ", ".join(
            f"{key}={value}" for key, value in sorted(context["attributes"].items())
        ))
    if decision.get("limitations"):
        print(_operator_text("\nContext / coverage notes:", "\nКонтекст и ограничения проверки:"))
        for note in decision["limitations"]:
            print(f"  - {_report_text(note)}")
    print(_operator_text(
        "\nNo live traffic was sent. TestRoute is a local read-only RPC with PublishResult=false; no Panel, Xray or firewall config was changed.",
        "\nРеальный трафик не отправлялся. TestRoute — локальный RPC в режиме чтения с PublishResult=false; конфигурация Panel, Xray и firewall не изменялась."
    ))
    if report.get("checks"):
        print(_operator_text("\nChecks:", "\nПроверки:"))
        for check in report["checks"]:
            print(f"  [{check['status']}] {check['id']}: {_report_text(check['message'])}")



def render_quick(report: dict[str, Any]) -> None:
    """Render the operator-facing compact result; keep diagnostics in render()."""
    target = report["target"]
    selection = report.get("panelSelection") or {}
    decision = report["decision"]
    context = report.get("context") or {}
    runtime = report.get("runtime") or {}

    print("\n" + _operator_text("QUICK ROUTE CHECK", "БЫСТРАЯ ПРОВЕРКА МАРШРУТА"))
    print("─" * 58)
    destination = target["value"]
    port = target.get("port")
    network = str(target.get("network") or "tcp").upper()
    protocol = str(context.get("protocol") or "any").upper()
    print(f"{_operator_text('Target', 'Назначение')}: {destination}:{port} / {network} / {protocol}")
    if selection:
        print(
            f"{_operator_text('Node', 'Node')}: {selection.get('node', 'unknown')} "
            f"({selection.get('nodeUuid') or _operator_text('UUID unavailable', 'UUID недоступен')})"
        )
        print(_operator_text(f"Config   : {selection.get('configProfile', 'unknown')} (active on selected Node)", f"Профиль  : {selection.get('configProfile', 'unknown')} (активен на выбранной Node)"))
    if context.get("inboundTag"):
        print(f"{_operator_text('Inbound', 'Входящий Inbound')}: {context['inboundTag']}")
    else:
        print(_operator_text("Inbound  : any (not specified)", "Входящий Inbound: любой (не задан)"))
    if context.get("user"):
        print(f"{_operator_text('User', 'Пользователь')}: {context['user']}")
    else:
        print(_operator_text("User     : any (not specified)", "Пользователь: любой (не задан)"))

    if runtime.get("coreApi") == "RESPONDED":
        print(_operator_text("Core API : available — TestRoute responded", "Core API : доступен — TestRoute ответил"))
    elif runtime.get("coreApi") == "UNAVAILABLE":
        print(_operator_text("Core API : unavailable", "Core API : недоступен"))
    else:
        print(_operator_text("Core API : not confirmed", "Core API : не подтверждён"))

    status = decision.get("status")
    if status == "CORE_CONFIRMED":
        print(_operator_text("\nResult   : MATCHED", "\nРезультат: СОВПАЛО"))
        print(f"{_operator_text('Outbound', 'Outbound')}: {_format_outbound_tag(decision.get('outboundTag')) or _operator_text('not returned', 'не возвращён')}")
        groups = decision.get("outboundGroupTags") or []
        if groups:
            print(_operator_text("Balancer", "Балансировщик") + " : " + " → ".join(_format_outbound_tag(tag) for tag in groups))
    elif status == "DEFAULT_OUTBOUND":
        print(_operator_text("\nResult   : DEFAULT OUTBOUND", "\nРезультат: OUTBOUND ПО УМОЛЧАНИЮ"))
        print(_operator_text("Rule     : no explicit routing rule matched", "Правило  : явное правило маршрутизации не совпало"))
        fallback = decision.get("fallback") or {}
        candidate = fallback.get("firstOutboundCandidate") or {}
        if candidate.get("tag"):
            protocol_name = candidate.get("protocol") or "unknown"
            print(_operator_text(f"Candidate: {_format_outbound_tag(candidate['tag'])} ({protocol_name})", f"Кандидат: {_format_outbound_tag(candidate['tag'])} ({protocol_name})"))
            evidence_source = candidate.get("source") or "configuration snapshot"
            print(_operator_text(
                f"Evidence : first outbound from {evidence_source}; not runtime-confirmed",
                f"Сведения : первый outbound из {evidence_source}; не подтверждён в работающем ядре"
            ))
        else:
            print(_operator_text("Candidate: tag unavailable", "Кандидат: тег недоступен"))
        print(_operator_text("Meaning  : Xray uses its first configured outbound; TestRoute does not return its tag.", "Значение : Xray использует первый настроенный outbound; TestRoute не возвращает его тег."))
    else:
        print(_operator_text("\nResult   : NOT CONFIRMED", "\nРезультат: НЕ ПОДТВЕРЖДЕНО"))
        print(f"{_operator_text('Reason', 'Причина')}: {_report_text(decision.get('reason') or _operator_text('Core route test did not complete.', 'Проверка маршрута Core не завершилась.'))}")

    dns = report.get("dns") or {}
    if target.get("kind") == "domain":
        print(_operator_text(
            f"DNS      : {len(dns.get('A') or [])} A / {len(dns.get('AAAA') or [])} AAAA answers supplied to TestRoute",
            f"DNS      : {len(dns.get('A') or [])} ответов A / {len(dns.get('AAAA') or [])} ответов AAAA передано в TestRoute"
        ))

    coverage = []
    if not context.get("sourceIP"):
        coverage.append(_operator_text("source IP omitted", "Source IP не задан"))
    if not context.get("attributes"):
        coverage.append(_operator_text("attributes omitted", "атрибуты не заданы"))
    if not context.get("inboundTag"):
        coverage.append(_operator_text("inbound filter omitted", "фильтр по Inbound не задан"))
    if not context.get("user"):
        coverage.append(_operator_text("user filter omitted", "фильтр по пользователю не задан"))
    if coverage:
        print(_operator_text("Coverage", "Покрытие") + " : " + "; ".join(coverage))
    print(_operator_text("Mode     : read-only; no connection was opened to the destination.", "Режим    : только чтение; соединение с целевым адресом не открывалось."))
    print("─" * 58)



def _choose_number(prompt: str, count: int, *, allow_zero: bool = False) -> int:
    minimum = 0 if allow_zero else 1
    while True:
        try:
            raw = input(prompt).strip()
        except (EOFError, UnicodeDecodeError):
            raise InspectorError(_operator_text("Interactive selection was interrupted", "Ввод выбора прерван.")) from None
        if raw.isdigit() and minimum <= int(raw) <= count:
            return int(raw)
        print(_operator_text(f"Enter a number from {minimum} to {count}.", f"Введи число от {minimum} до {count}."))


def select_panel_context(
    *,
    destination: str = "",
    quick: bool = False,
    all_inbounds: bool = False,
) -> dict[str, Any]:
    """Select a local Node and its active Config Profile, then inbound/user context."""
    try:
        catalog = load_panel_catalog()
    except InspectorCatalogError as exc:
        raise InspectorError(
            _operator_text(
                f"{exc}\nConfigure it from Manage server → Configuration and preflight → Configure read-only Route Inspector API token.",
                f"{exc}\nНастрой токен Route Inspector только для чтения через меню: Управление сервером → Настройка и предварительная проверка."
            )
        ) from None

    nodes = catalog["nodes"]
    if not nodes:
        raise InspectorError(_operator_text("No Remnawave Nodes were returned by the Panel API.", "Panel API не вернул ни одной Node Remnawave."))

    # TestRoute runs on this host. A remote Panel Node is not a remote test target.
    if not _docker_container():
        raise InspectorError(
            _operator_text(
                "The local remnanode container is not running. Selecting a remote Panel Node cannot redirect TestRoute to another server.",
                "Локальный контейнер remnanode не запущен. Выбор удалённой Node в Panel не перенаправляет TestRoute на другой сервер."
            )
        )

    if quick:
        print("\n" + _operator_text("NODE + ACTIVE CONFIG — select the Node and its currently active Config Profile.", "NODE + АКТИВНЫЙ CONFIG PROFILE — выбери Node и её текущий активный профиль."))
        print(_operator_text("The live TestRoute can test only the profile active on the selected local Node.", "Текущий TestRoute проверяет только профиль, активный на выбранной локальной Node."))
    else:
        print("\n" + _operator_text("PANEL CATALOG — select the Node installed on THIS server.", "СПИСОК NODE В PANEL — выбери Node, установленную на ЭТОМ сервере."))
        print(_operator_text("TestRoute runs inside the local remnanode container; selecting a remote Node does not execute a remote test.", "TestRoute выполняется внутри локального контейнера remnanode; выбор удалённой Node не запускает проверку на удалённом сервере."))
    for index, node in enumerate(nodes, start=1):
        profile_name = node["profile"]["name"] if node.get("profile") else _operator_text("no active Config Profile", "нет активного Config Profile")
        status = _operator_text("connected", "подключена") if node["isConnected"] else _operator_text("disconnected", "не подключена")
        country = f" / {node['countryCode']}" if node["countryCode"] else ""
        address = f" — {node['address']}" if node.get("address") else ""
        print(f"  {index}. {node['name']}{country}{address} — {status} — {profile_name}")
    node_prompt = (
        _operator_text("Node + active Config Profile [number]: ", "Node + активный Config Profile [номер]: ") if quick
        else _operator_text("Local Node [number]: ", "Локальная Node [номер]: ")
    )
    node_index = _choose_number(node_prompt, len(nodes))
    node = nodes[node_index - 1]
    print(
        _operator_text(
            "\nConfirm that this is the RemnaNode installed on THIS server. TestRoute will still execute only inside the local container.",
            "\nПодтверди, что это RemnaNode, установленная на ЭТОМ сервере. TestRoute всё равно будет выполняться только в локальном контейнере."
        )
    )
    if _choose_number(_operator_text("Is this the local Node? [1 = yes / 0 = cancel]: ", "Это локальная Node? [1 = да / 0 = отмена]: "), 1, allow_zero=True) == 0:
        raise InspectorError(_operator_text("Node selection cancelled; no route test was executed.", "Выбор Node отменён; проверка маршрута не запускалась."))
    if not node.get("profileUuid") or not node.get("profile"):
        raise InspectorError(_operator_text(f"Node {node['name']!r} has no active Config Profile in Remnawave.", f"У Node {node['name']!r} нет активного Config Profile в Remnawave."))
    if node.get("isDisabled"):
        print(_operator_text("WARNING: selected Panel Node is disabled.", "ВНИМАНИЕ: выбранная Node отключена в Panel."))
    if not node.get("isConnected"):
        print(_operator_text("WARNING: selected Panel Node is disconnected; Panel state may be stale.", "ВНИМАНИЕ: выбранная Node не подключена; состояние Panel может быть устаревшим."))

    profile = node["profile"]
    if quick:
        print(_operator_text(f"\nSelected config: {profile['name']} — ACTIVE on {node['name']}", f"\nВыбранный профиль: {profile['name']} — АКТИВЕН на {node['name']}"))
        print(_operator_text("Inactive profiles are not offered for a live test: TestRoute uses the running Core.", "Неактивные профили не предлагаются для проверки: TestRoute использует уже запущенное ядро."))
    else:
        print(_operator_text(f"\nConfig Profile: {profile['name']} (active on selected Node)", f"\nConfig Profile: {profile['name']} (активен на выбранной Node)"))
    profile_detail = load_profile_config_snapshot(node["profileUuid"])
    profile_snapshot = None
    if profile_detail.get("available"):
        profile_snapshot = {
            "profileUuid": profile_detail["profileUuid"],
            "profileName": profile_detail.get("profileName") or profile["name"],
            "source": profile_detail["source"],
            "runtimeVerified": False,
            "routing": inventory(profile_detail["config"]),
        }
        print(_operator_text(
            f"Profile details: loaded from Remnawave {profile_snapshot['source']} (informational snapshot; not runtime-confirmed)",
            f"Сведения о профиле: загружены из Remnawave {profile_snapshot['source']} (информационный снимок; не подтверждён в работающем ядре)"
        ))
    elif profile_detail.get("status") == "MISSING_SCOPE":
        print(_operator_text(
            "Profile details: unavailable — current token has list-only access. Optional scopes: config-profiles:get / config-profiles:get-computed.",
            "Сведения о профиле недоступны: текущий токен имеет право только на чтение списка. Дополнительные права: config-profiles:get / config-profiles:get-computed."
        ))
    else:
        print(_operator_text("Profile details: unavailable from Panel; Node/Inbound selection can continue.", "Сведения о профиле недоступны в Panel; выбор Node и Inbound можно продолжить."))
    inbounds = node.get("activeInbounds") or []
    if not inbounds:
        raise InspectorError(_operator_text(f"Node {node['name']!r} has no active Inbounds in its selected profile.", f"У Node {node['name']!r} нет активных Inbound в выбранном профиле."))
    print(_operator_text("Active Inbounds:", "Активные Inbound:"))
    if quick and all_inbounds:
        selected_inbounds = inbounds
        inbound_index = 0
        print(_operator_text("  All active Inbounds will be tested separately.", "  Все активные Inbound будут проверены отдельно."))
    else:
        if quick:
            print(_operator_text("  0. No inbound filter", "  0. Без фильтра по Inbound"))
        else:
            print(_operator_text("  0. Test all active Inbounds separately", "  0. Проверить все активные Inbound отдельно"))
        for index, inbound in enumerate(inbounds, start=1):
            details = " / ".join(
                value for value in (inbound.get("type"), inbound.get("network"), inbound.get("security")) if value
            )
            print(f"  {index}. {inbound['tag']}" + (f" — {details}" if details else ""))
        inbound_prompt = (
            _operator_text("Inbound [0 = any / number]: ", "Inbound [0 = любой / номер]: ") if quick
            else _operator_text("Inbound [0 = all / number]: ", "Inbound [0 = все / номер]: ")
        )
        inbound_index = _choose_number(inbound_prompt, len(inbounds), allow_zero=True)
        if quick:
            selected_inbounds = [{"tag": ""}] if inbound_index == 0 else [inbounds[inbound_index - 1]]
        else:
            selected_inbounds = inbounds if inbound_index == 0 else [inbounds[inbound_index - 1]]

    users = catalog.get("users") or []
    selected_user = ""
    if catalog.get("users_available") and users:
        shown_users = users[:50]
        print(_operator_text("\nOptional user context (0 = no user):", "\nДополнительный контекст пользователя (0 = не выбирать):"))
        for index, user in enumerate(shown_users, start=1):
            suffix = f" <{user['email']}>" if user.get("email") else ""
            print(f"  {index}. {user['username']}{suffix}")
        if len(users) > 50 or catalog.get("user_count_returned", 0) >= 25:
            print(_operator_text("  The Panel may have returned only the first page of users.", "  Panel могла вернуть только первую страницу списка пользователей."))
        user_index = _choose_number(_operator_text("User [0 = no user]: ", "Пользователь [0 = не выбирать]: "), len(shown_users), allow_zero=True)
        if user_index:
            selected_user = shown_users[user_index - 1]["username"]
    else:
        print(_operator_text("\nUser directory unavailable or empty; User context will be omitted.", "\nСписок пользователей недоступен или пуст; контекст пользователя не будет добавлен."))

    return {
        "node_name": node["name"],
        "node_uuid": node["uuid"],
        "node_verification": "OPERATOR_CONFIRMED",
        "profile_name": profile["name"],
        "profile_uuid": node["profileUuid"],
        "profile_snapshot": profile_snapshot,
        "profile_snapshot_status": profile_detail.get("status"),
        "inbound_tags": [entry["tag"] for entry in selected_inbounds],
        "inbounds_selected": (
            "ALL" if quick and all_inbounds
            else "NONE" if quick and inbound_index == 0
            else "ALL" if inbound_index == 0
            else "SINGLE"
        ),
        "user": selected_user,
    }


def _interactive_source_ip(args: argparse.Namespace) -> None:
    """Optionally add the client IP as seen by this Node's inbound."""
    if getattr(args, "source_ip", None):
        try:
            args.source_ip = str(ipaddress.ip_address(args.source_ip.strip()))
        except ValueError:
            raise InspectorError(_operator_text("Source IP must be a valid IPv4 or IPv6 address", "Source IP должен быть корректным IPv4- или IPv6-адресом")) from None
        return
    try:
        raw = input(
            _operator_text(
                "Client source IP as seen by this Node [optional; Enter to skip]: ",
                "IP клиента, видимый этой Node [необязательно; Enter — пропустить]: "
            )
        ).strip()
    except (EOFError, UnicodeDecodeError):
        raise InspectorError(_operator_text("Source IP input was interrupted", "Ввод Source IP прерван.")) from None
    if not raw:
        return
    try:
        args.source_ip = str(ipaddress.ip_address(raw))
    except ValueError:
        raise InspectorError(_operator_text("Source IP must be a valid IPv4 or IPv6 address", "Source IP должен быть корректным IPv4- или IPv6-адресом.")) from None


def _interactive_protocol(args: argparse.Namespace) -> None:
    """Mirror 3x-ui's Route Tester protocol hints for Xray TestRoute."""
    print(_operator_text("\nProtocol context:", "\nКонтекст протокола:"))
    print("  1. HTTP")
    print("  2. TLS")
    print("  3. QUIC")
    print("  4. BitTorrent")
    print("  5. " + _operator_text("Do not specify protocol", "Не указывать протокол"))
    choice = _choose_number(_operator_text("Protocol [1/2/3/4/5]: ", "Протокол [1/2/3/4/5]: "), 5)
    args.protocol = {
        1: "http",
        2: "tls",
        3: "quic",
        4: "bittorrent",
        5: "",
    }[choice]


def _interactive_network(args: argparse.Namespace) -> None:
    print(_operator_text("\nNetwork:", "\nСеть:"))
    print("  1. TCP")
    print("  2. UDP")
    choice = _choose_number(_operator_text("Network [1/2]: ", "Сеть [1/2]: "), 2)
    args.network = "tcp" if choice == 1 else "udp"


def _interactive_port(args: argparse.Namespace) -> None:
    default = int(getattr(args, "port", 443) or 443)
    try:
        raw = input(_operator_text(f"Port [{default}]: ", f"Порт [{default}]: ")).strip()
    except (EOFError, UnicodeDecodeError):
        raise InspectorError(_operator_text("Port input was interrupted", "Ввод порта прерван.")) from None
    if not raw:
        args.port = default
        return
    if not raw.isdigit() or not 0 <= int(raw) <= 65535:
        raise InspectorError(_operator_text("Port must be an integer from 0 to 65535", "Порт должен быть целым числом от 0 до 65535."))
    args.port = int(raw)


def _interactive_show_details() -> bool:
    try:
        answer = input(_operator_text("\nShow the full diagnostic report? [y/N]: ", "\nПоказать полный диагностический отчёт? [y/N]: ")).strip().lower()
    except (EOFError, UnicodeDecodeError):
        return False
    return answer in {"y", "yes"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Read-only Domain Route Inspector using RemnaNode's local Xray RoutingService.TestRoute.",
        "Проверка маршрута только для чтения через локальный Xray RoutingService.TestRoute RemnaNode."
    ))
    parser.add_argument("destination", nargs="?", help=_operator_text("Hostname or IP to inspect", "Домен или IP для проверки"))
    parser.add_argument("--network", choices=("tcp", "udp"), default="tcp",
                        help=_operator_text("Network context: TCP or UDP", "Контекст сети: TCP или UDP"))
    parser.add_argument("--port", type=int, default=443, help=_operator_text("Destination port", "Порт назначения"))
    parser.add_argument("--config", help=_operator_text("Explicit Xray JSON config path (read-only)", "Явный путь к JSON-конфигурации Xray (только чтение)"))
    parser.add_argument("--inbound-tag", default="", help=_operator_text("Inbound tag in the Core routing context", "Тег Inbound в контексте маршрутизации Core"))
    parser.add_argument("--target-ip", action="append", default=[],
                        help=_operator_text("Resolved destination IP; repeat for multiple A/AAAA values", "IP назначения; повтори параметр для нескольких ответов A/AAAA"))
    parser.add_argument("--source-ip", help=_operator_text("Client source IP in the routing context", "IP источника клиента в контексте маршрутизации"))
    parser.add_argument("--source-port", type=int, default=0, help=_operator_text("Client source port (0 = unspecified)", "Порт источника клиента (0 = не задан)"))
    parser.add_argument("--user", default="", help=_operator_text("Inbound user/email for user-based routing rules", "Пользователь/email Inbound для правил маршрутизации по пользователю"))
    parser.add_argument("--protocol", default="", help=_operator_text("Sniffed protocol for protocol-based rules", "Определённый протокол для правил маршрутизации по протоколу"))
    parser.add_argument("--attribute", action="append", default=[],
                        help=_operator_text("Xray routing attribute key=value; repeat as needed", "Атрибут маршрутизации Xray в формате key=value; параметр можно повторять"))
    parser.add_argument("--json", action="store_true", help=_operator_text("Print machine-readable JSON", "Вывести JSON для автоматической обработки"))
    parser.add_argument("--no-panel-context", action="store_true", help=_operator_text("Do not fetch Panel selections in interactive mode", "Не запрашивать выбор Node и Config Profile в Panel"))
    parser.add_argument("--quick", action="store_true", help=_operator_text("Render a compact 3x-ui-style route test result", "Показать краткий результат проверки маршрута в стиле 3x-ui"))
    parser.add_argument("--all-inbounds", action="store_true", help=_operator_text("With --quick, test every active Inbound separately", "С --quick проверять каждый активный Inbound отдельно"))
    args = parser.parse_args(argv)
    if args.all_inbounds and not args.quick:
        parser.error(_operator_text("--all-inbounds requires --quick", "--all-inbounds требует параметр --quick"))
    try:
        interactive = not args.destination
        if interactive and not sys.stdin.isatty():
            raise InspectorError(_operator_text("Destination is required in non-interactive mode", "В неинтерактивном режиме требуется указать домен или IP-адрес."))
        def collect_interactive_context():
            if interactive:
                args.destination = input(_operator_text("Domain or IP [e.g. 2ip.ru]: ", "Домен или IP [например, 2ip.ru]: ")).strip()
                args.destination, _ = normalize_target(args.destination)
                if args.quick:
                    _interactive_port(args)
                    _interactive_network(args)
                _interactive_protocol(args)
            selected_context = None
            if interactive and not args.no_panel_context:
                selected_context = select_panel_context(
                    destination=args.destination,
                    quick=args.quick,
                    all_inbounds=args.all_inbounds,
                )
                args.user = args.user or selected_context["user"]
                inbound_selection = selected_context["inbound_tags"]
            else:
                inbound_selection = [args.inbound_tag]
            if interactive and not args.quick:
                _interactive_source_ip(args)
            return selected_context, inbound_selection

        if args.json:
            # Keep machine-readable stdout clean; interactive prompts and
            # catalogue menus are sent to stderr when JSON output is requested.
            with redirect_stdout(sys.stderr):
                selected, inbound_tags = collect_interactive_context()
        else:
            selected, inbound_tags = collect_interactive_context()
        reports = []
        for inbound_tag in inbound_tags:
            args.inbound_tag = inbound_tag
            if selected:
                args.panel_profile_snapshot = selected.get("profile_snapshot")
                args.panel_profile_snapshot_status = selected.get("profile_snapshot_status")
            report = inspect(args)
            if selected:
                report["panelSelection"] = {
                    "node": selected["node_name"],
                    "nodeUuid": selected["node_uuid"],
                    "nodeVerification": selected["node_verification"],
                    "configProfile": selected["profile_name"],
                    "profileUuid": selected.get("profile_uuid"),
                    "profileSnapshotStatus": selected.get("profile_snapshot_status"),
                    "inboundTag": inbound_tag or None,
                    "inboundsMode": selected["inbounds_selected"],
                }
            reports.append(report)
        if args.json:
            payload = reports[0] if len(reports) == 1 else {
                "schemaVersion": 1,
                "tool": "domain-route-inspector-batch",
                "reports": reports,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for index, report in enumerate(reports, start=1):
                if len(reports) > 1:
                    print(_operator_text(f"\n========== INBOUND {index}/{len(reports)} ==========",
                                         f"\n========== ВХОДЯЩИЙ {index}/{len(reports)} =========="))
                if args.quick:
                    render_quick(report)
                else:
                    render(report)
            if args.quick and interactive and _interactive_show_details():
                for index, report in enumerate(reports, start=1):
                    if len(reports) > 1:
                        print(_operator_text(f"\n========== DETAILS {index}/{len(reports)} ==========",
                                             f"\n========== ПОДРОБНОСТИ {index}/{len(reports)} =========="))
                    render(report)
        return 0
    except (InspectorError, OSError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
