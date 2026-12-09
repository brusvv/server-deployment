#!/usr/bin/env python3
"""Behavioral PTY regression for the latest-resolved eGamesAPI installer hand-off."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESOLVED_COMMIT = "93e6631aae5f7bff28eadfc45faab43150cc22c6"


def prepare(tmp):
    root = tmp / "repo"
    (root / "lib").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "modules").mkdir()
    (root / "bin").mkdir()
    shutil.copy(ROOT / "lib" / "egamesapi-prefill.py", root / "lib" / "egamesapi-prefill.py")
    (root / "lib" / "common.sh").write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
_ui_color() { printf '%s' "$2"; }
_ui_heading() { printf 'HEADING: %s\\n' "$*"; }
_ui_step() { shift; printf 'STEP: %s\\n' "$*"; }
_ui_status() { shift; printf 'STATUS: %s\\n' "$*"; }
_ui_note() { shift; printf 'NOTE: %s\\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }
confirm() { [[ "${TEST_CONFIRM:-yes}" == yes ]]; }
""", encoding="utf-8")
    (root / "checks" / "remnawave-container-audit.sh").write_text(
        "#!/usr/bin/env bash\nprintf 'container-audit\\n' >> \"$CHECKS_LOG\"\n",
        encoding="utf-8",
    )
    (root / "checks" / "remnawave-nginx-hardening.sh").write_text(
        "#!/usr/bin/env bash\nprintf 'nginx-hardening\\n' >> \"$CHECKS_LOG\"\n",
        encoding="utf-8",
    )
    module = root / "modules" / "02-remnawave.sh"
    module.write_bytes((ROOT / "modules" / "02-remnawave.sh").read_bytes())

    fake_git = root / "bin" / "git"
    fake_git.write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\\n' "$*" >> "$GIT_CALL_LOG"
[[ "$1" == "-C" ]] || exit 2
work="$2"; shift 2
case "$1" in
 init)
  mkdir -p "$work/src/caddy" "$work/src/nginx"
  cat > "$work/install_remnawave.sh" <<'INSTALLER'
#!/bin/bash
SCRIPT_VERSION="9.9.9"
load_language() {
    if [ -f "$LANG_FILE" ]; then
        local saved_lang=$(cat "$LANG_FILE")
    fi
}
reading() {
    read -rp " $(question "$1")" "$2"
}
show_webserver_select() {
    echo -e ""
    echo -e "${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}1. Nginx${COLOR_RESET}"
    echo -e "${COLOR_YELLOW}2. Caddy${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}0. ${LANG[EXIT]}${COLOR_RESET}"
    echo -e ""
    reading "${LANG[SELECT_WEBSERVER_PROMPT]}" WEBSERVER_OPTION
}
printf 'EGAMESAPI_HANDOFF_TTY_MARKER\\n'
if [[ -t 1 ]]; then printf 'tty' > "$HANDOFF_RESULT"; else printf 'not-tty' > "$HANDOFF_RESULT"; fi
exit "${FAKE_INSTALLER_EXIT:-0}"
INSTALLER
  for backend in caddy nginx; do
   cat > "$work/src/$backend/install_panel_node.sh" <<'MODULE'
install_panel_node() {
    reading "Panel domain" PANEL_DOMAIN
    reading "Subscription domain" SUB_DOMAIN
    reading "Node domain" SELFSTEAL_DOMAIN
}
MODULE
  done
  ;;
 rev-parse) printf '%s\\n' "93e6631aae5f7bff28eadfc45faab43150cc22c6" ;;
 remote|checkout) : ;;
 fetch) [[ "$*" == *"refs/heads/main"* ]] || exit 3 ;;
 *) exit 2 ;;
esac
""", encoding="utf-8")
    fake_git.chmod(0o755)

    fake_docker = root / "bin" / "docker"
    fake_docker.write_text("""#!/usr/bin/env bash
if [[ "$1" == inspect && "$2" == --format ]]; then
  printf '%s\\n' 'remnawave/backend:latest|sha256:container-id'
elif [[ "$1" == image && "$2" == inspect ]]; then
  printf '%s\\n' '["registry.example/remnawave@sha256:deadbeef"]'
else
  exit 0
fi
""", encoding="utf-8")
    fake_docker.chmod(0o755)
    return root, module


def run_pty(module, env):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(module)], env)
    output = bytearray()
    deadline = time.monotonic() + 12
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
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
    if status is None:
        os.kill(pid, 9)
        _, status = os.waitpid(pid, 0)
        raise AssertionError("eGamesAPI PTY hand-off timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")


def main():
    with tempfile.TemporaryDirectory(prefix="egamesapi-tty-handoff-") as directory:
        tmp = pathlib.Path(directory)
        root, module = prepare(tmp)
        result_file = tmp / "handoff-result"
        env = os.environ.copy()
        env.update(
            SD_ROOT=str(root),
            SD_MODE="run",
            SD_DRY_RUN="0",
            SD_ASSUME_YES="1",
            HANDOFF_RESULT=str(result_file),
            GIT_CALL_LOG=str(tmp / "git-calls.log"),
            CHECKS_LOG=str(tmp / "checks.log"),
            STATE_DIR=str(tmp / "state"),
            FAKE_INSTALLER_EXIT="0",
            TEST_CONFIRM="yes",
            SD_LANGUAGE="ru",
            PANEL_DOMAIN="panel.example.com",
            SUB_DOMAIN="sub.example.com",
            SELFSTEAL_DOMAIN="node.example.com",
            PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""),
        )
        # Check-only must not fetch upstream or execute the third-party installer.
        check_env = env.copy()
        check_env["SD_MODE"] = "check"
        check_only = subprocess.run(
            ["bash", str(module)], env=check_env, text=True, capture_output=True, check=False
        )
        assert check_only.returncode == 0, check_only.stdout + check_only.stderr
        assert "no eGamesAPI source was fetched" in check_only.stderr
        assert not (tmp / "git-calls.log").exists()
        assert not result_file.exists()

        status, output = run_pty(module, env)
        assert status == 0, output
        assert "EGAMESAPI_HANDOFF_TTY_MARKER" in output, output
        assert result_file.read_text(encoding="utf-8") == "tty"
        import json
        manifest_path = tmp / "state" / "components" / "egamesapi.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["stage_status"] == "verified", manifest
        assert manifest["installer_version"] == "9.9.9", manifest
        assert manifest["source_branch"] == "main", manifest
        assert manifest["source_commit"] == RESOLVED_COMMIT, manifest
        assert manifest["containers"]["remnawave"]["image_id"] == "sha256:container-id", manifest
        checks_log = tmp / "checks.log"
        assert checks_log.read_text(encoding="utf-8").splitlines() == [
            "container-audit",
            "nginx-hardening",
        ]

        # A failed external installer must propagate its exit code and skip post-install checks.
        result_file.unlink()
        checks_log.unlink()
        env["FAKE_INSTALLER_EXIT"] = "37"
        failed_status, failed_output = run_pty(module, env)
        assert failed_status == 37, failed_output
        assert "failed with exit code 37" in failed_output, failed_output
        assert not checks_log.exists(), "post-install audits ran after the external installer failed"
        result_file.unlink()

        # The latest source is resolved before confirmation so its version can be shown;
        # declining must still prevent installer execution and state mutation.
        git_log = tmp / "git-calls.log"
        git_log.unlink()
        manifest_path.unlink()
        env["TEST_CONFIRM"] = "no"
        declined = subprocess.run(
            ["bash", str(module)], env=env, text=True, capture_output=True, check=False
        )
        assert declined.returncode != 0, declined.stdout + declined.stderr
        assert "Установка eGamesAPI не подтверждена" in declined.stderr, declined.stderr
        assert git_log.exists(), "latest upstream version was not resolved before confirmation"
        git_calls = git_log.read_text(encoding="utf-8")
        assert "refs/heads/main" in git_calls, git_calls
        assert not result_file.exists(), "eGamesAPI installer ran after operator decline"
        assert not manifest_path.exists(), "install state was recorded after operator decline"

        env["TEST_CONFIRM"] = "yes"
        env["FAKE_INSTALLER_EXIT"] = "0"
        # Captured pipes do not detach the child from an interactive SSH
        # session. Start a new session so /dev/tty is genuinely unavailable.
        no_tty = subprocess.run(
            ["bash", str(module)], env=env, text=True, capture_output=True,
            check=False, start_new_session=True
        )
        assert no_tty.returncode != 0, no_tty.stdout + no_tty.stderr
        assert "requires a controlling TTY" in no_tty.stderr, no_tty.stderr
        assert not result_file.exists(), "eGamesAPI installer ran without a controlling TTY"

    print("eGamesAPI TTY hand-off behavioral tests passed.")


if __name__ == "__main__":
    main()
