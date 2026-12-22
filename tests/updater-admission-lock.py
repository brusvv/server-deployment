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
    if mode == "hold":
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
        settings = updater.read_config()
        print("SKIPPED_DISABLED" if settings["enabled"] is False else "STALE_ENABLED", flush=True)
    elif mode == "recover":
        updater.STATE = pathlib.Path(sys.argv[4])
        updater.CONFIG = updater.STATE / "routing" / "auto-update.yaml"
        updater._require_typed_tty_confirmation = lambda expected, prompt: True
        class FakeLifecycle:
            def __init__(self, store, systemd_dir=None):
                pass
            def recover_disable(self, specs, persist_disabled, confirmation):
                print(specs[1]["directive_value"], flush=True)
                return {"status": "RECOVERED"}
        updater.SystemdUnitLifecycle = FakeLifecycle
        print(updater._recover_existing_units_under_admission(False)["mode"], flush=True)
    else:
        raise SystemExit("unknown child mode")
"""


PUBLIC_CHILD = r"""
import pathlib, sys
sys.path.insert(0, sys.argv[1])
import routing.source_auto_update as updater

state = pathlib.Path(sys.argv[2])
updater.STATE = state
updater.CONFIG = state / "routing" / "auto-update.yaml"
updater.LOCK = pathlib.Path(sys.argv[3])
updater.PENDING = state / "routing" / "pending" / "source-update"
updater.BACKUPS = state / "routing" / "backups" / "source-auto-update"
updater.SYSTEMD = state / "systemd"
mode = sys.argv[4]
marker = pathlib.Path(sys.argv[5])

def mark(label="entered"):
    marker.write_text(label, encoding="utf-8")

class TTYProxy:
    def __init__(self, stream):
        self.stream = stream
    def isatty(self):
        return True
    def __getattr__(self, name):
        return getattr(self.stream, name)

if mode == "run_update":
    original_read = updater.read_config
    def tracked_read():
        mark("read_config")
        return original_read()
    updater.read_config = tracked_read
    result = updater.run_update(scheduled=True)
    print(result["mode"])

elif mode == "scheduled_gate":
    recovery_marker = marker.with_name(marker.name + ".recovery")
    updater._capture_active_source_inputs = lambda: ({}, {})

    def unexpected_recovery():
        recovery_marker.write_text("reached", encoding="utf-8")
        return {"mode": "NO_PENDING_RECOVERY", "recovered": []}

    updater.recover_incomplete_promotions = unexpected_recovery

    class InactiveOwnership:
        def __init__(self, store, systemd_dir=None):
            pass

        def verify_active(self, specs):
            mark("ownership-gate")
            raise updater.UpdateError("Ownership ledger is not ACTIVE")

    updater.SystemdUnitLifecycle = InactiveOwnership
    try:
        updater.run_update(scheduled=True)
    except updater.UpdateError as exc:
        print("EXPECTED_BLOCKED:" + str(exc))
    else:
        raise SystemExit("scheduled source update bypassed the ACTIVE Ownership gate")

elif mode == "configure":
    original_read = updater.read_config
    def tracked_read():
        mark("read_config")
        return original_read()
    updater.read_config = tracked_read
    class FakeLifecycle:
        def disable(self, specs, persist_disabled):
            mark("lifecycle_disable")
            return {
                "status": "DISABLED",
                "scheduler_state": "inactive",
                "ownership_lifecycle": "DISABLED",
                "resources": [],
            }
    updater._systemd_lifecycle = lambda specs: FakeLifecycle()
    result = updater.configure(False)
    print(result["mode"])

elif mode == "initialize":
    updater._require_typed_tty_confirmation = lambda expected, prompt: (mark("confirmation") or True)
    def fake_initialize_store(state_dir):
        mark("ownership_store_initialize")
        return object()
    updater.initialize_empty_ownership_store = fake_initialize_store
    result = updater.initialize_ownership_ledger()
    print(result["mode"])

elif mode == "recover":
    updater._require_typed_tty_confirmation = lambda expected, prompt: (mark("confirmation") or True)
    class FakeLifecycle:
        def __init__(self, store, systemd_dir=None):
            pass
        def recover_disable(self, specs, persist_disabled, confirmation):
            persist_disabled()
            return {"status": "RECOVERED"}
    updater.SystemdUnitLifecycle = FakeLifecycle
    result = updater.recover_existing_units(False)
    print(result["mode"])

elif mode == "adopt":
    updater._require_typed_tty_confirmation = lambda expected, prompt: (mark("confirmation") or True)
    def fake_initialize_store(state_dir):
        mark("ownership_store_initialize")
        return object()
    updater.initialize_empty_ownership_store = fake_initialize_store
    class FakeLifecycle:
        def __init__(self, store, systemd_dir=None):
            pass
        def adopt(self, specs, attestation_id, confirmation):
            mark("adopt")
            return {"status": "ADOPTED"}
    updater.SystemdUnitLifecycle = FakeLifecycle
    result = updater.adopt_existing_units()
    print(result["mode"])

elif mode == "approve":
    class ProbePath:
        def is_symlink(self):
            mark("pending_check")
            return False
        def is_dir(self):
            return False
    updater.PENDING = ProbePath()
    sys.stdin = TTYProxy(sys.stdin)
    sys.stdout = TTYProxy(sys.stdout)
    try:
        updater.approve_pending()
    except updater.UpdateError as exc:
        print("EXPECTED_BLOCKED:" + str(exc))
    else:
        raise AssertionError("approve_pending unexpectedly passed an absent-candidate guard")

elif mode == "rollback":
    class ProbePath:
        def is_symlink(self):
            mark("backup_check")
            return False
        def exists(self):
            return False
        def is_dir(self):
            return False
    updater.BACKUPS = ProbePath()
    sys.stdin = TTYProxy(sys.stdin)
    sys.stdout = TTYProxy(sys.stdout)
    try:
        updater.rollback_latest()
    except updater.UpdateError as exc:
        print("EXPECTED_BLOCKED:" + str(exc))
    else:
        raise AssertionError("rollback_latest unexpectedly passed an absent-backup guard")

else:
    raise SystemExit("unknown public entrypoint mode")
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

    def _cleanup_process(self, process):
        if process.poll() is None:
            process.kill()
        try:
            process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=3)
        finally:
            for pipe in (process.stdout, process.stderr):
                if pipe is not None and not pipe.closed:
                    pipe.close()

    def child(self, mode, *args):
        process = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(ROOT / "lib"), str(self.lock), mode, *map(str, args)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(self._cleanup_process, process)
        return process

    def finish(self, process, timeout=5):
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                stdout, stderr = process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                self._cleanup_process(process)
                self.fail("admission subprocess did not terminate after kill")
            self.fail(f"admission subprocess timed out; stdout={stdout!r}; stderr={stderr!r}")
        finally:
            if process.poll() is not None:
                for pipe in (process.stdout, process.stderr):
                    if pipe is not None and not pipe.closed:
                        pipe.close()
        self.assertEqual(process.returncode, 0, f"stdout={stdout!r}; stderr={stderr!r}")
        return stdout

    def state_fixture(self, schedule="daily", enabled=False, name=None):
        state = self.root / (name or ("state-" + schedule))
        routing = state / "routing"
        routing.mkdir(parents=True, mode=0o700)
        os.chmod(state, 0o700)
        config = routing / "auto-update.yaml"
        config.write_text(f"""schema_version: 1
enabled: {str(enabled).lower()}
schedule: {schedule}
updated_at: null
""")
        os.chmod(config, 0o600)
        return state, config

    def test_disable_wins_and_waiter_reads_fresh_disabled_config(self):
        state, config = self.state_fixture(enabled=True)
        with updater.state_lock():
            waiter = self.child("scheduled", state)
            time.sleep(0.15)
            self.assertIsNone(waiter.poll(), "scheduled process bypassed the held admission lease")
            config.write_text("""schema_version: 1
enabled: false
schedule: daily
updated_at: null
""")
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
        state, config = self.state_fixture(schedule="daily", enabled=False)
        with updater.state_lock():
            transition = self.child("recover", state)
            time.sleep(0.15)
            self.assertIsNone(transition.poll(), "Ownership recovery bypassed the shared admission lease")
            config.write_text("""schema_version: 1
enabled: false
schedule: weekly
updated_at: null
""")
        output = self.finish(transition)
        self.assertIn("Mon *-*-* 04:23:00 UTC", output)
        self.assertIn("RECOVERED", output)

    def test_all_queued_stale_invocations_observe_disabled_state(self):
        state, config = self.state_fixture(enabled=True)
        with updater.state_lock():
            waiters = [self.child("scheduled", state) for _ in range(4)]
            time.sleep(0.2)
            config.write_text("""schema_version: 1
enabled: false
schedule: daily
updated_at: null
""")
        for waiter in waiters:
            self.assertEqual(self.finish(waiter).strip(), "SKIPPED_DISABLED")

    def test_concurrent_scheduled_invocations_are_serialized(self):
        log = self.root / "events.log"
        workers = [self.child("append", log, 0.12) for _ in range(3)]
        for worker in workers:
            self.finish(worker)
        events = log.read_text().splitlines()
        self.assertEqual(events, ["start", "end"] * 3, f"event log must contain six real newline-delimited events: {log.read_text()!r}")
        self.assertNotIn("\\n", log.read_text(), "event log contains literal backslash-n sequences")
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
        stdout, stderr = crashed.communicate(timeout=3)
        self.assertNotEqual(crashed.returncode, 0, f"crash process unexpectedly succeeded: {stdout!r} {stderr!r}")
        contender = self.child("hold", self.root / "after-crash", 0)
        self.finish(contender, timeout=3)
        self.assertTrue((self.root / "after-crash").exists())

    def test_lock_contract_has_no_nested_public_reacquisition(self):
        source = (ROOT / "lib/routing/source_auto_update.py").read_text()
        self.assertIn("def _configure_under_admission(", source)
        self.assertIn("def _recover_existing_units_under_admission(", source)
        self.assertIn("def _adopt_existing_units_under_admission(", source)
        import ast
        module = ast.parse(source)
        run_update = next(node for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run_update")
        admission = next((node for node in run_update.body if isinstance(node, ast.With) and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Name)
            and item.context_expr.func.id == "state_lock"
            for item in node.items
        )), None)
        self.assertIsNotNone(admission, "run_update must acquire the canonical admission lease")
        first = admission.body[0]
        self.assertIsInstance(first, ast.Assign, "config must be read as the first operation under admission")
        self.assertIsInstance(first.value, ast.Call)
        self.assertIsInstance(first.value.func, ast.Name)
        self.assertEqual(first.value.func.id, "read_config")
        self.assertEqual([target.id for target in first.targets if isinstance(target, ast.Name)], ["settings"])
        self.assertNotIn("nullcontext", source)
        lifecycle = (ROOT / "lib/ownership/systemd_lifecycle.py").read_text()
        self.assertIn('name = ".routing-source-units.lock"', lifecycle)
        self.assertIn('LOCK_FILENAME = ".ledger.lock"', (ROOT / "lib/ownership/store.py").read_text())


    def public_child(self, mode, state, marker):
        process = subprocess.Popen(
            [
                sys.executable, "-c", PUBLIC_CHILD,
                str(ROOT / "lib"), str(state), str(self.lock), mode, str(marker),
            ],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(self._cleanup_process, process)
        return process

    def assert_public_entrypoint_waits(self, mode, *, enabled=False, expected):
        state, _config = self.state_fixture(
            enabled=enabled,
            name="public-" + mode,
        )
        marker = self.root / ("public-" + mode + ".entered")
        with updater.state_lock():
            process = self.public_child(mode, state, marker)
            time.sleep(0.2)
            self.assertIsNone(
                process.poll(),
                f"{mode} public entrypoint bypassed the admission lease",
            )
            self.assertFalse(
                marker.exists(),
                f"{mode} reached its protected body before admission",
            )
        output = self.finish(process)
        self.assertTrue(marker.is_file(), f"{mode} never reached its protected body")
        self.assertIn(expected, output)

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_run_update_waits_before_reading_config(self):
        self.assert_public_entrypoint_waits(
            "run_update", enabled=False, expected="SKIPPED_DISABLED"
        )

    @unittest.skipUnless(os.geteuid() == 0, "scheduled Ownership gate test requires root; CI runs this suite via sudo")
    def test_scheduled_recovery_requires_live_active_ownership(self):
        state, _config = self.state_fixture(
            enabled=True,
            name="scheduled-ownership-gate",
        )
        marker = self.root / "scheduled-ownership-gate.entered"
        recovery_marker = marker.with_name(marker.name + ".recovery")
        with updater.state_lock():
            process = self.public_child("scheduled_gate", state, marker)
            time.sleep(0.2)
            self.assertIsNone(
                process.poll(),
                "scheduled run bypassed the canonical admission lease",
            )
            self.assertFalse(
                marker.exists(),
                "scheduled run inspected Ownership before acquiring admission",
            )
        output = self.finish(process)
        self.assertIn("EXPECTED_BLOCKED:Ownership ledger is not ACTIVE", output)
        self.assertTrue(marker.is_file(), "scheduled run did not reach the live Ownership gate")
        self.assertEqual(marker.read_text(encoding="utf-8"), "ownership-gate")
        self.assertFalse(
            recovery_marker.exists(),
            "scheduled run attempted source-journal recovery without ACTIVE Ownership",
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_configure_disable_waits_before_lifecycle(self):
        self.assert_public_entrypoint_waits(
            "configure", enabled=True, expected="AUTO_UPDATE_DISABLED"
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_initialize_ownership_ledger_waits_for_admission(self):
        self.assert_public_entrypoint_waits(
            "initialize", enabled=False, expected="OWNERSHIP_LEDGER_INITIALIZED"
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_recover_existing_units_waits_for_admission(self):
        self.assert_public_entrypoint_waits(
            "recover", enabled=False, expected="RECOVERED"
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_adopt_existing_units_waits_for_admission(self):
        self.assert_public_entrypoint_waits(
            "adopt", enabled=False, expected="ADOPTED"
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_approve_pending_waits_before_candidate_inspection(self):
        self.assert_public_entrypoint_waits(
            "approve", enabled=False, expected="EXPECTED_BLOCKED:"
        )

    @unittest.skipUnless(os.geteuid() == 0, "public entrypoint tests require root; CI runs this suite via sudo")
    def test_public_rollback_latest_waits_before_backup_inspection(self):
        self.assert_public_entrypoint_waits(
            "rollback", enabled=False, expected="EXPECTED_BLOCKED:"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
