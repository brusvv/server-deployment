#!/usr/bin/env python3
"""Validate the pinned MTProxyL external-nginx HAProxy fragment.

This module is deliberately read-only. It does not install binaries, write
configuration, change MTProxyL settings, or start/reload any service.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any

EXPECTED_FRONTEND = "mtproxyl_public"
EXPECTED_BACKENDS = {
    "mtproxyl_web_nginx": 15444,
    "mtproxyl_mtproto": 15443,
}


def _sections(text: str) -> list[tuple[str, str, list[str]]]:
    sections: list[tuple[str, str, list[str]]] = []
    current: tuple[str, str, list[str]] | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"(global|defaults)(?:\s+([^\s]+))?|(frontend|backend|listen)\s+([^\s]+)", line)
        if match:
            if current is not None:
                sections.append(current)
            if match.group(1):
                current = (match.group(1), match.group(2) or "", [])
            else:
                current = (match.group(3), match.group(4), [])
            continue
        if current is None:
            raise ValueError("directive appears outside a section")
        current[2].append(line)
    if current is not None:
        sections.append(current)
    return sections


def _bind_endpoint(line: str) -> tuple[str, int]:
    fields = line.split()
    if len(fields) < 2 or fields[0] != "bind":
        raise ValueError("malformed bind directive")
    endpoint = fields[1]
    if endpoint.startswith("["):
        closing = endpoint.find("]")
        if closing < 0 or endpoint[closing + 1:closing + 2] != ":":
            raise ValueError("malformed IPv6 bind endpoint")
        host, port_text = endpoint[1:closing], endpoint[closing + 2:]
        ipaddress.IPv6Address(host)
    else:
        host, sep, port_text = endpoint.rpartition(":")
        if not sep:
            raise ValueError("bind endpoint has no port")
        if host not in {"", "*"}:
            ipaddress.ip_address(host)
    if not port_text.isdigit():
        raise ValueError("bind port is not numeric")
    return host, int(port_text)


def _server_endpoint(line: str) -> tuple[str, int, list[str]]:
    fields = line.split()
    if len(fields) < 3 or fields[0] != "server":
        raise ValueError("malformed server directive")
    host, sep, port_text = fields[2].rpartition(":")
    if not sep or not port_text.isdigit():
        raise ValueError("backend server endpoint is malformed")
    ipaddress.ip_address(host)
    return host, int(port_text), fields[3:]


def validate_external_nginx_fragment(
    fragment: Any,
    *,
    public_port: int = 443,
    web_backend_port: int = 15444,
    mtproto_backend_port: int = 15443,
) -> dict[str, Any]:
    """Validate shared-mode TCP routing to MTProxyL Nginx and Telemt.

    Only the pinned upstream's external-nginx topology is accepted. TLS must
    remain terminated by MTProxyL Nginx; both private backends must receive
    PROXY protocol. Unsupported split/native-TLS fragments fail closed.
    """
    errors: list[str] = []
    if not isinstance(fragment, str) or not fragment.strip():
        return {"status": "INVALID", "errors": ["fragment is empty or not text"]}
    try:
        encoded = fragment.encode("utf-8", "strict")
    except UnicodeEncodeError:
        return {"status": "INVALID", "errors": ["fragment is not valid UTF-8 text"]}
    if len(encoded) > 128 * 1024 or "\x00" in fragment:
        return {"status": "INVALID", "errors": ["fragment is too large or contains NUL"]}
    for value, label in ((public_port, "public_port"),
                         (web_backend_port, "web_backend_port"),
                         (mtproto_backend_port, "mtproto_backend_port")):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
            return {"status": "INVALID", "errors": [f"{label} is outside 1..65535"]}

    try:
        sections = _sections(fragment)
    except (ValueError, UnicodeError) as exc:
        return {"status": "INVALID", "errors": [str(exc)]}

    frontends = [(name, directives) for kind, name, directives in sections if kind == "frontend"]
    backend_sections = [(name, directives) for kind, name, directives in sections if kind == "backend"]
    backends = {name: directives for name, directives in backend_sections}
    if len(backends) != len(backend_sections):
        errors.append("duplicate backend section names are not allowed")
    unexpected = [(kind, name) for kind, name, _ in sections
                  if (kind, name) not in {
                      ("frontend", EXPECTED_FRONTEND),
                      ("backend", "mtproxyl_web_nginx"),
                      ("backend", "mtproxyl_mtproto"),
                  }]
    if unexpected:
        errors.append("unexpected HAProxy sections are present")
    if len(frontends) != 1 or frontends[0][0] != EXPECTED_FRONTEND:
        errors.append("exactly one mtproxyl_public frontend is required")
        frontend: list[str] = []
    else:
        frontend = frontends[0][1]

    binds = [line for line in frontend if line.split(maxsplit=1)[0] == "bind"]
    if len(binds) != 1:
        errors.append("exactly one public bind is required")
    bind_summary: list[dict[str, Any]] = []
    for line in binds:
        try:
            host, port = _bind_endpoint(line)
            bind_summary.append({"address": host or "*", "port": port})
            if port != public_port:
                errors.append(f"public bind must use TCP port {public_port}")
            if re.search(r"\b(?:ssl|crt|crt-list|accept-proxy)\b", line):
                errors.append("external HAProxy must pass TLS through to MTProxyL Nginx")
        except ValueError as exc:
            errors.append(f"invalid public bind: {exc}")

    if not any(line.startswith("mode tcp") for line in frontend):
        errors.append("public frontend must use TCP mode")
    if not any(line.startswith("acl mtproxyl_web_sni ") and "req.ssl_sni" in line for line in frontend):
        errors.append("public frontend must route the WEB hostname by TLS SNI")
    if "use_backend mtproxyl_web_nginx if mtproxyl_web_sni" not in frontend:
        errors.append("WEB SNI must select the MTProxyL Nginx backend")
    if "default_backend mtproxyl_mtproto" not in frontend:
        errors.append("non-WEB traffic must fall back to the MTProto backend")

    backend_summary: dict[str, dict[str, Any]] = {}
    expected_backends = {
        "mtproxyl_web_nginx": web_backend_port,
        "mtproxyl_mtproto": mtproto_backend_port,
    }
    for kind, name, directives in sections:
        if kind != "frontend" and any(line.startswith("bind ") for line in directives):
            errors.append(f"bind directive is not allowed in {kind} {name}")
    for name, expected_port in expected_backends.items():
        directives = backends.get(name)
        if directives is None:
            errors.append(f"required backend {name} is missing")
            continue
        if not any(line.startswith("mode tcp") for line in directives):
            errors.append(f"backend {name} must use TCP mode")
        servers = [line for line in directives if line.startswith("server ")]
        if len(servers) != 1:
            errors.append(f"backend {name} must contain exactly one server")
            continue
        try:
            host, port, options = _server_endpoint(servers[0])
            backend_summary[name] = {"address": host, "port": port, "options": options}
            if host != "127.0.0.1":
                errors.append(f"backend {name} must be loopback-only")
            if port != expected_port:
                errors.append(f"backend {name} must use loopback port {expected_port}")
            if options.count("send-proxy") != 1:
                errors.append(f"backend {name} must send PROXY protocol exactly once")
        except ValueError as exc:
            errors.append(f"invalid server in backend {name}: {exc}")

    if errors:
        return {"status": "INVALID", "errors": errors,
                "binds": bind_summary, "backends": backend_summary}
    return {
        "status": "READY",
        "topology": "external-haproxy -> mtproxyl-nginx/telemt (shared TCP/SNI)",
        "binds": bind_summary,
        "backends": backend_summary,
        "tls_termination": "MTPROXYL_NGINX",
        "proxy_protocol": "SEND_PROXY_TO_BOTH_LOOPBACK_BACKENDS",
    }
