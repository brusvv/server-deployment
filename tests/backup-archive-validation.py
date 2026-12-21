#!/usr/bin/env python3
"""Unified regression suite for privileged backup archive validation."""
from __future__ import annotations

import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
VALIDATOR = ROOT / "lib" / "backup_archive.py"
ALLOWED = ("/opt/remnawave", "/opt/mtproxyl", "/opt/server-deployment/config")
sys.path.insert(0, str(ROOT / "lib"))
from backup_archive import ArchiveValidationError, inspect_archive_fd, validate_archive


def make_archive(path: pathlib.Path, entries: list[tuple[str, bytes, str]]) -> None:
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT) as archive:
        for name, payload, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = payload.decode()
                archive.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = payload.decode()
                archive.addfile(info)
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
                archive.addfile(info)
            elif kind == "char":
                info.type = tarfile.CHRTYPE
                info.devmajor = 1
                info.devminor = 3
                archive.addfile(info)
            elif kind == "unknown":
                info.type = b"X"
                archive.addfile(info)
            elif kind == "pax_sparse":
                info.pax_headers = {
                    "GNU.sparse.map": "0,1",
                    "GNU.sparse.size": str(len(payload)),
                    "GNU.sparse.realsize": str(len(payload)),
                }
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            else:
                if kind == "suid_file":
                    info.mode = 0o4755
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))


def check_cli(path: pathlib.Path, expected: bool, language: str | None = None) -> None:
    env = os.environ.copy()
    if language is not None:
        env["SD_LANGUAGE"] = language
    result = subprocess.run(
        [sys.executable, str(VALIDATOR), str(path), *ALLOWED],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=5,
    )
    assert (result.returncode == 0) is expected, (
        f"{path.name}: expected valid={expected}, got {result.returncode}\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}"
    )
    if expected and language == "ru":
        assert "Проверка архива прошла успешно" in result.stdout
    if expected and language == "en":
        assert "Archive validation passed" in result.stdout


def expect_rejected(archive: pathlib.Path, roots: list[str], filesystem_root: pathlib.Path | None = None) -> None:
    try:
        if filesystem_root is None:
            validate_archive(str(archive), roots)
        else:
            validate_archive(str(archive), roots, str(filesystem_root))
    except ArchiveValidationError:
        return
    raise AssertionError(f"Unsafe archive unexpectedly accepted: {archive.name}")



def test_resource_limits(folder: pathlib.Path) -> None:
    import backup_archive

    small = folder / "resource-small.tar.gz"
    make_archive(small, [("opt/remnawave/a", b"1234", "file")])
    with mock.patch.object(backup_archive, "MAX_ARCHIVE_BYTES", small.stat().st_size - 1):
        expect_rejected(small, ["/opt/remnawave"])
    with mock.patch.object(backup_archive, "MAX_SINGLE_FILE_BYTES", 3):
        expect_rejected(small, ["/opt/remnawave"])
    with mock.patch.object(backup_archive, "MAX_TOTAL_FILE_BYTES", 3):
        expect_rejected(small, ["/opt/remnawave"])

    multiple = folder / "resource-members.tar.gz"
    make_archive(multiple, [
        ("opt/remnawave/a", b"a", "file"),
        ("opt/remnawave/b", b"b", "file"),
    ])
    with mock.patch.object(backup_archive, "MAX_MEMBER_COUNT", 1):
        expect_rejected(multiple, ["/opt/remnawave"])

    long_path = folder / "resource-path.tar.gz"
    make_archive(long_path, [("opt/remnawave/long-name", b"x", "file")])
    with mock.patch.object(backup_archive, "MAX_MEMBER_PATH_BYTES", 8):
        expect_rejected(long_path, ["/opt/remnawave"])

    deep_path = folder / "resource-depth.tar.gz"
    deep_name = "opt/remnawave/" + "/".join(["nested"] * 12) + "/payload"
    make_archive(deep_path, [(deep_name, b"x", "file")])
    with mock.patch.object(backup_archive, "MAX_MEMBER_DEPTH", 8):
        expect_rejected(deep_path, ["/opt/remnawave"])
    with mock.patch.object(backup_archive, "MAX_TOTAL_PATH_COMPONENTS", 2):
        expect_rejected(small, ["/opt/remnawave"])


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="backup-archive-test-") as tmp:
        folder = pathlib.Path(tmp)

        valid = folder / "valid.tar.gz"
        make_archive(valid, [
            ("opt/remnawave/docker-compose.yml", b"services: {}", "file"),
            ("opt/remnawave/", b"", "dir"),
            ("opt/server-deployment/config/ports.env", b"PORT=443", "file"),
        ])
        # Tar directory entries may follow their descendants; order is not a safety boundary.
        check_cli(valid, True)
        check_cli(valid, True, language="en")
        check_cli(valid, True, language="ru")

        # Manifest is computed from the exact already-open archive object.
        archive_fd = os.open(valid, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.lseek(archive_fd, 7, os.SEEK_SET)
            manifest = inspect_archive_fd(archive_fd, list(ALLOWED))
            assert os.lseek(archive_fd, 0, os.SEEK_CUR) == 7, "descriptor inspection changed the caller's file offset"
            assert manifest["schema"] == 1
            assert manifest["archive"]["sha256"] == hashlib.sha256(valid.read_bytes()).hexdigest()
            unsigned_manifest = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
            canonical_manifest = json.dumps(unsigned_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            assert manifest["manifest_sha256"] == hashlib.sha256(canonical_manifest).hexdigest()
            files = {item["path"]: item for item in manifest["members"] if item["type"] == "file"}
            assert files["opt/remnawave/docker-compose.yml"]["content_sha256"] == hashlib.sha256(b"services: {}").hexdigest()
            assert files["opt/server-deployment/config/ports.env"]["size"] == len(b"PORT=443")

            # Replacing the pathname must not change which object the retained FD describes.
            replacement_archive = folder / "replacement.tar.gz"
            make_archive(replacement_archive, [("opt/remnawave/docker-compose.yml", b"replacement", "file")])
            os.replace(replacement_archive, valid)
            pinned_manifest = inspect_archive_fd(archive_fd, list(ALLOWED))
            assert pinned_manifest["archive"]["sha256"] == manifest["archive"]["sha256"]
            path_manifest = validate_archive(str(valid), list(ALLOWED))
            assert path_manifest["archive"]["sha256"] != manifest["archive"]["sha256"]
        finally:
            os.close(archive_fd)

        # Truncation inside the gzip stream must be detected while hashing member payloads.
        truncated = folder / "truncated.tar.gz"
        truncated.write_bytes(valid.read_bytes()[:-8])
        check_cli(truncated, False)

        malicious = [
            ("../etc/cron.d/pwned", b"x", "file"),
            ("/etc/cron.d/pwned", b"x", "file"),
            ("etc/cron.d/pwned", b"x", "file"),
            ("opt/remnawave//double-separator", b"x", "file"),
            ("opt/remnawave/./dot-component", b"x", "file"),
            ("opt/remnawave/a/../parent-component", b"x", "file"),
            ("opt/remnawave/back\\slash", b"x", "file"),
            ("opt/remnawave/link", b"../../etc", "symlink"),
            ("opt/remnawave/hardlink", b"opt/remnawave/docker-compose.yml", "hardlink"),
            ("opt/remnawave/fifo", b"", "fifo"),
            ("opt/remnawave/device", b"", "char"),
            ("opt/remnawave/unknown", b"", "unknown"),
            ("opt/remnawave/sparse", b"x", "pax_sparse"),
        ]
        for index, entry in enumerate(malicious):
            archive = folder / f"bad-{index}.tar.gz"
            make_archive(archive, [entry])
            check_cli(archive, False)
        bad_path = folder / "bad-0.tar.gz"
        denied_ru = subprocess.run(
            [sys.executable, str(VALIDATOR), str(bad_path), *ALLOWED],
            capture_output=True, text=True, check=False,
            env=dict(os.environ, SD_LANGUAGE="ru"),
        )
        assert denied_ru.returncode == 1
        assert denied_ru.stderr.startswith("ОШИБКА: ")
        assert "Недопустимый путь в архиве" in denied_ru.stderr

        usage_ru = subprocess.run(
            [sys.executable, str(VALIDATOR)],
            capture_output=True, text=True, check=False,
            env=dict(os.environ, SD_LANGUAGE="ru"),
        )
        assert usage_ru.returncode == 2
        assert usage_ru.stderr.startswith("Использование: ")

        duplicate = folder / "duplicate.tar.gz"
        make_archive(duplicate, [
            ("opt/remnawave/file", b"first", "file"),
            ("opt/remnawave/file", b"second", "file"),
        ])
        check_cli(duplicate, False)

        empty = folder / "empty.tar.gz"
        make_archive(empty, [])
        check_cli(empty, False)

        # Malformed gzip/tar input must fail closed instead of escaping the CLI.
        malformed = folder / "malformed.tar.gz"
        malformed.write_bytes(b"not a gzip archive")
        check_cli(malformed, False)

        # Invalid policy must be rejected before the archive path is opened.
        with mock.patch("backup_archive.os.open", side_effect=AssertionError("archive opened")):
            try:
                validate_archive(str(valid), [])
            except ArchiveValidationError:
                pass
            else:
                raise AssertionError("Missing allowed roots were unexpectedly accepted")

        archive_link = folder / "archive-link.tar.gz"
        archive_link.symlink_to(valid)
        check_cli(archive_link, False)

        # Opening a special archive path must fail promptly rather than block on a FIFO.
        archive_fifo = folder / "archive-fifo.tar.gz"
        os.mkfifo(archive_fifo)
        check_cli(archive_fifo, False)

        suid = folder / "suid.tar.gz"
        make_archive(suid, [("opt/remnawave/unsafe-binary", b"payload", "suid_file")])
        check_cli(suid, False)

        writes_through_link = folder / "writes-through-link.tar.gz"
        make_archive(writes_through_link, [
            ("opt/remnawave/link", b".", "symlink"),
            ("opt/remnawave/link/payload", b"payload", "file"),
        ])
        expect_rejected(writes_through_link, ["/opt/remnawave"])

        # Existing destination file symlinks must not be followed during privileged extraction.
        filesystem_root = folder / "filesystem"
        destination = filesystem_root / "opt" / "remnawave"
        destination.mkdir(parents=True)
        outside = folder / "outside"
        outside.write_text("must not be followed", encoding="utf-8")
        (destination / "config.yml").symlink_to(outside)
        destination_link_archive = folder / "destination-link.tar.gz"
        make_archive(destination_link_archive, [("opt/remnawave/config.yml", b"replacement", "file")])
        expect_rejected(destination_link_archive, ["/opt/remnawave"], filesystem_root)


        # Symlinks are rejected even when their lexical target appears in an allowed root.
        for index, target in enumerate((".", "missing-target", "nested/../target")):
            archive = folder / f"symlink-{index}.tar.gz"
            make_archive(archive, [("opt/remnawave/link", target.encode(), "symlink")])
            expect_rejected(archive, ["/opt/remnawave"])

        test_resource_limits(folder)

        # Keep Restore staging regressions in the already-registered fast archive suite.
        staging_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-staging.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert staging_result.returncode == 0, (
            "Restore staging suite failed\\n"
            f"stdout: {staging_result.stdout}\\nstderr: {staging_result.stderr}"
        )

        plan_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-plan.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert plan_result.returncode == 0, (
            "Restore plan suite failed\\n"
            f"stdout: {plan_result.stdout}\\nstderr: {plan_result.stderr}"
        )

        snapshot_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-snapshot.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert snapshot_result.returncode == 0, (
            "Restore snapshot suite failed\\n"
            f"stdout: {snapshot_result.stdout}\\nstderr: {snapshot_result.stderr}"
        )

        prepare_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-prepare.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert prepare_result.returncode == 0, (
            "Journaled Restore preparation suite failed\\n"
            f"stdout: {prepare_result.stdout}\\nstderr: {prepare_result.stderr}"
        )

        recovery_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-recovery.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert recovery_result.returncode == 0, (
            "Read-only Restore recovery inspection suite failed\\n"
            f"stdout: {recovery_result.stdout}\\nstderr: {recovery_result.stderr}"
        )

        publication_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-publication.py")],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert publication_result.returncode == 0, (
            "Descriptor-relative Restore publication suite failed\\n"
            f"stdout: {publication_result.stdout}\\nstderr: {publication_result.stderr}"
        )

        executor_result = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "backup-restore-executor.py")],
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
        assert executor_result.returncode == 0, (
            "Journal-driven Restore Apply/Recovery/Rollback suite failed\\n"
            f"stdout: {executor_result.stdout}\\nstderr: {executor_result.stderr}"
        )

        print(executor_result.stdout, end="")

        # A regular archive member cannot be an ancestor of another member.
        collision = folder / "file-directory-collision.tar.gz"
        make_archive(collision, [
            ("opt/remnawave/node", b"file", "file"),
            ("opt/remnawave/node/child", b"payload", "file"),
        ])
        expect_rejected(collision, ["/opt/remnawave"])

        # The restore root itself must not be a symlink.
        root_link_target = folder / "real-restore-root"
        root_link_target.mkdir()
        root_link = folder / "restore-root-link"
        root_link.symlink_to(root_link_target, target_is_directory=True)
        root_link_archive = folder / "restore-root-link.tar.gz"
        make_archive(root_link_archive, [("opt/remnawave/file", b"x", "file")])
        expect_rejected(root_link_archive, ["/opt/remnawave"], root_link)

        # Existing nested symlink chains are rejected before extraction.
        chain_root = folder / "chain-filesystem"
        chain_target = folder / "chain-target"
        chain_root.mkdir()
        chain_target.mkdir()
        (chain_root / "first").symlink_to(chain_target, target_is_directory=True)
        chain_archive = folder / "nested-symlink-chain.tar.gz"
        make_archive(chain_archive, [("first/second/payload", b"x", "file")])
        expect_rejected(chain_archive, ["/first"], chain_root)

        # A symlink in a destination parent component must also be rejected.
        parent_root = folder / "parent-filesystem"
        parent = parent_root / "opt" / "remnawave"
        parent.mkdir(parents=True)
        real_parent = folder / "real-parent"
        real_parent.mkdir()
        (parent / "nested").symlink_to(real_parent, target_is_directory=True)
        parent_link_archive = folder / "destination-parent-link.tar.gz"
        make_archive(parent_link_archive, [("opt/remnawave/nested/config.yml", b"x", "file")])
        expect_rejected(parent_link_archive, ["/opt/remnawave"], parent_root)

    print("Unified backup archive validation tests passed.")


if __name__ == "__main__":
    main()
