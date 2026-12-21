#!/usr/bin/env python3
"""Offline adversarial tests for the backup/restore helper source pin."""
from __future__ import annotations

import os
import pathlib
import stat
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHER = ROOT / "lib" / "backup-restore-source-pin.py"
MAX_FILE_BYTES = 1024 * 1024
OLD_URL = (
    'SCRIPT_REPO_URL="https://raw.githubusercontent.com/'
    'distillium/remnawave-backup-restore/main/backup-restore.sh"'
)
PINNED_COMMIT = "68cb909eb74da1c98f0a74578ea48724441a58b2"
PINNED_URL = (
    'SCRIPT_REPO_URL="https://raw.githubusercontent.com/'
    f'distillium/remnawave-backup-restore/{PINNED_COMMIT}/backup-restore.sh"'
)


def invoke(path: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PATCHER), str(path)],
        text=True,
        capture_output=True,
        check=False,
    )


def valid_source(count: int = 1) -> str:
    return "#!/usr/bin/env bash\nVERSION=\"4.5.2\"\n" + (OLD_URL + "\n") * count


def write_script(path: pathlib.Path, source: str) -> None:
    path.write_text(source, encoding="utf-8")
    path.chmod(0o644)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="backup-restore-source-pin-") as raw:
        root = pathlib.Path(raw)
        safe = root / "safe"
        safe.mkdir()
        safe.chmod(0o700)

        helper = safe / "backup-restore.sh"
        write_script(helper, valid_source())
        success = invoke(helper)
        assert success.returncode == 0, success.stderr
        pinned = helper.read_text(encoding="utf-8")
        assert OLD_URL not in pinned
        assert pinned.count(PINNED_URL) == 1
        assert stat.S_IMODE(helper.stat().st_mode) == 0o644

        unchanged = helper.read_bytes()
        repeat = invoke(helper)
        assert repeat.returncode == 1
        assert "found 0" in repeat.stderr
        assert helper.read_bytes() == unchanged

        drift = safe / "drift.sh"
        write_script(
            drift,
            valid_source().replace(
                "/main/backup-restore.sh", "/dev/backup-restore.sh"
            ),
        )
        drift_before = drift.read_bytes()
        drift_result = invoke(drift)
        assert drift_result.returncode == 1
        assert "found 0" in drift_result.stderr
        assert drift.read_bytes() == drift_before

        duplicate = safe / "duplicate.sh"
        write_script(duplicate, valid_source(count=2))
        duplicate_before = duplicate.read_bytes()
        duplicate_result = invoke(duplicate)
        assert duplicate_result.returncode == 1
        assert "found 2" in duplicate_result.stderr
        assert duplicate.read_bytes() == duplicate_before

        target = safe / "target.sh"
        write_script(target, valid_source())
        target_before = target.read_bytes()
        link = safe / "symlink.sh"
        link.symlink_to(target)
        symlink_result = invoke(link)
        assert symlink_result.returncode == 1
        assert target.read_bytes() == target_before
        link.unlink()

        hardlink = safe / "hardlink.sh"
        os.link(target, hardlink)
        hardlink_result = invoke(target)
        assert hardlink_result.returncode == 1
        assert "hard link" in hardlink_result.stderr
        assert target.read_bytes() == target_before
        hardlink.unlink()

        unsafe_dir = root / "unsafe"
        unsafe_dir.mkdir()
        unsafe_dir.chmod(0o777)
        unsafe_script = unsafe_dir / "helper.sh"
        write_script(unsafe_script, valid_source())
        unsafe_before = unsafe_script.read_bytes()
        unsafe_result = invoke(unsafe_script)
        assert unsafe_result.returncode == 1
        assert "parent must not be group/world writable" in unsafe_result.stderr
        assert unsafe_script.read_bytes() == unsafe_before
        unsafe_dir.chmod(0o700)

        alias = root / "safe-alias"
        alias.symlink_to(safe, target_is_directory=True)
        parent_link_result = invoke(alias / "target.sh")
        assert parent_link_result.returncode == 1
        assert target.read_bytes() == target_before
        alias.unlink()

        oversized = safe / "oversized.sh"
        write_script(
            oversized,
            valid_source() + ("x" * (MAX_FILE_BYTES + 1)),
        )
        oversized_size = oversized.stat().st_size
        oversized_result = invoke(oversized)
        assert oversized_result.returncode == 1
        assert "size limit" in oversized_result.stderr
        assert oversized.stat().st_size == oversized_size

    no_args = subprocess.run(
        [sys.executable, str(PATCHER)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert no_args.returncode == 2
    assert "Usage: backup-restore-source-pin.py" in no_args.stderr
    print("backup/restore helper immutable source pin regressions passed.")


if __name__ == "__main__":
    main()
