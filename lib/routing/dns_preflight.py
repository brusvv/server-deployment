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

PUBLIC_RESOLVERS = ("1.1.1.1", "8.8.8.8")
MAX_RESOLVERS = 5
ATTEMPTS = 2
TIMEOUT_SECONDS = 2.0
_RETRYABLE = frozenset({SERVFAIL, TIMEOUT, NETWORK_ERROR})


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


def configured_resolvers(resolv_conf: str | Path = "/etc/resolv.conf") -> tuple[str, ...]:
    """SD_DNS_RESOLVERS (comma separated IPs), else system nameservers plus public ones."""
    override = os.environ.get("SD_DNS_RESOLVERS", "").strip()
    if override:
        candidates = [item.strip() for item in override.split(",")]
    else:
        candidates = []
        try:
            lines = Path(resolv_conf).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            fields = line.split()
            if len(fields) >= 2 and fields[0] == "nameserver":
                candidates.append(fields[1])
        candidates = candidates[:MAX_RESOLVERS - len(PUBLIC_RESOLVERS)]
        candidates.extend(PUBLIC_RESOLVERS)
    selected: list[str] = []
    for item in candidates:
        try:
            address = str(ipaddress.ip_address(item))
        except ValueError:
            continue
        if address not in selected:
            selected.append(address)
    return tuple(selected[:MAX_RESOLVERS])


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
    # A referral or a non-recursive answer proves nothing about the name.
    if not response.flags & dns.flags.RA:
        return UNVERIFIED, ()
    chain = response.resolve_chaining()
    if rcode == dns.rcode.NXDOMAIN:
        return (UNVERIFIED, ()) if chain.answer else (NXDOMAIN, ())
    if not chain.answer:
        return NODATA, ()
    addresses = sorted({
        str(ipaddress.ip_address(item.address)) for item in chain.answer
        if item.rdtype == rdtype
    })
    return (RESOLVED, tuple(addresses)) if addresses else (UNVERIFIED, ())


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


def _aggregate(results: Iterable[ResolverResult]) -> str:
    statuses = {item.status for item in results}
    if not statuses:
        return UNVERIFIED
    positive = RESOLVED in statuses
    negatives = statuses & {NXDOMAIN, NODATA}
    if positive:
        # Any negative answer (NXDOMAIN or NODATA) conflicts with a positive
        # answer from another resolver; keep the positive addresses for overlap
        # diagnostics, but never classify the consensus as verified.
        # A resolver that failed or sent an unusable reply leaves the consensus
        # incomplete; only an unreachable resolver is tolerated.
        if negatives or statuses & {SERVFAIL, REFUSED, UNVERIFIED}:
            return UNVERIFIED
        return RESOLVED
    if negatives:
        # A server-side failure elsewhere contradicts a negative answer; an
        # unreachable resolver does not.
        if len(negatives) == 1 and not statuses & {SERVFAIL, REFUSED, UNVERIFIED}:
            return next(iter(negatives))
        return UNVERIFIED
    return next(iter(statuses)) if len(statuses) == 1 else UNVERIFIED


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
    addresses = {}
    for qtype in ("A", "AAAA"):
        rows = [item for item in results if item.qtype == qtype]
        per_type[qtype] = _aggregate(rows) if rows else UNVERIFIED
        addresses[qtype] = tuple(sorted({a for item in rows for a in item.addresses}))
    return DomainReport(
        domain=domain,
        a_status=per_type["A"],
        aaaa_status=per_type["AAAA"],
        ipv4=addresses["A"],
        ipv6=addresses["AAAA"],
        status=_final_status(per_type["A"], per_type["AAAA"]),
        resolver_results=results,
    )


def lookup_many(domains: Iterable[str], lookup_fn: Callable[[str], DomainReport]) -> dict:
    """Run independent domain lookups concurrently; bounded by per-query limits."""
    names = tuple(domains)
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(zip(names, pool.map(lookup_fn, names)))
