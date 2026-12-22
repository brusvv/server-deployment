#!/usr/bin/env python3
"""Runtime regression for the mandatory system-preparation confirmation."""
from __future__ import annotations

import os
import pathlib
import pty
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_decline() -> None:
    with tempfile.TemporaryDirectory(prefix="installer-system-guard-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        (fixture / "modules").mkdir()
        fake_bin = fixture / "bin"
        fake_bin.mkdir()

        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "modules" / "01-system.sh", fixture / "modules" / "01-system.sh")

        command_log = fixture / "commands.log"
        for command in ("apt-get", "install"):
            executable = fake_bin / command
            executable.write_text(
                f"""#!/usr/bin/env bash
printf '%s\\n' '{command}' >> "$COMMAND_LOG"
""",
                encoding="utf-8",
            )
            executable.chmod(0o755)

        env = os.environ.copy()
        env.update(
            SD_ROOT=str(fixture),
            SD_MODE="run",
            SD_DRY_RUN="0",
            SD_ASSUME_YES="0",
            COMMAND_LOG=str(command_log),
            PATH=str(fake_bin) + os.pathsep + env.get("PATH", ""),
        )

        pid, fd = pty.fork()
        if pid == 0:
            command = ["bash", str(fixture / "modules" / "01-system.sh")]
            if os.geteuid() != 0:
                command = [
                    "sudo", "-n", "env",
                    f"SD_ROOT={fixture}",
                    "SD_MODE=run",
                    "SD_DRY_RUN=0",
                    "SD_ASSUME_YES=0",
                    f"COMMAND_LOG={command_log}",
                    f"PATH={env['PATH']}",
                    *command,
                ]
            os.execvpe(command[0], command, env)

        os.write(fd, b"n\n")
        output = bytearray()
        status = None
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                chunk = os.read(fd, 4096)
                if chunk:
                    output.extend(chunk)
            except OSError:
                pass
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = child_status
                break
            time.sleep(0.02)

        if status is None:
            os.kill(pid, 9)
            _, status = os.waitpid(pid, 0)
            raise AssertionError("system-stage confirmation timed out")

        rendered = bytes(output).decode(errors="replace")
        assert os.waitstatus_to_exitcode(status) == 1, rendered
        assert ("Required system preparation was declined" in rendered or "Обязательная подготовка системы отклонена" in rendered), rendered
        assert not command_log.exists(), (
            "declining mandatory preparation must not run apt-get or create directories",
            command_log.read_text(encoding="utf-8") if command_log.exists() else "",
        )


def run_check_only(mode: str) -> None:
    with tempfile.TemporaryDirectory(prefix="installer-system-check-only-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        (fixture / "modules").mkdir()
        fake_bin = fixture / "bin"
        fake_bin.mkdir()
        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "modules" / "01-system.sh", fixture / "modules" / "01-system.sh")

        command_log = fixture / "commands.log"
        for command in ("apt-get", "install"):
            executable = fake_bin / command
            executable.write_text(
                f"""#!/usr/bin/env bash
printf '%s\\n' '{command}' >> "$COMMAND_LOG"
""",
                encoding="utf-8",
            )
            executable.chmod(0o755)
        dpkg_query = fake_bin / "dpkg-query"
        dpkg_query.write_text(
            """#!/usr/bin/env bash
printf '%s\\n' dpkg-query >> "$COMMAND_LOG"
printf '%s\\n' not-installed
""",
            encoding="utf-8",
        )
        dpkg_query.chmod(0o755)

        env = os.environ.copy()
        env.update(
            SD_ROOT=str(fixture),
            SD_MODE="check" if mode == "check" else "run",
            SD_DRY_RUN="1" if mode == "dry-run" else "0",
            SD_ASSUME_YES="1",
            SD_LANGUAGE="en",
            STATE_DIR=str(fixture / "state"),
            BACKUP_DIR=str(fixture / "backups"),
            COMMAND_LOG=str(command_log),
            PATH=str(fake_bin) + os.pathsep + env.get("PATH", ""),
        )
        command = ["bash", str(fixture / "modules" / "01-system.sh")]
        if os.geteuid() != 0:
            command = [
                "sudo", "-n", "env",
                f"SD_ROOT={fixture}",
                f"SD_MODE={env['SD_MODE']}",
                f"SD_DRY_RUN={env['SD_DRY_RUN']}",
                "SD_ASSUME_YES=1",
                "SD_LANGUAGE=en",
                f"STATE_DIR={fixture / 'state'}",
                f"BACKUP_DIR={fixture / 'backups'}",
                f"COMMAND_LOG={command_log}",
                f"PATH={env['PATH']}",
                *command,
            ]
        result = subprocess.run(command, env=env, text=True, capture_output=True, check=False)
        rendered = result.stdout + result.stderr
        assert result.returncode == 0, rendered
        assert "Check-only: apt indexes, packages and directories were not changed." in rendered
        commands = command_log.read_text(encoding="utf-8").splitlines() if command_log.exists() else []
        assert commands and set(commands) == {"dpkg-query"}, commands
        assert not (fixture / "state").exists(), "check-only created the state directory"
        assert not (fixture / "backups").exists(), "check-only created the backup directory"
        assert not (fixture / "var" / "log" / "server-deployment").exists()


def main() -> None:
    run_decline()
    run_check_only("check")
    run_check_only("dry-run")
    print("Mandatory system-stage decline and read-only check/dry-run regressions passed.")


if __name__ == "__main__":
    main()
