#!/usr/bin/env python3
"""Exercise the legacy full-run stage policy with disposable fake modules."""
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


def run_case(*, fail_stage: str = "", skip_stages: str = "", manual_stage: str = "") -> tuple[int, list[str], str]:
    with tempfile.TemporaryDirectory(prefix="installer-run-policy-") as directory:
        fixture = pathlib.Path(directory)
        for name in ("lib", "config", "modules"):
            (fixture / name).mkdir()
        (fixture / "config" / "ports.env").write_text(
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8"
        )
        (fixture / "config" / "services.env").write_text(
            f'STATE_DIR="{fixture / "state"}"\n'
            f'BACKUP_DIR="{fixture / "backups"}"\n'
            f'REMNawAVE_DIR="{fixture / "remnawave"}"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "domains.env").write_text(
            'WEB_DOMAIN="web.example.test"\n', encoding="utf-8"
        )
        for filename, stage in STAGES:
            (fixture / "modules" / filename).write_text(
                "#!/usr/bin/env bash\n"
                "set -Eeuo pipefail\n"
                f"printf '%s\\n' '{stage}' >> \"$STAGE_LOG\"\n"
                f"if [[ \"$FAIL_STAGE\" == '{stage}' ]]; then exit 10; fi\n"
                f"case \" $SKIP_STAGES \" in *\" {stage} \"*) exit 10 ;; esac\n"
                f"if [[ \"$MANUAL_STAGE\" == \"{stage}\" ]]; then exit 12; fi\\n"
                "exit 0\n",
                encoding="utf-8",
            )
        (fixture / "install.sh").write_bytes((ROOT / "install.sh").read_bytes())
        (fixture / "lib" / "common.sh").write_bytes((ROOT / "lib" / "common.sh").read_bytes())
        (fixture / "lib" / "config.sh").write_bytes((ROOT / "lib" / "config.sh").read_bytes())
        log = fixture / "stages.log"
        env = os.environ.copy()
        env.update(
            SD_ROOT=str(fixture),
            SD_LOG_DIR=str(fixture / "logs"),
            SD_MODE="run",
            SD_DRY_RUN="0",
            SD_ASSUME_YES="1",
            STAGE_LOG=str(log),
            FAIL_STAGE=fail_stage,
            SKIP_STAGES=skip_stages,
            MANUAL_STAGE=manual_stage,
        )
        result = subprocess.run(
            ["bash", str(fixture / "install.sh"), "--run"],
            env=env, text=True, capture_output=True, check=False,
        )
        stages = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return result.returncode, stages, result.stdout + result.stderr


def main() -> None:
    source = (ROOT / "install.sh").read_text(encoding="utf-8")
    profile_context = 'export SD_INSTALL_PROFILE="remnawave-extended-plus"'
    assert profile_context in source, "direct full-run must declare its Extended+ API contract"
    assert source.index(profile_context) < source.index("run_stage api 11-remnawave-api.sh")
    assert 'if [[ "$MODE" == "run" && "$STAGE" == "all" && -t 0 && -t 1 ]]' not in source, \
        "direct full-run must not launch the unrelated Shadowsocks bridge wizard"

    # Optional proxy components may be skipped, but required API and protection
    # must still run in the complete direct Extended+ route.
    code, stages, output = run_case(skip_stages="mtproxyl haproxy warp-masque")
    expected = [stage for _, stage in STAGES]
    assert code == 0, output
    assert stages == expected, (stages, expected, output)

    # The manual adapter hand-off must not abort the direct full-run route.
    code, stages, output = run_case(
        skip_stages="mtproxyl haproxy warp-masque", manual_stage="adapter"
    )
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "manual completion and verification" in output, output

    # Declining mandatory API authorization must stop the direct full run.
    code, stages, output = run_case(fail_stage="api")
    assert code == 10, output
    assert stages == ["preflight", "backup", "system", "remnawave", "api"], (stages, output)

    # Declining mandatory Extended+ protection must stop before optional WARP.
    code, stages, output = run_case(fail_stage="routing-protection")
    assert code == 10, output
    assert stages == [stage for _, stage in STAGES[:-1]], (stages, output)

    print("Direct full-run mandatory API and Extended+ protection policy tests passed.")


if __name__ == "__main__":
    main()
