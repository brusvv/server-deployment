#!/usr/bin/env python3
"""Behavioral PTY regression for the pinned eGamesAPI installer hand-off."""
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
PIN = "93e6631aae5f7bff28eadfc45faab43150cc22c6"


def prepare(tmp):
    root = tmp / "repo"
    (root / "lib").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "modules").mkdir()
    (root / "bin").mkdir()
    shutil.copy(ROOT / "lib" / "egamesapi-prefill.py", root / "lib" / "egamesapi-prefill.py")
    shutil.copy(ROOT / "lib" / "backup-restore-source-pin.py", root / "lib" / "backup-restore-source-pin.py")
    shutil.copy(ROOT / "lib" / "egamesapi-install-state.sh", root / "lib" / "egamesapi-install-state.sh")
    shutil.copy(ROOT / "lib" / "remnawave_api.py", root / "lib" / "remnawave_api.py")
    shutil.copy(ROOT / "lib" / "remnanode-secret.py", root / "lib" / "remnanode-secret.py")
    (root / "lib" / "dependency_lock_gate.py").write_text("# fixture gate; never invoked by this handoff test\n", encoding="utf-8")
    fake_lock = tmp / "fixture-dependency-lock.json"
    fake_lock.write_text("fixture lock evidence\n", encoding="utf-8")
    (root / "lib" / "egamesapi-digest-admission.py").write_text(
        "#!/usr/bin/env python3\n"
        "import os\n"
        "from pathlib import Path\n"
        "p = Path(os.environ['FAKE_DEPENDENCY_LOCK'])\n"
        "print(p)\n",
        encoding="utf-8",
    )
    (root / "lib" / "common.sh").write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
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
    (root / "checks" / "remnawave-dependency-lock-readback.py").write_text(
        """#!/usr/bin/env python3
import argparse
import os
import pathlib
import sys
parser = argparse.ArgumentParser()
parser.add_argument("--lock", required=True)
parser.add_argument("--evidence-dir", required=True)
args = parser.parse_args()
expected = os.environ.get("FAKE_DEPENDENCY_LOCK", "")
if args.lock != expected or not pathlib.Path(args.lock).is_file():
    sys.exit(2)
if not args.evidence_dir.endswith("/runtime-readback"):
    sys.exit(3)
with open(os.environ["CHECKS_LOG"], "a", encoding="utf-8") as stream:
    stream.write("repo-digest-readback" + chr(10))
""",
        encoding="utf-8",
    )

    module = root / "modules" / "02-remnawave.sh"
    module.write_bytes((ROOT / "modules" / "02-remnawave.sh").read_bytes())
    # The PTY fixture must inspect only its temporary component root, never the
    # host's real /opt/remnawave, /opt/remnanode or /opt/subscription paths.
    module_text = module.read_text(encoding="utf-8")
    module_text = module_text.replace(
        "egamesapi_install_state_check\\n",
        'egamesapi_install_state_check_paths "$EGAMESAPI_FIXTURE_COMPONENT_ROOT"\\n',
        1,
    )
    module.write_text(module_text, encoding="utf-8")

    fake_git = root / "bin" / "git"
    fake_git.write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
printf '%s\\n' "$*" >> "$GIT_CALL_LOG"
[[ "$1" == "-C" ]] || exit 2
work="$2"; shift 2
case "$1" in
 init)
  mkdir -p "$work/src/caddy" "$work/src/nginx" "$work/src/api" "$work/src/lang"
  printf '#!/bin/bash\\ndeclare -gA LANG=()\\n' > "$work/src/lang/en.sh"
  printf '#!/bin/bash\\ndeclare -gA LANG=()\\n' > "$work/src/lang/ru.sh"
  cat > "$work/install_remnawave.sh" <<'INSTALLER'
#!/bin/bash
SCRIPT_VERSION="3.8.4"
SOURCE_REPO="eGamesAPI/remnawave-reverse-proxy"
SOURCE_BRANCH="main"
SOURCE_BASE_URL="https://raw.githubusercontent.com/${SOURCE_REPO}/refs/heads/${SOURCE_BRANCH}"
run_backup_restore() {
    local script_url="https://raw.githubusercontent.com/distillium/remnawave-backup-restore/main/backup-restore.sh"
    local script_file="${HOME}/backup-restore.sh"

    # The script runs as root: it goes ahead only when two independent
    # sources served the same bytes (see download_script_verified).
    if ! download_script_verified "$script_url" "$script_file" "/bin/bash"; then
        rm -f "$script_file"
        echo -e "${COLOR_RED}${LANG[BACKUP_SCRIPT_UNVERIFIED]}${COLOR_RESET}"
        return 1
    fi

    chmod +x "$script_file"
    bash "$script_file"
}
load_language() {
    if [ -f "$LANG_FILE" ]; then
        local saved_lang=$(cat "$LANG_FILE")
    fi
}
set_language() {
     local lang="$1"
     local lang_file="${DIR_REMNAWAVE}lang/${lang}.sh"
     local force_update="${2:-false}"
     if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/lang/${lang}.sh" ]; then
         source "${LOCAL_SRC_DIR}/lang/${lang}.sh"
         return 0
     fi
     if [ "$force_update" = "true" ] || [ ! -f "$lang_file" ]; then
         return 1
     fi
     return 0
}
load_module() {
    local module_name="$1"
    local module_type="${2:-modules}"
    local module_file="${DIR_REMNAWAVE}${module_type}/${module_name}.sh"
    local module_url="${SOURCE_BASE_URL}/src/${module_type}/${module_name}.sh"
    local force_update="${3:-false}"
    if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh" ]; then
        source "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh"
        return 0
    fi
    if [ "$force_update" = "true" ] || [ ! -f "$module_file" ]; then
        return 1
    fi
    return 0
}
reading() {
    read -rp " $(question "$1")" "$2"
}
# Web server selection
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
choose_reinstall_type() {
    case $REINSTALL_OPTION in
        1|2|3|4)
                if [[ "$confirm" == "y" || "$confirm" == "Y" ]]; then
                    reinstall_remnawave
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
                fi
                ;;
        5)
                if [[ "$confirm" == "y" || "$confirm" == "Y" ]]; then
                    reinstall_subscription
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
                fi
                ;;
    esac
}
[[ -s "${SERVER_DEPLOYMENT_DEPENDENCY_LOCK:-}" ]] || exit 81
[[ "${SERVER_DEPLOYMENT_COMPOSE_GATE:-}" == "${SD_ROOT}/lib/dependency_lock_gate.py" ]] || exit 82
[[ "${SERVER_DEPLOYMENT_MANAGED_INSTALL:-}" == "1" ]] || exit 83
printf 'EGAMESAPI_HANDOFF_TTY_MARKER\\n'
if [[ -t 1 ]]; then printf 'tty' > "$HANDOFF_RESULT"; else printf 'not-tty' > "$HANDOFF_RESULT"; fi
exit "${FAKE_INSTALLER_EXIT:-0}"
INSTALLER
  cat > "$work/src/api/remnawave_api.sh" <<'API'
get_public_key() {
    sed -i "s|SECRET_KEY=\\\"PUBLIC KEY FROM REMNAWAVE-PANEL\\\"|SECRET_KEY=\\\"$pubkey\\\"|g" "$target_dir/docker-compose.yml"
}
API
  for backend in caddy nginx; do
   cat > "$work/src/$backend/install_panel_node.sh" <<'MODULE'
install_panel_node() {
    local domain_url="127.0.0.1:3000" token="admin.jwt" target_dir="/opt/remnawave"
    reading "Panel domain" PANEL_DOMAIN
    reading "Subscription domain" SUB_DOMAIN
    reading "Node domain" SELFSTEAL_DOMAIN
    # Create API token for subscription page
    create_api_token "$domain_url" "$token" "$target_dir"
}
MODULE
  done
  for module in install_panel.sh install_node.sh install_sub.sh; do
    printf '#!/usr/bin/env bash\\n: \\n' > "$work/src/nginx/$module"
  done
  mkdir -p "$work/src/modules"
  printf '#!/usr/bin/env bash\\n: \\n' > "$work/src/modules/tinyauth.sh"
  ;;
 rev-parse)
  case "${2:-}" in
   "HEAD^{tree}") printf '%s\\n' "1d489eea6bbcc9744896c0f40436302b7c829ab8" ;;
   HEAD) printf '%s\\n' "93e6631aae5f7bff28eadfc45faab43150cc22c6" ;;
   *) exit 2 ;;
  esac
  ;;
 remote|checkout) : ;;
 fetch) [[ "$*" == *"93e6631aae5f7bff28eadfc45faab43150cc22c6"* ]] || exit 3 ;;
 *) exit 2 ;;
esac
""", encoding="utf-8")
    fake_git.chmod(0o755)

    fake_docker = root / "bin" / "docker"
    fake_docker.write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
case "${1:-}" in
  info)
    [[ "${FAKE_DOCKER_INFO_STATUS:-0}" == "0" ]]
    ;;
  ps)
    [[ "${2:-}" == "-a" ]] || exit 2
    printf '%s\n' "${FAKE_DOCKER_CONTAINERS:-}"
    ;;
  volume)
    [[ "${2:-}" == "ls" ]] || exit 2
    printf '%s\n' "${FAKE_DOCKER_VOLUMES:-}"
    [[ "${FAKE_DOCKER_VOLUME_STATUS:-0}" == "0" ]] || exit 1
    ;;
  *)
    exit 2
    ;;
esac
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
            EGAMESAPI_FIXTURE_COMPONENT_ROOT=str(tmp / "fixture-components"),
            SD_MODE="run",
            SD_DRY_RUN="0",
            SD_ASSUME_YES="1",
            HANDOFF_RESULT=str(result_file),
            FAKE_DEPENDENCY_LOCK=str(tmp / "fixture-dependency-lock.json"),
            GIT_CALL_LOG=str(tmp / "git-calls.log"),
            CHECKS_LOG=str(tmp / "checks.log"),
            FAKE_INSTALLER_EXIT="0",
            TEST_CONFIRM="yes",
            SD_LANGUAGE="ru",
            PANEL_DOMAIN="panel.example.com",
            SUB_DOMAIN="sub.example.com",
            SELFSTEAL_DOMAIN="node.example.com",
            PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""),
        )

        # Stopped containers are state evidence: the guard runs before the
        # upstream Git checkout and before invoking its installer.
        git_log = tmp / "git-calls.log"
        env["FAKE_DOCKER_CONTAINERS"] = "remnawave-db"
        blocked_status, blocked_output = run_pty(module, env)
        assert blocked_status == 20, blocked_output
        assert "RECOVERY_REQUIRED" in blocked_output, blocked_output
        assert "container:remnawave-db" in blocked_output, blocked_output
        assert "Automatic resume is not implemented" in blocked_output, blocked_output
        assert not git_log.exists(), "upstream source retrieval started despite existing stopped container"
        assert not (tmp / "checks.log").exists(), "post-install checks ran for blocked existing state"

        # A retained Compose volume blocks a retry even when no container exists.
        env["FAKE_DOCKER_CONTAINERS"] = ""
        env["FAKE_DOCKER_VOLUMES"] = "remnawave_db_data"
        volume_status, volume_output = run_pty(module, env)
        assert volume_status == 20, volume_output
        assert "volume:remnawave_db_data" in volume_output, volume_output
        assert not git_log.exists(), "upstream source retrieval started despite an existing data volume"

        # A failed volume inventory is UNKNOWN and blocks before upstream retrieval.
        env["FAKE_DOCKER_INFO_STATUS"] = "0"
        env["FAKE_DOCKER_VOLUME_STATUS"] = "1"
        volume_inventory_status, volume_inventory_output = run_pty(module, env)
        assert volume_inventory_status == 20, volume_inventory_output
        assert "Docker volume inventory failed" in volume_inventory_output, volume_inventory_output
        assert not git_log.exists(), "upstream source retrieval started after volume inventory failed"
        env["FAKE_DOCKER_VOLUME_STATUS"] = "0"

        # An unavailable daemon is UNKNOWN, not a clean host. Fail closed.
        env["FAKE_DOCKER_VOLUMES"] = ""
        env["FAKE_DOCKER_INFO_STATUS"] = "1"
        unknown_status, unknown_output = run_pty(module, env)
        assert unknown_status == 20, unknown_output
        assert "Docker is installed but its daemon cannot be queried" in unknown_output, unknown_output
        assert not git_log.exists(), "upstream source retrieval started when Docker inventory was unavailable"

        env["FAKE_DOCKER_INFO_STATUS"] = "0"
        env["FAKE_DOCKER_CONTAINERS"] = ""

        status, output = run_pty(module, env)
        assert status == 0, output
        assert "EGAMESAPI_HANDOFF_TTY_MARKER" in output, output
        assert result_file.read_text(encoding="utf-8") == "tty"
        checks_log = tmp / "checks.log"
        assert checks_log.read_text(encoding="utf-8").splitlines() == [
            "container-audit",
            "repo-digest-readback",
            "nginx-hardening",
        ]

        # A failed external installer must propagate its exit code and skip post-install checks.
        result_file.unlink()
        checks_log.unlink()
        env["FAKE_INSTALLER_EXIT"] = "37"
        failed_status, failed_output = run_pty(module, env)
        assert failed_status == 37, failed_output
        assert "завершился с кодом 37" in failed_output, failed_output
        assert not checks_log.exists(), "post-install audits ran after the external installer failed"
        result_file.unlink()

        # Declining the mandatory stage must stop before retrieving the external installer.
        git_log = tmp / "git-calls.log"
        git_log.unlink()
        env["TEST_CONFIRM"] = "no"
        declined = subprocess.run(
            ["bash", str(module)], env=env, text=True, capture_output=True, check=False
        )
        assert declined.returncode != 0, declined.stdout + declined.stderr
        assert "Установка eGamesAPI не подтверждена" in declined.stderr, declined.stderr
        assert not git_log.exists(), "eGamesAPI source retrieval started after operator decline"

        env["TEST_CONFIRM"] = "yes"
        env["FAKE_INSTALLER_EXIT"] = "0"
        # Captured pipes do not detach the child from an interactive SSH
        # session. Start a new session so /dev/tty is genuinely unavailable.
        no_tty = subprocess.run(
            ["bash", str(module)], env=env, text=True, capture_output=True,
            check=False, start_new_session=True
        )
        assert no_tty.returncode != 0, no_tty.stdout + no_tty.stderr
        assert "требуется управляющий терминал" in no_tty.stderr, no_tty.stderr
        assert not result_file.exists(), "eGamesAPI installer ran without a controlling TTY"

    print("eGamesAPI TTY hand-off behavioral tests passed.")


if __name__ == "__main__":
    main()
