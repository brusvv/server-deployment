#!/usr/bin/env python3
"""PTY regression for Routing Sources auto-update menu state/action mapping."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run_case(state: str, choice: str, expected: str | None, forbidden: tuple[str, ...] = ()):
    with tempfile.TemporaryDirectory(prefix="routing-source-menu-") as tmp:
        calls = pathlib.Path(tmp) / "calls"
        script = r'''
ROOT_DIR="$1"
CALLS="$2"
STATE="$3"
_menu_title(){ printf '%s\n' "$1 $2"; }
_menu_t(){ printf '%s' "$1"; }
manage_component_status_line(){ printf 'STATUS %s\n' "$1"; }
_menu_option(){ printf '%s %s\n' "$1" "$2"; }
management_action(){ echo '{}'; }
manage_json_field(){ case "$2" in enabled) [[ "$STATE" == ACTIVE ]] && echo true || ([[ "$STATE" == OFF ]] && echo false || echo true);; schedule) echo daily;; timer) [[ "$STATE" == ACTIVE ]] && echo active || ([[ "$STATE" == OFF ]] && echo inactive || echo unknown);; esac; }
manage_run(){ printf '%s\n' "$*" >> "$CALLS"; }
_menu_warn(){ printf 'WARN %s\n' "$1"; }
installer_menu_read(){ local prompt="$1" answer; printf '%s' "$prompt" >&2; IFS= read -r answer; printf '%s' "$answer"; }
installer_menu_back_on_input_end(){ return 0; }
source "$ROOT_DIR/installer/management/menus/routing-source-updates.sh"
manage_source_updates_menu
'''
        pid, fd = pty.fork()
        if pid == 0:
            os.execvp("bash", ["bash", "-c", script, "bash", str(ROOT), str(calls), state])
        os.write(fd, (choice + "\n0\n").encode())
        output = bytearray()
        deadline = time.time() + 5
        status = None
        while time.time() < deadline:
            try:
                readable, _, _ = select.select([fd], [], [], 0.1)
                if readable:
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    output.extend(chunk)
            except OSError:
                break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
        if status is None:
            try:
                waited, status = os.waitpid(pid, os.WNOHANG)
                if waited == 0:
                    status = None
            except ChildProcessError:
                status = None
        if status is None:
            os.kill(pid, 9)
            raise AssertionError("routing source menu PTY timed out: " + output.decode(errors="replace"))
        rendered = output.decode(errors="replace")
        assert os.waitstatus_to_exitcode(status) == 0, rendered
        actions = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
        if expected is not None:
            assert any(expected in item for item in actions), (state, choice, actions, rendered)
        else:
            assert not actions, (state, choice, actions, rendered)
        for token in forbidden:
            assert token not in rendered and all(token not in item for item in actions), (token, rendered, actions)
        return rendered, actions


def main():
    active, _ = run_case("ACTIVE", "1", "routing.sourceupdates.inspect")
    assert "daily" in active and "read-only" in active
    for old_choice, safe_action in (("2", "configure --disable"), ("3", "run-now")):
        rendered, _ = run_case("ACTIVE", old_choice, safe_action, ("change_daily", "change_weekly", "--schedule"))
        assert "manage_routing_auto_change_daily" not in rendered
        assert "manage_routing_auto_change_weekly" not in rendered
    for choice, action in (("4", "routing.sourceupdates.report"), ("5", "approve-pending"), ("6", "rollback-latest")):
        run_case("ACTIVE", choice, action, ("--schedule",))
    run_case("ACTIVE", "7", None, ("--schedule",))
    run_case("OFF", "2", "--schedule weekly")
    run_case("OFF", "3", "--schedule daily")
    run_case("UNKNOWN", "2", "routing.sourceupdates.report")
    run_case("UNKNOWN", "3", None)
    print("Routing Sources menu PTY regressions passed.")


if __name__ == "__main__":
    main()
