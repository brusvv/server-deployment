#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
require_root() { [[ "${EUID:-$(id -u)}" == 0 ]] || { echo "Run as root (sudo)." >&2; exit 1; }; }
require_root
[[ -r /dev/tty && -w /dev/tty ]] || { echo "ERROR: interactive terminal required." >&2; exit 1; }
[[ -d "$ROOT_DIR/.git" && -f "$ROOT_DIR/install.sh" ]] || { echo "ERROR: refusing to remove an unrecognized project directory: $ROOT_DIR" >&2; exit 1; }
printf '\nSERVER DEPLOYMENT — SELF REMOVAL\n'
printf 'Project directory: %s\n' "$ROOT_DIR"
printf 'Logs: /var/log/server-deployment\nState: /var/lib/server-deployment\n'
printf 'Backups: /var/backups/server-deployment (will be PRESERVED)\n'
printf '\nInstalled services and Docker data will NOT be touched.\n'
read -r -p "Type REMOVE-SCRIPT to remove only Server Deployment files: " answer </dev/tty
[[ "$answer" == REMOVE-SCRIPT ]] || { echo "Cancelled."; exit 0; }
[[ "$ROOT_DIR" == /opt/server-deployment ]] || {
  printf 'Refusing to remove non-default project path automatically. Remove manually: %s\n' "$ROOT_DIR" >&2
  exit 1
}
rm -rf --one-file-system -- "$ROOT_DIR"
rm -rf --one-file-system -- /var/log/server-deployment /var/lib/server-deployment
echo "Server Deployment files removed. Backups in /var/backups/server-deployment were preserved."
