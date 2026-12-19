#!/usr/bin/env python3
"""Real cross-process flock regressions for the updater/Ownership admission lease."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import routing.source_auto_update as updater  # noqa: E402

CHILD = r"""
import pathlib, sys, time
sys.path.insert(0, sys.argv[1])
import routing.source_auto_update as updater
updater.LOCK = pathlib.Path(sys.argv[2])
mode = sys.argv[3]
with updater.state_lock():
    if mode == "read-config":
        print(pathlib.Path(sys.argv[4]).read_text(), flush=True)
    elif mode == "hold":
        pathlib.Path(sys.argv[4]).write_text("acquired")
        time.sleep(float(sys.argv[5]))
    elif mode == "append":
        path = pathlib.Path(sys.argv[4])
        with path.open("a") as stream:
            stream.write("start\n")
            stream.flush()
            time.sleep(float(sys.argv[5]))
            stream.write("end\n")
    elif mode == "scheduled":
        updater.STATE = pathlib.Path(sys.argv[4])
        updater.CONFIG = updater.STATE / "routing" / "auto-update.yaml"
        updater.os.geteuid = lambda: 0
        print(updater.run_update(scheduled=True)["mode"], flush=True)
    elif mode == "recover":
        updater.STATE = pathlib.Path(sys.argv[4])
        updater.CONFIG = updater.STATE / "routing" / "auto-update.yaml"
        updater.os.geteuid = lambda: 0
        updater._require_typed_tty_confirmation = lambda expected, prompt: True
        class FakeLifecycle:
            def __init__(self, store, systemd_dir=None):
                pass
            def recover_disable(self, specs, persist_disabled, confirmation):
                print(specs[1]["directive_value"], flush=True)
                return {"status": "RECOVERED"}
        updater.SystemdUnitLifecycle = FakeLifecycle
        print(updater.recover_existing_units(False)["mode"], flush=True)
    else:
        raise SystemExit("unknown child mode")
"""


class AdmissionLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)
        self.lock = self.root / "auto-update.lock"
        updater.LOCK = self.lock

    def tearDown(self):
        self.temp.cleanup()

    def child(self, mode, *args):
        return subprocess.Popen(
            [sys.executable, "-c", CHILD, str(ROOT / "lib"), str(self.lock), mode, *map(str, args)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def finish(self, process, timeout=5):
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            self.fail(f"admission subprocess timed out; stdout={stdout!r}; stderr={stderr!r}")
        self.assertEqual(process.returncode, 0, f"stdout={stdout!r}; stderr={stderr!r}")
        return stdout

    def test_disable_wins_and_waiter_reads_fresh_disabled_config(self):
        config = self.root / "auto-update.yaml"
        state = self.root / "state"
        routing = state / "routing"
        routing.mkdir(parents=True, mode=0o700)
        config = routing / "auto-update.yaml"
        config.write_text("schema_version: 1\nenabled: true\nschedule: daily\nupdated_at: null\n")
        os.chmod(config, 0o600)
        with updater.state_lock():
            waiter = self.child("scheduled", state)
            time.sleep(0.15)
            self.assertIsNone(waiter.poll(), "scheduled process bypassed the held admission lease")
            config.write_text("schema_version: 1\nenabled: false\nschedule: daily\nupdated_at: null\n")
        self.assertEqual(self.finish(waiter).strip(), "SKIPPED_DISABLED")

    def test_scheduled_wins_disable_waits_for_terminal_completion(self):
        marker = self.root / "updater"
        first = self.child("hold", marker, 0.35)
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(marker.exists(), "first process did not acquire the real flock")
        second = self.child("hold", self.root / "disable", 0.0)
        time.sleep(0.15)
        self.assertIsNone(second.poll(), "disable did not wait for admitted updater")
        self.assertFalse((self.root / "disable").exists())
        self.finish(first)
        self.finish(second)
        self.assertTrue((self.root / "disable").exists())

    def test_ownership_recovery_reads_config_only_after_admission(self):
        state = self.root / "state"
        routing = state / "routing"
        routing.mkdir(parents=True, mode=0o700)
        config = routing / "auto-update.yaml"
        config.write_text("schema_version: 1\nenabled: false\nschedule: daily\nupdated_at: null\n")
        os.chmod(config, 0o600)
        with updater.state_lock():
            transition = self.child("recover", state)
            time.sleep(0.15)
            self.assertIsNone(transition.poll(), "Ownership recovery bypassed the shared admission lease")
            config.write_text("schema_version: 1\nenabled: false\nschedule: weekly\nupdated_at: null\n")
        output = self.finish(transition)
        self.assertIn("Mon *-*-* 04:23:00 UTC", output)
        self.assertIn("RECOVERED", output)

    def test_all_queued_stale_invocations_observe_disabled_state(self):
        state = self.root / "state"
        routing = state / "routing"
        routing.mkdir(parents=True, mode=0o700)
        config = routing / "auto-update.yaml"
        config.write_text("schema_version: 1\\nenabled: true\\nschedule: daily\\nupdated_at: null\\n")
        os.chmod(config, 0o600)
        with updater.state_lock():
            waiters = [self.child("scheduled", state) for _ in range(4)]
            time.sleep(0.2)
            config.write_text("schema_version: 1\\nenabled: false\\nschedule: daily\\nupdated_at: null\\n")
        for waiter in waiters:
            self.assertEqual(self.finish(waiter).strip(), "SKIPPED_DISABLED")

    def test_concurrent_scheduled_invocations_are_serialized(self):
        log = self.root / "events.log"
        workers = [self.child("append", log, 0.12) for _ in range(3)]
        for worker in workers:
            self.finish(worker)
        events = log.read_text().splitlines()
        self.assertEqual(events.count("start"), 3)
        self.assertEqual(events.count("end"), 3)
        depth = 0
        for event in events:
            depth += 1 if event == "start" else -1
            self.assertIn(depth, (0, 1), f"overlapping critical sections: {events!r}")
        self.assertEqual(depth, 0)

    def test_process_crash_releases_kernel_flock(self):
        marker = self.root / "crash-holder"
        crashed = self.child("hold", marker, 20)
        deadline = time.monotonic() + 3
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(marker.exists(), "crash holder never acquired admission lease")
        crashed.kill()
        crashed.wait(timeout=3)
        contender = self.child("hold", self.root / "after-crash", 0)
        self.finish(contender, timeout=3)
        self.assertTrue((self.root / "after-crash").exists())

    def test_lock_contract_has_no_nested_public_reacquisition(self):
        source = (ROOT / "lib/routing/source_auto_update.py").read_text()
        self.assertIn("def _configure_under_admission(", source)
        self.assertIn("def _recover_existing_units_under_admission(", source)
        self.assertIn("def _adopt_existing_units_under_admission(", source)
        self.assertIn("with state_lock():\n        settings = read_config()", source)
        self.assertNotIn("nullcontext", source)
        lifecycle = (ROOT / "lib/ownership/systemd_lifecycle.py").read_text()
        self.assertIn('name = ".routing-source-units.lock"', lifecycle)
        self.assertIn('LOCK_FILENAME = ".ledger.lock"', (ROOT / "lib/ownership/store.py").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
