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

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_JOURNAL = DEFAULT_STATE_DIR / "routing" / "extended-plus-journal.json"
COMPONENTS = ("Client Whitelist", "Xray Server Guard", "nftables Guard")
TERMINAL = {"APPLIED", "FAILED", "PARTIALLY_APPLIED"}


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


def begin(path: Path, profile: str) -> str:
    if not profile or len(profile) > 256:
        raise JournalError("a valid Config Profile name is required")
    run_id = uuid.uuid4().hex

    def change(data):
        data["runs"].append({
            "run_id": run_id,
            "started_at": _now(),
            "updated_at": _now(),
            "profile": profile,
            "status": "IN_PROGRESS",
            "components": {name: {"status": "PENDING"} for name in COMPONENTS},
        })
        data["runs"] = data["runs"][-20:]
    _mutate(path, change)
    return run_id


def update(path: Path, run_id: str, action: str, component: str | None = None) -> dict:
    def change(data):
        run = next((item for item in reversed(data["runs"]) if item.get("run_id") == run_id), None)
        if run is None:
            raise JournalError("Extended+ run was not found in the journal")
        if run.get("status") in TERMINAL:
            raise JournalError(f"Extended+ run is already terminal: {run['status']}")
        if action == "component-start":
            if component not in COMPONENTS:
                raise JournalError("unknown Extended+ component")
            state = run["components"][component]["status"]
            if state == "APPLIED":
                raise JournalError(f"{component} is already marked APPLIED")
            run["components"][component] = {"status": "IN_PROGRESS", "started_at": _now()}
        elif action == "component-success":
            if component not in COMPONENTS or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component success requires a matching IN_PROGRESS component")
            run["components"][component].update({"status": "APPLIED", "completed_at": _now()})
        elif action == "component-fail":
            if component not in COMPONENTS or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component failure requires a matching IN_PROGRESS component")
            run["components"][component].update({"status": "FAILED", "completed_at": _now()})
            applied = any(item["status"] == "APPLIED" for item in run["components"].values())
            run["status"] = "PARTIALLY_APPLIED" if applied else "FAILED"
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
        data = _read(path)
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
    for action in ("component-start", "component-success", "component-fail"):
        item = sub.add_parser(action)
        item.add_argument("run_id")
        item.add_argument("--component", required=True)
    finish = sub.add_parser("finish")
    finish.add_argument("run_id")
    show = sub.add_parser("status")
    args = parser.parse_args(argv)
    path = Path(args.journal)
    try:
        if args.action == "begin":
            print(begin(path, args.profile))
        elif args.action == "status":
            print(json.dumps(status(path), ensure_ascii=False, indent=2))
        else:
            run = update(path, args.run_id, args.action, getattr(args, "component", None))
            print(json.dumps({"run_id": run["run_id"], "status": run["status"], "components": run["components"]}, ensure_ascii=False))
    except JournalError as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
