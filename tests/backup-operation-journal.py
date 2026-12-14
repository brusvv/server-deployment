#!/usr/bin/env python3
"""Filesystem tests for the private backup operation journal and recovery."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "backup_operation_journal.py"
VALIDATOR = ROOT / "lib" / "backup_archive.py"
PLAN = "a" * 64


def run(*args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, str(HELPER), *args],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if ok and result.returncode != 0:
        raise AssertionError(f"command failed ({result.returncode}): {args}\n{result.stdout}\n{result.stderr}")
    if not ok and result.returncode == 0:
        raise AssertionError(f"command unexpectedly succeeded: {args}")
    return result


def append(state: Path, op: str, event: str, archive: Path, staging: Path | None = None,
           archive_sha: str | None = None) -> None:
    args = [
        "append", "--state-dir", str(state), "--operation-id", op,
        "--event", event, "--plan-digest", PLAN,
        "--destination", str(archive.parent), "--archive", str(archive),
    ]
    if staging is not None:
        args += ["--staging", str(staging)]
    if archive_sha is not None:
        args += ["--archive-sha256", archive_sha]
    run(*args)


def read_events(state: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in (state / "backup-operations.jsonl").read_text().splitlines()]


def reconcile(state: Path, backup: Path, *roots: Path, ok: bool = True) -> subprocess.CompletedProcess[str]:
    args = [
        "reconcile", "--state-dir", str(state), "--backup-dir", str(backup),
        "--validator", str(VALIDATOR),
    ]
    for root in roots:
        args += ["--allowed-root", str(root)]
    return run(*args, ok=ok)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-backup-journal-") as raw:
        base = Path(raw)
        state = base / "state"
        backup = base / "backups"
        backup.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        run("prepare", "--state-dir", str(state))
        assert (state / "backup-create.lock").exists()
        assert (state / "backup-create.lock").stat().st_mode & 0o777 == 0o600
        op = "1" * 32
        archive = backup / "server-deployment-test.tar.gz"
        staging = backup / f".sd-backup-{op}.tmp"

        # Interrupted staging is the only artifact recovery may automatically remove.
        append(state, op, "started", archive)
        append(state, op, "staging", archive, staging)
        staging.write_bytes(b"partial tar")
        reconcile(state, backup)
        assert not staging.exists(), "owned unpublished staging artifact was not removed"
        assert read_events(state)[-1]["event"] == "interrupted"

        # A published archive is verified at its final path, then recorded as verified.
        source = base / "source"
        source.mkdir()
        (source / "marker").write_text("backup payload\n")
        archive2 = backup / "server-deployment-recovered.tar.gz"
        with tarfile.open(archive2, "w:gz") as tf:
            tf.add(source, arcname=str(source).lstrip("/"))
        digest = hashlib.sha256(archive2.read_bytes()).hexdigest()
        op2 = "2" * 32
        append(state, op2, "started", archive2)
        append(state, op2, "staged", archive2, backup / f".sd-backup-{op2}.tmp", digest)
        append(state, op2, "published", archive2, backup / f".sd-backup-{op2}.tmp", digest)
        reconcile(state, backup, source)
        events = [e for e in read_events(state) if e["operation_id"] == op2]
        assert events[-1]["event"] == "verified", events
        assert archive2.exists(), "recovery must preserve a published archive"

        # An archive without a matching recorded digest is ambiguous and preserved.
        op3 = "3" * 32
        archive3 = backup / "server-deployment-ambiguous.tar.gz"
        archive3.write_bytes(b"do not delete")
        append(state, op3, "started", archive3)
        append(state, op3, "published", archive3)
        result = reconcile(state, backup, source, ok=False)
        assert "ambiguous=1" in result.stdout, result.stdout
        assert archive3.read_bytes() == b"do not delete", "ambiguous published archive was deleted"

        # Incomplete final JSONL records fail closed; no cleanup or truncation occurs.
        journal = state / "backup-operations.jsonl"
        with journal.open("ab") as stream:
            stream.write(b'{"partial":')
        before = journal.read_bytes()
        result = reconcile(state, backup, source, ok=False)
        assert "incomplete trailing record" in result.stderr
        assert journal.read_bytes() == before

        # Symlinked journal files are rejected.
        other = base / "other.jsonl"
        other.write_text("")
        journal.unlink()
        journal.symlink_to(other)
        run("append", "--state-dir", str(state), "--operation-id", "4" * 32,
            "--event", "started", "--plan-digest", PLAN,
            "--destination", str(backup), "--archive", str(backup / "x.tar.gz"), ok=False)

    print("Backup operation journal and recovery tests passed.")


if __name__ == "__main__":
    main()
