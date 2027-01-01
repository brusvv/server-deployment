#!/usr/bin/env python3
"""Fixture tests for HAProxy mode resolution."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.haproxy_mode import resolve_ingress_provider


def legacy():
    return {"units": [{
        "unit": "mtproxyl-haproxy.service", "status": "ACTIVE",
        "binary_binding": "MATCH", "config_binding": "PROCESS",
        "process": {"available": True, "executable": "/opt/mtproxyl-haproxy/sbin/haproxy"},
        "effective_config_paths": ["/opt/mtproxyl-haproxy/conf/haproxy.cfg"],
        "listeners": [{"protocol": "tcp", "port": 443}],
    }]}


class HaproxyModeTests(unittest.TestCase):
    def test_explicit_mtproxyl(self):
        self.assertEqual(resolve_haproxy_mode({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"})["provider"], "mtproxyl")

    def test_explicit_independent(self):
        self.assertEqual(resolve_haproxy_mode({"INGRESS_PROVIDER": "EXTERNAL_HAPROXY"})["mode"], "independent")

    def test_invalid_mode_fails_closed(self):
        self.assertEqual(resolve_haproxy_mode({"INGRESS_PROVIDER": "AUTOMATIC"})["status"], "INVALID_CONFIG")

    def test_new_install_defaults_to_mtproxyl(self):
        result = resolve_haproxy_mode({}, new_install=True)
        self.assertEqual((result["mode"], result["source"]), ("MTPROXYL_MANAGED", "NEW_INSTALL_DEFAULT"))

    def test_existing_unverified_install_is_ambiguous(self):
        self.assertEqual(resolve_haproxy_mode({}, {"units": []})["status"], "AMBIGUOUS_LEGACY")

    def test_legacy_mtproxyl_requires_full_runtime_identity(self):
        result = resolve_haproxy_mode({}, legacy())
        self.assertEqual((result["mode"], result["source"]), ("MTPROXYL_MANAGED", "VERIFIED_LEGACY_RUNTIME"))

    def test_binary_or_config_mismatch_blocks_legacy_inference(self):
        runtime = legacy()
        runtime["units"][0]["binary_binding"] = "UNIT_PROCESS_MISMATCH"
        self.assertEqual(resolve_haproxy_mode({}, runtime)["status"], "AMBIGUOUS_LEGACY")
        runtime = legacy()
        runtime["units"][0]["config_binding"] = "UNIT_PROCESS_MISMATCH"
        self.assertEqual(resolve_haproxy_mode({}, runtime)["status"], "AMBIGUOUS_LEGACY")

    def test_second_active_listener_owner_blocks_legacy_inference(self):
        runtime = legacy()
        runtime["units"].append({"unit": "haproxy.service", "status": "ACTIVE",
                                 "listeners": [{"protocol": "tcp", "port": 443}]})
        self.assertEqual(resolve_haproxy_mode({}, runtime)["status"], "AMBIGUOUS_LEGACY")


if __name__ == "__main__":
    unittest.main()
