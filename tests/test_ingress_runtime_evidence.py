#!/usr/bin/env python3
"""Regression tests for MTProxyL runtime evidence mapping."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import unittest

from lib.ingress.runtime_evidence import assess_mtproxyl_runtime_report

BINDING = {"path": "/tmp/haproxy.cfg", "sha256": "a" * 64}


def report(checks):
    counts = {level: sum(c["level"] == level for c in checks) for level in ("PASS", "WARN", "BLOCK")}
    status = "BLOCKED" if counts["BLOCK"] else "READY WITH WARNINGS" if counts["WARN"] else "READY"
    return {
        "schema_version": 2,
        "inspector": "mtproxyl.runtime.inspect",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_binding": dict(BINDING),
        "status": status,
        "counts": counts,
        "checks": checks,
    }


def assess(candidate, expected=BINDING):
    return assess_mtproxyl_runtime_report(candidate, expected_config_binding=expected)


class RuntimeEvidenceTests(unittest.TestCase):
    def test_maps_syntax_and_all_loopback_tcp_probes(self):
        result = assess(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "PASS", "label": "backend TCP xray 127.0.0.1:1443", "detail": "connected"},
        ]))
        self.assertTrue(result["valid"])
        self.assertTrue(result["applicable"])
        self.assertEqual(result["freshness"], "FRESH")
        self.assertEqual(result["config_binding_status"], "MATCH")
        self.assertEqual(result["capabilities"]["configuration_validity"], "PASS")
        self.assertEqual(result["capabilities"]["backend_readiness"], "PASS")
        self.assertEqual(result["capabilities"]["proxy_protocol_compatibility"], "UNKNOWN")
        self.assertEqual(result["capabilities"]["traffic_acceptance"], "UNKNOWN")

    def test_static_proxy_directive_passes_do_not_prove_receiver_compatibility(self):
        result = assess(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "PASS", "label": "backend TCP xray 127.0.0.1:1443", "detail": "connected"},
            {"level": "PASS", "label": "Xray PROXY sender", "detail": "backend sends PROXY v1"},
            {"level": "PASS", "label": "WEB TLS PROXY receiver", "detail": "accept-proxy configured"},
            {"level": "WARN", "label": "PROXY Protocol negotiation", "detail": "no preamble handshake performed"},
        ]))
        self.assertEqual(result["capabilities"]["configuration_validity"], "PASS")
        self.assertEqual(result["capabilities"]["backend_readiness"], "PASS")
        self.assertEqual(result["capabilities"]["proxy_protocol_compatibility"], "UNKNOWN")
        self.assertEqual(result["capabilities"]["traffic_acceptance"], "UNKNOWN")

    def test_blocked_syntax_and_backend_probe_are_blocked(self):
        result = assess(report([
            {"level": "BLOCK", "label": "HAProxy syntax", "detail": "invalid"},
            {"level": "BLOCK", "label": "backend TCP xray 127.0.0.1:1443", "detail": "refused"},
        ]))
        self.assertEqual(result["capabilities"]["configuration_validity"], "BLOCK")
        self.assertEqual(result["capabilities"]["backend_readiness"], "BLOCK")

    def test_non_loopback_backend_keeps_readiness_unknown(self):
        result = assess(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "WARN", "label": "backend TCP remote 192.0.2.1:443", "detail": "not probed"},
        ]))
        self.assertEqual(result["capabilities"]["backend_readiness"], "UNKNOWN")

    def test_failed_probe_is_not_hidden_by_unprobed_remote_backend(self):
        result = assess(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "BLOCK", "label": "backend TCP xray 127.0.0.1:1443", "detail": "refused"},
            {"level": "WARN", "label": "backend TCP remote 192.0.2.1:443", "detail": "not probed"},
        ]))
        self.assertEqual(result["capabilities"]["backend_readiness"], "BLOCK")

    def test_invalid_identity_schema_and_counts_fail_closed(self):
        valid = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        for mutation in (
            lambda x: x.update(inspector="other.inspector"),
            lambda x: x.update(schema_version=1),
            lambda x: x["counts"].update(PASS=99),
            lambda x: x.update(status="BLOCKED"),
            lambda x: x["checks"][0].update(level="MAYBE"),
        ):
            candidate = copy.deepcopy(valid)
            mutation(candidate)
            result = assess(candidate)
            self.assertFalse(result["valid"])
            self.assertEqual(result["capabilities"]["configuration_validity"], "UNKNOWN")

    def test_stale_report_is_valid_but_never_applied(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        candidate["generated_at"] = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        result = assess(candidate)
        self.assertTrue(result["valid"])
        self.assertFalse(result["applicable"])
        self.assertEqual(result["freshness"], "STALE")
        self.assertTrue(all(value == "UNKNOWN" for value in result["capabilities"].values()))

    def test_config_fingerprint_mismatch_is_not_applied(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        expected = {"path": "/tmp/haproxy.cfg", "sha256": "b" * 64}
        result = assess(candidate, expected=expected)
        self.assertTrue(result["valid"])
        self.assertFalse(result["applicable"])
        self.assertEqual(result["freshness"], "FRESH")
        self.assertEqual(result["config_binding_status"], "CONFIG_MISMATCH")
        self.assertTrue(all(value == "UNKNOWN" for value in result["capabilities"].values()))

    def test_report_for_different_config_path_is_not_applied(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        expected = {"path": "/etc/haproxy/haproxy.cfg", "sha256": "a" * 64}
        result = assess(candidate, expected=expected)
        self.assertEqual(result["config_binding_status"], "CONFIG_MISMATCH")
        self.assertFalse(result["applicable"])

    def test_missing_current_fingerprint_is_unverified_and_not_applied(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        result = assess(candidate, expected=None)
        self.assertTrue(result["valid"])
        self.assertFalse(result["applicable"])
        self.assertEqual(result["config_binding_status"], "UNVERIFIED")

    def test_missing_timestamp_and_legacy_schema_fail_closed(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        candidate.pop("generated_at")
        result = assess(candidate)
        self.assertFalse(result["valid"])
        self.assertFalse(result["applicable"])
        legacy = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        legacy["schema_version"] = 1
        self.assertFalse(assess(legacy)["valid"])

    def test_future_timestamp_beyond_clock_skew_is_invalid(self):
        candidate = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        candidate["generated_at"] = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
        result = assess(candidate)
        self.assertFalse(result["valid"])
        self.assertFalse(result["applicable"])
        self.assertEqual(result["freshness"], "UNKNOWN")

    def test_missing_or_malformed_report_is_unknown(self):
        for candidate in (None, {}, "not json", {"inspector": "mtproxyl.runtime.inspect"}):
            result = assess(candidate)
            self.assertFalse(result["valid"])
            self.assertTrue(all(v == "UNKNOWN" for v in result["capabilities"].values()))


if __name__ == "__main__":
    unittest.main()
