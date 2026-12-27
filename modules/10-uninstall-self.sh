#!/usr/bin/env bash
set -Eeuo pipefail
if [[ -n "${SD_ROOT:-}" ]]; then
  ROOT_DIR="$SD_ROOT"
else
  SOURCE_DIR="${BASH_SOURCE[0]%/*}"
  [[ "$SOURCE_DIR" != "${BASH_SOURCE[0]}" ]] || SOURCE_DIR="."
  ROOT_DIR="$(cd -- "$SOURCE_DIR/.." && pwd -P)"
fi

# This entrypoint runs as root. Do not load any project-controlled shell code
# until both privilege and the only permitted project root are established.
if [[ "${EUID:-1}" != 0 ]]; then
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
    printf '%s\n' "ОШИБКА: запусти команду от root (через sudo)." >&2
  else
    printf '%s\n' "ERROR: run this command as root (through sudo)." >&2
  fi
  exit 1
fi
[[ "$ROOT_DIR" == "/opt/server-deployment" ]] || {
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
    printf 'ОШИБКА: отказ от нестандартного каталога проекта до загрузки shell-кода: %s\n' "$ROOT_DIR" >&2
  else
    printf 'ERROR: refusing non-default project path before loading project code: %s\n' "$ROOT_DIR" >&2
  fi
  exit 1
}

# The textual canonical path is not sufficient if one of its bootstrap
# components is a symlink. Reject those components before sourcing helpers.
# Never inherit a caller-controlled command search path into a privileged
# self-removal. This is established before stat, source, mount checks or rm.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
[[ -x /usr/bin/stat ]] || {
  printf '%s\n' "ERROR: trusted /usr/bin/stat is unavailable; refusing automatic removal." >&2
  exit 1
}

_sd_check_bootstrap_path() {
  local target="$1" kind="$2" metadata owner mode links permission_bits
  [[ ! -L "$target" ]] || return 1
  [[ -e "$target" ]] || return 1
  metadata="$(/usr/bin/stat -c '%u %a %h' -- "$target" 2>/dev/null)" || return 1
  read -r owner mode links <<< "$metadata"
  [[ "$owner" == "0" && "$mode" =~ ^[0-7]{3,4}$ ]] || return 1
  permission_bits=$((8#$mode))
  (( (permission_bits & 0022) == 0 )) || return 1
  (( (permission_bits & 07000) == 0 )) || return 1
  case "$kind" in
    directory) [[ -d "$target" ]] ;;
    file) [[ -f "$target" && "$links" == "1" ]] ;;
    *) return 1 ;;
  esac
}

_sd_refuse_untrusted_bootstrap() {
  printf 'ERROR: refusing bootstrap path with untrusted owner/permissions: %s\n' "$1" >&2
  exit 1
}

# Check every component that can influence privileged shell execution. The
# config file is checked before either project helper is sourced.
for bootstrap_path in /opt /opt/server-deployment /opt/server-deployment/lib /opt/server-deployment/lib/common.sh /opt/server-deployment/config /opt/server-deployment/config/services.env; do
  [[ ! -L "$bootstrap_path" ]] || {
    printf 'ERROR: refusing symlinked bootstrap path before loading project code: %s\n' "$bootstrap_path" >&2
    exit 1
  }
done

_sd_check_bootstrap_path /opt directory || _sd_refuse_untrusted_bootstrap /opt
_sd_check_bootstrap_path /opt/server-deployment directory || _sd_refuse_untrusted_bootstrap /opt/server-deployment
_sd_check_bootstrap_path /opt/server-deployment/lib directory || _sd_refuse_untrusted_bootstrap /opt/server-deployment/lib
_sd_check_bootstrap_path /opt/server-deployment/lib/common.sh file || _sd_refuse_untrusted_bootstrap /opt/server-deployment/lib/common.sh
if [[ -e /opt/server-deployment/config ]]; then
  _sd_check_bootstrap_path /opt/server-deployment/config directory || _sd_refuse_untrusted_bootstrap /opt/server-deployment/config
fi
if [[ -e /opt/server-deployment/config/services.env ]]; then
  _sd_check_bootstrap_path /opt/server-deployment/config/services.env file || _sd_refuse_untrusted_bootstrap /opt/server-deployment/config/services.env
fi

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
  printf '%s\n' "$(_sd_msg "ERROR: refusing automatic removal of non-canonical STATE_DIR: $STATE_DIR" "ОШИБКА: автоматическое удаление нестандартного STATE_DIR запрещено: $STATE_DIR")" >&2
  exit 1
}
# Reject symlinked path components, root mount points and nested mounts before
# prompting. --one-file-system does not catch same-device bind mounts, so
# enumerate the kernel mount table below each recursive deletion root.
[[ -x /usr/bin/mountpoint ]] || {
  printf '%s\n' "$(_sd_msg "ERROR: mountpoint verification is required; refusing automatic removal." "ОШИБКА: для удаления требуется проверка mountpoint; автоматическое удаление запрещено.")" >&2
  exit 1
}
[[ -x /usr/bin/findmnt ]] || {
  printf '%s\n' "$(_sd_msg "ERROR: findmnt is required to verify nested mounts; refusing automatic removal." "ОШИБКА: для проверки вложенных точек монтирования требуется findmnt; автоматическое удаление запрещено.")" >&2
  exit 1
}
verify_removal_paths() {
  local protected_path removal_root mount_targets mount_target
  for protected_path in /var /var/lib /var/log /var/log/server-deployment /opt /opt/server-deployment; do
    [[ ! -L "$protected_path" ]] || {
      printf '%s\n' "$(_sd_msg "ERROR: refusing removal through symlink path: $protected_path" "ОШИБКА: отказ от удаления через символьную ссылку: $protected_path")" >&2
      return 1
    }
    if [[ -e "$protected_path" ]] && /usr/bin/mountpoint -q -- "$protected_path"; then
      printf '%s\n' "$(_sd_msg "ERROR: refusing to remove a mount point: $protected_path" "ОШИБКА: отказ удалять точку монтирования: $protected_path")" >&2
      return 1
    fi
  done

  for removal_root in "$ROOT_DIR" /var/log/server-deployment; do
    [[ -e "$removal_root" ]] || continue
    if ! mount_targets="$(/usr/bin/findmnt --kernel=mountinfo --submounts --noheadings --raw --output TARGET --target "$removal_root" 2>/dev/null)"; then
      printf '%s\n' "$(_sd_msg "ERROR: unable to enumerate nested mounts below $removal_root; refusing automatic removal." "ОШИБКА: не удалось проверить вложенные точки монтирования под $removal_root; автоматическое удаление запрещено.")" >&2
      return 1
    fi
    if [[ -z "$mount_targets" ]]; then
      printf '%s\n' "$(_sd_msg "ERROR: mount inventory returned no targets below $removal_root; refusing automatic removal." "ОШИБКА: проверка точек монтирования не вернула ни одного пути под $removal_root; автоматическое удаление запрещено.")" >&2
      return 1
    fi
    while IFS= read -r mount_target; do
      [[ -n "$mount_target" ]] || continue
      case "$mount_target" in
        "$removal_root"/*)
          printf '%s\n' "$(_sd_msg "ERROR: nested mount point detected below removal root: $mount_target" "ОШИБКА: обнаружена вложенная точка монтирования внутри удаляемого каталога: $mount_target")" >&2
          return 1
          ;;
      esac
    done <<< "$mount_targets"
  done
}
verify_removal_paths || exit 1
[[ -r /dev/tty && -w /dev/tty ]] || { printf '%s\n' "$(_sd_msg "ERROR: interactive terminal required." "ОШИБКА: требуется интерактивный терминал.")" >&2; exit 1; }
[[ -d "$ROOT_DIR/.git" && -f "$ROOT_DIR/install.sh" ]] || { printf '%s\n' "$(_sd_msg "ERROR: refusing to remove an unrecognized project directory: $ROOT_DIR" "ОШИБКА: отказ удалять каталог, не распознанный как каталог проекта: $ROOT_DIR")" >&2; exit 1; }
if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  printf '\nSERVER DEPLOYMENT — УДАЛЕНИЕ ФАЙЛОВ ПРОЕКТА\n'
  printf 'Каталог проекта: %s\n' "$ROOT_DIR"
  printf 'Журналы: /var/log/server-deployment\nСостояние: %s (будет СОХРАНЕНО вместе с журналами транзакций и API-данными)\n' "$STATE_DIR"
  printf 'Резервные копии: /var/backups/server-deployment (БУДУТ СОХРАНЕНЫ)\n'
  printf '\nДанные STATE_DIR и журналы транзакций будут СОХРАНЕНЫ. Установленные службы и данные Docker НЕ будут затронуты.\n'
  read -e -r -p "$(_ui_prompt_text "Введи точное слово DELETE, чтобы удалить только файлы Server Deployment: ")" answer </dev/tty
else
  printf '\nSERVER DEPLOYMENT — SELF REMOVAL\n'
  printf 'Project directory: %s\n' "$ROOT_DIR"
  printf 'Logs: /var/log/server-deployment\nState: %s (will be PRESERVED, including transaction journals and API data)\n' "$STATE_DIR"
  printf 'Backups: /var/backups/server-deployment (will be PRESERVED)\n'
  printf '\nState data and transaction journals will be PRESERVED. Installed services and Docker data will NOT be touched.\n'
  read -e -r -p "$(_ui_prompt_text "Type the exact word DELETE to remove only Server Deployment files: ")" answer </dev/tty
fi
[[ "$answer" == DELETE ]] || { printf '%s\n' "$(_sd_msg "Cancelled." "Отменено.")"; exit 0; }
[[ "$ROOT_DIR" == /opt/server-deployment ]] || {
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf 'Отказ автоматически удалять нестандартный каталог проекта. Удали его вручную: %s\n' "$ROOT_DIR" >&2
  else printf 'Refusing to remove non-default project path automatically. Remove manually: %s\n' "$ROOT_DIR" >&2; fi
  exit 1
}
# Revalidate after the interactive prompt; do not rely on the earlier scan.
verify_removal_paths || exit 1
/usr/bin/rm -rf --one-file-system -- "$ROOT_DIR"
/usr/bin/rm -rf --one-file-system -- /var/log/server-deployment
printf '%s\n' "$(_sd_msg "Project files and logs removed. STATE_DIR and backups were preserved for manual review." "Файлы проекта и журналы удалены. STATE_DIR и резервные копии сохранены для ручной проверки.")"
