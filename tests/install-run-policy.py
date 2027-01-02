#!/usr/bin/env python3
"""Exercise the documented legacy direct --run stage and manual hand-off policy."""
from __future__ import annotations

import json
import os
import pathlib
import pty
import select
import subprocess
import shutil
import sys
import tempfile
import time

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
             fail_optional_stages: str = "", manual_stage: str = "",
             interactive: bool = False, external_journal: bool = False,
             stage: str = "all") -> tuple[int, list[str], str]:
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
        for name in ("durable_fs.py", "journal_redaction.py",
                     "installer_execution_journal.py", "installer_execution_journal_cli.py"):
            shutil.copy(ROOT / "lib" / name, fixture / "lib" / name)
        (fixture / "lib" / "egamesapi-install-state.sh").write_text(no_op_state, encoding="utf-8")
        for filename, stage_name in STAGES:
            source = (
                "#!/usr/bin/env bash\n"
                "set -Eeuo pipefail\n"
                f"printf '%s\\n' '{stage_name}' >> \"$STAGE_LOG\"\n"
                f"[[ \"$FAIL_STAGE\" != '{stage_name}' ]] || exit 42\n"
                f"[[ \"$MANUAL_STAGE\" != '{stage_name}' ]] || exit 12\n"
                f"case \" $FAIL_OPTIONAL_STAGES \" in *\" {stage_name} \"*) exit 11 ;; esac\n"
                f"case \" $SKIP_STAGES \" in *\" {stage_name} \"*) exit 10 ;; esac\n"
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
        external_run_id = ""
        cli_env = {**env, "STATE_DIR": str(fixture / "state")}
        if external_journal:
            cli = fixture / "lib" / "installer_execution_journal_cli.py"
            begun = subprocess.run(
                [sys.executable, str(cli), "begin", "--profile", "test-profile",
                 "--entrypoint", "profile-menu", "--owner-pid", str(os.getpid()),
                 "--stage", f"{stage}:1:0"],
                env=cli_env, text=True, capture_output=True, check=False,
            )
            if begun.returncode != 0:
                raise AssertionError(begun.stderr + begun.stdout)
            external_run_id = begun.stdout.strip()
            subprocess.run(
                [sys.executable, str(cli), "start", external_run_id, stage],
                env=cli_env, text=True, capture_output=True, check=True,
            )
            env["SD_INSTALL_RUN_ID"] = external_run_id

        command = ["bash", str(runner), "--run"]
        if external_journal:
            command += ["--stage", stage]
        if interactive:
            master_fd, slave_fd = pty.openpty()
            process = subprocess.Popen(
                command, env=env, stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                close_fds=True,
            )
            os.close(slave_fd)
            chunks: list[bytes] = []
            # Feed "no" only to detect the obsolete bridge prompt; with the
            # corrected CLI no stage consumes stdin.
            os.write(master_fd, b"n\n")
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                exited = process.poll() is not None
                readable, _, _ = select.select([master_fd], [], [], 0.1)
                if readable:
                    try:
                        chunk = os.read(master_fd, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                elif exited:
                    break
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                os.close(master_fd)
                raise AssertionError("interactive direct --run hung; likely an unexpected prompt")
            return_code = process.wait()
            os.close(master_fd)
            rendered = b"".join(chunks).decode("utf-8", errors="replace")
        else:
            result = subprocess.run(
                command,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            return_code = result.returncode
            rendered = result.stdout + result.stderr
        stages = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        if external_run_id:
            cli = fixture / "lib" / "installer_execution_journal_cli.py"
            subprocess.run(
                [sys.executable, str(cli), "finish", external_run_id, stage,
                 "--outcome", "SUCCEEDED", "--exit-code", "0", "--effect-state", "APPLIED"],
                env=cli_env, text=True, capture_output=True, check=True,
            )
            subprocess.run(
                [sys.executable, str(cli), "finish-run", external_run_id],
                env=cli_env, text=True, capture_output=True, check=True,
            )
        journal_dir = fixture / "state" / "installer" / "runs"
        journal_files = sorted(journal_dir.glob("*.json")) if journal_dir.exists() else []
        assert len(journal_files) == 1, (journal_files, rendered)
        journal = json.loads(journal_files[0].read_text(encoding="utf-8"))
        assert all(stage["workers"] == [] for stage in journal["stages"]), journal
        return return_code, stages, rendered


def main() -> None:
    expected = [stage for _, stage in STAGES]

    # Current legacy --run is the generic single-host route; optional API,
    # proxy stack and WARP may be skipped. Extended+ remains the menu profile.
    code, stages, output = run_case(skip_stages="backup api proxy-stack warp-masque")
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "Optional stage Backup skipped." in output, output
    assert "Shadowsocks bridge setup" not in output

    # The direct route must not launch the cascade wizard when a controlling
    # TTY is present. Bridge settings remain available only by explicit opt-in.
    code, stages, output = run_case(
        skip_stages="api proxy-stack warp-masque", interactive=True
    )
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "Shadowsocks bridge setup" not in output, output
    assert "Enable the bridge?" not in output, output

    source = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert "--configure-bridge" in source, "explicit bridge configuration entrypoint was removed"
    assert 'if [[ "$MODE" == "run" && "$STAGE" == "all" && -t 0 && -t 1 ]]' not in source, \
        "direct --run must not implicitly start the bridge wizard"

    # A proxy-stack manual hand-off must not be collapsed into PASS or abort
    # validation; direct --run records MANUAL_REQUIRED in its final summary.
    code, stages, output = run_case(manual_stage="proxy-stack")
    assert code == 0, output
    assert stages == expected, (stages, expected, output)
    assert "MANUAL_REQUIRED" in output, output
    assert "direct run is not fully deployed" in output, output

    # An optional failure with unknown side effects must stop for reconciliation.
    code, stages, output = run_case(fail_optional_stages="proxy-stack")
    assert code == 11, output
    assert stages == expected[:6], (stages, expected[:6], output)
    assert "uncertain effect" in output, output

    # A required stage cannot be silently skipped with exit code 10.
    code, stages, output = run_case(skip_stages="preflight")
    assert code == 10, output
    assert stages == ["preflight"], (stages, output)

    # A manual hand-off from a required direct stage closes the run as cancelled.
    code, stages, output = run_case(manual_stage="system")
    assert code == 12, output
    assert stages == ["preflight", "backup", "system"], (stages, output)

    # Profile orchestration owns the run; direct install.sh must verify that
    # exact RUNNING stage, register its module worker, and leave the outer
    # journal ready for the profile owner to finish.
    code, stages, output = run_case(external_journal=True, stage="system")
    assert code == 0, output
    assert stages == ["system"], (stages, output)

    # A required base stage failure still stops the route.
    code, stages, output = run_case(fail_stage="remnawave")
    assert code == 42, output
    assert stages == ["preflight", "backup", "system", "remnawave"], (stages, output)

    print("Direct --run stage, optional integration and MANUAL_REQUIRED policy tests passed.")


if __name__ == "__main__":
    main()
