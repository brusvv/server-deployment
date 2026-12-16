#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"

if [[ ! -t 0 || ! -t 1 ]]; then
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf 'ОШИБКА: Для управления сервером нужен интерактивный терминал.\n' >&2
  else printf 'ERROR: Server management requires an interactive terminal.\n' >&2; fi
  exit 2
fi

source "$ROOT_DIR/installer/menu.sh"
source "$ROOT_DIR/installer/lang/en.sh"

while true; do
  if _menu_load_language; then
    break
  else
    input_status=$?
    case "$input_status" in
      2) exit 0 ;;
      130) exit 130 ;;
      *) _menu_warn "$(_menu_t invalid)" ;;
    esac
  fi
done

# Pass localized action text and a menu path assembled from stable translation keys.
# Python diagnostics never need to duplicate or hard-code menu labels.
SD_CLIENT_WHITELIST_REBUILD_MENU_PATH="$(_menu_t manage) → $(_menu_t manage_routing) → $(_menu_t manage_domain_sources) → $(_menu_t manage_routing_update_whitelist)"
SD_CLIENT_WHITELIST_STALE_DLC_TAGS_TEMPLATE="$(_menu_t client_whitelist_stale_dlc_tags)"
SD_CLIENT_WHITELIST_STALE_RENDERER_TAGS_TEMPLATE="$(_menu_t client_whitelist_stale_renderer_tags)"
export SD_CLIENT_WHITELIST_REBUILD_MENU_PATH
export SD_CLIENT_WHITELIST_STALE_DLC_TAGS_TEMPLATE
export SD_CLIENT_WHITELIST_STALE_RENDERER_TAGS_TEMPLATE

if [[ "${EUID:-$(id -u)}" != 0 ]]; then
  _menu_warn "$(_menu_t manage_root_required)"
  exit 0
fi

source "$ROOT_DIR/lib/common.sh"
source "$ROOT_DIR/lib/config.sh"
export SD_MODE=run SD_DRY_RUN=0
load_config
source "$ROOT_DIR/installer/management-actions.sh"
# Python API/WARP helpers resolve shared state through the same configured path.
export STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"

manage_pause() {
  printf '\n'
  installer_menu_read "  $(_menu_t press_enter) " >/dev/null || { installer_menu_back_on_input_end $?; return $?; }
}

manage_run() {
  local description="$1"
  shift
  printf '\n  %s\n\n' "$description"
  if "$@"; then
    printf '\n  %s\n' "$(_menu_t manage_done)"
  else
    local status=$?
    if [[ "$status" -eq 130 ]]; then
      printf '\n  %s\n' "$(_menu_t manage_cancelled)"
    elif [[ "$status" -eq 2 && ( ( "${1:-}" == "management_action" && ( "${2:-}" == "routing.dlc.prepare" || "${2:-}" == "routing.sources.provider.select" || "${2:-}" == "routing.generation.source.select" || "${2:-}" == "routing.sources.edit" ) ) || ( "${1:-}" == "python3" && "${3:-}" == "client-update" ) ) ]]; then
      printf '\n  %s\n' "$(_menu_t manage_recovery_required)"
    elif [[ "$status" -eq 3 ]]; then
      printf '\n  %s\n' "$(_menu_t manage_partial)"
    else
      printf '\n  %s (exit %s)\n' "$(_menu_t manage_failed)" "$status" >&2
    fi
  fi
  manage_pause
}

manage_json_field() {
  local json="$1" field="$2"
  python3 -c '
import json, sys
try:
    v=json.load(sys.stdin)
    for p in sys.argv[1].split("."):
        if p=="length" and isinstance(v,(list,dict)): v=len(v)
        elif isinstance(v,dict): v=v.get(p)
        elif isinstance(v,list) and p.isdigit() and int(p)<len(v): v=v[int(p)]
        else: v=None
    if isinstance(v,bool): print("true" if v else "false")
    elif v is None: print("")
    elif isinstance(v,(str,int,float)): print(v)
    else: print(json.dumps(v,ensure_ascii=False))
except (ValueError,TypeError): sys.exit(2)
' "$field" <<<"$json"
}

manage_component_status_line() {
  local state="$1"
  printf '  %s: ' "$(_menu_t manage_component_status)"
  case "$state" in
    ACTIVE|ON|true) printf '%s\n' "$(_menu_t manage_state_active)" ;;
    OFF|INACTIVE|false) printf '%s\n' "$(_menu_t manage_state_inactive)" ;;
    RECOVERY_REQUIRED) printf '%s\n' "$(_menu_t manage_state_recovery)" ;;
    DRIFT) printf '%s\n' "$(_menu_t manage_state_drift)" ;;
    UNTRACKED_ACTIVE) printf '%s\n' "$(_menu_t manage_state_untracked)" ;;
    *) printf '%s\n' "$(_menu_t manage_state_unknown)" ;;
  esac
}

source "$ROOT_DIR/installer/management/menus/system.sh"
source "$ROOT_DIR/installer/management/menus/routing.sh"
source "$ROOT_DIR/installer/management/menus/network.sh"
source "$ROOT_DIR/installer/management/menus/integrations.sh"

manage_overview_screen() {
  local data status hostname os uptime component health observed warning_count
  data="$(management_action system.overview.inspect --json 2>/dev/null)" || data=""
  if [[ -z "$data" ]]; then
    _menu_warn "$(_menu_t manage_overview_unavailable)"
    manage_pause
    return 0
  fi
  status="$(manage_json_field "$data" status 2>/dev/null || true)"
  hostname="$(manage_json_field "$data" host.hostname 2>/dev/null || true)"
  os="$(manage_json_field "$data" host.os 2>/dev/null || true)"
  uptime="$(manage_json_field "$data" host.uptime_seconds 2>/dev/null || true)"
  warning_count="$(manage_json_field "$data" warnings.length 2>/dev/null || true)"
  _menu_title "$(_menu_t manage_overview)" "$(_menu_t manage_overview_partial_notice)"
  _menu_status_value "$(_menu_t manage_overview_state)" "${status:-UNKNOWN}" warn
  _menu_status_value "$(_menu_t host)" "${hostname:-UNKNOWN}"
  _menu_status_value "$(_menu_t os)" "${os:-UNKNOWN}"
  _menu_status_value "$(_menu_t manage_overview_uptime)" "${uptime:-UNKNOWN}"
  printf '\n  %s\n' "$(_menu_t manage_overview_components)"
  while IFS='|' read -r component health observed; do
    printf '  %-24s %s / %s\\n' "$component" "${health:-UNKNOWN}" "${observed:-UNKNOWN}"
  done < <(python3 -c 'import json,sys; d=json.load(sys.stdin); ids=("host.systemd","runtime.docker","runtime.docker_compose","remnawave.compose","ingress","protection"); [print("{}|{}|{}".format(i, next((c.get("health","UNKNOWN") for c in d.get("components",[]) if c.get("component_id")==i),"UNKNOWN"), next((c.get("observed_state","UNKNOWN") for c in d.get("components",[]) if c.get("component_id")==i),"UNKNOWN"))) for i in ids]' <<<"$data" 2>/dev/null)
  _menu_status_value "$(_menu_t manage_overview_warnings)" "${warning_count:-?}"
  printf '\n  %s\n' "$(_menu_t manage_overview_partial_notice)"
  manage_pause
}

manage_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_title)" "$(_menu_t manage_select)"
    _menu_show_status
    _menu_section "$(_menu_t manage_title)"
    _menu_option '1.' "$(_menu_t manage_backups)"
    _menu_option '2.' "$(_menu_t manage_diagnostics)"
    _menu_option '3.' "$(_menu_t manage_routing)"
    _menu_option '4.' "$(_menu_t manage_network_services)"
    _menu_option '5.' "$(_menu_t manage_data_transfer)"
    _menu_option '6.' "$(_menu_t manage_api)"
    _menu_option '7.' "$(_menu_t manage_external_panels)"
    _menu_option '8.' "$(_menu_t manage_uninstall)"
    _menu_option '9.' "$(_menu_t manage_overview)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t manage_back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–9/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_backups_menu ;;
      2) manage_diagnostics_menu ;;
      3) manage_routing_menu ;;
      4) manage_network_services_menu ;;
      5) manage_data_transfer_menu ;;
      6) manage_run "$(_menu_t manage_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure ;;
      7) manage_external_panels_menu ;;
      8) manage_uninstall_menu ;;
      9) manage_overview_screen ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_menu
