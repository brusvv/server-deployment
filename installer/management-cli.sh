#!/usr/bin/env bash
# Non-interactive management command adapter.
# Interactive navigation remains in installer/manage.sh.
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"

usage() {
  cat <<'USAGE'
Server Deployment management CLI

Usage:
  manage.sh --help
  manage.sh routing status --json
  manage.sh ingress haproxy-bootstrap status [--json]
  manage.sh ingress mtproxyl inspect

Commands:
  routing status --json
      Read-only routing/protection status snapshot (JSON).
  ingress haproxy-bootstrap status [--json]
      Read-only status of the managed SNI bootstrap lifecycle.
  ingress mtproxyl inspect
      Read-only inspection of MTProxyL and its HAProxy runtime.

With no arguments, manage.sh opens the interactive management menu.
Mutating commands are intentionally not exposed by this initial CLI adapter.
USAGE
}

fail_usage() {
  printf 'ERROR: %s\n\n' "$1" >&2
  usage >&2
  exit 2
}

load_runtime_config() {
  source "$ROOT_DIR/lib/common.sh"
  source "$ROOT_DIR/lib/config.sh"
  load_config
}

if (($# == 0)); then
  if [[ ! -t 0 || ! -t 1 ]]; then
    printf 'ERROR: interactive management requires a terminal; use a documented CLI command or --help.\n' >&2
    exit 2
  fi
  exec bash "$ROOT_DIR/installer/manage.sh"
fi

case "$1" in
  -h|--help|help)
    (($# == 1)) || fail_usage "--help does not accept additional arguments"
    usage
    exit 0
    ;;
  routing)
    [[ "${2:-}" == status ]] || fail_usage "expected: routing status --json"
    [[ "${3:-}" == --json && $# -eq 3 ]] || fail_usage "routing status currently requires --json"
    exec python3 "$ROOT_DIR/lib/routing/protection_manager.py" status
    ;;
  ingress)
    case "${2:-}" in
      haproxy-bootstrap)
        [[ "${3:-}" == status ]] || fail_usage "expected: ingress haproxy-bootstrap status [--json]"
        if (($# > 4)) || { (($# == 4)) && [[ "$4" != --json ]]; }; then
          fail_usage "unexpected haproxy-bootstrap status arguments"
        fi
        load_runtime_config
        args=(
          --services-env "$ROOT_DIR/config/services.env"
          --config "$HAPROXY_CONFIG"
          --service "$HAPROXY_SERVICE"
          status
        )
        if (($# == 4)); then args+=(--json); fi
        exec python3 "$ROOT_DIR/lib/haproxy_bootstrap_manager.py" "${args[@]}"
        ;;
      mtproxyl)
        [[ "${3:-}" == inspect && $# -eq 3 ]] || fail_usage "expected: ingress mtproxyl inspect"
        load_runtime_config
        exec python3 "$ROOT_DIR/checks/mtproxyl-runtime-inspect.py" \
          --settings "$MTPROXYL_SETTINGS" \
          --config "$HAPROXY_CONFIG" \
          --service "$HAPROXY_SERVICE" \
          --binary "$HAPROXY_BIN" \
          --target-public-port "${PUBLIC_HTTPS_PORT:-443}"
        ;;
      *)
        fail_usage "unknown ingress command: ${2:-<missing>}"
        ;;
    esac
    ;;
  *)
    fail_usage "unknown command: $1"
    ;;
esac
