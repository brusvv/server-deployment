#!/usr/bin/env python3
"""Conservative editor for the MTProxyL-managed HAProxy config."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


def _operator_error(message: str) -> str:
    if not os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru"):
        return message
    if message.startswith("invalid Remnawave SNI domain:"):
        return "некорректный домен SNI Remnawave: " + message.split(":", 1)[1].strip()
    if message.startswith("duplicate Remnawave SNI domain:"):
        return "домен SNI Remnawave указан повторно: " + message.split(":", 1)[1].strip()
    if message.startswith("HTTP redirect domain:") or message.startswith("invalid HTTP redirect domain:"):
        return "некорректный домен HTTP-перенаправления: " + message.split(":", 1)[1].strip()
    if message.startswith("duplicate HTTP redirect domain:"):
        return "домен HTTP-перенаправления указан повторно: " + message.split(":", 1)[1].strip()
    if message.startswith("invalid TCP port:"):
        return "некорректный TCP-порт: " + message.split(":", 1)[1].strip()
    if message.startswith("invalid backend host:"):
        return "некорректный адрес backend: " + message.split(":", 1)[1].strip()
    if message.startswith("expected exactly one "):
        return "ожидался ровно один " + message[len("expected exactly one "):].replace(", found ", "; найдено ")
    if message.startswith("expected at least one TCP bind in frontend "):
        return "ожидалась как минимум одна TCP-привязка в frontend " + message[len("expected at least one TCP bind in frontend "):].replace(", found ", "; найдено ")
    if message.startswith("cannot parse bind endpoint in frontend "):
        return "не удалось разобрать адрес bind в frontend " + message[len("cannot parse bind endpoint in frontend "):]
    if message.startswith("expected exactly one server "):
        return "ожидался ровно один сервер " + message[len("expected exactly one server "):].replace(", found ", "; найдено ")
    if message.startswith("expected one legacy or renamed MTProxyL WEB backend"):
        return "ожидался один исходный или переименованный backend WEB MTProxyL, но не оба"
    if message.startswith("expected exactly one WEB frontend default_backend reference"):
        return "в frontend WEB должна быть ровно одна ссылка default_backend"
    if message.startswith("MTProxyL WEB backend was not found"):
        return "backend WEB MTProxyL не найден"
    if message.startswith("expected exactly one default_backend in frontend "):
        return "ожидалась ровно одна директива default_backend во frontend " + message[len("expected exactly one default_backend in frontend "):]
    if message.startswith("duplicate backend mtproxyl_acme"):
        return "backend mtproxyl_acme продублирован"
    if message.startswith("duplicate Remnawave ACL or route"):
        return "ACL или маршрут Remnawave продублирован во frontend mtproxyl_public"
    if message.startswith("expected exactly one WEB SNI route"):
        return "ожидался ровно один SNI-маршрут WEB: " + message.split(";", 1)[-1].strip()
    if message.startswith("expected exactly one MTProto default route"):
        return "ожидался ровно один маршрут MTProto по умолчанию"
    if message.startswith("WEB SNI route became ambiguous"):
        return "после нормализации приоритета Remnawave маршрут SNI WEB стал неоднозначным"
    if message.startswith("'all' must be used alone"):
        return "значение 'all' должно использоваться отдельно в настройках HTTP-перенаправления"
    if message.startswith("WEB_DOMAIN must not also appear"):
        return "WEB_DOMAIN не должен входить в REMNAWAVE_SNI_DOMAINS"
    if message.startswith("HTTP redirect domain list must not be empty"):
        return "список доменов HTTP-перенаправления не должен быть пустым"
    if message.startswith("xray-send-proxy must be 0 or 1"):
        return "параметр xray-send-proxy должен быть равен 0 или 1"
    return "ошибка подготовки кандидатной конфигурации HAProxy: " + message


ACME_BACKEND_OWNER_MARKER = "# managed-by server-deployment: mtproxyl_acme"
HTTP_REDIRECT_BEGIN = "# BEGIN SERVER-DEPLOYMENT HTTP REDIRECT RULES"
HTTP_REDIRECT_END = "# END SERVER-DEPLOYMENT HTTP REDIRECT RULES"


HEADER = re.compile(r"^(?:global|defaults|frontend\s+\S+|backend\s+\S+|listen\s+\S+)\s*(?:#.*)?$")


def parse_sections(lines: list[str]):
    headers = [i for i, line in enumerate(lines) if HEADER.match(line.rstrip("\r\n"))]

    def section(kind: str, name: str):
        matches = [i for i in headers if lines[i].strip() == f"{kind} {name}"]
        if len(matches) != 1:
            raise ValueError(f"expected exactly one {kind} {name}, found {len(matches)}")
        start = matches[0]
        end = next((i for i in headers if i > start), len(lines))
        return start, end

    return section


def newline_for(lines: list[str]) -> str:
    for line in lines:
        if line.endswith("\r\n"):
            return "\r\n"
        if line.endswith("\n"):
            return "\n"
    return "\n"


def replace_bind(lines: list[str], section, name: str, port: str):
    start, end = section("frontend", name)
    found = []
    for i in range(start + 1, end):
        match = re.match(r"^(\s*bind\s+)(\S+)(.*)$", lines[i].rstrip("\r\n"))
        if match:
            token = match.group(2)
            if token.startswith("unix@") or token.startswith("/"):
                continue
            if not re.search(r":\d+$", token):
                raise ValueError(f"cannot parse bind endpoint in frontend {name}: {token}")
            found.append((i, match))
    if not found:
        raise ValueError(f"expected at least one TCP bind in frontend {name}, found 0")
    # MTProxyL emits separate IPv4 and IPv6 binds when IPv6 is available.
    # Rebind every address while retaining each bind's host and options.
    for i, match in found:
        newline = "\r\n" if lines[i].endswith("\r\n") else ("\n" if lines[i].endswith("\n") else "")
        token = re.sub(r":\d+$", f":{port}", match.group(2))
        lines[i] = f"{match.group(1)}{token}{match.group(3)}{newline}"


def _format_backend_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def replace_server(lines: list[str], section, name: str, server_name: str, host: str, port: str):
    start, end = section("backend", name)
    found = []
    for i in range(start + 1, end):
        raw = lines[i].rstrip("\r\n")
        match = re.match(rf"^(\s*server\s+{re.escape(server_name)}\s+)(\[[^]]+\]|[^\s:]+):(\d+)(.*)$", raw)
        if match:
            found.append((i, match))
    if len(found) != 1:
        raise ValueError(f"expected exactly one server {server_name} in backend {name}, found {len(found)}")
    i, match = found[0]
    newline = "\r\n" if lines[i].endswith("\r\n") else ("\n" if lines[i].endswith("\n") else "")
    formatted_host = _format_backend_host(host)
    lines[i] = f"{match.group(1)}{formatted_host}:{port}{match.group(4)}{newline}"



def set_server_proxy_protocol(lines: list[str], section, backend: str, server_name: str, enabled: bool):
    """Manage the PROXY protocol option on the Remnawave backend only."""
    start, end = section("backend", backend)
    found = []
    for i in range(start + 1, end):
        raw = lines[i].rstrip("\r\n")
        match = re.match(
            rf"^(\s*server\s+{re.escape(server_name)}\s+)(\[[^]]+\]|[^\s:]+):(\d+)(.*)$",
            raw,
        )
        if match:
            found.append((i, match))
    if len(found) != 1:
        raise ValueError(
            f"expected exactly one server {server_name} in backend {backend}, found {len(found)}"
        )

    i, match = found[0]
    newline = "\r\n" if lines[i].endswith("\r\n") else ("\n" if lines[i].endswith("\n") else "")
    options = match.group(4)
    comment = ""
    comment_match = re.search(r"(?:^|[ \t])(#.*)$", options)
    if comment_match:
        comment = comment_match.group(1).lstrip()
        options = options[:comment_match.start()].rstrip()

    # This backend is managed by Server Deployment. Normalize only the two
    # PROXY protocol tokens; all other MTProxyL/operator options are retained.
    options = re.sub(r"(?<!\S)send-proxy(?:-v2)?(?=\s|$)", "", options).strip()
    if enabled:
        options = f"{options} send-proxy".strip()

    endpoint = f"{match.group(1)}{match.group(2)}:{match.group(3)}"
    if options:
        endpoint += f" {options}"
    if comment:
        endpoint += f" {comment}"
    lines[i] = endpoint + newline

def parse_domain_list(raw: str, label: str, allow_empty: bool = False, allow_all: bool = False) -> list[str]:
    domains = [item for item in re.split(r"[\s,]+", raw.strip()) if item]
    if allow_all and len(domains) == 1 and domains[0].lower() == "all":
        return ["all"]
    if allow_all and any(item.lower() == "all" for item in domains):
        raise ValueError("'all' must be used alone in HTTP redirect settings")
    domain_re = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$")
    seen = set()
    for domain in domains:
        if not domain_re.fullmatch(domain):
            raise ValueError(f"invalid {label} domain: {domain}")
        if domain.lower() in seen:
            raise ValueError(f"duplicate {label} domain: {domain}")
        seen.add(domain.lower())
    if not domains and not allow_empty:
        raise ValueError(f"{label} domain list must not be empty")
    return domains


def validate(args):
    ports = [
        args.http_port, args.https_port, args.xray_port, args.mtproto_port,
        args.web_tls_port, args.web_http_port, args.static_port,
        args.selfsteal_backend_port, args.selfsteal_port, args.acme_port,
    ]
    for port in ports:
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            raise ValueError(f"invalid TCP port: {port}")
    for host in [
        args.xray_host, args.mtproto_host, args.web_tls_host, args.web_http_host,
        args.static_host, args.selfsteal_backend_host, args.acme_host,
    ]:
        if not host or any(c.isspace() for c in host) or not re.fullmatch(r"[A-Za-z0-9_.:\[\]-]+", host):
            raise ValueError(f"invalid backend host: {host}")


def rename_web_backend(lines: list[str]) -> str:
    """Avoid a frontend/backend name collision in HAProxy 3.3+."""
    section = parse_sections(lines)
    old_headers = [
        i for i, line in enumerate(lines)
        if line.strip() == "backend mtproxyl_web"
    ]
    new_headers = [
        i for i, line in enumerate(lines)
        if line.strip() == "backend mtproxyl_web_backend"
    ]
    if len(old_headers) > 1 or len(new_headers) > 1 or (old_headers and new_headers):
        raise ValueError("expected one legacy or renamed MTProxyL WEB backend, not both")

    start, end = section("frontend", "mtproxyl_web")
    block = lines[start:end]
    old_refs = [i for i, line in enumerate(block) if re.match(r"^\s*default_backend\s+mtproxyl_web\s*$", line)]
    new_refs = [i for i, line in enumerate(block) if re.match(r"^\s*default_backend\s+mtproxyl_web_backend\s*$", line)]
    if len(old_refs) + len(new_refs) != 1:
        raise ValueError("expected exactly one WEB frontend default_backend reference")

    if old_headers:
        index = old_headers[0]
        newline = "\r\n" if lines[index].endswith("\r\n") else "\n"
        lines[index] = f"backend mtproxyl_web_backend{newline}"
    elif not new_headers:
        raise ValueError("MTProxyL WEB backend was not found")

    if old_refs:
        index = start + old_refs[0]
        newline = "\r\n" if lines[index].endswith("\r\n") else "\n"
        lines[index] = f"    default_backend mtproxyl_web_backend{newline}"
    return "mtproxyl_web_backend"


def remove_managed_acme_backend(lines: list[str], host: str, port: str) -> bool:
    """Remove only the exact minimal backend emitted by this helper.

    Operator-added comments, checks, options or extra servers make the section
    user-owned for this cleanup operation, so the backend is retained.
    """
    # A user-owned route may still dispatch to this backend. Preserve it until
    # the operator removes that route explicitly.
    frontend = parse_sections(lines)
    http_start, http_end = frontend("frontend", "mtproxyl_http")
    if any(
        re.match(r"^\s*use_backend\s+mtproxyl_acme\b", line)
        for line in lines[http_start:http_end]
    ):
        return False

    headers = [
        index for index, line in enumerate(lines)
        if line.strip() == "backend mtproxyl_acme"
    ]
    if len(headers) > 1:
        raise ValueError("duplicate backend mtproxyl_acme")
    if not headers:
        return False

    section = parse_sections(lines)
    start, end = section("backend", "mtproxyl_acme")
    body = lines[start + 1:end]
    expected_body = [
        ACME_BACKEND_OWNER_MARKER,
        f"server acme {_format_backend_host(host)}:{port}",
    ]
    # The backend name and endpoint alone do not prove ownership: an operator
    # may have created the same minimal section independently. Only delete the
    # exact marker+server block emitted by this helper. Legacy/unmarked blocks
    # are intentionally preserved for manual review.
    if [line.strip() for line in body] != expected_body:
        return False

    del lines[start:end]
    return True


def _acme_backend_state(lines: list[str], host: str, port: str) -> tuple[bool, bool]:
    """Return (present, exactly helper-owned) without modifying the config."""
    headers = [i for i, line in enumerate(lines) if line.strip() == "backend mtproxyl_acme"]
    if len(headers) > 1:
        raise ValueError("duplicate backend mtproxyl_acme")
    if not headers:
        return False, False
    section = parse_sections(lines)
    start, end = section("backend", "mtproxyl_acme")
    body = [line.strip() for line in lines[start + 1:end]]
    expected = [
        ACME_BACKEND_OWNER_MARKER,
        f"server acme {_format_backend_host(host)}:{port}",
    ]
    return True, body == expected


def _is_generated_host_acl(line: str, name: str) -> bool:
    """Recognize only the exact domain-header ACL emitted by the old helper."""
    match = re.fullmatch(
        rf"acl\s+{re.escape(name)}\s+hdr\(host\),field\(1,:\)\s+-i\s+(.+)",
        line.strip(),
    )
    if not match:
        return False
    try:
        domains = parse_domain_list(match.group(1), "HTTP redirect")
    except ValueError:
        return False
    return bool(domains)


def _condition_uses_acl(line: str, name: str) -> bool:
    """Conservatively detect a named ACL used in an HAProxy if/unless condition."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return False
    condition = re.search(r"\b(?:if|unless)\s+(.+)$", stripped)
    if not condition:
        return False
    return bool(re.search(
        rf"(?<![A-Za-z0-9_])!?{re.escape(name)}(?![A-Za-z0-9_])",
        condition.group(1).split("#", 1)[0],
    ))


def _is_managed_redirect_rule(line: str) -> bool:
    """Validate the narrow rule vocabulary allowed inside the ownership markers."""
    stripped = line.strip()
    return (
        stripped == "acl acme path_beg /.well-known/acme-challenge/"
        or _is_generated_host_acl(line, "sd_http_redirect_hosts")
        or re.fullmatch(
            r"http-request deny deny_status 404 unless sd_http_redirect_hosts",
            stripped,
        ) is not None
        or re.fullmatch(
            r"http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme",
            stripped,
        ) is not None
        or stripped == "http-request redirect scheme https code 301 if !acme"
        or stripped == "use_backend mtproxyl_acme if acme"
    )


def patch_http_frontend(lines: list[str], redirect_domains: list[str], acme_host: str, acme_port: str):
    """Apply HTTP redirect rules while preserving foreign frontend/backend ownership.

    New rules are enclosed by explicit ownership markers. Legacy unmarked rules
    are removed only when their generated ACL shape and companion actions match.
    An unowned/custom ACME backend keeps its frontend ACL and dispatch route.
    """
    redirect_all = redirect_domains == ["all"]
    section = parse_sections(lines)
    start, end = section("frontend", "mtproxyl_http")
    block = lines[start:end]
    defaults = [i for i, line in enumerate(block) if re.match(r"^\s*default_backend\s+\S+", line)]
    if len(defaults) != 1:
        raise ValueError("expected exactly one default_backend in frontend mtproxyl_http")

    # A marked block is the authoritative ownership boundary for all newly
    # generated rules. Reject partial, duplicate or operator-expanded markers.
    begin_indexes = [i for i, line in enumerate(block) if line.strip() == HTTP_REDIRECT_BEGIN]
    end_indexes = [i for i, line in enumerate(block) if line.strip() == HTTP_REDIRECT_END]
    managed_acl_definitions: dict[str, str] = {}
    if begin_indexes or end_indexes:
        if len(begin_indexes) != 1 or len(end_indexes) != 1 or begin_indexes[0] >= end_indexes[0]:
            raise ValueError("managed HTTP redirect markers are incomplete, duplicated or misordered")
        managed_body = block[begin_indexes[0] + 1:end_indexes[0]]
        if not managed_body or not all(_is_managed_redirect_rule(line) for line in managed_body):
            raise ValueError("managed HTTP redirect block contains an unexpected rule; refusing cleanup")
        for name in ("acme", "sd_http_redirect_hosts"):
            definitions = [
                line for line in managed_body
                if re.match(rf"^\s*acl\s+{re.escape(name)}\b", line)
            ]
            if len(definitions) > 1:
                raise ValueError(f"managed HTTP redirect block duplicates ACL {name}")
            if definitions:
                managed_acl_definitions[name] = definitions[0]
        del block[begin_indexes[0]:end_indexes[0] + 1]

    backend_present, backend_owned = _acme_backend_state(lines, acme_host, acme_port)
    preserve_acme_dispatch = backend_present and not backend_owned
    if redirect_domains and preserve_acme_dispatch:
        raise ValueError(
            "backend mtproxyl_acme is not exactly helper-owned; refusing to replace its frontend dispatch"
        )

    # Older releases emitted an unmarked allowlist ACL and two exact companion
    # actions. Remove the group only when it is a unique generated ACL and both
    # companion actions exist exactly once. Partial/ambiguous groups fail closed.
    legacy_names: set[str] = set()
    legacy_acl_lines: dict[str, str] = {}
    for name in ("sd_http_redirect_hosts", "known_http_host"):
        definitions = [
            line for line in block
            if re.match(rf"^\s*acl\s+{re.escape(name)}\b", line.strip())
        ]
        deny_rules = [
            line for line in block
            if re.fullmatch(
                rf"http-request\s+deny\s+deny_status\s+404\s+unless\s+{re.escape(name)}",
                line.strip(),
            )
        ]
        redirect_rules = [
            line for line in block
            if re.fullmatch(
                rf"http-request\s+redirect\s+scheme\s+https\s+code\s+301\s+if\s+{re.escape(name)}\s+!acme",
                line.strip(),
            )
        ]
        if not definitions and not deny_rules and not redirect_rules:
            continue
        generated_acl = len(definitions) == 1 and _is_generated_host_acl(definitions[0], name)
        if not generated_acl:
            if deny_rules or redirect_rules:
                raise ValueError(
                    f"legacy HTTP redirect ACL {name} has an unexpected or missing definition; refusing cleanup"
                )
            continue
        if len(deny_rules) != 1 or len(redirect_rules) != 1:
            if deny_rules or redirect_rules:
                raise ValueError(
                    f"legacy HTTP redirect ACL {name} has incomplete or duplicate actions; refusing cleanup"
                )
            # A generated-looking ACL without its action pair may have been
            # repurposed by an operator; keep it unchanged.
            continue
        legacy_names.add(name)
        legacy_acl_lines[name] = definitions[0]

    acme_acl_rules = [
        line for line in block
        if line.strip() == "acl acme path_beg /.well-known/acme-challenge/"
    ]
    acme_dispatch_rules = [
        line for line in block
        if line.strip() == "use_backend mtproxyl_acme if acme"
    ]
    catchall_redirect_rules = [
        line for line in block
        if line.strip() == "http-request redirect scheme https code 301 if !acme"
    ]
    legacy_all_shape = (
        len(acme_acl_rules) == 1
        and len(acme_dispatch_rules) == 1
        and len(catchall_redirect_rules) == 1
    )
    if legacy_all_shape and not backend_owned:
        raise ValueError(
            "legacy all-host redirect rules have no exactly owned ACME backend; refusing cleanup"
        )
    # The explicitly documented pre-marker known_http_host rollout did not
    # create an ACME backend in the pre-integration template. Permit only that
    # exact historical shape when no backend exists; any present foreign backend
    # or other legacy ACL name remains ambiguous and must be preserved.
    legacy_known_http = (
        legacy_names == {"known_http_host"}
        and not backend_present
        and len(acme_acl_rules) == 1
        and len(acme_dispatch_rules) == 1
        and not catchall_redirect_rules
    )
    if legacy_names and not backend_owned and not legacy_known_http:
        raise ValueError(
            "legacy allowlist redirect rules have no exactly owned ACME backend; refusing cleanup"
        )
    legacy_all = legacy_all_shape and backend_owned
    legacy_allowlist = (
        bool(legacy_names)
        and len(legacy_names) == 1
        and len(acme_acl_rules) == 1
        and len(acme_dispatch_rules) == 1
        and (backend_owned or legacy_known_http)
    )
    legacy_acme_group = legacy_all or legacy_allowlist

    # A partial old ACME group cannot be distinguished safely from operator
    # configuration. Do not silently publish a candidate that claims to disable
    # redirects while leaving ambiguous legacy rules behind.
    if not preserve_acme_dispatch and (acme_acl_rules or acme_dispatch_rules or catchall_redirect_rules):
        if not legacy_acme_group:
            raise ValueError("legacy ACME frontend rules are incomplete or ambiguous; refusing cleanup")
    if preserve_acme_dispatch and legacy_all_shape:
        raise ValueError(
            "foreign ACME backend shares legacy all-host redirect rules; refusing ambiguous cleanup"
        )

    kept: list[str] = []
    for line in block:
        stripped = line.strip()
        if stripped in {
            f"http-request deny deny_status 404 unless {name}" for name in legacy_names
        }:
            continue
        if any(
            re.fullmatch(
                rf"http-request\s+redirect\s+scheme\s+https\s+code\s+301\s+if\s+{re.escape(name)}\s+!acme",
                stripped,
            )
            for name in legacy_names
        ):
            continue
        if any(_is_generated_host_acl(line, name) for name in legacy_names):
            continue
        if legacy_all and stripped == "http-request redirect scheme https code 301 if !acme":
            continue
        if legacy_acme_group and stripped == "use_backend mtproxyl_acme if acme":
            continue
        if legacy_acme_group and stripped == "acl acme path_beg /.well-known/acme-challenge/":
            continue
        kept.append(line)

    # If a foreign action still references a legacy ACL, retain its original
    # definition (same bytes/semantics) instead of leaving a dangling reference.
    for name, definition in legacy_acl_lines.items():
        if any(_condition_uses_acl(line, name) for line in kept):
            kept.insert(
                next(i for i, line in enumerate(kept) if re.match(r"^\s*default_backend\s+\S+", line)),
                definition,
            )

    # Keep an original ACL definition when an operator-owned action outside the
    # managed/legacy group still references it. Never synthesize a replacement:
    # absent proof means cleanup must fail closed rather than change semantics.
    for name in ("acme", "sd_http_redirect_hosts"):
        has_definition = any(
            re.match(rf"^\s*acl\s+{re.escape(name)}\b", line) for line in kept
        )
        has_reference = any(_condition_uses_acl(line, name) for line in kept)
        if has_reference and not has_definition:
            original_definition = managed_acl_definitions.get(name)
            if name in legacy_acl_lines:
                original_definition = legacy_acl_lines[name]
            if name == "acme" and legacy_acme_group and acme_acl_rules:
                original_definition = acme_acl_rules[0]
            if original_definition is None:
                raise ValueError(
                    f"foreign frontend action references ACL {name} removed by redirect cleanup; refusing cleanup"
                )
            kept.insert(
                next(i for i, line in enumerate(kept) if re.match(r"^\s*default_backend\s+\S+", line)),
                original_definition,
            )

    if redirect_domains:
        if any(re.match(r"^\s*acl\s+acme\b", line) for line in kept):
            raise ValueError("frontend mtproxyl_http already defines an ACME ACL outside the managed block")
        if any(re.match(r"^\s*acl\s+sd_http_redirect_hosts\b", line) for line in kept):
            raise ValueError(
                "frontend mtproxyl_http already defines sd_http_redirect_hosts outside the managed block"
            )
        nl = newline_for(block)
        rules = [f"    {HTTP_REDIRECT_BEGIN}{nl}", f"    acl acme path_beg /.well-known/acme-challenge/{nl}"]
        if redirect_all:
            # Catch every HTTP Host handled by this frontend; keep HTTP-01 reachable.
            rules.append(f"    http-request redirect scheme https code 301 if !acme{nl}")
        else:
            rules.extend([
                f"    acl sd_http_redirect_hosts hdr(host),field(1,:) -i {' '.join(redirect_domains)}{nl}",
                f"    http-request deny deny_status 404 unless sd_http_redirect_hosts{nl}",
                f"    http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme{nl}",
            ])
        rules.extend([
            f"    use_backend mtproxyl_acme if acme{nl}",
            f"    {HTTP_REDIRECT_END}{nl}",
        ])
    else:
        rules = []

    default_index = next(i for i, line in enumerate(kept) if re.match(r"^\s*default_backend\s+\S+", line))
    kept[default_index:default_index] = rules
    lines[start:end] = kept

def ensure_acme_backend(lines: list[str], host: str, port: str):
    headers = [i for i, line in enumerate(lines) if line.strip() == "backend mtproxyl_acme"]
    if len(headers) > 1:
        raise ValueError("duplicate backend mtproxyl_acme")
    section = parse_sections(lines)
    if headers:
        start, end = section("backend", "mtproxyl_acme")
        body = lines[start + 1:end]
        if len(body) != 2 or body[0].strip() != ACME_BACKEND_OWNER_MARKER:
            raise ValueError(
                "backend mtproxyl_acme exists without an exact Server Deployment ownership marker; refusing to modify it"
            )
        # The marker is the ownership boundary. Keep the section shape narrow:
        # only the single expected server directive may be edited by this helper.
        if not re.match(r"^\s*server\s+acme\s+", body[1]):
            raise ValueError("managed backend mtproxyl_acme has an unexpected server directive")
        replace_server(lines, section, "mtproxyl_acme", "acme", host, port)
    else:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += "\n"
        nl = newline_for(lines)
        lines.extend([
            nl,
            f"backend mtproxyl_acme{nl}",
            f"    {ACME_BACKEND_OWNER_MARKER}{nl}",
            f"    server acme {_format_backend_host(host)}:{port}{nl}",
        ])


def patch(args):
    if args.xray_send_proxy not in {"0", "1"}:
        raise ValueError("xray-send-proxy must be 0 or 1")
    validate(args)
    path = Path(args.source)
    with path.open("r", newline="") as handle:
        text = handle.read()
    lines = text.splitlines(keepends=True)

    domains = parse_domain_list(args.domains, "Remnawave SNI", allow_empty=True)
    redirect_domains = parse_domain_list(args.redirect_domains, "HTTP redirect", allow_empty=True, allow_all=True)
    if args.web_domain.lower() in {domain.lower() for domain in domains}:
        raise ValueError("WEB_DOMAIN must not also appear in REMNAWAVE_SNI_DOMAINS")

    section = parse_sections(lines)
    start, end = section("frontend", "mtproxyl_public")
    block = lines[start:end]
    acl = [i for i, line in enumerate(block) if re.match(r"^\s*acl\s+remnawave_sni\b", line)]
    route = [i for i, line in enumerate(block) if re.match(r"^\s*use_backend\s+remnawave_xray\s+if\s+remnawave_sni\b", line)]
    web_route = [i for i, line in enumerate(block) if re.search(
        r"^\s*use_backend\s+mtproxyl_web_tls\s+if\b", line
    ) and "req.ssl_sni" in line and args.web_domain.lower() in line.lower()]
    default = [i for i, line in enumerate(block) if re.match(r"^\s*default_backend\s+mtproxyl_mtproto\b", line)]
    if len(acl) > 1 or len(route) > 1:
        raise ValueError("duplicate Remnawave ACL or route in frontend mtproxyl_public")
    if len(web_route) != 1:
        raise ValueError(
            "expected exactly one WEB SNI route in frontend mtproxyl_public; "
            f"found {len(web_route)}"
        )
    if len(default) != 1:
        raise ValueError("expected exactly one MTProto default route in frontend mtproxyl_public")

    # Empty means no extra Xray SNI routing. Otherwise rebuild only our two
    # owned lines immediately before the WEB branch. This is intentional:
    # inserting before default_backend would place Remnawave after WEB and
    # cause overlapping SNI names to be captured by the wrong backend.
    if not domains:
        for index in sorted(acl + route, reverse=True):
            block.pop(index)
    else:
        newline = newline_for(block)
        indent = "    "
        if acl:
            indent = re.match(r"^\s*", block[acl[0]]).group(0)
            if block[acl[0]].endswith("\r\n"):
                newline = "\r\n"
        acl_line = f"{indent}acl remnawave_sni req.ssl_sni -i {' '.join(domains)}{newline}"
        route_line = f"{indent}use_backend remnawave_xray if remnawave_sni{newline}"
        owned = set(acl + route)
        block = [line for index, line in enumerate(block) if index not in owned]
        web_indexes = [
            index for index, line in enumerate(block)
            if re.search(r"^\s*use_backend\s+mtproxyl_web_tls\s+if\b", line)
            and "req.ssl_sni" in line and args.web_domain.lower() in line.lower()
        ]
        if len(web_indexes) != 1:
            raise ValueError("WEB SNI route became ambiguous while normalizing Remnawave precedence")
        block[web_indexes[0]:web_indexes[0]] = [acl_line, route_line]
    lines[start:end] = block

    section = parse_sections(lines)
    replace_bind(lines, section, "mtproxyl_http", args.http_port)
    replace_bind(lines, section, "mtproxyl_public", args.https_port)
    replace_bind(lines, section, "mtproxyl_selfmask", args.selfsteal_port)
    replace_bind(lines, section, "mtproxyl_web", args.web_tls_port)
    if any(line.strip() == "backend remnawave_xray" for line in lines):
        replace_server(lines, section, "remnawave_xray", "remnawave", args.xray_host, args.xray_port)
    else:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.extend([
            "\n",
            "backend remnawave_xray\n",
            "    mode tcp\n",
            f"    server remnawave {args.xray_host}:{args.xray_port}\n",
        ])
    section = parse_sections(lines)
    set_server_proxy_protocol(
        lines, section, "remnawave_xray", "remnawave", args.xray_send_proxy == "1"
    )
    section = parse_sections(lines)
    replace_server(lines, section, "mtproxyl_mtproto", "mtproto", args.mtproto_host, args.mtproto_port)
    replace_server(lines, section, "mtproxyl_web_tls", "web_tls", args.web_tls_host, args.web_tls_port)
    replace_server(lines, section, "mtproxyl_site", "site", args.selfsteal_backend_host, args.selfsteal_backend_port)
    replace_server(lines, section, "mtproxyl_static", "static", args.static_host, args.static_port)

    web_backend_name = rename_web_backend(lines)
    section = parse_sections(lines)
    replace_server(lines, section, web_backend_name, "web", args.web_http_host, args.web_http_port)

    patch_http_frontend(lines, redirect_domains, args.acme_host, args.acme_port)
    if redirect_domains:
        ensure_acme_backend(lines, args.acme_host, args.acme_port)
    else:
        remove_managed_acme_backend(lines, args.acme_host, args.acme_port)

    Path(args.target).write_text("".join(lines))


def main():
    parser = argparse.ArgumentParser(description=_operator_text(
        "Build a candidate HAProxy configuration for the managed MTProxyL and Remnawave SNI routes.",
        "Подготовка кандидатной конфигурации HAProxy для управляемых маршрутов SNI MTProxyL и Remnawave."
    ))
    parser.add_argument("source", help=_operator_text("Source HAProxy config (read-only)", "Исходная конфигурация HAProxy (только чтение)"))
    parser.add_argument("target", help=_operator_text("Candidate output path", "Путь для сохранения кандидатной конфигурации"))
    parser.add_argument("--domains", required=True, help=_operator_text("Space/comma-separated Remnawave SNI hostnames", "SNI-домены Remnawave через пробел или запятую"))
    parser.add_argument("--web-domain", required=True, help=_operator_text("WEB hostname used by the SNI route", "Домен WEB для SNI-маршрута"))
    parser.add_argument("--redirect-domains", default="", help=_operator_text("Optional HTTP Host redirect allowlist; use all alone to redirect every Host", "Необязательный список Host для HTTP-перенаправления; значение all отдельно включает перенаправление всех Host"))
    parser.add_argument("--acme-host", default="127.0.0.1", help=_operator_text("Local ACME challenge backend host", "Адрес локального backend ACME challenge"))
    parser.add_argument("--acme-port", default="18080", help=_operator_text("Local ACME challenge backend port", "Порт локального backend ACME challenge"))
    parser.add_argument(
        "--xray-send-proxy",
        choices=("0", "1"),
        default="0",
        help=_operator_text(
            "Send a PROXY protocol v1 header to Xray (requires Xray acceptProxyProtocol).",
            "Передавать заголовок PROXY protocol v1 в Xray (требуется acceptProxyProtocol в Xray)."
        ),
    )
    port_help = {
        "http-port": ("Public HTTP port", "Публичный HTTP-порт"),
        "https-port": ("Public HTTPS port", "Публичный HTTPS-порт"),
        "xray-port": ("Loopback Xray inbound port", "Порт loopback inbound Xray"),
        "mtproto-port": ("Private MTProto backend port", "Порт приватного backend MTProto"),
        "web-tls-port": ("Private WEB TLS port", "Приватный TLS-порт WEB"),
        "web-http-port": ("Private WEB HTTP port", "Приватный HTTP-порт WEB"),
        "static-port": ("Static content backend port", "Порт backend статического содержимого"),
        "selfsteal-backend-port": ("Selfmask backend port", "Порт backend Selfmask"),
        "selfsteal-port": ("Selfmask frontend port", "Порт frontend Selfmask"),
    }
    for key, (en, ru) in port_help.items():
        parser.add_argument(f"--{key}", required=True, help=_operator_text(en, ru))
    host_help = {
        "xray-host": ("Loopback Xray host", "Адрес loopback Xray"),
        "mtproto-host": ("Private MTProto backend host", "Адрес приватного backend MTProto"),
        "web-tls-host": ("Private WEB TLS host", "Адрес приватного TLS backend WEB"),
        "web-http-host": ("Private WEB HTTP host", "Адрес приватного HTTP backend WEB"),
        "static-host": ("Static content backend host", "Адрес backend статического содержимого"),
        "selfsteal-backend-host": ("Selfmask backend host", "Адрес backend Selfmask"),
    }
    for key, (en, ru) in host_help.items():
        parser.add_argument(f"--{key}", required=True, help=_operator_text(en, ru))
    args = parser.parse_args()
    try:
        patch(args)
    except (OSError, ValueError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {_operator_error(str(exc))}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
