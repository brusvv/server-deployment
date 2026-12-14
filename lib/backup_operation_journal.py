#!/usr/bin/env python3
"""Private append-only operation journal and conservative backup crash recovery."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVENTS = {"started", "staging", "staged", "published", "verified", "failed", "interrupted", "ambiguous"}
TERMINAL = {"verified", "failed", "interrupted", "ambiguous"}
OP_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024


class JournalError(RuntimeError):
    pass


def _secure_state_dir(raw: str, create: bool = True) -> Path:
    path = Path(raw)
    if not path.is_absolute() or raw == "/" or ".." in path.parts:
        raise JournalError("STATE_DIR must be an absolute non-root path without traversal")
    current = Path("/")
    for part in path.parts[1:]:
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            if not create:
                raise JournalError(f"STATE_DIR component does not exist: {current}")
            try:
                os.mkdir(current, 0o700)
            except FileExistsError:
                pass
            st = current.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise JournalError(f"STATE_DIR contains a symlink or non-directory component: {current}")
    st = path.lstat()
    if st.st_uid != os.geteuid():
        raise JournalError("STATE_DIR must be owned by the effective user")
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise JournalError("STATE_DIR must not grant group or other permissions")
    os.chmod(path, 0o700, follow_symlinks=False)
    return path


def _open_journal(state: Path, create: bool) -> int:
    path = state / "backup-operations.jsonl"
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    if create:
        flags |= os.O_CREAT
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open operation journal: {exc}") from exc
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        os.close(fd)
        raise JournalError("operation journal must be a regular file owned by the effective user")
    os.fchmod(fd, 0o600)
    return fd


def _append(state: Path, record: dict[str, Any]) -> None:
    fd = _open_journal(state, True)
    payload = (json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise JournalError("short write while appending operation journal")
            view = view[written:]
        os.fsync(fd)
        dir_fd = os.open(state, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        os.close(fd)


def prepare_state(args: argparse.Namespace) -> None:
    state = _secure_state_dir(args.state_dir)
    lock_path = state / "backup-create.lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot safely open backup operation lock: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise JournalError("backup operation lock must be a regular file owned by the effective user")
        os.fchmod(fd, 0o600)
        os.fsync(fd)
    finally:
        os.close(fd)


def append_event(args: argparse.Namespace) -> None:
    if not OP_RE.fullmatch(args.operation_id):
        raise JournalError("invalid operation_id")
    if args.event not in EVENTS:
        raise JournalError("invalid journal event")
    if not re.fullmatch(r"[0-9a-f]{64}", args.plan_digest):
        raise JournalError("invalid plan digest")
    state = _secure_state_dir(args.state_dir)
    record: dict[str, Any] = {
        "schema": 1,
        "operation_id": args.operation_id,
        "event": args.event,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan_digest": args.plan_digest,
        "destination": args.destination,
        "archive": args.archive,
    }
    if args.staging:
        record["staging"] = args.staging
    if args.archive_sha256:
        if not re.fullmatch(r"[0-9a-f]{64}", args.archive_sha256):
            raise JournalError("invalid archive SHA-256")
        record["archive_sha256"] = args.archive_sha256
    _append(state, record)


def _read_records(state: Path) -> list[dict[str, Any]]:
    path = state / "backup-operations.jsonl"
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise JournalError(f"cannot safely read operation journal: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise JournalError("operation journal is not a regular file owned by the effective user")
        if st.st_size > MAX_JOURNAL_BYTES:
            raise JournalError("operation journal exceeds the safety size limit")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    if data and not data.endswith(b"\n"):
        raise JournalError("operation journal has an incomplete trailing record; refusing recovery")
    records: list[dict[str, Any]] = []
    for number, line in enumerate(data.splitlines(), 1):
        if len(line) > MAX_LINE_BYTES:
            raise JournalError(f"journal record {number} exceeds the safety size limit")
        try:
            item = json.loads(line)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise JournalError(f"journal record {number} is malformed; refusing recovery") from exc
        if not isinstance(item, dict) or item.get("schema") != 1:
            raise JournalError(f"journal record {number} has an unsupported schema")
        op = item.get("operation_id")
        if not isinstance(op, str) or not OP_RE.fullmatch(op) or item.get("event") not in EVENTS:
            raise JournalError(f"journal record {number} has invalid identity or event")
        if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("plan_digest", ""))):
            raise JournalError(f"journal record {number} has invalid plan digest")
        records.append(item)
    return records


def _safe_owned_staging(raw: str, backup_dir: Path, operation_id: str) -> Path | None:
    path = Path(raw)
    if not path.is_absolute() or path.parent != backup_dir or path.name != f".sd-backup-{operation_id}.tmp":
        raise JournalError(f"refusing to touch unowned staging path: {raw}")
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        raise JournalError(f"staging artifact is not a regular owned file: {raw}")
    return path


def _validate_archive(validator: str, archive: Path, roots: list[str]) -> bool:
    result = subprocess.run(
        [sys.executable, validator, str(archive), *roots],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def reconcile(args: argparse.Namespace) -> int:
    state = _secure_state_dir(args.state_dir, create=False)
    backup_dir = Path(args.backup_dir)
    if not backup_dir.is_absolute() or backup_dir == Path("/") or backup_dir.is_symlink():
        raise JournalError("backup directory is not a safe absolute directory")
    records = _read_records(state)
    operations: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        operations.setdefault(record["operation_id"], []).append(record)

    ambiguous = 0
    recovered = 0
    for operation_id, events in operations.items():
        latest = events[-1]
        if latest["event"] in TERMINAL:
            if latest["event"] == "ambiguous":
                ambiguous += 1
            continue
        start = events[0]
        if start["event"] != "started":
            raise JournalError(f"operation {operation_id} does not begin with started")
        archive_raw = latest.get("archive") or start.get("archive")
        staging_raw = next((e.get("staging") for e in reversed(events) if e.get("staging")), None)
        if not isinstance(archive_raw, str):
            raise JournalError(f"operation {operation_id} has no recorded final archive path")
        archive = Path(archive_raw)
        if not archive.is_absolute() or archive.parent != backup_dir:
            raise JournalError(f"operation {operation_id} archive path escapes backup directory")
        expected_sha = next((e.get("archive_sha256") for e in reversed(events) if e.get("archive_sha256")), None)
        if archive.exists() or archive.is_symlink():
            try:
                st = archive.lstat()
            except OSError as exc:
                raise JournalError(f"cannot inspect published archive for {operation_id}: {exc}") from exc
            actual_sha = None
            if stat.S_ISREG(st.st_mode) and not archive.is_symlink():
                digest = hashlib.sha256()
                with archive.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                actual_sha = digest.hexdigest()
            valid = (
                expected_sha is not None
                and actual_sha == expected_sha
                and _validate_archive(args.validator, archive, args.allowed_root)
            )
            event = "verified" if valid else "ambiguous"
            _append(state, {
                "schema": 1, "operation_id": operation_id, "event": event,
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "plan_digest": start["plan_digest"], "destination": str(backup_dir),
                "archive": str(archive), **({"archive_sha256": actual_sha} if actual_sha else {}),
                "recovered": True,
            })
            if valid:
                if staging_raw:
                    staging = _safe_owned_staging(staging_raw, backup_dir, operation_id)
                    if staging is not None:
                        stage_hash = hashlib.sha256(staging.read_bytes()).hexdigest()
                        if stage_hash == expected_sha:
                            staging.unlink()
                            dir_fd = os.open(backup_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                            try:
                                os.fsync(dir_fd)
                            finally:
                                os.close(dir_fd)
                recovered += 1
            else:
                ambiguous += 1
            continue

        if staging_raw:
            staging = _safe_owned_staging(staging_raw, backup_dir, operation_id)
            if staging is not None:
                staging.unlink()
                dir_fd = os.open(backup_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
        _append(state, {
            "schema": 1, "operation_id": operation_id, "event": "interrupted",
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "plan_digest": start["plan_digest"], "destination": str(backup_dir),
            "archive": str(archive), "recovered": True,
        })
        recovered += 1

    print(f"Backup journal reconciliation: recovered={recovered}, ambiguous={ambiguous}")
    return 2 if ambiguous else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare")
    prepare.add_argument("--state-dir", required=True)
    append = sub.add_parser("append")
    append.add_argument("--state-dir", required=True)
    append.add_argument("--operation-id", required=True)
    append.add_argument("--event", required=True, choices=sorted(EVENTS))
    append.add_argument("--plan-digest", required=True)
    append.add_argument("--destination", required=True)
    append.add_argument("--archive", required=True)
    append.add_argument("--staging")
    append.add_argument("--archive-sha256")
    recover = sub.add_parser("reconcile")
    recover.add_argument("--state-dir", required=True)
    recover.add_argument("--backup-dir", required=True)
    recover.add_argument("--validator", required=True)
    recover.add_argument("--allowed-root", action="append", default=[])
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare_state(args)
            return 0
        if args.command == "append":
            append_event(args)
            return 0
        return reconcile(args)
    except (JournalError, OSError, ValueError) as exc:
        print(f"backup journal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
