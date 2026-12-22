#!/usr/bin/env python3
"""Exercise the documented legacy direct --run stage and manual hand-off policy."""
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
    ("15-proxy-stack.sh", "proxy-stack"),
    ("06-validation.sh", "validate"),
    ("08-warp-masque.sh", "warp-masque"),
)


def run_case(*, fail_stage: str = "", skip_stages: str = "",
             fail_optional_stages: str = "", manual_stage: str = "") -> tuple[int, list[str], str]:
    with tempfile.TemporaryDirectory(prefix="installer-run-policy-") as temp:
        fixture = pathlib.Path(temp)
        for name in ("lib", "config", "modules"):
            (fixture / name).mkdir()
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
        no_op_state = r'''#!/usr/bin/env bash
egamesapi_install_state_check() { :; }
'''
        (fixture / "lib" / "common.sh").write_text(common, encoding="utf-8")
        (fixture / "lib" / "config.sh").write_text(config, encoding="utf-8")
        (fixture / "lib" / "egamesapi-install-state.sh").write_text(no_op_state, encoding="utf-8")
        for filename, stage in STAGES:
            source = (
                "#!/usr/bin/env bash\n"
                "set -Eeuo pipefail\n"
                f"printf '%s\\n' '{stage}' >> \"$STAGE_LOG\"\n"
                f"[[ \"$FAIL_STAGE\" != '{stage}' ]] || exit 42\n"
                f"[[ \"$MANUAL_STAGE\" != '{stage}' ]] || exit 12\n"
                f"case \" $FAIL_OPTIONAL_STAGES \" in *\" {stage} \"*) exit 11 ;; esac\n"
                f"case \" $SKIP_STAGES \" in *\" {stage} \"*) exit 10 ;; esac\n"
                "exit 0\n"
            )
            path = fixture / "modules" / filename
            path.write_text(source, encoding="utf-8")
            path.chmod(0o700)
        runner = fixture / "install.sh"
        runner.write_bytes((ROOT / "install.sh").read_bytes())
        log = fixture / "stages.log"
        env = os.environ.copy()
        env.update(
            SD_LOG_DIR=str(fixture / "logs"),
            SD_MODE="run",
            SD_DRY_RUN="0",
            STAGE_LOG=str(log),
            FAIL_STAGE=fail_stage,
            MANUAL_STAGE=manual_stage,
            FAIL_OPTIONAL_STAGES=fail_optional_stages,
            SKIP_STAGES=skip_stages,
            SD_LANGUAGE="en",
        )
        result = subprocess.run(
            ["bash", str(runner), "--run"],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        stages = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return result.returncode, stages, result.stdout + result.stderr


def main() -> None:
    expected = [stage for _, stage in STAGES]

    # Current legacy --run is the generic single-host route; optional API,
    # proxy stack and WARP may be skipped. Extended+ remains the menu profile.
    code, stages, output = run_case(skip_stages="api proxy-stack warp-masque")
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "Shadowsocks bridge setup" not in output

    # A proxy-stack manual hand-off must not be collapsed into PASS or abort
    # validation; direct --run records MANUAL_REQUIRED in its final summary.
    code, stages, output = run_case(manual_stage="proxy-stack")
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "MANUAL_REQUIRED" in output, output
    assert "direct run is not fully deployed" in output, output

    # An optional integration failure must not stop later safe stages.
    code, stages, output = run_case(fail_optional_stages="proxy-stack")
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "Optional stage MTProxyL + HAProxy ingress failed" in output, output

    # A required base stage failure still stops the route.
    code, stages, output = run_case(fail_stage="remnawave")
    assert code == 42, output
    assert stages == ["preflight", "backup", "system", "remnawave"], (stages, output)

    print("Direct --run stage, optional integration and MANUAL_REQUIRED policy tests passed.")


if __name__ == "__main__":
    main()
