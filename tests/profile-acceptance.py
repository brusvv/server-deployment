#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("profile_acceptance", ROOT / "checks/profile_acceptance.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


class ProfileAcceptanceTests(unittest.TestCase):
    def test_standard_profile_does_not_require_adapter_or_protection(self):
        with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
             patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}}):
            report = MODULE.evaluate("remnawave-standard", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertNotIn("network_adapter", report["checks"])
        self.assertNotIn("routing_protection", report["checks"])

    def test_extended_profile_is_manual_required_until_adapter_verified(self):
        with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
             patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}}):
            report = MODULE.evaluate("remnawave-extended", {})
        self.assertEqual(report["overall"], "NOT_READY")
        self.assertEqual(report["checks"]["network_adapter"]["status"], "MANUAL_REQUIRED")

    def test_extended_plus_requires_protection_and_adapter(self):
        with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
             patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}}), \
             patch.object(MODULE, "check_protection", return_value={"nftables": {"status": "PASS"}}):
            report = MODULE.evaluate("remnawave-extended-plus", {})
        self.assertEqual(report["overall"], "NOT_READY")
        self.assertIn("routing_protection", report["checks"])
        self.assertEqual(report["checks"]["network_adapter"]["status"], "MANUAL_REQUIRED")

    def test_entry_profile_checks_host_tools_only(self):
        with patch.object(MODULE.shutil, "which", return_value="/usr/bin/fake"):
            report = MODULE.evaluate("remnawave-cascade-entry", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertNotIn("remnawave_containers", report["checks"])

    def test_unknown_profile_rejected(self):
        with self.assertRaises(ValueError):
            MODULE.evaluate("unknown", {})


if __name__ == "__main__":
    unittest.main()
