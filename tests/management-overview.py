#!/usr/bin/env python3
"""Unit tests for the partial, read-only management overview provider."""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import system_overview  # noqa: E402
from ownership.store import LedgerNotFoundError, LedgerStoreError  # noqa: E402


class OverviewProviderTests(unittest.TestCase):
    def _healthy_container_rows(self):
        rows = []
        for name, needs_health in system_overview.REMNAWAVE_CONTAINERS.items():
            status = "Up 2 hours (healthy)" if needs_health else "Up 2 hours"
            rows.append(json.dumps({"Names": name, "State": "running", "Status": status}))
        return "\n".join(rows)

    def _inspectors(self, argv, timeout=4.0):
        if "haproxy_bootstrap_manager.py" in argv[1]:
            return {
                "state": "OFF", "bootstrap_port": 24444, "managed_block": False,
                "listener_present": False, "service_active": False, "details": [],
            }, None
        if "mtproxyl-runtime-inspect.py" in argv[1]:
            return {
                "schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
                "status": "READY WITH WARNINGS",
                "counts": {"PASS": 3, "WARN": 1, "BLOCK": 0},
                "checks": [{"level": "PASS", "label": "fixture", "detail": "ok"} for _ in range(3)]
                         + [{"level": "WARN", "label": "optional", "detail": "unknown"}],
            }, None
        return {
            "ru_zone": {"status": "PASS"},
            "client_whitelist": {
                "manifest": "PASS", "dlc_checkout": "PASS",
                "generated_artifact": {"status": "PASS"},
                "api_credentials": {"status": "PRESENT"},
            },
            "server_xray_guard": {"source": "PASS", "panel_api_token": {"status": "PRESENT"}},
            "nftables_guard": {"status": "PASS", "table_exists": True, "table_owned": True},
        }, None

    def _valid_ownership(self):
        return (
            system_overview._component(
                "ownership.ledger", "ACTIVE", "HEALTHY",
                ["validated_resource_records:0"],
                ["ledger_validity_does_not_attest_live_resource_state"],
            ),
            {"state": "VALID", "resource_count": 0},
        )

    def test_snapshot_composes_structured_probes_but_keeps_global_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            os_release = root / "os-release"
            os_release.write_text('PRETTY_NAME="Fixture OS"\n', encoding="utf-8")
            uptime = root / "uptime"
            uptime.write_text("1234.50 0.00\n", encoding="ascii")
            systemd = root / "systemd"
            systemd.mkdir()

            calls = []
            def runner(argv):
                calls.append(argv)
                if argv[0:2] == ["docker", "info"]:
                    return "27.1.0", None
                if argv[0:3] == ["docker", "compose", "version"]:
                    return "2.29.1", None
                if argv[0:2] == ["docker", "ps"]:
                    return self._healthy_container_rows(), None
                raise AssertionError(argv)

            snapshot = system_overview.build_snapshot(
                os_release_path=os_release,
                uptime_path=uptime,
                systemd_runtime_path=systemd,
                command_runner=runner,
                inspector_runner=self._inspectors,
                mtproxyl_runner=self._inspectors,
                ownership_probe=self._valid_ownership,
                now=dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc),
            )

        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["action_id"], "system.overview.inspect")
        self.assertEqual(snapshot["status"], "UNKNOWN")
        self.assertEqual(snapshot["host"]["os"], "Fixture OS")
        self.assertEqual(snapshot["host"]["uptime_seconds"], 1234)
        self.assertEqual(snapshot["generated_at"], "2026-12-13T00:00:00Z")
        self.assertEqual(len(calls), 3)
        components = {item["component_id"]: item for item in snapshot["components"]}
        self.assertEqual(components["host.systemd"]["health"], "HEALTHY")
        self.assertEqual(components["runtime.docker"]["observed_state"], "ACTIVE")
        self.assertEqual(components["remnawave.compose"]["health"], "HEALTHY")
        self.assertEqual(components["ingress.haproxy_bootstrap"]["observed_state"], "INACTIVE")
        self.assertEqual(components["ingress.mtproxyl_runtime"]["health"], "UNKNOWN")
        self.assertEqual(components["ingress"]["health"], "UNKNOWN")
        self.assertEqual(components["protection"]["ownership_state"], "UNKNOWN")
        self.assertEqual(components["ownership.ledger"]["health"], "HEALTHY")
        self.assertEqual(components["ownership.ledger"]["ownership_state"], "UNKNOWN")
        self.assertEqual(snapshot["inspections"]["haproxy_bootstrap"]["state"], "OFF")
        self.assertEqual(snapshot["inspections"]["mtproxyl_runtime"]["status"], "READY WITH WARNINGS")
        self.assertTrue(snapshot["inspections"]["protection_readiness"]["nftables_guard"]["table_owned"])
        self.assertEqual(snapshot["inspections"]["ownership_ledger"]["state"], "VALID")
        self.assertTrue(any("readiness_only" in warning for warning in components["protection"]["warnings"]))
        self.assertTrue(any("partial" in warning for warning in snapshot["warnings"]))

    def test_partial_remnawave_topology_is_degraded_not_healthy(self):
        rows = json.dumps({"Names": "remnawave", "State": "running", "Status": "Up 1 hour"})
        component, summary = system_overview._remnawave_compose_probe(lambda _argv: (rows, None))
        self.assertEqual(component["observed_state"], "DEGRADED")
        self.assertEqual(component["health"], "UNKNOWN")
        self.assertEqual(summary["detected"], 1)
        self.assertEqual(len(summary["missing"]), 5)

    def test_missing_ownership_ledger_is_not_created_or_adopted(self):
        class MissingStore:
            def load(self):
                raise LedgerNotFoundError("missing")

        component, summary = system_overview._ownership_ledger_probe(lambda: MissingStore())
        self.assertEqual(component["observed_state"], "MISSING")
        self.assertEqual(component["health"], "UNKNOWN")
        self.assertEqual(component["ownership_state"], "UNKNOWN")
        self.assertEqual(summary["state"], "MISSING")
        self.assertTrue(any("no_automatic_initialization" in item for item in component["warnings"]))

    def test_untrusted_ownership_ledger_is_degraded_but_not_adopted(self):
        class UnsafeStore:
            def load(self):
                raise LedgerStoreError("unsafe trust boundary")

        component, summary = system_overview._ownership_ledger_probe(lambda: UnsafeStore())
        self.assertEqual(component["observed_state"], "UNKNOWN")
        self.assertEqual(component["health"], "DEGRADED")
        self.assertEqual(component["ownership_state"], "UNKNOWN")
        self.assertEqual(summary["state"], "UNAVAILABLE")


    def test_valid_ownership_ledger_does_not_attest_live_resource_ownership(self):
        class ValidStore:
            def load(self):
                return {"schema_version": 1, "installation_id": "fixture", "resources": []}, "a" * 64

        component, summary = system_overview._ownership_ledger_probe(lambda: ValidStore())
        self.assertEqual(component["observed_state"], "ACTIVE")
        self.assertEqual(component["health"], "HEALTHY")
        self.assertEqual(component["ownership_state"], "UNKNOWN")
        self.assertEqual(summary, {"state": "VALID", "resource_count": 0})
        self.assertTrue(any("does_not_attest_live_resource_state" in item for item in component["warnings"]))

    def test_command_timeout_is_not_reported_as_healthy_or_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            snapshot = system_overview.build_snapshot(
                os_release_path=root / "missing-os-release",
                uptime_path=root / "missing-uptime",
                systemd_runtime_path=root / "missing-systemd",
                command_runner=lambda _argv: (None, "timeout"),
                inspector_runner=lambda _argv, timeout=4.0: (None, "timeout"),
                mtproxyl_runner=lambda _argv, timeout=4.0: (None, "timeout"),
                ownership_probe=lambda: (
                    system_overview._component("ownership.ledger", "UNKNOWN", "UNKNOWN", [], ["probe timeout"]),
                    {"state": "UNKNOWN"},
                ),
                now=dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc),
            )
        components = {item["component_id"]: item for item in snapshot["components"]}
        self.assertEqual(components["runtime.docker"]["observed_state"], "UNKNOWN")
        self.assertEqual(components["runtime.docker"]["health"], "UNKNOWN")
        self.assertEqual(components["remnawave.compose"]["health"], "UNKNOWN")
        self.assertEqual(components["ingress.haproxy_bootstrap"]["health"], "UNKNOWN")
        self.assertEqual(components["ingress.mtproxyl_runtime"]["health"], "UNKNOWN")
        self.assertIsNone(snapshot["host"]["os"])
        self.assertIsNone(snapshot["host"]["uptime_seconds"])
        self.assertEqual(snapshot["status"], "UNKNOWN")

    def test_naive_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            system_overview.build_snapshot(now=dt.datetime(2026, 12, 13))


class MtproxylRuntimeProbeTests(unittest.TestCase):
    def test_invalid_report_is_unknown(self):
        component, summary = system_overview._mtproxyl_runtime_probe(
            lambda _argv, timeout=4.0: ({"schema_version": 1, "inspector": "wrong"}, None)
        )
        self.assertEqual(component["health"], "UNKNOWN")
        self.assertIsNone(summary)


    def test_inconsistent_check_levels_are_rejected(self):
        payload = {
            "schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
            "status": "READY", "counts": {"PASS": 1, "WARN": 0, "BLOCK": 0},
            "checks": [{"level": "BLOCK", "label": "fixture", "detail": "blocked"}],
        }
        component, summary = system_overview._mtproxyl_runtime_probe(
            lambda _argv, timeout=4.0: (payload, None)
        )
        self.assertEqual(component["health"], "UNKNOWN")
        self.assertIsNone(summary)

    def test_blocked_runtime_is_degraded_and_never_ownership_proof(self):
        payload = {
            "schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
            "status": "BLOCKED", "counts": {"PASS": 1, "WARN": 0, "BLOCK": 1},
            "checks": [{"level": "PASS"}, {"level": "BLOCK"}],
        }
        component, summary = system_overview._mtproxyl_runtime_probe(
            lambda _argv, timeout=4.0: (payload, None)
        )
        self.assertEqual(component["health"], "DEGRADED")
        self.assertEqual(component["ownership_state"], "UNKNOWN")
        self.assertEqual(summary["counts"]["BLOCK"], 1)


class StructuredInspectorCommandTests(unittest.TestCase):
    def test_snapshot_uses_mtproxyl_exit_one_json_runner_independently(self):
        payload = {
            "schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
            "status": "BLOCKED", "counts": {"PASS": 0, "WARN": 0, "BLOCK": 1},
            "checks": [{"level": "BLOCK", "label": "fixture", "detail": "blocked"}],
        }
        calls = {"strict": [], "mtproxyl": []}

        def strict_runner(argv):
            calls["strict"].append(argv)
            if "haproxy_bootstrap_manager.py" in argv[1]:
                return {"state": "OFF", "details": []}, None
            return {}, None

        def mtproxyl_runner(argv, timeout=4.0):
            calls["mtproxyl"].append(argv)
            return payload, None

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            snapshot = system_overview.build_snapshot(
                os_release_path=root / "missing-os-release",
                uptime_path=root / "missing-uptime",
                systemd_runtime_path=root / "missing-systemd",
                command_runner=lambda _argv: (None, "command_not_installed"),
                inspector_runner=strict_runner,
                mtproxyl_runner=mtproxyl_runner,
                ownership_probe=lambda: (
                    system_overview._component("ownership.ledger", "UNKNOWN", "UNKNOWN", [], []),
                    {"state": "UNKNOWN"},
                ),
                now=dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc),
            )

        components = {item["component_id"]: item for item in snapshot["components"]}
        self.assertEqual(components["ingress.mtproxyl_runtime"]["health"], "DEGRADED")
        self.assertEqual(snapshot["inspections"]["mtproxyl_runtime"]["counts"]["BLOCK"], 1)
        self.assertEqual(len(calls["mtproxyl"]), 1)
        self.assertTrue(any("haproxy_bootstrap_manager.py" in argv[1] for argv in calls["strict"]))

    def test_exit_one_json_report_is_preserved_for_blocked_inspector(self):
        payload = {
            "schema_version": 1, "inspector": "mtproxyl.runtime.inspect",
            "status": "BLOCKED", "counts": {"PASS": 0, "WARN": 0, "BLOCK": 1},
            "checks": [{"level": "BLOCK", "label": "fixture", "detail": "blocked"}],
        }
        completed = SimpleNamespace(returncode=1, stdout=json.dumps(payload), stderr="")
        with mock.patch.object(system_overview.subprocess, "run", return_value=completed):
            report, error = system_overview._run_json_report(["inspector", "--json"])
        self.assertIsNone(error)
        self.assertEqual(report["status"], "BLOCKED")
        component, summary = system_overview._mtproxyl_runtime_probe(
            lambda _argv, timeout=4.0: (report, error)
        )
        self.assertEqual(component["health"], "DEGRADED")
        self.assertEqual(summary["counts"]["BLOCK"], 1)

    def test_unexpected_nonzero_exit_is_rejected(self):
        completed = SimpleNamespace(returncode=2, stdout="{}", stderr="usage")
        with mock.patch.object(system_overview.subprocess, "run", return_value=completed):
            report, error = system_overview._run_json_report(["inspector", "--json"])
        self.assertIsNone(report)
        self.assertEqual(error, "command_failed")


if __name__ == "__main__":
    unittest.main()
