#!/usr/bin/env python3
"""Exercise the shell-facing installer journal CLI against isolated state."""
from __future__ import annotations
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "lib" / "installer_execution_journal_cli.py"
class JournalCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.env = dict(os.environ, STATE_DIR=str(Path(temp.name) / "state"))
    def call_cli(self, *args, check=True):
        result = subprocess.run([sys.executable, str(CLI), *args], env=self.env, text=True, capture_output=True, check=False)
        if check: self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result
    def test_profile_run_and_stage_lifecycle(self):
        run = self.call_cli("begin", "--profile", "test-profile", "--entrypoint", "profile-menu",
            "--owner-pid", str(os.getpid()), "--stage", "domain-wizard:1:0",
            "--stage", "preflight:0:0", "--stage", "system:1:0").stdout.strip()
        self.call_cli("start", run, "domain-wizard")
        self.call_cli("assert-running", run, "domain-wizard")
        refused = self.call_cli("assert-running", run, "preflight", check=False)
        self.assertEqual(refused.returncode, 2)
        self.call_cli("finish", run, "domain-wizard", "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "APPLIED")
        self.call_cli("start", run, "preflight")
        self.call_cli("finish", run, "preflight", "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "NO_CHANGE")
        self.call_cli("start", run, "system")
        worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            self.call_cli("worker-start", run, "system", "--pid", str(worker.pid))
            state = json.loads(self.call_cli("status", run).stdout)
            self.assertEqual(state["stages"][2]["worker_states"],
                             [{"pid": worker.pid, "state": "ALIVE"}])
            worker.kill()
            worker.wait(timeout=5)
            self.call_cli("worker-finish", run, "system", "--pid", str(worker.pid))
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait(timeout=5)
        self.call_cli("finish", run, "system", "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "APPLIED")
        self.assertEqual(self.call_cli("finish-run", run).stdout.strip(), "COMPLETED")
        state = json.loads(self.call_cli("status", run).stdout)
        self.assertEqual(state["status"], "COMPLETED")
        self.assertEqual([x["id"] for x in state["stages"]], ["domain-wizard", "preflight", "system"])
    def test_uncertain_mutation_returns_recovery_required(self):
        run = self.call_cli("begin", "--profile", "test-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0").stdout.strip()
        self.call_cli("start", run, "system")
        self.call_cli("finish", run, "system", "--outcome", "FAILED", "--exit-code", "1", "--effect-state", "UNKNOWN")
        closed = self.call_cli("finish-run", run, check=False)
        self.assertEqual(closed.returncode, 3)
        self.assertEqual(closed.stdout.strip(), "RECOVERY_REQUIRED")
    def test_cli_reconciles_dead_owner_between_stages_without_decisions(self):
        state = self.env["STATE_DIR"]
        child_code = (
            "import os,sys,time; "
            f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
            "import installer_execution_journal as j; "
            f"run=j.begin_run('test-profile',[{{'id':'system','mutating':True}},{{'id':'remnawave','mutating':True}}],'legacy-direct',os.getpid(),state_dir={state!r}); "
            f"j.start_stage(run,'system',state_dir={state!r}); "
            f"j.finish_stage(run,'system','SUCCEEDED',0,'APPLIED',state_dir={state!r}); "
            "print(run,flush=True); time.sleep(30)"
        )
        child = subprocess.Popen([sys.executable, "-B", "-c", child_code],
                                 text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            run = child.stdout.readline().strip()
            self.assertTrue(run)
        finally:
            child.kill()
            child.wait(timeout=5)
        state_view = json.loads(self.call_cli("status", run).stdout)
        self.assertEqual(state_view["status"], "RECOVERY_REQUIRED")
        self.assertEqual([x["status"] for x in state_view["stages"]], ["SUCCEEDED", "PENDING"])
        reconciled = self.call_cli("reconcile", run, "--confirm-workers-stopped", "--evidence-note",
                                   "verified completed stage and confirmed no later stage started")
        self.assertEqual(reconciled.stdout.strip(), "CANCELLED")
        new_run = self.call_cli("begin", "--profile", "test-profile", "--entrypoint", "legacy-direct",
                                "--owner-pid", str(os.getpid()), "--stage", "system:1:0")
        self.assertTrue(new_run.stdout.strip())

    def test_cli_reconciles_a_dead_owner_with_explicit_evidence(self):
        state = self.env["STATE_DIR"]
        child_code = (
            "import os,signal,sys; "
            f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
            "import installer_execution_journal as j; "
            f"run=j.begin_run('test-profile',[{{'id':'system','mutating':True}}],'legacy-direct',os.getpid(),state_dir={state!r}); "
            f"j.start_stage(run,'system',state_dir={state!r}); "
            "print(run,flush=True); os.kill(os.getpid(),signal.SIGKILL)"
        )
        child = subprocess.run([sys.executable, "-B", "-c", child_code], text=True,
                               capture_output=True, check=False)
        self.assertLess(child.returncode, 0)
        run = child.stdout.strip()
        state_view = json.loads(self.call_cli("status", run).stdout)
        self.assertEqual(state_view["status"], "RECOVERY_REQUIRED")
        missing = self.call_cli("reconcile", run, "--confirm-workers-stopped", "--evidence-note",
                                "verified system stage effects on disposable fixture", check=False)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("decisions must cover exactly", missing.stderr)
        reconciled = self.call_cli("reconcile", run, "--decision", "system:APPLIED", "--confirm-workers-stopped",
                                   "--evidence-note", "verified system stage effects on disposable fixture")
        self.assertEqual(reconciled.stdout.strip(), "FAILED")
        self.assertEqual(json.loads(self.call_cli("status", run).stdout)["status"], "FAILED")
    def test_begin_reports_safe_recovery_commands_for_uncertain_run(self):
        state = self.env["STATE_DIR"]
        child_code = (
            "import os,signal,sys; "
            f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
            "import installer_execution_journal as j; "
            f"run=j.begin_run('test-profile',[{{'id':'system','mutating':True}}],'legacy-direct',os.getpid(),state_dir={state!r}); "
            f"j.start_stage(run,'system',state_dir={state!r}); "
            "print(run,flush=True); os.kill(os.getpid(),signal.SIGKILL)"
        )
        child = subprocess.run([sys.executable, "-B", "-c", child_code], text=True,
                               capture_output=True, check=False)
        self.assertLess(child.returncode, 0)
        run = child.stdout.strip()
        blocked = self.call_cli(
            "begin", "--profile", "next-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0", check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn(f"run {run} requires operator reconciliation", blocked.stderr)
        self.assertIn(f"status {run}", blocked.stderr)
        self.assertIn(f"reconcile {run}", blocked.stderr)
        self.assertIn("--decision system:EFFECT_STATE", blocked.stderr)
        self.assertIn("--evidence-note", blocked.stderr)
        self.assertIn("--confirm-workers-stopped", blocked.stderr)
        self.assertIn("descendant/worker processes", blocked.stderr)
        self.assertIn("does not retry, resume, or apply", blocked.stderr)
        self.assertNotIn('"stages"', blocked.stderr)
        self.assertNotIn("recovery_note", blocked.stderr)

    def test_begin_reports_no_decision_recovery_and_allows_new_run_after_reconcile(self):
        state = self.env["STATE_DIR"]
        child_code = (
            "import os,sys,time; "
            f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
            "import installer_execution_journal as j; "
            f"run=j.begin_run('test-profile',[{{'id':'system','mutating':True}},{{'id':'remnawave','mutating':True}}],'legacy-direct',os.getpid(),state_dir={state!r}); "
            f"j.start_stage(run,'system',state_dir={state!r}); "
            f"j.finish_stage(run,'system','SUCCEEDED',0,'APPLIED',state_dir={state!r}); "
            "print(run,flush=True); time.sleep(30)"
        )
        child = subprocess.Popen([sys.executable, "-B", "-c", child_code],
                                 text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            run = child.stdout.readline().strip()
            self.assertTrue(run)
        finally:
            child.kill()
            child.wait(timeout=5)
        blocked = self.call_cli(
            "begin", "--profile", "next-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0", check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn(f"status {run}", blocked.stderr)
        self.assertIn(f"reconcile {run} --confirm-workers-stopped --evidence-note", blocked.stderr)
        self.assertNotIn(f"reconcile {run} --decision", blocked.stderr)
        self.assertIn("does not retry, resume, or apply", blocked.stderr)
        reconciled = self.call_cli(
            "reconcile", run, "--confirm-workers-stopped", "--evidence-note",
            "verified completed stage and confirmed no later stage started",
        )
        self.assertEqual(reconciled.returncode, 0)
        self.assertEqual(reconciled.stdout.strip(), "CANCELLED")
        next_run = self.call_cli(
            "begin", "--profile", "next-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0",
        )
        self.assertEqual(next_run.returncode, 0)
        self.assertTrue(next_run.stdout.strip())

    def test_parent_death_leaves_worker_alive_and_reconcile_requires_explicit_confirmation(self):
        state = self.env["STATE_DIR"]
        owner_code = (
            "import os,subprocess,sys,time; "
            f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
            "import installer_execution_journal as j; "
            f"run=j.begin_run('test-profile',[{{'id':'system','mutating':True}}],'profile-menu',os.getpid(),state_dir={state!r}); "
            f"j.start_stage(run,'system',state_dir={state!r}); "
            "worker=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
            "print(str(run)+' '+str(worker.pid),flush=True); time.sleep(60)"
        )
        owner = subprocess.Popen([sys.executable, "-B", "-c", owner_code], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        worker_pid = None
        try:
            line = owner.stdout.readline().strip()
            self.assertEqual(len(line.split()), 2, line)
            run, worker_text = line.split()
            worker_pid = int(worker_text)
            owner.kill()
            owner.wait(timeout=5)
            state_view = json.loads(self.call_cli("status", run).stdout)
            self.assertEqual(state_view["status"], "RECOVERY_REQUIRED")
            self.assertEqual(state_view["owner_state"], "DEAD")
            stat_path = Path(f"/proc/{worker_pid}/stat")
            self.assertTrue(stat_path.exists(), "worker unexpectedly exited with owner")
            raw = stat_path.read_text(encoding="ascii")
            worker_state = raw[raw.rfind(")") + 1:].split()[0]
            self.assertNotIn(worker_state, {"Z", "X"})
            refused = self.call_cli("reconcile", run, "--decision", "system:APPLIED", "--evidence-note", "fixture effects checked", check=False)
            self.assertEqual(refused.returncode, 2)
            self.assertIn("--confirm-workers-stopped", refused.stderr)
            os.kill(worker_pid, 15)
            for _ in range(100):
                try:
                    raw = stat_path.read_text(encoding="ascii")
                    worker_state = raw[raw.rfind(")") + 1:].split()[0]
                except FileNotFoundError:
                    worker_state = "X"
                    break
                if worker_state in {"Z", "X"}:
                    break
                import time
                time.sleep(0.02)
            self.assertIn(worker_state, {"Z", "X"})
            reconciled = self.call_cli("reconcile", run, "--decision", "system:APPLIED", "--confirm-workers-stopped", "--evidence-note", "worker stopped, linked child journals inspected, effects checked on fixture")
            self.assertEqual(reconciled.stdout.strip(), "FAILED")
        finally:
            if owner.poll() is None:
                owner.kill()
                owner.wait(timeout=5)
            if worker_pid is not None:
                try:
                    os.kill(worker_pid, 9)
                except ProcessLookupError:
                    pass

    def test_begin_reports_live_owner_without_parallel_mutation(self):
        run = self.call_cli(
            "begin", "--profile", "test-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0",
        ).stdout.strip()
        blocked = self.call_cli(
            "begin", "--profile", "next-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0", check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn(run, blocked.stderr)
        self.assertIn("live installer process", blocked.stderr)
        self.assertIn(f"status {run}", blocked.stderr)
        self.assertIn("Do not start a parallel mutating installer operation", blocked.stderr)
        self.assertNotIn('"stages"', blocked.stderr)

    def test_begin_reports_corrupt_journal_without_repair_instructions(self):
        installer = Path(self.env["STATE_DIR"]) / "installer"
        installer.mkdir(parents=True, mode=0o700)
        runs = installer / "runs"
        runs.mkdir(mode=0o700)
        damaged = runs / "11111111-1111-4111-8111-111111111111.json"
        damaged.write_text("{ invalid journal record", encoding="utf-8")
        blocked = self.call_cli(
            "begin", "--profile", "next-profile", "--entrypoint", "legacy-direct",
            "--owner-pid", str(os.getpid()), "--stage", "system:1:0", check=False,
        )
        self.assertEqual(blocked.returncode, 2)
        self.assertIn("automatic continuation is blocked", blocked.stderr)
        self.assertIn("one or more journal records are unreadable", blocked.stderr)
        self.assertIn("Preserve the journal files", blocked.stderr)
        self.assertNotIn(damaged.name, blocked.stderr)
        self.assertIn("do not delete or move", blocked.stderr)
        self.assertNotIn("invalid journal record", blocked.stderr)
        self.assertTrue(damaged.exists())

if __name__ == "__main__": unittest.main()
