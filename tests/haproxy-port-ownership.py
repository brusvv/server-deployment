#!/usr/bin/env python3
"""Fixture tests for address-family-aware HAProxy bind ownership."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.ingress.port_ownership import PortPlanError, assess_bind_plan


class HaproxyPortOwnershipTests(unittest.TestCase):
    def bind(self, address, port=443, owner="server-deployment-haproxy.service", protocol="tcp"):
        return {"address": address, "port": port, "owner": owner, "protocol": protocol}

    def test_exact_address_conflicts(self):
        result = assess_bind_plan([self.bind("192.0.2.10")], [self.bind("192.0.2.10", owner="haproxy.service")])
        self.assertEqual(result["status"], "CONFLICT")

    def test_ipv4_wildcard_conflicts_with_specific_ipv4(self):
        result = assess_bind_plan([self.bind("0.0.0.0")], [self.bind("192.0.2.10", owner="haproxy.service")])
        self.assertEqual(result["status"], "CONFLICT")

    def test_specific_ipv4_conflicts_with_ipv4_wildcard(self):
        result = assess_bind_plan([self.bind("192.0.2.10")], [self.bind("0.0.0.0", owner="haproxy.service")])
        self.assertEqual(result["status"], "CONFLICT")

    def test_distinct_specific_ipv4_addresses_do_not_conflict(self):
        result = assess_bind_plan([self.bind("192.0.2.10")], [self.bind("192.0.2.11", owner="haproxy.service")])
        self.assertEqual(result["status"], "READY")

    def test_different_ports_and_protocols_do_not_conflict(self):
        result = assess_bind_plan([self.bind("0.0.0.0", 443)], [
            self.bind("0.0.0.0", 8443, owner="haproxy.service"),
            self.bind("0.0.0.0", 443, owner="other", protocol="udp"),
        ])
        self.assertEqual(result["status"], "READY")

    def test_ipv6_wildcard_is_conservative_when_dual_stack_is_unknown(self):
        result = assess_bind_plan([self.bind("::")], [self.bind("0.0.0.0", owner="haproxy.service")])
        self.assertEqual(result["status"], "CONFLICT")
        self.assertEqual(result["conflicts"][0]["reason"], "ipv6_dual_stack_overlap_unknown")

    def test_ipv6_v6only_separates_ipv6_wildcard_from_ipv4(self):
        result = assess_bind_plan([self.bind("::")], [self.bind("0.0.0.0", owner="haproxy.service")],
                                  ipv6_v6only=True)
        self.assertEqual(result["status"], "READY")

    def test_ipv6_wildcard_conflicts_with_specific_ipv6(self):
        result = assess_bind_plan([self.bind("::")], [self.bind("2001:db8::1", owner="haproxy.service")])
        self.assertEqual(result["status"], "CONFLICT")

    def test_ipv4_mapped_ipv6_address_is_compared_to_ipv4(self):
        result = assess_bind_plan([self.bind("::ffff:192.0.2.10")], [
            self.bind("192.0.2.10", owner="haproxy.service")
        ])
        self.assertEqual(result["status"], "CONFLICT")
        self.assertEqual(result["conflicts"][0]["reason"], "ipv4_mapped_ipv6_overlap")

    def test_unknown_listener_owner_is_a_conflict(self):
        result = assess_bind_plan([self.bind("0.0.0.0")], [
            {"address": "0.0.0.0", "port": 443, "protocol": "tcp", "ownership_state": "UNKNOWN"}
        ])
        self.assertEqual(result["status"], "CONFLICT")
        self.assertIsNone(result["conflicts"][0]["listener_owner"])

    def test_same_owner_requires_explicit_allowance(self):
        listener = self.bind("127.0.0.1", owner="server-deployment-haproxy.service")
        self.assertEqual(assess_bind_plan([listener], [listener])["status"], "CONFLICT")
        self.assertEqual(assess_bind_plan([listener], [listener], allow_same_owner=True)["status"], "READY")

    def test_malformed_endpoint_fails_closed(self):
        with self.assertRaises(PortPlanError):
            assess_bind_plan([{"address": "localhost", "port": 443}], [])

    def test_candidate_plan_internal_overlap_is_rejected(self):
        result = assess_bind_plan([
            self.bind("0.0.0.0", owner="candidate-a"),
            self.bind("192.0.2.10", owner="candidate-b"),
        ], [])
        self.assertEqual(result["status"], "CONFLICT")
        self.assertEqual(result["conflicts"][0]["reason"], "candidate_bind_overlap:wildcard_overlap")

    def test_candidate_owner_is_required(self):
        with self.assertRaises(PortPlanError):
            assess_bind_plan([{"address": "0.0.0.0", "port": 443}], [])

    def test_empty_candidate_plan_fails_closed(self):
        with self.assertRaises(PortPlanError):
            assess_bind_plan([], [])

if __name__ == "__main__":
    unittest.main()
