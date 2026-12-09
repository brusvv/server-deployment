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

_installer_stage_title() {
  local stage="$1" language="${SD_LANGUAGE:-ru}"
  if [[ "$language" == "ru" ]]; then
    case "$stage" in
      preflight) printf 'Предварительные проверки' ;;
      backup) printf 'Резервное копирование' ;;
      system) printf 'Подготовка системы' ;;
      remnawave) printf 'Установка Remnawave' ;;
      api) printf 'Авторизация Remnawave API' ;;
      adapter) printf 'Сетевой адаптер — ручная настройка' ;;
      mtproxyl) printf 'MTProxyL' ;;
      haproxy) printf 'HAProxy' ;;
      validate) printf 'Проверка компонентов' ;;
      routing-protection) printf 'Маршрутизация и защита' ;;
      warp-masque) printf 'Cloudflare WARP / MASQUE' ;;
      *) printf "%s" "$stage" ;;
    esac
  else
    case "$stage" in
      preflight) printf 'Preflight checks' ;;
      backup) printf 'Backup' ;;
      system) printf 'System preparation' ;;
      remnawave) printf 'Remnawave installation' ;;
      api) printf 'Remnawave API authorization' ;;
      adapter) printf 'Network adapter — manual hand-off' ;;
      mtproxyl) printf 'MTProxyL' ;;
      haproxy) printf 'HAProxy' ;;
      validate) printf 'Component validation' ;;
      routing-protection) printf 'Routing & Protection' ;;
      warp-masque) printf 'Cloudflare WARP / MASQUE' ;;
      *) printf "%s" "$stage" ;;
    esac
  fi
}

_installer_stage_header() {
  local index="$1" total="$2" stage="$3" title="$4" optional_label
  local bar_width=10 completed i
  completed=$(( (index - 1) * bar_width / total ))
  printf '\n  '
  for ((i = 0; i < bar_width; i++)); do
    if (( i < completed )); then
      _menu_style '1;36'
      printf '▰'
    else
      _menu_style '2'
      printf '▱'
    fi
  done
  _menu_reset
  printf "  %02d/%02d\\n" "$index" "$total"
  _menu_style '1;36'
  printf '  ╭─ %02d/%02d  ' "$index" "$total"
  _menu_reset
  _menu_style '1;37'
  printf "%s" "$title"
  _menu_reset
  if [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
    if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then optional_label="НЕОБЯЗАТЕЛЬНО"; else optional_label="OPTIONAL"; fi
    printf '  '
    _menu_style '1;33'
    printf "[%s]" "$optional_label"
    _menu_reset
  fi
  printf '\n'
  _menu_style '2'
  printf '  ─────────────────────────────────────────────────────────\n'
  _menu_reset
}
_installer_stage_result() {
  local kind="$1" stage="$2" result="${3:-}" symbol style message
  case "$kind" in
    success) symbol='✓'; style='1;32' ;;
    skipped|warning|manual) symbol='!'; style='1;33' ;;
    error) symbol='✗'; style='1;31' ;;
    *) symbol='·'; style='1;36' ;;
  esac
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then
    case "$kind" in
      success) message="Результат этапа $stage: успешно." ;;
      skipped) message="Результат этапа $stage: пропущен (необязательный этап)." ;;
      manual) message="Этап $stage: требуется ручная настройка; профиль Remnawave не изменён и не проверен." ;;
      warning) message="необязательный этап $stage не выполнен; продолжаем профиль." ;;
      error) message="Этап $stage завершился с кодом $result; профиль остановлен." ;;
    esac
  else
    case "$kind" in
      success) message="Stage $stage: completed." ;;
      skipped) message="Stage $stage: skipped (optional)." ;;
      manual) message="Stage $stage: manual hand-off required; the Remnawave profile was not changed or verified." ;;
      warning) message="Optional stage $stage failed; continuing the profile." ;;
      error) message="Stage $stage exited with code $result; profile stopped." ;;
    esac
  fi
  printf '  '
  _menu_style "$style"
  printf "%s" "$symbol"
  _menu_reset
  printf "  %s\n" "$message"
}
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

printf '\n'
_menu_style '1;36'
if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then
  printf "◆ Запуск профиля: %s\n" "$PROFILE_TITLE"
else
  printf "◆ Starting profile: %s\n" "$PROFILE_TITLE"
fi
_menu_reset
if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then
  printf "  До подтверждения система не изменялась.\n"
else
  printf "  No system changes are made before confirmation.\n"
fi
export SD_INSTALL_PROFILE="$PROFILE_ID"

skipped_stages=()
failed_optional_stages=()
manual_stages=()
stage_index=0
stage_total="${#PROFILE_STAGES[@]}"
for stage in "${PROFILE_STAGES[@]}"; do
  ((stage_index += 1))
  stage_title="$(_installer_stage_title "$stage")"
  _installer_stage_header "$stage_index" "$stage_total" "$stage" "$stage_title"
  if bash "$ROOT_DIR/install.sh" --run --stage "$stage"; then
    _installer_stage_result success "$stage"
  else
    result=$?
    if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
      skipped_stages+=("$stage")
      _installer_stage_result skipped "$stage"
      continue
    elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
      failed_optional_stages+=("$stage")
      _installer_stage_result warning "$stage"
      continue
    elif (( result == 12 )); then
      manual_stages+=("$stage")
      _installer_stage_result manual "$stage"
      continue
    fi
    _installer_stage_result error "$stage" "$result" >&2
    exit "$result"
  fi
done

if (("${#skipped_stages[@]}" > 0 || "${#failed_optional_stages[@]}" > 0 || "${#manual_stages[@]}" > 0)); then
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then
    printf "\nПрофиль %s завершил обязательные этапы.\n" "$PROFILE_ID"
    if (("${#skipped_stages[@]}" > 0)); then printf "Пропущены необязательные этапы: %s\n" "${skipped_stages[*]}"; fi
    if (("${#failed_optional_stages[@]}" > 0)); then printf "Не удалось выполнить необязательные этапы: %s\n" "${failed_optional_stages[*]}"; fi
    if (("${#manual_stages[@]}" > 0)); then printf "Требуют ручной настройки и проверки: %s\n" "${manual_stages[*]}"; fi
    printf "Профиль не следует считать полностью развёрнутым до выполнения этих действий.\n"
  else
    printf "\nProfile %s completed its required stages.\n" "$PROFILE_ID"
    if (("${#skipped_stages[@]}" > 0)); then printf "Optional stages skipped: %s\n" "${skipped_stages[*]}"; fi
    if (("${#failed_optional_stages[@]}" > 0)); then printf "Optional stages failed: %s\n" "${failed_optional_stages[*]}"; fi
    if (("${#manual_stages[@]}" > 0)); then printf "Manual hand-off stages requiring completion and verification: %s\n" "${manual_stages[*]}"; fi
    printf "The profile is not fully deployed until these actions are completed.\n"
  fi
else
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then
    printf "\nПрофиль %s завершил все объявленные этапы.\n" "$PROFILE_ID"
  else
    printf "\nProfile %s completed all declared stages.\n" "$PROFILE_ID"
  fi
fi
