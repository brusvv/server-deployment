#!/usr/bin/env python3
"""Read-only, rcode-aware DNS diagnostics for the Server Guard ALLOW list.

A failed lookup is never reported as a missing name: only an authoritative
looking NXDOMAIN or an empty NOERROR answer from a recursive resolver counts.
"""
from __future__ import annotations

import ipaddress
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

try:  # apt: python3-dnspython
    import dns.exception
    import dns.flags
    import dns.message
    import dns.query
    import dns.rcode
    import dns.rdatatype
except ImportError:  # reported as UNVERIFIED, never as a successful check
    dns = None

RESOLVED = "RESOLVED"
NXDOMAIN = "NXDOMAIN"
NODATA = "NODATA"
SERVFAIL = "SERVFAIL"
REFUSED = "REFUSED"
TIMEOUT = "TIMEOUT"
NETWORK_ERROR = "NETWORK_ERROR"
UNVERIFIED = "UNVERIFIED"

PUBLIC_RESOLVERS = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
MAX_RESOLVERS = 5
ATTEMPTS = 2
TIMEOUT_SECONDS = 2.0
_RETRYABLE = frozenset({SERVFAIL, TIMEOUT, NETWORK_ERROR})
RESOLV_CONF = "/etc/resolv.conf"
# systemd-resolved lists the servers behind its local stub here (resolv.conf format).
RESOLVED_UPLINK_CONF = "/run/systemd/resolve/resolv.conf"
# Two listeners of one systemd-resolved instance, never two independent sources.
_SYSTEMD_STUBS = frozenset({"127.0.0.53", "127.0.0.54"})
# Alternate addresses of the same public recursive DNS service count as one
# source for quorum purposes; two Google endpoints cannot outvote Cloudflare.
_RESOLVER_GROUPS = {
    "8.8.8.8": "google-public-dns",
    "8.8.4.4": "google-public-dns",
    "2001:4860:4860::8888": "google-public-dns",
    "2001:4860:4860::8844": "google-public-dns",
    "1.1.1.1": "cloudflare-dns",
    "1.0.0.1": "cloudflare-dns",
    "2606:4700:4700::1111": "cloudflare-dns",
    "2606:4700:4700::1001": "cloudflare-dns",
    "9.9.9.9": "quad9-dns",
    "149.112.112.112": "quad9-dns",
    "2620:fe::fe": "quad9-dns",
    "2620:fe::9": "quad9-dns",
}


@dataclass(frozen=True)
class ResolverResult:
    resolver: str
    qtype: str
    status: str
    attempts: int
    addresses: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "resolver": self.resolver, "qtype": self.qtype, "status": self.status,
            "attempts": self.attempts, "addresses": list(self.addresses),
        }


@dataclass(frozen=True)
class DomainReport:
    domain: str
    a_status: str
    aaaa_status: str
    ipv4: tuple[str, ...]
    ipv6: tuple[str, ...]
    status: str
    resolver_results: tuple[ResolverResult, ...]

    @property
    def complete(self) -> bool:
        return self.status != UNVERIFIED


Exchange = Callable[["dns.message.Message", str, float], "dns.message.Message"]


def _exchange(query, resolver: str, timeout: float):
    response, _used_tcp = dns.query.udp_with_fallback(query, resolver, timeout=timeout)
    return response


def _normalize_address(item: str) -> str | None:
    """Canonical text of a usable IP literal; hostnames and junk give None."""
    try:
        address = ipaddress.ip_address(item.strip())
    except ValueError:
        return None
    address = getattr(address, "ipv4_mapped", None) or address
    if address.is_unspecified or address.is_multicast:
        return None
    return str(address)


def _upstream_nameservers(path: str | Path) -> list[str]:
    """Non-local nameservers of a resolv.conf style file, in file order.

    A loopback address is a local forwarder, not an upstream, and a link-local
    address without a zone id cannot be reached.
    """
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found: list[str] = []
    for line in lines:
        fields = line.split()
        if len(fields) < 2 or fields[0] != "nameserver":
            continue
        address = _normalize_address(fields[1])
        if address is None or address in found:
            continue
        parsed = ipaddress.ip_address(address)
        if parsed.is_loopback or (parsed.is_link_local and "%" not in address):
            continue
        found.append(address)
    return found


def configured_resolvers(
    resolv_conf: str | Path = RESOLV_CONF,
    uplink_conf: str | Path = RESOLVED_UPLINK_CONF,
) -> tuple[str, ...]:
    """SD_DNS_RESOLVERS (comma separated IPs), else system upstreams plus public ones.

    Without SD_DNS_RESOLVERS the upstreams come from ``resolv_conf``; if that
    names only local stubs, from the systemd-resolved uplink file. If neither
    names one, only the public resolvers are used.
    """
    override = os.environ.get("SD_DNS_RESOLVERS", "").strip()
    if override:
        selected: list[str] = []
        for item in override.split(","):
            address = _normalize_address(item)
            # An explicit override is an operator assertion. Never silently
            # discard a bad entry and continue with a weaker resolver set.
            if address is None:
                return ()
            if address in selected:
                continue
            if address in _SYSTEMD_STUBS and _SYSTEMD_STUBS.intersection(selected):
                continue
            selected.append(address)
        # One endpoint cannot provide resolver consensus. Require two distinct
        # configured addresses; independence of their upstream infrastructure
        # cannot be established from IP literals alone.
        if len(selected) < 2:
            return ()
        return tuple(selected[:MAX_RESOLVERS])
    upstreams = _upstream_nameservers(resolv_conf) or _upstream_nameservers(uplink_conf)
    upstreams = [item for item in upstreams if item not in PUBLIC_RESOLVERS]
    return tuple(upstreams[:MAX_RESOLVERS - len(PUBLIC_RESOLVERS)]) + PUBLIC_RESOLVERS


def _is_referral(response) -> bool:
    """RFC 2308 2.2: NS records without an SOA in authority are not a NODATA."""
    types = {rrset.rdtype for rrset in response.authority}
    return dns.rdatatype.NS in types and dns.rdatatype.SOA not in types


def _has_soa(response) -> bool:
    return any(rrset.rdtype == dns.rdatatype.SOA for rrset in response.authority)


def _classify(query, response, rdtype) -> tuple[str, tuple[str, ...]]:
    if not query.is_response(response) or response.flags & dns.flags.TC:
        return UNVERIFIED, ()
    rcode = response.rcode()
    if rcode == dns.rcode.SERVFAIL:
        return SERVFAIL, ()
    if rcode == dns.rcode.REFUSED:
        return REFUSED, ()
    if rcode not in (dns.rcode.NOERROR, dns.rcode.NXDOMAIN):
        return UNVERIFIED, ()
    if not response.flags & dns.flags.RA:
        return UNVERIFIED, ()
    chain = response.resolve_chaining()
    if rcode == dns.rcode.NXDOMAIN:
        # A negative answer without an SOA is not strong enough for Guard policy.
        return (UNVERIFIED, ()) if chain.answer or response.answer or not _has_soa(response) else (NXDOMAIN, ())
    if not chain.answer:
        # CNAME-only, unrelated answer data, and empty replies without an SOA
        # are incomplete evidence, not proof that the requested type is absent.
        if response.answer or _is_referral(response) or not _has_soa(response):
            return UNVERIFIED, ()
        return NODATA, ()
    canonical_name = getattr(chain, "canonical_name", query.question[0].name)
    if any(
        rrset.rdtype != dns.rdatatype.CNAME and
        (rrset.name != canonical_name or rrset.rdtype != rdtype)
        for rrset in response.answer
    ):
        return UNVERIFIED, ()
    raw_addresses = [item.address for item in chain.answer if item.rdtype == rdtype]
    if not raw_addresses:
        return UNVERIFIED, ()
    normalized = [_normalize_address(item) for item in raw_addresses]
    if any(item is None for item in normalized):
        return UNVERIFIED, ()
    addresses = tuple(sorted(set(normalized)))
    return (RESOLVED, addresses) if addresses else (UNVERIFIED, ())


def query_resolver(
    domain: str, qtype: str, resolver: str, *, exchange: Exchange | None = None,
    attempts: int = ATTEMPTS, timeout: float = TIMEOUT_SECONDS,
) -> ResolverResult:
    """Ask one resolver for one record type with a bounded number of attempts."""
    if dns is None:
        return ResolverResult(resolver, qtype, UNVERIFIED, 0)
    send = exchange or _exchange
    rdtype = dns.rdatatype.from_text(qtype)
    status, addresses, attempt = UNVERIFIED, (), 0
    for attempt in range(1, max(1, attempts) + 1):
        try:
            query = dns.message.make_query(domain, rdtype)
            status, addresses = _classify(query, send(query, resolver, timeout), rdtype)
        except dns.exception.Timeout:
            status, addresses = TIMEOUT, ()
        except OSError:
            status, addresses = NETWORK_ERROR, ()
        except Exception:  # noqa: BLE001 - malformed data is never accepted
            status, addresses = UNVERIFIED, ()
        if status not in _RETRYABLE:
            break
    return ResolverResult(resolver, qtype, status, attempt, addresses)


def _resolver_group(resolver: str) -> str:
    """Group known alternate IPs of one public recursive DNS service."""
    normalized = _normalize_address(resolver)
    return _RESOLVER_GROUPS.get(normalized or resolver, normalized or resolver)


def _aggregate(results: Iterable[ResolverResult]) -> str:
    """Aggregate resolver outcomes with a strict majority of resolver sources.

    Alternate addresses of the same known public DNS service count as one
    source (for example, 8.8.4.4 and 8.8.8.8 are both Google Public DNS).
    A strict majority of distinct sources is required. With one explicitly
    supplied resolver, its single response remains usable for focused callers;
    production resolver discovery always requires at least two endpoints.

    Within one source, valid outcomes must agree. A minority of exhausted
    TIMEOUT/NETWORK_ERROR responses may be tolerated when another endpoint in
    that same source succeeded. SERVFAIL, REFUSED, malformed responses, and
    conflicting positive/negative outcomes remain fail-closed.

    When the quorum agrees on RESOLVED, canonical address sets from every
    successful RESOLVED response are unioned by :func:`lookup`; equal RRsets
    are not required because CDN, anycast and GeoDNS commonly return different
    valid addresses from different resolver regions. Every observed address
    is retained for matching IPv4/IPv6 RU-zone overlap checks, including when
    the final status is UNVERIFIED.

    NODATA and NXDOMAIN require the same strict-majority quorum independently
    for each record type. A NODATA result for only one family is normal when
    the other family resolves; both families NODATA is a no-address warning.
    """
    rows = tuple(results)
    if not rows:
        return UNVERIFIED

    # Preserve a unanimous diagnostic failure class for callers and reports.
    # It is still incomplete at the domain level, but must not be collapsed
    # into a generic UNVERIFIED before operator diagnostics can explain why.
    unanimous = {item.status for item in rows}
    if len(unanimous) == 1:
        only = next(iter(unanimous))
        if only in {SERVFAIL, REFUSED, TIMEOUT, NETWORK_ERROR, UNVERIFIED}:
            return only

    grouped: dict[str, list[ResolverResult]] = {}
    for item in rows:
        grouped.setdefault(_resolver_group(item.resolver), []).append(item)

    # Multiple aliases of one provider are not independent corroboration.
    # Preserve single-resolver test/API use, but never claim a quorum from
    # multiple endpoints that are known to share one public DNS service.
    if len(grouped) == 1 and len(rows) > 1:
        return UNVERIFIED

    quorum = len(grouped) // 2 + 1
    source_outcomes: list[str] = []
    allowed = {RESOLVED, NODATA, NXDOMAIN, TIMEOUT, NETWORK_ERROR}

    for source_rows in grouped.values():
        if any(item.status not in allowed for item in source_rows):
            return UNVERIFIED

        valid = [item for item in source_rows if item.status in {RESOLVED, NODATA, NXDOMAIN}]
        if not valid:
            continue

        statuses = {item.status for item in valid}
        if len(statuses) != 1:
            return UNVERIFIED

        status = next(iter(statuses))
        if status == RESOLVED and any(not item.addresses for item in valid):
            return UNVERIFIED
        source_outcomes.append(status)

    if len(source_outcomes) < quorum or len(set(source_outcomes)) != 1:
        return UNVERIFIED

    return source_outcomes[0]

def _final_status(a_status: str, aaaa_status: str) -> str:
    pair = {a_status, aaaa_status}
    if pair <= {RESOLVED, NODATA}:
        return RESOLVED if RESOLVED in pair else NODATA
    if pair == {NXDOMAIN}:
        return NXDOMAIN
    return UNVERIFIED


def lookup(
    domain: str, *, resolvers: Iterable[str] | None = None,
    exchange: Exchange | None = None, attempts: int = ATTEMPTS,
    timeout: float = TIMEOUT_SECONDS,
) -> DomainReport:
    selected = tuple(resolvers) if resolvers is not None else configured_resolvers()
    results = tuple(
        query_resolver(domain, qtype, resolver, exchange=exchange,
                       attempts=attempts, timeout=timeout)
        for qtype in ("A", "AAAA") for resolver in selected
    )
    per_type = {}
    addresses_by_version = {4: set(), 6: set()}
    for qtype in ("A", "AAAA"):
        rows = [item for item in results if item.qtype == qtype]
        per_type[qtype] = _aggregate(rows) if rows else UNVERIFIED
        for item in rows:
            for address in item.addresses:
                parsed = ipaddress.ip_address(address)
                addresses_by_version[parsed.version].add(str(parsed))
    return DomainReport(
        domain=domain,
        a_status=per_type["A"],
        aaaa_status=per_type["AAAA"],
        ipv4=tuple(sorted(addresses_by_version[4])),
        ipv6=tuple(sorted(addresses_by_version[6])),
        status=_final_status(per_type["A"], per_type["AAAA"]),
        resolver_results=results,
    )


def lookup_many(domains: Iterable[str], lookup_fn: Callable[[str], DomainReport]) -> dict:
    """Run independent domain lookups concurrently; bounded by per-query limits."""
    names = tuple(domains)
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip(names, pool.map(lookup_fn, names)))
