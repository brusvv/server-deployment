#!/usr/bin/env python3
"""Typed, deterministic parsing for routing domain and network lists."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
from pathlib import Path
import re
from typing import Iterable, Literal, TypeAlias

DomainKind = Literal["suffix", "exact"]
Network = ipaddress.IPv4Network | ipaddress.IPv6Network
_EXPECTED = {"any", "domains", "suffix", "exact", "cidr", "ipv4", "ipv6"}
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")


class RoutingDataError(ValueError):
    """Invalid or unsafe routing list data."""


@dataclass(frozen=True, slots=True)
class DomainRule:
    kind: DomainKind
    domain: str

    def token(self) -> str:
        return f"{'domain' if self.kind == 'suffix' else 'full'}:{self.domain}"


@dataclass(frozen=True, slots=True)
class NetworkRule:
    network: Network

    @property
    def family(self) -> Literal["ipv4", "ipv6"]:
        return "ipv4" if self.network.version == 4 else "ipv6"

    def token(self) -> str:
        return str(self.network)


RoutingRule: TypeAlias = DomainRule | NetworkRule


def normalize_domain(value: str) -> str:
    """Normalize a hostname to lower-case ASCII IDNA form."""
    if not isinstance(value, str):
        raise RoutingDataError("domain must be text")
    candidate = value.strip()
    if candidate.endswith("."):
        candidate = candidate[:-1]
    candidate = candidate.lower()
    if not candidate or len(candidate) > 1024:
        raise RoutingDataError("domain is empty or too long")
    if any(ch.isspace() for ch in candidate) or any(ch in candidate for ch in "/\\:@*"):
        raise RoutingDataError(f"invalid hostname syntax: {value!r}")
    try:
        ascii_name = candidate.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise RoutingDataError(f"invalid IDNA hostname: {value!r}") from exc
    labels = ascii_name.split(".")
    if len(ascii_name) > 253 or any(
        not label or len(label) > 63 or not _LABEL.fullmatch(label)
        for label in labels
    ):
        raise RoutingDataError(f"invalid hostname: {value!r}")
    return ascii_name


def _domain_rule(token: str, default_kind: DomainKind | None) -> DomainRule:
    if token.startswith("domain:"):
        kind: DomainKind = "suffix"
        raw = token[7:]
    elif token.startswith("full:"):
        kind = "exact"
        raw = token[5:]
    else:
        if default_kind is None:
            raise RoutingDataError("domain entries require domain: or full: prefix")
        kind, raw = default_kind, token
    return DomainRule(kind, normalize_domain(raw))


def parse_rule_lines(
    lines: Iterable[str],
    *,
    expected: Literal["any", "domains", "suffix", "exact", "cidr", "ipv4", "ipv6"] = "any",
    default_domain_kind: DomainKind | None = None,
    source: str = "<memory>",
    drop_shadowed_exact: bool = True,
) -> list[RoutingRule]:
    """Parse domain suffixes, exact hostnames and CIDR networks."""
    if expected not in _EXPECTED:
        raise RoutingDataError(f"unsupported expected list kind: {expected!r}")

    result: list[RoutingRule] = []
    seen: set[tuple[str, str]] = set()
    for number, raw in enumerate(lines, start=1):
        if not isinstance(raw, str):
            raise RoutingDataError(f"{source}:{number}: line must be text")
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # Inline comments are allowed only after whitespace, not in the token.
        line = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        if not line:
            continue

        if line.startswith(("domain:", "full:")):
            rule: RoutingRule = _domain_rule(line, default_domain_kind)
        elif "/" in line:
            try:
                rule = NetworkRule(ipaddress.ip_network(line, strict=False))
            except ValueError as exc:
                raise RoutingDataError(f"{source}:{number}: invalid CIDR {line!r}") from exc
        else:
            try:
                ipaddress.ip_address(line)
            except ValueError:
                rule = _domain_rule(line, default_domain_kind)
            else:
                raise RoutingDataError(
                    f"{source}:{number}: IP addresses must include a CIDR prefix"
                )

        if expected == "domains" and not isinstance(rule, DomainRule):
            raise RoutingDataError(f"{source}:{number}: CIDR is not allowed in a domain list")
        if expected == "suffix" and not (
            isinstance(rule, DomainRule) and rule.kind == "suffix"
        ):
            raise RoutingDataError(f"{source}:{number}: only suffix domains are allowed")
        if expected == "exact" and not (
            isinstance(rule, DomainRule) and rule.kind == "exact"
        ):
            raise RoutingDataError(f"{source}:{number}: only exact domains are allowed")
        if expected == "cidr" and not isinstance(rule, NetworkRule):
            raise RoutingDataError(f"{source}:{number}: domain is not allowed in a CIDR list")
        if expected == "ipv4" and not (
            isinstance(rule, NetworkRule) and rule.network.version == 4
        ):
            raise RoutingDataError(f"{source}:{number}: only IPv4 CIDRs are allowed")
        if expected == "ipv6" and not (
            isinstance(rule, NetworkRule) and rule.network.version == 6
        ):
            raise RoutingDataError(f"{source}:{number}: only IPv6 CIDRs are allowed")

        key = ("domain", f"{rule.kind}:{rule.domain}") if isinstance(rule, DomainRule) else (
            "network", str(rule.network)
        )
        if key not in seen:
            seen.add(key)
            result.append(rule)

    if drop_shadowed_exact:
        suffixes = [
            rule.domain for rule in result
            if isinstance(rule, DomainRule) and rule.kind == "suffix"
        ]
        result = [
            rule for rule in result
            if not (
                isinstance(rule, DomainRule)
                and rule.kind == "exact"
                and any(
                    rule.domain == suffix or rule.domain.endswith("." + suffix)
                    for suffix in suffixes
                )
            )
        ]
    return result


def parse_list_file(
    path: str | Path,
    *,
    expected: Literal["any", "domains", "suffix", "exact", "cidr", "ipv4", "ipv6"] = "any",
    default_domain_kind: DomainKind | None = None,
) -> list[RoutingRule]:
    """Read and parse a UTF-8 routing list."""
    file_path = Path(path)
    try:
        content = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise RoutingDataError(f"cannot read UTF-8 routing list {file_path}: {exc}") from exc
    return parse_rule_lines(
        content.splitlines(),
        expected=expected,
        default_domain_kind=default_domain_kind,
        source=str(file_path),
    )
