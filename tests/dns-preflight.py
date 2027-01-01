#!/usr/bin/env python3
"""Offline DNS classification tests over real dnspython messages; no network."""
from __future__ import annotations

import io
import ipaddress
import os
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import dns.exception
import dns.flags
import dns.message
import dns.rcode
import dns.rdatatype
import dns.rrset

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import dns_preflight as dp  # noqa: E402
from routing import server_guard as sg  # noqa: E402

calls: list[tuple[str, str, str]] = []


def server(behaviour):
    """behaviour[(resolver, qtype)] or behaviour[resolver] -> answer spec."""
    def exchange(query, resolver, timeout):
        question = query.question[0]
        qtype = dns.rdatatype.to_text(question.rdtype)
        calls.append((resolver, qtype, str(question.name)))
        spec = behaviour.get((resolver, qtype), behaviour.get(resolver, "nodata"))
        if spec == "timeout":
            raise dns.exception.Timeout()
        if spec == "network":
            raise OSError("unreachable")
        if spec == "malformed":
            raise dns.message.ShortHeader()
        response = dns.message.make_response(query)
        response.flags |= dns.flags.RA
        if spec == "truncated":
            response.flags |= dns.flags.TC
        elif spec == "referral":
            response.flags &= ~dns.flags.RA
        elif spec in ("servfail", "refused", "nxdomain", "notimp"):
            response.set_rcode(dns.rcode.from_text(spec.upper()))
        elif spec != "nodata":
            matching = [a for a in spec if (ipaddress.ip_address(a).version == 4) == (qtype == "A")]
            if matching:
                rrset = dns.rrset.from_text(question.name, 60, "IN", qtype, *matching)
                response.find_rrset(response.answer, question.name, question.rdclass,
                                    question.rdtype, create=True).update(rrset)
            else:
                response.authority.append(dns.rrset.from_text(
                    question.name, 60, "IN", "SOA",
                    "ns1.example.test. host.example.test. 1 2 3 4 5",
                ))
        if spec in ("nxdomain", "nodata"):
            response.authority.append(dns.rrset.from_text(
                question.name, 60, "IN", "SOA",
                "ns1.example.test. host.example.test. 1 2 3 4 5",
            ))
        # Round-trip through the wire format, as a real exchange does.
        return dns.message.from_wire(response.to_wire())
    return exchange


def look(behaviour, resolvers=("192.0.2.1", "192.0.2.2")):
    calls.clear()
    return dp.lookup("example.test", resolvers=resolvers, exchange=server(behaviour))


ONE, TWO = "192.0.2.1", "192.0.2.2"

# Matching dual-stack RRsets from every resolver establish consensus.
report = look({ONE: ["198.18.0.1", "2001:0DB8::0001"], TWO: ["198.18.0.1", "2001:db8::1"]})
assert (report.a_status, report.aaaa_status, report.status) == ("RESOLVED",) * 3
assert report.ipv4 == ("198.18.0.1",) and report.ipv6 == ("2001:db8::1",)
assert report.complete and len(report.resolver_results) == 4
assert {r.resolver for r in report.resolver_results} == {ONE, TWO}

# Different positive RRsets are normal for CDN/GeoDNS. All resolver
# observations are retained as a canonical union and establish RESOLVED.
divergent = look({ONE: ["198.18.0.1"], TWO: ["198.18.0.2"]})
assert divergent.a_status == "RESOLVED" and divergent.complete
assert divergent.ipv4 == ("198.18.0.1", "198.18.0.2")
assert divergent.status == "RESOLVED"

for spec, status in (("nxdomain", "NXDOMAIN"), ("nodata", "NODATA")):
    report = look({ONE: spec, TWO: spec})
    assert (report.status, report.complete) == (status, True), report

# Temporary failures keep their own class and are never a missing name.
for spec, status, attempts in (
    ("servfail", "SERVFAIL", 2), ("refused", "REFUSED", 1),
    ("timeout", "TIMEOUT", 2), ("network", "NETWORK_ERROR", 2),
    ("malformed", "UNVERIFIED", 1), ("truncated", "UNVERIFIED", 1),
    ("referral", "UNVERIFIED", 1), ("notimp", "UNVERIFIED", 1),
):
    report = look({ONE: spec, TWO: spec})
    assert (report.a_status, report.aaaa_status) == (status, status), (spec, report)
    assert report.status == "UNVERIFIED" and not report.complete
    assert not report.ipv4 and not report.ipv6
    assert [r.attempts for r in report.resolver_results] == [attempts] * 4
    assert len(calls) == 4 * attempts, "retries must be bounded"

# With only two configured resolvers, one transient failure cannot form a
# quorum. Positive addresses remain available for RU-zone diagnostics.
report = look({ONE: "timeout", TWO: ["198.18.0.9"]})
assert report.status == "UNVERIFIED" and not report.complete
assert report.ipv4 == ("198.18.0.9",)
assert look({ONE: "network", TWO: "nxdomain"}).status == "UNVERIFIED"
assert look({ONE: "timeout", TWO: "timeout"}).status == "UNVERIFIED"

# With three resolvers, a strict majority of two valid outcomes can outvote
# one exhausted transient transport failure. Divergent positive RRsets are
# unioned; NODATA/NXDOMAIN are independently quorum-checked per record type.
THREE = "192.0.2.3"
quorum_positive = look({
    ONE: ["198.18.0.10", "2001:db8::10"],
    TWO: ["198.18.0.11", "2001:db8::11"],
    THREE: "timeout",
}, resolvers=(ONE, TWO, THREE))
assert (quorum_positive.a_status, quorum_positive.aaaa_status, quorum_positive.status) == (
    "RESOLVED", "RESOLVED", "RESOLVED"
), quorum_positive
assert quorum_positive.ipv4 == ("198.18.0.10", "198.18.0.11")
assert quorum_positive.ipv6 == ("2001:db8::10", "2001:db8::11")
assert [r.attempts for r in quorum_positive.resolver_results if r.resolver == THREE] == [2, 2]

quorum_nodata = look({
    ONE: "nodata", TWO: "nodata", THREE: "timeout",
}, resolvers=(ONE, TWO, THREE))
assert (quorum_nodata.a_status, quorum_nodata.aaaa_status, quorum_nodata.status) == (
    "NODATA", "NODATA", "NODATA"
), quorum_nodata

quorum_nxdomain = look({
    ONE: "nxdomain", TWO: "nxdomain", THREE: "timeout",
}, resolvers=(ONE, TWO, THREE))
assert quorum_nxdomain.status == "NXDOMAIN", quorum_nxdomain

# A strict majority is not enough to hide a semantic DNS failure or a
# contradictory successful response.
assert look({
    ONE: ["198.18.0.10"], TWO: ["198.18.0.11"], THREE: "servfail",
}, resolvers=(ONE, TWO, THREE)).status == "UNVERIFIED"
assert look({
    ONE: ["198.18.0.10"], TWO: "nodata", THREE: "timeout",
}, resolvers=(ONE, TWO, THREE)).status == "UNVERIFIED"
assert look({
    ONE: "timeout", TWO: "network", THREE: ["198.18.0.10"],
}, resolvers=(ONE, TWO, THREE)).status == "UNVERIFIED"

# Known alternate addresses of one provider are one quorum source. Two Google
# endpoints must not outvote a failed Cloudflare endpoint; one Google endpoint
# plus Cloudflare can corroborate a transient failure at the other Google IP.
GOOGLE_A, GOOGLE_B, CLOUDFLARE = "8.8.4.4", "8.8.8.8", "1.1.1.1"
same_provider_only = look({
    GOOGLE_A: ["198.18.0.20"], GOOGLE_B: ["198.18.0.21"], CLOUDFLARE: "timeout",
}, resolvers=(GOOGLE_A, GOOGLE_B, CLOUDFLARE))
assert same_provider_only.status == "UNVERIFIED", same_provider_only

provider_quorum = look({
    GOOGLE_A: ["198.18.0.20"], GOOGLE_B: "timeout", CLOUDFLARE: ["198.18.0.21"],
}, resolvers=(GOOGLE_A, GOOGLE_B, CLOUDFLARE))
assert provider_quorum.a_status == "RESOLVED" and provider_quorum.status == "RESOLVED", provider_quorum
assert provider_quorum.ipv4 == ("198.18.0.20", "198.18.0.21")
# A positive answer conflicts with either negative outcome from another resolver.
# The positive addresses must remain available for RU-zone overlap diagnostics.
for negative in ("nxdomain", "nodata"):
    conflict = look({ONE: negative, TWO: ["198.18.0.8", "2001:db8::8"]})
    assert conflict.status == "UNVERIFIED", (negative, conflict)
    assert conflict.a_status == "UNVERIFIED" and conflict.aaaa_status == "UNVERIFIED"
    assert conflict.ipv4 == ("198.18.0.8",), conflict.ipv4
    assert conflict.ipv6 == ("2001:db8::8",), conflict.ipv6
    assert not conflict.complete

# No failed or unusable reply allows a verified positive consensus.
for failure in ("servfail", "refused", "timeout", "network", "truncated", "malformed"):
    partial_consensus = look({ONE: ["198.18.0.6"], TWO: failure, (ONE, "AAAA"): "nodata"})
    assert partial_consensus.a_status == "UNVERIFIED" and not partial_consensus.complete, (failure, partial_consensus)
    assert partial_consensus.ipv4 == ("198.18.0.6",), partial_consensus

# A server-side failure contradicts a negative answer.
for failure in ("servfail", "refused"):
    for negative in ("nxdomain", "nodata"):
        assert look({ONE: failure, TWO: negative}).status == "UNVERIFIED"
# Irreconcilable answers stay unverified but keep the addresses for overlap checks.
conflict = look({ONE: "nxdomain", TWO: ["198.18.0.3"]})
assert conflict.status == "UNVERIFIED" and conflict.ipv4 == ("198.18.0.3",)
assert look({ONE: "nxdomain", TWO: "nodata"}).status == "UNVERIFIED"
partial = look({(ONE, "AAAA"): "servfail", (TWO, "AAAA"): "servfail", ONE: ["198.18.0.4"], TWO: ["198.18.0.4"]})
assert (partial.a_status, partial.aaaa_status, partial.status) == ("RESOLVED", "SERVFAIL", "UNVERIFIED")

# Missing client library is UNVERIFIED, not success.
with patch.object(dp, "dns", None):
    assert dp.lookup("example.test", resolvers=(ONE,)).status == "UNVERIFIED"

with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "192.0.2.7, 192.0.2.7,2001:db8::7"}):
    assert dp.configured_resolvers() == ("192.0.2.7", "2001:db8::7")
with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "192.0.2.7, bad, 2001:db8::7"}):
    assert dp.configured_resolvers() == ()
with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "192.0.2.7"}):
    assert dp.configured_resolvers() == ()
with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "192.0.2.7,192.0.2.7"}):
    assert dp.configured_resolvers() == ()
with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "bad, also-not-an-ip"}):
    assert dp.configured_resolvers() == ()
    empty = dp.lookup("example.test")
    assert empty.status == "UNVERIFIED" and not empty.complete
    assert empty.a_status == empty.aaaa_status == "UNVERIFIED"
    assert empty.resolver_results == ()
assert dp.lookup("example.test", resolvers=()).status == "UNVERIFIED"
with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"SD_DNS_RESOLVERS": ""}):
    conf, uplink = Path(temp) / "resolv.conf", Path(temp) / "uplink.conf"
    public = ("1.1.1.1", "8.8.8.8", "9.9.9.9")

    def discover(main: str | None, resolved: str | None = None):
        for path, servers in ((conf, main), (uplink, resolved)):
            path.unlink(missing_ok=True)
            if servers is not None:
                path.write_text("search x\n# c\n" + "".join(f"nameserver {s}\n" for s in servers.split()), encoding="utf-8")
        return dp.configured_resolvers(conf, uplink)

    # A systemd stub is replaced by the upstreams behind it, IPv4 and IPv6.
    assert discover("127.0.0.53", "192.0.2.10 2001:0DB8::0010") == ("192.0.2.10", "2001:db8::10", *public)
    # A plain resolv.conf is used directly; the uplink file is not consulted.
    assert discover("192.0.2.11 2001:db8::11", "192.0.2.99") == ("192.0.2.11", "2001:db8::11", *public)
    # No systemd-resolved, or only stubs everywhere: public resolvers only.
    for stubs in ("127.0.0.53", "127.0.0.54 127.0.1.1 ::1 ::ffff:127.0.0.53 0.0.0.0 ::"):
        assert discover(stubs) == public
        assert discover(stubs, stubs) == public
    assert discover(None) == public
    assert discover("") == public
    assert discover("junk dns.example.test fe80::1 224.0.0.1") == public
    # Defaults span three independent public resolver operators, not aliases
    # of Google Public DNS counted as separate votes.
    assert {dp._resolver_group(item) for item in public} == {
        "cloudflare-dns", "google-public-dns", "quad9-dns"
    }
    assert discover("fe80::1%eth0") == ("fe80::1%eth0", *public)
    # Duplicates and public addresses neither repeat nor take upstream slots.
    assert discover("8.8.8.8 192.0.2.1 ::ffff:192.0.2.1 192.0.2.2 192.0.2.3 192.0.2.4") == (
        "192.0.2.1", "192.0.2.2", *public)
    # The explicit override wins over both files and keeps explicit choices.
    discover("192.0.2.11", "192.0.2.12")
    for value, expected in (
        ("127.0.0.53,127.0.0.54,::ffff:127.0.0.53", ()),
        ("127.0.0.1, dns.example.test", ()),
        (",".join(f"192.0.2.{i}" for i in range(1, 9)), tuple(f"192.0.2.{i}" for i in range(1, 6))),
    ):
        with patch.dict(os.environ, {"SD_DNS_RESOLVERS": value}):
            assert dp.configured_resolvers(conf, uplink) == expected, value
    # lookup() queries exactly the selected resolvers, once per record type.
    selected = discover("127.0.0.53", "192.0.2.10")
    with patch.object(dp, "configured_resolvers", return_value=selected):
        calls.clear()
        dp.lookup("example.test", exchange=server({}))
    assert [(r, q) for r, q, _ in calls] == [(r, q) for q in ("A", "AAAA") for r in selected]

# Partially overlapping CDN RRsets are also valid: the full union is kept.
overlapping = look({ONE: ["198.18.0.1", "198.18.0.2"], TWO: ["198.18.0.2", "198.18.0.3"]})
assert (overlapping.a_status, overlapping.status, overlapping.complete) == ("RESOLVED", "RESOLVED", True)
assert overlapping.ipv4 == ("198.18.0.1", "198.18.0.2", "198.18.0.3")
assert {r.status for r in overlapping.resolver_results if r.qtype == "A"} == {"RESOLVED"}
# One address family may be absent.
for address, pair in (("198.18.0.1", ("RESOLVED", "NODATA")), ("2001:db8::1", ("NODATA", "RESOLVED"))):
    single = look({ONE: [address], TWO: [address]})
    assert (single.a_status, single.aaaa_status, single.status) == (*pair, "RESOLVED")
# Different failures on different resolvers stay unverified.
assert look({ONE: "servfail", TWO: "timeout"}).status == "UNVERIFIED"
assert len(calls) == 8


def with_authority(records, resolver_server):
    """Add authority records to every reply of an offline exchange."""
    def exchange(query, resolver, timeout):
        response = resolver_server(query, resolver, timeout)
        response.authority.clear()
        name = query.question[0].name
        for rdtype, value in records:
            rrset = dns.rrset.from_text(name, 60, "IN", rdtype, value)
            response.authority.append(rrset)
        return dns.message.from_wire(response.to_wire())
    return exchange


ns = ("NS", "ns1.example.test.")
soa = ("SOA", "ns1.example.test. host.example.test. 1 2 3 4 5")
for records, status in (((ns,), "UNVERIFIED"), ((soa,), "NODATA"), ((soa, ns), "NODATA")):
    report = dp.lookup("example.test", resolvers=(ONE,), exchange=with_authority(records, server({})))
    assert (report.a_status, report.status) == (status, status), (records, report)

# NXDOMAIN without an SOA is not accepted as a verified missing apex.
def bare_nxdomain(query, resolver, timeout):
    response = server({ONE: "nxdomain"})(query, resolver, timeout)
    response.authority.clear()
    return response

assert dp.lookup("example.test", resolvers=(ONE,), exchange=bare_nxdomain).status == "UNVERIFIED"

# CNAME-only and unrelated answer RRsets are incomplete evidence, not NODATA.
def cname_only(query, resolver, timeout):
    response = dns.message.make_response(query)
    response.flags |= dns.flags.RA
    response.answer.append(dns.rrset.from_text(
        query.question[0].name, 60, "IN", "CNAME", "target.example.test."
    ))
    return dns.message.from_wire(response.to_wire())


def foreign_answer(query, resolver, timeout):
    response = dns.message.make_response(query)
    response.flags |= dns.flags.RA
    qtype = dns.rdatatype.to_text(query.question[0].rdtype)
    address = "198.18.0.99" if qtype == "A" else "2001:db8::99"
    response.answer.append(dns.rrset.from_text(
        "unrelated.example.test.", 60, "IN", qtype, address
    ))
    return dns.message.from_wire(response.to_wire())


assert dp.lookup("example.test", resolvers=(ONE,), exchange=cname_only).status == "UNVERIFIED"
assert dp.lookup("example.test", resolvers=(ONE,), exchange=foreign_answer).status == "UNVERIFIED"

# Unspecified and multicast answers are rejected; IPv4-mapped AAAA is normalized to IPv4.
for address in ("0.0.0.0", "224.0.0.1", "::", "ff02::1"):
    assert dp.lookup(
        "example.test", resolvers=(ONE, TWO), exchange=server({ONE: [address], TWO: [address]})
    ).status == "UNVERIFIED", address

mapped = dp.lookup(
    "example.test", resolvers=(ONE, TWO),
    exchange=server({
        (ONE, "A"): "nodata", (TWO, "A"): "nodata",
        ONE: ["::ffff:198.18.0.5"], TWO: ["::ffff:198.18.0.5"],
    }),
)
assert mapped.status == "RESOLVED"
assert mapped.ipv4 == ("198.18.0.5",) and mapped.ipv6 == ()

# A transient failure that recovers within the retry limit is verified.
flaky_calls: list[str] = []


def flaky(query, resolver, timeout):
    flaky_calls.append(resolver)
    if len(flaky_calls) == 1:
        raise dns.exception.Timeout()
    return server({ONE: ["198.18.0.1"]})(query, resolver, timeout)


recovered = dp.lookup("example.test", resolvers=(ONE,), exchange=flaky)
assert recovered.status == "RESOLVED" and [r.attempts for r in recovered.resolver_results] == [2, 1]
assert len(flaky_calls) == 3

# Server Guard integration: every ALLOW domain survives and incompleteness is visible.
source = sg.load_guard_source(sg.DEFAULT_SOURCE_FILE)
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    zone.write_text("".join(f"100.64.{i // 256}.{i % 256}/32\n" for i in range(1100)), encoding="utf-8")
    zone6 = root / "ru6.zone"
    zone6.write_text("".join(f"2001:db8:{i:x}::/48\n" for i in range(1, 1101)), encoding="utf-8")
    bad = source.allow_domains[0]

    # Every positive address from every resolver is checked against the
    # matching RU-zone, even when CDN/GeoDNS RRsets differ.
    def cdn_resolver(domain):
        return dp.lookup(
            domain,
            resolvers=(ONE, TWO, THREE),
            exchange=server({
                ONE: ["100.64.0.1", "2001:db8:1::5"],
                TWO: ["198.18.0.2", "2001:db8:ffff::5"],
                THREE: "timeout",
            }),
        )

    cdn_resolution = sg.validate_allow_domains(
        source.allow_domains, sg.load_ru_zone(zone),
        resolver=cdn_resolver, ipv6_zone=sg.load_ru_ipv6_zone(zone6),
    )
    assert cdn_resolution.domain_count == len(source.allow_domains)
    assert cdn_resolution.address_count == len(source.allow_domains) * 4
    assert cdn_resolution.ipv4_address_count == len(source.allow_domains) * 2
    assert cdn_resolution.ipv6_address_count == len(source.allow_domains) * 2
    assert all(report.complete and report.status == "RESOLVED" for report in cdn_resolution.dns_reports)
    assert len(cdn_resolution.ru_zone_overlaps) == len(source.allow_domains) * 2
    assert all(item[1] == "100.64.0.1" or item[1] == "2001:db8:1::5"
               for item in cdn_resolution.ru_zone_overlaps)
    assert all(
        "198.18.0.2" in row[2] and "2001:db8:ffff::5" in row[2]
        for row in cdn_resolution.domain_diagnostics
    )

    def resolver(domain):
        spec = "servfail" if domain == bad else ["100.64.0.1", "2001:db8:1::5"]
        return dp.lookup(domain, resolvers=(ONE,), exchange=server({ONE: spec}))

    result = sg.inspect_manual_allowlist(sg.DEFAULT_SOURCE_FILE, zone, zone6, resolver=resolver)
    preflight = result["allow_dns_preflight"]
    assert preflight["result"] == "unverified" and preflight["complete"] is False
    assert preflight["unverified_domains"] == [bad]
    assert preflight["status_counts"] == {"RESOLVED": 15, "NXDOMAIN": 0, "NODATA": 0, "UNVERIFIED": 1}
    assert [row["domain"] for row in preflight["domain_reports"]] == list(source.allow_domains)
    row = preflight["domain_reports"][1]
    assert row["ipv4_overlaps"] == ["100.64.0.1"] and row["ipv6_overlaps"] == ["2001:db8:1::5"]
    failed = preflight["domain_reports"][0]
    assert (failed["a_status"], failed["final_status"], failed["complete"]) == ("SERVFAIL", "UNVERIFIED", False)
    assert preflight["apex_not_found"] == [] and preflight["apex_without_addresses"] == []

    # Whole-name NODATA and NXDOMAIN are separately reported warnings. A
    # single-family NODATA with the other family resolved is not a warning.
    def warning_resolver(domain):
        if domain == source.allow_domains[0]:
            return dp.lookup(domain, resolvers=(ONE, TWO),
                             exchange=server({ONE: "nxdomain", TWO: "nxdomain"}))
        if domain == source.allow_domains[1]:
            return dp.lookup(domain, resolvers=(ONE, TWO),
                             exchange=server({ONE: "nodata", TWO: "nodata"}))
        return dp.lookup(domain, resolvers=(ONE, TWO),
                         exchange=server({ONE: ["198.18.0.10"], TWO: ["198.18.0.11"]}))

    warnings_result = sg.inspect_manual_allowlist(
        sg.DEFAULT_SOURCE_FILE, zone, zone6, resolver=warning_resolver,
    )["allow_dns_preflight"]
    assert warnings_result["result"] == "passed_with_warnings"
    assert warnings_result["status_counts"]["NXDOMAIN"] == 1
    assert warnings_result["status_counts"]["NODATA"] == 1
    assert warnings_result["dns_warnings"] == [
        {"domain": source.allow_domains[0], "status": "NXDOMAIN",
         "a_status": "NXDOMAIN", "aaaa_status": "NXDOMAIN"},
        {"domain": source.allow_domains[1], "status": "NODATA",
         "a_status": "NODATA", "aaaa_status": "NODATA"},
    ]
    assert warnings_result["apex_not_found"] == [source.allow_domains[0]]
    assert warnings_result["apex_without_addresses"] == [source.allow_domains[1]]

    config = {"outbounds": [{"tag": "DIRECT", "protocol": "freedom"}, {"tag": "BLOCK", "protocol": "blackhole"}]}
    allow = sg.build_xray_guard_config(config, source)["routing"]["rules"][0]["domain"]
    assert allow == ["domain:" + d for d in source.allow_domains]

    # The operator sees each incomplete domain before the APPLY prompt.
    with patch.dict(os.environ, {"SD_LANGUAGE": "en"}), redirect_stdout(io.StringIO()) as shown:
        sg._print_unverified_dns(preflight)
    assert shown.getvalue().count("UNVERIFIED for ") == 1 and bad in shown.getvalue()
    assert "A: SERVFAIL, AAAA: SERVFAIL" in shown.getvalue()

    class Terminal(io.StringIO):
        def isatty(self):
            return True

    full = {**preflight, "manual_allow_ru_overlap_count": 0, "manual_allow_ru_overlaps": [],
            "apex_without_addresses_count": 0, "apex_not_found_count": 0}
    # An UNVERIFIED preview is shown and refused before any APPLY prompt.
    screen, errors = Terminal(), io.StringIO()
    with patch.object(sg, "preview_server_ru_guard",
                      return_value={"allow_dns_preflight": full, "plan_fingerprint": "f" * 64}), \
            patch.object(sg, "apply_server_ru_guard") as apply_mock, \
            patch.object(sg, "_read_ascii_confirmation") as prompt_mock, \
            patch.dict(os.environ, {"SD_LANGUAGE": "en"}), patch("sys.stdin", Terminal()), \
            patch("sys.stdout", screen), patch("sys.stderr", errors):
        assert sg.main(["apply", "--profile-name", "x"]) == 1
    assert f"UNVERIFIED for {bad}" in screen.getvalue() and '"result": "unverified"' in screen.getvalue()
    assert "apply is blocked" in errors.getvalue()
    prompt_mock.assert_not_called()
    apply_mock.assert_not_called()

    # The installer's strict preview fails for the same reason.
    with patch.object(sg, "preview_server_ru_guard", return_value={"allow_dns_preflight": full}), \
            patch("sys.stdout", io.StringIO()):
        assert sg.main(["preview", "--profile-name", "x", "--require-verified-dns"]) == 1
        assert sg.main(["preview", "--profile-name", "x"]) == 0

    # The local Node binding check is wired into the CLI apply.
    verified = {**full, "result": "passed", "domain_reports": []}
    with patch.object(sg, "preview_server_ru_guard",
                      return_value={"allow_dns_preflight": verified, "plan_fingerprint": "f" * 64}), \
            patch.object(sg, "apply_server_ru_guard", return_value={}) as apply_mock, \
            patch.object(sg, "_read_ascii_confirmation", return_value=True), \
            patch("sys.stdin", Terminal()), patch("sys.stdout", Terminal()):
        assert sg.main(["apply", "--profile-name", "x", "--expected-profile-name", "Default"]) == 0
    assert callable(apply_mock.call_args.kwargs["revalidate"])
    assert apply_mock.call_args.kwargs["expected_fingerprint"] == "f" * 64

    # apply_server_ru_guard itself: incomplete or conflicting DNS never reaches
    # the Panel write. Different positive CDN RRsets are accepted; an address
    # overlapping RU-zone is retained as a warning because explicit ALLOW rules
    # intentionally precede the later geoip:ru BLOCK rule.
    manifest_before = Path(sg.DEFAULT_SOURCE_FILE).read_bytes()
    for first, second, blocked in (
        (["100.64.0.1"], ["198.18.0.1"], False),
        (["198.18.0.1"], "timeout", True),
        (["198.18.0.1"], "nxdomain", True),
        ("nodata", "nodata", False),
        ("nxdomain", "nxdomain", False),
    ):
        def two(domain, first=first, second=second):
            special = domain == bad
            behaviour = {ONE: first if special else ["198.18.0.1"], TWO: second if special else ["198.18.0.1"]}
            return dp.lookup(domain, resolvers=(ONE, TWO), exchange=server(behaviour))

        resolution = sg.validate_allow_domains(source.allow_domains, sg.load_ru_zone(zone), resolver=two)
        if first == ["100.64.0.1"]:
            assert [row[:2] for row in resolution.ru_zone_overlaps] == [(bad, "100.64.0.1")]

        class Plan:
            allow_resolution = resolution
            fingerprint = "f" * 64

        with patch.object(sg, "_load_panel_credentials"), patch.object(sg, "build_guard_plan", return_value=Plan()), \
                patch.object(sg, "_apply_plan", return_value={}) as write:
            try:
                sg.apply_server_ru_guard("x", zone, confirmed=True, expected_fingerprint="f" * 64)
            except sg.ServerGuardError as exc:
                assert blocked and bad in str(exc), exc
            else:
                assert not blocked, (first, second)
        assert write.call_count == (0 if blocked else 1)
        assert sg.build_xray_guard_config(config, source)["routing"]["rules"][0]["domain"] == allow
    assert Path(sg.DEFAULT_SOURCE_FILE).read_bytes() == manifest_before

    # AAAA without the IPv6 snapshot stays fail-closed.
    try:
        sg.validate_allow_domains(source.allow_domains, sg.load_ru_zone(zone), resolver=resolver)
    except sg.ServerGuardError as exc:
        assert "AAAA" in str(exc)
    else:
        raise AssertionError("missing IPv6 zone must not be ignored")

    # One verified positive domain plus one authoritative negative remains a warning.
    def one_missing(domain):
        if domain == bad:
            return dp.lookup(domain, resolvers=(ONE, TWO),
                             exchange=server({ONE: "nxdomain", TWO: "nxdomain"}))
        return dp.lookup(domain, resolvers=(ONE, TWO),
                         exchange=server({
                             ONE: ["198.18.0.10", "2001:db8::10"],
                             TWO: ["198.18.0.10", "2001:db8::10"],
                         }))
    partial_negative = sg.validate_allow_domains(
        source.allow_domains, sg.load_ru_zone(zone), resolver=one_missing,
        ipv6_zone=sg.load_ru_ipv6_zone(zone6),
    )
    assert partial_negative.address_count > 0
    assert sg._dns_result(partial_negative) == "passed_with_warnings"
    sg._require_verified_dns(partial_negative)

    # If every ALLOW domain is NXDOMAIN, there are no IPs to validate: fail closed.
    def all_missing(domain):
        return dp.lookup(domain, resolvers=(ONE, TWO),
                         exchange=server({ONE: "nxdomain", TWO: "nxdomain"}))
    all_negative = sg.validate_allow_domains(
        source.allow_domains, sg.load_ru_zone(zone), resolver=all_missing,
        ipv6_zone=sg.load_ru_ipv6_zone(zone6),
    )
    assert all_negative.address_count == 0
    assert sg._dns_result(all_negative) == "unverified"
    try:
        sg._require_verified_dns(all_negative)
    except sg.ServerGuardError as exc:
        assert "UNVERIFIED" in str(exc)
    else:
        raise AssertionError("all-negative ALLOW list must block Server Guard apply")

print("dns preflight tests passed.")
