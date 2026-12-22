#!/usr/bin/env python3
"""Prove scheduled source updates read enabled state only after shared flock admission."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]

CHILD = r"""
import pathlib
import sys

sys.path.insert(0, sys.argv[1])
import routing.source_auto_update as updater

state = pathlib.Path(sys.argv[2])
lock_path = pathlib.Path(sys.argv[3])
read_marker = pathlib.Path(sys.argv[4])
recovery_marker = pathlib.Path(sys.argv[5])

updater.STATE = state
updater.CONFIG = state / "routing" / "auto-update.yaml"
updater.LOCK = lock_path
updater.PENDING = state / "routing" / "pending" / "source-update"
updater.BACKUPS = state / "routing" / "backups" / "source-auto-update"
# run_update's privilege boundary is exercised without requiring root or
# invoking systemd. The worker's filesystem is entirely under this fixture.
updater.os.geteuid = lambda: 0

original_read_config = updater.read_config

def tracked_read_config():
    read_marker.write_text("read-after-admission", encoding="utf-8")
    return original_read_config()

def forbidden_recovery():
    recovery_marker.write_text("unexpected-recovery", encoding="utf-8")
    raise AssertionError("disabled scheduled worker must not enter recovery")

updater.read_config = tracked_read_config
updater.recover_incomplete_promotions = forbidden_recovery

result = updater.run_update(scheduled=True)
print(result["mode"], flush=True)
if result["mode"] != "SKIPPED_DISABLED":
    raise SystemExit("worker did not observe the disabled state")
if recovery_marker.exists():
    raise SystemExit("disabled worker entered recovery")
"""

class ScheduledAdmissionRaceTests(unittest.TestCase):
    def test_worker_reads_disabled_state_after_waiting_for_real_flock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="updater-admission-race-") as temp:
            root = Path(temp)
            os.chmod(root, 0o700)
            state = root / "state"
            routing = state / "routing"
            routing.mkdir(parents=True, mode=0o700)
            os.chmod(state, 0o700)
            config = routing / "auto-update.yaml"
            config.write_text(
                "schema_version: 1\nenabled: true\nschedule: daily\nupdated_at: null\n",
                encoding="utf-8",
            )
            os.chmod(config, 0o600)

            lock_path = routing / "auto-update.lock"
            read_marker = root / "read-config.marker"
            recovery_marker = root / "recovery.marker"

            with lock_path.open("a+") as held_lock:
                os.chmod(lock_path, 0o600)
                fcntl.flock(held_lock.fileno(), fcntl.LOCK_EX)
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        CHILD,
                        str(ROOT / "lib"),
                        str(state),
                        str(lock_path),
                        str(read_marker),
                        str(recovery_marker),
                    ],
                    cwd=ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    deadline = time.monotonic() + 3.0
                    while process.poll() is None and time.monotonic() < deadline:
                        if read_marker.exists():
                            break
                        time.sleep(0.02)

                    self.assertIsNone(
                        process.poll(),
                        "scheduled worker should be waiting for the held admission flock",
                    )
                    self.assertFalse(
                        read_marker.exists(),
                        "scheduled worker read enabled=true before acquiring the admission flock",
                    )

                    # Model the Disable transaction while it owns the same lock.
                    config.write_text(
                        "schema_version: 1\nenabled: false\nschedule: daily\nupdated_at: null\n",
                        encoding="utf-8",
                    )
                    with config.open("rb") as stream:
                        os.fsync(stream.fileno())
                finally:
                    fcntl.flock(held_lock.fileno(), fcntl.LOCK_UN)

            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=3)
                self.fail(
                    "scheduled worker did not leave the admission lock; "
                    f"stdout={stdout!r}; stderr={stderr!r}"
                )

            self.assertEqual(
                process.returncode,
                0,
                f"scheduled worker failed; stdout={stdout!r}; stderr={stderr!r}",
            )
            self.assertEqual(stdout.strip(), "SKIPPED_DISABLED")
            self.assertTrue(read_marker.is_file(), "worker never read the config after admission")
            self.assertFalse(recovery_marker.exists(), "disabled worker entered recovery")


if __name__ == "__main__":
    unittest.main(verbosity=2)
