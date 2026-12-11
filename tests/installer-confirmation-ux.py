#!/usr/bin/env python3
"""PTY regressions for localized confirmation prompts and input editing."""
from __future__ import annotations

import os
import pathlib
import pty
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_case(payload: bytes, expected: str, language: str = "en") -> None:
    pid, fd = pty.fork()
    if pid == 0:
        env = os.environ.copy()
        env.update(SD_MODE="run", SD_DRY_RUN="0", SD_ASSUME_YES="0", SD_LANGUAGE=language)
        os.execvpe(
            "bash",
            ["bash", "-c", f'source "{ROOT / "lib/common.sh"}"; if confirm "Proceed?"; then echo ACCEPTED; else echo DECLINED; fi'],
            env,
        )
    time.sleep(0.1)
    os.write(fd, payload)
    output = bytearray()
    status = None
    deadline = time.time() + 5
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
        os.waitpid(pid, 0)
        raise AssertionError("confirmation prompt timed out")
    rendered = output.decode(errors="replace")
    assert os.waitstatus_to_exitcode(status) == 0, rendered
    assert expected in rendered, (expected, rendered)


def main() -> None:
    run_case("да\n".encode(), "ACCEPTED", language="ru")
    run_case("н\n".encode(), "DECLINED", language="ru")
    run_case(b"x\x7fy\n", "ACCEPTED", language="en")
    run_case(b"\n", "DECLINED", language="en")
    print("Installer confirmation UX regressions passed.")


if __name__ == "__main__":
    main()
