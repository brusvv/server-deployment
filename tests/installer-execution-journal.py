#!/usr/bin/env python3
"""Installer execution journal: states, crash recovery, persistence, redaction."""
from __future__ import annotations

import errno
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import installer_execution_journal as journal  # noqa: E402

PLAN = [
    {"id": "preflight", "mutating": False},
    {"id": "system", "mutating": True},
    {"id": "proxy-stack", "mutating": True, "optional": True},
]


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name).resolve() / "state"
        self.runs = self.state / "installer" / "runs"

    def begin(self, plan=PLAN, pid=None):
        return journal.begin_run("remnawave-extended-plus", plan, "profile",
                                 pid or os.getpid(), "0c4b51ec", state_dir=self.state)

    def start(self, run, stage):
        return journal.start_stage(run, stage, state_dir=self.state)

    def finish(self, run, stage, outcome="SUCCEEDED", code=0, effect=None, detail=None):
        effect = effect or ("NOT_APPLICABLE" if stage == "preflight" else "APPLIED")
        return journal.finish_stage(run, stage, outcome, code, effect, detail,
                                    state_dir=self.state)

    def run_stage(self, run, stage, **kwargs):
        self.start(run, stage)
        return self.finish(run, stage, **kwargs)

    def close(self, run, **kwargs):
        return journal.finish_run(run, state_dir=self.state, **kwargs)

    def view(self, run):
        return journal.status(run, state_dir=self.state)

    def reconcile(self, run, decisions, note="checked on host: unit is absent"):
        return journal.reconcile(run, decisions, note, state_dir=self.state)

    def stored(self, run):
        return json.loads((self.runs / f"{run}.json").read_text(encoding="utf-8"))

    def stages(self, record):
        return {s["id"]: s for s in record["stages"]}

    def refused(self, call, *args, **kwargs):
        before = {p.name: p.read_bytes() for p in self.runs.glob("*.json")}
        with self.assertRaises(journal.JournalError):
            call(*args, **kwargs)
        self.assertEqual({p.name: p.read_bytes() for p in self.runs.glob("*.json")}, before)

    def dead_owner(self):
        """A run whose real owner process was killed while a stage was RUNNING."""
        code = (
            "import os, signal, sys\n"
            f"sys.path.insert(0, {str(LIB)!r})\n"
            "import installer_execution_journal as j\n"
            f"run = j.begin_run('p', {PLAN!r}, 'profile', os.getpid(), state_dir={str(self.state)!r})\n"
            f"j.start_stage(run, 'preflight', state_dir={str(self.state)!r})\n"
            f"j.finish_stage(run, 'preflight', 'SUCCEEDED', 0, 'NOT_APPLICABLE', state_dir={str(self.state)!r})\n"
            f"j.start_stage(run, 'system', state_dir={str(self.state)!r})\n"
            "print(run, flush=True)\n"
            "os.kill(os.getpid(), signal.SIGKILL)\n"
        )
        result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(result.returncode, -signal.SIGKILL, result.stderr)
        return result.stdout.strip()


class LifecycleTests(Base):
    def test_successful_run_keeps_declared_order_and_private_modes(self):
        run = self.begin()
        for stage in ("preflight", "system", "proxy-stack"):
            self.assertEqual(self.start(run, stage), "RUNNING")
            self.finish(run, stage)
        self.assertEqual(self.close(run)["status"], "COMPLETED")
        self.assertEqual([s["id"] for s in self.stored(run)["stages"]], [s["id"] for s in PLAN])
        for path in (self.state / "installer", self.runs, self.state / "installer" / "locks"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700, path)
        for path in (self.runs / f"{run}.json", self.state / "installer/locks/journal.lock"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path)

    def test_invalid_transitions_change_nothing(self):
        run = self.begin()
        self.refused(self.start, run, "system")            # out of order
        self.refused(self.finish, run, "preflight")        # never started
        self.refused(self.close, run)                      # pending stages
        self.start(run, "preflight")
        self.refused(self.start, run, "preflight")         # no double execution
        self.refused(self.close, run)                      # running stage
        self.finish(run, "preflight")
        self.refused(self.start, run, "preflight")
        self.refused(self.finish, run, "preflight", outcome="FAILED", code=1)
        self.refused(self.start, run, "nope")
        self.refused(self.start, "00000000-0000-4000-8000-000000000000", "system")
        self.refused(self.start, "../../etc/passwd", "system")

    def test_registered_worker_must_stop_before_stage_finish(self):
        run = self.begin([{"id": "system", "mutating": True}])
        self.start(run, "system")
        worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            journal.register_worker(run, "system", worker.pid, state_dir=self.state)
            view = self.view(run)
            self.assertEqual(view["stages"][0]["worker_states"],
                             [{"pid": worker.pid, "state": "ALIVE"}])
            self.refused(self.finish, run, "system")
            worker.kill()
            worker.wait(timeout=5)
            journal.unregister_worker(run, "system", worker.pid, state_dir=self.state)
            self.finish(run, "system")
            self.assertEqual(self.close(run)["status"], "COMPLETED")
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=5)

    def test_malformed_declarations_and_results_are_refused(self):
        for plan in ([], [PLAN[0], PLAN[0]], [{"id": "a"}], [{"id": "a", "mutating": 1}],
                     [{"id": "A/..", "mutating": True}], [{"id": "a", "mutating": True, "x": 1}]):
            with self.subTest(plan=plan), self.assertRaises(journal.JournalError):
                self.begin(plan)
        for pid in (-1, True, 2 ** 30):
            with self.subTest(pid=pid), self.assertRaises(journal.JournalError):
                journal.begin_run("p", PLAN, "profile", pid, state_dir=self.state)
        self.assertFalse(self.state.exists())
        run = self.begin()
        self.run_stage(run, "preflight")
        self.start(run, "system")
        for outcome, code, effect in (
            ("DONE", 0, "APPLIED"), ("SUCCEEDED", 1, "APPLIED"), ("FAILED", 0, "PARTIAL"),
            ("SUCCEEDED", 0, "PARTIAL"), ("SUCCEEDED", 0, "UNKNOWN"), ("UNKNOWN", 1, "NO_CHANGE"),
            ("FAILED", 256, "UNKNOWN"), ("FAILED", True, "UNKNOWN"),
        ):
            with self.subTest(outcome=outcome, code=code, effect=effect):
                self.refused(self.finish, run, "system", outcome, code, effect)

    def test_failed_mutating_stage_needs_evidence_to_be_called_harmless(self):
        run = self.begin()
        self.run_stage(run, "preflight")
        self.start(run, "system")
        for effect in ("NO_CHANGE", "ROLLED_BACK"):
            self.refused(self.finish, run, "system", "FAILED", 1, effect)
        record = self.finish(run, "system", "FAILED", 1, "ROLLED_BACK", "rollback-verified")
        self.assertEqual(record["status"], "IN_PROGRESS")
        self.refused(self.start, run, "proxy-stack")  # a required stage failed
        self.assertEqual(self.close(run)["status"], "FAILED")

    def test_uncertain_results_stop_the_run_and_block_any_retry(self):
        for outcome, effect in (("FAILED", "UNKNOWN"), ("FAILED", "PARTIAL"), ("FAILED", "APPLIED"),
                                ("UNKNOWN", "UNKNOWN"), ("RECOVERY_REQUIRED", "PARTIAL"),
                                ("MANUAL_REQUIRED", "PARTIAL")):
            with self.subTest(outcome=outcome, effect=effect):
                self.setUp()
                run = self.begin()
                self.run_stage(run, "preflight")
                record = self.run_stage(run, "system", outcome=outcome, code=1, effect=effect)
                self.assertEqual(record["status"], "RECOVERY_REQUIRED")
                self.refused(self.start, run, "system")
                self.refused(self.start, run, "proxy-stack")
                self.refused(self.begin)
                self.assertEqual(self.close(run)["status"], "RECOVERY_REQUIRED")

    def test_warnings_cancellation_and_skips(self):
        run = self.begin()
        self.run_stage(run, "preflight")
        self.run_stage(run, "system")
        self.finish(run, "proxy-stack", "SKIPPED", 0, "NOT_APPLICABLE")
        self.assertEqual(self.close(run)["status"], "COMPLETED")
        run = self.begin()
        self.run_stage(run, "preflight")
        self.run_stage(run, "system")
        self.run_stage(run, "proxy-stack", outcome="MANUAL_REQUIRED", code=12, effect="NO_CHANGE")
        self.assertEqual(self.close(run)["status"], "COMPLETED_WITH_WARNINGS")
        run = self.begin()
        self.assertEqual(self.close(run, cancelled=True)["status"], "CANCELLED")
        self.refused(self.start, run, "preflight")

    def test_identical_finish_is_idempotent_and_rewrites(self):
        run = self.begin()
        self.run_stage(run, "preflight")
        inode = (self.runs / f"{run}.json").stat().st_ino
        self.finish(run, "preflight")
        self.assertNotEqual((self.runs / f"{run}.json").stat().st_ino, inode)


class RecoveryTests(Base):
    def test_killed_owner_is_reported_without_writing_then_reconciled(self):
        run = self.dead_owner()
        before = (self.runs / f"{run}.json").read_bytes()
        view = self.view(run)
        self.assertEqual((view["status"], view["owner_state"]), ("RECOVERY_REQUIRED", "DEAD"))
        self.assertEqual(self.stages(view)["system"]["status"], "UNKNOWN")
        self.assertEqual((self.runs / f"{run}.json").read_bytes(), before)
        with self.assertRaises(journal.JournalError):
            self.finish(run, "system")
        self.assertEqual(self.stored(run)["status"], "RECOVERY_REQUIRED")
        self.refused(self.begin)

    def test_reconcile_needs_exact_decisions_and_a_note_and_keeps_history(self):
        run = self.dead_owner()
        good = [{"stage_id": "system", "effect_state": "APPLIED"}]
        for decisions, note in (
            ([], "n"), (good, "   "), (good, "password=hunter2"),
            ([{"stage_id": "system", "effect_state": "UNKNOWN"}], "n"),
            (good + [{"stage_id": "preflight", "effect_state": "NO_CHANGE"}], "n"),
            (good + good, "n"),
        ):
            with self.subTest(decisions=decisions, note=note):
                self.refused(self.reconcile, run, decisions, note)
        record = self.reconcile(run, good)
        self.assertEqual(record["status"], "FAILED")
        history = record["reconciliation"]["decisions"][0]
        self.assertEqual((history["previous_status"], history["previous_effect_state"]),
                         ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(self.stages(record)["system"]["status"], "FAILED")
        self.refused(self.start, run, "proxy-stack")  # never resumed
        self.begin()                                   # a new run is allowed now

    def test_active_owner_cannot_be_reconciled_or_shadowed(self):
        run = self.begin()
        self.refused(self.reconcile, run, [])
        self.refused(self.begin)

    def test_owner_identity(self):
        run = self.begin()
        owner = self.stored(run)["owner"]
        self.assertEqual(journal.owner_state(owner), "ALIVE")
        self.assertEqual(journal.owner_state({**owner, "start_ticks": "1"}), "DEAD")  # PID reuse
        self.assertEqual(journal.owner_state({**owner, "boot_id": "other"}), "DEAD")  # reboot
        with mock.patch.object(journal, "_process_stat", side_effect=FileNotFoundError):
            self.assertEqual(journal.owner_state(owner), "DEAD")
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        state, ticks = journal._process_stat(child.pid)
        child.kill()
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)  # now a zombie
        self.assertEqual(journal.owner_state({**owner, "pid": child.pid, "start_ticks": ticks}), "DEAD")
        child.wait()

    def test_unverifiable_owner_is_fail_closed_and_not_persisted(self):
        run = self.begin()
        self.start(run, "preflight")
        for target, effect in (("_boot_id", {"return_value": None}),
                               ("_process_stat", {"side_effect": PermissionError})):
            with self.subTest(target=target), mock.patch.object(journal, target, **effect):
                self.assertEqual(self.view(run)["status"], "RECOVERY_REQUIRED")
                self.refused(self.finish, run, "preflight")
                self.refused(self.reconcile, run, [])
        self.assertEqual(self.stored(run)["status"], "IN_PROGRESS")


class PersistenceTests(Base):
    def corrupt(self, run, change):
        record = self.stored(run)
        change(record)
        (self.runs / f"{run}.json").write_text(json.dumps(record), encoding="utf-8")

    def test_status_without_state_creates_nothing(self):
        self.assertEqual(journal.status(state_dir=self.state),
                         {"schema_version": 1, "runs": [], "invalid": []})
        with self.assertRaises(journal.JournalError):
            self.view("00000000-0000-4000-8000-000000000000")
        self.assertFalse(self.state.exists())

    def test_damaged_records_are_diagnosed_and_block_writes(self):
        changes = {
            "truncated": None, "schema": lambda r: r.update(schema_version=2),
            "extra": lambda r: r.update(token="x"), "enum": lambda r: r.update(status="OK"),
            "two-running": lambda r: [s.update(status="RUNNING") for s in r["stages"][:2]],
            "closed-unsafe": lambda r: (r.update(status="COMPLETED"), r["stages"][0].update(
                status="UNKNOWN", effect_state="UNKNOWN")),
            "wrong-id": lambda r: r.update(run_id="00000000-0000-4000-8000-000000000000"),
        }
        for name, change in changes.items():
            with self.subTest(name=name):
                self.setUp()
                run = self.begin()
                path = self.runs / f"{run}.json"
                if change is None:
                    path.write_bytes(path.read_bytes()[:40])
                else:
                    self.corrupt(run, change)
                self.assertEqual(len(journal.status(state_dir=self.state)["invalid"]), 1)
                self.refused(self.begin)
                self.refused(self.start, run, "preflight")
                self.refused(self.view, run)

    def test_duplicate_keys_links_modes_and_symlinks_are_refused(self):
        run = self.begin()
        path = self.runs / f"{run}.json"
        original = path.read_bytes()
        path.write_bytes(b'{"status": "COMPLETED",' + original[1:])
        self.refused(self.view, run)
        path.write_bytes(original)
        os.chmod(path, 0o644)
        self.refused(self.view, run)
        os.chmod(path, 0o600)
        os.link(path, self.state / "second-name")
        self.refused(self.view, run)
        os.unlink(self.state / "second-name")
        os.rename(path, self.state / "moved")
        os.symlink(self.state / "moved", path)
        with self.assertRaises(journal.JournalError):
            self.view(run)

    def test_symlinked_or_open_directories_are_refused(self):
        elsewhere = self.state.parent / "elsewhere"
        elsewhere.mkdir(mode=0o700)
        self.state.mkdir(mode=0o700)
        os.symlink(elsewhere, self.state / "installer")
        with self.assertRaises(journal.JournalError):
            self.begin()
        self.assertEqual(os.listdir(elsewhere), [])
        os.unlink(self.state / "installer")
        (self.state / "installer").mkdir(mode=0o755)
        os.chmod(self.state / "installer", 0o755)
        with self.assertRaises(journal.JournalError):
            self.begin()

    @contextmanager
    def failing_fsync(self, directory):
        """Fail record files, or only the runs directory (after the rename)."""
        real, inode = os.fsync, self.runs.stat().st_ino

        def fail(descriptor):
            info = os.fstat(descriptor)
            if (info.st_ino == inode) if directory else stat.S_ISREG(info.st_mode):
                raise OSError(errno.EIO, "injected")
            real(descriptor)

        with mock.patch.object(os, "fsync", fail):
            yield

    def test_write_errors_are_reported_and_never_leave_partial_records(self):
        run = self.begin()
        path = self.runs / f"{run}.json"
        before = path.read_bytes()
        with self.failing_fsync(directory=False), self.assertRaises(OSError):
            self.start(run, "preflight")
        with mock.patch.object(os, "replace", side_effect=OSError(errno.ENOSPC, "full")), \
             self.assertRaises(OSError):
            self.start(run, "preflight")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(os.listdir(self.runs), [path.name])
        self.start(run, "preflight")

    def test_unsynced_directory_is_an_error_and_a_repeat_rewrites(self):
        run = self.begin()
        self.start(run, "preflight")
        with self.failing_fsync(directory=True):
            for _ in range(2):  # the identical repeat must not claim success
                with self.assertRaises(OSError):
                    self.finish(run, "preflight")
                # The rename happened, so the new state is visible but unproven.
                self.assertEqual(self.stages(self.stored(run))["preflight"]["status"], "SUCCEEDED")
        self.finish(run, "preflight")

    def test_sigkill_before_the_rename_keeps_the_previous_record(self):
        run = self.begin()
        path = self.runs / f"{run}.json"
        before = path.read_bytes()
        code = (
            "import os, signal, sys\n"
            f"sys.path.insert(0, {str(LIB)!r})\n"
            "import installer_execution_journal as j\n"
            "os.replace = lambda *a: os.kill(os.getpid(), signal.SIGKILL)\n"
            f"j.start_stage({run!r}, 'preflight', state_dir={str(self.state)!r})\n"
        )
        result = subprocess.run([sys.executable, "-B", "-c", code])
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.assertEqual(path.read_bytes(), before)
        leftovers = [n for n in os.listdir(self.runs) if n.startswith(".")]
        self.assertEqual(len(leftovers), 1)
        self.assertEqual(journal.status(state_dir=self.state)["invalid"], [])
        self.start(run, "preflight")  # the lock died with the process

    def test_concurrent_writers_lose_nothing(self):
        run = self.begin([{"id": "a", "mutating": True}])
        self.start(run, "a")
        errors = []

        def link(index):
            try:
                journal.link_operation(run, "a", "warp-masque", f"op-{index}",
                                       f"warp/{index}.json", state_dir=self.state)
                self.view(run)  # lock-free readers must never see a bad file
            except Exception as exc:  # collected for the assertion
                errors.append(exc)

        threads = [threading.Thread(target=link, args=(i,)) for i in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(self.stored(run)["stages"][0]["operations"]), 16)

    def test_lock_contention_between_processes_times_out_without_writing(self):
        run = self.begin()
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import fcntl,os,sys,time; f=os.open(sys.argv[1],os.O_RDWR);"
             "fcntl.flock(f,fcntl.LOCK_EX); print(flush=True); time.sleep(30)",
             str(self.state / "installer/locks/journal.lock")], stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            with mock.patch.object(journal, "LOCK_TIMEOUT", 0.1):
                self.refused(self.start, run, "preflight")
            self.assertEqual(self.view(run)["status"], "IN_PROGRESS")
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()

    def test_a_reader_holding_a_replaced_file_is_not_an_error(self):
        run = self.begin()
        real_open = os.open

        def open_then_replace(path, flags, *args, **kwargs):
            descriptor = real_open(path, flags, *args, **kwargs)
            if str(path).endswith(f"{run}.json"):
                (self.runs / ".new").write_bytes(Path(path).read_bytes())
                os.replace(self.runs / ".new", path)
            return descriptor

        with mock.patch.object(os, "open", open_then_replace):
            self.assertEqual(self.view(run)["status"], "IN_PROGRESS")

    def test_closed_and_unresolved_runs_are_all_retained(self):
        closed = []
        for _ in range(5):
            run = self.begin()
            self.close(run, cancelled=True)
            closed.append(run)
        unresolved = self.dead_owner()
        listed = {r["run_id"]: r["status"] for r in journal.status(state_dir=self.state)["runs"]}
        self.assertEqual(set(listed), {*closed, unresolved})
        self.assertEqual(listed[unresolved], "RECOVERY_REQUIRED")


class ContentTests(Base):
    def test_child_references_are_validated_and_stored_verbatim(self):
        run = self.begin()
        link = lambda *a: journal.link_operation(run, *a, state_dir=self.state)
        self.refused(link, "preflight", "warp-masque", "op", "warp/op.json")  # not started
        self.run_stage(run, "preflight")
        self.start(run, "system")
        for kind in sorted(journal.OPERATION_KINDS):
            link("system", kind, "op-1", f"/var/lib/x/{kind}.json")
        link("system", "warp-masque", "op-1", "/var/lib/x/warp-masque.json")  # repeat
        self.assertEqual(len(self.stored(run)["stages"][1]["operations"]), 5)
        for kind, operation, ref in (
            ("shell", "op", "a"), ("warp-masque", "op-1", "other"), ("warp-masque", "a b", "a"),
            ("warp-masque", "op", "../etc/passwd"), ("warp-masque", "op", "a//b"),
            ("warp-masque", "eyJhbGciOi.eyJzdWIiOi.c2ln", "a"), ("warp-masque", "op", ""),
        ):
            with self.subTest(kind=kind, operation=operation, ref=ref):
                self.refused(link, "system", kind, operation, ref)

    def test_secrets_never_reach_the_file_and_detail_is_bounded(self):
        secrets = {
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sigsigsig": "jwt {}",
            "hunter2-pass": "password={}", "two words secret": 'token: "{}"',
            "abc123def": "REMNAWAVE_API_TOKEN={}", "Zm9vOmJhcg==": "Authorization: Basic {}",
            "s3cretvalue": "curl --api-key {}", "pa55word": "https://admin:{}@panel.example",
            "3f2b8c1e-9d4a-4f6b-8a2c-1e5d7b9c0a4f": "client_token: {}",
            "cGF5bG9hZHBheWxvYWRwYXlsb2FkMTIzNDU2Nzg5MA==": "api_key: {}",
            "MIIEvQIBADANBg": "-----BEGIN PRIVATE KEY-----\n{}\n-----END PRIVATE KEY-----",
        }
        run = self.begin([{"id": f"s{i}", "mutating": True} for i in range(len(secrets) + 1)])
        for index, (secret, template) in enumerate(secrets.items()):
            self.run_stage(run, f"s{index}", effect="APPLIED", detail=template.format(secret))
            self.assertNotIn(secret, (self.runs / f"{run}.json").read_text(encoding="utf-8"))
        last = f"s{len(secrets)}"
        record = self.run_stage(run, last, effect="APPLIED", detail="token expired\n" + "a " * 900)
        detail = self.stages(record)[last]["detail"]
        self.assertTrue(detail.startswith("token expired a a"))
        self.assertEqual(len(detail), journal.MAX_DETAIL)


    def test_j05_contextual_redaction_preserves_diagnostics_and_readback(self):
        cases = [
            ("password is J05PasswordValue", "J05PasswordValue"),
            ('token: "J05 token value"', "J05 token value"),
            ("X-Auth: J05XAuthValue; retry stage", "J05XAuthValue"),
            ("Cookie: session=J05CookieA; refresh=J05CookieB", "J05CookieA"),
            ("Authorization: Bearer J05BearerCredential123; request failed", "J05BearerCredential123"),
            ("Authorization: Basic Sk9C...J05BasicCredential", "J05BasicCredential"),
            ("Authorization: Digest username=operator, response=J05DigestCredential; retry later", "J05DigestCredential"),
            ("https://user:J05UrlPassword@panel.example/api/status", "J05UrlPassword"),
            ("https://panel.example/sub/J05SubscriptionPathToken123456789; keep this diagnostic", "J05SubscriptionPathToken123456789"),
            ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.J05SignatureValue", "J05SignatureValue"),
            ("-----BEGIN PRIVATE KEY-----\\nJ05PrivateKeyMaterial\\n-----END PRIVATE KEY-----", "J05PrivateKeyMaterial"),
            ("REMNAWAVE_API_TOKEN=J05RemnawaveTokenValue", "J05RemnawaveTokenValue"),
            ("credential ghp_J05GitHubTokenCredential0123456789012345", "ghp_J05GitHubTokenCredential0123456789012345"),
            ("curl --api-key J05CommandLineApiKey", "J05CommandLineApiKey"),
        ]
        run = self.begin([{"id": f"j{i}", "mutating": True} for i in range(len(cases))])
        for index, (message, secret) in enumerate(cases):
            self.run_stage(run, f"j{index}", effect="APPLIED", detail="stage failed; " + message + "; retry later")
        raw = (self.runs / f"{run}.json").read_text(encoding="utf-8")
        for _message, secret in cases:
            self.assertNotIn(secret, raw)
        record = self.view(run)
        details = [stage["detail"] for stage in record["stages"]]
        for index, detail in enumerate(details):
            self.assertIn("stage failed;", detail)
            self.assertIn("[REDACTED]", detail)
            if index == 3:  # Cookie/Set-Cookie is redacted as one complete header.
                self.assertNotIn("retry later", detail)
            else:
                self.assertIn("retry later", detail)
        # Read-back applies the same policy to a pre-existing schema-v1 field.
        data = self.stored(run)
        data["stages"][0]["detail"] = "legacy password is J05LegacyValue; preserve context"
        (self.runs / f"{run}.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertNotIn("J05LegacyValue", json.dumps(self.view(run)))
        self.assertIn("preserve context", self.view(run)["stages"][0]["detail"])
        # Close this completed fixture before creating the separate recovery run.
        self.close(run)
        # Evidence notes are equally sensitive and are redacted on write/read.
        recovery_run = self.dead_owner()
        reconciled = self.reconcile(
            recovery_run,
            [{"stage_id": "system", "effect_state": "ROLLED_BACK"}],
            "operator verified host; password is J05EvidenceNoteSecret; service healthy",
        )
        note = reconciled["reconciliation"]["evidence_note"]
        evidence_path = self.runs / f"{recovery_run}.json"
        self.assertNotIn("J05EvidenceNoteSecret", evidence_path.read_text(encoding="utf-8"))
        self.assertIn("operator verified host", note)
        self.assertIn("service healthy", note)
        # Simulate an older schema-v1 evidence_note and verify read-back redacts it.
        legacy = self.stored(recovery_run)
        legacy["reconciliation"]["evidence_note"] = "legacy token is J05LegacyEvidenceSecret; keep context"
        evidence_path.write_text(json.dumps(legacy), encoding="utf-8")
        view = self.view(recovery_run)
        self.assertNotIn("J05LegacyEvidenceSecret", json.dumps(view))
        self.assertIn("keep context", view["reconciliation"]["evidence_note"])
        long = "diagnostic " + ("ordinary " * 200)
        limited = journal._sanitize(long, "detail")
        self.assertEqual(len(limited), journal.MAX_DETAIL)
        self.assertTrue(limited.startswith("diagnostic"))
        self.assertIn("DNS lookup failed", journal._sanitize("DNS lookup failed", "detail"))


if __name__ == "__main__":
    unittest.main()
