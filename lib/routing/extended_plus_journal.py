#!/usr/bin/env python3
"""Durable, secret-free execution journal for the three Extended+ components."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import tempfile
import uuid
import copy

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_JOURNAL = DEFAULT_STATE_DIR / "routing" / "extended-plus-journal.json"
COMPONENTS = ("Client Whitelist", "Xray Server Guard", "nftables Guard")
TERMINAL = {"APPLIED", "FAILED", "PARTIALLY_APPLIED"}


def _boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    except OSError:
        return None


def _process_start_ticks(pid: int) -> str | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        tail = raw[raw.rfind(")") + 1 :].split()
        return tail[19]  # proc(5): field 22, starttime
    except (OSError, IndexError, ValueError):
        return None


def _owner_alive(run: dict) -> bool:
    try:
        pid = int(run["owner_pid"])
    except (KeyError, TypeError, ValueError):
        return False
    if run.get("boot_id") != _boot_id():
        return False
    expected = run.get("owner_start_ticks")
    actual = _process_start_ticks(pid)
    return actual is not None and expected is not None and actual == str(expected)


def _effective_status(run: dict) -> str:
    if run.get("status") == "IN_PROGRESS" and not _owner_alive(run):
        return "RECOVERY_REQUIRED"
    return str(run.get("status", "UNKNOWN"))


class JournalError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _locked(path: Path):
    for component in (path, *path.parents):
        if component.is_symlink():
            raise JournalError(f"symlink in Extended+ journal path: {component}")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    lock_path = path.with_suffix(path.suffix + ".lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    os.fchmod(fd, 0o600)
    return fd


def _read(path: Path) -> dict:
    if path.is_symlink():
        raise JournalError(f"Extended+ journal must not be a symlink: {path}")
    if not path.exists():
        return {"schema_version": 1, "runs": []}
    try:
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            raise JournalError("Extended+ journal is not a regular file or exceeds 2 MiB")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise JournalError(f"cannot read Extended+ journal: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("runs"), list):
        raise JournalError("unsupported or malformed Extended+ journal")
    return data


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    fd, name = tempfile.mkstemp(prefix=".extended-plus-journal.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        os.chmod(path, 0o600)
        dfd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except Exception:
        try:
            os.unlink(name)
        except OSError:
            pass
        raise


def _mutate(path: Path, callback):
    fd = _locked(path)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        data = _read(path)
        result = callback(data)
        _write(path, data)
        return result
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def begin(path: Path, profile: str, owner_pid: int | None = None) -> str:
    if not profile or len(profile) > 256:
        raise JournalError("a valid Config Profile name is required")
    run_id = uuid.uuid4().hex
    owner_pid = os.getppid() if owner_pid is None else int(owner_pid)
    owner_start_ticks = _process_start_ticks(owner_pid)
    boot_id = _boot_id()
    blocked: list[str] = []

    def change(data):
        for previous in data["runs"]:
            if previous.get("status") == "IN_PROGRESS" and _effective_status(previous) == "RECOVERY_REQUIRED":
                previous["status"] = "RECOVERY_REQUIRED"
                previous["recovery_reason"] = "orchestrator process ended or host rebooted before completion"
                previous["updated_at"] = _now()
        unresolved = [item for item in data["runs"] if item.get("status") not in TERMINAL]
        if unresolved:
            blocked.extend(_effective_status(item) for item in unresolved)
            return
        data["runs"].append({
            "run_id": run_id,
            "started_at": _now(),
            "updated_at": _now(),
            "profile": profile,
            "owner_pid": owner_pid,
            "owner_start_ticks": owner_start_ticks,
            "boot_id": boot_id,
            "status": "IN_PROGRESS",
            "components": {name: {"status": "PENDING"} for name in COMPONENTS},
        })
        terminal_ids = [item["run_id"] for item in data["runs"] if item.get("status") in TERMINAL]
        keep_terminal = set(terminal_ids[-20:])
        data["runs"] = [
            item for item in data["runs"]
            if item.get("status") not in TERMINAL or item.get("run_id") in keep_terminal
        ]
    _mutate(path, change)
    if blocked:
        if "RECOVERY_REQUIRED" in blocked:
            raise JournalError("previous Extended+ run requires manual reconciliation before a new run")
        raise JournalError("another Extended+ run is already in progress")
    return run_id


def _record_backup(component_state: dict, backup_path: str, role: str) -> None:
    path = str(backup_path).strip()
    if not path or len(path) > 1024 or not Path(path).is_absolute() or any(ch in path for ch in ("\r", "\n", "\x00")):
        raise JournalError("backup path must be an absolute path of at most 1024 characters")
    if role not in {"pre_apply", "recovery"}:
        raise JournalError("backup role must be pre_apply or recovery")
    component_state["backup_path"] = path
    component_state["backup_role"] = role


def _record_capture(component_state: dict, capture_path: str) -> None:
    path = str(capture_path).strip()
    if not path or len(path) > 1024 or not Path(path).is_absolute() or any(ch in path for ch in ("\\r", "\\n", "\\x00")):
        raise JournalError("capture path must be an absolute path of at most 1024 characters")
    component_state["capture_path"] = path


def update(
    path: Path,
    run_id: str,
    action: str,
    component: str | None = None,
    *,
    error: str | None = None,
    exit_code: int | None = None,
    backup_path: str | None = None,
    backup_role: str | None = None,
    capture_path: str | None = None,
) -> dict:
    def change(data):
        run = next((item for item in reversed(data["runs"]) if item.get("run_id") == run_id), None)
        if run is None:
            raise JournalError("Extended+ run was not found in the journal")
        if action != "resolve-recovery":
            if run.get("status") in TERMINAL:
                raise JournalError(f"Extended+ run is already terminal: {run['status']}")
            if _effective_status(run) == "RECOVERY_REQUIRED":
                raise JournalError("interrupted Extended+ run requires manual recovery reconciliation")
        if action == "component-start":
            if component not in COMPONENTS:
                raise JournalError("unknown Extended+ component")
            state = run["components"][component]["status"]
            if state == "APPLIED":
                raise JournalError(f"{component} is already marked APPLIED")
            run["components"][component] = {"status": "IN_PROGRESS", "started_at": _now()}
            if capture_path:
                _record_capture(run["components"][component], capture_path)
        elif action == "component-success":
            if component not in COMPONENTS or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component success requires a matching IN_PROGRESS component")
            run["components"][component].update({"status": "APPLIED", "completed_at": _now()})
            if backup_path:
                _record_backup(run["components"][component], backup_path, backup_role or "pre_apply")
            run["components"][component].pop("capture_path", None)
        elif action == "component-fail":
            if component not in COMPONENTS or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component failure requires a matching IN_PROGRESS component")
            run["components"][component].update({"status": "FAILED", "completed_at": _now()})
            if error:
                run["components"][component]["error"] = str(error)[:512]
            if exit_code is not None:
                run["components"][component]["exit_code"] = int(exit_code)
            if backup_path:
                _record_backup(run["components"][component], backup_path, backup_role or "recovery")
            run["components"][component].pop("capture_path", None)
            applied = any(item["status"] == "APPLIED" for item in run["components"].values())
            run["status"] = "PARTIALLY_APPLIED" if applied else "FAILED"
        elif action == "resolve-recovery":
            if _effective_status(run) != "RECOVERY_REQUIRED":
                raise JournalError("only an interrupted Extended+ run can be reconciled")
            note = str(component or "").strip()
            if not note or len(note) > 512:
                raise JournalError("a manual reconciliation note (1-512 characters) is required")
            for item in run["components"].values():
                if item.get("status") == "IN_PROGRESS":
                    item.update({"status": "UNKNOWN", "reconciled_at": _now()})
            states = [item.get("status") for item in run["components"].values()]
            if all(state == "APPLIED" for state in states):
                run["status"] = "APPLIED"
            elif any(state in {"APPLIED", "UNKNOWN"} for state in states):
                run["status"] = "PARTIALLY_APPLIED"
            else:
                run["status"] = "FAILED"
            run["recovery_note"] = note
            run["reconciled_at"] = _now()
        elif action == "finish":
            states = [item["status"] for item in run["components"].values()]
            if all(state == "APPLIED" for state in states):
                run["status"] = "APPLIED"
            elif any(state == "APPLIED" for state in states):
                run["status"] = "PARTIALLY_APPLIED"
            elif any(state == "FAILED" for state in states):
                run["status"] = "FAILED"
            else:
                raise JournalError("cannot finish an Extended+ run without component results")
        else:
            raise JournalError("unknown journal action")
        run["updated_at"] = _now()
        return run
    return _mutate(path, change)


def status(path: Path) -> dict:
    fd = _locked(path)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        data = copy.deepcopy(_read(path))
        for run in data["runs"]:
            effective = _effective_status(run)
            if effective == "RECOVERY_REQUIRED":
                run["status"] = effective
                run.setdefault("recovery_reason", "orchestrator process ended or host rebooted before completion")
        return data
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL))
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("begin")
    start.add_argument("--profile", required=True)
    start.add_argument("--owner-pid", type=int, default=os.getppid())
    for action in ("component-start", "component-success", "component-fail"):
        item = sub.add_parser(action)
        item.add_argument("run_id")
        item.add_argument("--component", required=True)
        if action == "component-start":
            item.add_argument("--capture-path")
        if action in {"component-success", "component-fail"}:
            item.add_argument("--backup-path")
            item.add_argument("--backup-role", choices=("pre_apply", "recovery"))
        if action == "component-fail":
            item.add_argument("--error")
            item.add_argument("--exit-code", type=int)
    finish = sub.add_parser("finish")
    finish.add_argument("run_id")
    reconcile = sub.add_parser("resolve-recovery")
    reconcile.add_argument("run_id")
    reconcile.add_argument("--note", required=True)
    show = sub.add_parser("status")
    args = parser.parse_args(argv)
    path = Path(args.journal)
    try:
        if args.action == "begin":
            print(begin(path, args.profile, args.owner_pid))
        elif args.action == "status":
            print(json.dumps(status(path), ensure_ascii=False, indent=2))
        else:
            detail = getattr(args, "component", None) if args.action != "resolve-recovery" else args.note
            run = update(
                path, args.run_id, args.action, detail,
                error=getattr(args, "error", None),
                exit_code=getattr(args, "exit_code", None),
                backup_path=getattr(args, "backup_path", None),
                backup_role=getattr(args, "backup_role", None),
                capture_path=getattr(args, "capture_path", None),
            )
            print(json.dumps({"run_id": run["run_id"], "status": run["status"], "components": run["components"]}, ensure_ascii=False))
    except JournalError as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
