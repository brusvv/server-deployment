#!/usr/bin/env bash
# Stable, allow-listed management action dispatch shared by TUI and CLI.
# This is an application boundary, not a menu renderer.
set -Eeuo pipefail

management_action() {
  local action_id="${1:-}"
  (($# > 0)) && shift

  case "$action_id" in
    routing.domain.inspect.quick)
      if (($# > 1)) || { (($# == 1)) && [[ "$1" != --all-inbounds ]]; }; then
        printf 'ERROR: routing.domain.inspect.quick accepts only optional --all-inbounds.\\n' >&2
        return 2
      fi
      local -a args=(--quick)
      if (($# == 1)); then args+=(--all-inbounds); fi
      python3 "$ROOT_DIR/lib/domain_route_inspector.py" "${args[@]}"
      ;;
    system.validate)
      (($# == 0)) || {
        printf 'ERROR: system.validate does not accept arguments.\n' >&2
        return 2
      }
      bash "$ROOT_DIR/install.sh" --check
      ;;
    system.overview.inspect)
      { (($# == 1)) && [[ "$1" == --json ]]; } || {
        printf 'ERROR: system.overview.inspect requires --json.\n' >&2
        return 2
      }
      python3 "$ROOT_DIR/lib/system_overview.py" --json
      ;;
    routing.sourceupdates.inspect)
      { (($# == 0)) || { (($# == 1)) && [[ "$1" == --json ]]; }; } || {
        printf 'ERROR: routing.sourceupdates.inspect accepts only optional --json.\n' >&2
        return 2
      }
      python3 "$ROOT_DIR/lib/routing/source_auto_update.py" status
      ;;
    routing.sources.list)
      { (($# == 0)) || { (($# == 1)) && [[ "$1" == --json ]]; }; } || {
        printf 'ERROR: routing.sources.list accepts only optional --json.\n' >&2
        return 2
      }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-show
      ;;
    routing.status.inspect)
      if (($# > 1)) || { (($# == 1)) && [[ "$1" != --json ]]; }; then
        printf 'ERROR: routing.status.inspect accepts only optional --json.\n' >&2
        return 2
      fi
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" status
      ;;
    haproxy.bootstrap.inspect)
      if (($# > 1)) || { (($# == 1)) && [[ "$1" != --json ]]; }; then
        printf 'ERROR: haproxy.bootstrap.inspect accepts only optional --json.\n' >&2
        return 2
      fi
      local -a args=(
        --services-env "$ROOT_DIR/config/services.env"
        --config "$HAPROXY_CONFIG"
        --service "$HAPROXY_SERVICE"
        status
      )
      if (($# == 1)); then args+=(--json); fi
      python3 "$ROOT_DIR/lib/haproxy_bootstrap_manager.py" "${args[@]}"
      ;;
    mtproxyl.runtime.inspect)
      if (($# > 1)) || { (($# == 1)) && [[ "$1" != --json ]]; }; then
        printf 'ERROR: mtproxyl.runtime.inspect accepts only optional --json.\n' >&2
        return 2
      fi
      local -a args=()
      if (($# == 1)); then args+=(--json); fi
      python3 "$ROOT_DIR/checks/mtproxyl-runtime-inspect.py" \
        --settings "$MTPROXYL_SETTINGS" \
        --config "$HAPROXY_CONFIG" \
        --service "$HAPROXY_SERVICE" \
        --binary "$HAPROXY_BIN" \
        --target-public-port "${PUBLIC_HTTPS_PORT:-443}" \
        "${args[@]}"
      ;;
    *)
      printf 'ERROR: unknown management action ID: %s\n' "$action_id" >&2
      return 2
      ;;
  esac
}
