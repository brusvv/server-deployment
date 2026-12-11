#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"
source "$SD_ROOT/lib/common.sh"
_sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
if [[ -f "$SD_ROOT/config/services.env" ]]; then
  # shellcheck disable=SC1091
  source "$SD_ROOT/config/services.env"
fi
: "${REMNAWAVE_DIR:=/opt/remnawave}"
source "$SD_ROOT/lib/remnawave-users.sh"

header() {
  printf '\n========================================\n%s\n========================================\n' "$1"
}
ok() {
  info "$(_sd_msg "OK: $*" "УСПЕШНО: $*")"
}

require_root
for command_name in docker jq curl date; do
  have "$command_name" || die "$(_sd_msg "Required command not found: $command_name" "Не найдена обязательная команда: $command_name")"
done
docker compose version >/dev/null 2>&1 || die "$(_sd_msg "Docker Compose plugin is required" "Требуется плагин Docker Compose.")"

action="${1:-menu}"
case "$action" in
  migrate) remnawave_users_migrate; exit $? ;;
  audit) remnawave_users_related_audit; exit $? ;;
  menu) ;;
  *) die "$(_sd_msg "Usage: $0 [menu|migrate|audit]" "Использование: $0 [menu|migrate|audit]")" ;;
esac

while true; do
  printf '\n=== Server Deployment — Remnawave ===\n'
  printf '%s\n' "$(_sd_msg "1. Migrate Remnawave users" "1. Перенос пользователей Remnawave")"
  printf '%s\n' "$(_sd_msg "2. Audit related Remnawave data (read-only)" "2. Аудит связанных данных Remnawave (только чтение)")"
  printf '%s\n' "$(_sd_msg "0. Back" "0. Назад")"
  read -e -r -p "$(_ui_prompt_text "$(_sd_msg "Select an action: " "Выбери действие: ")")" choice
  case "$choice" in
    1)
      if ! remnawave_users_migrate; then
        warn "$(_sd_msg "Migration failed or was stopped. Review the log and target Panel." "Перенос завершился с ошибкой или был остановлен. Проверь журнал и целевую панель.")"
      fi
      ;;
    2)
      if ! remnawave_users_related_audit; then
        warn "$(_sd_msg "Audit failed or found blocking inconsistencies." "Аудит завершился с ошибкой или обнаружил блокирующие несоответствия.")"
      fi
      ;;
    0) exit 0 ;;
    *) warn "$(_sd_msg "Unknown menu option." "Неизвестный пункт меню.")" ;;
  esac
done
