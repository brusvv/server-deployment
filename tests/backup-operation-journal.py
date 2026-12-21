#!/usr/bin/env python3
"""Filesystem tests for the private backup operation journal and recovery."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import stat
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from backup_operation_journal import JournalError, append_restore_event, inspect_restore_operations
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


def append_restore(
    state: Path,
    op: str,
    event: str,
    *,
    snapshot_parent_path: str = "/tmp/restore-snapshot-parent",
    snapshot_parent_identity: dict[str, int] | None = None,
    staging_parent_path: str = "/tmp/restore-staging-parent",
    staging_parent_identity: dict[str, int] | None = None,
    **details: object,
) -> None:
    plan_digest = "d" * 64
    archive_sha = "b" * 64
    member_sha = "c" * 64
    roots_sha = "e" * 64
    snapshot_identity = snapshot_parent_identity or {
        "device": 1, "inode": 2, "mode": 0o700,
        "uid": os.geteuid(), "gid": os.getegid(),
    }
    staging_identity = staging_parent_identity or {
        "device": 1, "inode": 3, "mode": 0o700,
        "uid": os.geteuid(), "gid": os.getegid(),
    }
    if event == "restore_snapshot":
        details.setdefault("snapshot_root_identity", {
            "device": 1, "inode": 10, "mode": 0o700,
            "uid": os.geteuid(), "gid": os.getegid(),
        })
    elif event == "restore_stage":
        details.setdefault("staging_root_identity", {
            "device": 1, "inode": 11, "mode": 0o700,
            "uid": os.geteuid(), "gid": os.getegid(),
        })
    append_restore_event(
        state,
        op,
        event,
        plan_digest,
        archive_sha,
        member_sha,
        f".sd-restore-before-{op}",
        f".sd-restore-{op}",
        roots_sha,
        snapshot_parent_path,
        snapshot_identity,
        staging_parent_path,
        staging_identity,
        **details,
    )
    journal = state / "backup-operations.jsonl"
    assert journal.read_bytes().endswith(bytes([10])), "Restore journal event was not newline-terminated"



def resource_identity(st: os.stat_result) -> dict[str, int]:
    import stat
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
        "nlink": st.st_nlink,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
    }


def write_resource_file(path: Path, payload: bytes, mode: int) -> dict[str, int]:
    import stat
    fd = os.open(
        path,
        os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
        mode,
    )
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise AssertionError(f"short write while creating resource fixture: {path}")
            view = view[written:]
        os.fchmod(fd, mode)
        os.fsync(fd)
        st = os.fstat(fd)
        assert stat.S_ISREG(st.st_mode)
        return resource_identity(st)
    finally:
        os.close(fd)


def make_resource_fixture(
    base: Path,
    operation_id: str,
    *,
    create_temporary: bool = True,
) -> dict[str, object]:
    parent = base / f"restore-resource-{operation_id}"
    snapshot = base / f"restore-resource-snapshot-{operation_id}"
    parent.mkdir(mode=0o700)
    snapshot.mkdir(mode=0o700)
    os.chmod(parent, 0o700)
    os.chmod(snapshot, 0o700)

    target = parent / "settings.yml"
    before_payload = b"before-state fixture\\n"
    after_payload = b"restored-state fixture\\n"
    before_identity = write_resource_file(target, before_payload, 0o640)

    snapshot_blob = "resource-000000.blob"
    snapshot_blob_path = snapshot / snapshot_blob
    write_resource_file(snapshot_blob_path, before_payload, 0o600)
    assert hashlib.sha256(snapshot_blob_path.read_bytes()).hexdigest() == hashlib.sha256(before_payload).hexdigest()

    temporary_name = f".sd-restore-{operation_id}-r000000.swap"
    temporary_path = parent / temporary_name
    expected_identity = (
        write_resource_file(temporary_path, after_payload, 0o640)
        if create_temporary else None
    )
    parent_identity = resource_identity(os.stat(parent, follow_symlinks=False))
    return {
        "operation_id": operation_id,
        "parent": parent,
        "parent_identity": parent_identity,
        "target": target,
        "temporary": temporary_path,
        "temporary_name": temporary_name,
        "before_payload": before_payload,
        "after_payload": after_payload,
        "before_identity": before_identity,
        "expected_identity": expected_identity,
        "before_sha256": hashlib.sha256(before_payload).hexdigest(),
        "after_sha256": hashlib.sha256(after_payload).hexdigest(),
        "expected_size": len(after_payload),
        "snapshot_blob": snapshot_blob,
        "snapshot_blob_path": snapshot_blob_path,
    }


def resource_event_details(
    fixture: dict[str, object],
    *,
    step: str,
    action: str,
    classification: str,
    expected_identity: dict[str, int] | None = None,
    observed_identity: dict[str, int] | None = None,
    counterpart_identity: dict[str, int] | None = None,
) -> dict[str, object]:
    return {
        "resource_index": 0,
        "resource_path": "opt/app/settings.yml",
        "resource_type": "file",
        "step": step,
        "action": action,
        "before_state": "present",
        "before_sha256": fixture["before_sha256"],
        "after_sha256": fixture["after_sha256"],
        "snapshot_blob": fixture["snapshot_blob"],
        "before_identity": fixture["before_identity"],
        "parent_identity": fixture["parent_identity"],
        "expected_identity": expected_identity,
        "observed_identity": observed_identity,
        "counterpart_identity": counterpart_identity,
        "expected_size": fixture["expected_size"],
        "temporary_name": fixture["temporary_name"],
        "classification": classification,
    }


def exchange_resource_fixture(fixture: dict[str, object]) -> tuple[dict[str, int], dict[str, int]]:
    """Simulate a completed name exchange and return actual post-exchange identities."""
    parent = fixture["parent"]
    target = fixture["target"]
    temporary = fixture["temporary"]
    hold = parent / f".fixture-hold-{fixture['operation_id']}"
    os.rename(target, hold)
    os.rename(temporary, target)
    os.rename(hold, temporary)
    return (
        resource_identity(os.stat(target, follow_symlinks=False)),
        resource_identity(os.stat(temporary, follow_symlinks=False)),
    )


def rollback_resource_fixture(fixture: dict[str, object]) -> tuple[dict[str, int], dict[str, int]]:
    """Simulate the inverse exchange and return actual post-rollback identities."""
    parent = fixture["parent"]
    target = fixture["target"]
    temporary = fixture["temporary"]
    hold = parent / f".fixture-rollback-{fixture['operation_id']}"
    os.rename(temporary, hold)
    os.rename(target, temporary)
    os.rename(hold, target)
    return (
        resource_identity(os.stat(target, follow_symlinks=False)),
        resource_identity(os.stat(temporary, follow_symlinks=False)),
    )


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

        # A crash after hard-link publication leaves final archive and staging
        # names on the same inode. Recovery verifies that binding before unlink.
        op4 = "4" * 32
        archive4 = backup / "server-deployment-hardlink-recovered.tar.gz"
        archive4.write_bytes(archive2.read_bytes())
        digest4 = hashlib.sha256(archive4.read_bytes()).hexdigest()
        staging4 = backup / f".sd-backup-{op4}.tmp"
        os.link(archive4, staging4)
        assert archive4.stat().st_ino == staging4.stat().st_ino
        append(state, op4, "started", archive4)
        append(state, op4, "staged", archive4, staging4, digest4)
        append(state, op4, "published", archive4, staging4, digest4)
        reconcile(state, backup, source)
        assert archive4.exists() and not staging4.exists()
        assert [e for e in read_events(state) if e["operation_id"] == op4][-1]["event"] == "verified"

        # Oversized staging is rejected from fstat before any content is read;
        # use a sparse file to exercise the size gate without allocating 1 GiB.
        op5 = "5" * 32
        archive5 = backup / "server-deployment-oversized-staging.tar.gz"
        archive5.write_bytes(archive2.read_bytes())
        digest5 = hashlib.sha256(archive5.read_bytes()).hexdigest()
        staging5 = backup / f".sd-backup-{op5}.tmp"
        with staging5.open("wb") as stream:
            stream.truncate(1024 * 1024 * 1024 + 1)
        append(state, op5, "started", archive5)
        append(state, op5, "staged", archive5, staging5, digest5)
        append(state, op5, "published", archive5, staging5, digest5)
        oversized = reconcile(state, backup, source, ok=False)
        assert staging5.exists() and staging5.stat().st_size == 1024 * 1024 * 1024 + 1
        assert [e for e in read_events(state) if e["operation_id"] == op5][-1]["event"] == "ambiguous"

        # A symlinked staging pathname is never followed during recovery.
        op6 = "6" * 32
        archive6 = backup / "server-deployment-symlink-staging.tar.gz"
        archive6.write_bytes(archive2.read_bytes())
        digest6 = hashlib.sha256(archive6.read_bytes()).hexdigest()
        outside = base / "outside-staging-target"
        outside.write_text("must remain untouched")
        staging6 = backup / f".sd-backup-{op6}.tmp"
        staging6.symlink_to(outside)
        append(state, op6, "started", archive6)
        append(state, op6, "staged", archive6, staging6, digest6)
        append(state, op6, "published", archive6, staging6, digest6)
        symlink_result = reconcile(state, backup, source, ok=False)
        assert staging6.is_symlink() and outside.read_text() == "must remain untouched"
        assert [e for e in read_events(state) if e["operation_id"] == op6][-1]["event"] == "ambiguous"

        # O_NONBLOCK must make a FIFO staging replacement fail immediately.
        op7 = "7" * 32
        archive7 = backup / "server-deployment-fifo-staging.tar.gz"
        archive7.write_bytes(archive2.read_bytes())
        digest7 = hashlib.sha256(archive7.read_bytes()).hexdigest()
        staging7 = backup / f".sd-backup-{op7}.tmp"
        os.mkfifo(staging7, 0o600)
        append(state, op7, "started", archive7)
        append(state, op7, "staged", archive7, staging7, digest7)
        append(state, op7, "published", archive7, staging7, digest7)
        fifo_result = reconcile(state, backup, source, ok=False)
        assert stat.S_ISFIFO(staging7.lstat().st_mode)
        assert [e for e in read_events(state) if e["operation_id"] == op7][-1]["event"] == "ambiguous"

        # A regular staging file with a digest different from the verified
        # published archive is never deleted and the operation remains ambiguous.
        op8 = "8" * 32
        archive8 = backup / "server-deployment-mismatched-staging.tar.gz"
        archive8.write_bytes(archive2.read_bytes())
        digest8 = hashlib.sha256(archive8.read_bytes()).hexdigest()
        staging8 = backup / f".sd-backup-{op8}.tmp"
        staging8.write_bytes(b"not the published archive")
        append(state, op8, "started", archive8)
        append(state, op8, "staged", archive8, staging8, digest8)
        append(state, op8, "published", archive8, staging8, digest8)
        mismatch = reconcile(state, backup, source, ok=False)
        assert staging8.read_bytes() == b"not the published archive"
        assert [e for e in read_events(state) if e["operation_id"] == op8][-1]["event"] == "ambiguous"


        # An archive without a matching recorded digest is ambiguous and preserved.
        op3 = "3" * 32
        archive3 = backup / "server-deployment-ambiguous.tar.gz"
        archive3.write_bytes(b"do not delete")
        append(state, op3, "started", archive3)
        append(state, op3, "published", archive3)
        result = reconcile(state, backup, source, ok=False)
        assert [e for e in read_events(state) if e["operation_id"] == op3][-1]["event"] == "ambiguous"
        assert archive3.read_bytes() == b"do not delete", "ambiguous published archive was deleted"

        # Recovery refuses a backup directory accessible to group/other users.
        # The operation journal and staging file remain untouched until the
        # directory is returned to private 0700 permissions.
        unsafe_state = base / "unsafe-backup-state"
        unsafe_backup = base / "unsafe-backup-dir"
        unsafe_state.mkdir(mode=0o700)
        unsafe_backup.mkdir(mode=0o700)
        run("prepare", "--state-dir", str(unsafe_state))
        unsafe_op = "c" * 32
        unsafe_archive = unsafe_backup / "server-deployment-unsafe-directory.tar.gz"
        unsafe_staging = unsafe_backup / f".sd-backup-{unsafe_op}.tmp"
        append(unsafe_state, unsafe_op, "started", unsafe_archive)
        append(unsafe_state, unsafe_op, "staging", unsafe_archive, unsafe_staging)
        unsafe_staging.write_bytes(b"keep until directory is private")
        os.chmod(unsafe_backup, 0o755)
        unsafe_result = reconcile(unsafe_state, unsafe_backup, ok=False)
        assert unsafe_staging.read_bytes() == b"keep until directory is private"
        assert read_events(unsafe_state)[-1]["event"] == "staging"
        os.chmod(unsafe_backup, 0o700)
        reconcile(unsafe_state, unsafe_backup)
        assert not unsafe_staging.exists()
        assert read_events(unsafe_state)[-1]["event"] == "interrupted"

        # Per-resource journal records bind the before object, its parent,
        # expected replacement inode, independent read-back and rollback peer.
        resource_op = "f" * 32
        append_restore(state, resource_op, "restore_started")
        append_restore(
            state, resource_op, "restore_snapshot",
            snapshot_sha256="1" * 64,
            snapshot_manifest_file_sha256="2" * 64,
            resource_count=1,
            total_file_bytes=128,
        )
        append_restore(
            state, resource_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=1,
            total_file_bytes=96,
        )
        append_restore(state, resource_op, "restore_phase", phase="PREPARED")
        append_restore(state, resource_op, "restore_phase", phase="APPLYING")

        before_identity = {
            "device": 1, "inode": 20, "mode": 0o640,
            "uid": os.geteuid(), "gid": os.getegid(),
            "nlink": 1, "size": 12, "mtime_ns": 100, "ctime_ns": 200,
        }
        parent_identity = {
            "device": 1, "inode": 21, "mode": 0o755,
            "uid": os.geteuid(), "gid": os.getegid(),
            "nlink": 2, "size": 4096, "mtime_ns": 101, "ctime_ns": 201,
        }
        expected_identity = {
            "device": 1, "inode": 22, "mode": 0o640,
            "uid": os.geteuid(), "gid": os.getegid(),
            "nlink": 1, "size": 14, "mtime_ns": 102, "ctime_ns": 202,
        }
        before_after_rename = dict(before_identity, ctime_ns=203)
        expected_after_rename = dict(expected_identity, ctime_ns=204)
        snapshot_blob = "resource-000000.blob"
        temporary_name = f".sd-restore-{resource_op}-r000000.swap"
        common_resource = {
            "resource_index": 0,
            "resource_path": "opt/app/settings.yml",
            "resource_type": "file",
            "before_state": "present",
            "before_sha256": "3" * 64,
            "after_sha256": "4" * 64,
            "snapshot_blob": snapshot_blob,
            "before_identity": before_identity,
            "parent_identity": parent_identity,
            "expected_size": 14,
            "temporary_name": temporary_name,
        }
        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="apply_intent", action="apply",
            expected_identity=None, observed_identity=None, counterpart_identity=None,
            classification="intent",
        )
        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="apply_ready", action="apply",
            expected_identity=expected_identity, observed_identity=None, counterpart_identity=None,
            classification="ready",
        )
        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="applied", action="apply",
            expected_identity=expected_identity,
            observed_identity=expected_after_rename,
            counterpart_identity=before_after_rename,
            classification="applied",
        )
        progress = inspect_restore_operations(state)[resource_op]
        assert progress["resource_steps"][0] == "applied"
        assert progress["resource_progress"][0]["expected_identity"] == expected_identity
        assert progress["resource_progress"][0]["observed_identity"] == expected_after_rename

        # Recovery observations do not erase the last durable operation step.
        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="recovery_observed", action="recovery",
            expected_identity=expected_identity,
            observed_identity=expected_after_rename,
            counterpart_identity=before_after_rename,
            classification="applied",
        )
        progress = inspect_restore_operations(state)[resource_op]
        assert progress["resource_steps"][0] == "applied"
        assert progress["resource_observations"][0][-1]["classification"] == "applied"

        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="rollback_intent", action="rollback",
            expected_identity=expected_identity,
            observed_identity=expected_after_rename,
            counterpart_identity=before_after_rename,
            classification="intent",
        )
        append_restore(
            state, resource_op, "restore_resource",
            **common_resource,
            step="rolled_back", action="rollback",
            expected_identity=expected_identity,
            observed_identity=before_after_rename,
            counterpart_identity=expected_after_rename,
            classification="rolled_back",
        )
        progress = inspect_restore_operations(state)[resource_op]
        assert progress["resource_steps"][0] == "rolled_back"
        assert progress["resource_progress"][0]["observed_identity"] == before_after_rename

        # An immutable after digest cannot be silently changed by a later event.
        try:
            changed_resource = dict(common_resource, after_sha256="5" * 64)
            append_restore(
                state, resource_op, "restore_resource",
                **changed_resource,
                step="recovery_observed", action="recovery",
                expected_identity=expected_identity,
                observed_identity=before_after_rename,
                counterpart_identity=expected_after_rename,
                classification="rolled_back",
            )
        except JournalError:
            pass
        else:
            raise AssertionError("Restore resource journal accepted a changed immutable after digest")

        append_restore(state, resource_op, "restore_phase", phase="ROLLED_BACK")

        # Restore operations share the JSONL journal but are not Backup
        # publication records. Backup reconcile must preserve both pending
        # Restore artifacts and return a non-zero quiescence status.
        restore_op = "a1" * 16
        restore_snapshot = backup / f".sd-restore-before-{restore_op}"
        restore_stage = backup / f".sd-restore-{restore_op}"
        restore_snapshot.mkdir(mode=0o700)
        restore_stage.mkdir(mode=0o700)
        append_restore(state, restore_op, "restore_started")
        append_restore(
            state, restore_op, "restore_snapshot",
            snapshot_sha256="f" * 64,
            snapshot_manifest_file_sha256="1" * 64,
            resource_count=2,
            total_file_bytes=128,
        )
        append_restore(
            state, restore_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=2,
            total_file_bytes=96,
        )
        append_restore(state, restore_op, "restore_phase", phase="PREPARED")
        restore_states = inspect_restore_operations(state)
        assert restore_states[restore_op]["phase"] == "PREPARED"
        assert restore_states[restore_op]["terminal"] is False
        # Artifact parent paths and their stable directory identities are
        # part of the immutable Restore operation identity across every event.
        parent_identity_op = "a2" * 16
        append_restore(state, parent_identity_op, "restore_started")
        try:
            append_restore(
                state,
                parent_identity_op,
                "restore_snapshot",
                snapshot_parent_identity={
                    "device": 1, "inode": 99, "mode": 0o700,
                    "uid": os.geteuid(), "gid": os.getegid(),
                },
                snapshot_sha256="a" * 64,
                snapshot_manifest_file_sha256="b" * 64,
                resource_count=0,
                total_file_bytes=0,
            )
        except JournalError:
            pass
        else:
            raise AssertionError("Restore journal accepted a changed artifact parent inode")
        assert inspect_restore_operations(state)[parent_identity_op]["phase"] is None
        # The rejected mutation did not append an event. Complete this valid
        # operation so it does not inflate restore_pending in later assertions.
        append_restore(
            state, parent_identity_op, "restore_snapshot",
            snapshot_sha256="a" * 64,
            snapshot_manifest_file_sha256="b" * 64,
            resource_count=0,
            total_file_bytes=0,
        )
        append_restore(
            state, parent_identity_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=0,
            total_file_bytes=0,
        )
        append_restore(state, parent_identity_op, "restore_phase", phase="PREPARED")
        append_restore(state, parent_identity_op, "restore_phase", phase="APPLYING")
        append_restore(state, parent_identity_op, "restore_phase", phase="COMMITTED")
        assert inspect_restore_operations(state)[parent_identity_op]["terminal"] is True

        invalid_artifact_root_op = "a3" * 16
        append_restore(state, invalid_artifact_root_op, "restore_started")
        try:
            append_restore(
                state,
                invalid_artifact_root_op,
                "restore_snapshot",
                snapshot_root_identity={
                    "device": 1, "inode": 0, "mode": 0o700,
                    "uid": os.geteuid(), "gid": os.getegid(),
                },
                snapshot_sha256="b" * 64,
                snapshot_manifest_file_sha256="c" * 64,
                resource_count=0,
                total_file_bytes=0,
            )
        except JournalError:
            pass
        else:
            raise AssertionError("Restore journal accepted an invalid snapshot root identity")
        assert inspect_restore_operations(state)[invalid_artifact_root_op]["phase"] is None
        # The invalid snapshot event was rejected, but restore_started is
        # durable. Complete this valid fixture operation before later pending
        # counts are asserted.
        append_restore(
            state, invalid_artifact_root_op, "restore_snapshot",
            snapshot_sha256="b" * 64,
            snapshot_manifest_file_sha256="c" * 64,
            resource_count=0,
            total_file_bytes=0,
        )
        append_restore(
            state, invalid_artifact_root_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=0,
            total_file_bytes=0,
        )
        append_restore(state, invalid_artifact_root_op, "restore_phase", phase="PREPARED")
        append_restore(state, invalid_artifact_root_op, "restore_phase", phase="APPLYING")
        append_restore(state, invalid_artifact_root_op, "restore_phase", phase="COMMITTED")
        assert inspect_restore_operations(state)[invalid_artifact_root_op]["terminal"] is True

        malformed_parent_op = "a4" * 16
        try:
            append_restore(
                state,
                malformed_parent_op,
                "restore_started",
                snapshot_parent_path="/tmp/../unsafe-parent",
            )
        except JournalError:
            pass
        else:
            raise AssertionError("Restore journal accepted a non-canonical artifact parent path")

        before_restore_reconcile = read_events(state)
        pending_result = reconcile(state, backup, source, ok=False)
        assert pending_result.returncode == 2, pending_result.stdout
        assert "restore_pending=1" in pending_result.stdout, pending_result.stdout
        assert read_events(state) == before_restore_reconcile, "Backup reconcile modified Restore journal records"
        assert restore_snapshot.is_dir(), "Backup reconcile deleted the Restore snapshot"
        assert restore_stage.is_dir(), "Backup reconcile deleted the Restore staging tree"

        # A terminal Restore operation is retained but no longer contributes
        # to restore_pending.
        terminal_op = "a5" * 16
        append_restore(state, terminal_op, "restore_started")
        append_restore(
            state, terminal_op, "restore_snapshot",
            snapshot_sha256="2" * 64,
            snapshot_manifest_file_sha256="3" * 64,
            resource_count=0,
            total_file_bytes=0,
        )
        append_restore(
            state, terminal_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=0,
            total_file_bytes=0,
        )
        append_restore(state, terminal_op, "restore_phase", phase="PREPARED")
        append_restore(state, terminal_op, "restore_phase", phase="APPLYING")
        append_restore(state, terminal_op, "restore_phase", phase="COMMITTED")
        terminal_states = inspect_restore_operations(state)
        assert terminal_states[terminal_op]["terminal"] is True
        assert terminal_states[terminal_op]["snapshot_root_identity"]["inode"] == 10
        assert terminal_states[terminal_op]["staging_root_identity"]["inode"] == 11

        # Every mandatory resource field is independently required by the
        # writer. These failures happen before append and do not weaken the
        # schema or alter the durable operation history.
        schema_op = "a6" * 16
        append_restore(state, schema_op, "restore_started")
        append_restore(
            state, schema_op, "restore_snapshot",
            snapshot_sha256="6" * 64,
            snapshot_manifest_file_sha256="7" * 64,
            resource_count=1,
            total_file_bytes=32,
        )
        append_restore(
            state, schema_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=1,
            total_file_bytes=24,
        )
        append_restore(state, schema_op, "restore_phase", phase="PREPARED")
        append_restore(state, schema_op, "restore_phase", phase="APPLYING")
        schema_fixture = make_resource_fixture(base, schema_op, create_temporary=False)
        valid_schema_intent = resource_event_details(
            schema_fixture,
            step="apply_intent",
            action="apply",
            classification="intent",
        )
        mandatory_fields = (
            "resource_index", "resource_path", "resource_type", "step",
            "before_state", "before_sha256", "after_sha256", "snapshot_blob",
            "action", "before_identity", "parent_identity", "expected_identity",
            "observed_identity", "counterpart_identity", "expected_size",
            "temporary_name", "classification",
        )
        for field in mandatory_fields:
            incomplete = dict(valid_schema_intent)
            incomplete.pop(field)
            try:
                append_restore(state, schema_op, "restore_resource", **incomplete)
            except JournalError as exc:
                assert field in str(exc), (field, str(exc))
            else:
                raise AssertionError(f"Restore journal accepted resource event without {field}")
        assert inspect_restore_operations(state)[schema_op]["resource_steps"] == {}
        # A terminal record cannot bypass a resource result. A durable intent
        # is not proof of success or rollback completion.
        append_restore(state, schema_op, "restore_resource", **valid_schema_intent)
        for terminal_phase in ("COMMITTED", "ROLLED_BACK"):
            try:
                append_restore(state, schema_op, "restore_phase", phase=terminal_phase)
            except JournalError:
                pass
            else:
                raise AssertionError(
                    f"Restore journal accepted {terminal_phase} with unresolved apply_intent"
                )
        append_restore(
            state, schema_op, "restore_resource",
            **resource_event_details(
                schema_fixture,
                step="not_applied",
                action="recovery",
                classification="not_applied",
                observed_identity=schema_fixture["before_identity"],
            ),
        )
        append_restore(state, schema_op, "restore_phase", phase="ROLLED_BACK")
        schema_state = inspect_restore_operations(state)[schema_op]
        assert schema_state["terminal"] is True
        assert schema_state["resource_steps"][0] == "not_applied"

        # RECOVERY_REQUIRED cannot bypass verified snapshot/staging prerequisites.
        # This is a fully valid apply_intent schema, constructed from actual
        # stat/fstat data; rejection must be caused by missing verified
        # snapshot/stage artifacts, not by a malformed test event.
        invalid_op = "a7" * 16
        append_restore(state, invalid_op, "restore_started")
        append_restore(state, invalid_op, "restore_phase", phase="RECOVERY_REQUIRED")
        for forbidden_phase in ("APPLYING", "COMMITTED", "ROLLED_BACK"):
            try:
                append_restore(state, invalid_op, "restore_phase", phase=forbidden_phase)
            except JournalError:
                pass
            else:
                raise AssertionError(
                    f"Restore without snapshot/stage entered forbidden phase {forbidden_phase}"
                )
        invalid_fixture = make_resource_fixture(base, invalid_op, create_temporary=False)
        valid_invalid_intent = resource_event_details(
            invalid_fixture,
            step="apply_intent",
            action="apply",
            classification="intent",
        )
        try:
            append_restore(state, invalid_op, "restore_resource", **valid_invalid_intent)
        except JournalError as exc:
            assert "before verified snapshot and staging" in str(exc), str(exc)
        else:
            raise AssertionError("Restore without snapshot/stage recorded resource progress")
        invalid_state = inspect_restore_operations(state)[invalid_op]
        assert invalid_state["phase"] == "RECOVERY_REQUIRED"
        assert invalid_state["terminal"] is False
        assert invalid_state["resource_steps"] == {}

        # A reviewed recovery may resume APPLYING only when both artifacts
        # were already verified and journaled before RECOVERY_REQUIRED. The
        # recovery fixture carries complete, real before/after identities.
        recovery_op = "a8" * 16
        recovery_fixture = make_resource_fixture(base, recovery_op)
        append_restore(state, recovery_op, "restore_started")
        append_restore(
            state, recovery_op, "restore_snapshot",
            snapshot_sha256="4" * 64,
            snapshot_manifest_file_sha256="5" * 64,
            resource_count=1,
            total_file_bytes=len(recovery_fixture["before_payload"]),
        )
        append_restore(
            state, recovery_op, "restore_stage",
            staged_manifest_sha256="c" * 64,
            file_count=1,
            total_file_bytes=len(recovery_fixture["after_payload"]),
        )
        append_restore(state, recovery_op, "restore_phase", phase="PREPARED")
        append_restore(state, recovery_op, "restore_phase", phase="RECOVERY_REQUIRED")
        for forbidden_phase in ("COMMITTED", "ROLLED_BACK"):
            try:
                append_restore(state, recovery_op, "restore_phase", phase=forbidden_phase)
            except JournalError:
                pass
            else:
                raise AssertionError(
                    f"Restore recovery bypassed APPLYING before {forbidden_phase}"
                )
        append_restore(state, recovery_op, "restore_phase", phase="APPLYING")
        append_restore(
            state, recovery_op, "restore_resource",
            **resource_event_details(
                recovery_fixture,
                step="apply_intent",
                action="apply",
                classification="intent",
            ),
        )
        append_restore(
            state, recovery_op, "restore_resource",
            **resource_event_details(
                recovery_fixture,
                step="apply_ready",
                action="apply",
                classification="ready",
                expected_identity=recovery_fixture["expected_identity"],
            ),
        )
        recovery_observed, recovery_counterpart = exchange_resource_fixture(recovery_fixture)
        append_restore(
            state, recovery_op, "restore_resource",
            **resource_event_details(
                recovery_fixture,
                step="applied",
                action="apply",
                classification="applied",
                expected_identity=recovery_fixture["expected_identity"],
                observed_identity=recovery_observed,
                counterpart_identity=recovery_counterpart,
            ),
        )
        recovery_state = inspect_restore_operations(state)[recovery_op]
        assert recovery_state["resource_steps"][0] == "applied"
        assert recovery_state["resource_progress"][0]["observed_identity"] == recovery_observed
        append_restore(state, recovery_op, "restore_phase", phase="COMMITTED")
        assert inspect_restore_operations(state)[recovery_op]["terminal"] is True

        pending_result = reconcile(state, backup, source, ok=False)
        assert "restore_pending=2" in pending_result.stdout, pending_result.stdout
        assert restore_snapshot.is_dir() and restore_stage.is_dir()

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
