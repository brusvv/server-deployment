#!/usr/bin/env bash
set -Eeuo pipefail

: "${SD_ROOT:=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)}"
: "${SD_MODE:=check}"
: "${SD_DRY_RUN:=0}"

_log_dir="${SD_LOG_DIR:-/var/log/server-deployment}"
_log_file=""

_now() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

_log() {
  local level="$1" line rendered prefix="" timestamp message
  shift

  timestamp="$(_now)"
  message="$*"
  line="[$timestamp] [$level] $message"
  rendered="$line"

  if [[ ( -t 2 || "${SD_FORCE_COLOR_LOGS:-0}" == "1" ) && -z "${NO_COLOR:-}" && "${TERM:-}" != "dumb" ]]; then
    case "$level" in
      INFO)  prefix=$'\033[36m' ;;
      WARN)  prefix=$'\033[33m' ;;
      ERROR) prefix=$'\033[31m' ;;
      *)     prefix="" ;;
    esac
    if [[ -n "$prefix" ]]; then
      # Keep ANSI styling on the timestamp/level prefix only.
      rendered="${prefix}[$timestamp] [$level]"$'\033[0m'" $message"
    fi
  fi

  printf '%s\n' "$rendered" >&2
  [[ -z "$_log_file" ]] || printf '%s\n' "$line" >>"$_log_file"
}
# Resolve operator-facing text without translating protocol names, CLI flags or config keys.
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

# Shared terminal UI primitives for installer stages.
_ui_color() {
  local style="$1" text="$2"
  if [[ ( -t 1 || "${SD_FORCE_COLOR_LOGS:-0}" == "1" ) && -z "${NO_COLOR:-}" && "${TERM:-}" != "dumb" ]]; then
    printf '\033[%sm%s\033[0m' "$style" "$text"
  else
    printf '%s' "$text"
  fi
}

# Readline ignores ANSI sequences wrapped in these markers when calculating
# prompt width. Keep prompts highlighted without breaking cursor positioning.
_ui_prompt_text() {
  local text="$1"
  if [[ -r /dev/tty && -w /dev/tty && -z "${NO_COLOR:-}" && "${TERM:-}" != "dumb" ]]; then
    printf '\\001\\033[1;36m\\002%s\\001\\033[0m\\002' "$text"
  else
    printf '%s' "$text"
  fi
}

_ui_heading() {
  printf '\n'
  _ui_color "1;36" "◆ $*"
  printf '\n'
  _ui_color "2" "────────────────────────────────────────────────────────"
  printf '\n'
}

_ui_step() {
  local number="$1"
  shift
  printf '  '
  _ui_color "1;36" "[$number]"
  printf '  %s\n' "$*"
}

_ui_status() {
  local kind="$1" symbol style
  shift
  case "$kind" in
    success) symbol='✓'; style='1;32' ;;
    info)    symbol='·'; style='1;36' ;;
    warning) symbol='!'; style='1;33' ;;
    error)   symbol='✗'; style='1;31' ;;
    *)       symbol='•'; style='1;37' ;;
  esac
  printf '  '
  _ui_color "$style" "$symbol"
  printf '  %s\n' "$*"
}

_ui_note() {
  local kind="$1" label style language="${SD_LANGUAGE:-ru}"
  shift
  case "$kind" in
    warning) if [[ "$language" == ru ]]; then label='ВНИМАНИЕ'; else label='WARNING'; fi; style='1;33' ;;
    info)    if [[ "$language" == ru ]]; then label='ИНФО'; else label='INFO'; fi; style='1;36' ;;
    danger)  if [[ "$language" == ru ]]; then label='ОГРАНИЧЕНИЕ'; else label='LIMITATION'; fi; style='1;31' ;;
    *)       if [[ "$language" == ru ]]; then label='ПРИМЕЧАНИЕ'; else label='NOTE'; fi; style='1;37' ;;
  esac
  printf '  '
  _ui_color "$style" "[$label]"
  printf ' %s\n' "$*"
}
have() {
  command -v "$1" >/dev/null 2>&1
}

init_logging() {
  [[ "${SD_MODE:-check}" == "run" && "${SD_DRY_RUN:-0}" != "1" ]] || return 0
  if [[ "${EUID:-$(id -u)}" == 0 ]]; then
    install -d -m 0700 "$_log_dir"
    _log_file="$(mktemp "$_log_dir/run-$(date -u +%Y%m%dT%H%M%SZ).XXXXXX.log")"
    chmod 0600 "$_log_file"
  fi
}

require_root() {
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "$(sd_msg "Run as root (sudo)." "Запусти команду от root (через sudo).")"
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "$(sd_msg "Check/dry-run mode: no changes." "Режим проверки/dry-run: изменения не вносятся.")"
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "$(sd_msg "Interactive confirmation requires a terminal." "Для подтверждения требуется интерактивный терминал.")"

  local answer suffix
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then suffix="[да/нет]"; else suffix="[y/N]"; fi
  local prompt
  prompt="$(_ui_prompt_text "$1 $suffix ")"
  read -e -r -p "$prompt" answer </dev/tty || return 1
  case "${answer,,}" in
    y|yes|да|д) return 0 ;;
    n|no|нет|н|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "$(sd_msg "Backup created: $backup" "Резервная копия создана: $backup")"
}
