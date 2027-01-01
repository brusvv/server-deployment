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


def _upstream_web_patterns(patterns: list[str]) -> list[tuple[str, str]]:
    """Parse only the exact anchored regex shapes emitted by MTProxyL web_hosts.sh.

    Arbitrary regex is rejected: this is an upstream-generated hostname ACL,
    not a general-purpose regex input surface.
    """
    parsed: list[tuple[str, str]] = []
    for pattern in patterns:
        if pattern == "^[a-z0-9.-]+$":
            parsed.append(("all", ""))
            continue
        if pattern.startswith("^.+[.]") and pattern.endswith("$"):
            suffix = pattern[6:-1].split("[.]")
            if len(suffix) < 2 or any(
                re.fullmatch(r"[a-z0-9-]{1,63}", label, re.IGNORECASE) is None
                for label in suffix
            ):
                raise ValueError("MTProxyL WEB wildcard ACL contains an unsupported hostname pattern")
            parsed.append(("wildcard", ".".join(suffix).lower()))
            continue
        if pattern.startswith("^") and pattern.endswith("$"):
            labels = pattern[1:-1].split("[.]")
            if len(labels) < 2 or any(
                re.fullmatch(r"[a-z0-9-]{1,63}", label, re.IGNORECASE) is None
                for label in labels
            ):
                raise ValueError("MTProxyL WEB exact ACL contains an unsupported hostname pattern")
            parsed.append(("exact", ".".join(labels).lower()))
            continue
        raise ValueError("MTProxyL WEB ACL contains an unsupported regex pattern")
    return parsed


def _web_pattern_matches(domain: str, pattern: tuple[str, str]) -> bool:
    kind, value = pattern
    if kind == "all":
        return True
    if kind == "exact":
        return domain == value
    return domain.endswith("." + value) and domain != value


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
    web_acl_lines = [
        line for line in frontend
        if line.startswith("acl mtproxyl_web_sni ")
    ]
    if len(web_acl_lines) != 1:
        errors.append("public frontend must contain exactly one MTProxyL WEB SNI ACL")
    else:
        acl_match = re.fullmatch(
            r"acl\\s+mtproxyl_web_sni\\s+req\\.ssl_sni\\s+-m\\s+reg\\s+-i\\s+(.+)",
            web_acl_lines[0],
        )
        patterns = acl_match.group(1).split() if acl_match else []
        if not patterns:
            errors.append("public frontend must route the WEB hostname by TLS SNI")
        else:
            try:
                _upstream_web_patterns(patterns)
            except ValueError as exc:
                errors.append(str(exc))

    web_routes = [
        line for line in frontend
        if line == "use_backend mtproxyl_web_nginx if mtproxyl_web_sni"
    ]
    if len(web_routes) != 1:
        errors.append("public frontend must contain exactly one WEB SNI backend route")
    mtproto_defaults = [
        line for line in frontend
        if line == "default_backend mtproxyl_mtproto"
    ]
    if len(mtproto_defaults) != 1:
        errors.append("public frontend must contain exactly one MTProto fallback route")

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


def render_external_nginx_config(
    fragment: Any,
    domains: Any,
    *,
    xray_host: str = "127.0.0.1",
    xray_port: int = 1443,
    xray_send_proxy: bool = False,
) -> str:
    """Add the Server Deployment Remnawave SNI route to a clean upstream fragment.

    The Remnawave route is inserted before the WEB SNI route so it has
    precedence. The MTProto default route and upstream WEB/backend sections
    are retained verbatim. This function only renders text; it never writes
    files or applies a service change.
    """
    if isinstance(fragment, str) and (
        re.search(r"^\s*acl\s+remnawave_sni\b", fragment, re.MULTILINE)
        or re.search(r"^\s*backend\s+remnawave_xray\s*$", fragment, re.MULTILINE)
    ):
        raise ValueError("Remnawave SNI route or backend already exists; refusing ambiguous re-application")
    base = validate_external_nginx_fragment(fragment)
    if base["status"] != "READY":
        raise ValueError("upstream external-nginx fragment failed validation: "
                         + "; ".join(base["errors"]))
    if not isinstance(domains, (str, list, tuple)):
        raise ValueError("Remnawave SNI domains must be text or a sequence of text")
    raw_domains = re.split(r"[\s,]+", domains.strip()) if isinstance(domains, str) else list(domains)
    normalized: list[str] = []
    seen: set[str] = set()
    domain_re = re.compile(
        r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
        r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$"
    )
    for item in raw_domains:
        if not isinstance(item, str):
            raise ValueError("Remnawave SNI domain entries must be text")
        domain = item.strip().lower()
        if not domain:
            continue
        if not domain_re.fullmatch(domain):
            raise ValueError(f"invalid Remnawave SNI domain: {item}")
        if domain in seen:
            raise ValueError(f"duplicate Remnawave SNI domain: {domain}")
        seen.add(domain)
        normalized.append(domain)
    if not normalized:
        raise ValueError("at least one Remnawave SNI domain is required")
    if xray_host != "127.0.0.1":
        raise ValueError("Xray backend must be 127.0.0.1")
    if not isinstance(xray_port, int) or isinstance(xray_port, bool) or not 1 <= xray_port <= 65535:
        raise ValueError("Xray backend port is outside 1..65535")
    if not isinstance(xray_send_proxy, bool):
        raise ValueError("xray_send_proxy must be boolean")

    lines = fragment.splitlines(keepends=True)
    headers = [
        index for index, line in enumerate(lines)
        if re.match(r"^\s*(?:global|defaults|frontend\s+\S+|backend\s+\S+|listen\s+\S+)\s*(?:#.*)?$", line.rstrip("\r\n"))
    ]
    front_headers = [
        index for index in headers
        if lines[index].strip() == f"frontend {EXPECTED_FRONTEND}"
    ]
    if len(front_headers) != 1:
        raise ValueError("expected exactly one mtproxyl_public frontend")
    front_start = front_headers[0]
    front_end = next((index for index in headers if index > front_start), len(lines))
    frontend = lines[front_start:front_end]
    if any(re.match(r"^\s*acl\s+remnawave_sni\b", line) for line in frontend):
        raise ValueError("Remnawave SNI ACL already exists; refusing ambiguous re-application")
    if any(re.match(r"^\s*use_backend\s+remnawave_xray\b", line) for line in frontend):
        raise ValueError("Remnawave SNI route already exists; refusing ambiguous re-application")
    if any(line.strip() == "backend remnawave_xray" for line in lines):
        raise ValueError("Remnawave Xray backend already exists; refusing ambiguous re-application")

    web_acl = [
        line.strip() for line in frontend
        if re.match(r"^\s*acl\s+mtproxyl_web_sni\s+req\.ssl_sni\s+-m\s+reg\s+-i\s+", line)
    ]
    if len(web_acl) != 1:
        raise ValueError("expected exactly one parseable MTProxyL WEB SNI ACL")
    web_match = re.fullmatch(
        r"acl\s+mtproxyl_web_sni\s+req\.ssl_sni\s+-m\s+reg\s+-i\s+(.+)",
        web_acl[0],
    )
    patterns = web_match.group(1).split() if web_match else []
    if not patterns:
        raise ValueError("MTProxyL WEB SNI ACL has no hostname patterns")
    parsed_patterns = _upstream_web_patterns(patterns)
    if any(
        _web_pattern_matches(domain, pattern)
        for domain in normalized for pattern in parsed_patterns
    ):
        raise ValueError("Remnawave SNI domains must not overlap the MTProxyL WEB SNI domain list")

    route_indexes = [
        index for index in range(front_start + 1, front_end)
        if lines[index].strip() == "use_backend mtproxyl_web_nginx if mtproxyl_web_sni"
    ]
    if len(route_indexes) != 1:
        raise ValueError("expected exactly one MTProxyL WEB SNI route")
    route_index = route_indexes[0]
    indent_match = re.match(r"^\s*", lines[route_index])
    indent = indent_match.group(0) if indent_match else "    "
    newline = "\r\n" if lines[route_index].endswith("\r\n") else "\n"
    owned = [
        f"{indent}acl remnawave_sni req.ssl_sni -i {' '.join(normalized)}{newline}",
        f"{indent}use_backend remnawave_xray if remnawave_sni{newline}",
    ]
    lines[route_index:route_index] = owned
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    lines.extend([
        newline,
        f"backend remnawave_xray{newline}",
        f"    mode tcp{newline}",
        f"    server remnawave {xray_host}:{xray_port}"
        + (" send-proxy" if xray_send_proxy else "") + newline,
    ])
    return "".join(lines)
