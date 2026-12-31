#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"

source "$ROOT_DIR/installer/menu.sh"
source "$ROOT_DIR/installer/domain-wizard.sh"
source "$ROOT_DIR/installer/lang/en.sh"

installer_menu_select_language() {
  while ! _menu_load_language; do
    _menu_warn "$(_menu_t language_invalid)"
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
      adapter) printf 'Ручная проверка сетевого адаптера (MANUAL_REQUIRED)' ;;
      proxy-stack) printf 'Входящий прокси MTProxyL + HAProxy' ;;
      mtproxyl) printf 'MTProxyL (ручной этап)' ;;
      haproxy) printf 'HAProxy (ручной этап)' ;;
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
      adapter) printf 'Network adapter manual hand-off (MANUAL_REQUIRED)' ;;
      proxy-stack) printf 'MTProxyL + HAProxy ingress' ;;
      mtproxyl) printf 'MTProxyL (manual stage)' ;;
      haproxy) printf 'HAProxy (manual stage)' ;;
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
    if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then optional_label="НЕОБЯЗАТЕЛЬНО"; else optional_label="OPTIONAL"; fi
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
  local kind="$1" stage="$2" result="${3:-}" symbol style message stage_label
  stage_label="$(_installer_stage_title "$stage")"
  case "$kind" in
    success) symbol='✓'; style='1;32' ;;
    skipped|warning|manual_required) symbol='!'; style='1;33' ;;
    error) symbol='✗'; style='1;31' ;;
    *) symbol='·'; style='1;36' ;;
  esac
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
    case "$kind" in
      success) message="Этап «$stage_label»: успешно." ;;
      skipped) message="Этап «$stage_label» пропущен (необязательный)." ;;
      warning) message="Необязательный этап «$stage_label» завершился с неопределённым результатом; установка остановлена до сверки журнала." ;;
      manual_required) message="Этап «$stage_label» требует ручной проверки; профиль остаётся незавершённым, остальные безопасные этапы будут продолжены." ;;
      error) message="Этап «$stage_label» завершился с кодом $result; установка остановлена." ;;
    esac
  else
    case "$kind" in
      success) message="Stage $stage_label: completed." ;;
      skipped) message="Stage $stage_label: skipped (optional)." ;;
      warning) message="Optional stage $stage_label has an uncertain effect; the profile is stopped for journal reconciliation." ;;
      manual_required) message="Stage $stage_label requires manual verification; the profile remains incomplete while later safe stages continue." ;;
      error) message="Stage $stage_label exited with code $result; installation stopped." ;;
    esac
  fi
  printf '  '
  _menu_style "$style"
  printf "%s" "$symbol"
  _menu_reset
  printf "  %s\n" "$message"
}

_installer_stage_list() {
  local stage
  local -a labels=()
  for stage in "$@"; do
    labels+=("$(_installer_stage_title "$stage")")
  done
  local IFS=', '
  printf '%s' "${labels[*]}"
}

# Once the Remnawave stage has completed, the whole profile cannot be rerun
# (eGamesAPI state guard). Print the stage commands that do work.
_installer_resume_hint() {
  local failed="$1" stage installed=0 printing=0
  for stage in "${PROFILE_STAGES[@]}"; do
    if [[ "$stage" == "$failed" ]]; then
      (( installed )) || return 0
      printing=1
      if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
        printf '\n  Не запускай профиль целиком повторно. Устрани причину и выполни оставшиеся этапы по порядку:\n'
      else
        printf '\n  Do not rerun the whole profile. Fix the cause, then run the remaining stages in order:\n'
      fi
    fi
    [[ "$stage" == remnawave ]] && installed=1
    if (( printing )); then
      printf '    sudo SD_INSTALL_PROFILE=%q bash %q --run --stage %q\n' "$PROFILE_ID" "$ROOT_DIR/install.sh" "$stage"
    fi
  done
}

while true; do
  if installer_menu_main; then
    while true; do
      if installer_menu_select_profile; then
        [[ -f "$INSTALL_PROFILE_FILE" ]] || {
          _menu_warn "$(_menu_t profile_missing): $INSTALL_PROFILE_FILE"
          exit 1
        }
        # shellcheck disable=SC1090
        source "$INSTALL_PROFILE_FILE"
        if installer_menu_confirm_profile; then
          break 2
        else
          result=$?
          if (( result == 2 )); then printf '\n%s\n' "$(_menu_t closed)"; exit 0; elif (( result == 130 )); then exit 130; fi
        fi
      else
        result=$?
        if (( result == 2 )); then break; elif (( result == 130 )); then exit 130; fi
      fi
    done
  else
    result=$?
    if (( result == 2 )); then printf '\n%s\n' "$(_menu_t closed)"; exit 0; elif (( result == 130 )); then exit 130; fi
    printf '\n%s\n' "$(_menu_t management_start)"
    bash "$ROOT_DIR/installer/manage.sh"
  fi
done

if [[ "${EUID:-$(id -u)}" != 0 ]]; then
  _menu_warn "$(_menu_t manage_root_required)"
  exit 1
fi

source "$ROOT_DIR/lib/common.sh"
source "$ROOT_DIR/lib/config.sh"
set -a
load_config
set +a
_installer_journal_cli() { python3 "$ROOT_DIR/lib/installer_execution_journal_cli.py" "$@"; }
_installer_journal_finish_stage() {
  local stage="$1" outcome="$2" code="$3" effect="$4" detail="${5:-}"
  local -a args=()
  [[ -z "$detail" ]] || args+=(--detail "$detail")
  _installer_journal_cli finish "$installer_run_id" "$stage" --outcome "$outcome" --exit-code "$code" --effect-state "$effect" "${args[@]}" >/dev/null
}
_installer_journal_stage_start() {
  _installer_journal_cli start "$installer_run_id" "$1" >/dev/null || {
    _menu_warn "Could not durably start stage '$1'; it was not executed."
    exit 1
  }
}


# Full profile admission must happen before the Domain Wizard or any stage that
# can mutate the host. Profiles without the eGamesAPI hand-off (for example
# Cascade Entry) intentionally do not run this fresh-install guard.
if [[ " ${PROFILE_STAGES[*]:-} " == *" remnawave "* ]]; then
  source "$ROOT_DIR/lib/egamesapi-install-state.sh"
  if egamesapi_install_state_check; then
    :
  else
    result=$?
    exit "$result"
  fi
fi


installer_run_id=""
installer_journal_stages=()
run_domain_wizard=1
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]] && run_domain_wizard=0
(( run_domain_wizard == 0 )) || installer_journal_stages+=(--stage "domain-wizard:1:0")
for journal_stage in "${PROFILE_STAGES[@]}"; do
  journal_mutating=1
  [[ "$journal_stage" == preflight || "$journal_stage" == validate ]] && journal_mutating=0
  journal_optional=0
  [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $journal_stage "* ]] && journal_optional=1
  installer_journal_stages+=(--stage "$journal_stage:$journal_mutating:$journal_optional")
done
installer_owner_pid="$BASHPID"
installer_run_id="$(_installer_journal_cli begin --profile "$PROFILE_ID" --entrypoint profile-menu --owner-pid "$installer_owner_pid" "${installer_journal_stages[@]}")" || {
  _menu_warn "Could not initialize the durable installer execution journal; no profile mutation was started."
  exit 1
}
export SD_INSTALL_RUN_ID="$installer_run_id"


printf '\n'
# VPS A / Entry is host preparation only; all other profiles use application domains.
if (( run_domain_wizard )); then
  _installer_journal_stage_start domain-wizard
  if installer_domain_wizard "$ROOT_DIR/config/domains.env"; then
    _installer_journal_finish_stage domain-wizard SUCCEEDED 0 APPLIED || {
      _menu_warn "Could not durably finish the Domain Wizard stage."
      exit 1
    }
  else
    result=$?
    if (( result == 10 )); then
      _installer_journal_finish_stage domain-wizard SKIPPED 10 NO_CHANGE || exit 1
      _installer_journal_cli finish-run "$installer_run_id" --cancelled >/dev/null || true
      printf '\n%s\n' "$(_menu_t closed)"
      exit 0
    fi
    _installer_journal_finish_stage domain-wizard FAILED "$result" UNKNOWN || true
    _installer_journal_cli finish-run "$installer_run_id" >/dev/null || true
    exit "$result"
  fi
fi

_menu_style '1;36'
if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
  printf "◆ Запуск профиля: %s\n" "$PROFILE_TITLE"
else
  printf "◆ Starting profile: %s\n" "$PROFILE_TITLE"
fi
_menu_reset
if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
  printf "  До подтверждения система не изменялась.\n"
else
  printf "  No system changes are made before confirmation.\n"
fi
export SD_INSTALL_PROFILE="$PROFILE_ID"

skipped_stages=()
manual_stages=()
stage_index=0
stage_total="${#PROFILE_STAGES[@]}"
for stage in "${PROFILE_STAGES[@]}"; do
  ((stage_index += 1))
  stage_title="$(_installer_stage_title "$stage")"
  _installer_stage_header "$stage_index" "$stage_total" "$stage" "$stage_title"
  _installer_journal_stage_start "$stage"
  if bash "$ROOT_DIR/install.sh" --run --stage "$stage"; then
    if [[ "$stage" == preflight || "$stage" == validate ]]; then
      _installer_journal_finish_stage "$stage" SUCCEEDED 0 NO_CHANGE || exit 1
    else
      _installer_journal_finish_stage "$stage" SUCCEEDED 0 APPLIED || exit 1
    fi
    _installer_stage_result success "$stage"
  else
    result=$?
    if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]; then
      _installer_journal_finish_stage "$stage" SKIPPED 10 NO_CHANGE || exit 1
      skipped_stages+=("$stage")
      _installer_stage_result skipped "$stage"
      continue
    elif (( result == 10 )) && [[ "$stage" == routing-protection ]]; then
      _installer_journal_finish_stage "$stage" FAILED 10 NO_CHANGE routing-protection-declined || exit 1
      _installer_journal_cli finish-run "$installer_run_id" >/dev/null || true
      _installer_stage_result error "$stage" "$result" >&2
      _installer_resume_hint "$stage" >&2
      exit "$result"
    elif (( result == 12 )); then
      if [[ "$stage" == preflight || "$stage" == validate ]]; then
        _installer_journal_finish_stage "$stage" MANUAL_REQUIRED 12 NO_CHANGE || exit 1
      else
        _installer_journal_finish_stage "$stage" MANUAL_REQUIRED 12 APPLIED || exit 1
      fi
      manual_stages+=("$stage")
      _installer_stage_result manual_required "$stage"
      continue
    fi
    if [[ "$stage" == preflight || "$stage" == validate ]]; then
      _installer_journal_finish_stage "$stage" FAILED "$result" NO_CHANGE non-mutating-stage-failed || true
    else
      _installer_journal_finish_stage "$stage" FAILED "$result" UNKNOWN || true
    fi
    _installer_journal_cli finish-run "$installer_run_id" >/dev/null || true
    _installer_stage_result error "$stage" "$result" >&2
    _installer_resume_hint "$stage" >&2
    exit "$result"
  fi
done

if (("${#skipped_stages[@]}" > 0 || "${#manual_stages[@]}" > 0)); then
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
    printf "\nПрофиль %s завершил обязательные этапы.\n" "$PROFILE_ID"
    if (("${#skipped_stages[@]}" > 0)); then printf "Пропущены необязательные этапы: %s\n" "$(_installer_stage_list "${skipped_stages[@]}")"; fi
    if (("${#manual_stages[@]}" > 0)); then printf "Требуют ручной настройки и проверки: %s\n" "$(_installer_stage_list "${manual_stages[@]}")"; fi
    printf "Профиль не следует считать полностью развёрнутым до выполнения этих действий.\n"
  else
    printf "\nProfile %s completed its required stages.\n" "$PROFILE_ID"
    if (("${#skipped_stages[@]}" > 0)); then printf "Optional stages skipped: %s\n" "$(_installer_stage_list "${skipped_stages[@]}")"; fi
    if (("${#manual_stages[@]}" > 0)); then printf "Manual hand-off stages requiring completion and verification: %s\n" "$(_installer_stage_list "${manual_stages[@]}")"; fi
    printf "The profile is not fully deployed until these actions are completed.\n"
  fi
else
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
    printf "\nПрофиль %s завершил все объявленные этапы.\n" "$PROFILE_ID"
  else
    printf "\nProfile %s completed all declared stages.\n" "$PROFILE_ID"
  fi
fi

if _installer_journal_cli finish-run "$installer_run_id"; then
  :
else
  result=$?
  _menu_warn "Installer run did not close safely (journal status: RECOVERY_REQUIRED or FAILED). Inspect the journal before retrying."
  exit "$result"
fi
