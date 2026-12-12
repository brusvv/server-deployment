#!/usr/bin/env python3
"""PTY regression for the real HAProxy stage confirmation function."""
from __future__ import annotations

import os
import pathlib
import pty
import re
import select
import signal
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules" / "05-haproxy.sh"


def confirmation_function() -> str:
    source = MODULE.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^confirm_tty\(\) \{\n.*?^\}", source)
    if not match:
        raise AssertionError("confirm_tty() was not found in modules/05-haproxy.sh")
    return match.group(0)


def run_case(language: str, payload: bytes, accepted: bool) -> str:
    function = confirmation_function()
    script = (
        '_ui_prompt_text() { printf \'%s\' "$1"; }\n'
        + function
        + '\nif confirm_tty "Apply changes?"; then printf \'\\nACCEPTED\\n\'; '
          'else printf \'\\nDECLINED\\n\'; fi\n'
    )
    env = os.environ.copy()
    env.update(
        SD_MODE="run",
        SD_DRY_RUN="0",
        SD_ASSUME_YES="0",
        SD_LANGUAGE=language,
        TERM="xterm-256color",
    )
    env.pop("NO_COLOR", None)

    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", "-c", script], env)

    output = bytearray()
    sent = False
    status = None
    deadline = time.monotonic() + 5.0
    try:
        while time.monotonic() < deadline:
            # Reap independently of PTY readability. A PTY master can remain
            # readable/HUP after the child has printed DECLINED, so waiting
            # only in the no-data branch can turn a completed case into a
            # false timeout.
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = child_status
                # Drain any output already buffered by the PTY.
                while select.select([fd], [], [], 0)[0]:
                    try:
                        chunk = os.read(fd, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                break

            remaining = max(0.0, deadline - time.monotonic())
            readable, _, _ = select.select([fd], [], [], min(0.1, remaining))
            if readable:
                try:
                    chunk = os.read(fd, 8192)
                except OSError:
                    # EIO can be reported during PTY shutdown just before
                    # waitpid observes the child's exit. Keep polling.
                    time.sleep(0.01)
                    continue
                if not chunk:
                    time.sleep(0.01)
                    continue
                output.extend(chunk)
                if not sent and b"Apply changes? [y/N]" in output:
                    os.write(fd, payload)
                    sent = True

        if status is None:
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = child_status
            else:
                os.kill(pid, signal.SIGKILL)
                _, status = os.waitpid(pid, 0)
                rendered = output.decode("utf-8", errors="replace")
                raise AssertionError(
                    f"{language}/{payload!r}: HAProxy confirmation timed out; "
                    f"prompt_reached={sent}; output={rendered}"
                )
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            waited, _ = os.waitpid(pid, os.WNOHANG)
            if waited == 0:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        except ChildProcessError:
            pass

    rendered = output.decode("utf-8", errors="replace")
    assert sent, f"{language}/{payload!r}: confirmation prompt was not reached: {rendered}"
    assert os.waitstatus_to_exitcode(status) == 0, rendered
    assert "Apply changes? [y/N]" in rendered, rendered
    assert "[да/нет]" not in rendered, rendered
    expected = "ACCEPTED" if accepted else "DECLINED"
    assert expected in rendered, (language, payload, expected, rendered)
    assert ("DECLINED" in rendered) is (not accepted), rendered
    return rendered


def main() -> None:
    cases = (
        ("ru", b"y\n", True),
        ("ru_RU", b"yes\n", True),
        ("en", b"Y\n", True),
        ("ru", b"n\n", False),
        ("ru_RU", "д\n".encode("utf-8"), False),
        ("ru_RU", "да\n".encode("utf-8"), False),
        ("ru_RU", "нет\n".encode("utf-8"), False),
        ("en", b"\n", False),
    )
    for language, payload, accepted in cases:
        run_case(language, payload, accepted)
    print("HAProxy [y/N] confirmation PTY regressions passed.")


if __name__ == "__main__":
    main()
