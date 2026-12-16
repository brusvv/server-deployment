#!/usr/bin/env python3
"""Disposable-filesystem tests for descriptor-relative Restore staging."""
from __future__ import annotations

import os
import stat
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys_path = str(ROOT / "lib")
import sys
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

import backup_restore
from backup_archive import inspect_archive_fd


def make_archive(path: Path, root: Path, payload: bytes = b"restore-payload\n") -> None:
    relative_root = str(root).lstrip("/")
    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo(relative_root + "/nested/")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        archive.addfile(directory)

        member = tarfile.TarInfo(relative_root + "/nested/settings.yml")
        member.mode = 0o644
        member.uid = 12345
        member.gid = 23456
        member.size = len(payload)
        import io
        archive.addfile(member, io.BytesIO(payload))


def open_ro(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


def open_dir(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


def expect_stage_failure(*args, **kwargs) -> str:
    try:
        backup_restore.stage_archive_fd(*args, **kwargs)
    except backup_restore.RestoreStageError as exc:
        return str(exc)
    raise AssertionError("unsafe Restore staging unexpectedly succeeded")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-stage-") as raw:
        base = Path(raw)
        destination_root = base / "targets" / "remnawave"
        destination_root.mkdir(parents=True)
        existing = destination_root / "settings.yml"
        existing.write_text("original-state\n", encoding="utf-8")

        state = base / "state"
        staging_parent = state / "restore-staging"
        staging_parent.mkdir(parents=True, mode=0o700)
        os.chmod(state, 0o700)
        os.chmod(staging_parent, 0o700)

        archive = base / "backup.tar.gz"
        make_archive(archive, destination_root)
        archive_fd = open_ro(archive)
        parent_fd = open_dir(staging_parent)
        try:
            manifest = inspect_archive_fd(archive_fd, [str(destination_root)])
            operation_id = "1" * 32
            result = backup_restore.stage_archive_fd(
                archive_fd,
                parent_fd,
                operation_id,
                [str(destination_root)],
                manifest["manifest_sha256"],
            )
            assert result["verified"] is True
            assert result["manifest_sha256"] == manifest["manifest_sha256"]
            assert result["files"] == 1
            assert result["total_bytes"] == len(b"restore-payload\n")
            stage_root = staging_parent / result["staging_name"]
            staged_file = stage_root / str(destination_root).lstrip("/") / "nested" / "settings.yml"
            assert staged_file.read_bytes() == b"restore-payload\n"
            assert stat.S_IMODE(staged_file.stat().st_mode) == 0o600
            assert stat.S_IMODE((staged_file.parent).stat().st_mode) == 0o700
            assert stat.S_IMODE(stage_root.stat().st_mode) == 0o700
            assert existing.read_text(encoding="utf-8") == "original-state\n", "staging changed a destination"

            # A caller cannot silently reuse or overwrite an existing operation stage.
            marker = stage_root / "operator-evidence.txt"
            marker.write_text("keep-me", encoding="utf-8")
            error = expect_stage_failure(
                archive_fd, parent_fd, operation_id, [str(destination_root)],
                manifest["manifest_sha256"],
            )
            assert "already exists" in error
            assert marker.read_text(encoding="utf-8") == "keep-me"

            # A stale plan digest refuses a different archive before creating a stage.
            changed_archive = base / "changed.tar.gz"
            make_archive(changed_archive, destination_root, payload=b"different-payload\n")
            changed_fd = open_ro(changed_archive)
            try:
                error = expect_stage_failure(
                    changed_fd, parent_fd, "2" * 32, [str(destination_root)],
                    manifest["manifest_sha256"],
                )
                assert "changed after Restore plan confirmation" in error
                assert not (staging_parent / (backup_restore.STAGE_PREFIX + "2" * 32)).exists()
            finally:
                os.close(changed_fd)

            # A short write is retried until the complete file has been persisted.
            short_archive = base / "short-write.tar.gz"
            make_archive(short_archive, destination_root, payload=b"partial-write-loop-" * 300)
            short_fd = open_ro(short_archive)
            try:
                short_manifest = inspect_archive_fd(short_fd, [str(destination_root)])
                real_write = os.write

                def short_write(fd: int, data: bytes) -> int:
                    return real_write(fd, data[:7])

                with mock.patch.object(backup_restore.os, "write", side_effect=short_write):
                    short_result = backup_restore.stage_archive_fd(
                        short_fd, parent_fd, "3" * 32, [str(destination_root)],
                        short_manifest["manifest_sha256"],
                    )
                short_stage = staging_parent / short_result["staging_name"]
                assert (
                    short_stage / str(destination_root).lstrip("/") / "nested" / "settings.yml"
                ).read_bytes() == b"partial-write-loop-" * 300
            finally:
                os.close(short_fd)

            # Injected write failure leaves the operation-owned partial stage for recovery.
            failed_archive = base / "write-failure.tar.gz"
            make_archive(failed_archive, destination_root, payload=b"failure-evidence-" * 100)
            failed_fd = open_ro(failed_archive)
            try:
                failed_manifest = inspect_archive_fd(failed_fd, [str(destination_root)])
                real_write = os.write
                write_calls = 0

                def fail_after_partial(fd: int, data: bytes) -> int:
                    nonlocal write_calls
                    write_calls += 1
                    if write_calls == 1:
                        return real_write(fd, data[:4])
                    raise OSError("injected disk write failure")

                with mock.patch.object(backup_restore.os, "write", side_effect=fail_after_partial):
                    error = expect_stage_failure(
                        failed_fd, parent_fd, "4" * 32, [str(destination_root)],
                        failed_manifest["manifest_sha256"],
                    )
                assert "private stage retained" in error or "cannot fully stage" in error
                partial_root = staging_parent / (backup_restore.STAGE_PREFIX + "4" * 32)
                partial_file = partial_root / str(destination_root).lstrip("/") / "nested" / "settings.yml"
                assert partial_file.exists()
                assert partial_file.stat().st_size == 4
                assert existing.read_text(encoding="utf-8") == "original-state\n"
            finally:
                os.close(failed_fd)

            # Fsync failure after stage creation must not trigger automatic deletion.
            fsync_archive = base / "fsync-failure.tar.gz"
            make_archive(fsync_archive, destination_root)
            fsync_fd = open_ro(fsync_archive)
            try:
                fsync_manifest = inspect_archive_fd(fsync_fd, [str(destination_root)])
                with mock.patch.object(backup_restore.os, "fsync", side_effect=OSError("injected fsync failure")):
                    error = expect_stage_failure(
                        fsync_fd, parent_fd, "5" * 32, [str(destination_root)],
                        fsync_manifest["manifest_sha256"],
                    )
                assert "private stage retained" in error
                assert (staging_parent / (backup_restore.STAGE_PREFIX + "5" * 32)).is_dir()
            finally:
                os.close(fsync_fd)
        finally:
            os.close(archive_fd)
            os.close(parent_fd)

    print("Restore descriptor-relative staging tests passed.")


if __name__ == "__main__":
    main()
