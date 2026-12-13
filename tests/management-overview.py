#!/usr/bin/env python3
"""Unit tests for the partial, read-only management overview provider."""
from __future__ import annotations

import datetime as dt
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import system_overview  # noqa: E402


class OverviewProviderTests(unittest.TestCase):
    def test_snapshot_is_partial_and_never_claims_overall_healthy(self):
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
                return "2.29.1", None

            snapshot = system_overview.build_snapshot(
                os_release_path=os_release,
                uptime_path=uptime,
                systemd_runtime_path=systemd,
                command_runner=runner,
                now=dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc),
            )

        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["action_id"], "system.overview.inspect")
        self.assertEqual(snapshot["status"], "UNKNOWN")
        self.assertEqual(snapshot["host"]["os"], "Fixture OS")
        self.assertEqual(snapshot["host"]["uptime_seconds"], 1234)
        self.assertEqual(snapshot["generated_at"], "2026-12-13T00:00:00Z")
        self.assertEqual(len(calls), 2)
        components = {item["component_id"]: item for item in snapshot["components"]}
        self.assertEqual(components["host.systemd"]["health"], "HEALTHY")
        self.assertEqual(components["runtime.docker"]["observed_state"], "ACTIVE")
        self.assertEqual(components["ingress"]["health"], "UNKNOWN")
        self.assertEqual(components["protection"]["ownership_state"], "UNKNOWN")
        self.assertTrue(any("partial" in warning for warning in snapshot["warnings"]))

    def test_command_timeout_is_not_reported_as_healthy_or_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            snapshot = system_overview.build_snapshot(
                os_release_path=root / "missing-os-release",
                uptime_path=root / "missing-uptime",
                systemd_runtime_path=root / "missing-systemd",
                command_runner=lambda _argv: (None, "timeout"),
                now=dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc),
            )
        components = {item["component_id"]: item for item in snapshot["components"]}
        self.assertEqual(components["runtime.docker"]["observed_state"], "UNKNOWN")
        self.assertEqual(components["runtime.docker"]["health"], "UNKNOWN")
        self.assertIsNone(snapshot["host"]["os"])
        self.assertIsNone(snapshot["host"]["uptime_seconds"])
        self.assertEqual(snapshot["status"], "UNKNOWN")

    def test_naive_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            system_overview.build_snapshot(now=dt.datetime(2026, 12, 13))


if __name__ == "__main__":
    unittest.main()
