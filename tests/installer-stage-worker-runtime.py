#!/usr/bin/env python3
"""Real-process acceptance for installer stage worker tracking on Linux."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_cli(cli: pathlib.Path, env: dict[str, str], *args: str,
            check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, str(cli), *args],
        env=env, text=True, capture_output=True, check=False, timeout=10,
    )
    if check and result.returncode:
        raise AssertionError(
            f"CLI {' '.join(args)} failed ({result.returncode}):\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def wait_for(predicate, description: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.025)
    raise AssertionError(f"timed out waiting for {description}")


def kill_if_alive(process: subprocess.Popen | None):
    if process is not None and process.poll() is None:
        process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="installer-worker-runtime-") as temp:
        fixture = pathlib.Path(temp)
        lib = fixture / "lib"
        modules = fixture / "modules"
        config = fixture / "config"
        for directory in (lib, modules, config):
            directory.mkdir()

        for name in (
            "durable_fs.py",
            "journal_redaction.py",
            "installer_execution_journal.py",
            "installer_execution_journal_cli.py",
        ):
            shutil.copy2(ROOT / "lib" / name, lib / name)
        shutil.copy2(ROOT / "install.sh", fixture / "install.sh")

        (lib / "common.sh").write_text(textwrap.dedent("""\
            #!/usr/bin/env bash
            info() { printf 'INFO: %s\\n' "$*"; }
            warn() { printf 'WARN: %s\\n' "$*" >&2; }
            err() { printf 'ERROR: %s\\n' "$*" >&2; }
            die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
            sd_msg() { printf '%s' "$1"; }
            init_logging() { mkdir -p "$SD_LOG_DIR"; _log_file=""; }
        """), encoding="utf-8")
        (lib / "config.sh").write_text(textwrap.dedent("""\
            #!/usr/bin/env bash
            load_config() {
              STATE_DIR="$SD_ROOT/state"
              BACKUP_DIR="$SD_ROOT/backups"
              SD_PORT_PLAN_FILE="$SD_ROOT/state/ports.json"
            }
        """), encoding="utf-8")

        worker_pid_file = fixture / "worker.pid"
        worker_started_file = fixture / "worker.started"
        module = modules / "01-system.sh"
        module.write_text(textwrap.dedent("""\
            #!/usr/bin/env bash
            set -Eeuo pipefail
            printf '%s\\n' "$$" > "$WORKER_PID_FILE"
            : > "$WORKER_STARTED_FILE"
            exec python3 -c 'import time; time.sleep(120)'
        """), encoding="utf-8")
        module.chmod(0o700)

        state_dir = fixture / "state"
        cli = lib / "installer_execution_journal_cli.py"
        env = os.environ.copy()
        env.update({
            "SD_ROOT": str(fixture),
            "STATE_DIR": str(state_dir),
            "SD_LANGUAGE": "en",
            "SD_LOG_DIR": str(fixture / "logs"),
            "WORKER_PID_FILE": str(worker_pid_file),
            "WORKER_STARTED_FILE": str(worker_started_file),
            "PYTHONUNBUFFERED": "1",
        })

        supervisor_code = textwrap.dedent(f"""\
            import os, subprocess, sys, time
            sys.path.insert(0, {str(lib)!r})
            import installer_execution_journal as journal
            state = {str(state_dir)!r}
            run_id = journal.begin_run(
                "runtime-test", [{{"id": "system", "mutating": True}}],
                "profile-menu", os.getpid(), state_dir=state,
            )
            journal.start_stage(run_id, "system", state_dir=state)
            env = os.environ.copy()
            env.update({{
                "SD_ROOT": {str(fixture)!r},
                "STATE_DIR": state,
                "SD_LANGUAGE": "en",
                "SD_LOG_DIR": {str(fixture / "logs")!r},
                "SD_INSTALL_RUN_ID": run_id,
                "WORKER_PID_FILE": {str(worker_pid_file)!r},
                "WORKER_STARTED_FILE": {str(worker_started_file)!r},
            }})
            runner = subprocess.Popen(
                ["bash", {str(fixture / "install.sh")!r}, "--run", "--stage", "system"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            print(run_id + " " + str(runner.pid), flush=True)
            time.sleep(120)
        """)

        supervisor = subprocess.Popen(
            [sys.executable, "-c", supervisor_code],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env,
        )
        runner_pid = None
        worker_pid = None
        try:
            line = supervisor.stdout.readline().strip() if supervisor.stdout else ""
            fields = line.split()
            if len(fields) != 2:
                stderr = supervisor.stderr.read() if supervisor.stderr else ""
                raise AssertionError(f"supervisor did not report run/runner: {line!r} {stderr}")
            run_id, runner_text = fields
            runner_pid = int(runner_text)

            wait_for(lambda: worker_pid_file.exists(), "stage worker PID file")
            worker_pid = int(worker_pid_file.read_text(encoding="ascii").strip())
            wait_for(lambda: worker_started_file.exists(), "module execution marker")

            def worker_is_registered():
                record = json.loads(run_cli(cli, env, "status", run_id).stdout)
                stage = record["stages"][0]
                workers = stage.get("worker_states", [])
                if workers and workers[0]["pid"] == worker_pid and workers[0]["state"] == "ALIVE":
                    return record
                return None

            live_record = wait_for(worker_is_registered, "registered live module worker")
            assert live_record["owner_state"] == "ALIVE", live_record
            assert live_record["stages"][0]["status"] == "RUNNING", live_record

            # Kill only the outer profile owner. The direct installer runner and
            # module worker are intentionally left alive to model an interrupted
            # parent while a mutating child process survives.
            supervisor.kill()
            supervisor.wait(timeout=5)

            def owner_dead_worker_alive():
                record = json.loads(run_cli(cli, env, "status", run_id).stdout)
                workers = record["stages"][0].get("worker_states", [])
                if record["owner_state"] == "DEAD" and workers and workers[0]["state"] == "ALIVE":
                    return record
                return None

            recovery_view = wait_for(owner_dead_worker_alive, "dead owner with live worker")
            assert recovery_view["status"] == "RECOVERY_REQUIRED", recovery_view

            refused = run_cli(
                cli, env, "reconcile", run_id,
                "--decision", "system:APPLIED",
                "--confirm-workers-stopped",
                "--evidence-note", "runtime fixture confirms stage worker is still alive",
                check=False,
            )
            assert refused.returncode == 2, (refused.returncode, refused.stdout, refused.stderr)
            assert "registered stage workers are alive" in refused.stderr, refused.stderr

            # Stop the real worker. The install.sh waiter will then fail closed
            # when it cannot update a run whose owner has died.
            os.kill(worker_pid, signal.SIGKILL)
            try:
                os.kill(runner_pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            wait_for(
                lambda: json.loads(run_cli(cli, env, "status", run_id).stdout)
                    ["stages"][0]["worker_states"][0]["state"] == "DEAD",
                "dead registered worker",
            )

            reconciled = run_cli(
                cli, env, "reconcile", run_id,
                "--decision", "system:APPLIED",
                "--confirm-workers-stopped",
                "--evidence-note", "runtime fixture: worker killed, owner dead, effects inspected",
            )
            assert reconciled.stdout.strip() == "FAILED", reconciled.stdout
            final = json.loads(run_cli(cli, env, "status", run_id).stdout)
            assert final["status"] == "FAILED", final
            print("Installer stage worker runtime crash-recovery acceptance passed.")
        finally:
            kill_if_alive(supervisor)
            if worker_pid is not None:
                try:
                    os.kill(worker_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if runner_pid is not None:
                try:
                    os.kill(runner_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    main()
