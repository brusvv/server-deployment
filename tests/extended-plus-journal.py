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

# An apply failure without a verified rollback is unresolved and blocks retry.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile uncertain failure")
    journal.update(path, run_id, "component-start", "Client Whitelist")
    failed = journal.update(
        path, run_id, "component-fail", "Client Whitelist",
        error="rollback outcome is not proven", exit_code=23,
        recovery_required=True,
    )
    assert failed["status"] == "RECOVERY_REQUIRED"
    assert failed["components"]["Client Whitelist"]["status"] == "UNKNOWN"
    assert "rollback outcome is not proven" in failed["components"]["Client Whitelist"]["error"]
    assert "verify the component state" in failed["recovery_reason"]
    try:
        journal.begin(path, "Profile unsafe retry")
    except journal.JournalError as exc:
        assert "manual reconciliation" in str(exc)
    else:
        raise AssertionError("an uncertain component failure allowed a new apply")
    reconciled = journal.update(
        path, run_id, "resolve-recovery",
        "Inspected the component state and its own recovery artifacts.",
    )
    assert reconciled["status"] == "PARTIALLY_APPLIED"
    next_run = journal.begin(path, "Profile after failure reconciliation")
    assert journal.status(path)["runs"][-1]["run_id"] == next_run


with tempfile.TemporaryDirectory() as temp:
    target = Path(temp) / "real-journal.json"
    target.write_text(json.dumps({"schema_version": 1, "runs": []}), encoding="utf-8")
    link = Path(temp) / "journal.json"
    link.symlink_to(target)
    try:
        journal.status(link)
    except journal.JournalError as exc:
        assert "symlink" in str(exc) or "cannot safely open" in str(exc)
    else:
        raise AssertionError("journal symlink was followed")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    path.write_text(json.dumps({"schema_version": 9, "runs": []}), encoding="utf-8")
    os.chmod(path, 0o600)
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
    assert interrupted["components"]["Client Whitelist"]["capture_path"] == interrupted_capture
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



# A schema-v1 three-component run remains readable and reconcilable after
# Host Binding was added to newly-created runs.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "legacy-journal.json"
    run_id = journal.begin(path, "Legacy three-component run", owner_pid=os.getpid())
    data = json.loads(path.read_text(encoding="utf-8"))
    data["runs"][-1]["components"].pop("Xray Host Binding")
    path.write_text(json.dumps(data), encoding="utf-8")
    legacy = journal.status(path)["runs"][-1]
    assert set(legacy["components"]) == set(journal.LEGACY_COMPONENTS)
    for component in journal.LEGACY_COMPONENTS:
        journal.update(path, run_id, "component-start", component)
        journal.update(path, run_id, "component-success", component)
    completed = journal.update(path, run_id, "finish")
    assert completed["status"] == "APPLIED"
    assert set(completed["components"]) == set(journal.LEGACY_COMPONENTS)


# Recovery-required component failures retain the capture path for operator inspection.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    capture = Path(temp) / "host-binding-result"
    capture.write_text("outcome=UNKNOWN\\n", encoding="utf-8")
    run_id = journal.begin(path, "Host Binding interrupted", owner_pid=os.getpid())
    journal.update(path, run_id, "component-start", "Xray Host Binding", capture_path=str(capture))
    journal.update(
        path, run_id, "component-fail", "Xray Host Binding",
        error="interrupted Host Binding", exit_code=137, recovery_required=True,
        backup_path=str(Path(temp) / "recovery.json"), backup_role="recovery",
    )
    component = journal.status(path)["runs"][-1]["components"]["Xray Host Binding"]
    assert component["status"] == "UNKNOWN"
    assert component["capture_path"] == str(capture)
    reconciled = journal.update(path, run_id, "resolve-recovery", "Panel read-back checked; no retry.")
    assert reconciled["components"]["Xray Host Binding"]["capture_path"] == str(capture)


# Existing shared routing namespace directories may be 0755: the journal file
# and lock remain 0600, while the parent must not be writable by other users.
with tempfile.TemporaryDirectory() as temp:
    state = Path(temp) / "state"
    state.mkdir(mode=0o700)
    routing = state / "routing"
    routing.mkdir(mode=0o755)
    path = routing / "extended-plus-journal.json"
    run_id = journal.begin(path, "Profile in shared routing namespace", owner_pid=os.getpid())
    assert journal.status(path)["runs"][-1]["run_id"] == run_id
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    os.chmod(routing, 0o775)
    try:
        journal.begin(routing / "must-refuse.json", "Profile unsafe shared namespace")
    except journal.JournalError as exc:
        assert "group/world writable" in str(exc)
    else:
        raise AssertionError("group-writable journal parent was accepted")


# finish is a successful completion marker, not a way to terminalize an
# incomplete sequence while components are still PENDING or IN_PROGRESS.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile premature finish", owner_pid=os.getpid())
    journal.update(path, run_id, "component-start", "Client Whitelist")
    journal.update(path, run_id, "component-success", "Client Whitelist")
    try:
        journal.update(path, run_id, "finish")
    except journal.JournalError as exc:
        assert "every component is APPLIED" in str(exc)
    else:
        raise AssertionError("incomplete Extended+ run was incorrectly finalized")
    assert journal.status(path)["runs"][-1]["status"] == "IN_PROGRESS"


# Descriptor-relative journal storage rejects non-regular and multiply-linked objects.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "fifo-journal.json"
    os.mkfifo(path, 0o600)
    try:
        journal.status(path)
    except journal.JournalError as exc:
        assert "regular file" in str(exc)
    else:
        raise AssertionError("FIFO journal was accepted")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "hardlinked-journal.json"
    path.write_text(json.dumps({"schema_version": 1, "runs": []}), encoding="utf-8")
    os.chmod(path, 0o600)
    os.link(path, Path(temp) / "journal-peer")
    try:
        journal.status(path)
    except journal.JournalError as exc:
        assert "single-link" in str(exc)
    else:
        raise AssertionError("hard-linked journal was accepted")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "fifo-lock.json"
    lock_path = Path(str(path) + ".lock")
    os.mkfifo(lock_path, 0o600)
    try:
        journal.begin(path, "FIFO lock")
    except journal.JournalError as exc:
        assert "lock" in str(exc)
    else:
        raise AssertionError("FIFO lock was accepted")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "hardlinked-lock.json"
    lock_path = Path(str(path) + ".lock")
    lock_path.write_text("", encoding="utf-8")
    os.chmod(lock_path, 0o600)
    os.link(lock_path, Path(temp) / "lock-peer")
    try:
        journal.begin(path, "hard-linked lock")
    except journal.JournalError as exc:
        assert "single-link" in str(exc)
    else:
        raise AssertionError("hard-linked lock was accepted")

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    real = root / "real"
    real.mkdir(mode=0o700)
    alias = root / "alias"
    alias.symlink_to(real, target_is_directory=True)
    try:
        journal.begin(alias / "journal.json", "symlink parent")
    except journal.JournalError as exc:
        assert "safely open" in str(exc) or "symlink" in str(exc)
    else:
        raise AssertionError("symlink journal parent was accepted")

# Replacing the journal pathname after the read snapshot fails the content/inode CAS.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal-cas.json"
    run_id = journal.begin(path, "journal CAS")
    with journal._locked(path) as directory_fd:
        snapshot, revision = journal._read_at(directory_fd, path.name)
        replacement = Path(temp) / "replacement.json"
        replacement.write_text(json.dumps({"schema_version": 1, "runs": []}), encoding="utf-8")
        os.chmod(replacement, 0o600)
        os.replace(replacement, path)
        try:
            journal._write_at(directory_fd, path, snapshot, revision)
        except journal.JournalError as exc:
            assert "changed during write" in str(exc)
        else:
            raise AssertionError("replaced journal pathname passed revision CAS")

# Replacing the parent with a symlink during the unlocked callback window is detected.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    parent = root / "state"
    parent.mkdir(mode=0o700)
    path = parent / "journal.json"
    run_id = journal.begin(path, "parent CAS")
    moved = root / "state-original"
    other = root / "other"
    other.mkdir(mode=0o700)

    def replace_parent(_data):
        parent.rename(moved)
        parent.symlink_to(other, target_is_directory=True)
        return "interrupted"

    try:
        journal._mutate(path, replace_parent)
    except journal.JournalError as exc:
        assert "parent" in str(exc) or "safely open" in str(exc)
    else:
        raise AssertionError("substituted journal parent passed descriptor identity check")
    assert not (other / "journal.json").exists()
    assert (moved / "journal.json").is_file()

# Read-only status on an absent journal must not initialize its storage tree.
with tempfile.TemporaryDirectory() as temp:
    parent = Path(temp) / "missing" / "routing"
    path = parent / "extended-plus-journal.json"
    result = journal.status(path)
    assert result == {"schema_version": 1, "runs": []}
    assert not parent.exists()
    assert not path.exists()
    assert not Path(str(path) + ".lock").exists()

# Reading an existing journal must not create a lock or alter the journal or
# its containing directory. Mutating operations still use _locked().
with tempfile.TemporaryDirectory() as temp:
    parent = Path(temp) / "routing"
    parent.mkdir(mode=0o700)
    path = parent / "extended-plus-journal.json"
    payload = json.dumps({"schema_version": 1, "runs": []}) + "\n"
    path.write_text(payload, encoding="utf-8")
    os.chmod(path, 0o600)
    file_before = path.stat()
    parent_before = parent.stat()
    assert journal.status(path) == {"schema_version": 1, "runs": []}
    file_after = path.stat()
    parent_after = parent.stat()
    assert path.read_text(encoding="utf-8") == payload
    assert (file_after.st_dev, file_after.st_ino, file_after.st_size,
            file_after.st_mtime_ns, file_after.st_ctime_ns) == (
                file_before.st_dev, file_before.st_ino, file_before.st_size,
                file_before.st_mtime_ns, file_before.st_ctime_ns,
            )
    assert parent_after.st_mtime_ns == parent_before.st_mtime_ns
    assert not Path(str(path) + ".lock").exists()


# A blocked begin names the run and the command that reconciles it.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    stuck = journal.begin(path, "Profile stuck", owner_pid=2147483647)
    try:
        journal.begin(path, "Profile next")
    except journal.JournalError as exc:
        assert f"resolve-recovery {stuck} --note" in str(exc), str(exc)
    else:
        raise AssertionError("unresolved run did not block a new one")

# Structurally damaged runs are refused, never finished or applied over.
for damage in ({}, {"Client Whitelist": {"status": "APPLIED"}}, None):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "journal.json"
        run_id = journal.begin(path, "Profile damaged", owner_pid=os.getpid())
        data = json.loads(path.read_text(encoding="utf-8"))
        data["runs"][-1]["components"] = damage
        path.write_text(json.dumps(data), encoding="utf-8")
        for call in (lambda: journal.update(path, run_id, "finish"), lambda: journal.begin(path, "next")):
            try:
                call()
            except journal.JournalError as exc:
                assert "malformed" in str(exc), str(exc)
            else:
                raise AssertionError(f"damaged run accepted: {damage!r}")
for raw in ("", "{", '{"schema_version": 1, "runs": [1]}'):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "journal.json"
        path.write_text(raw, encoding="utf-8")
        os.chmod(path, 0o600)
        try:
            journal.begin(path, "Profile over damaged file")
        except journal.JournalError:
            pass
        else:
            raise AssertionError(f"damaged journal accepted: {raw!r}")
        assert path.read_text(encoding="utf-8") == raw


# Every structural violation is refused by all four operations and left byte-identical.
import copy  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402

with tempfile.TemporaryDirectory() as temp:
    sample = Path(temp) / "journal.json"
    journal.begin(sample, "Profile sample", owner_pid=os.getpid())
    good = json.loads(sample.read_text(encoding="utf-8"))
good_run = good["runs"][0]
WHITELIST, GUARD, NFT = journal.LEGACY_COMPONENTS


def run_with(**changes):
    def mutate(data):
        data["runs"][0].update(changes)
    return mutate


def component_with(**changes):
    def mutate(data):
        data["runs"][0]["components"][WHITELIST].update(changes)
    return mutate


def states(run_status, *values):
    def mutate(data):
        data["runs"][0]["status"] = run_status
        for name, value in zip(journal.COMPONENTS, values):
            data["runs"][0]["components"][name] = {"status": value}
    return mutate


def replace_run(value):
    def mutate(data):
        data["runs"] = [value]
    return mutate


def newer_terminal_hides_damaged(data):
    newer = copy.deepcopy(data["runs"][0])
    newer.update(run_id="newer", status="APPLIED",
                 components={name: {"status": "APPLIED"} for name in journal.COMPONENTS})
    data["runs"][0]["status"] = "WAITING"
    data["runs"].append(newer)


violations = {
    "string run": replace_run("run"), "null run": replace_run(None), "list run": replace_run([]),
    "no run_id": lambda d: d["runs"][0].pop("run_id"),
    "duplicate run_id": lambda d: d["runs"].append(copy.deepcopy(d["runs"][0])),
    "unknown run status": run_with(status="ACTIVE"),
    "missing component": lambda d: d["runs"][0]["components"].pop(NFT),
    "unknown component": lambda d: d["runs"][0]["components"].update({"Other": {"status": "PENDING"}}),
    "string component": lambda d: d["runs"][0]["components"].update({NFT: "PENDING"}),
    "unknown component status": component_with(status="DONE"),
    "unknown component field": component_with(extra=1),
    "unknown run field": run_with(extra=1),
    "unknown root field": lambda d: d.update(extra=1),
    "string owner_pid": run_with(owner_pid="1"), "bool owner_pid": run_with(owner_pid=True),
    "string exit_code": component_with(exit_code="1"), "bool exit_code": component_with(exit_code=False),
    "numeric backup_path": component_with(backup_path=1, backup_role="recovery"),
    "bad backup_role": component_with(backup_path="/b", backup_role="other"),
    "role without path": component_with(backup_role="recovery"),
    "numeric timestamp": run_with(started_at=1), "text timestamp": run_with(updated_at="yesterday"),
    "surrogate profile": run_with(profile="\ud800"),
    "bool schema_version": lambda d: d.update(schema_version=True),
    "float schema_version": lambda d: d.update(schema_version=1.0),
    "terminal with unfinished": states("APPLIED", "APPLIED", "IN_PROGRESS", "PENDING"),
    "applied with failure": states("APPLIED", "APPLIED", "FAILED", "APPLIED"),
    "failed but unproven": states("FAILED", "UNKNOWN", "PENDING", "PENDING"),
    "partial but nothing applied": states("PARTIALLY_APPLIED", "FAILED", "PENDING", "PENDING"),
    "running with failure": states("IN_PROGRESS", "FAILED", "PENDING", "PENDING"),
    "two components running": states("IN_PROGRESS", "IN_PROGRESS", "IN_PROGRESS", "PENDING"),
    "newer terminal hides damaged run": newer_terminal_hides_damaged,
}
operations = {
    "begin": ["begin", "--profile", "next"],
    "update": ["component-start", good_run["run_id"], "--component", WHITELIST],
    "finish": ["finish", good_run["run_id"]],
    "recovery": ["resolve-recovery", good_run["run_id"], "--note", "checked"],
    "status": ["status"],
}
payloads = {}
for label, mutate in violations.items():
    data = copy.deepcopy(good)
    mutate(data)
    payloads[label] = json.dumps(data)
payloads["duplicate JSON key"] = '{"schema_version": 1, "runs": [], "runs": []}'
payloads["deeply nested"] = "[" * 100000
for label, payload in payloads.items():
    for operation, argv in operations.items():
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "journal.json"
            path.write_text(payload, encoding="utf-8")
            os.chmod(path, 0o600)
            errors = io.StringIO()
            try:
                with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                    journal.main(["--journal", str(path), *argv])
            except SystemExit as exc:
                assert exc.code == 1 and "ERROR:" in errors.getvalue(), (label, operation)
            else:
                raise AssertionError(f"damaged journal accepted by {operation}: {label}")
            assert path.read_text(encoding="utf-8") == payload, (label, operation)
            assert not list(Path(temp).glob("*.tmp")), (label, operation)

# The writer refuses to publish data the reader would reject.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    journal.begin(path, "Profile write guard", owner_pid=os.getpid())
    before = path.read_bytes()
    try:
        journal._mutate(path, lambda data: data["runs"][0].update(status="WAITING"))
    except journal.JournalError:
        pass
    else:
        raise AssertionError("invalid journal data was published")
    assert path.read_bytes() == before

# A second component cannot start while one is running.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile overlap", owner_pid=os.getpid())
    journal.update(path, run_id, "component-start", WHITELIST)
    before = path.read_bytes()
    try:
        journal.update(path, run_id, "component-start", GUARD)
    except journal.JournalError as exc:
        assert "IN_PROGRESS" in str(exc)
    else:
        raise AssertionError("overlapping components were recorded")
    assert path.read_bytes() == before


# J-05: free-text fields share the Installer Journal redaction policy.
with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "journal.json"
    run_id = journal.begin(path, "Profile J05")
    messages = [
        ("password is J05ExtPasswordValue", "J05ExtPasswordValue"),
        ('secret: "J05 extended secret with spaces"', "J05 extended secret with spaces"),
        ("X-Auth: J05ExtHeaderValue; keep suffix", "J05ExtHeaderValue"),
        ("Authorization: Bearer J05ExtBearerCredential123; TLS handshake failed", "J05ExtBearerCredential123"),
        ("https://user:J05ExtUrlPass@panel.example/sub/J05ExtSubscriptionToken123456", "J05ExtUrlPass"),
        ("https://panel.example/sub/J05ExtSubscriptionToken123456", "J05ExtSubscriptionToken123456"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.J05ExtSignatureValue", "J05ExtSignatureValue"),
        ("-----BEGIN PRIVATE KEY-----\\nJ05ExtPrivateKey\\n-----END PRIVATE KEY-----", "J05ExtPrivateKey"),
        ("X-API-KEY: J05ExtKnownApiKeyValue", "J05ExtKnownApiKeyValue"),
        ("--token J05ExtCliTokenValue", "J05ExtCliTokenValue"),
    ]
    for index, (message, secret) in enumerate(messages):
        component = journal.COMPONENTS[index % len(journal.COMPONENTS)]
        journal.update(path, run_id, "component-start", component)
        failed = journal.update(
            path, run_id, "component-fail", component,
            error="apply diagnostic; " + message + "; inspect response",
            exit_code=23, recovery_required=True,
        )
        stored = path.read_text(encoding="utf-8")
        assert secret not in stored
        shown = journal.status(path)["runs"][-1]["components"][component]["error"]
        assert "[REDACTED]" in shown and "apply diagnostic;" in shown and "inspect response" in shown
        # Resolve between samples to permit the next component start.
        journal.update(path, run_id, "resolve-recovery", "operator inspected state; no retry")
        run_id = journal.begin(path, "Profile J05 next")

    # A recovery note is sanitized before serialization and remains sanitized on read.
    comp = journal.COMPONENTS[0]
    journal.update(path, run_id, "component-start", comp)
    journal.update(path, run_id, "component-fail", comp, error="ordinary apply failure",
                   exit_code=9, recovery_required=True)
    note = "checked panel; password is J05RecoveryNoteSecret; service is healthy"
    result = journal.update(path, run_id, "resolve-recovery", note)
    raw = path.read_text(encoding="utf-8")
    assert "J05RecoveryNoteSecret" not in raw
    readback = journal.status(path)["runs"][-1]["recovery_note"]
    assert "checked panel" in readback and "service is healthy" in readback and "[REDACTED]" in readback
    assert len(journal._sanitize_text("diagnostic " + ("ordinary " * 200), "error")) == 512
    assert "DNS timeout" in journal._sanitize_text("DNS timeout", "error")
    # Simulate a pre-existing schema-v1 record written before redaction existed.
    legacy = json.loads(raw)
    legacy_run = legacy["runs"][-1]
    legacy_run["components"][comp]["error"] = "legacy password is J05LegacyExtError; keep detail"
    legacy_run["recovery_note"] = "legacy X-Auth: J05LegacyExtNote; service healthy"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    legacy_view = journal.status(path)["runs"][-1]
    assert "J05LegacyExtError" not in json.dumps(legacy_view)
    assert "J05LegacyExtNote" not in json.dumps(legacy_view)
    assert "keep detail" in legacy_view["components"][comp]["error"]
    assert "service healthy" in legacy_view["recovery_note"]

# Shared policy is byte-for-byte identical for equivalent text and field limits.
from journal_redaction import has_safe_context, redact_free_text
import installer_execution_journal as installer_journal
assert not has_safe_context("password=[REDACTED]")
assert not has_safe_context("X-Auth: [REDACTED]")
assert has_safe_context("operator checked password=[REDACTED]; service healthy")
for sample in ("password is J05SharedSecret", "X-Auth: J05SharedHeader", "DNS lookup failed"):
    assert journal._sanitize_text(sample, "error") == redact_free_text(sample, limit=512)
    assert installer_journal._sanitize(sample, "detail") == journal._sanitize_text(sample, "error")

print("Extended+ execution journal tests passed.")
