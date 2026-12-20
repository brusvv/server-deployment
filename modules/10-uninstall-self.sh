#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
export SD_ROOT="$ROOT_DIR"
source "$ROOT_DIR/lib/common.sh"
_sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
require_root() { [[ "${EUID:-$(id -u)}" == 0 ]] || { printf '%s\n' "$(_sd_msg "Run as root (sudo)." "Запусти команду от root (через sudo).")" >&2; exit 1; }; }
require_root
if [[ -f "$ROOT_DIR/config/services.env" && ! -L "$ROOT_DIR/config/services.env" ]]; then
  # The project config is operator-owned and is the source of the runtime state path.
  set -a
  # shellcheck disable=SC1091
  source "$ROOT_DIR/config/services.env"
  set +a
fi
STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"
# Self-removal is intentionally narrower than ordinary configuration: only the
# canonical project state directory may be deleted. A custom path is preserved
# for manual review instead of being treated as an authorized recursive target.
[[ "$STATE_DIR" == "/var/lib/server-deployment" ]] || {
  printf '%s\\n' "$(_sd_msg "ERROR: refusing automatic removal of non-canonical STATE_DIR: $STATE_DIR" "ОШИБКА: автоматическое удаление нестандартного STATE_DIR запрещено: $STATE_DIR")" >&2
  exit 1
}
# Reject symlinked path components and mount points before prompting.
command -v mountpoint >/dev/null 2>&1 || {
  printf '%s\\n' "$(_sd_msg "ERROR: mountpoint verification is required; refusing automatic removal." "ОШИБКА: для удаления требуется проверка mountpoint; автоматическое удаление запрещено.")" >&2
  exit 1
}
for protected_path in /var /var/lib /var/lib/server-deployment /var/log /var/log/server-deployment /opt /opt/server-deployment; do
  [[ ! -L "$protected_path" ]] || {
    printf '%s\\n' "$(_sd_msg "ERROR: refusing removal through symlink path: $protected_path" "ОШИБКА: отказ от удаления через символьную ссылку: $protected_path")" >&2
    exit 1
  }
  if [[ -e "$protected_path" ]] && mountpoint -q -- "$protected_path"; then
    printf '%s\\n' "$(_sd_msg "ERROR: refusing to remove a mount point: $protected_path" "ОШИБКА: отказ удалять точку монтирования: $protected_path")" >&2
    exit 1
  fi
done
[[ -r /dev/tty && -w /dev/tty ]] || { printf '%s\n' "$(_sd_msg "ERROR: interactive terminal required." "ОШИБКА: требуется интерактивный терминал.")" >&2; exit 1; }
[[ -d "$ROOT_DIR/.git" && -f "$ROOT_DIR/install.sh" ]] || { printf '%s\n' "$(_sd_msg "ERROR: refusing to remove an unrecognized project directory: $ROOT_DIR" "ОШИБКА: отказ удалять каталог, не распознанный как каталог проекта: $ROOT_DIR")" >&2; exit 1; }
if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  printf '\nSERVER DEPLOYMENT — УДАЛЕНИЕ ФАЙЛОВ ПРОЕКТА\n'
  printf 'Каталог проекта: %s\n' "$ROOT_DIR"
  printf 'Журналы: /var/log/server-deployment\nСостояние: %s (включая WARP и общий API-токен Remnawave)\n' "$STATE_DIR"
  printf 'Резервные копии: /var/backups/server-deployment (БУДУТ СОХРАНЕНЫ)\n'
  printf '\nУстановленные службы и данные Docker НЕ будут затронуты.\n'
  read -e -r -p "$(_ui_prompt_text "Введи точное слово DELETE, чтобы удалить только файлы Server Deployment: ")" answer </dev/tty
else
  printf '\nSERVER DEPLOYMENT — SELF REMOVAL\n'
  printf 'Project directory: %s\n' "$ROOT_DIR"
  printf 'Logs: /var/log/server-deployment\nState: %s (including WARP and shared Remnawave API credentials)\n' "$STATE_DIR"
  printf 'Backups: /var/backups/server-deployment (will be PRESERVED)\n'
  printf '\nInstalled services and Docker data will NOT be touched.\n'
  read -e -r -p "$(_ui_prompt_text "Type the exact word DELETE to remove only Server Deployment files: ")" answer </dev/tty
fi
[[ "$answer" == DELETE ]] || { printf '%s\n' "$(_sd_msg "Cancelled." "Отменено.")"; exit 0; }
[[ "$ROOT_DIR" == /opt/server-deployment ]] || {
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf 'Отказ автоматически удалять нестандартный каталог проекта. Удали его вручную: %s\n' "$ROOT_DIR" >&2
  else printf 'Refusing to remove non-default project path automatically. Remove manually: %s\n' "$ROOT_DIR" >&2; fi
  exit 1
}
rm -rf --one-file-system -- "$ROOT_DIR"
rm -rf --one-file-system -- /var/log/server-deployment "$STATE_DIR"
printf '%s\n' "$(_sd_msg "Server Deployment files removed. Backups in /var/backups/server-deployment were preserved." "Файлы Server Deployment удалены. Резервные копии в /var/backups/server-deployment сохранены.")"
