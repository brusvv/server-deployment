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



def run_real_profile_orchestrator_crash() -> None:
    """Kill the real installer/main.sh owner while its system stage worker survives."""
    import pty
    import select

    with tempfile.TemporaryDirectory(prefix="installer-profile-worker-runtime-") as temp:
        fixture = pathlib.Path(temp)
        for directory in ("lib", "modules", "config", "installer/lang", "profiles/remnawave-cascade"):
            (fixture / directory).mkdir(parents=True, exist_ok=True)

        for name in (
            "common.sh", "config.sh", "durable_fs.py", "journal_redaction.py",
            "installer_execution_journal.py", "installer_execution_journal_cli.py",
        ):
            shutil.copy2(ROOT / "lib" / name, fixture / "lib" / name)
        for name in ("main.sh", "menu.sh", "domain-wizard.sh"):
            shutil.copy(ROOT / "installer" / name, fixture / "installer" / name)
        shutil.copy(ROOT / "installer" / "lang" / "en.sh", fixture / "installer" / "lang" / "en.sh")
        shutil.copy(ROOT / "profiles" / "remnawave-cascade" / "entry.sh",
                    fixture / "profiles" / "remnawave-cascade" / "entry.sh")
        shutil.copy2(ROOT / "install.sh", fixture / "install.sh")

        state_dir = pathlib.Path("/tmp") / f"sd-installer-profile-worker-{os.getpid()}-{fixture.name}"
        log_dir = fixture / "logs"
        worker_info = fixture / "worker.info"
        (fixture / "config" / "ports.env").write_text(
            'PUBLIC_HTTP_PORT="80"\nPUBLIC_HTTPS_PORT="443"\n'
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "services.env").write_text(
            f'BACKUP_DIR="{fixture / "backups"}"\nSTATE_DIR="{state_dir}"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "domains.env").write_text(
            'PANEL_DOMAIN="panel.example.com"\nSUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\nSELFMASK_DOMAIN="mask.example.com"\n'
            'WEB_DOMAIN="web.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS="panel.example.com,sub.example.com,node.example.com"\n'
            'HTTP_REDIRECT_DOMAINS=""\n',
            encoding="utf-8",
        )

        stages = {
            "00-preflight.sh": "exit 0\n",
            "07-backup.sh": "exit 0\n",
            "01-system.sh": (
                f"printf '%s %s\\n' \"$BASHPID\" \"$PPID\" > {str(worker_info)!r}\n"
                "exec python3 -c 'import time; time.sleep(120)'\n"
            ),
            "06-validation.sh": "exit 0\n",
        }
        for filename, body in stages.items():
            path = fixture / "modules" / filename
            path.write_text("#!/usr/bin/env bash\nset -Eeuo pipefail\n" + body, encoding="utf-8")
            path.chmod(0o700)

        cli = fixture / "lib" / "installer_execution_journal_cli.py"
        env = os.environ.copy()
        env.update({
            "SD_LANGUAGE": "en",
            "SD_LOG_DIR": str(log_dir),
            "STATE_DIR": str(state_dir),
            "NO_COLOR": "1",
            "TERM": "dumb",
            "PYTHONDONTWRITEBYTECODE": "1",
        })

        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() == 0:
                os.execvpe("bash", ["bash", str(fixture / "installer" / "main.sh")], env)
            command = [
                "sudo", "-n", "env",
                "SD_LANGUAGE=en", f"SD_LOG_DIR={log_dir}", f"STATE_DIR={state_dir}",
                "NO_COLOR=1", "TERM=dumb", "PYTHONDONTWRITEBYTECODE=1",
                "bash", str(fixture / "installer" / "main.sh"),
            ]
            os.execvpe("sudo", command, env)

        os.write(fd, b"1\n4\n1\n1\n")
        output = bytearray()
        runner_pid = worker_pid = owner_pid = None
        run_id = None

        def root_cli(*args: str, check: bool = True):
            command = [sys.executable, str(cli), *args]
            if os.geteuid() != 0:
                command = [
                    "sudo", "-n", "env", f"STATE_DIR={state_dir}",
                    "PYTHONDONTWRITEBYTECODE=1", *command,
                ]
            result = subprocess.run(
                command, text=True, capture_output=True, check=False, timeout=10,
                env=env if os.geteuid() == 0 else None,
            )
            if check and result.returncode:
                raise AssertionError(
                    f"profile CLI {' '.join(args)} failed: {result.returncode}\n"
                    f"{result.stdout}\n{result.stderr}\n{output.decode(errors='replace')}"
                )
            return result

        def drain_pty():
            try:
                while select.select([fd], [], [], 0)[0]:
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    output.extend(chunk)
            except OSError:
                pass

        def status_snapshot():
            drain_pty()
            return json.loads(root_cli("status").stdout)

        def active_system_run():
            snapshot = status_snapshot()
            candidates = [
                record for record in snapshot.get("runs", [])
                if record.get("profile_id") == "remnawave-cascade-entry"
                and any(stage["id"] == "system" and stage["status"] == "RUNNING"
                        for stage in record["stages"])
            ]
            if len(candidates) != 1:
                return None
            record = candidates[0]
            stage = next(item for item in record["stages"] if item["id"] == "system")
            if not stage.get("worker_states") or stage["worker_states"][0]["state"] != "ALIVE":
                return None
            return record

        try:
            try:
                record = wait_for(active_system_run, "real profile system worker registration", timeout=20)
            except AssertionError as exc:
                drain_pty()
                raise AssertionError(
                    f"{exc}\nprofile PTY output:\n{output.decode(errors='replace')}"
                ) from exc
            run_id = record["run_id"]
            owner_pid = record["owner"]["pid"]
            info = wait_for(
                lambda: worker_info.read_text(encoding="ascii").strip() if worker_info.exists() else None,
                "worker and install.sh PIDs",
                timeout=10,
            )
            worker_text, runner_text = info.split()
            worker_pid, runner_pid = int(worker_text), int(runner_text)
            assert worker_pid == record["stages"][2]["workers"][0]["pid"], record

            if os.geteuid() == 0:
                os.kill(owner_pid, signal.SIGKILL)
            else:
                subprocess.run(["sudo", "-n", "kill", "-KILL", str(owner_pid)],
                               check=True, timeout=5)

            def owner_dead_worker_alive():
                record_now = json.loads(root_cli("status", run_id).stdout)
                states = record_now["stages"][2]["worker_states"]
                if record_now["owner_state"] == "DEAD" and states and states[0]["state"] == "ALIVE":
                    return record_now
                return None

            recovery = wait_for(owner_dead_worker_alive, "dead real profile owner and live stage worker")
            assert recovery["status"] == "RECOVERY_REQUIRED", recovery

            refused = root_cli(
                "reconcile", run_id, "--decision", "system:NO_CHANGE",
                "--confirm-workers-stopped",
                "--evidence-note", "real profile fixture confirms system worker still alive",
                check=False,
            )
            assert refused.returncode == 2, (refused.returncode, refused.stdout, refused.stderr)
            assert "registered stage workers are alive" in refused.stderr, refused.stderr

            if os.geteuid() == 0:
                os.kill(worker_pid, signal.SIGKILL)
                try:
                    os.kill(runner_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                subprocess.run(["sudo", "-n", "kill", "-KILL", str(worker_pid)],
                               check=False, timeout=5)
                subprocess.run(["sudo", "-n", "kill", "-KILL", str(runner_pid)],
                               check=False, timeout=5)

            wait_for(
                lambda: json.loads(root_cli("status", run_id).stdout)
                    ["stages"][2]["worker_states"][0]["state"] == "DEAD",
                "real profile worker termination",
                timeout=10,
            )
            reconciled = root_cli(
                "reconcile", run_id, "--decision", "system:NO_CHANGE",
                "--confirm-workers-stopped",
                "--evidence-note", "real profile fixture: owner and stage worker stopped; fixture effects inspected",
            )
            assert reconciled.stdout.strip() == "FAILED", reconciled.stdout
            final = json.loads(root_cli("status", run_id).stdout)
            assert final["status"] == "FAILED", final
            print("Real installer/main.sh profile-owner crash acceptance passed.")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for target in (worker_pid, runner_pid, owner_pid):
                if target is None:
                    continue
                try:
                    if os.geteuid() == 0:
                        os.kill(target, signal.SIGKILL)
                    else:
                        subprocess.run(["sudo", "-n", "kill", "-KILL", str(target)],
                                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except ProcessLookupError:
                    pass
            if os.geteuid() != 0:
                subprocess.run(["sudo", "-n", "rm", "-rf", "--", str(state_dir), str(log_dir)],
                               check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                shutil.rmtree(state_dir, ignore_errors=True)
                shutil.rmtree(log_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
    run_real_profile_orchestrator_crash()
