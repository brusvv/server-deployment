#!/usr/bin/env python3
"""Unit checks for the bilingual SNI bootstrap manager CLI."""
from __future__ import annotations

import argparse
import contextlib
import tempfile
import importlib.util
import io
import os
import pathlib
import subprocess
import sys
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "lib" / "haproxy_bootstrap_manager.py"
SPEC = importlib.util.spec_from_file_location("haproxy_bootstrap_manager_ux", MODULE_PATH)
manager = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(manager)


def test_status_localization() -> None:
    status = {
        "state": "ACTIVE",
        "listener_present": True,
        "bootstrap_port": 24444,
        "managed_block": True,
        "service_active": True,
        "xray_send_proxy": "1",
        "xray_accept_proxy_protocol_confirmed": "1",
        "listener": 'LISTEN 0 4096 *:24444 users:(("haproxy",pid=123))',
        "details": ["Sample operator detail"],
    }
    original = os.environ.get("SD_LANGUAGE")
    try:
        os.environ["SD_LANGUAGE"] = "ru"
        russian = io.StringIO()
        with contextlib.redirect_stdout(russian):
            manager.print_status(status)
        ru_text = russian.getvalue()
        assert "SNI bootstrap: ACTIVE" in ru_text
        assert "Listener HAProxy: есть (TCP/24444)" in ru_text
        assert "Управляемый блок конфигурации: есть" in ru_text
        assert "Служба HAProxy: активна" in ru_text
        assert "XRAY_SEND_PROXY: 1" in ru_text
        assert "Владелец listener:" in ru_text
        assert "ПРИМЕЧАНИЕ: Sample operator detail" in ru_text

        os.environ["SD_LANGUAGE"] = "en"
        english = io.StringIO()
        with contextlib.redirect_stdout(english):
            manager.print_status(status)
        en_text = english.getvalue()
        assert "HAProxy listener: present (TCP/24444)" in en_text
        assert "Managed config block: present" in en_text
        assert "HAProxy service: active" in en_text
        assert "NOTE: Sample operator detail" in en_text
        assert "Listener HAProxy: есть" not in en_text

        os.environ["SD_LANGUAGE"] = "ru_RU"
        regional = io.StringIO()
        with contextlib.redirect_stdout(regional):
            manager.print_status(status)
        assert "Служба HAProxy: активна" in regional.getvalue()
    finally:
        if original is None:
            os.environ.pop("SD_LANGUAGE", None)
        else:
            os.environ["SD_LANGUAGE"] = original


def test_argparse_help_localization() -> None:
    script = str(MODULE_PATH)
    env = os.environ.copy()
    env["SD_LANGUAGE"] = "ru"
    ru = subprocess.run(
        [sys.executable, script, "--help"], env=env, text=True,
        capture_output=True, check=False,
    )
    assert ru.returncode == 0, ru.stderr
    assert "Управление жизненным циклом временного SNI bootstrap." in ru.stdout, ru.stdout
    assert "показать состояние" in ru.stdout, ru.stdout

    env["SD_LANGUAGE"] = "en"
    en = subprocess.run(
        [sys.executable, script, "--help"], env=env, text=True,
        capture_output=True, check=False,
    )
    assert en.returncode == 0, en.stderr
    assert "Manage the temporary SNI bootstrap lifecycle." in en.stdout, en.stdout
    assert "show lifecycle status" in en.stdout, en.stdout


def test_main_error_localization() -> None:
    original = os.environ.get("SD_LANGUAGE")
    script = str(MODULE_PATH)
    try:
        os.environ["SD_LANGUAGE"] = "ru_RU"
        error_output = io.StringIO()
        with patch.object(manager, "get_status", side_effect=ValueError("synthetic status failure")), \
             patch.object(sys, "argv", [script, "status"]), \
             contextlib.redirect_stderr(error_output):
            code = manager.main()
        assert code == 1
        assert "ОШИБКА: synthetic status failure" in error_output.getvalue()
        assert "Traceback" not in error_output.getvalue()
    finally:
        if original is None:
            os.environ.pop("SD_LANGUAGE", None)
        else:
            os.environ["SD_LANGUAGE"] = original




def test_upstream_starts_only_after_ready_confirmation() -> None:
    events: list[str] = []
    calls = 0
    with tempfile.TemporaryDirectory() as temp:
        cli = pathlib.Path(temp) / "mtproxyl.sh"
        cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        cli.chmod(0o700)

        def fake_status(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            events.append("status-before" if calls == 1 else "status-after")
            return {"state": "OFF"} if calls == 1 else {"state": "ACTIVE"}

        def fake_subprocess_run(command, **kwargs):
            assert command == [str(cli), "start"], command
            assert kwargs["timeout"] == 30
            events.append("upstream-start")
            return subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(manager, "get_status", side_effect=fake_status), \
             patch.object(manager, "ask_profile_confirmation", side_effect=lambda: (events.append("READY") or True)), \
             patch.object(manager, "update_flags", side_effect=lambda *_args: (events.append("flags") or pathlib.Path(temp) / "flags.backup")), \
             patch.object(manager, "run_stage", side_effect=lambda mode, stage: (events.append(f"{mode}:{stage}") or 0)), \
             patch.object(manager.subprocess, "run", side_effect=fake_subprocess_run):
            args = argparse.Namespace(
                services_env=pathlib.Path(temp) / "services.env",
                config=pathlib.Path(temp) / "haproxy.cfg",
                service="test-haproxy.service",
                start_upstream=cli,
            )
            code = manager.enable(args)

    assert code == 0
    assert events == [
        "status-before", "READY", "upstream-start", "flags",
        "check:haproxy-bootstrap", "run:haproxy-bootstrap", "status-after",
    ], events


def test_upstream_refuses_writable_parent() -> None:
    with tempfile.TemporaryDirectory() as temp:
        writable_parent = pathlib.Path(temp) / "writable"
        writable_parent.mkdir()
        writable_parent.chmod(0o777)
        cli = writable_parent / "mtproxyl.sh"
        cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        cli.chmod(0o700)
        with patch.object(manager.subprocess, "run", side_effect=AssertionError("unsafe CLI must not execute")):
            code = manager.start_upstream_cli(cli)
        assert code == 11


def test_cancel_never_starts_upstream() -> None:
    events: list[str] = []
    with patch.object(manager, "get_status", return_value={"state": "OFF"}), \
         patch.object(manager, "ask_profile_confirmation", side_effect=lambda: (events.append("cancel") or False)), \
         patch.object(manager, "start_upstream_cli", side_effect=AssertionError("upstream start must be after READY")), \
         patch.object(manager, "update_flags", side_effect=AssertionError("flags must not change on cancellation")), \
         patch.object(manager, "run_stage", side_effect=AssertionError("preflight must not run on cancellation")):
        args = argparse.Namespace(
            services_env=pathlib.Path("/tmp/services.env"),
            config=pathlib.Path("/tmp/haproxy.cfg"),
            service="test-haproxy.service",
            start_upstream=pathlib.Path("/tmp/test-mtproxyl.sh"),
        )
        code = manager.enable(args)
    assert code == 10
    assert events == ["cancel"], events

def main() -> None:
    test_status_localization()
    test_argparse_help_localization()
    test_main_error_localization()
    test_upstream_starts_only_after_ready_confirmation()
    test_upstream_refuses_writable_parent()
    test_cancel_never_starts_upstream()
    print("SNI bootstrap manager localization checks passed.")


if __name__ == "__main__":
    main()
