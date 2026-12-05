#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
require_root() { [[ "${EUID:-$(id -u)}" == 0 ]] || { echo "Run as root (sudo)." >&2; exit 1; }; }
require_root
if [[ -f "$ROOT_DIR/config/services.env" && ! -L "$ROOT_DIR/config/services.env" ]]; then
  # The project config is operator-owned and is the source of the runtime state path.
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/config/services.env"
  set +a
fi
STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"
[[ "$STATE_DIR" == /* && "$STATE_DIR" != "/" ]] || { echo "ERROR: refusing unsafe STATE_DIR: $STATE_DIR" >&2; exit 1; }
case "/$STATE_DIR/" in */../*) echo "ERROR: STATE_DIR must not contain parent traversal." >&2; exit 1;; esac
[[ "$STATE_DIR" != "/var/lib" && "$STATE_DIR" != "/var" && "$STATE_DIR" != "/usr" && "$STATE_DIR" != "/etc" ]] || {
  echo "ERROR: refusing to remove a shared system directory: $STATE_DIR" >&2
  exit 1
}
[[ -r /dev/tty && -w /dev/tty ]] || { echo "ERROR: interactive terminal required." >&2; exit 1; }
[[ -d "$ROOT_DIR/.git" && -f "$ROOT_DIR/install.sh" ]] || { echo "ERROR: refusing to remove an unrecognized project directory: $ROOT_DIR" >&2; exit 1; }
printf '\nSERVER DEPLOYMENT — SELF REMOVAL\n'
printf 'Project directory: %s\n' "$ROOT_DIR"
printf 'Logs: /var/log/server-deployment\nState: %s (including WARP and shared Remnawave API credentials)\n' "$STATE_DIR"
printf 'Backups: /var/backups/server-deployment (will be PRESERVED)\n'
printf '\nInstalled services and Docker data will NOT be touched.\n'
read -r -p "Type DELETE to remove only Server Deployment files: " answer </dev/tty
[[ "$answer" == DELETE ]] || { echo "Cancelled."; exit 0; }
[[ "$ROOT_DIR" == /opt/server-deployment ]] || {
  printf 'Refusing to remove non-default project path automatically. Remove manually: %s\n' "$ROOT_DIR" >&2
  exit 1
}
rm -rf --one-file-system -- "$ROOT_DIR"
rm -rf --one-file-system -- /var/log/server-deployment "$STATE_DIR"
echo "Server Deployment files removed. Backups in /var/backups/server-deployment were preserved."
