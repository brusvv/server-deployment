#!/usr/bin/env python3
"""Disposable-fixture tests for read-only Restore artifact recovery inspection."""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import backup_restore_prepare
from backup_restore_plan import observe_restore_plan
from backup_restore_prepare import prepare_restore_operation
import backup_restore_recovery
from backup_restore_recovery import (
    RestoreRecoveryInspectionError,
    inspect_restore_operation,
    rediscover_restore_operation,
)
from backup_operation_journal import inspect_restore_operations


def roots() -> list[dict[str, str]]:
    return [
        {"path": "/opt/app", "kind": "directory"},
        {"path": "/etc/haproxy/haproxy.cfg", "kind": "file"},
    ]


def make_archive(path: Path) -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        directory = tarfile.TarInfo("opt/app/")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)

        member = tarfile.TarInfo("opt/app/settings.yml")
        payload = b"restored-application-settings\n"
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

        proxy = tarfile.TarInfo("etc/haproxy/haproxy.cfg")
        proxy_payload = b"frontend restored\n"
        proxy.size = len(proxy_payload)
        archive.addfile(proxy, io.BytesIO(proxy_payload))


def open_file(path: Path, flags: int = os.O_RDONLY) -> int:
    return os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC)


def open_dir(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def fixture(base: Path, operation_id: str) -> dict[str, object]:
    fsroot = base / "fsroot"
    app = fsroot / "opt" / "app"
    haproxy_parent = fsroot / "etc" / "haproxy"
    app.mkdir(parents=True)
    haproxy_parent.mkdir(parents=True)
    settings = app / "settings.yml"
    settings.write_bytes(b"current-application-settings\n")
    proxy = haproxy_parent / "haproxy.cfg"
    proxy.write_bytes(b"frontend current\n")

    archive = base / "backup.tar.gz"
    make_archive(archive)
    state = base / "state"
    snapshot_parent = base / "snapshots"
    staging_parent = base / "staging"
    for path in (state, snapshot_parent, staging_parent):
        path.mkdir(mode=0o700)
        os.chmod(path, 0o700)

    archive_fd = open_file(archive)
    snapshot_fd = open_dir(snapshot_parent)
    staging_fd = open_dir(staging_parent)
    plan = observe_restore_plan(
        archive_fd, roots(), str(fsroot), operation_id=operation_id
    )
    result = prepare_restore_operation(
        archive_fd,
        roots(),
        plan,
        state,
        snapshot_fd,
        staging_fd,
        str(snapshot_parent),
        str(staging_parent),
    )
    return {
        "fsroot": fsroot,
        "state": state,
        "snapshot_parent": snapshot_parent,
        "staging_parent": staging_parent,
        "archive": archive,
        "archive_fd": archive_fd,
        "snapshot_fd": snapshot_fd,
        "staging_fd": staging_fd,
        "plan": plan,
        "result": result,
        "settings": settings,
        "proxy": proxy,
        "operation_id": operation_id,
    }


def close_fixture(item: dict[str, object]) -> None:
    for key in ("archive_fd", "snapshot_fd", "staging_fd"):
        fd = item.get(key)
        if isinstance(fd, int):
            os.close(fd)
            item[key] = None


def tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root)).encode()
        digest.update(relative + b"\x00")
        if path.is_file():
            digest.update(path.read_bytes())
        elif path.is_dir():
            digest.update(b"DIR")
    return digest.hexdigest()


def expect_inspection_failure(*args, **kwargs) -> str:
    try:
        inspect_restore_operation(*args, **kwargs)
    except RestoreRecoveryInspectionError as exc:
        return str(exc)
    raise AssertionError("tampered Restore recovery artifacts unexpectedly verified")


def inspect(item: dict[str, object]) -> dict[str, object]:
    return inspect_restore_operation(
        item["state"],
        item["operation_id"],
        item["archive_fd"],
        roots(),
        item["plan"],
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-recovery-") as raw:
        base = Path(raw)

        # A complete PREPARED operation verifies from the journaled absolute
        # parent paths, parent identities and operation-directory identities.
        happy = fixture(base / "happy", "1" * 32)
        try:
            state_before = (happy["state"] / "backup-operations.jsonl").read_bytes()
            snapshot_root = happy["snapshot_parent"] / (".sd-restore-before-" + "1" * 32)
            staging_root = happy["staging_parent"] / (".sd-restore-" + "1" * 32)
            snapshot_before = tree_digest(snapshot_root)
            stage_before = tree_digest(staging_root)
            destination_before = happy["settings"].read_bytes()
            result = inspect(happy)
            assert result["phase"] == "PREPARED"
            assert result["terminal"] is False
            assert result["snapshot_verified"] is True
            assert result["stage_verified"] is True
            assert result["recoverable_evidence_verified"] is True
            assert result["apply_ready"] is False
            assert "recovery-executor-not-implemented" in result["blockers"]
            assert result["snapshot"]["snapshot_sha256"]
            assert result["staging"]["manifest_sha256"] == happy["plan"]["manifest_sha256"]

            # Inspection is read-only: journal, artifacts and destinations stay byte-identical.
            assert (happy["state"] / "backup-operations.jsonl").read_bytes() == state_before
            assert tree_digest(snapshot_root) == snapshot_before
            assert tree_digest(staging_root) == stage_before
            assert happy["settings"].read_bytes() == destination_before

            # If the journal's event set changes between the initial read and
            # final consistency read, inspection must fail closed.
            real_inspect = backup_restore_recovery.inspect_restore_operations
            journal_reads = 0

            def mutate_journal_read(state_dir):
                nonlocal journal_reads
                result = real_inspect(state_dir)
                journal_reads += 1
                if journal_reads == 2:
                    result["1" * 32]["events"] = list(result["1" * 32]["events"]) + [
                        {"event": "restore_phase", "phase": "RECOVERY_REQUIRED"}
                    ]
                return result

            with mock.patch.object(
                backup_restore_recovery,
                "inspect_restore_operations",
                side_effect=mutate_journal_read,
            ):
                error = expect_inspection_failure(
                    happy["state"], "1" * 32, happy["archive_fd"],
                    roots(), happy["plan"],
                )
            assert "journal changed" in error
        finally:
            close_fixture(happy)

        # A fresh process can rediscover PREPARED from the journal after every original
        # descriptor is closed. No archive FD or in-memory plan is passed to the API.
        restart = fixture(base / "restart", "9" * 32)
        restart_operation_id = restart["operation_id"]
        restart_state = restart["state"]
        restart_settings_before = restart["settings"].read_bytes()
        close_fixture(restart)
        restart["archive"].unlink()
        restart["plan"] = None
        rediscovered = rediscover_restore_operation(restart_state, restart_operation_id)
        assert rediscovered["phase"] == "PREPARED"
        assert rediscovered["inputs_verified"] is True, rediscovered["blockers"]
        assert rediscovered["archive_sha256"]
        assert rediscovered["plan_sha256"]
        assert rediscovered["inspection"]["recoverable_evidence_verified"] is True
        assert rediscovered["apply_ready"] is False
        assert (restart["settings"]).read_bytes() == restart_settings_before

        # The durable archive copy is independently digest-checked after restart.
        archive_input_tamper = fixture(base / "archive-input-tamper", "a" * 32)
        archive_input_state = archive_input_tamper["state"]
        archive_input_id = archive_input_tamper["operation_id"]
        archive_input_dir = archive_input_tamper["snapshot_parent"] / (".sd-restore-inputs-" + archive_input_id)
        close_fixture(archive_input_tamper)
        archive_copy = archive_input_dir / "source.archive"
        archive_payload = archive_copy.read_bytes()
        archive_copy.write_bytes(archive_payload[:-1] + bytes([archive_payload[-1] ^ 1]))
        archive_unavailable = rediscover_restore_operation(archive_input_state, archive_input_id)
        assert archive_unavailable["inputs_verified"] is False
        assert archive_unavailable["phase"] == "PREPARED"
        assert "durable-input-bundle-unavailable-or-invalid" in archive_unavailable["blockers"][0]
        assert "archive" in archive_unavailable["blockers"][1] or "digest" in archive_unavailable["blockers"][1]

        # The canonical plan copy is independently digest-checked after restart.
        plan_input_tamper = fixture(base / "plan-input-tamper", "b" * 32)
        plan_input_state = plan_input_tamper["state"]
        plan_input_id = plan_input_tamper["operation_id"]
        plan_input_dir = plan_input_tamper["snapshot_parent"] / (".sd-restore-inputs-" + plan_input_id)
        close_fixture(plan_input_tamper)
        plan_copy = plan_input_dir / "plan.json"
        plan_payload = plan_copy.read_bytes()
        plan_copy.write_bytes(plan_payload[:-1] + bytes([plan_payload[-1] ^ 1]))
        plan_unavailable = rediscover_restore_operation(plan_input_state, plan_input_id)
        assert plan_unavailable["inputs_verified"] is False
        assert plan_unavailable["phase"] == "PREPARED"
        assert "plan" in plan_unavailable["blockers"][1] or "digest" in plan_unavailable["blockers"][1] or "JSON" in plan_unavailable["blockers"][1]

        # The input operation directory is reopened without following a symlink.
        input_root_swap = fixture(base / "input-root-swap", "c" * 32)
        input_root_state = input_root_swap["state"]
        input_root_id = input_root_swap["operation_id"]
        input_parent = input_root_swap["snapshot_parent"]
        input_name = ".sd-restore-inputs-" + input_root_id
        retained_input = input_parent / "input-root-retained"
        close_fixture(input_root_swap)
        (input_parent / input_name).rename(retained_input)
        (input_parent / input_name).symlink_to(retained_input, target_is_directory=True)
        root_unavailable = rediscover_restore_operation(input_root_state, input_root_id)
        assert root_unavailable["inputs_verified"] is False
        assert root_unavailable["phase"] == "PREPARED"
        assert "input" in root_unavailable["blockers"][1] or "symlink" in root_unavailable["blockers"][1] or "directory" in root_unavailable["blockers"][1]

        # Snapshot blob tampering is detected from the manifest and before-state digest.
        snapshot_tamper = fixture(base / "snapshot-tamper", "2" * 32)
        try:
            blob = next((snapshot_tamper["snapshot_parent"] / (".sd-restore-before-" + "2" * 32)).glob("resource-*.blob"))
            payload = blob.read_bytes()
            blob.write_bytes(payload[:-1] + bytes([payload[-1] ^ 1]))
            error = expect_inspection_failure(
                snapshot_tamper["state"], "2" * 32, snapshot_tamper["archive_fd"],
                roots(), snapshot_tamper["plan"],
            )
            assert "blob" in error or "digest" in error
        finally:
            close_fixture(snapshot_tamper)

        # Stage file tampering is detected by descriptor-relative tree inventory/digest checks.
        stage_tamper = fixture(base / "stage-tamper", "3" * 32)
        try:
            staged = (
                stage_tamper["staging_parent"] / (".sd-restore-" + "3" * 32)
                / "opt" / "app" / "settings.yml"
            )
            staged.write_bytes(b"tampered-stage\n")
            error = expect_inspection_failure(
                stage_tamper["state"], "3" * 32, stage_tamper["archive_fd"],
                roots(), stage_tamper["plan"],
            )
            assert "staging" in error or "digest" in error
        finally:
            close_fixture(stage_tamper)

        # A FIFO replacing a staged regular file is rejected without blocking.
        stage_fifo = fixture(base / "stage-fifo", "7" * 32)
        try:
            staged = (
                stage_fifo["staging_parent"] / (".sd-restore-" + "7" * 32)
                / "opt" / "app" / "settings.yml"
            )
            staged.unlink()
            os.mkfifo(staged, 0o600)
            error = expect_inspection_failure(
                stage_fifo["state"], "7" * 32, stage_fifo["archive_fd"],
                roots(), stage_fifo["plan"],
            )
            assert "staging" in error or "regular" in error or "metadata" in error
        finally:
            close_fixture(stage_fifo)

        # Replacing the journaled snapshot root with a different directory inode fails closed.
        root_swap = fixture(base / "root-swap", "4" * 32)
        try:
            parent = root_swap["snapshot_parent"]
            original = parent / (".sd-restore-before-" + "4" * 32)
            retained = parent / "snapshot-retained"
            original.rename(retained)
            original.mkdir(mode=0o700)
            os.chmod(original, 0o700)
            error = expect_inspection_failure(
                root_swap["state"], "4" * 32, root_swap["archive_fd"],
                roots(), root_swap["plan"],
            )
            assert "journaled identity" in error or "replaced" in error
            assert (retained / "manifest.json").is_file()
        finally:
            close_fixture(root_swap)

        # Replacing the parent path with a symlink is rejected even though it
        # resolves to the same original inode.
        parent_alias = fixture(base / "parent-alias", "5" * 32)
        try:
            original_parent = parent_alias["snapshot_parent"]
            moved_parent = original_parent.with_name("snapshot-parent-original")
            original_parent.rename(moved_parent)
            original_parent.symlink_to(moved_parent, target_is_directory=True)
            error = expect_inspection_failure(
                parent_alias["state"], "5" * 32, parent_alias["archive_fd"],
                roots(), parent_alias["plan"],
            )
            assert "cannot safely reopen" in error or "symlink" in error
            assert (moved_parent / (".sd-restore-before-" + "5" * 32) / "manifest.json").is_file()
        finally:
            close_fixture(parent_alias)

        # A prepare failure after verified snapshot but before stage has no
        # verified staging event; inspector reports incomplete evidence and
        # does not infer a stage from a deterministic basename.
        partial = base / "partial"
        fsroot = partial / "fsroot"
        app = fsroot / "opt" / "app"
        haproxy_parent = fsroot / "etc" / "haproxy"
        app.mkdir(parents=True)
        haproxy_parent.mkdir(parents=True)
        (app / "settings.yml").write_bytes(b"current-application-settings\n")
        (haproxy_parent / "haproxy.cfg").write_bytes(b"frontend current\n")
        archive = partial / "backup.tar.gz"
        make_archive(archive)
        state = partial / "state"
        snapshot_parent = partial / "snapshots"
        staging_parent = partial / "staging"
        for path in (state, snapshot_parent, staging_parent):
            path.mkdir(mode=0o700)
            os.chmod(path, 0o700)
        archive_fd = open_file(archive)
        snapshot_fd = open_dir(snapshot_parent)
        staging_fd = open_dir(staging_parent)
        plan = observe_restore_plan(archive_fd, roots(), str(fsroot), operation_id="6" * 32)
        try:
            with mock.patch.object(
                backup_restore_prepare,
                "stage_archive_fd",
                side_effect=OSError("injected stage failure"),
            ):
                try:
                    prepare_restore_operation(
                        archive_fd, roots(), plan, state, snapshot_fd, staging_fd,
                        str(snapshot_parent), str(staging_parent),
                    )
                except backup_restore_prepare.RestorePrepareError as exc:
                    assert "RECOVERY_REQUIRED" in str(exc)
                else:
                    raise AssertionError("injected stage failure unexpectedly prepared")
            partial_state = inspect_restore_operation(state, "6" * 32, archive_fd, roots(), plan)
            assert partial_state["phase"] == "RECOVERY_REQUIRED"
            assert partial_state["snapshot_verified"] is True
            assert partial_state["stage_verified"] is False
            assert partial_state["recoverable_evidence_verified"] is False
            assert partial_state["apply_ready"] is False
        finally:
            os.close(archive_fd)
            os.close(snapshot_fd)
            os.close(staging_fd)

    print("Read-only Restore recovery inspection tests passed.")


if __name__ == "__main__":
    main()
