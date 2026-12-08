#!/usr/bin/env python3
"""Tests for durable Extended+ execution journaling."""
from __future__ import annotations

import importlib.util
import json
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
    journal.update(path, run_id, "component-start", "Client Whitelist")
    interrupted = journal.status(path)["runs"][-1]
    assert interrupted["status"] == "IN_PROGRESS"
    assert interrupted["components"]["Client Whitelist"]["status"] == "IN_PROGRESS"

    # A subsequent component failure records partial application accurately.
    journal.update(path, run_id, "component-success", "Client Whitelist")
    journal.update(path, run_id, "component-start", "Xray Server Guard")
    failed = journal.update(path, run_id, "component-fail", "Xray Server Guard")
    assert failed["status"] == "PARTIALLY_APPLIED"
    assert failed["components"]["Client Whitelist"]["status"] == "APPLIED"
    assert failed["components"]["Xray Server Guard"]["status"] == "FAILED"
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

print("Extended+ execution journal tests passed.")
