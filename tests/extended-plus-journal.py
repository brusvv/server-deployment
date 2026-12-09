#!/usr/bin/env python3
"""Tests for durable Extended+ execution journaling."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "extended_plus_journal", ROOT / "lib" / "routing" / "extended_plus_journal.py"
)
journal = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(journal)

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "state" / "extended-plus-journal.json"
    run_id = journal.begin(path, "StealConfig")
    assert len(run_id) == 32
    data = journal.status(path)
    assert data["runs"][-1]["status"] == "IN_PROGRESS"
    assert set(data["runs"][-1]["components"]) == set(journal.COMPONENTS)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700

    # A process interruption leaves a durable IN_PROGRESS marker and component.
    client_capture = str(Path(temp) / "client-whitelist-output.txt")
    journal.update(
        path, run_id, "component-start", "Client Whitelist",
        capture_path=client_capture,
    )
    interrupted = journal.status(path)["runs"][-1]
    assert interrupted["status"] == "IN_PROGRESS"
    assert interrupted["components"]["Client Whitelist"]["status"] == "IN_PROGRESS"
    assert interrupted["components"]["Client Whitelist"]["capture_path"] == interrupted_capture
    assert interrupted["components"]["Client Whitelist"]["capture_path"] == client_capture

    # A subsequent component failure records partial application accurately.
    client_backup = str(Path(temp) / "client-whitelist-backup.json")
    journal.update(
        path, run_id, "component-success", "Client Whitelist",
        backup_path=client_backup, backup_role="pre_apply",
    )
    journal.update(path, run_id, "component-start", "Xray Server Guard")
    server_recovery_backup = str(Path(temp) / "server-guard-recovery.json")
    failed = journal.update(
        path, run_id, "component-fail", "Xray Server Guard",
        error="simulated profile apply failure", exit_code=23,
        backup_path=server_recovery_backup, backup_role="recovery",
    )
    assert failed["status"] == "PARTIALLY_APPLIED"
    assert failed["components"]["Client Whitelist"]["status"] == "APPLIED"
    assert failed["components"]["Client Whitelist"]["backup_path"] == client_backup
    assert failed["components"]["Client Whitelist"]["backup_role"] == "pre_apply"
    assert "capture_path" not in failed["components"]["Client Whitelist"]
    assert failed["components"]["Xray Server Guard"]["status"] == "FAILED"
    assert failed["components"]["Xray Server Guard"]["error"] == "simulated profile apply failure"
    assert failed["components"]["Xray Server Guard"]["exit_code"] == 23
    assert failed["components"]["Xray Server Guard"]["backup_path"] == server_recovery_backup
    assert failed["components"]["Xray Server Guard"]["backup_role"] == "recovery"
    assert failed["components"]["nftables Guard"]["status"] == "PENDING"

    try:
        journal.update(path, run_id, "finish")
    except journal.JournalError as exc:
        assert "terminal" in str(exc)
    else:
        raise AssertionError("terminal run was allowed to mutate")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile A")
    for component in journal.COMPONENTS:
        journal.update(path, run_id, "component-start", component)
        journal.update(path, run_id, "component-success", component)
    completed = journal.update(path, run_id, "finish")
    assert completed["status"] == "APPLIED"
    assert all(item["status"] == "APPLIED" for item in completed["components"].values())

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile B")
    journal.update(path, run_id, "component-start", "nftables Guard")
    failed = journal.update(path, run_id, "component-fail", "nftables Guard")
    assert failed["status"] == "FAILED"

with tempfile.TemporaryDirectory() as temp:
    target = Path(temp) / "real-journal.json"
    target.write_text(json.dumps({"schema_version": 1, "runs": []}), encoding="utf-8")
    link = Path(temp) / "journal.json"
    link.symlink_to(target)
    try:
        journal.status(link)
    except journal.JournalError as exc:
        assert "symlink" in str(exc)
    else:
        raise AssertionError("journal symlink was followed")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    path.write_text(json.dumps({"schema_version": 9, "runs": []}), encoding="utf-8")
    try:
        journal.status(path)
    except journal.JournalError as exc:
        assert "unsupported" in str(exc)
    else:
        raise AssertionError("unsupported journal schema was accepted")

# The shell orchestrator passes its own PID explicitly; the command-substitution
# helper process must not be mistaken for the long-lived owner.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile owner identity", owner_pid=os.getpid())
    run = journal.status(path)["runs"][-1]
    assert run["run_id"] == run_id
    assert journal._owner_alive(run) is True

# A live orchestrator cannot start a second overlapping Extended+ run.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    first = journal.begin(path, "Profile live")
    try:
        journal.begin(path, "Profile overlapping")
    except journal.JournalError as exc:
        assert "already in progress" in str(exc)
    else:
        raise AssertionError("overlapping Extended+ run was allowed")
    assert journal.status(path)["runs"][-1]["run_id"] == first

# A dead owner is surfaced as RECOVERY_REQUIRED and blocks another apply until
# an operator explicitly records the manual reconciliation performed.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile interrupted")
    interrupted_capture = str(Path(temp) / "interrupted-component-output.txt")
    journal.update(
        path, run_id, "component-start", "Client Whitelist",
        capture_path=interrupted_capture,
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    data["runs"][-1]["owner_pid"] = 2147483647
    data["runs"][-1]["owner_start_ticks"] = "1"
    path.write_text(json.dumps(data), encoding="utf-8")

    interrupted = journal.status(path)["runs"][-1]
    assert interrupted["status"] == "RECOVERY_REQUIRED"
    assert interrupted["components"]["Client Whitelist"]["status"] == "IN_PROGRESS"
    try:
        journal.begin(path, "Profile retry")
    except journal.JournalError as exc:
        assert "manual reconciliation" in str(exc)
    else:
        raise AssertionError("new apply bypassed interrupted run recovery")

    reconciled = journal.update(
        path, run_id, "resolve-recovery",
        "Inspected Panel profile and host firewall; no automatic retry performed.",
    )
    assert reconciled["status"] == "PARTIALLY_APPLIED"
    assert reconciled["components"]["Client Whitelist"]["status"] == "UNKNOWN"
    assert "Inspected Panel profile" in reconciled["recovery_note"]
    next_run = journal.begin(path, "Profile after reconciliation")
    assert journal.status(path)["runs"][-1]["run_id"] == next_run

# An older unresolved record cannot be hidden behind a newer terminal record.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    stale_id = journal.begin(path, "Profile stale history")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["runs"][-1]["owner_pid"] = 2147483647
    data["runs"][-1]["owner_start_ticks"] = "1"
    data["runs"][-1]["status"] = "RECOVERY_REQUIRED"
    terminal_copy = dict(data["runs"][-1])
    terminal_copy.update({
        "run_id": "terminal-history-entry",
        "status": "FAILED",
        "components": {name: {"status": "FAILED"} for name in journal.COMPONENTS},
    })
    data["runs"].append(terminal_copy)
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        journal.begin(path, "Profile must remain blocked")
    except journal.JournalError as exc:
        assert "manual reconciliation" in str(exc)
    else:
        raise AssertionError("older unresolved run was hidden by terminal history")

# A run interrupted before any component starts is failed, not reported applied.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile pre-apply interruption")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["runs"][-1]["owner_pid"] = 2147483647
    data["runs"][-1]["owner_start_ticks"] = "1"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert journal.status(path)["runs"][-1]["status"] == "RECOVERY_REQUIRED"
    failed = journal.update(path, run_id, "resolve-recovery", "Verified no component apply began.")
    assert failed["status"] == "FAILED"

print("Extended+ execution journal tests passed.")
