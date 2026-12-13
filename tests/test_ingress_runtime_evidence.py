#!/usr/bin/env python3
"""Regression tests for MTProxyL runtime evidence mapping."""
from __future__ import annotations

import copy
import unittest

from lib.ingress.runtime_evidence import assess_mtproxyl_runtime_report


def report(checks):
    counts = {level: sum(c["level"] == level for c in checks) for level in ("PASS", "WARN", "BLOCK")}
    status = "BLOCKED" if counts["BLOCK"] else "READY WITH WARNINGS" if counts["WARN"] else "READY"
    return {"schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
            "status": status, "counts": counts, "checks": checks}


class RuntimeEvidenceTests(unittest.TestCase):
    def test_maps_syntax_and_all_loopback_tcp_probes(self):
        result = assess_mtproxyl_runtime_report(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "PASS", "label": "backend TCP xray 127.0.0.1:1443", "detail": "connected"},
        ]))
        self.assertTrue(result["valid"])
        self.assertEqual(result["capabilities"]["configuration_validity"], "PASS")
        self.assertEqual(result["capabilities"]["backend_readiness"], "PASS")
        self.assertEqual(result["capabilities"]["proxy_protocol_compatibility"], "UNKNOWN")
        self.assertEqual(result["capabilities"]["traffic_acceptance"], "UNKNOWN")

    def test_blocked_syntax_and_backend_probe_are_blocked(self):
        result = assess_mtproxyl_runtime_report(report([
            {"level": "BLOCK", "label": "HAProxy syntax", "detail": "invalid"},
            {"level": "BLOCK", "label": "backend TCP xray 127.0.0.1:1443", "detail": "refused"},
        ]))
        self.assertEqual(result["capabilities"]["configuration_validity"], "BLOCK")
        self.assertEqual(result["capabilities"]["backend_readiness"], "BLOCK")

    def test_non_loopback_backend_keeps_readiness_unknown(self):
        result = assess_mtproxyl_runtime_report(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "WARN", "label": "backend TCP remote 192.0.2.1:443", "detail": "not probed"},
        ]))
        self.assertEqual(result["capabilities"]["backend_readiness"], "UNKNOWN")


    def test_failed_probe_is_not_hidden_by_unprobed_remote_backend(self):
        result = assess_mtproxyl_runtime_report(report([
            {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
            {"level": "BLOCK", "label": "backend TCP xray 127.0.0.1:1443", "detail": "refused"},
            {"level": "WARN", "label": "backend TCP remote 192.0.2.1:443", "detail": "not probed"},
        ]))
        self.assertEqual(result["capabilities"]["backend_readiness"], "BLOCK")

    def test_invalid_identity_schema_and_counts_fail_closed(self):
        valid = report([{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}])
        for mutation in (
            lambda x: x.update(inspector="other.inspector"),
            lambda x: x.update(schema_version=2),
            lambda x: x["counts"].update(PASS=99),
            lambda x: x.update(status="BLOCKED"),
            lambda x: x["checks"][0].update(level="MAYBE"),
        ):
            candidate = copy.deepcopy(valid)
            mutation(candidate)
            result = assess_mtproxyl_runtime_report(candidate)
            self.assertFalse(result["valid"])
            self.assertEqual(result["capabilities"]["configuration_validity"], "UNKNOWN")

    def test_missing_or_malformed_report_is_unknown(self):
        for candidate in (None, {}, "not json", {"inspector": "mtproxyl.runtime.inspect"}):
            result = assess_mtproxyl_runtime_report(candidate)
            self.assertFalse(result["valid"])
            self.assertTrue(all(v == "UNKNOWN" for v in result["capabilities"].values()))


if __name__ == "__main__":
    unittest.main()
