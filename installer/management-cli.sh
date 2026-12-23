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
  manage.sh status --json
  manage.sh preflight config
  manage.sh diagnostics cascade-audit --role A|B
  manage.sh backup list
  manage.sh remnawave users audit
  manage.sh routing status --json
  manage.sh routing inspect [--all-inbounds]
  manage.sh routing diagnostics
  manage.sh routing protection xray-server-guard (inspect|preview|rollback-preview|backups) --profile-name NAME [--backup PATH]
  manage.sh routing protection xray-server-guard allowlist-status
  manage.sh routing protection nftables-guard preview
  manage.sh routing protection client-whitelist status
  manage.sh routing protection client-whitelist disable-preview
  manage.sh routing protection client-protection preview
  manage.sh routing subscriptions inspect-xray-template
  manage.sh routing sources --json|client-whitelist-preview
  manage.sh routing updates status --json
  manage.sh routing updates report
  manage.sh ingress haproxy-bootstrap status [--json]
  manage.sh ingress mtproxyl inspect [--json]
  manage.sh ingress providers inspect [--runtime-report PATH] [--json]

Commands:
  preflight config
      Run the read-only installer configuration preflight (human-readable output).
  diagnostics cascade-audit --role A|B
      Run the read-only cascade audit for the selected VPS role.
  backup list
      List local backup archives and validate each archive (requires root).
  remnawave users audit
      Interactive read-only user and Node reconciliation audit (requires root and TTY).
  status --json
      Read-only host and deployment overview snapshot (JSON; partial v1).
  routing inspect [--all-inbounds]
      Run a read-only quick domain route inspection.
  routing diagnostics
      Run the full read-only domain route diagnostics report.
  routing protection xray-server-guard (inspect|preview|rollback-preview|backups) --profile-name NAME [--backup PATH]
      Read-only Server RU Guard inspection, plan/rollback preview, or backup listing.
  routing protection xray-server-guard allowlist-status
      Read-only inspection of manually curated Server RU Guard allowlist entries.
  routing protection nftables-guard preview
      Read-only preview of nftables RU Guard rules and managed files.
  routing protection client-whitelist status
      Read-only lifecycle status of Client Whitelist template protection.
  routing protection client-whitelist disable-preview
      Read-only check of conflicts before restoring original client templates.
  routing protection client-protection preview
      Read-only preview of Response Rules scope and Client Whitelist template changes.
  routing subscriptions inspect-xray-template
      Read-only inspection of Xray template outbound tags, Remnawave directives and Panel Host binding.
  routing status --json
      Read-only routing/protection status snapshot (JSON).
  routing sources --json
      Read-only active routing domain-source provider summary (JSON).
  routing sources client-whitelist-preview
      Read-only preview of the resolved Client Whitelist source set.
  routing updates status --json
      Read-only scheduled routing source-update status (JSON).
  routing updates report
      Read-only last routing source-update report.
  ingress haproxy-bootstrap status [--json]
      Read-only status of the managed SNI bootstrap lifecycle.
  ingress mtproxyl inspect [--json]
      Read-only inspection of MTProxyL and its HAProxy runtime.
  ingress providers inspect [--json]
      Read-only provider discovery. Optionally consume an existing MTProxyL runtime-inspector JSON report; never runs the inspector, and applies evidence only to the MTProxyL provider.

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
  source "$ROOT_DIR/installer/management-actions.sh"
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
  preflight)
    [[ "${2:-}" == config && $# -eq 2 ]] || fail_usage "expected: preflight config"
    source "$ROOT_DIR/installer/management-actions.sh"
    management_action system.validate
    ;;
  status)
    [[ "${2:-}" == --json && $# -eq 2 ]] || fail_usage "expected: status --json"
    source "$ROOT_DIR/installer/management-actions.sh"
    management_action system.overview.inspect --json
    ;;
  backup)
    [[ "${2:-}" == list && $# -eq 2 ]] || fail_usage "expected: backup list"
    source "$ROOT_DIR/installer/management-actions.sh"
    management_action backup.list
    ;;
  diagnostics)
    [[ "${2:-}" == cascade-audit && "${3:-}" == --role && ( "${4:-}" == A || "${4:-}" == B ) && $# -eq 4 ]] || fail_usage "expected: diagnostics cascade-audit --role A|B"
    source "$ROOT_DIR/installer/management-actions.sh"
    management_action diagnostics.cascade.audit --role "$4"
    ;;
  remnawave)
    [[ "${2:-}" == users && "${3:-}" == audit && $# -eq 3 ]] || fail_usage "expected: remnawave users audit"
    [[ -t 0 && -t 1 ]] || fail_usage "remnawave users audit requires an interactive TTY"
    source "$ROOT_DIR/installer/management-actions.sh"
    management_action remnawave.users.audit
    ;;
  routing)
    case "${2:-}" in
      inspect)
        if (($# > 3)) || { (($# == 3)) && [[ "$3" != --all-inbounds ]]; }; then
          fail_usage "expected: routing inspect [--all-inbounds]"
        fi
        source "$ROOT_DIR/installer/management-actions.sh"
        if (($# == 3)); then management_action routing.domain.inspect.quick --all-inbounds
        else management_action routing.domain.inspect.quick; fi
        ;;
      diagnostics)
        [[ $# -eq 2 ]] || fail_usage "expected: routing diagnostics"
        source "$ROOT_DIR/installer/management-actions.sh"
        management_action routing.domain.inspect.full
        ;;
      status)
        [[ "${3:-}" == --json && $# -eq 3 ]] || fail_usage "routing status currently requires --json"
        source "$ROOT_DIR/installer/management-actions.sh"
        management_action routing.status.inspect --json
        ;;
      sources)
        source "$ROOT_DIR/installer/management-actions.sh"
        case "${3:-}" in
          --json)
            [[ $# -eq 3 ]] || fail_usage "unexpected routing sources arguments"
            management_action routing.sources.list --json
            ;;
          client-whitelist-preview)
            [[ $# -eq 3 ]] || fail_usage "expected: routing sources client-whitelist-preview"
            management_action routing.clientwhitelist.sourcespreview
            ;;
          *) fail_usage "expected: routing sources --json|client-whitelist-preview" ;;
        esac
        ;;
      updates)
        source "$ROOT_DIR/installer/management-actions.sh"
        case "${3:-}" in
          status)
            [[ "${4:-}" == --json && $# -eq 4 ]] || fail_usage "expected: routing updates status --json"
            management_action routing.sourceupdates.inspect --json
            ;;
          report)
            [[ $# -eq 3 ]] || fail_usage "expected: routing updates report"
            management_action routing.sourceupdates.report
            ;;
          *) fail_usage "expected: routing updates status --json|report" ;;
        esac
        ;;
      subscriptions)
        [[ "${3:-}" == inspect-xray-template && "$#" -eq 3 ]] || fail_usage "expected: routing subscriptions inspect-xray-template"
        source "$ROOT_DIR/installer/management-actions.sh"
        management_action remnawave.clienttemplates.inspect
        ;;
      protection)
        case "${3:-}" in
          xray-server-guard)
            case "${4:-}" in
              inspect|preview|backups)
                [[ "${5:-}" == --profile-name && -n "${6:-}" && "$6" != --* ]] || fail_usage "expected: routing protection xray-server-guard $4 --profile-name NAME"
                source "$ROOT_DIR/installer/management-actions.sh"
                case "$4" in
                  inspect)
                    [[ "$#" -eq 6 ]] || fail_usage "unexpected inspect arguments"
                    management_action protection.xrayserverguard.inspect --profile-name "$6" ;;
                  preview)
                    [[ "$#" -eq 6 ]] || fail_usage "unexpected preview arguments"
                    management_action protection.xrayserverguard.preview --profile-name "$6" ;;
                  backups)
                    [[ "$#" -eq 6 ]] || fail_usage "unexpected backups arguments"
                    management_action protection.xrayserverguard.backups.list --profile-name "$6" ;;
                esac
                ;;
              rollback-preview)
                [[ "${5:-}" == --profile-name && -n "${6:-}" && "$6" != --* ]] || fail_usage "expected: routing protection xray-server-guard rollback-preview --profile-name NAME [--backup PATH]"
                source "$ROOT_DIR/installer/management-actions.sh"
                if (($# == 6)); then
                  management_action protection.xrayserverguard.rollbackpreview --profile-name "$6"
                elif (($# == 8)) && [[ "$7" == --backup && -n "$8" && "$8" != --* ]]; then
                  management_action protection.xrayserverguard.rollbackpreview --profile-name "$6" --backup "$8"
                else fail_usage "unexpected rollback-preview arguments"; fi
                ;;
              allowlist-status)
                [[ "$#" -eq 4 ]] || fail_usage "allowlist-status accepts no arguments"
                source "$ROOT_DIR/installer/management-actions.sh"
                management_action protection.xrayserverguard.allowlist.inspect
                ;;
              *) fail_usage "expected: routing protection xray-server-guard (inspect|preview|rollback-preview|backups|allowlist-status) ..." ;;
            esac
            ;;
          client-protection)
            [[ "${4:-}" == preview && "$#" -eq 4 ]] || fail_usage "expected: routing protection client-protection preview"
            source "$ROOT_DIR/installer/management-actions.sh"
            management_action routing.clientprotection.preview
            ;;
          client-whitelist)
            [[ ( "${4:-}" == status || "${4:-}" == disable-preview ) && "$#" -eq 4 ]] || fail_usage "expected: routing protection client-whitelist (status|disable-preview)"
            source "$ROOT_DIR/installer/management-actions.sh"
            if [[ "$4" == status ]]; then management_action routing.clientwhitelist.inspect; else management_action routing.clientwhitelist.disablepreview; fi
            ;;
          nftables-guard)
            [[ "${4:-}" == preview && "$#" -eq 4 ]] || fail_usage "expected: routing protection nftables-guard preview"
            source "$ROOT_DIR/installer/management-actions.sh"
            management_action protection.nftablesguard.preview
            ;;
          *) fail_usage "expected: routing protection xray-server-guard ... or nftables-guard preview" ;;
        esac
        ;;
      *)
        fail_usage "expected: routing diagnostics, routing status --json, routing sources --json, routing updates status --json, or routing protection ..."
        ;;
    esac
    ;;
  ingress)
    case "${2:-}" in
      haproxy-bootstrap)
        [[ "${3:-}" == status ]] || fail_usage "expected: ingress haproxy-bootstrap status [--json]"
        if (($# > 4)) || { (($# == 4)) && [[ "$4" != --json ]]; }; then
          fail_usage "unexpected haproxy-bootstrap status arguments"
        fi
        load_runtime_config
        if (($# == 4)); then
          management_action haproxy.bootstrap.inspect --json
        else
          management_action haproxy.bootstrap.inspect
        fi
        ;;
      mtproxyl)
        [[ "${3:-}" == inspect && $# -ge 3 && $# -le 4 ]] || fail_usage "expected: ingress mtproxyl inspect [--json]"
        if (($# == 4)) && [[ "$4" != --json ]]; then fail_usage "expected optional --json only"; fi
        load_runtime_config
        if (($# == 4)); then
          management_action mtproxyl.runtime.inspect --json
        else
          management_action mtproxyl.runtime.inspect
        fi
        ;;
      providers)
        [[ "${3:-}" == inspect ]] || fail_usage "expected: ingress providers inspect [--runtime-report PATH] [--json]"
        shift 3
        source "$ROOT_DIR/installer/management-actions.sh"
        management_action ingress.providers.inspect "$@"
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
