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

  if [[ ( -t 2 || "${SD_FORCE_COLOR_LOGS:-0}" == "1" ) && -z "${NO_COLOR:-}" ]]; then
    case "$level" in
      INFO)  prefix=

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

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
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "Run as root (sudo)."
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "Check/dry-run mode: no changes."
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "Interactive confirmation requires a terminal."

  local answer
  # Readline provides consistent Backspace/Ctrl+U editing. Accept physical
  # Y/N keys typed under the Russian layout as well (Н/Т).
  read -e -r -p "$1 [y/N] " answer </dev/tty || return 1
  case "$answer" in
    [Yy]|[Нн]) return 0 ;;
    [Nn]|[Тт]|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "Backup created: $backup"
}
\033[36m' ;;
      WARN)  prefix=

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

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
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "Run as root (sudo)."
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "Check/dry-run mode: no changes."
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "Interactive confirmation requires a terminal."

  local answer
  # Readline provides consistent Backspace/Ctrl+U editing. Accept physical
  # Y/N keys typed under the Russian layout as well (Н/Т).
  read -e -r -p "$1 [y/N] " answer </dev/tty || return 1
  case "$answer" in
    [Yy]|[Нн]) return 0 ;;
    [Nn]|[Тт]|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "Backup created: $backup"
}
\033[33m' ;;
      ERROR) prefix=

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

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
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "Run as root (sudo)."
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "Check/dry-run mode: no changes."
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "Interactive confirmation requires a terminal."

  local answer
  # Readline provides consistent Backspace/Ctrl+U editing. Accept physical
  # Y/N keys typed under the Russian layout as well (Н/Т).
  read -e -r -p "$1 [y/N] " answer </dev/tty || return 1
  case "$answer" in
    [Yy]|[Нн]) return 0 ;;
    [Nn]|[Тт]|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "Backup created: $backup"
}
\033[31m' ;;
      *)     prefix="" ;;
    esac
    if [[ -n "$prefix" ]]; then
      # Keep the ANSI styling on the timestamp/level prefix only. The message
      # remains plain text for readability and clean terminal selection.
      rendered="${prefix}[$timestamp] [$level]"

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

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
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "Run as root (sudo)."
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "Check/dry-run mode: no changes."
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "Interactive confirmation requires a terminal."

  local answer
  # Readline provides consistent Backspace/Ctrl+U editing. Accept physical
  # Y/N keys typed under the Russian layout as well (Н/Т).
  read -e -r -p "$1 [y/N] " answer </dev/tty || return 1
  case "$answer" in
    [Yy]|[Нн]) return 0 ;;
    [Nn]|[Тт]|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "Backup created: $backup"
}
\033[0m'" $message"
    fi
  fi

  printf '%s\n' "$rendered" >&2
  [[ -z "$_log_file" ]] || printf '%s\n' "$line" >>"$_log_file"
}

info() { _log INFO "$@"; }
warn() { _log WARN "$@"; }
err()  { _log ERROR "$@"; }
die()  { err "$*"; exit 1; }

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
  [[ "${EUID:-$(id -u)}" == 0 ]] || die "Run as root (sudo)."
}

confirm() {
  [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || {
    warn "Check/dry-run mode: no changes."
    return 1
  }
  [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
  [[ -r /dev/tty && -w /dev/tty ]] || die "Interactive confirmation requires a terminal."

  local answer
  # Readline provides consistent Backspace/Ctrl+U editing. Accept physical
  # Y/N keys typed under the Russian layout as well (Н/Т).
  read -e -r -p "$1 [y/N] " answer </dev/tty || return 1
  case "$answer" in
    [Yy]|[Нн]) return 0 ;;
    [Nn]|[Тт]|"") return 1 ;;
    *) return 1 ;;
  esac
}

backup_file() {
  [[ -e "$1" ]] || return 0
  local backup
  backup="$1.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}.${RANDOM}"
  cp -a "$1" "$backup"
  chmod go-rwx "$backup" 2>/dev/null || true
  info "Backup created: $backup"
}
