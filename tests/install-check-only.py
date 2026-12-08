#!/usr/bin/env python3
"""Ensure --check traverses the complete install path without invoking mutating stages."""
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
    ("04-mtproxyl.sh", "mtproxyl"),
    ("05-haproxy.sh", "haproxy"),
    ("06-validation.sh", "validate"),
    ("12-routing-protection.sh", "routing-protection"),
    ("08-warp-masque.sh", "warp-masque"),
)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="installer-check-only-") as directory:
        fixture = pathlib.Path(directory)
        for name in ("lib", "config", "modules"):
            (fixture / name).mkdir()
        (fixture / "config" / "ports.env").write_text(
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "services.env").write_text(
            f'STATE_DIR="{fixture / "state"}"\nBACKUP_DIR="{fixture / "backups"}"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "domains.env").write_text(
            'WEB_DOMAIN="web.example.test"\n',
            encoding="utf-8",
        )
        for filename, stage in STAGES:
            (fixture / "modules" / filename).write_text(
                f'#!/usr/bin/env bash\n'
                f'set -Eeuo pipefail\n'
                f'printf \'%s|%s\\n\' \'{stage}\' "$SD_MODE" >> "$CHECK_LOG"\n'
                f'[[ "$SD_MODE" == "check" ]] || exit 90\n'
                f'[[ "${{CHECK_FAIL_STAGE:-}}" != "{stage}" ]] || exit 42\n',
                encoding="utf-8",
            )
        (fixture / "install.sh").write_bytes((ROOT / "install.sh").read_bytes())
        (fixture / "lib" / "common.sh").write_bytes((ROOT / "lib" / "common.sh").read_bytes())
        (fixture / "lib" / "config.sh").write_bytes((ROOT / "lib" / "config.sh").read_bytes())

        log = fixture / "stages.log"
        env = os.environ.copy()
        env.update(
            SD_ROOT=str(fixture),
            CHECK_LOG=str(log),
            SD_MODE="check",
            SD_DRY_RUN="0",
        )
        command = ["bash", str(fixture / "install.sh"), "--check"]
        if os.geteuid() != 0:
            command = [
                "sudo", "-n", "env",
                f"SD_ROOT={fixture}", f"CHECK_LOG={log}",
                "SD_MODE=check", "SD_DRY_RUN=0",
                f"CHECK_FAIL_STAGE={env.get('CHECK_FAIL_STAGE', '')}",
                *command,
            ]
        result = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
        rendered = result.stdout + result.stderr
        assert result.returncode == 0, rendered
        assert "CHECK-ONLY: inspecting the complete installation path" in rendered, rendered
        actual = log.read_text(encoding="utf-8").splitlines()
        expected = [f"{stage}|check" for _, stage in STAGES]
        assert actual == expected, (actual, expected, rendered)
        assert not (fixture / "state").exists(), "check-only created state directory"
        assert not (fixture / "backups").exists(), "check-only created backup directory"

        # A failed read-only stage must not prevent later diagnostics from running.
        log.unlink()
        env["CHECK_FAIL_STAGE"] = "api"
        if command[0] == "sudo":
            for index, argument in enumerate(command):
                if argument.startswith("CHECK_FAIL_STAGE="):
                    command[index] = "CHECK_FAIL_STAGE=api"
                    break
        failed = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
        failed_rendered = failed.stdout + failed.stderr
        assert failed.returncode == 1, failed_rendered
        assert "api:42" in failed_rendered, failed_rendered
        actual_after_failure = log.read_text(encoding="utf-8").splitlines()
        assert actual_after_failure == expected, (actual_after_failure, expected, failed_rendered)
        assert "CHECK-ONLY complete; all installation stages were inspected" not in failed_rendered
        assert not (fixture / "state").exists() and not (fixture / "backups").exists()

    print("Complete installation path check-only regression passed.")


if __name__ == "__main__":
    main()
