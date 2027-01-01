#!/usr/bin/env python3
"""Tests for the fail-closed Host Binding result consumed by the installer journal."""
from __future__ import annotations

import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.whitelist import host_binding_cli as cli
from routing.whitelist.api import WhitelistAPIError


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


class HostBindingJournalResultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.result = Path(self.temp.name) / "result"
        fd = os.open(self.result, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def invoke(self, *, answer: str = "APPLY", apply_result=None):
        plan = {"status": "READY", "plan_sha256": "a" * 64}
        stdout = _TTY()
        stderr = io.StringIO()
        if isinstance(apply_result, BaseException) or callable(apply_result):
            apply_patch = mock.patch.object(cli.host_binding, "apply", side_effect=apply_result)
        else:
            apply_patch = mock.patch.object(cli.host_binding, "apply", return_value=apply_result)
        with (
            mock.patch.object(cli.host_binding, "preview", return_value=plan),
            apply_patch as apply,
            mock.patch.object(cli.sys, "stdin", _TTY("")),
            mock.patch.object(cli.sys, "stdout", stdout),
            mock.patch.object(cli.sys, "stderr", stderr),
            mock.patch("builtins.input", return_value=answer),
        ):
            code = cli.main([
                "apply", "--config-profile-uuid", "11111111-1111-4111-8111-111111111111",
                "--result-file", str(self.result),
            ])
        fields = {}
        for line in self.result.read_text(encoding="utf-8").splitlines():
            key, value = line.split("=", 1)
            fields[key] = value
        return code, fields, apply

    def test_applied_result_includes_recovery_backup(self) -> None:
        backup = "/var/lib/server-deployment/routing/backups/xray-host-binding.json"

        def apply_with_callback(*_args, result_callback=None, **_kwargs):
            self.assertIsNotNone(result_callback)
            result_callback(backup)
            return {"applied": True, "backup": backup}

        code, fields, apply = self.invoke(apply_result=apply_with_callback)
        self.assertEqual(code, 0)
        self.assertEqual(fields["outcome"], "APPLIED")
        self.assertEqual(fields["backup"], backup)
        apply.assert_called_once()

    def test_no_change_result(self) -> None:
        code, fields, _ = self.invoke(apply_result={"applied": False, "mode": "XRAY_HOST_BINDING_ALREADY_CURRENT"})
        self.assertEqual(code, 0)
        self.assertEqual(fields["outcome"], "NO_CHANGE")

    def test_declined_apply_is_cancelled_without_panel_write(self) -> None:
        code, fields, apply = self.invoke(answer="NO", apply_result={"applied": True})
        self.assertEqual(code, 1)
        self.assertEqual(fields["outcome"], "CANCELLED")
        apply.assert_not_called()

    def test_compensated_failure_is_rolled_back(self) -> None:
        error = WhitelistAPIError("simulated failure")
        error.effect_state = "ROLLED_BACK"
        error.backup_path = "/var/lib/server-deployment/routing/backups/recovery.json"
        code, fields, _ = self.invoke(apply_result=error)
        self.assertEqual(code, 1)
        self.assertEqual(fields["outcome"], "ROLLED_BACK")
        self.assertEqual(fields["backup"], error.backup_path)

    def test_unproven_compensation_is_unknown(self) -> None:
        error = WhitelistAPIError("compensation failed")
        error.effect_state = "UNKNOWN"
        error.backup_path = "/var/lib/server-deployment/routing/backups/recovery.json"
        code, fields, _ = self.invoke(apply_result=error)
        self.assertEqual(code, 1)
        self.assertEqual(fields["outcome"], "UNKNOWN")
        self.assertEqual(fields["backup"], error.backup_path)

    def test_unclassified_apply_exception_is_unknown(self) -> None:
        error = WhitelistAPIError("result persistence or apply outcome is ambiguous")
        code, fields, _ = self.invoke(apply_result=error)
        self.assertEqual(code, 1)
        self.assertEqual(fields["outcome"], "UNKNOWN")

    def test_not_required_does_not_call_apply(self) -> None:
        plan = {"status": "NOT_REQUIRED", "plan_sha256": "b" * 64}
        stdout = _TTY()
        with (
            mock.patch.object(cli.host_binding, "preview", return_value=plan),
            mock.patch.object(cli.host_binding, "apply") as apply,
            mock.patch.object(cli.sys, "stdin", _TTY("")),
            mock.patch.object(cli.sys, "stdout", stdout),
        ):
            code = cli.main([
                "apply", "--config-profile-uuid", "11111111-1111-4111-8111-111111111111",
                "--result-file", str(self.result),
            ])
        self.assertEqual(code, 0)
        self.assertEqual(self.result.read_text(encoding="utf-8").splitlines()[0], "outcome=NO_CHANGE")
        apply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
