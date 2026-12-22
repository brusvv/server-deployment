#!/usr/bin/env python3
"""Verify the documented --check contract: read-only preflight only."""
from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
STAGES = (
    ("00-preflight.sh", "preflight"),
    ("07-backup.sh", "backup"),
    ("01-system.sh", "system"),
    ("02-remnawave.sh", "remnawave"),
    ("11-remnawave-api.sh", "api"),
    ("03-network-adapter.sh", "adapter"),
    ("15-proxy-stack.sh", "proxy-stack"),
    ("06-validation.sh", "validate"),
    ("08-warp-masque.sh", "warp-masque"),
)


def make_fixture(directory: pathlib.Path) -> pathlib.Path:
    for name in ("lib", "config", "modules"):
        (directory / name).mkdir()
    common = r'''#!/usr/bin/env bash
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
err() { printf 'ERROR: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
sd_msg() { if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
init_logging() { mkdir -p "$SD_LOG_DIR"; _log_file="$SD_LOG_DIR/install.log"; }
'''
    config = r'''#!/usr/bin/env bash
load_config() {
  STATE_DIR="$SD_ROOT/state"
  BACKUP_DIR="$SD_ROOT/backups"
  SD_PORT_PLAN_FILE="$SD_ROOT/state/ports.json"
}
'''
    (directory / "lib" / "common.sh").write_text(common, encoding="utf-8")
    (directory / "lib" / "config.sh").write_text(config, encoding="utf-8")
    for filename, stage in STAGES:
        source = (
            "#!/usr/bin/env bash\n"
            "set -Eeuo pipefail\n"
            f"printf '%s|%s\\n' '{stage}' \"$SD_MODE\" >> \"$STAGE_LOG\"\n"
            f"[[ \"$SD_MODE\" == check ]] || exit 90\n"
            f"[[ \"$CHECK_FAIL_STAGE\" != '{stage}' ]] || exit 42\n"
            "exit 0\n"
        )
        path = directory / "modules" / filename
        path.write_text(source, encoding="utf-8")
        path.chmod(0o700)
    runner = directory / "install.sh"
    runner.write_bytes((ROOT / "install.sh").read_bytes())
    return runner


def run_case(*, fail_stage: str = "") -> tuple[subprocess.CompletedProcess[str], list[str], pathlib.Path]:
    with tempfile.TemporaryDirectory(prefix="installer-check-only-") as temp:
        fixture = pathlib.Path(temp)
        runner = make_fixture(fixture)
        log = fixture / "stages.log"
        env = os.environ.copy()
        env.update(
            SD_LOG_DIR=str(fixture / "logs"),
            STAGE_LOG=str(log),
            CHECK_FAIL_STAGE=fail_stage,
            SD_LANGUAGE="en",
        )
        result = subprocess.run(
            ["bash", str(runner), "--check"],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        stages = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        snapshot = fixture / "snapshot.json"
        snapshot.write_text(
            f'{{"state": {str((fixture / "state").exists()).lower()}, '
            f'"backups": {str((fixture / "backups").exists()).lower()}, '
            f'"log": {str((fixture / "logs").exists()).lower()}}}',
            encoding="utf-8",
        )
        return result, stages, snapshot


def main() -> None:
    result, stages, snapshot = run_case()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Preflight checks" in result.stdout, result.stdout
    assert stages == ["preflight|check"], stages
    assert '"state": false' in snapshot.read_text(encoding="utf-8")
    assert '"backups": false' in snapshot.read_text(encoding="utf-8")

    failed, failed_stages, _ = run_case(fail_stage="preflight")
    assert failed.returncode == 42, failed.stdout + failed.stderr
    assert failed_stages == ["preflight|check"], failed_stages

    print("Direct install --check read-only preflight contract passed.")


if __name__ == "__main__":
    main()
