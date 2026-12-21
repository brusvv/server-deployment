#!/usr/bin/env python3
"""Disposable-filesystem tests for journaled Restore preparation."""
from __future__ import annotations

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
from backup_operation_journal import (
    JournalError,
    acquire_operation_lock,
    inspect_restore_operations,
)
from backup_restore_plan import observe_restore_plan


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


def open_file(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


def open_dir(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def root_specs() -> list[dict[str, str]]:
    return [
        {"path": "/opt/app", "kind": "directory"},
        {"path": "/etc/haproxy/haproxy.cfg", "kind": "file"},
    ]


def fixture(base: Path, operation_id: str) -> tuple[Path, Path, Path, Path, int, int, int, dict[str, object]]:
    fsroot = base / "fsroot"
    app = fsroot / "opt" / "app"
    haproxy_parent = fsroot / "etc" / "haproxy"
    app.mkdir(parents=True)
    haproxy_parent.mkdir(parents=True)
    (app / "settings.yml").write_bytes(b"current-application-settings\n")
    (haproxy_parent / "haproxy.cfg").write_bytes(b"frontend current\n")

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
        archive_fd, root_specs(), str(fsroot), operation_id=operation_id
    )
    return fsroot, state, snapshot_parent, staging_parent, archive_fd, snapshot_fd, staging_fd, plan


def close_fixture(archive_fd: int, snapshot_fd: int, staging_fd: int) -> None:
    os.close(archive_fd)
    os.close(snapshot_fd)
    os.close(staging_fd)


def expect_prepare_failure(*args, **kwargs) -> str:
    try:
        backup_restore_prepare.prepare_restore_operation(*args, **kwargs)
    except backup_restore_prepare.RestorePrepareError as exc:
        return str(exc)
    raise AssertionError("Restore preparation unexpectedly succeeded")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-prepare-") as raw:
        base = Path(raw)

        # Happy path: journal start -> verified snapshot -> verified stage -> PREPARED.
        fsroot, state, snapshot_parent, staging_parent, archive_fd, snapshot_fd, staging_fd, plan = fixture(
            base / "happy", "1" * 32
        )
        try:
            result = backup_restore_prepare.prepare_restore_operation(
                archive_fd, root_specs(), plan, state, snapshot_fd, staging_fd,
                str(snapshot_parent), str(staging_parent)
            )
            assert result["prepared"] is True
            assert result["phase"] == "PREPARED"
            assert result["apply_ready"] is False
            states = inspect_restore_operations(state)
            state_item = states["1" * 32]
            assert state_item["phase"] == "PREPARED"
            assert state_item["snapshot_verified"] is True
            assert state_item["stage_verified"] is True
            assert state_item["snapshot_root_identity"]["mode"] == 0o700
            assert state_item["staging_root_identity"]["mode"] == 0o700
            snapshot_dir = snapshot_parent / (".sd-restore-before-" + "1" * 32)
            staging_dir = staging_parent / (".sd-restore-" + "1" * 32)
            assert state_item["snapshot_root_identity"]["device"] == snapshot_dir.stat().st_dev
            assert state_item["snapshot_root_identity"]["inode"] == snapshot_dir.stat().st_ino
            assert state_item["staging_root_identity"]["device"] == staging_dir.stat().st_dev
            assert state_item["staging_root_identity"]["inode"] == staging_dir.stat().st_ino
            events = [item["event"] for item in state_item["events"]]
            assert events == [
                "restore_started",
                "restore_snapshot",
                "restore_stage",
                "restore_phase",
            ]
            assert state_item["events"][-1]["phase"] == "PREPARED"
            started_event = state_item["events"][0]
            assert started_event["snapshot_parent_path"] == str(snapshot_parent)
            assert started_event["staging_parent_path"] == str(staging_parent)
            assert started_event["snapshot_parent_identity"]["device"] == snapshot_parent.stat().st_dev
            assert started_event["snapshot_parent_identity"]["inode"] == snapshot_parent.stat().st_ino
            assert started_event["staging_parent_identity"]["device"] == staging_parent.stat().st_dev
            assert started_event["staging_parent_identity"]["inode"] == staging_parent.stat().st_ino
            assert (snapshot_parent / (".sd-restore-before-" + "1" * 32) / "manifest.json").is_file()
            staged_file = (
                staging_parent / (".sd-restore-" + "1" * 32)
                / "opt" / "app" / "settings.yml"
            )
            assert staged_file.read_bytes() == b"restored-application-settings\n"

            # Lock is released on return.
            probe_fd = acquire_operation_lock(state)
            os.close(probe_fd)

            # Reusing an operation ID cannot append a second restore_started or overwrite artifacts.
            error = expect_prepare_failure(
                archive_fd, root_specs(), plan, state, snapshot_fd, staging_fd,
                str(snapshot_parent), str(staging_parent)
            )
            assert "already exists" in error or "duplicate" in error or "collides" in error or "journal" in error
        finally:
            close_fixture(archive_fd, snapshot_fd, staging_fd)

        # A stale plan is refused before a journal start record is written.
        stale_root = base / "stale"
        fsroot2, state2, snap2, stage2, afd2, sfd2, tfd2, plan2 = fixture(
            stale_root, "2" * 32
        )
        try:
            (fsroot2 / "opt" / "app" / "settings.yml").write_bytes(b"changed after preview\n")
            error = expect_prepare_failure(
                afd2, root_specs(), plan2, state2, sfd2, tfd2,
                str(snap2), str(stage2)
            )
            assert "stale" in error or "revalidation" in error
            assert inspect_restore_operations(state2) == {}
            assert not (snap2 / (".sd-restore-before-" + "2" * 32)).exists()
            assert not (stage2 / (".sd-restore-" + "2" * 32)).exists()
        finally:
            close_fixture(afd2, sfd2, tfd2)

        # Final destination revalidation is a separate transaction boundary:
        # a late target change must not leave the operation marked PREPARED.
        final_revalidation_root = base / "final-revalidation"
        _, state_final, snap_final, stage_final, afd_final, sfd_final, tfd_final, plan_final = fixture(
            final_revalidation_root, "d" * 32
        )
        real_revalidate = backup_restore_prepare.revalidate_restore_plan
        revalidation_calls = 0

        def fail_final_revalidation(*args, **kwargs):
            nonlocal revalidation_calls
            revalidation_calls += 1
            if revalidation_calls == 2:
                raise backup_restore_prepare.RestorePlanError("injected late target drift")
            return real_revalidate(*args, **kwargs)

        try:
            with mock.patch.object(
                backup_restore_prepare,
                "revalidate_restore_plan",
                side_effect=fail_final_revalidation,
            ):
                error = expect_prepare_failure(
                    afd_final, root_specs(), plan_final, state_final, sfd_final, tfd_final,
                    str(snap_final), str(stage_final)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state_final)["d" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["snapshot_verified"] is True
            assert state_item["stage_verified"] is True
            assert state_item["input_bundle"] is not None
            assert state_item["events"][-1]["phase"] == "RECOVERY_REQUIRED"
        finally:
            close_fixture(afd_final, sfd_final, tfd_final)

        # A symlink alias is not accepted as a parent path even when it
        # ultimately resolves to the same pinned directory descriptor.
        alias_root = base / "parent-alias"
        _, state_alias, snap_alias, stage_alias, afd_alias, sfd_alias, tfd_alias, plan_alias = fixture(
            alias_root, "6" * 32
        )
        alias_path = alias_root / "snapshot-parent-alias"
        alias_path.symlink_to(snap_alias, target_is_directory=True)
        try:
            error = expect_prepare_failure(
                afd_alias, root_specs(), plan_alias, state_alias, sfd_alias, tfd_alias,
                str(alias_path), str(stage_alias)
            )
            assert "safely open" in error or "canonical" in error
            assert inspect_restore_operations(state_alias) == {}
            assert not (snap_alias / (".sd-restore-before-" + "6" * 32)).exists()
            assert not (stage_alias / (".sd-restore-" + "6" * 32)).exists()
        finally:
            close_fixture(afd_alias, sfd_alias, tfd_alias)

        # If the staging parent path is replaced after staging, its pinned FD
        # still retains the artifact, but the coordinator must refuse PREPARED
        # and journal RECOVERY_REQUIRED with the original parent identity.
        swap_root = base / "parent-swap"
        _, state_swap, snap_swap, stage_swap, afd_swap, sfd_swap, tfd_swap, plan_swap = fixture(
            swap_root, "7" * 32
        )
        moved_stage_parent = stage_swap.with_name("staging-pinned-original")
        real_stage = backup_restore_prepare.stage_archive_fd

        def stage_then_replace_parent(*args, **kwargs):
            result = real_stage(*args, **kwargs)
            stage_swap.rename(moved_stage_parent)
            stage_swap.mkdir(mode=0o700)
            os.chmod(stage_swap, 0o700)
            return result

        try:
            with mock.patch.object(
                backup_restore_prepare,
                "stage_archive_fd",
                side_effect=stage_then_replace_parent,
            ):
                error = expect_prepare_failure(
                    afd_swap, root_specs(), plan_swap, state_swap, sfd_swap, tfd_swap,
                    str(snap_swap), str(stage_swap)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state_swap)["7" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["stage_verified"] is True
            assert state_item["staging_root_identity"]["inode"] == (
                moved_stage_parent / (".sd-restore-" + "7" * 32)
            ).stat().st_ino
            started_event = state_item["events"][0]
            assert started_event["staging_parent_path"] == str(stage_swap)
            assert started_event["staging_parent_identity"]["inode"] == moved_stage_parent.stat().st_ino
            retained_stage = moved_stage_parent / (".sd-restore-" + "7" * 32)
            assert retained_stage.is_dir()
            assert not (stage_swap / (".sd-restore-" + "7" * 32)).exists()
        finally:
            close_fixture(afd_swap, sfd_swap, tfd_swap)

        # Replacing the snapshot operation directory after the snapshot
        # primitive returns must be detected before restore_snapshot is journaled.
        snapshot_child_swap = base / "snapshot-child-swap"
        _, state_snap_swap, snap_parent_ss, stage_parent_ss, afd_ss, sfd_ss, tfd_ss, plan_ss = fixture(
            snapshot_child_swap, "8" * 32
        )
        snapshot_name_ss = ".sd-restore-before-" + "8" * 32
        retained_snapshot = snap_parent_ss / "snapshot-original"
        real_snapshot = backup_restore_prepare.create_current_state_snapshot

        def snapshot_then_replace_child(*args, **kwargs):
            result = real_snapshot(*args, **kwargs)
            (snap_parent_ss / snapshot_name_ss).rename(retained_snapshot)
            (snap_parent_ss / snapshot_name_ss).mkdir(mode=0o700)
            os.chmod(snap_parent_ss / snapshot_name_ss, 0o700)
            return result

        try:
            with mock.patch.object(
                backup_restore_prepare,
                "create_current_state_snapshot",
                side_effect=snapshot_then_replace_child,
            ):
                error = expect_prepare_failure(
                    afd_ss, root_specs(), plan_ss, state_snap_swap, sfd_ss, tfd_ss,
                    str(snap_parent_ss), str(stage_parent_ss)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state_snap_swap)["8" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["snapshot_verified"] is True
            assert state_item["snapshot_root_identity"]["inode"] == retained_snapshot.stat().st_ino
            assert (retained_snapshot / "manifest.json").is_file()
            assert (snap_parent_ss / snapshot_name_ss).is_dir()
            assert not (stage_parent_ss / (".sd-restore-" + "8" * 32)).exists()
        finally:
            close_fixture(afd_ss, sfd_ss, tfd_ss)

        # Replacing the staging operation directory after stage creation is
        # detected before restore_stage is journaled; the original stage remains.
        stage_child_swap = base / "stage-child-swap"
        _, state_stage_swap, snap_parent_cs, stage_parent_cs, afd_cs, sfd_cs, tfd_cs, plan_cs = fixture(
            stage_child_swap, "9" * 32
        )
        stage_name_cs = ".sd-restore-" + "9" * 32
        retained_stage_child = stage_parent_cs / "stage-original"
        real_stage_child = backup_restore_prepare.stage_archive_fd

        def stage_then_replace_child(*args, **kwargs):
            result = real_stage_child(*args, **kwargs)
            (stage_parent_cs / stage_name_cs).rename(retained_stage_child)
            (stage_parent_cs / stage_name_cs).mkdir(mode=0o700)
            os.chmod(stage_parent_cs / stage_name_cs, 0o700)
            return result

        try:
            with mock.patch.object(
                backup_restore_prepare,
                "stage_archive_fd",
                side_effect=stage_then_replace_child,
            ):
                error = expect_prepare_failure(
                    afd_cs, root_specs(), plan_cs, state_stage_swap, sfd_cs, tfd_cs,
                    str(snap_parent_cs), str(stage_parent_cs)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state_stage_swap)["9" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["snapshot_verified"] is True
            assert state_item["stage_verified"] is True
            assert state_item["staging_root_identity"]["inode"] == retained_stage_child.stat().st_ino
            assert (retained_stage_child / "opt" / "app" / "settings.yml").is_file()
            assert (stage_parent_cs / stage_name_cs).is_dir()
        finally:
            close_fixture(afd_cs, sfd_cs, tfd_cs)

        # Snapshot failure is durably marked RECOVERY_REQUIRED before any stage.
        snap_fail = base / "snapshot-failure"
        _, state3, snap3, stage3, afd3, sfd3, tfd3, plan3 = fixture(
            snap_fail, "3" * 32
        )
        try:
            with mock.patch.object(
                backup_restore_prepare,
                "create_current_state_snapshot",
                side_effect=OSError("injected snapshot failure"),
            ):
                error = expect_prepare_failure(
                    afd3, root_specs(), plan3, state3, sfd3, tfd3,
                    str(snap3), str(stage3)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state3)["3" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["snapshot_verified"] is False
            assert not (snap3 / (".sd-restore-before-" + "3" * 32)).exists()
            assert not (stage3 / (".sd-restore-" + "3" * 32)).exists()
        finally:
            close_fixture(afd3, sfd3, tfd3)

        # Stage failure occurs only after the snapshot is journaled and preserves it.
        stage_fail = base / "stage-failure"
        _, state4, snap4, stage4, afd4, sfd4, tfd4, plan4 = fixture(
            stage_fail, "4" * 32
        )
        try:
            with mock.patch.object(
                backup_restore_prepare,
                "stage_archive_fd",
                side_effect=OSError("injected staging failure"),
            ):
                error = expect_prepare_failure(
                    afd4, root_specs(), plan4, state4, sfd4, tfd4,
                    str(snap4), str(stage4)
                )
            assert "RECOVERY_REQUIRED" in error
            state_item = inspect_restore_operations(state4)["4" * 32]
            assert state_item["phase"] == "RECOVERY_REQUIRED"
            assert state_item["snapshot_verified"] is True
            events = [item["event"] for item in state_item["events"]]
            assert events == ["restore_started", "restore_snapshot", "restore_phase"]
            assert (snap4 / (".sd-restore-before-" + "4" * 32) / "manifest.json").is_file()
            assert not (stage4 / (".sd-restore-" + "4" * 32)).exists()
        finally:
            close_fixture(afd4, sfd4, tfd4)

        # The shared Backup/Restore operation lock excludes concurrent preparation.
        locked = base / "locked"
        _, state5, snap5, stage5, afd5, sfd5, tfd5, plan5 = fixture(
            locked, "5" * 32
        )
        lock_fd = acquire_operation_lock(state5)
        try:
            error = expect_prepare_failure(
                afd5, root_specs(), plan5, state5, sfd5, tfd5,
                str(snap5), str(stage5)
            )
            assert "operation lock" in error
            assert inspect_restore_operations(state5) == {}
            assert not (snap5 / (".sd-restore-before-" + "5" * 32)).exists()
            assert not (stage5 / (".sd-restore-" + "5" * 32)).exists()
        finally:
            os.close(lock_fd)
            close_fixture(afd5, sfd5, tfd5)

    print("Journaled Restore preparation tests passed.")


if __name__ == "__main__":
    main()
