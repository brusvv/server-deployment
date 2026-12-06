#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"

source "$ROOT_DIR/installer/menu.sh"
source "$ROOT_DIR/installer/lang/en.sh"

installer_menu_select_language() {
  while ! _menu_load_language; do
    _menu_warn "Choose 1 or 2."
  done
}

installer_menu_select_language

while true; do
  if installer_menu_main; then
    while true; do
      if installer_menu_select_profile; then
        [[ -f "$INSTALL_PROFILE_FILE" ]] || {
          printf 'ERROR: installation profile not found: %s\n' "$INSTALL_PROFILE_FILE" >&2
          exit 1
        }
        # shellcheck disable=SC1090
        source "$INSTALL_PROFILE_FILE"
        if installer_menu_confirm_profile; then
          break 2
        else
          result=$?
          if (( result == 2 )); then printf '\n%s\n' "$(_menu_t closed)"; exit 0; fi
        fi
      else
        result=$?
        if (( result == 2 )); then break; fi
      fi
    done
  else
    result=$?
    if (( result == 2 )); then printf '\n%s\n' "$(_menu_t closed)"; exit 0; fi
    printf '\n%s\n' "$(_menu_t management_start)"
    bash "$ROOT_DIR/installer/manage.sh"
  fi
done

if [[ "${EUID:-$(id -u)}" != 0 ]]; then
  printf 'ERROR: run the installer as root (sudo ./install.sh).\n' >&2
  exit 1
fi

printf '\nЗапуск профиля: %s\n' "$PROFILE_ID"
printf 'До подтверждения система не изменялась.\n\n'
export SD_INSTALL_PROFILE="$PROFILE_ID"

skipped_stages=()
failed_optional_stages=()
for stage in "${PROFILE_STAGES[@]}"; do
  printf '\n========== %s ==========\n' "$stage"
  if bash "$ROOT_DIR/install.sh" --run --stage "$stage"; then
    printf 'Результат этапа %s: успешно.\n' "$stage"
  else
    result=$?
    if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
      skipped_stages+=("$stage")
      printf 'Результат этапа %s: пропущен (необязательный этап).\n' "$stage"
      continue
    elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
      failed_optional_stages+=("$stage")
      printf 'WARNING: необязательный этап %s не выполнен; продолжаем профиль.\n' "$stage"
      continue
    fi
    printf 'ERROR: этап %s завершился с кодом %s; профиль остановлен.\n' "$stage" "$result" >&2
    exit "$result"
  fi
done

if (("${#skipped_stages[@]}" > 0 || "${#failed_optional_stages[@]}" > 0)); then
  printf '\nПрофиль %s завершил обязательные этапы.\n' "$PROFILE_ID"
  if (("${#skipped_stages[@]}" > 0)); then
    printf 'Пропущены необязательные этапы: %s\n' "${skipped_stages[*]}"
  fi
  if (("${#failed_optional_stages[@]}" > 0)); then
    printf 'Не удалось выполнить необязательные этапы: %s\n' "${failed_optional_stages[*]}"
  fi
  printf 'Профиль не следует считать полностью развёрнутым до выполнения этих компонентов.\n'
else
  printf '\nПрофиль %s завершил все объявленные этапы.\n' "$PROFILE_ID"
fi
