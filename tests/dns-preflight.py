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

# Same status but different complete RRsets is not consensus; retain the union
# only for diagnostic overlap reporting.
divergent = look({ONE: ["198.18.0.1"], TWO: ["198.18.0.2"]})
assert divergent.a_status == "UNVERIFIED" and not divergent.complete
assert divergent.ipv4 == ("198.18.0.1", "198.18.0.2")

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

# Any resolver timeout or transport failure makes consensus incomplete,
# even when another resolver returns a positive or negative answer.
report = look({ONE: "timeout", TWO: ["198.18.0.9"]})
assert report.status == "UNVERIFIED" and not report.complete
assert report.ipv4 == ("198.18.0.9",)
assert look({ONE: "network", TWO: "nxdomain"}).status == "UNVERIFIED"
assert look({ONE: "timeout", TWO: "timeout"}).status == "UNVERIFIED"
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

with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "192.0.2.7, bad, 192.0.2.7,2001:db8::7"}):
    assert dp.configured_resolvers() == ("192.0.2.7", "2001:db8::7")
with patch.dict(os.environ, {"SD_DNS_RESOLVERS": "bad, also-not-an-ip"}):
    assert dp.configured_resolvers() == ()
    empty = dp.lookup("example.test")
    assert empty.status == "UNVERIFIED" and not empty.complete
    assert empty.a_status == empty.aaaa_status == "UNVERIFIED"
    assert empty.resolver_results == ()
assert dp.lookup("example.test", resolvers=()).status == "UNVERIFIED"
with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"SD_DNS_RESOLVERS": ""}):
    conf = Path(temp) / "resolv.conf"
    conf.write_text("search x\nnameserver 127.0.0.53\nnameserver junk\n", encoding="utf-8")
    assert dp.configured_resolvers(conf) == ("127.0.0.53", "1.1.1.1", "8.8.8.8")

# Server Guard integration: every ALLOW domain survives and incompleteness is visible.
source = sg.load_guard_source(sg.DEFAULT_SOURCE_FILE)
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    zone = root / "ru.zone"
    zone.write_text("".join(f"100.64.{i // 256}.{i % 256}/32\n" for i in range(1100)), encoding="utf-8")
    zone6 = root / "ru6.zone"
    zone6.write_text("".join(f"2001:db8:{i:x}::/48\n" for i in range(1, 1101)), encoding="utf-8")
    bad = source.allow_domains[0]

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

    # AAAA without the IPv6 snapshot stays fail-closed.
    try:
        sg.validate_allow_domains(source.allow_domains, sg.load_ru_zone(zone), resolver=resolver)
    except sg.ServerGuardError as exc:
        assert "AAAA" in str(exc)
    else:
        raise AssertionError("missing IPv6 zone must not be ignored")

print("dns preflight tests passed.")
