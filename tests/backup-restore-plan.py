#!/usr/bin/env python3
"""Disposable-filesystem tests for Restore Observe/Plan/Revalidate."""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from backup_restore_plan import RestorePlanError, observe_restore_plan, revalidate_restore_plan


def make_archive(path: Path, payload: bytes = b"restored-settings\n", *, include_missing: bool = False) -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        directory = tarfile.TarInfo("opt/app/")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)

        nested = tarfile.TarInfo("opt/app/nested/")
        nested.type = tarfile.DIRTYPE
        archive.addfile(nested)

        member = tarfile.TarInfo("opt/app/nested/settings.yml")
        member.size = len(payload)
        member.mode = 0o744  # Ordinary archive mode is evidence only.
        member.uid = 12345
        member.gid = 23456
        archive.addfile(member, io.BytesIO(payload))

        proxy = tarfile.TarInfo("etc/haproxy/haproxy.cfg")
        proxy.size = len(b"frontend test\n")
        archive.addfile(proxy, io.BytesIO(b"frontend test\n"))

        if include_missing:
            new_file = tarfile.TarInfo("opt/app/nested/new-file.conf")
            new_file.size = len(b"new-value\n")
            archive.addfile(new_file, io.BytesIO(b"new-value\n"))


def open_archive(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)


def roots() -> list[dict[str, str]]:
    return [
        {"path": "/opt/app", "kind": "directory"},
        {"path": "/etc/haproxy/haproxy.cfg", "kind": "file"},
    ]


def expect_plan_failure(archive_fd: int, allowed: list[dict[str, str]], root: Path) -> str:
    try:
        observe_restore_plan(archive_fd, allowed, str(root), operation_id="a" * 32)
    except RestorePlanError as exc:
        return str(exc)
    raise AssertionError("unsafe Restore plan unexpectedly succeeded")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="sd-restore-plan-") as raw:
        base = Path(raw)
        fsroot = base / "fsroot"
        app = fsroot / "opt" / "app"
        nested = app / "nested"
        haproxy_parent = fsroot / "etc" / "haproxy"
        nested.mkdir(parents=True)
        haproxy_parent.mkdir(parents=True)
        settings = nested / "settings.yml"
        settings.write_bytes(b"current-settings\n")
        os.chmod(settings, 0o640)
        haproxy = haproxy_parent / "haproxy.cfg"
        haproxy.write_bytes(b"current-haproxy\n")
        os.chmod(haproxy, 0o644)

        archive = base / "backup.tar.gz"
        make_archive(archive)
        archive_fd = open_archive(archive)
        try:
            plan = observe_restore_plan(archive_fd, roots(), str(fsroot), operation_id="1" * 32)
            assert plan["schema"] == 1
            assert plan["operation_id"] == "1" * 32
            assert plan["apply_ready"] is False
            assert "destination-publication-apply-and-recovery-not-implemented" in plan["blockers"]
            assert len(plan["manifest_sha256"]) == 64
            assert len(plan["plan_sha256"]) == 64

            by_path = {item["path"]: item for item in plan["resources"]}
            settings_resource = by_path["opt/app/nested/settings.yml"]
            haproxy_resource = by_path["etc/haproxy/haproxy.cfg"]
            assert settings_resource["root"] == "/opt/app"
            assert settings_resource["root_kind"] == "directory"
            assert settings_resource["before"]["state"] == "present"
            assert settings_resource["before"]["content_sha256"] == hashlib.sha256(
                b"current-settings\n"
            ).hexdigest()
            assert settings_resource["before"]["metadata"]["mode"] == 0o640
            assert settings_resource["before"]["metadata_policy"] == "preserve-existing-owner-group-mode"
            assert haproxy_resource["root"] == "/etc/haproxy/haproxy.cfg"
            assert haproxy_resource["root_kind"] == "file"
            assert haproxy_resource["before"]["content_sha256"] == hashlib.sha256(
                b"current-haproxy\n"
            ).hexdigest()

            result = revalidate_restore_plan(archive_fd, roots(), plan, str(fsroot))
            assert result["revalidated"] is True
            assert result["plan_sha256"] == plan["plan_sha256"]
            assert result["apply_ready"] is False

            # Content and metadata drift invalidate the exact approved plan.
            settings.write_bytes(b"changed-settings\n")
            try:
                revalidate_restore_plan(archive_fd, roots(), plan, str(fsroot))
            except RestorePlanError as exc:
                assert "stale" in str(exc)
            else:
                raise AssertionError("changed destination content did not invalidate the plan")
            settings.write_bytes(b"current-settings\n")
            os.chmod(settings, 0o600)
            try:
                revalidate_restore_plan(archive_fd, roots(), plan, str(fsroot))
            except RestorePlanError as exc:
                assert "stale" in str(exc)
            else:
                raise AssertionError("changed destination mode did not invalidate the plan")

            # Mutating the plan object itself cannot bypass digest binding.
            tampered = dict(plan)
            tampered["resources"] = list(plan["resources"])
            tampered["resources"][0] = dict(tampered["resources"][0])
            tampered["resources"][0]["path"] = "opt/app/foreign"
            try:
                revalidate_restore_plan(archive_fd, roots(), tampered, str(fsroot))
            except RestorePlanError as exc:
                assert "digest is invalid" in str(exc)
            else:
                raise AssertionError("tampered plan was accepted")
        finally:
            os.close(archive_fd)

        # A newly absent file is recorded, but never marked apply-ready without
        # an explicit owner/group/mode creation policy.
        archive_missing = base / "backup-with-new-file.tar.gz"
        make_archive(archive_missing, include_missing=True)
        archive_missing_fd = open_archive(archive_missing)
        try:
            plan_missing = observe_restore_plan(
                archive_missing_fd, roots(), str(fsroot), operation_id="2" * 32
            )
            new_resource = next(
                item for item in plan_missing["resources"]
                if item["path"] == "opt/app/nested/new-file.conf"
            )
            assert new_resource["before"]["state"] == "absent"
            assert plan_missing["apply_ready"] is False
            assert "new-target-requires-reviewed-owner-group-mode-policy" in plan_missing["blockers"]
            assert revalidate_restore_plan(archive_missing_fd, roots(), plan_missing, str(fsroot))[
                "revalidated"
            ] is True
        finally:
            os.close(archive_missing_fd)

        # A root pathname replaced by a symlink is rejected during fresh Observe.
        moved = app.with_name("app-original")
        app.rename(moved)
        outside = base / "outside-app"
        outside.mkdir()
        (outside / "nested").mkdir()
        (outside / "nested" / "settings.yml").write_bytes(b"current-settings\n")
        app.symlink_to(outside, target_is_directory=True)
        archive_fd = open_archive(archive)
        try:
            error = expect_plan_failure(archive_fd, roots(), fsroot)
            assert "cannot safely open destination directory" in error or "symlink" in error
        finally:
            os.close(archive_fd)

        # A destination hard link is rejected even when its bytes are ordinary.
        app.unlink()
        moved.rename(app)
        alias = nested / "alias.yml"
        os.link(settings, alias)
        archive_fd = open_archive(archive)
        try:
            error = expect_plan_failure(archive_fd, roots(), fsroot)
            assert "single-link" in error
        finally:
            os.close(archive_fd)

        alias.unlink()

        # Replacing a directory with a different inode at the same pathname
        # invalidates the plan even when the new tree has identical contents.
        archive_fd = open_archive(archive)
        try:
            root_plan = observe_restore_plan(
                archive_fd, roots(), str(fsroot), operation_id="3" * 32
            )
            saved_app = app.with_name("app-saved")
            app.rename(saved_app)
            app.mkdir()
            replacement_nested = app / "nested"
            replacement_nested.mkdir()
            replacement_settings = replacement_nested / "settings.yml"
            replacement_settings.write_bytes(b"current-settings\\n")
            os.chmod(replacement_settings, 0o600)
            try:
                revalidate_restore_plan(archive_fd, roots(), root_plan, str(fsroot))
            except RestorePlanError as exc:
                assert "stale" in str(exc)
            else:
                raise AssertionError("replacement directory inode did not invalidate the plan")
            finally:
                replacement_settings.unlink()
                replacement_nested.rmdir()
                app.rmdir()
                saved_app.rename(app)
        finally:
            os.close(archive_fd)

        # A file configured as a root cannot be treated as a parent directory.
        bad_archive = base / "file-root-child.tar.gz"
        with tarfile.open(bad_archive, "w:gz") as archive_writer:
            info = tarfile.TarInfo("etc/haproxy/missing.cfg/child")
            payload = b"x"
            info.size = len(payload)
            archive_writer.addfile(info, io.BytesIO(payload))
        bad_fd = open_archive(bad_archive)
        try:
            error = expect_plan_failure(
                bad_fd,
                [{"path": "/etc/haproxy/missing.cfg", "kind": "file"}],
                fsroot,
            )
            assert "nested below a configured file root" in error
        finally:
            os.close(bad_fd)

        # In-place mutation of the already-open archive object invalidates the plan.
        mutable_archive = base / "mutable-archive.tar.gz"
        mutable_archive.write_bytes(archive.read_bytes())
        mutable_fd = os.open(mutable_archive, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            mutable_plan = observe_restore_plan(
                mutable_fd, roots(), str(fsroot), operation_id="4" * 32
            )
            assert os.pwrite(mutable_fd, b"X", 0) == 1
            try:
                revalidate_restore_plan(mutable_fd, roots(), mutable_plan, str(fsroot))
            except RestorePlanError as exc:
                assert "archive validation failed" in str(exc) or "stale" in str(exc)
            else:
                raise AssertionError("archive mutation did not invalidate the plan")
        finally:
            os.close(mutable_fd)

    print("Restore Observe/Plan/Revalidate tests passed.")


if __name__ == "__main__":
    main()
