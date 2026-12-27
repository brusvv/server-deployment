#!/usr/bin/env python3
"""PTY regressions for localized confirmation prompts and input editing."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_case(
    payload: bytes,
    expected: str,
    language: str = "en",
    term: str = "xterm-256color",
    no_color: bool = False,
) -> None:
    pid, fd = pty.fork()
    if pid == 0:
        env = os.environ.copy()
        env.update(SD_MODE="run", SD_DRY_RUN="0", SD_ASSUME_YES="0", SD_LANGUAGE=language, TERM=term)
        env.pop("NO_COLOR", None)
        if no_color:
            env["NO_COLOR"] = "1"
        os.execvpe(
            "bash",
            ["bash", "-c", f'source "{ROOT / "lib/common.sh"}"; if confirm "Proceed?"; then echo ACCEPTED; else echo DECLINED; fi'],
            env,
        )
    time.sleep(0.1)
    os.write(fd, payload)
    output = bytearray()
    status = None
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        readable, _, _ = select.select([fd], [], [], min(0.1, remaining))
        if readable:
            try:
                chunk = os.read(fd, 4096)
                if chunk:
                    output.extend(chunk)
            except OSError:
                # The PTY may close between select() and read() when the child exits.
                pass
        waited, child_status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child_status
            # Drain bytes already buffered by the PTY, but keep the original deadline.
            while time.monotonic() < deadline:
                remaining = max(0.0, deadline - time.monotonic())
                if not select.select([fd], [], [], min(0.1, remaining))[0]:
                    break
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)
            break
    if status is None:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        raise AssertionError("confirmation prompt timed out")
    rendered = output.decode(errors="replace")
    assert os.waitstatus_to_exitcode(status) == 0, rendered
    assert expected in rendered, (expected, rendered)
    suffix = "[y/N]"
    assert f"Proceed? {suffix}" in rendered, rendered
    if term == "dumb" or no_color:
        assert "\x1b[1;36m" not in rendered and "\x1b[0m" not in rendered, rendered
    else:
        assert "\x1b[1;36m" in rendered and "\x1b[0m" in rendered, rendered


def main() -> None:
    run_case(b"y\n", "ACCEPTED", language="ru")
    run_case(b"n\n", "DECLINED", language="ru")
    run_case(b"x\x7fy\n", "ACCEPTED", language="en")
    run_case(b"\n", "DECLINED", language="en")
    run_case(b"y\n", "ACCEPTED", language="ru", no_color=True)
    run_case(b"\n", "DECLINED", language="en", term="dumb")
    print("Installer confirmation UX regressions passed.")


if __name__ == "__main__":
    main()
