#!/usr/bin/env python3
"""Unit tests for provider-neutral ingress discovery."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone

import importlib.util
import pathlib
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "ingress_provider_discover", ROOT / "checks" / "ingress-provider-discover.py"
)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class IngressProviderDiscoveryTests(unittest.TestCase):
    def test_classifies_mtproxyl_and_external_candidates_without_adopting(self):
        mt, mt_evidence = MODULE.classify_provider(
            "mtproxyl-haproxy.service",
            {"ExecStart": "{ path=/opt/mtproxyl-haproxy/sbin/haproxy ; }",
             "ControlGroup": "/system.slice/mtproxyl-haproxy.service"},
        )
        external, external_evidence = MODULE.classify_provider(
            "haproxy.service",
            {"ExecStart": "{ path=/usr/sbin/haproxy ; }",
             "ControlGroup": "/system.slice/haproxy.service"},
        )
        self.assertEqual(mt, "MTPROXYL_MANAGED_CANDIDATE")
        self.assertEqual(external, "EXTERNAL_HAPROXY_CANDIDATE")
        self.assertTrue(mt_evidence)
        self.assertTrue(external_evidence)

    def test_unknown_when_execstart_does_not_prove_haproxy(self):
        classification, evidence = MODULE.classify_provider(
            "custom-proxy.service", {"ExecStart": "/usr/local/bin/proxy"}
        )
        self.assertEqual(classification, "UNKNOWN")
        self.assertIn("insufficient evidence", evidence[-1])

    def test_mtproxyl_unit_name_alone_does_not_prove_haproxy(self):
        classification, evidence = MODULE.classify_provider(
            "mtproxyl-haproxy.service", {"ExecStart": "/usr/local/bin/wrapper"}
        )
        self.assertEqual(classification, "UNKNOWN")
        self.assertIn("HAProxy executable is not proven", evidence[-1])

    def test_listener_parser_preserves_pid_and_process_evidence(self):
        rows = MODULE.parse_listeners(
            'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("haproxy",pid=123,fd=8))\n'
            'LISTEN 0 128 [::1]:8443 [::]:* users:(("haproxy",pid=124,fd=9))\n'
        )
        self.assertEqual(rows[0]["pids"], [123])
        self.assertEqual(rows[0]["processes"], ["haproxy"])
        self.assertEqual(rows[1]["host"], "::1")
        self.assertEqual(rows[1]["port"], 8443)

    def test_provider_selection_is_only_compared_not_adopted(self):
        selected = {"value": "EXTERNAL_HAPROXY", "source": "fixture"}
        providers = [{
            "unit": "haproxy.service",
            "active_state": "active",
            "provider_candidate": "EXTERNAL_HAPROXY_CANDIDATE",
        }]
        evaluation = MODULE.evaluate_selection(selected, providers)
        self.assertEqual(evaluation["state"], "CANDIDATE_PRESENT_NOT_ADOPTED")
        self.assertEqual(evaluation["matching_units"], ["haproxy.service"])
        self.assertEqual(evaluation["adoption"], "NOT_PERFORMED")
        missing = MODULE.evaluate_selection(selected, [])
        self.assertEqual(missing["state"], "NO_MATCHING_CANDIDATE")
        ambiguous = MODULE.evaluate_selection(selected, providers * 2)
        self.assertEqual(ambiguous["state"], "AMBIGUOUS_CANDIDATES")
        unconfigured = MODULE.evaluate_selection(
            {"value": "UNKNOWN", "source": "not_configured"}, providers
        )
        self.assertEqual(unconfigured["state"], "UNCONFIGURED")
        invalid = MODULE.evaluate_selection(
            {"value": "UNKNOWN", "source": "invalid_value:AUTOMATIC"}, providers
        )
        self.assertEqual(invalid["state"], "INVALID_SELECTION")
        unreadable = MODULE.evaluate_selection(
            {"value": "UNKNOWN", "source": "unreadable"}, providers
        )
        self.assertEqual(unreadable["state"], "CONFIG_UNREADABLE")

    def test_public_bind_detection_handles_loopback_ranges_and_wildcards(self):
        self.assertFalse(MODULE.is_public_bind("127.0.0.2"))
        self.assertFalse(MODULE.is_public_bind("::1"))
        self.assertTrue(MODULE.is_public_bind("0.0.0.0"))
        self.assertTrue(MODULE.is_public_bind("192.0.2.10"))

    def test_selection_is_unknown_until_explicitly_configured(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "services.env"
            self.assertEqual(MODULE.read_selected_provider(path)["value"], "UNKNOWN")
            path.write_text('INGRESS_PROVIDER="EXTERNAL_HAPROXY"\n', encoding="utf-8")
            selected = MODULE.read_selected_provider(path)
            self.assertEqual(selected["value"], "EXTERNAL_HAPROXY")
            self.assertEqual(selected["source"], str(path))

    def test_same_public_port_owned_by_two_units_is_reported_as_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            for pid, unit in ((1001, "haproxy.service"), (1002, "mtproxyl-haproxy.service")):
                proc = root / "proc" / str(pid)
                proc.mkdir(parents=True)
                (proc / "cgroup").write_text(
                    f"0::/system.slice/{unit}\n", encoding="utf-8"
                )
            services = root / "services.env"
            services.write_text("# no provider selected\n", encoding="utf-8")

            def fake_run(argv, timeout):
                if argv[1] == "list-units":
                    return (
                        "haproxy.service loaded active running HAProxy\n"
                        "mtproxyl-haproxy.service loaded active running MTProxyL HAProxy\n",
                        None,
                    )
                if argv[1] == "show":
                    unit = argv[2]
                    binary = ("/usr/sbin/haproxy" if unit == "haproxy.service"
                              else "/opt/mtproxyl-haproxy/sbin/haproxy")
                    return (
                        f"LoadState=loaded\nActiveState=active\nSubState=running\n"
                        f"MainPID=1\nExecStart={{ path={binary} ; }}\n"
                        f"ControlGroup=/system.slice/{unit}\n",
                        None,
                    )
                if argv[0] == "ss":
                    return (
                        'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("haproxy",pid=1001,fd=8))\n'
                        'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("haproxy",pid=1002,fd=9))\n',
                        None,
                    )
                raise AssertionError(argv)

            original = MODULE.run
            MODULE.run = fake_run
            try:
                result = MODULE.discover(types.SimpleNamespace(
                    systemctl="systemctl", ss="ss", proc_root=str(root / "proc"),
                    services_env=str(services), timeout=1.0,
                ))
            finally:
                MODULE.run = original

            self.assertEqual(
                {row["ownership_state"] for row in result["listeners"]},
                {"VERIFIED_SYSTEMD_CGROUP"},
            )
            self.assertEqual(
                {unit for row in result["listeners"] for unit in row["owner_units"]},
                {"haproxy.service", "mtproxyl-haproxy.service"},
            )
            self.assertEqual(result["conflicts"][0]["port"], 443)
            self.assertEqual(result["status"], "CONFLICTS_DETECTED")
            self.assertEqual(
                result["conflicts"][0]["reason"],
                "multiple_or_unverified_listener_owners",
            )

    def test_discovery_maps_listener_pid_to_unit_cgroup(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            proc = root / "proc" / "4321"
            proc.mkdir(parents=True)
            (proc / "cgroup").write_text(
                "0::/system.slice/edge-router.service\n", encoding="utf-8"
            )
            services = root / "services.env"
            services.write_text("# provider intentionally not selected\n", encoding="utf-8")
            calls = []

            def fake_run(argv, timeout):
                calls.append(argv)
                if argv[1] == "list-units":
                    return "edge-router.service loaded active running Edge router\n", None
                if argv[1] == "show":
                    return (
                        "LoadState=loaded\nActiveState=active\nSubState=running\n"
                        "MainPID=4321\nExecStart={ path=/usr/sbin/haproxy ; argv[]=/usr/sbin/haproxy -Ws -f /etc/haproxy/haproxy.cfg ; }\n"
                        "ControlGroup=/system.slice/edge-router.service\n",
                        None,
                    )
                if argv[0] == "ss":
                    return (
                        'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("haproxy",pid=4321,fd=8))\n',
                        None,
                    )
                raise AssertionError(argv)

            original = MODULE.run
            MODULE.run = fake_run
            try:
                result = MODULE.discover(types.SimpleNamespace(
                    systemctl="systemctl", ss="ss", proc_root=str(root / "proc"),
                    services_env=str(services), timeout=1.0,
                ))
            finally:
                MODULE.run = original

            self.assertEqual(result["selected_provider"]["value"], "UNKNOWN")
            self.assertEqual(result["provider_candidates"][0]["provider_candidate"],
                             "EXTERNAL_HAPROXY_CANDIDATE")
            self.assertEqual(result["provider_candidates"][0]["binary_path"],
                             "/usr/sbin/haproxy")
            self.assertEqual(result["provider_candidates"][0]["config_paths"],
                             ["/etc/haproxy/haproxy.cfg"])
            self.assertEqual(result["listeners"][0]["ownership_state"],
                             "VERIFIED_SYSTEMD_CGROUP")
            self.assertEqual(result["listeners"][0]["owner_units"], ["edge-router.service"])
            self.assertEqual(result["listeners"][0]["provider_candidates"],
                             ["EXTERNAL_HAPROXY_CANDIDATE"])
            self.assertFalse(result["conflicts"])
            self.assertTrue(result["safety"]["read_only"])
            self.assertFalse(result["safety"]["provider_selection_inferred"])
            self.assertEqual(len(calls), 3)

    def test_runtime_report_is_applied_only_to_mtproxyl_provider(self):
        from lib.ingress.provider_contract import assess_providers
        with tempfile.TemporaryDirectory() as temp:
            config = pathlib.Path(temp) / "haproxy.cfg"
            config.write_text("global\\n", encoding="utf-8")
            config_binding = {
                "path": str(config.resolve()),
                "sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
            }
            path = pathlib.Path(temp) / "runtime.json"
            path.write_text(json.dumps({
                "schema_version": 2,
                "inspector": "mtproxyl.runtime.inspect",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "config_binding": config_binding,
                "status": "READY",
                "counts": {"PASS": 1, "WARN": 0, "BLOCK": 0},
                "checks": [{"level": "PASS", "label": "HAProxy syntax", "detail": "valid"}],
            }), encoding="utf-8")
            report, error = MODULE.load_runtime_report(str(path))
            self.assertIsNone(error)
            candidates = [
                {"unit": "mtproxyl-haproxy.service", "active_state": "active",
                 "provider_candidate": "MTPROXYL_MANAGED_CANDIDATE", "config_paths": [str(config)], "evidence": []},
                {"unit": "haproxy.service", "active_state": "active",
                 "provider_candidate": "EXTERNAL_HAPROXY_CANDIDATE", "evidence": []},
            ]
            rows = assess_providers(
                {"value": "MTPROXYL_MANAGED", "source": "fixture"},
                candidates, [], [], runtime_report=report, runtime_config_binding=config_binding,
            )
            mt = next(row for row in rows if row["provider_id"] == "MTPROXYL_MANAGED")
            external = next(row for row in rows if row["provider_id"] == "EXTERNAL_HAPROXY")
            self.assertEqual(mt["capabilities"]["configuration_validity"], "PASS")
            self.assertEqual(mt["runtime_evidence_freshness"], "FRESH")
            self.assertTrue(mt["runtime_evidence_applied"])
            self.assertEqual(mt["runtime_config_binding_status"], "MATCH")
            self.assertEqual(external["capabilities"]["configuration_validity"], "UNKNOWN")
            self.assertEqual(mt["capabilities"]["traffic_acceptance"], "UNKNOWN")

    def test_current_mtproxyl_config_binding_detects_content_change(self):
        with tempfile.TemporaryDirectory() as temp:
            config = pathlib.Path(temp) / "haproxy.cfg"
            config.write_text("global\\n", encoding="utf-8")
            candidate = [{
                "provider_candidate": "MTPROXYL_MANAGED_CANDIDATE",
                "config_paths": [str(config)],
            }]
            first, error = MODULE.current_mtproxyl_config_binding(candidate)
            self.assertIsNone(error)
            config.write_text("global\\n# changed\\n", encoding="utf-8")
            second, error = MODULE.current_mtproxyl_config_binding(candidate)
            self.assertIsNone(error)
            self.assertEqual(first["path"], second["path"])
            self.assertNotEqual(first["sha256"], second["sha256"])

    def test_current_mtproxyl_config_binding_rejects_ambiguous_config_paths(self):
        candidates = [{
            "provider_candidate": "MTPROXYL_MANAGED_CANDIDATE",
            "config_paths": ["/etc/haproxy/a.cfg", "/etc/haproxy/b.cfg"],
        }]
        binding, error = MODULE.current_mtproxyl_config_binding(candidates)
        self.assertIsNone(binding)
        self.assertEqual(error, "runtime_config_binding_requires_one_config_path")

    def test_runtime_report_loader_rejects_malformed_and_symlink_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            malformed = root / "bad.json"
            malformed.write_text("{", encoding="utf-8")
            self.assertEqual(MODULE.load_runtime_report(str(malformed))[1],
                             "runtime_report_invalid_json")
            target = root / "target.json"
            target.write_text("{}", encoding="utf-8")
            link = root / "link.json"
            link.symlink_to(target)
            self.assertEqual(MODULE.load_runtime_report(str(link))[1],
                             "runtime_report_not_regular_file")


if __name__ == "__main__":
    unittest.main()
