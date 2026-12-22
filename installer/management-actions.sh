#!/usr/bin/env bash
# Stable, allow-listed management action dispatch shared by TUI and CLI.
# This is an application boundary, not a menu renderer.
set -Eeuo pipefail

management_action() {
  local action_id="${1:-}"
  (($# > 0)) && shift

  case "$action_id" in
    backup.create)
      (($# == 0)) || { printf 'ERROR: backup.create does not accept arguments.\n' >&2; return 2; }
      [[ -t 0 && -t 1 ]] || { printf 'ERROR: backup.create requires an interactive TTY.\n' >&2; return 1; }
      bash "$ROOT_DIR/modules/07-backup.sh" create
      ;;
    routing.generation.source.select)
      local source=""
      while (($#)); do
        case "$1" in
          --source)
            [[ -z "$source" && $# -ge 2 && ( "$2" == local || "$2" == github ) ]] || {
              printf 'ERROR: --source requires local or github and may be used once.\n' >&2
              return 2
            }
            source="$2"
            shift 2
            ;;
          *)
            printf 'ERROR: unknown routing.generation.source.select argument: %s\n' "$1" >&2
            return 2
            ;;
        esac
      done
      [[ -n "$source" ]] || { printf 'ERROR: --source local|github is required.\n' >&2; return 2; }
      [[ -t 0 && -t 1 ]] || { printf 'ERROR: routing.generation.source.select requires an interactive TTY.\n' >&2; return 1; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set "$source"
      ;;
    routing.dlc.prepare)
      (($# == 0)) || { printf 'ERROR: routing.dlc.prepare does not accept arguments.\n' >&2; return 2; }
      [[ -t 0 && -t 1 ]] || { printf 'ERROR: routing.dlc.prepare requires an interactive TTY.\n' >&2; return 1; }
      [[ "$EUID" -eq 0 ]] || { printf 'ERROR: routing.dlc.prepare requires root privileges.\n' >&2; return 1; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc-action
      ;;
    routing.sources.edit)
      (($# == 0)) || { printf 'ERROR: routing.sources.edit does not accept arguments.\n' >&2; return 2; }
      [[ -t 0 && -t 1 ]] || { printf 'ERROR: routing.sources.edit requires an interactive TTY.\n' >&2; return 1; }
      [[ "$EUID" -eq 0 ]] || { printf 'ERROR: routing.sources.edit requires root privileges.\n' >&2; return 1; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit
      ;;
    routing.sources.provider.select)
      (($# == 0)) || { printf 'ERROR: routing.sources.provider.select does not accept arguments.\n' >&2; return 2; }
      [[ -t 0 && -t 1 ]] || { printf 'ERROR: routing.sources.provider.select requires an interactive TTY.\n' >&2; return 1; }
      [[ "$EUID" -eq 0 ]] || { printf 'ERROR: routing.sources.provider.select requires root privileges.\n' >&2; return 1; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select
      ;;
    backup.list)
      (($# == 0)) || { printf 'ERROR: backup.list does not accept arguments.\n' >&2; return 2; }
      bash "$ROOT_DIR/modules/07-backup.sh" list
      ;;
    diagnostics.cascade.audit)
      if (($# != 2)) || [[ "$1" != --role || ( "$2" != A && "$2" != B ) ]]; then
        printf 'ERROR: diagnostics.cascade.audit requires --role A|B.\n' >&2
        return 2
      fi
      bash "$ROOT_DIR/checks/cascade-audit.sh" "$2"
      ;;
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
    routing.sourceupdates.report)
      (($# == 0)) || { printf 'ERROR: routing.sourceupdates.report does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/source_auto_update.py" report
      ;;
    routing.sourceupdates.inspect)
      { (($# == 0)) || { (($# == 1)) && [[ "$1" == --json ]]; }; } || {
        printf 'ERROR: routing.sourceupdates.inspect accepts only optional --json.\n' >&2
        return 2
      }
      python3 "$ROOT_DIR/lib/routing/source_auto_update.py" status
      ;;
    routing.clientwhitelist.sourcespreview)
      (($# == 0)) || { printf 'ERROR: routing.clientwhitelist.sourcespreview does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-source-preview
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
    ingress.providers.inspect)
      local -a args=(--services-env "$ROOT_DIR/config/services.env")
      local runtime_report_seen=0 json_seen=0
      while (($#)); do
        case "$1" in
          --runtime-report)
            if (( runtime_report_seen )) || (($# < 2)) || [[ -z "$2" || "$2" == --* ]]; then
              printf 'ERROR: --runtime-report requires one non-empty path and may be used once.\n' >&2
              return 2
            fi
            args+=(--runtime-report "$2")
            runtime_report_seen=1
            shift 2
            ;;
          --json)
            if (( json_seen )); then
              printf 'ERROR: --json may be used once.\n' >&2
              return 2
            fi
            args+=(--json)
            json_seen=1
            shift
            ;;
          *)
            printf 'ERROR: unknown ingress.providers.inspect argument: %s\n' "$1" >&2
            return 2
            ;;
        esac
      done
      python3 "$ROOT_DIR/checks/ingress-provider-discover.py" "${args[@]}"
      ;;
    routing.domain.inspect.full)
      (($# == 0)) || {
        printf 'ERROR: routing.domain.inspect.full does not accept arguments.\n' >&2
        return 2
      }
      python3 "$ROOT_DIR/lib/domain_route_inspector.py"
      ;;
    protection.xrayserverguard.profiles.select)
      (($# == 0)) || { printf 'ERROR: protection.xrayserverguard.profiles.select does not accept arguments.\\n' >&2; return 2; }
      [[ -t 0 && -t 2 ]] || { printf 'ERROR: Server Guard Config Profile selection requires an interactive TTY.\\n' >&2; return 10; }
      python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile
      ;;
    protection.xrayserverguard.profiles.select)
      (($# == 0)) || { printf 'ERROR: protection.xrayserverguard.profiles.select does not accept arguments.\\n' >&2; return 2; }
      [[ -t 0 && -t 2 ]] || { printf 'ERROR: Server Guard Config Profile selection requires an interactive TTY.\\n' >&2; return 10; }
      python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile
      ;;
    protection.xrayserverguard.inspect)
      if (($# != 2)) || [[ "$1" != --profile-name || -z "$2" || "$2" == --* ]]; then
        printf 'ERROR: protection.xrayserverguard.inspect requires --profile-name NAME.\n' >&2
        return 2
      fi
      python3 "$ROOT_DIR/lib/routing/server_guard.py" inspect --profile-name "$2"
      ;;
    protection.xrayserverguard.preview)
      if (($# != 2)) || [[ "$1" != --profile-name || -z "$2" || "$2" == --* ]]; then
        printf 'ERROR: protection.xrayserverguard.preview requires --profile-name NAME.\n' >&2
        return 2
      fi
      python3 "$ROOT_DIR/lib/routing/server_guard.py" preview --profile-name "$2"
      ;;
    protection.xrayserverguard.rollbackpreview)
      local profile_name="" backup_path=""
      while (($#)); do
        case "$1" in
          --profile-name)
            [[ -z "$profile_name" && $# -ge 2 && -n "$2" && "$2" != --* ]] || { printf 'ERROR: --profile-name requires one value and may be used once.\n' >&2; return 2; }
            profile_name="$2"; shift 2 ;;
          --backup)
            [[ -z "$backup_path" && $# -ge 2 && -n "$2" && "$2" != --* ]] || { printf 'ERROR: --backup requires one value and may be used once.\n' >&2; return 2; }
            backup_path="$2"; shift 2 ;;
          *) printf 'ERROR: unknown protection.xrayserverguard.rollbackpreview argument: %s\n' "$1" >&2; return 2 ;;
        esac
      done
      [[ -n "$profile_name" ]] || { printf 'ERROR: --profile-name is required.\n' >&2; return 2; }
      local -a rollback_args=(rollback-preview --profile-name "$profile_name")
      [[ -z "$backup_path" ]] || rollback_args+=(--backup "$backup_path")
      python3 "$ROOT_DIR/lib/routing/server_guard.py" "${rollback_args[@]}"
      ;;
    protection.xrayserverguard.backups.list)
      if (($# != 2)) || [[ "$1" != --profile-name || -z "$2" || "$2" == --* ]]; then
        printf 'ERROR: protection.xrayserverguard.backups.list requires --profile-name NAME.\n' >&2
        return 2
      fi
      python3 "$ROOT_DIR/lib/routing/server_guard.py" list-backups --profile-name "$2"
      ;;
    protection.xrayserverguard.allowlist.inspect)
      (($# == 0)) || { printf 'ERROR: protection.xrayserverguard.allowlist.inspect does not accept arguments.\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status
      ;;
    routing.clientprotection.preview)
      (($# == 0)) || { printf 'ERROR: routing.clientprotection.preview does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/client_protection.py" preview
      ;;
    routing.clientwhitelist.disablepreview)
      (($# == 0)) || { printf 'ERROR: routing.clientwhitelist.disablepreview does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/client_protection.py" disable-preview
      ;;
    routing.clientwhitelist.inspect)
      (($# == 0)) || { printf 'ERROR: routing.clientwhitelist.inspect does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/client_protection.py" status
      ;;
    remnawave.users.audit)
      (($# == 0)) || { printf 'ERROR: remnawave.users.audit does not accept arguments.\n' >&2; return 2; }
      bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" audit
      ;;
    remnawave.clienttemplates.inspect)
      (($# == 0)) || { printf 'ERROR: remnawave.clienttemplates.inspect does not accept arguments.\\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/whitelist/api.py" inspect-client-xray
      ;;
    protection.nftablesguard.status)
      (($# == 0)) || { printf 'ERROR: protection.nftablesguard.status does not accept arguments.\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/nft_guard.py" status
      ;;
    protection.nftablesguard.disablepreview)
      (($# == 0)) || { printf 'ERROR: protection.nftablesguard.disablepreview does not accept arguments.\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable-preview
      ;;
    protection.nftablesguard.restorepreview)
      if (($# != 2)) || [[ "$1" != --backup || -z "$2" ]]; then
        printf 'ERROR: protection.nftablesguard.restorepreview requires --backup PATH.\n' >&2
        return 2
      fi
      python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore-preview --backup "$2"
      ;;
    protection.nftablesguard.preview)
      (($# == 0)) || { printf 'ERROR: protection.nftablesguard.preview does not accept arguments.\n' >&2; return 2; }
      python3 "$ROOT_DIR/lib/routing/protection_manager.py" nftables-guard-preview
      ;;
    *)
      printf 'ERROR: unknown management action ID: %s\n' "$action_id" >&2
      return 2
      ;;
  esac
}
