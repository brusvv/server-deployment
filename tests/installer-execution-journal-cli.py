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
        self.call_cli("finish", run, "domain-wizard", "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "APPLIED")
        self.call_cli("start", run, "preflight")
        self.call_cli("finish", run, "preflight", "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "NO_CHANGE")
        self.call_cli("start", run, "system")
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
if __name__ == "__main__": unittest.main()
