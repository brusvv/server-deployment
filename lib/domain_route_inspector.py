#!/usr/bin/env python3
"""Read-only Domain Route Inspector using RemnaNode's local Xray Route Test.

The tool submits a caller-supplied RoutingContext to Xray RoutingService.TestRoute
inside the existing remnanode container. It does not open a destination connection,
publish routing statistics, or modify Panel, Node, Xray, or firewall configuration.
"""
from __future__ import annotations

import argparse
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


def normalize_target(raw: str) -> tuple[str, str]:
    value = raw.strip()
    if not value:
        raise InspectorError("Destination is empty")
    if any(ch in value for ch in "/\\?#@") or "://" in value:
        raise InspectorError(
            "Enter a hostname or IP only, without scheme, path, query or credentials"
        )
    try:
        addr = ipaddress.ip_address(value.strip("[]"))
        return str(addr), "ip"
    except ValueError:
        pass
    if ":" in value:
        raise InspectorError("Colon is valid only inside an IPv6 address")
    value = value.rstrip(".").lower()
    try:
        value = value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise InspectorError("Invalid IDNA hostname") from exc
    if not DOMAIN_RE.fullmatch(value):
        raise InspectorError("Invalid hostname syntax")
    return value, "domain"


def _safe_json(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise InspectorError(f"Refusing non-regular or symlinked config: {path}")
    if path.stat().st_mode & 0o077:
        raise InspectorError(f"Unsafe permissions on {path}; expected 0600 or stricter")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InspectorError(f"Cannot parse Xray config {path}: {exc}") from None
    if not isinstance(data, dict):
        raise InspectorError(f"Xray config root must be an object: {path}")
    return data


def _docker_container() -> str | None:
    configured = os.environ.get("SD_XRAY_CONTAINER", "remnanode").strip()
    if not configured:
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", configured):
        raise InspectorError("Unsafe SD_XRAY_CONTAINER name")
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
        raise InspectorError("Docker CLI is required to inspect the remnanode container")
    try:
        return subprocess.run(
            [docker, "exec", container, *argv],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InspectorError(f"Could not inspect remnanode container: {exc}") from None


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
            raise InspectorError(f"Cannot read Xray config from {container}:{path}")
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise InspectorError(f"Cannot parse Xray config in {container}:{path}: {exc}") from None
        if not isinstance(data, dict):
            raise InspectorError("Xray config root must be an object")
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
            "System resolver does not expose DNS TTL; this is context only, "
            "not a Core routing input."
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
        raise InspectorError(f"Invalid {field} address: {value!r}") from exc
    return base64.b64encode(packed).decode("ascii")


def build_routing_context(args: argparse.Namespace, destination: str, kind: str) -> dict[str, Any]:
    network = getattr(args, "network", "tcp")
    if network not in {"tcp", "udp"}:
        raise InspectorError("Network must be tcp or udp")

    port = getattr(args, "port", 443)
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise InspectorError("Port must be from 1 to 65535")

    source_port = getattr(args, "source_port", 0) or 0
    if not isinstance(source_port, int) or not 0 <= source_port <= 65535:
        raise InspectorError("Source port must be from 0 to 65535")

    target_values = list(getattr(args, "target_ip", None) or [])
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
            raise InspectorError(f"Invalid attribute {raw!r}; expected key=value")
        key, value = raw.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key:
            raise InspectorError("Routing attribute key cannot be empty")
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
        raise InspectorError("Docker CLI is required for the RemnaNode Core Route Test")
    workdir = os.environ.get("SD_XRAY_NODE_WORKDIR", "/opt/app").strip() or "/opt/app"
    if not workdir.startswith("/"):
        raise InspectorError("SD_XRAY_NODE_WORKDIR must be an absolute path")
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
        raise InspectorError(f"Could not call the local Xray RoutingService: {exc}") from None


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
        if isinstance(error, dict):
            message = error.get("message") or str(error)
            code = error.get("code")
            if code is not None:
                message = f"{message} (gRPC code: {code})"
        else:
            message = str(error)
        return {"ok": False, "error": message}
    route = result.get("result")
    if not isinstance(route, dict):
        return {"ok": False, "error": "Core Route Test response has no routing result"}
    return {"ok": True, **route}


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
    context = build_routing_context(args, destination, kind)
    path, config_container = discover_config(getattr(args, "config", None))
    # A config file may be absent on current RemnaNode versions because the
    # effective Xray config is generated dynamically. The container is still
    # needed for the local abstract-socket RoutingService API.
    container = config_container or _docker_container()
    runtime = runtime_xray(container)
    limitations = context_limitations(context, kind)
    report: dict[str, Any] = {
        "schemaVersion": 2,
        "tool": "domain-route-inspector",
        "mode": "ACTIVE_READ_ONLY",
        "target": {
            "value": destination,
            "kind": kind,
            "network": network,
            "port": port,
            "targetIPs": list(getattr(args, "target_ip", None) or []),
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
        report["decision"]["reason"] = route.get("error", "Core Route Test failed.")
        report["checks"].append({
            "id": "XRAY_ROUTE_TEST",
            "status": "BLOCKED",
            "message": route.get("error", "Core Route Test failed."),
        })

    if kind == "domain":
        report["dns"] = resolve_dns(destination)
        report["checks"].append({
            "id": "DNS_CONTEXT",
            "status": "WARNING",
            "message": (
                "System DNS is informational only and is not passed to Core TestRoute. "
                "Supply --target-ip to include known destination IPs in the routing context."
            ),
        })
    return report


def render(report: dict[str, Any]) -> None:
    target = report["target"]
    print("\nDOMAIN ROUTE INSPECTOR — READ ONLY")
    print("=" * 54)
    print(f"Destination : {target['value']}")
    print(f"Network     : {target['network'].upper()} / {target['port']}")
    print(f"Runtime     : {report['runtime'].get('version') or 'not detected'}")
    print(f"Xray process: {'running' if report['runtime']['process'] else 'not detected'}")
    snapshot = report.get("snapshot")
    if snapshot:
        routing = snapshot["routing"]
        print(f"Config      : {snapshot['configPath']}")
        print(f"SHA-256     : {snapshot['sha256']}")
        print(f"Inbounds    : {', '.join(routing['inbounds']) or '(none detected)'}")
        print(f"Outbounds   : {', '.join(x['tag'] for x in routing['outbounds']) or '(none)'}")
        print(f"Rules       : {routing['ruleCount']} (listed in JSON report)")
        print(f"Strategy    : {routing['domainStrategy']}")
    dns = report.get("dns")
    if dns:
        print(f"DNS A       : {', '.join(dns['A']) or '(none)'}")
        print(f"DNS AAAA    : {', '.join(dns['AAAA']) or '(none)'}")
        print(f"DNS note    : {dns.get('note', '')}")
    decision = report["decision"]
    print(f"Decision    : {decision['status']} — {decision['reason']}")
    if decision.get("outboundTag"):
        print(f"Outbound    : {decision['outboundTag']}")
    if decision.get("outboundGroupTags"):
        print(f"Balancer    : {', '.join(decision['outboundGroupTags'])}")
    if decision.get("matchedRuleTag") is None and decision["status"] == "CORE_CONFIRMED":
        print("Rule tag    : not exposed by Xray TestRoute")
    if report.get("context", {}).get("inboundTag"):
        print(f"Inbound tag : {report['context']['inboundTag']}")
    if decision.get("limitations"):
        print("\nContext / coverage notes:")
        for note in decision["limitations"]:
            print(f"  - {note}")
    print("\nNo live traffic was sent. TestRoute is a local read-only RPC with PublishResult=false; no Panel, Xray or firewall config was changed.")
    if report.get("checks"):
        print("\nChecks:")
        for check in report["checks"]:
            print(f"  [{check['status']}] {check['id']}: {check['message']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", help="Hostname or IP to inspect")
    parser.add_argument("--network", choices=("tcp", "udp"), default="tcp")
    parser.add_argument("--port", type=int, default=443)
    parser.add_argument("--config", help="Explicit Xray JSON config path (read-only)")
    parser.add_argument("--inbound-tag", default="", help="Inbound tag to include in the Core routing context")
    parser.add_argument("--target-ip", action="append", default=[], help="Resolved destination IP; repeat for multiple A/AAAA values")
    parser.add_argument("--source-ip", help="Client source IP to include in the routing context")
    parser.add_argument("--source-port", type=int, default=0, help="Client source port (0 = unspecified)")
    parser.add_argument("--user", default="", help="Inbound user/email used by user-based routing rules")
    parser.add_argument("--protocol", default="", help="Sniffed protocol used by protocol-based rules")
    parser.add_argument("--attribute", action="append", default=[], help="Xray routing attribute key=value; repeat as needed")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)
    try:
        if not args.destination:
            if not sys.stdin.isatty():
                raise InspectorError("Destination is required in non-interactive mode")
            args.destination = input("Domain or IP [e.g. ozon.ru]: ").strip()
            if not args.inbound_tag:
                args.inbound_tag = input("Inbound tag [optional; Enter to skip]: ").strip()
            if not args.user:
                args.user = input("Inbound user/email [optional; Enter to skip]: ").strip()
            if not args.protocol:
                args.protocol = input("Sniffed protocol [optional; Enter to skip]: ").strip()
            if not args.source_ip:
                args.source_ip = input("Client source IP [optional; Enter to skip]: ").strip() or None
            if not args.target_ip and "://" not in args.destination:
                raw_target_ips = input(
                    "Resolved destination IP(s), comma-separated [optional; Enter to skip]: "
                ).strip()
                if raw_target_ips:
                    args.target_ip = [value.strip() for value in raw_target_ips.split(",") if value.strip()]
        report = inspect(args)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            render(report)
        return 0
    except (InspectorError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
