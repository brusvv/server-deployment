#!/usr/bin/env bash
set -Eeuo pipefail

# Bootstrap mode: supports both a local checkout and:
#   bash <(curl -fsSL https://raw.githubusercontent.com/brusvv/server-deployment/main/install.sh)
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
SCRIPT_DIR=""
if [[ -n "$SCRIPT_SOURCE" ]]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "$SCRIPT_SOURCE")" 2>/dev/null && pwd -P)"
fi
REPO_URL="${SD_REPO_URL:-https://github.com/brusvv/server-deployment.git}"
REPO_REF="${SD_GIT_REF:-main}"
INSTALL_DIR="${SD_INSTALL_DIR:-/opt/server-deployment}"

resolve_bootstrap_language() {
  case "${SD_LANGUAGE:-}" in
    ru*) export SD_LANGUAGE="ru"; return 0 ;;
    en*) export SD_LANGUAGE="en"; return 0 ;;
  esac
  local user_home="${HOME:-/root}" config_home selected=""
  if [[ -n "${SUDO_USER:-}" ]]; then
    if command -v getent >/dev/null 2>&1; then
      user_home="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6 || true)"
    fi
    config_home="${user_home:-/root}/.config"
  else
    config_home="${XDG_CONFIG_HOME:-$user_home/.config}"
  fi
  if [[ -r "$config_home/server-deployment/selected_language" ]]; then
    IFS= read -r selected < "$config_home/server-deployment/selected_language" || true
  fi
  case "$selected" in
    ru*) export SD_LANGUAGE="ru" ;;
    en*) export SD_LANGUAGE="en" ;;
  esac
}
bootstrap_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then echo "$ru"; else echo "$en"; fi
}
resolve_bootstrap_language

configure_server_checkout() {
  local checkout="$1"
  [[ "${SD_KEEP_MARKDOWN:-0}" == "1" ]] && return 0
  # Deployment hosts need executable sources/configuration, not repository docs.
  git -C "$checkout" sparse-checkout init --no-cone
  git -C "$checkout" sparse-checkout set --no-cone "/*" "!*.md" "!/docs/"
  # Mark origin as a promisor remote so later fetches can omit Markdown blobs too.
  local origin_url
  origin_url="$(git -C "$checkout" remote get-url origin 2>/dev/null || true)"
  if [[ -n "$origin_url" && "${origin_url%.git}" == "${REPO_URL%.git}" ]]; then
    git -C "$checkout" config extensions.partialClone origin
    git -C "$checkout" config remote.origin.promisor true
    git -C "$checkout" config remote.origin.partialclonefilter blob:none
  fi
}


if [[ ! -f "$SCRIPT_DIR/lib/common.sh" ]]; then
  command -v git >/dev/null 2>&1 || {
    printf '%s\n' "$(bootstrap_msg "ERROR: git is required for remote bootstrap." "ОШИБКА: для удалённого bootstrap требуется git.")" >&2
    exit 1
  }

  if [[ -e "$INSTALL_DIR" ]]; then
    if [[ -f "$INSTALL_DIR/lib/common.sh" && -d "$INSTALL_DIR/.git" ]]; then
      existing_ref="$(git -C "$INSTALL_DIR" branch --show-current)"
      if [[ "$existing_ref" != "$REPO_REF" ]]; then
        printf '%s\n' "$(bootstrap_msg "ERROR: existing checkout is on '$existing_ref', but SD_GIT_REF requests '$REPO_REF'." "ОШИБКА: существующая копия находится на ветке '$existing_ref', но SD_GIT_REF запрашивает '$REPO_REF'.")" >&2
        printf '%s\n' "$(bootstrap_msg "Switch the checkout explicitly or use another SD_INSTALL_DIR." "Переключи ветку существующей копии вручную или укажи другой SD_INSTALL_DIR.")" >&2
        exit 1
      fi
      if [[ -n "$(git -C "$INSTALL_DIR" status --porcelain --untracked-files=normal)" ]]; then
        printf '%s\n' "$(bootstrap_msg "ERROR: existing checkout has local modifications or untracked files: $INSTALL_DIR" "ОШИБКА: в существующей копии есть локальные изменения или неотслеживаемые файлы: $INSTALL_DIR")" >&2
        printf '%s\n' "$(bootstrap_msg "Commit/stash them or use another SD_INSTALL_DIR; bootstrap will not overwrite local work." "Зафиксируй изменения, убери их в stash или укажи другой SD_INSTALL_DIR. Bootstrap не перезаписывает локальную работу.")" >&2
        exit 1
      fi

      configure_server_checkout "$INSTALL_DIR"
      fetch_filter_args=()
      fetch_remote="$REPO_URL"
      origin_url="$(git -C "$INSTALL_DIR" remote get-url origin 2>/dev/null || true)"
      if [[ "${SD_KEEP_MARKDOWN:-0}" != "1" && -n "$origin_url" && "${origin_url%.git}" == "${REPO_URL%.git}" ]]; then
        fetch_filter_args=(--filter=blob:none)
        fetch_remote="origin"
      fi
      if [[ "$(git -C "$INSTALL_DIR" rev-parse --is-shallow-repository)" == "true" ]]; then
        git -C "$INSTALL_DIR" fetch "${fetch_filter_args[@]}" --quiet --unshallow "$fetch_remote" "refs/heads/$REPO_REF" || {
          printf '%s\n' "$(bootstrap_msg "ERROR: could not refresh shallow checkout from $REPO_URL ($REPO_REF)." "ОШИБКА: не удалось обновить shallow-копию из $REPO_URL ($REPO_REF).")" >&2
          exit 1
        }
      else
        git -C "$INSTALL_DIR" fetch "${fetch_filter_args[@]}" --quiet "$fetch_remote" "refs/heads/$REPO_REF" || {
          printf '%s\n' "$(bootstrap_msg "ERROR: could not fetch $REPO_REF from $REPO_URL." "ОШИБКА: не удалось получить ветку $REPO_REF из $REPO_URL.")" >&2
          exit 1
        }
      fi

      if git -C "$INSTALL_DIR" merge-base --is-ancestor HEAD FETCH_HEAD; then
        git -C "$INSTALL_DIR" merge --ff-only FETCH_HEAD >/dev/null || {
          printf '%s\n' "$(bootstrap_msg "ERROR: fast-forward update failed; checkout was not changed." "ОШИБКА: обновление fast-forward не удалось. Существующая копия не изменена.")" >&2
          exit 1
        }
        printf '%s\n' "$(bootstrap_msg "Updated existing checkout: $INSTALL_DIR ($REPO_REF)" "Существующая копия обновлена: $INSTALL_DIR ($REPO_REF)")"
      elif git -C "$INSTALL_DIR" merge-base --is-ancestor FETCH_HEAD HEAD; then
        printf '%s\n' "$(bootstrap_msg "Existing checkout is already ahead of remote $REPO_REF; keeping local commit." "Существующая копия уже содержит более новые коммиты, чем удалённая ветка $REPO_REF. Локальный коммит сохранён.")"
      else
        printf '%s\n' "$(bootstrap_msg "ERROR: local checkout and remote $REPO_REF have diverged." "ОШИБКА: локальная копия и удалённая ветка $REPO_REF разошлись по истории коммитов.")" >&2
        printf '%s\n' "$(bootstrap_msg "Resolve the branch explicitly or use another SD_INSTALL_DIR." "Разреши расхождение веток вручную или укажи другой SD_INSTALL_DIR.")" >&2
        exit 1
      fi
    else
      printf '%s\n' "$(bootstrap_msg "ERROR: $INSTALL_DIR exists but is not a server-deployment checkout." "ОШИБКА: $INSTALL_DIR существует, но не является копией server-deployment.")" >&2
      printf '%s\n' "$(bootstrap_msg "Set SD_INSTALL_DIR to another path or move the existing directory." "Укажи другой путь через SD_INSTALL_DIR или перемести существующий каталог.")" >&2
      exit 1
    fi
  else
    mkdir -p "$(dirname -- "$INSTALL_DIR")"
    printf '%s\n' "$(bootstrap_msg "Cloning server-deployment into $INSTALL_DIR ..." "Загрузка server-deployment в $INSTALL_DIR ...")"
    git clone --filter=blob:none --no-checkout --depth 1 --branch "$REPO_REF" "$REPO_URL" "$INSTALL_DIR"
    configure_server_checkout "$INSTALL_DIR"
    git -C "$INSTALL_DIR" checkout --quiet
  fi

  exec bash "$INSTALL_DIR/install.sh" "$@"
fi

# No-argument interactive launch opens the profile menu. Non-interactive and
# explicit CLI invocations retain the existing check/run behavior.
if (($# == 0)) && [[ -t 0 && -t 1 ]] && [[ -f "$SCRIPT_DIR/installer/main.sh" ]]; then
  exec bash "$SCRIPT_DIR/installer/main.sh"
fi

ROOT_DIR="$SCRIPT_DIR"
export SD_ROOT="$ROOT_DIR"
source "$SD_ROOT/lib/common.sh"
resolve_saved_language() {
  case "${SD_LANGUAGE:-}" in
    ru*) export SD_LANGUAGE=ru; return 0 ;;
    en*) export SD_LANGUAGE=en; return 0 ;;
  esac
  local user_home="${HOME:-/root}" config_home selected=""
  if [[ -n "${SUDO_USER:-}" ]]; then
    user_home="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6 || true)"
    config_home="${user_home:-/root}/.config"
  else
    config_home="${XDG_CONFIG_HOME:-$user_home/.config}"
  fi
  if [[ -r "$config_home/server-deployment/selected_language" ]]; then
    IFS= read -r selected < "$config_home/server-deployment/selected_language" || true
  fi
  case "$selected" in
    ru*) export SD_LANGUAGE=ru ;;
    en*) export SD_LANGUAGE=en ;;
  esac
}
resolve_saved_language
source "$SD_ROOT/lib/config.sh"
if [[ "${1:-}" == "--audit-allowlist" ]]; then
  shift
  exec python3 "$ROOT_DIR/lib/routing/allowlist_audit.py" audit "$@"
fi
if [[ "${1:-}" == "--allowlist-status" ]]; then
  shift
  exec python3 "$ROOT_DIR/lib/routing/allowlist_audit.py" status "$@"
fi
if [[ "${1:-}" == "backup" ]]; then
  shift
  export SD_MODE="${SD_MODE:-run}" SD_DRY_RUN="${SD_DRY_RUN:-0}"
  exec bash "$ROOT_DIR/modules/07-backup.sh" "$@"
fi
MODE=check STAGE=all DRY_RUN=0 CONFIGURE_BRIDGE=0
usage(){
 printf '%s\n' "$(sd_msg "Usage: sudo ./install.sh [--check|--run] [--dry-run] [--configure-bridge] [--stage preflight|system|remnawave|api|adapter|proxy-stack|mtproxyl|haproxy|haproxy-bootstrap|haproxy-bootstrap-disable|validate|backup|warp-masque|routing-protection]" "Использование: sudo ./install.sh [--check|--run] [--dry-run] [--configure-bridge] [--stage preflight|system|remnawave|api|adapter|proxy-stack|mtproxyl|haproxy|haproxy-bootstrap|haproxy-bootstrap-disable|validate|backup|warp-masque|routing-protection]")"
 printf '%s\n' "$(sd_msg "       sudo ./install.sh --audit-allowlist [--json]" "       sudo ./install.sh --audit-allowlist [--json]")"
 printf '%s\n' "$(sd_msg "       sudo ./install.sh --allowlist-status" "       sudo ./install.sh --allowlist-status")"
 printf '%s\n' "$(sd_msg "       sudo ./install.sh backup [create|list|restore /path/to/archive.tar.gz]" "       sudo ./install.sh backup [create|list|restore /путь/к/архиву.tar.gz]")"
}
persist_bridge_settings(){
 local file="$SD_ROOT/config/ports.env" tmp backup
 [[ -f "$file" && ! -L "$file" ]] || die "$(sd_msg "Expected a regular config file: $file" "Ожидался обычный файл конфигурации: $file")"
 tmp="$(mktemp "${file}.tmp.XXXXXX")"
 awk -v enabled="$1" -v port="$2" '
  BEGIN { seen_enabled = 0; seen_port = 0 }
  /^SS_BRIDGE_ENABLED=/ { printf "SS_BRIDGE_ENABLED=\"%s\"\n", enabled; seen_enabled = 1; next }
  /^SS_BRIDGE_PORT=/ { printf "SS_BRIDGE_PORT=\"%s\"\n", port; seen_port = 1; next }
  { print }
  END {
   if (!seen_enabled) printf "SS_BRIDGE_ENABLED=\"%s\"\n", enabled
   if (!seen_port) printf "SS_BRIDGE_PORT=\"%s\"\n", port
  }
 ' "$file" > "$tmp"
 chmod --reference="$file" "$tmp"
 if cmp -s "$file" "$tmp"; then
  rm -f "$tmp"
  info "$(sd_msg "Shadowsocks bridge settings are unchanged." "Настройки Shadowsocks Bridge не изменились.")"
  return 0
 fi
 backup="${file}.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
 cp -a "$file" "$backup"
 mv -f -- "$tmp" "$file"
 info "$(sd_msg "Bridge settings saved; local config backup: $backup" "Настройки моста сохранены. Резервная копия конфигурации: $backup")"
}
configure_bridge(){
 [[ -t 0 ]] || die "$(sd_msg "Bridge configuration requires an interactive terminal." "Для настройки моста требуется интерактивный терминал.")"
 local current_enabled="${SS_BRIDGE_ENABLED:-0}"
 local current_port="${SS_BRIDGE_PORT:-9999}"
 local enabled answer port_value candidate port_number prompt="[y/N]"
 [[ "$current_enabled" == "1" ]] && prompt="[Y/n]"
 printf '\n%s\n' "$(sd_msg "Shadowsocks bridge setup (VPS A → VPS B)" "Настройка Shadowsocks Bridge (VPS A → VPS B)")"
 printf '%s\n' "$(sd_msg "This saves the desired configuration only; it does not create or remove live bridge components." "Здесь сохраняются только параметры конфигурации: работающие компоненты моста не создаются и не удаляются.")"
 read -r -p "$(sd_msg "Enable the bridge? $prompt " "Включить мост? $prompt ")" answer
 case "$answer" in
  "") enabled="$current_enabled" ;;
  y|Y|yes|YES) enabled=1 ;;
  n|N|no|NO) enabled=0 ;;
  *) die "$(sd_msg "Please answer y or n." "Ответь y или n.")" ;;
 esac
 port_value="$current_port"
 if [[ "$enabled" == "1" ]]; then
  while true; do
   read -r -p "$(sd_msg "Bridge port for TCP + UDP [$current_port]: " "Порт моста для TCP + UDP [$current_port]: ")" candidate
   candidate="${candidate:-$current_port}"
   if [[ "$candidate" =~ ^[0-9]{1,5}$ ]]; then
    port_number=$((10#$candidate))
    if (( port_number >= 1 && port_number <= 65535 && port_number != 2222 )); then
     port_value="$port_number"
     break
    fi
   fi
   warn "$(sd_msg "Enter a numeric port from 1 to 65535, except 2222 (node control port)." "Укажи числовой порт от 1 до 65535, кроме 2222 (порт управления Node).")"
  done
 fi
 if [[ "$DRY_RUN" == "1" ]]; then
  info "$(sd_msg "Dry-run: bridge settings were not written." "Dry-run: настройки моста не записывались.")"
 else
  persist_bridge_settings "$enabled" "$port_value"
 fi
 if [[ "$current_enabled" == "1" && "$enabled" == "1" && "$current_port" != "$port_value" ]]; then
  warn "$(sd_msg "Port changed in local config only. Teardown the existing Geo Bridge before creating or attaching profiles with the new port; existing inbound/outbound/firewall state was not migrated." "Порт изменён только в локальной конфигурации. Перед созданием или подключением профилей с новым портом выполни Teardown существующего Geo Bridge: текущие inbound/outbound и правила firewall не переносились.")"
 fi
 if [[ "$current_enabled" == "1" && "$enabled" == "0" ]]; then
  warn "$(sd_msg "Local config only: existing routes keep running until eGamesAPI Teardown. Teardown removes Entry routes/outbound, service user/squad and recorded UFW rules; then review the leftover SS inbound in B's Config Profile. This wizard does not change live services." "Изменена только локальная конфигурация: текущие маршруты продолжат работать до eGamesAPI Teardown. Teardown удаляет маршруты/outbound Entry, пользователя и squad службы, а также записанные правила UFW. После этого проверь оставшийся SS inbound в Config Profile сервера B. Этот мастер не меняет работающие службы.")"
 fi
}
while (($#)); do
 case "$1" in
  --check) MODE=check;; --run) MODE=run;; --dry-run) DRY_RUN=1;; --configure-bridge) CONFIGURE_BRIDGE=1;;
  --stage) shift; (($#)) || die "$(sd_msg "--stage needs a value" "После --stage необходимо указать этап.")"; STAGE="$1";;
  -h|--help) usage; exit 0;; *) die "$(sd_msg "Unknown argument: $1" "Неизвестный аргумент: $1")";;
 esac; shift
done
export SD_MODE="$MODE" SD_DRY_RUN="$DRY_RUN"
# Export loaded port/service/domain values to child stage processes.
set -a
load_config
set +a
if [[ "$CONFIGURE_BRIDGE" == "1" ]]; then
 configure_bridge
 set -a
 load_config
 set +a
 if [[ "$DRY_RUN" == "1" ]]; then
  info "$(sd_msg "Dry-run complete. Bridge settings were not saved and no VPS service was changed." "Dry-run завершён. Настройки моста не сохранены, службы VPS не изменялись.")"
 else
  info "$(sd_msg "Configuration saved. No VPS service, firewall or Remnawave profile was changed." "Конфигурация сохранена. Службы VPS, firewall и профили Remnawave не изменялись.")"
 fi
 exit 0
fi
# eGamesAPI is a fresh-install-only stage until its partial-install recovery
# protocol is implemented and accepted. Gate before the profile wizard, backup,
# system-preparation and Remnawave stages so a rerun does not replay earlier work.
if [[ "$MODE" == "run" && ( "$STAGE" == "all" || "$STAGE" == "remnawave" ) ]]; then
 source "$ROOT_DIR/lib/egamesapi-install-state.sh"
 egamesapi_install_state_check
fi

# Shadowsocks bridge settings are opt-in and must be requested explicitly
# through --configure-bridge; a single-host --run must never prompt for cascade setup.
init_logging
stage_title() {
 local name="$1"
 case "$name" in
  preflight) sd_msg "Preflight checks" "Предварительные проверки" ;;
  backup) sd_msg "Backup" "Резервное копирование" ;;
  system) sd_msg "System preparation" "Подготовка системы" ;;
  remnawave) sd_msg "Remnawave installation" "Установка Remnawave" ;;
  api) sd_msg "Remnawave API authorization" "Авторизация Remnawave API" ;;
  adapter) sd_msg "Network adapter manual hand-off (MANUAL_REQUIRED)" "Ручная проверка сетевого адаптера (MANUAL_REQUIRED)" ;;
  proxy-stack) sd_msg "MTProxyL + HAProxy ingress" "Входящий прокси MTProxyL + HAProxy" ;;
  mtproxyl) sd_msg "MTProxyL" "MTProxyL" ;;
  haproxy) sd_msg "HAProxy" "HAProxy" ;;
  haproxy-bootstrap) sd_msg "Remnawave SNI bootstrap" "SNI bootstrap Remnawave" ;;
  haproxy-bootstrap-disable) sd_msg "Disable Remnawave SNI bootstrap" "Отключение SNI bootstrap Remnawave" ;;
  validate) sd_msg "Component validation" "Проверка компонентов" ;;
  warp-masque) sd_msg "Cloudflare WARP / MASQUE" "Cloudflare WARP / MASQUE" ;;
  routing-protection) sd_msg "Routing & Protection" "Маршрутизация и защита" ;;
  *) printf '%s' "$name" ;;
 esac
}
_installer_journal_cli() { python3 "$ROOT_DIR/lib/installer_execution_journal_cli.py" "$@"; }
_installer_journal_run_id=""
_installer_journal_begin_direct() {
 local stage mutating optional
 local -a args=() plan=()
 if [[ "$STAGE" == "all" ]]; then plan=(preflight backup system remnawave api proxy-stack validate warp-masque); else plan=("$STAGE"); fi
 for stage in "${plan[@]}"; do
  mutating=1; optional=0
  case "$stage" in preflight|validate) mutating=0;; esac
  case "$stage" in backup|api|proxy-stack|warp-masque) optional=1;; esac
  args+=(--stage "$stage:$mutating:$optional")
 done
 _installer_journal_cli begin --profile "${SD_INSTALL_PROFILE:-legacy-direct}" --entrypoint legacy-direct --owner-pid "$$" "${args[@]}"
}
run_stage() {
 local name="$1" file="$2" result=0 journal_id="" worker_run_id="" module_pid=0 outcome effect optional=0
 local module_stat="" module_state="" module_stopped=0 attempt
 local -a detail_args=()
 case "$name" in backup|api|proxy-stack|warp-masque) optional=1;; esac
 info "===== $(stage_title "$name") ====="
 if [[ -z "${SD_INSTALL_RUN_ID:-}" && -n "$_installer_journal_run_id" ]]; then
  journal_id="$_installer_journal_run_id"
  _installer_journal_cli start "$journal_id" "$name" >/dev/null || die "Could not durably start installer stage '$name'; stage was not executed."
 elif [[ -n "${SD_INSTALL_RUN_ID:-}" ]]; then
  _installer_journal_cli assert-running "$SD_INSTALL_RUN_ID" "$name" >/dev/null || die "External installer journal does not prove that stage '$name' is RUNNING; stage was not executed."
 fi
 # Propagate the verified outer run identity to the child module.
 if [[ -n "$journal_id" ]]; then export SD_INSTALL_RUN_ID="$journal_id"; fi
 worker_run_id="${journal_id:-${SD_INSTALL_RUN_ID:-}}"
 if [[ -n "$worker_run_id" ]]; then
  # The worker stops before executing the module. Register its PID + start
  # ticks + boot ID durably, then release it. If the profile owner dies while
  # this child survives, recovery can prove that the known stage worker is
  # still alive and refuse reconciliation until it exits.
  if [[ -n "$_log_file" ]]; then
   SD_FORCE_COLOR_LOGS=1 bash -c 'kill -STOP "$BASHPID"; exec bash "$1"' _ "$ROOT_DIR/modules/$file" \
     > >(tee >(sed -u 's/\x1B\[[0-9;]*m//g' >> "$_log_file")) 2>&1 &
  else
   bash -c 'kill -STOP "$BASHPID"; exec bash "$1"' _ "$ROOT_DIR/modules/$file" &
  fi
  module_pid=$!
  for ((attempt = 0; attempt < 100; attempt++)); do
   if [[ ! -r "/proc/$module_pid/stat" ]]; then break; fi
   module_stat="$(< "/proc/$module_pid/stat")"
   module_state="${module_stat##*) }"
   module_state="${module_state%% *}"
   [[ "$module_state" == T || "$module_state" == t ]] && { module_stopped=1; break; }
   sleep 0.01
  done
  if (( module_stopped == 0 )); then
   kill -KILL "$module_pid" 2>/dev/null || true
   wait "$module_pid" 2>/dev/null || true
   die "Could not establish the stage worker before execution; stage was not started."
  fi
  _installer_journal_cli worker-start "$worker_run_id" "$name" --pid "$module_pid" >/dev/null || {
   kill -KILL "$module_pid" 2>/dev/null || true
   wait "$module_pid" 2>/dev/null || true
   die "Could not durably register the stage worker; module was not executed."
  }
  if ! kill -CONT "$module_pid" 2>/dev/null; then
   wait "$module_pid" 2>/dev/null || true
   _installer_journal_cli worker-finish "$worker_run_id" "$name" --pid "$module_pid" >/dev/null || true
   die "Could not release the registered stage worker; inspect the installer journal."
  fi
  if wait "$module_pid"; then result=0; else result=$?; fi
  _installer_journal_cli worker-finish "$worker_run_id" "$name" --pid "$module_pid" >/dev/null || \
   die "Could not durably clear the completed stage worker; inspect the installer journal."
 else
  if [[ -n "$_log_file" ]]; then
   if SD_FORCE_COLOR_LOGS=1 bash "$ROOT_DIR/modules/$file" 2>&1 | tee >(sed -u 's/\x1B\[[0-9;]*m//g' >> "$_log_file"); then result=0; else result=$?; fi
  else
   if bash "$ROOT_DIR/modules/$file"; then result=0; else result=$?; fi
  fi
 fi
 if [[ -n "$journal_id" ]]; then unset SD_INSTALL_RUN_ID; fi
 if [[ -n "$journal_id" ]]; then
  case "$result" in
   0) outcome=SUCCEEDED; [[ "$name" == preflight || "$name" == validate ]] && effect=NO_CHANGE || effect=APPLIED ;;
   10)
    if (( optional )); then
     outcome=SKIPPED; effect=NO_CHANGE
    else
     outcome=FAILED
     if [[ "$name" == preflight || "$name" == validate || "$name" == routing-protection ]]; then
      effect=NO_CHANGE; detail_args=(--detail required-stage-returned-skip)
     else
      effect=UNKNOWN
     fi
    fi
    ;;
   12) outcome=MANUAL_REQUIRED; [[ "$name" == preflight || "$name" == validate ]] && effect=NO_CHANGE || effect=APPLIED ;;
   11) outcome=FAILED; effect=UNKNOWN ;;
   *) outcome=FAILED; [[ "$name" == preflight || "$name" == validate ]] && effect=NO_CHANGE || effect=UNKNOWN ;;
  esac
  [[ "$outcome" == FAILED && "$effect" == NO_CHANGE ]] && detail_args=(--detail non-mutating-stage-failed)
  _installer_journal_cli finish "$journal_id" "$name" --outcome "$outcome" --exit-code "$result" --effect-state "$effect" "${detail_args[@]}" >/dev/null || die "Could not durably record installer stage '$name'; inspect the execution journal."
  if (( result != 0 )) && { [[ "$outcome" == FAILED ]] || [[ "$STAGE" != all ]]; }; then
   _installer_journal_cli finish-run "$journal_id" >/dev/null || true
  fi
  if (( result != 0 )) && [[ "$STAGE" == all && "$optional" -eq 0 && "$outcome" == MANUAL_REQUIRED ]]; then
   _installer_journal_cli finish-run "$journal_id" --cancelled >/dev/null || true
  fi
 fi
 return "$result"
}
MANUAL_STAGES=()
run_optional_stage() {
 local name="$1" file="$2" result
 if run_stage "$name" "$file"; then
  return 0
 else
  result=$?
  if (( result == 10 )); then
   info "$(sd_msg "Optional stage $(stage_title "$name") skipped." "Необязательный этап «$(stage_title "$name")» пропущен.")"
   return 0
  elif (( result == 11 )); then
   warn "$(sd_msg "Optional stage $(stage_title "$name") failed with an uncertain effect; stopping for journal reconciliation." "Необязательный этап «$(stage_title "$name")» завершился с неопределённым результатом; остановка до сверки журнала.")"
   return 11
  elif (( result == 12 )); then
   MANUAL_STAGES+=("$name")
   warn "$(sd_msg "Optional stage $(stage_title "$name") requires MANUAL_REQUIRED hand-off; continuing without claiming it was configured." "Для необязательного этапа «$(stage_title "$name")» требуется MANUAL_REQUIRED: продолжаем без заявления, что он настроен.")"
   return 0
  fi
  return "$result"
 fi
}
if [[ "$MODE" == "run" && "$DRY_RUN" == "0" && -z "${SD_INSTALL_RUN_ID:-}" ]]; then
 case "$STAGE" in all|preflight|backup|system|remnawave|api|adapter|proxy-stack|mtproxyl|haproxy|haproxy-bootstrap|haproxy-bootstrap-disable|validate|warp-masque|routing-protection) ;;
  *) die "$(sd_msg "Unknown stage: $STAGE" "Неизвестный этап: $STAGE")" ;;
 esac
 _installer_journal_run_id="$(_installer_journal_begin_direct)" || die "Could not initialize the durable installer execution journal; no stage was started."
fi
if [[ "$STAGE" == all ]]; then
 run_stage preflight 00-preflight.sh
 if [[ "$MODE" == run ]]; then
  run_optional_stage backup 07-backup.sh
  run_stage system 01-system.sh; run_stage remnawave 02-remnawave.sh
  run_optional_stage api 11-remnawave-api.sh
  run_optional_stage proxy-stack 15-proxy-stack.sh
  run_stage validate 06-validation.sh
  run_optional_stage warp-masque 08-warp-masque.sh
 fi
else
 case "$STAGE" in
  preflight) run_stage "$STAGE" 00-preflight.sh;; system) run_stage "$STAGE" 01-system.sh;;
  remnawave) run_stage "$STAGE" 02-remnawave.sh;; api) run_stage "$STAGE" 11-remnawave-api.sh;; adapter) run_stage "$STAGE" 03-network-adapter.sh;;
  # In profile orchestration, preserve exit 10 so the caller can report
  # an intentional optional skip instead of a false successful installation.
  proxy-stack) run_stage "$STAGE" 15-proxy-stack.sh;;
  mtproxyl) run_stage "$STAGE" 04-mtproxyl.sh;; haproxy) run_stage "$STAGE" 05-haproxy.sh;; haproxy-bootstrap) run_stage "$STAGE" 13-haproxy-bootstrap.sh;;
  validate) run_stage "$STAGE" 06-validation.sh;; haproxy-bootstrap-disable) run_stage "$STAGE" 14-haproxy-bootstrap-disable.sh;; backup) run_stage "$STAGE" 07-backup.sh;; warp-masque) run_stage "$STAGE" 08-warp-masque.sh;;
  routing-protection) run_stage "$STAGE" 12-routing-protection.sh;;
  *) die "$(sd_msg "Unknown stage: $STAGE" "Неизвестный этап: $STAGE")";; esac
fi

if [[ "$STAGE" == all && "$MODE" == run && "${#MANUAL_STAGES[@]}" -gt 0 ]]; then
 warn "$(sd_msg "MANUAL_REQUIRED stages still need operator completion and runtime verification: ${MANUAL_STAGES[*]}. The direct run is not fully deployed." "Требуется ручная настройка и проверка runtime для этапов: ${MANUAL_STAGES[*]}. Прямой запуск не считается полностью завершённым.")"
fi
if [[ -n "$_installer_journal_run_id" ]]; then
 _installer_journal_cli finish-run "$_installer_journal_run_id" || die "Installer execution journal did not reach a terminal safe state; inspect it before retrying."
fi
