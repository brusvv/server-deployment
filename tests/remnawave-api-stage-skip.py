#!/usr/bin/env python3
"""Verify Remnawave API setup preserves the installer's optional-skip contract."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules" / "11-remnawave-api.sh"


def run_case(profile: str, expected: int) -> str:
    with tempfile.TemporaryDirectory(prefix="remnawave-api-skip-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        fakebin = fixture / "bin"
        fakebin.mkdir()
        (fixture / "lib" / "common.sh").write_text(
            "require_root() { return 0; }\n"
            "info() { printf 'INFO: %s\\n' \"$*\"; }\n"
            "warn() { printf 'WARN: %s\\n' \"$*\"; }\n"
            "sd_msg() { printf '%s' \"$1\"; }\n",
            encoding="utf-8",
        )
        fake_python = fakebin / "python3"
        fake_python.write_text("#!/usr/bin/env bash\\nexit 10\\n", encoding="utf-8")
        fake_python.chmod(0o755)
        env = os.environ.copy()
        env.update({
            "SD_ROOT": str(fixture),
            "SD_INSTALL_PROFILE": profile,
            "SD_MODE": "run",
            "SD_DRY_RUN": "0",
            "PATH": str(fakebin) + os.pathsep + env.get("PATH", ""),
        })
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe("bash", ["bash", str(MODULE)], env)
        output = bytearray()
        status = None
        deadline = time.time() + 5
        while time.time() < deadline:
            readable, _, _ = select.select([fd], [], [], 0.1)
            if readable:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    output.extend(chunk)
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = child_status
                break
        if status is None:
            os.kill(pid, 9)
            raise AssertionError(f"{profile}: module timed out: {output.decode(errors='replace')}")
        actual = os.waitstatus_to_exitcode(status)
        rendered = output.decode(errors="replace")
        assert actual == expected, f"{profile}: exit {actual}, expected {expected}: {rendered}"
        return rendered


def main() -> None:
    standard = run_case("remnawave-standard", 10)
    assert "setup skipped" in standard
    extended_plus = run_case("remnawave-extended-plus", 11)
    assert "setup failed" in extended_plus
    print("Remnawave API optional-skip status tests passed.")


if __name__ == "__main__":
    main()
