#!/usr/bin/env python3
"""Disposable-filesystem tests for verified Restore current-state snapshots."""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import backup_restore_snapshot
from backup_restore_plan import observe_restore_plan


def make_archive(path: Path) -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        directory = tarfile.TarInfo("opt/app/")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        archive.addfile(directory)

        nested = tarfile.TarInfo("opt/app/nested/")
        nested.type = tarfile.DIRTYPE
        nested.mode = 0o755
        archive.addfile(nested)

        payload = b"new-settings-from-archive\n"
        member = tarfile.TarInfo("opt/app/nested/settings.yml")
        member.size = len(payload)
        member.mode = 0o644  # Permitted archive mode is still not the snapshot target mode.
        member.uid = 12345
        member.gid = 23456
        archive.addfile(member, io.BytesIO(payload))

        absent = tarfile.TarInfo("opt/app/nested/new.cfg")
        absent_payload = b"new-target-value\n"
        absent.size = len(absent_payload)
        archive.addfile(absent, io.BytesIO(absent_payload))

        # No explicit parent directory entry: the plan must record the
        # missing parent chain without creating it.
        missing_parent = tarfile.TarInfo("opt/app/not-created/child.conf")
        missing_payload = b"future-child\n"
        missing_parent.size = len(missing_payload)
        archive.addfile(missing_parent, io.BytesIO(missing_payload))

        haproxy_payload = b"frontend restored-test\n"
        haproxy = tarfile.TarInfo("etc/haproxy/haproxy.cfg")
        haproxy.size = len(haproxy_payload)
        archive.addfile(haproxy, io.BytesIO(haproxy_payload))


def open_file(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


def open_dir(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def root_specs() -> list[dict[str, str]]:
    return [
        {"path": "/opt/app", "kind": "directory"},
        {"path": "/etc/haproxy/haproxy.cfg", "kind": "file"},
    ]


def plan_for(archive_fd: int, fsroot: Path, operation_id: str) -> dict[str, object]:
    return observe_restore_plan(archive_fd, root_specs(), str(fsroot), operation_id=operation_id)


def snapshot_manifest(snapshot_root: Path) -> dict[str, object]:
    payload = (snapshot_root / "manifest.json").read_bytes()
    document = json.loads(payload)
    unsigned = {key: value for key, value in document.items() if key != "snapshot_sha256"}
    canonical = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    assert document["snapshot_sha256"] == hashlib.sha256(canonical).hexdigest()
    assert stat.S_IMODE((snapshot_root / "manifest.json").stat().st_mode) == 0o600
    return document


def snapshot_one(
    archive_fd: int,
    parent_fd: int,
    plan: dict[str, object],
) -> dict[str, object]:
    return backup_restore_snapshot.create_current_state_snapshot(
        archive_fd, root_specs(), plan, parent_fd
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-snapshot-") as raw:
        base = Path(raw)
        fsroot = base / "filesystem"
        nested = fsroot / "opt" / "app" / "nested"
        nested.mkdir(parents=True)
        haproxy_parent = fsroot / "etc" / "haproxy"
        haproxy_parent.mkdir(parents=True)
        settings = nested / "settings.yml"
        settings.write_bytes(b"before-settings\n")
        os.chmod(settings, 0o640)
        haproxy = haproxy_parent / "haproxy.cfg"
        haproxy.write_bytes(b"before-haproxy\n")
        os.chmod(haproxy, 0o644)

        state = base / "state"
        snapshot_parent = state / "restore-before"
        snapshot_parent.mkdir(parents=True, mode=0o700)
        os.chmod(state, 0o700)
        os.chmod(snapshot_parent, 0o700)

        archive = base / "target.tar.gz"
        make_archive(archive)
        archive_fd = open_file(archive)
        parent_fd = open_dir(snapshot_parent)
        try:
            plan = plan_for(archive_fd, fsroot, "1" * 32)
            result = snapshot_one(archive_fd, parent_fd, plan)
            assert result["verified"] is True
            assert result["retained"] is True
            assert result["operation_id"] == "1" * 32
            assert result["resource_count"] == len(plan["resources"])
            assert result["file_count"] == 2
            assert result["total_file_bytes"] == len(b"before-settings\n") + len(b"before-haproxy\n")

            snapshot_root = snapshot_parent / result["snapshot_name"]
            assert stat.S_IMODE(snapshot_root.stat().st_mode) == 0o700
            document = snapshot_manifest(snapshot_root)
            assert document["plan_sha256"] == plan["plan_sha256"]
            assert document["archive_sha256"] == plan["archive"]["sha256"]
            assert document["member_manifest_sha256"] == plan["manifest_sha256"]

            entries = {item["path"]: item for item in document["resources"]}
            settings_entry = entries["opt/app/nested/settings.yml"]
            haproxy_entry = entries["etc/haproxy/haproxy.cfg"]
            absent_entry = entries["opt/app/nested/new.cfg"]
            missing_parent_entry = entries["opt/app/not-created/child.conf"]

            settings_blob = snapshot_root / settings_entry["blob"]
            haproxy_blob = snapshot_root / haproxy_entry["blob"]
            assert settings_blob.read_bytes() == b"before-settings\n"
            assert haproxy_blob.read_bytes() == b"before-haproxy\n"
            assert stat.S_IMODE(settings_blob.stat().st_mode) == 0o600
            assert stat.S_IMODE(haproxy_blob.stat().st_mode) == 0o600
            assert settings_entry["content_sha256"] == hashlib.sha256(b"before-settings\n").hexdigest()
            assert haproxy_entry["content_sha256"] == hashlib.sha256(b"before-haproxy\n").hexdigest()
            assert settings_entry["metadata"]["mode"] == 0o640
            assert absent_entry["state"] == "absent" and absent_entry["blob"] is None
            assert missing_parent_entry["state"] == "absent-parent"
            assert not (fsroot / "opt" / "app" / "not-created").exists()
            assert settings.read_bytes() == b"before-settings\n"
            assert haproxy.read_bytes() == b"before-haproxy\n"

            # A second operation ID can create a second snapshot without touching
            # the first; the same operation ID must never overwrite its evidence.
            error = None
            try:
                snapshot_one(archive_fd, parent_fd, plan)
            except backup_restore_snapshot.RestoreSnapshotError as exc:
                error = str(exc)
            assert error and "already exists" in error
            assert settings_blob.read_bytes() == b"before-settings\n"

            # Stale destination content is refused before a new snapshot directory
            # is created.
            stale_plan = plan_for(archive_fd, fsroot, "2" * 32)
            settings.write_bytes(b"changed-after-preview\n")
            error = None
            try:
                snapshot_one(archive_fd, parent_fd, stale_plan)
            except backup_restore_snapshot.RestoreSnapshotError as exc:
                error = str(exc)
            assert error and "revalidation" in error
            assert not (snapshot_parent / (backup_restore_snapshot.SNAPSHOT_PREFIX + "2" * 32)).exists()
            settings.write_bytes(b"before-settings\n")
            os.chmod(settings, 0o640)

            # An injected partial write keeps its private operation directory
            # and partial blob. No automatic cleanup is permitted.
            partial_plan = plan_for(archive_fd, fsroot, "3" * 32)
            real_write = os.write
            write_calls = 0

            def partial_then_fail(fd: int, data: bytes) -> int:
                nonlocal write_calls
                write_calls += 1
                if write_calls == 1:
                    return real_write(fd, data[:5])
                raise OSError("injected snapshot write failure")

            error = None
            with mock.patch.object(backup_restore_snapshot.os, "write", side_effect=partial_then_fail):
                try:
                    snapshot_one(archive_fd, parent_fd, partial_plan)
                except backup_restore_snapshot.RestoreSnapshotError as exc:
                    error = str(exc)
            assert error and "evidence retained" in error
            partial_root = snapshot_parent / (backup_restore_snapshot.SNAPSHOT_PREFIX + "3" * 32)
            assert partial_root.is_dir()
            partial_blobs = list(partial_root.glob("resource-*.blob"))
            assert partial_blobs and partial_blobs[0].stat().st_size == 5
            assert not (partial_root / "manifest.json").exists()

            # An fsync failure after the operation directory is created leaves
            # the directory in place as evidence.
            fsync_plan = plan_for(archive_fd, fsroot, "4" * 32)
            error = None
            with mock.patch.object(
                backup_restore_snapshot.os, "fsync",
                side_effect=OSError("injected snapshot fsync failure"),
            ):
                try:
                    snapshot_one(archive_fd, parent_fd, fsync_plan)
                except backup_restore_snapshot.RestoreSnapshotError as exc:
                    error = str(exc)
            assert error and "evidence retained" in error
            assert (snapshot_parent / (backup_restore_snapshot.SNAPSHOT_PREFIX + "4" * 32)).is_dir()
        finally:
            os.close(archive_fd)
            os.close(parent_fd)

    print("Restore current-state snapshot tests passed.")


if __name__ == "__main__":
    main()
