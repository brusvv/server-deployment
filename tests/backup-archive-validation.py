#!/usr/bin/env python3
"""Unified regression suite for privileged backup archive validation."""
from __future__ import annotations

import io
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
VALIDATOR = ROOT / "lib" / "backup_archive.py"
ALLOWED = ("/opt/remnawave", "/opt/mtproxyl", "/opt/server-deployment/config")
sys.path.insert(0, str(ROOT / "lib"))
from backup_archive import ArchiveValidationError, validate_archive


def make_archive(path: pathlib.Path, entries: list[tuple[str, bytes, str]]) -> None:
    with tarfile.open(path, "w:gz") as archive:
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

        malicious = [
            ("../etc/cron.d/pwned", b"x", "file"),
            ("/etc/cron.d/pwned", b"x", "file"),
            ("etc/cron.d/pwned", b"x", "file"),
            ("opt/remnawave/link", b"../../etc", "symlink"),
            ("opt/remnawave/hardlink", b"opt/remnawave/docker-compose.yml", "hardlink"),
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
        assert "Недопустимый абсолютный или пустой путь" in denied_ru.stderr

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

        archive_link = folder / "archive-link.tar.gz"
        archive_link.symlink_to(valid)
        check_cli(archive_link, False)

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
