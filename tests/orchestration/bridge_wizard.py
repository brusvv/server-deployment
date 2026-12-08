#!/usr/bin/env python3
"""Shared paths and imports for installer orchestration tests."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]

def run_bridge_wizard(dry_run: bool = False):
    with tempfile.TemporaryDirectory(prefix="bridge-wizard-test-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        (fixture / "config").mkdir()
        (fixture / "bin").mkdir()
        shutil.copy(ROOT / "install.sh", fixture / "install.sh")
        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "lib" / "config.sh", fixture / "lib" / "config.sh")
        (fixture / "config" / "ports.env").write_text(
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\nPUBLIC_HTTP_PORT="80"\n',
            encoding="utf-8",
        )
        (fixture / "config" / "services.env").write_text("", encoding="utf-8")
        (fixture / "bin" / "python3").write_text("#!/usr/bin/env bash\nexit 99\n", encoding="utf-8")
        (fixture / "bin" / "python3").chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(fixture / "bin") + os.pathsep + env["PATH"]
        pid, fd = pty.fork()
        if pid == 0:
            args = ["bash", str(fixture / "install.sh")]
            if dry_run:
                args.append("--dry-run")
            args.append("--configure-bridge")
            os.execvpe("bash", args, env)
        os.write(fd, b"y\n24443\n")
        output = bytearray()
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                readable, _, _ = select.select([fd], [], [], 0.1)
                if not readable:
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                output.extend(chunk)
            except OSError:
                break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
        else:
            os.kill(pid, 9)
            raise AssertionError("bridge wizard timed out")
        try:
            _, status = os.waitpid(pid, os.WNOHANG)
            if status is None:
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        config = (fixture / "config" / "ports.env").read_text(encoding="utf-8")
        assert os.waitstatus_to_exitcode(status) == 0, bytes(output).decode(errors="replace")
        backups = list((fixture / "config").glob("ports.env.before-server-deployment.*"))
        if dry_run:
            assert 'SS_BRIDGE_ENABLED="0"' in config, config
            assert 'SS_BRIDGE_PORT="9999"' in config, config
            assert not backups, backups
        else:
            assert 'SS_BRIDGE_ENABLED="1"' in config, config
            assert 'SS_BRIDGE_PORT="24443"' in config, config
            assert 'PUBLIC_HTTP_PORT="80"' in config, config
            assert len(backups) == 1, backups

def run():
    run_bridge_wizard()
    run_bridge_wizard(dry_run=True)
    print("Installer bridge wizard tests passed.")


if __name__ == "__main__":
    run()
