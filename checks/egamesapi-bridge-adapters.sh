#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
MODE=""
CONFIG_FILE=""
MODULE=""

_ui() {
  local english="$1" russian="$2"
  if [[ "\${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$russian"; else printf '%s' "$english"; fi
}

usage() {
  printf '%s\n' \
    "$(_ui 'Usage:' 'Использование:')" \
    '  bash checks/egamesapi-bridge-adapters.sh --check --config-file /absolute/path/config/ports.env --module /absolute/path/server_routing.sh' \
    '  sudo bash checks/egamesapi-bridge-adapters.sh --apply --config-file /absolute/path/config/ports.env --module /absolute/path/server_routing.sh' \
    '' \
    "$(_ui '--check validates both adapter patches on a temporary copy only.' '--check проверяет оба адаптера только на временной копии.')" \
    "$(_ui '--apply asks for the exact word APPLY, then applies both patches in order.' '--apply запрашивает точное слово APPLY, затем последовательно применяет оба патча.')"
}

die() { printf '%s: %s\n' "$(_ui 'ERROR' 'ОШИБКА')" "$*" >&2; exit 1; }

while (($#)); do
  case "$1" in
    --check|--apply)
      [[ -z "$MODE" ]] || die "$(_ui 'Choose exactly one of --check or --apply.' 'Выберите только один режим: --check или --apply.')"
      MODE="${1#--}"
      ;;
    --config-file)
      shift
      (($#)) || die "$(_ui '--config-file requires a path.' 'Для --config-file необходимо указать путь.')"
      CONFIG_FILE="$1"
      ;;
    --module)
      shift
      (($#)) || die "$(_ui '--module requires a path.' 'Для --module необходимо указать путь.')"
      MODULE="$1"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "$(_ui 'Unknown argument: $1' 'Неизвестный аргумент: $1')"
      ;;
  esac
  shift
done

[[ -n "$MODE" ]] || die "$(_ui 'Select --check or --apply.' 'Выберите режим --check или --apply.')"
[[ "$CONFIG_FILE" = /* ]] || die "$(_ui '--config-file must be an absolute path.' '--config-file должен содержать абсолютный путь.')"
[[ "$MODULE" = /* ]] || die "$(_ui '--module must be an absolute path.' '--module должен содержать абсолютный путь.')"
[[ -f "$CONFIG_FILE" && ! -L "$CONFIG_FILE" ]] || die "$(_ui 'Config file missing, not regular, or a symlink: $CONFIG_FILE' 'Файл конфигурации отсутствует, не является обычным файлом или является symlink: $CONFIG_FILE')"
[[ -f "$MODULE" && ! -L "$MODULE" ]] || die "$(_ui 'eGamesAPI module missing, not regular, or a symlink: $MODULE' 'Модуль eGamesAPI отсутствует, не является обычным файлом или является symlink: $MODULE')"
command -v python3 >/dev/null 2>&1 || die "$(_ui 'python3 is required.' 'Требуется python3.')"

LOCAL_PATCH="$ROOT/checks/egamesapi-local-exit-compat.py"
BRIDGE_PATCH="$ROOT/checks/egamesapi-bridge-integration.py"
[[ -f "$LOCAL_PATCH" && -f "$BRIDGE_PATCH" ]] || die "$(_ui 'Adapter patcher scripts are missing from this checkout.' 'В этой копии проекта отсутствуют скрипты адаптеров.')"

printf '%s\n' "$(_ui 'Checking the exact local-Exit compatibility context...' 'Проверка точного контекста local-Exit...')"
python3 "$LOCAL_PATCH" --check "$MODULE"

tmp_dir="$(mktemp -d)"
tmp_module="$tmp_dir/server_routing.sh"
original_module="$tmp_dir/server_routing.original.sh"
rollback_required=0

restore_original_module() {
  local restore_tmp
  restore_tmp="$(mktemp "${MODULE}.rollback.XXXXXX")" || return 1
  if ! cp -p -- "$original_module" "$restore_tmp"; then
    rm -f -- "$restore_tmp"
    return 1
  fi
  if ! mv -f -- "$restore_tmp" "$MODULE"; then
    rm -f -- "$restore_tmp"
    return 1
  fi
  printf '%s\n' "$(_ui 'ROLLBACK: original eGamesAPI module restored from the transaction snapshot.' 'ОТКАТ: исходный модуль eGamesAPI восстановлен из транзакционной копии.')" >&2
}

on_exit() {
  local status=$?
  trap - EXIT
  if (( status != 0 && rollback_required == 1 )); then
    if ! restore_original_module; then
      printf '%s\n' "$(_ui 'CRITICAL: automatic rollback failed; restore the original module from %s manually.' 'КРИТИЧЕСКАЯ ОШИБКА: автоматический откат не выполнен; восстановите исходный модуль вручную из %s.')" "$original_module" >&2
      printf '%s\n' "$(_ui 'The transaction snapshot is being retained at: %s' 'Транзакционная копия сохранена по пути: %s')" "$original_module" >&2
      exit 90
    fi
  fi
  rm -rf -- "$tmp_dir"
  exit "$status"
}
trap on_exit EXIT
cp -p -- "$MODULE" "$tmp_module"

# Simulate the first patch on an isolated copy. This validates the second
# patcher's expected post-compatibility context without touching the real file.
printf 'APPLY\n' | python3 "$LOCAL_PATCH" --apply "$tmp_module" >/dev/null

printf '%s\n' "$(_ui 'Checking the managed bridge toggle, port and direct-mode adapter...' 'Проверка управляемого переключателя моста, порта и адаптера direct-режима...')"
python3 "$BRIDGE_PATCH" --check --config-file "$CONFIG_FILE" "$tmp_module"

if [[ "$MODE" == "check" ]]; then
  printf '%s\n' "$(_ui 'CHECK ONLY: both patches fit the installed module; no live file was changed.' 'ТОЛЬКО ПРОВЕРКА: оба патча подходят к установленному модулю; рабочий файл не изменялся.')"
  exit 0
fi

read -r -p "$(_ui 'Type APPLY to back up and patch the installed eGamesAPI module: ' 'Введите APPLY, чтобы создать резервную копию и изменить установленный модуль eGamesAPI: ')" answer
[[ "$answer" == "APPLY" ]] || {
  printf '%s\n' "$(_ui 'Cancelled; no live file was changed.' 'Отменено; рабочий файл не изменялся.')"
  exit 0
}

cp -p -- "$MODULE" "$original_module"
rollback_required=1

printf '%s\n' "$(_ui 'Applying local-Exit compatibility patch...' 'Применение патча совместимости local-Exit...')"
printf 'APPLY\n' | python3 "$LOCAL_PATCH" --apply "$MODULE"

printf '%s\n' "$(_ui 'Applying bridge toggle, port and direct-mode adapter...' 'Применение переключателя моста, порта и адаптера direct-режима...')"
printf 'APPLY\n' | python3 "$BRIDGE_PATCH" --apply --config-file "$CONFIG_FILE" "$MODULE"

printf '%s\n' "$(_ui 'Verifying the resulting module...' 'Проверка полученного модуля...')"
python3 "$LOCAL_PATCH" --check "$MODULE"
python3 "$BRIDGE_PATCH" --check --config-file "$CONFIG_FILE" "$MODULE"

rollback_required=0
printf '%s\n' "$(_ui 'DONE: both guarded adapters are installed. No Remnawave API object, Node, profile, inbound, user, squad, firewall rule or service was changed.' 'ГОТОВО: оба защищённых адаптера установлены. Объекты Remnawave API, Node, профили, inbound, пользователи, группы, правила firewall и службы не изменялись.')"
