#!/usr/bin/env python3
"""Tests for provider-neutral ingress assessment."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from lib.ingress.provider_contract import assess_providers


class ProviderContractTests(unittest.TestCase):
    def setUp(self):
        self.candidates = [
            {
                "unit": "mtproxyl-haproxy.service",
                "active_state": "active",
                "provider_candidate": "MTPROXYL_MANAGED_CANDIDATE",
                "evidence": ["ExecStart references /opt/mtproxyl-haproxy/sbin/haproxy"],
            },
            {
                "unit": "haproxy.service",
                "active_state": "active",
                "provider_candidate": "EXTERNAL_HAPROXY_CANDIDATE",
                "evidence": ["ExecStart references /usr/sbin/haproxy"],
            },
        ]
        self.listeners = [
            {
                "host": "0.0.0.0",
                "port": 443,
                "owner_units": ["mtproxyl-haproxy.service"],
                "ownership_state": "VERIFIED_SYSTEMD_CGROUP",
            }
        ]

    def test_separates_provider_configuration_detection_and_ownership(self):
        rows = assess_providers(
            {"value": "EXTERNAL_HAPROXY", "source": "/fixture/services.env"},
            self.candidates, self.listeners, [],
        )
        managed, external = rows
        self.assertFalse(managed["configured"])
        self.assertTrue(managed["detected"])
        self.assertEqual(managed["ownership"], "VERIFIED_SYSTEMD_CGROUP")
        self.assertEqual(managed["status"], "DETECTED_NOT_SELECTED")
        self.assertTrue(external["configured"])
        self.assertTrue(external["detected"])
        self.assertEqual(external["ownership"], "UNKNOWN")
        self.assertEqual(external["status"], "CANDIDATE_PRESENT_NOT_ADOPTED")
        self.assertEqual(external["adoption"], "NOT_PERFORMED")

    def test_never_infers_end_to_end_capabilities_from_process_or_listener(self):
        rows = assess_providers(
            {"value": "MTPROXYL_MANAGED", "source": "/fixture/services.env"},
            self.candidates, self.listeners, [],
        )
        caps = rows[0]["capabilities"]
        self.assertEqual(caps["process_discovery"], "PASS")
        self.assertEqual(caps["listener_discovery"], "PASS")
        self.assertEqual(caps["systemd_cgroup_ownership"], "PASS")
        for key in (
            "configuration_validity", "backend_readiness",
            "proxy_protocol_compatibility", "traffic_acceptance",
        ):
            self.assertEqual(caps[key], "UNKNOWN")

    def test_probe_failures_remain_unknown(self):
        rows = assess_providers(
            {"value": "UNKNOWN", "source": "not_configured"},
            self.candidates, [],
            ["listener_discovery_command_not_installed", "systemd_unit_discovery_timeout"],
        )
        for row in rows:
            self.assertEqual(row["capabilities"]["process_discovery"], "UNKNOWN")
            self.assertEqual(row["capabilities"]["listener_discovery"], "UNKNOWN")
            self.assertEqual(row["ownership"], "UNKNOWN")

    def test_unit_inspection_failure_keeps_process_discovery_unknown(self):
        rows = assess_providers(
            {"value": "UNKNOWN", "source": "not_configured"},
            self.candidates, self.listeners,
            ["systemd_unit_show_haproxy.service_timeout"],
        )
        for row in rows:
            self.assertEqual(row["capabilities"]["process_discovery"], "UNKNOWN")
            self.assertTrue(any("systemd_unit_show_" in item for item in row["evidence"]))

    def test_invalid_or_unreadable_selection_is_not_reported_as_not_selected(self):
        for source, expected in (
            ("invalid_value:AUTO", "INVALID_SELECTION"),
            ("unreadable", "CONFIG_UNREADABLE"),
        ):
            rows = assess_providers(
                {"value": "UNKNOWN", "source": source},
                self.candidates, self.listeners, [],
            )
            managed = rows[0]
            self.assertFalse(managed["configured"])
            self.assertEqual(managed["selection_state"], expected)
            self.assertEqual(managed["status"], expected)


    def test_runtime_evidence_updates_only_managed_provider_capabilities(self):
        runtime = {
            "schema_version": 2, "inspector": "mtproxyl.runtime.inspect",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "config_binding": {"path": "/tmp/haproxy.cfg", "sha256": "a" * 64},
            "status": "READY", "counts": {"PASS": 2, "WARN": 0, "BLOCK": 0},
            "checks": [
                {"level": "PASS", "label": "HAProxy syntax", "detail": "valid"},
                {"level": "PASS", "label": "backend TCP xray 127.0.0.1:1443", "detail": "connected"},
            ],
        }
        rows = assess_providers(
            {"value": "MTPROXYL_MANAGED", "source": "/fixture/services.env"},
            self.candidates, self.listeners, [], runtime,
            runtime_config_binding={"path": "/tmp/haproxy.cfg", "sha256": "a" * 64},
        )
        managed, external = rows
        self.assertTrue(managed["runtime_evidence_valid"])
        self.assertEqual(managed["capabilities"]["configuration_validity"], "PASS")
        self.assertEqual(managed["capabilities"]["backend_readiness"], "PASS")
        self.assertEqual(managed["capabilities"]["proxy_protocol_compatibility"], "UNKNOWN")
        self.assertEqual(managed["capabilities"]["traffic_acceptance"], "UNKNOWN")
        self.assertFalse(external["runtime_evidence_valid"])
        self.assertEqual(external["capabilities"]["configuration_validity"], "UNKNOWN")

    def test_invalid_runtime_evidence_does_not_change_provider_capabilities(self):
        rows = assess_providers(
            {"value": "MTPROXYL_MANAGED", "source": "/fixture/services.env"},
            self.candidates, self.listeners, [],
            {"inspector": "wrong", "schema_version": 1},
        )
        self.assertFalse(rows[0]["runtime_evidence_valid"])
        for key in ("configuration_validity", "backend_readiness",
                    "proxy_protocol_compatibility", "traffic_acceptance"):
            self.assertEqual(rows[0]["capabilities"][key], "UNKNOWN")

    def test_multiple_candidates_are_ambiguous_without_adoption(self):
        duplicate = self.candidates + [dict(self.candidates[0], unit="mtproxyl-alt.service")]
        rows = assess_providers(
            {"value": "MTPROXYL_MANAGED", "source": "/fixture/services.env"},
            duplicate, self.listeners, [],
        )
        self.assertEqual(rows[0]["status"], "AMBIGUOUS_CANDIDATES")
        self.assertEqual(rows[0]["adoption"], "NOT_PERFORMED")


if __name__ == "__main__":
    unittest.main()
