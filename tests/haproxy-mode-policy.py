#!/usr/bin/env python3
"""Fixture tests for canonical ingress provider selection."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.haproxy_mode import is_new_install, resolve_ingress_provider


def legacy():
    return {"units": [{
        "unit": "mtproxyl-haproxy.service", "status": "ACTIVE",
        "binary_binding": "MATCH", "config_binding": "PROCESS",
        "process": {"available": True, "executable": "/opt/mtproxyl-haproxy/sbin/haproxy"},
        "effective_config_paths": ["/opt/mtproxyl-haproxy/conf/haproxy.cfg"],
        "unit_config_paths": ["/opt/mtproxyl-haproxy/conf/haproxy.cfg"],
        "listeners": [{"protocol": "tcp", "port": 443}],
    }]}


class IngressProviderModeTests(unittest.TestCase):
    def test_explicit_mtproxyl_provider(self):
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"})
        self.assertEqual((result["status"], result["provider"]), ("RESOLVED", "MTPROXYL_MANAGED"))

    def test_explicit_external_provider(self):
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "EXTERNAL_HAPROXY"})
        self.assertEqual((result["status"], result["provider"]), ("RESOLVED", "EXTERNAL_HAPROXY"))

    def test_invalid_provider_fails_closed(self):
        self.assertEqual(resolve_ingress_provider({"INGRESS_PROVIDER": "AUTOMATIC"})["status"],
                         "INVALID_CONFIG")

    def test_non_string_provider_fails_closed(self):
        self.assertEqual(resolve_ingress_provider({"INGRESS_PROVIDER": True})["status"],
                         "INVALID_CONFIG")

    def test_new_install_defaults_to_mtproxyl_provider(self):
        result = resolve_ingress_provider({}, new_install=True)
        self.assertEqual((result["provider"], result["source"]),
                         ("MTPROXYL_MANAGED", "NEW_INSTALL_DEFAULT"))

    def test_existing_unverified_install_is_ambiguous(self):
        result = resolve_ingress_provider({}, {"units": []})
        self.assertEqual((result["status"], result["provider"]), ("AMBIGUOUS_LEGACY", None))



    def test_explicit_mode_cannot_override_conflicting_active_listener_owner(self):
        external = {"units": [{"unit": "haproxy.service", "status": "ACTIVE",
                               "listeners": [{"protocol": "tcp", "port": 443}]}]}
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"}, external)
        self.assertEqual(result["status"], "RUNTIME_CONFLICT")
        legacy_runtime = legacy()
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "EXTERNAL_HAPROXY"}, legacy_runtime)
        self.assertEqual(result["status"], "RUNTIME_CONFLICT")


    def test_explicit_provider_rejects_unverified_active_legacy_unit(self):
        runtime = {"units": [{"unit": "mtproxyl-haproxy.service", "status": "ACTIVE",
                              "binary_binding": "UNIT_DECLARATION_ONLY",
                              "listeners": [{"protocol": "tcp", "port": 443}]}]}
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"}, runtime)
        self.assertEqual(result["status"], "RUNTIME_CONFLICT")

    def test_explicit_provider_rejects_transitional_unit_state(self):
        runtime = {"units": [{"unit": "haproxy.service", "status": "ACTIVATING"}]}
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"}, runtime)
        self.assertEqual(result["status"], "RUNTIME_CONFLICT")

    def test_listener_free_active_distro_unit_does_not_block_mtproxyl_mode(self):
        runtime = {"units": [
            legacy()["units"][0],
            {"unit": "haproxy.service", "status": "ACTIVE", "listeners": []},
        ]}
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"}, runtime)
        self.assertEqual((result["status"], result["provider"]),
                         ("RESOLVED", "MTPROXYL_MANAGED"))

    def test_active_other_unit_with_listener_still_blocks_mtproxyl_mode(self):
        runtime = {"units": [
            legacy()["units"][0],
            {"unit": "haproxy.service", "status": "ACTIVE",
             "listeners": [{"protocol": "tcp", "address": "0.0.0.0", "port": 80}]},
        ]}
        result = resolve_ingress_provider({"INGRESS_PROVIDER": "MTPROXYL_MANAGED"}, runtime)
        self.assertEqual(result["status"], "RUNTIME_CONFLICT")

    def test_new_install_requires_successful_inventory_and_no_footprint(self):
        runtime = {"read_only": True, "listener_inventory_status": "OBSERVED",
                   "units": [{"status": "NOT_FOUND"}, {"status": "NOT_FOUND"}]}
        self.assertTrue(is_new_install(runtime, mtproxyl_footprint=False))
        self.assertFalse(is_new_install(runtime, mtproxyl_footprint=True))

    def test_unknown_or_existing_units_are_not_new_install(self):
        self.assertFalse(is_new_install({"status": "UNKNOWN"}, mtproxyl_footprint=False))
        self.assertFalse(is_new_install(
            {"read_only": True, "listener_inventory_status": "OBSERVED",
             "units": [{"status": "ACTIVE"}]}, mtproxyl_footprint=False))
        self.assertFalse(is_new_install(
            {"read_only": True, "listener_inventory_status": "OBSERVED", "units": []},
            mtproxyl_footprint=False))

    def test_legacy_mtproxyl_requires_full_runtime_identity(self):
        result = resolve_ingress_provider({}, legacy())
        self.assertEqual((result["provider"], result["source"]),
                         ("MTPROXYL_MANAGED", "VERIFIED_LEGACY_RUNTIME"))

    def test_binary_or_config_mismatch_blocks_legacy_inference(self):
        runtime = legacy()
        runtime["units"][0]["binary_binding"] = "UNIT_PROCESS_MISMATCH"
        self.assertEqual(resolve_ingress_provider({}, runtime)["status"], "AMBIGUOUS_LEGACY")
        runtime = legacy()
        runtime["units"][0]["config_binding"] = "UNIT_PROCESS_MISMATCH"
        self.assertEqual(resolve_ingress_provider({}, runtime)["status"], "AMBIGUOUS_LEGACY")

    def test_unit_process_config_path_mismatch_blocks_legacy_inference(self):
        runtime = legacy()
        runtime["units"][0]["unit_config_paths"] = ["/opt/mtproxyl-haproxy/conf/other.cfg"]
        self.assertEqual(resolve_ingress_provider({}, runtime)["status"], "AMBIGUOUS_LEGACY")

    def test_second_active_listener_owner_blocks_legacy_inference(self):
        runtime = legacy()
        runtime["units"].append({"unit": "haproxy.service", "status": "ACTIVE",
                                 "listeners": [{"protocol": "tcp", "port": 443}]})
        self.assertEqual(resolve_ingress_provider({}, runtime)["status"], "AMBIGUOUS_LEGACY")


if __name__ == "__main__":
    unittest.main()
