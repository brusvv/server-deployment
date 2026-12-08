#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT_DIR"

if [[ ! -t 0 || ! -t 1 ]]; then
  printf "ERROR: server management requires an interactive terminal.\\n" >&2
  exit 2
fi

source "$ROOT_DIR/installer/menu.sh"
source "$ROOT_DIR/installer/lang/en.sh"

while ! _menu_load_language; do
  _menu_warn "$(_menu_t invalid)"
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
# Python API/WARP helpers resolve shared state through the same configured path.
export STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"

manage_pause() {
  printf '\n'
  installer_menu_read "  $(_menu_t press_enter) " >/dev/null || true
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

manage_backup_restore() {
  local -a archives=()
  local archive choice selected size modified validation i
  shopt -s nullglob
  for archive in "$BACKUP_SOURCE_DIR"/*.tar.gz; do
    [[ -f "$archive" && ! -L "$archive" ]] && archives+=("$archive")
  done
  shopt -u nullglob
  if (("${#archives[@]}" == 0)); then
    _menu_warn "$(_menu_t manage_no_backups): $BACKUP_SOURCE_DIR"
    manage_pause
    return 0
  fi

  _menu_title "$(_menu_t manage_backup_select)"
  printf '  %s: %s\n\n' "$(_menu_t manage_backup_source)" "$BACKUP_SOURCE_DIR"
  printf '  %-4s %-42s %-9s %-19s %-9s %-10s\n' "No." "Name" "Size" "Date (UTC)" "Format" "$(_menu_t manage_backup_check_short)"
  for i in "${!archives[@]}"; do
    archive="${archives[$i]}"
    size="$(du -h -- "$archive" | awk '{print $1}')"
    modified="$(date -u -r "$archive" '+%Y-%m-%d %H:%M:%S')"
    if python3 "$ROOT_DIR/lib/backup_archive.py" "$archive" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$ROOT_DIR/config" >/dev/null 2>&1; then
      validation="$(_menu_t manage_backup_valid)"
    else
      validation="$(_menu_t manage_backup_invalid)"
    fi
    printf '  %-4s %-42s %-9s %-19s %-9s %-10s\n' "$((i + 1))" "$(basename -- "$archive")" "$size" "$modified" "tar.gz" "$validation"
  done
  printf '  0. %s\n\n' "$(_menu_t back)"
  choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
  [[ "$choice" =~ ^[0-9]+$ ]] || { _menu_warn "$(_menu_t manage_invalid)"; manage_pause; return 0; }
  (( choice == 0 )) && return 0
  (( choice >= 1 && choice <= ${#archives[@]} )) || { _menu_warn "$(_menu_t manage_invalid)"; manage_pause; return 0; }

  selected="${archives[$((choice - 1))]}"
  size="$(du -h -- "$selected" | awk '{print $1}')"
  modified="$(date -u -r "$selected" '+%Y-%m-%d %H:%M:%S')"
  _menu_title "$(_menu_t manage_backup_details)"
  printf '  Name: %s\n  Size: %s\n  Date (UTC): %s\n  Format: tar.gz\n' "$(basename -- "$selected")" "$size" "$modified"
  if python3 "$ROOT_DIR/lib/backup_archive.py" "$selected" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$ROOT_DIR/config"; then
    validation="$(_menu_t manage_backup_valid)"
  else
    _menu_warn "$(_menu_t manage_backup_invalid)"
    manage_pause
    return 0
  fi
  printf '  %s: %s\n\n' "$(_menu_t manage_backup_validation)" "$validation"
  printf '  %s\n' "$(_menu_t manage_backup_restore_notice)"
  choice="$(installer_menu_read "  $(_menu_t manage_backup_continue) [1/0]: ")" || return 0
  case "$choice" in
    1) manage_run "$(_menu_t manage_backup_restore)" bash "$ROOT_DIR/modules/07-backup.sh" restore "$selected" ;;
    0) return 0 ;;
    *) _menu_warn "$(_menu_t manage_invalid)"; manage_pause ;;
  esac
}


manage_backups_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_backups)" "$(_menu_t manage_backups_notice)"
    _menu_option '1.' "$(_menu_t manage_backup_create)"
    _menu_option '2.' "$(_menu_t manage_backup_list)"
    _menu_option '3.' "$(_menu_t manage_backup_restore)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_backup_create)" bash "$ROOT_DIR/modules/07-backup.sh" create ;;
      2) manage_run "$(_menu_t manage_backup_list)" bash "$ROOT_DIR/modules/07-backup.sh" list ;;
      3) manage_backup_restore ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_audit() {
  local role
  _menu_title "$(_menu_t manage_role)"
  printf '  1. VPS A — Entry\n'
  printf '  2. VPS B — Panel + Exit\n'
  printf '  0. %s\n\n' "$(_menu_t back)"
  role="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
  case "$role" in
    1) role=A ;;
    2) role=B ;;
    0) return 0 ;;
    *) _menu_warn "$(_menu_t manage_invalid)"; manage_pause; return 0 ;;
  esac
  printf '\n  %s\n' "$(_menu_t manage_audit_warning)"
  manage_run "$(_menu_t manage_audit)" bash "$ROOT_DIR/checks/cascade-audit.sh" "$role"
}

manage_diagnostics_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_diagnostics)" "$(_menu_t manage_diagnostics_notice)"
    _menu_option '1.' "$(_menu_t manage_audit)"
    _menu_option '2.' "$(_menu_t manage_validate)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_audit ;;
      2) manage_run "$(_menu_t manage_validate)" bash "$ROOT_DIR/install.sh" --check ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_uninstall_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_uninstall)" "$(_menu_t manage_select)"
    _menu_section "$(_menu_t manage_uninstall)"
    _menu_option '1.' "$(_menu_t manage_uninstall_components)"
    _menu_option '2.' "$(_menu_t manage_uninstall_self)"
    printf '%s\n' '  ──────────────────────────────────────────────────────'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_uninstall_components)" bash "$ROOT_DIR/modules/09-uninstall-components.sh" ;;
      2) bash "$ROOT_DIR/modules/10-uninstall-self.sh"; exit $? ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_quick_checks_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_quick_checks)" "$(_menu_t manage_select)"
    _menu_option '1.' "$(_menu_t manage_quick_route)"
    _menu_option '2.' "$(_menu_t manage_quick_route_all)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_quick_route)" python3 "$ROOT_DIR/lib/domain_route_inspector.py" --quick ;;
      2) manage_run "$(_menu_t manage_quick_route_all)" python3 "$ROOT_DIR/lib/domain_route_inspector.py" --quick --all-inbounds ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_generation_source_menu() {
  local choice data source
  while true; do
    data="$(python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-show 2>/dev/null)" || data=""
    source="$(manage_json_field "$data" source 2>/dev/null || true)"
    _menu_title "$(_menu_t manage_routing_generation_source)" "$(_menu_t manage_routing_generation_source_notice)"
    case "$source" in
      github)
        printf '  %s: GitHub\n\n' "$(_menu_t manage_component_status)"
        _menu_option '1.' "$(_menu_t manage_routing_generation_source_switch_local)"
        choice="$(installer_menu_read "  $(_menu_t choice) [1/0]: ")" || return 0
        case "$choice" in 1) manage_run "$(_menu_t manage_routing_generation_source_switch_local)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set local ;; 0) return 0 ;; *) _menu_warn "$(_menu_t manage_invalid)" ;; esac
        ;;
      local)
        printf '  %s: %s\n\n' "$(_menu_t manage_component_status)" "$(_menu_t manage_state_local)"
        _menu_option '1.' "$(_menu_t manage_routing_generation_source_switch_github)"
        choice="$(installer_menu_read "  $(_menu_t choice) [1/0]: ")" || return 0
        case "$choice" in 1) manage_run "$(_menu_t manage_routing_generation_source_switch_github)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set github ;; 0) return 0 ;; *) _menu_warn "$(_menu_t manage_invalid)" ;; esac
        ;;
      *)
        manage_component_status_line UNKNOWN
        _menu_option '1.' "$(_menu_t manage_routing_generation_source_github)"
        _menu_option '2.' "$(_menu_t manage_routing_generation_source_local)"
        choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
        case "$choice" in 1) manage_run "$(_menu_t manage_routing_generation_source_github)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set github ;; 2) manage_run "$(_menu_t manage_routing_generation_source_local)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set local ;; 0) return 0 ;; *) _menu_warn "$(_menu_t manage_invalid)" ;; esac
        ;;
    esac
  done
}

manage_domain_source_settings_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_routing_source_settings)" "$(_menu_t manage_routing_source_settings_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_source_provider)"
    _menu_option '2.' "$(_menu_t manage_routing_generation_source)"
    _menu_option '3.' "$(_menu_t manage_routing_sources_edit)"
    _menu_option '4.' "$(_menu_t manage_routing_sources_show)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/4/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_source_provider)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select ;;
      2) manage_generation_source_menu ;;
      3) manage_run "$(_menu_t manage_routing_sources_edit)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit ;;
      4) manage_run "$(_menu_t manage_routing_sources_show)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-show ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_domain_sources_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_domain_sources)" "$(_menu_t manage_domain_sources_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_source_settings)"
    _menu_option '2.' "$(_menu_t manage_routing_prepare_dlc)"
    _menu_option '3.' "$(_menu_t manage_routing_source_preview)"
    _menu_option '4.' "$(_menu_t manage_routing_update_whitelist)"
    _menu_option '5.' "$(_menu_t manage_routing_sources_show)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–5/0]: ")" || return 0
    case "$choice" in
      1) manage_domain_source_settings_menu ;;
      2) manage_run "$(_menu_t manage_routing_prepare_dlc)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc ;;
      3) manage_run "$(_menu_t manage_routing_source_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-source-preview ;;
      4) manage_run "$(_menu_t manage_routing_update_whitelist)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-update ;;
      5) manage_run "$(_menu_t manage_routing_sources_show)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-show ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_client_whitelist_menu() {
  local choice data state
  while true; do
    data="$(python3 "$ROOT_DIR/lib/routing/client_protection.py" status 2>/dev/null)" || data=""
    state="$(manage_json_field "$data" status 2>/dev/null || true)"
    [[ -n "$state" ]] || state=UNKNOWN
    _menu_title "$(_menu_t manage_client_whitelist)" "$(_menu_t manage_client_whitelist_notice)"
    manage_component_status_line "$state"
    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_client_whitelist_status)"
        _menu_option '2.' "$(_menu_t manage_client_protection_preview)"
        _menu_option '3.' "$(_menu_t manage_client_whitelist_disable_preview)"
        _menu_option '4.' "$(_menu_t manage_client_whitelist_disable)"
        _menu_option '5.' "$(_menu_t manage_routing_setup_whitelist_api)"
        _menu_option '6.' "$(_menu_t manage_client_whitelist_reconcile)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_client_whitelist_status)"
        _menu_option '2.' "$(_menu_t manage_client_protection_preview)"
        _menu_option '3.' "$(_menu_t manage_client_protection_enable)"
        _menu_option '4.' "$(_menu_t manage_routing_setup_whitelist_api)"
        ;;
      RECOVERY_REQUIRED)
        _menu_option '1.' "$(_menu_t manage_client_whitelist_status)"
        _menu_option '2.' "$(_menu_t manage_client_whitelist_disable_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_setup_whitelist_api)"
        ;;
      *)
        _menu_option '1.' "$(_menu_t manage_client_whitelist_status)"
        _menu_option '2.' "$(_menu_t manage_routing_setup_whitelist_api)"
        ;;
    esac
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
    case "$state:$choice" in
      ACTIVE:1|OFF:1|RECOVERY_REQUIRED:1|UNKNOWN:1) manage_run "$(_menu_t manage_client_whitelist_status)" python3 "$ROOT_DIR/lib/routing/client_protection.py" status ;;
      ACTIVE:2|OFF:2) manage_run "$(_menu_t manage_client_protection_preview)" python3 "$ROOT_DIR/lib/routing/client_protection.py" preview ;;
      OFF:3) manage_run "$(_menu_t manage_client_protection_enable)" python3 "$ROOT_DIR/lib/routing/client_protection.py" apply ;;
      ACTIVE:3|RECOVERY_REQUIRED:2) manage_run "$(_menu_t manage_client_whitelist_disable_preview)" python3 "$ROOT_DIR/lib/routing/client_protection.py" disable-preview ;;
      ACTIVE:4) manage_run "$(_menu_t manage_client_whitelist_disable)" python3 "$ROOT_DIR/lib/routing/client_protection.py" disable ;;
      ACTIVE:5|OFF:4|RECOVERY_REQUIRED:3|UNKNOWN:2) manage_run "$(_menu_t manage_routing_setup_whitelist_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure-client-whitelist ;;
      ACTIVE:6) manage_run "$(_menu_t manage_client_whitelist_reconcile)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-reconcile-state ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_client_subscriptions_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_client_subscriptions)" "$(_menu_t manage_client_subscriptions_notice)"
    _menu_option '1.' "$(_menu_t manage_client_rules_configure)"
    _menu_option '2.' "$(_menu_t manage_client_templates_inspect)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_client_rules_configure)" python3 "$ROOT_DIR/lib/routing/subscription_settings.py" menu ;;
      2) manage_run "$(_menu_t manage_client_templates_inspect)" python3 "$ROOT_DIR/lib/routing/whitelist/api.py" inspect-client-xray ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_xray_server_guard_state() {
  local profile="$1" list count rollback state preview changed
  list="$(python3 "$ROOT_DIR/lib/routing/server_guard.py" list-backups --profile-name "$profile" 2>/dev/null)" || { printf UNKNOWN; return; }
  count="$(manage_json_field "$list" backups.length 2>/dev/null || true)"
  rollback="$(python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile" 2>/dev/null)" || rollback=""
  if [[ -n "$rollback" ]]; then
    state="$(manage_json_field "$rollback" state 2>/dev/null || true)"
    case "$state" in READY_TO_ROLLBACK) printf ACTIVE; return ;; ALREADY_RESTORED) printf OFF; return ;; esac
  fi
  if [[ "$count" =~ ^[0-9]+$ ]] && (( count > 0 )); then printf DRIFT; return; fi
  preview="$(python3 "$ROOT_DIR/lib/routing/server_guard.py" preview --profile-name "$profile" 2>/dev/null)" || preview=""
  changed="$(manage_json_field "$preview" changed 2>/dev/null || true)"
  case "$changed" in true) printf OFF ;; false) printf UNTRACKED_ACTIVE ;; *) printf UNKNOWN ;; esac
}

manage_select_local_config_profile() {
  local output count choice selected confirmation
  output="$(python3 "$ROOT_DIR/lib/remnawave_api.py" list-config-profiles --state-file "$STATE_DIR/remnawave/api.json" 2>/dev/null)" || {
    _menu_warn "$(_menu_t manage_routing_profile_list_failed)"
    return 1
  }
  count="$(printf '%s\n' "$output" | awk '/^[[:space:]]*[0-9]+[.] / { count++ } END { print count+0 }')"
  if (( count == 0 )); then
    _menu_warn "$(_menu_t manage_routing_profile_list_empty)"
    return 1
  fi

  _menu_title "$(_menu_t manage_routing_profile_select)"
  printf '%s\n\\n' "$output"
  choice="$(installer_menu_read "  $(_menu_t choice) [1–$count]: ")" || return 1
  if [[ ! "$choice" =~ ^[0-9]+$ ]] || (( choice < 1 || choice > count )); then
    _menu_warn "$(_menu_t manage_invalid)"
    return 1
  fi
  selected="$(printf '%s\n' "$output" | awk -v selected="$choice" '$1 == selected "." { $1=""; sub(/^[[:space:]]+/, ""); print; exit }')"
  [[ -n "$selected" ]] || {
    _menu_warn "$(_menu_t manage_routing_profile_list_failed)"
    return 1
  }
  confirmation="$(installer_menu_read "  $(_menu_t manage_routing_profile_confirm) [$selected] (YES): ")" || return 1
  [[ "$confirmation" == "YES" ]] || {
    _menu_warn "$(_menu_t manage_routing_profile_not_confirmed)"
    return 1
  }
  MANAGE_SELECTED_PROFILE="$selected"
}

manage_xray_server_guard_menu() {
  local choice profile state backup
  manage_select_local_config_profile || return 0
  profile="$MANAGE_SELECTED_PROFILE"
  while true; do
    state="$(manage_xray_server_guard_state "$profile")"
    _menu_title "$(_menu_t manage_xray_server_guard)" "$(_menu_t manage_xray_server_guard_notice)"
    printf '  %s: %s\n' "$(_menu_t manage_routing_profile_name)" "$profile"
    manage_component_status_line "$state"
    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_routing_server_guard_inspect)"
        _menu_option '2.' "$(_menu_t manage_routing_server_guard_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_server_guard_update)"
        _menu_option '4.' "$(_menu_t manage_routing_server_guard_rollback_preview)"
        _menu_option '5.' "$(_menu_t manage_routing_server_guard_rollback)"
        _menu_option '6.' "$(_menu_t manage_routing_server_guard_backups)"
        _menu_option '7.' "$(_menu_t manage_routing_server_guard_allowlist_status)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_routing_server_guard_inspect)"
        _menu_option '2.' "$(_menu_t manage_routing_server_guard_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_server_guard_apply)"
        _menu_option '4.' "$(_menu_t manage_routing_server_guard_backups)"
        _menu_option '5.' "$(_menu_t manage_routing_server_guard_allowlist_status)"
        ;;
      *)
        _menu_option '1.' "$(_menu_t manage_routing_server_guard_inspect)"
        _menu_option '2.' "$(_menu_t manage_routing_server_guard_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_server_guard_backups)"
        _menu_option '4.' "$(_menu_t manage_routing_server_guard_allowlist_status)"
        ;;
    esac
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
    backup=""
    case "$state:$choice" in
      ACTIVE:1|OFF:1|DRIFT:1|UNTRACKED_ACTIVE:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_server_guard_inspect)" python3 "$ROOT_DIR/lib/routing/server_guard.py" inspect --profile-name "$profile" ;;
      ACTIVE:2|OFF:2|DRIFT:2|UNTRACKED_ACTIVE:2|UNKNOWN:2) manage_run "$(_menu_t manage_routing_server_guard_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" preview --profile-name "$profile" ;;
      OFF:3) manage_run "$(_menu_t manage_routing_server_guard_apply)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:3) manage_run "$(_menu_t manage_routing_server_guard_update)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:4)
        backup="$(installer_menu_read "  Backup path or filename [latest]: ")" || return 0
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile"; fi ;;
      ACTIVE:5)
        backup="$(installer_menu_read "  Backup path or filename [latest]: ")" || return 0
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile"; fi ;;
      ACTIVE:6|OFF:4|DRIFT:3|UNTRACKED_ACTIVE:3|UNKNOWN:3) manage_run "$(_menu_t manage_routing_server_guard_backups)" python3 "$ROOT_DIR/lib/routing/server_guard.py" list-backups --profile-name "$profile" ;;
      ACTIVE:7|OFF:5|DRIFT:4|UNTRACKED_ACTIVE:4|UNKNOWN:4) manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_nft_guard_restore_menu() {
  local backup_dir="$STATE_DIR/routing/backups" choice preview can_restore path
  local -a backups=()
  if [[ -d "$backup_dir" ]]; then
    mapfile -t backups < <(find "$backup_dir" -maxdepth 1 -type f -name 'nft-ru-guard-disable-*.json' -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2-)
  fi
  if (( ${#backups[@]} == 0 )); then
    _menu_warn "No nftables RU Guard recovery backups were found in $backup_dir"
    manage_pause
    return 0
  fi
  printf '\n  Available nftables RU Guard recovery backups:\n\n'
  local index=1
  for path in "${backups[@]}"; do
    printf '  %s. %s\n' "$index" "$(basename -- "$path")"
    ((index+=1))
  done
  printf '\n'
  choice="$(installer_menu_read "  Select backup number [1-$((${#backups[@]}))] (0 to cancel): ")" || return 0
  [[ "$choice" =~ ^[0-9]+$ ]] || { _menu_warn "$(_menu_t manage_invalid)"; return 0; }
  (( choice == 0 )) && return 0
  (( choice >= 1 && choice <= ${#backups[@]} )) || { _menu_warn "$(_menu_t manage_invalid)"; return 0; }
  path="${backups[$((choice-1))]}"
  printf '\n  Recovery preview for %s\n\n' "$path"
  if ! preview="$(python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore-preview --backup "$path")"; then
    _menu_warn "Recovery backup validation failed."
    printf '%s\n' "$preview"
    manage_pause
    return 0
  fi
  printf '%s\n' "$preview"
  can_restore="$(manage_json_field "$preview" can_restore_without_overwriting_external_state 2>/dev/null || true)"
  if [[ "$can_restore" != true ]]; then
    _menu_warn "Recovery is blocked by conflicting external state; no changes were made."
    manage_pause
    return 0
  fi
  manage_run "Restore nftables RU Guard from selected backup" python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore --backup "$path"
}

manage_nftables_guard_menu() {
  local choice data state
  while true; do
    data="$(python3 "$ROOT_DIR/lib/routing/nft_guard.py" status 2>/dev/null)" || data=""
    state="$(manage_json_field "$data" status 2>/dev/null || true)"
    case "$state" in ACTIVE|OFF|RECOVERY_REQUIRED) ;; *) state=UNKNOWN ;; esac
    _menu_title "$(_menu_t manage_nftables_guard)" "$(_menu_t manage_nftables_guard_notice)"
    manage_component_status_line "$state"
    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_update)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_disable_preview)"
        _menu_option '4.' "$(_menu_t manage_routing_nft_guard_disable)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_apply)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_restore)"
        ;;
      RECOVERY_REQUIRED)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_status)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_disable_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_disable)"
        _menu_option '4.' "$(_menu_t manage_routing_nft_guard_restore)"
        ;;
      *)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_status)"
        ;;
    esac
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
    case "$state:$choice" in
      ACTIVE:1|OFF:1) manage_run "$(_menu_t manage_routing_nft_guard_preview)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" preview ;;
      ACTIVE:2) manage_run "$(_menu_t manage_routing_nft_guard_update)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      ACTIVE:3|RECOVERY_REQUIRED:2) manage_run "$(_menu_t manage_routing_nft_guard_disable_preview)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable-preview ;;
      ACTIVE:4|RECOVERY_REQUIRED:3) manage_run "$(_menu_t manage_routing_nft_guard_disable)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable ;;
      OFF:2) manage_run "$(_menu_t manage_routing_nft_guard_apply)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      OFF:3|RECOVERY_REQUIRED:4) manage_nft_guard_restore_menu ;;
      RECOVERY_REQUIRED:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_nft_guard_status)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" status ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_server_protection_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_server_protection)" "$(_menu_t manage_server_protection_notice)"
    _menu_option '1.' "$(_menu_t manage_xray_server_guard)"
    _menu_option '2.' "$(_menu_t manage_nftables_guard)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_xray_server_guard_menu ;;
      2) manage_nftables_guard_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_source_updates_menu() {
  local choice data enabled schedule timer state
  while true; do
    data="$(python3 "$ROOT_DIR/lib/routing/source_auto_update.py" status 2>/dev/null)" || data=""
    enabled="$(manage_json_field "$data" enabled 2>/dev/null || true)"
    schedule="$(manage_json_field "$data" schedule 2>/dev/null || true)"
    timer="$(manage_json_field "$data" timer 2>/dev/null || true)"
    if [[ "$enabled" == true && "$timer" == active && "$schedule" =~ ^(daily|weekly)$ ]]; then state=ACTIVE
    elif [[ "$enabled" == false && "$timer" != active ]]; then state=OFF
    else state=UNKNOWN; fi
    _menu_title "$(_menu_t manage_source_updates)" "$(_menu_t manage_source_updates_notice)"
    manage_component_status_line "$state"
    if [[ "$state" == ACTIVE ]]; then
      printf '  %s: %s\n\n' "$(_menu_t manage_source_schedule)" "$schedule"
      _menu_option '1.' "$(_menu_t manage_routing_auto_status)"
      if [[ "$schedule" == daily ]]; then _menu_option '2.' "$(_menu_t manage_routing_auto_change_weekly)"
      else _menu_option '2.' "$(_menu_t manage_routing_auto_change_daily)"; fi
      _menu_option '3.' "$(_menu_t manage_routing_auto_disable)"
      _menu_option '4.' "$(_menu_t manage_routing_auto_run)"
      _menu_option '5.' "$(_menu_t manage_routing_auto_report)"
      _menu_option '6.' "$(_menu_t manage_routing_auto_approve)"
      _menu_option '7.' "$(_menu_t manage_routing_auto_rollback)"
    elif [[ "$state" == OFF ]]; then
      _menu_option '1.' "$(_menu_t manage_routing_auto_status)"
      _menu_option '2.' "$(_menu_t manage_routing_auto_enable_weekly)"
      _menu_option '3.' "$(_menu_t manage_routing_auto_enable_daily)"
      _menu_option '4.' "$(_menu_t manage_routing_auto_run)"
      _menu_option '5.' "$(_menu_t manage_routing_auto_report)"
      _menu_option '6.' "$(_menu_t manage_routing_auto_approve)"
      _menu_option '7.' "$(_menu_t manage_routing_auto_rollback)"
    else
      _menu_option '1.' "$(_menu_t manage_routing_auto_status)"
      _menu_option '2.' "$(_menu_t manage_routing_auto_report)"
    fi
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
    case "$state:$choice" in
      ACTIVE:1|OFF:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_auto_status)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" status ;;
      ACTIVE:2)
        if [[ "$schedule" == daily ]]; then manage_run "$(_menu_t manage_routing_auto_change_weekly)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule weekly
        else manage_run "$(_menu_t manage_routing_auto_change_daily)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule daily; fi ;;
      ACTIVE:3) manage_run "$(_menu_t manage_routing_auto_disable)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --disable ;;
      OFF:2) manage_run "$(_menu_t manage_routing_auto_enable_weekly)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule weekly ;;
      OFF:3) manage_run "$(_menu_t manage_routing_auto_enable_daily)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule daily ;;
      ACTIVE:4|OFF:4) manage_run "$(_menu_t manage_routing_auto_run)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" run-now ;;
      ACTIVE:5|OFF:5|UNKNOWN:2) manage_run "$(_menu_t manage_routing_auto_report)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" report ;;
      ACTIVE:6|OFF:6) manage_run "$(_menu_t manage_routing_auto_approve)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" approve-pending ;;
      ACTIVE:7|OFF:7) manage_run "$(_menu_t manage_routing_auto_rollback)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" rollback-latest ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_route_diagnostics_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_route_diagnostics)" "$(_menu_t manage_route_diagnostics_notice)"
    _menu_option '1.' "$(_menu_t manage_domain_route)"
    _menu_option '2.' "$(_menu_t manage_quick_checks)"
    _menu_option '3.' "$(_menu_t manage_route_inspector_api)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_domain_route)" python3 "$ROOT_DIR/lib/domain_route_inspector.py" ;;
      2) manage_quick_checks_menu ;;
      3) manage_run "$(_menu_t manage_route_inspector_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure-route-inspector ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_routing_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_routing)" "$(_menu_t manage_routing_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_status)"
    _menu_option '2.' "$(_menu_t manage_client_whitelist)"
    _menu_option '3.' "$(_menu_t manage_server_protection)"
    _menu_option '4.' "$(_menu_t manage_route_diagnostics)"
    _menu_option '5.' "$(_menu_t manage_domain_sources)"
    _menu_option '6.' "$(_menu_t manage_source_updates)"
    _menu_option '7.' "$(_menu_t manage_client_subscriptions)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–7/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_status)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" status ;;
      2) manage_client_whitelist_menu ;;
      3) manage_server_protection_menu ;;
      4) manage_route_diagnostics_menu ;;
      5) manage_domain_sources_menu ;;
      6) manage_source_updates_menu ;;
      7) manage_client_subscriptions_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_data_transfer_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_data_transfer)" "$(_menu_t manage_data_transfer_notice)"
    _menu_option '1.' "$(_menu_t manage_users_migration)"
    _menu_option '2.' "$(_menu_t manage_users_audit)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_users_migration)" bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" migrate ;;
      2) manage_run "$(_menu_t manage_users_audit)" bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" audit ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}


manage_mtproxyl_menu() {
  local choice version_file installed_version engine_backend engine_version_file engine_version
  local mtproxyl_bin="${MTPROXYL_BIN:-/usr/local/bin/mtproxyl}"
  local mtproxyl_dir="${MTProxyL_DIR:-/opt/mtproxyl}"
  version_file="$mtproxyl_dir/version"
  while true; do
    if [[ -x "$mtproxyl_bin" && -s "$version_file" ]]; then
      installed_version="$(tr -d '[:space:]' < "$version_file")"
      engine_backend=""
      if [[ -r "$mtproxyl_dir/settings.conf" ]]; then
        engine_backend="$(awk -F= '/^[[:space:]]*ENGINE_BACKEND=/ {gsub(/[\047\042[:space:]]/, "", $2); value=$2} END {print value}' "$mtproxyl_dir/settings.conf")"
      fi
      case "$engine_backend" in
        binary) engine_version_file="$mtproxyl_dir/engine/.version" ;;
        docker) engine_version_file="$mtproxyl_dir/.telemt_version" ;;
        *)
          if [[ -s "$mtproxyl_dir/engine/.version" ]]; then
            engine_version_file="$mtproxyl_dir/engine/.version"
          else
            engine_version_file="$mtproxyl_dir/.telemt_version"
          fi
          ;;
      esac
      engine_version=""
      [[ ! -s "$engine_version_file" ]] || engine_version="$(tr -d '[:space:]' < "$engine_version_file")"
      _menu_title "$(_menu_t manage_mtproxyl)" "$(_menu_t manage_mtproxyl_notice)"
      _menu_option '1.' "$(_menu_t manage_mtproxyl_status)"
      printf '  %s: %s\n' "$(_menu_t manage_mtproxyl_version)" "$installed_version"
      if [[ -f "$mtproxyl_dir/settings.conf" ]]; then
        printf '  %s\n' "$(_menu_t manage_mtproxyl_settings_found)"
      else
        printf '  %s\n' "$(_menu_t manage_mtproxyl_settings_missing)"
      fi
      [[ -z "$engine_backend" ]] || printf '  %s: %s\n' "$(_menu_t manage_mtproxyl_engine_backend)" "$engine_backend"
      [[ -z "$engine_version" ]] || printf '  %s: %s\n' "$(_menu_t manage_mtproxyl_engine_version)" "$engine_version"
      _menu_option '2.' "$(_menu_t manage_mtproxyl_update)"
      _menu_option '3.' "$(_menu_t manage_mtproxyl_rollback)"
    else
      _menu_title "$(_menu_t manage_mtproxyl)" "$(_menu_t manage_mtproxyl_notice)"
      _menu_option '1.' "$(_menu_t manage_mtproxyl_install)"
    fi
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || return 0
    case "$choice" in
      0) return 0 ;;
      1)
        if [[ -x "$mtproxyl_bin" && -s "$version_file" ]]; then
          manage_run "$(_menu_t manage_mtproxyl_status)" python3 "$ROOT_DIR/checks/mtproxyl-status.py" --cli "$mtproxyl_bin"
        else
          manage_run "$(_menu_t manage_mtproxyl_install)" bash "$ROOT_DIR/install.sh" --run --stage mtproxyl
        fi
        ;;
      2)
        if [[ -x "$mtproxyl_bin" && -s "$version_file" ]]; then
          manage_run "$(_menu_t manage_mtproxyl_update)" env -u MTPROXYL_VERSION -u MTPROXYL_BRANCH "$mtproxyl_bin" update
        else
          _menu_warn "$(_menu_t manage_mtproxyl_not_installed)"
        fi
        ;;
      3)
        if [[ -x "$mtproxyl_bin" && -s "$version_file" ]]; then
          manage_run "$(_menu_t manage_mtproxyl_rollback)" env -u MTPROXYL_VERSION -u MTPROXYL_BRANCH "$mtproxyl_bin" update --rollback
        else
          _menu_warn "$(_menu_t manage_mtproxyl_not_installed)"
        fi
        ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_network_services_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_network_services)" "$(_menu_t manage_network_services_notice)"
    _menu_option '1.' "$(_menu_t manage_warp)"
    _menu_option '2.' "$(_menu_t manage_bridge)"
    if [[ -x "${MTPROXYL_BIN:-/usr/local/bin/mtproxyl}" && -s "${MTProxyL_DIR:-/opt/mtproxyl}/version" ]]; then
      _menu_option '3.' "$(_menu_t manage_mtproxyl)"
    else
      _menu_option '3.' "$(_menu_t manage_mtproxyl_install)"
    fi
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_warp)" python3 "$ROOT_DIR/lib/warp_masque.py" menu ;;
      2) manage_run "$(_menu_t manage_bridge)" bash "$ROOT_DIR/install.sh" --configure-bridge ;;
      3) manage_mtproxyl_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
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
    _menu_option '7.' "$(_menu_t manage_uninstall)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t manage_back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–7/0]: ")" || return 0
    case "$choice" in
      1) manage_backups_menu ;;
      2) manage_diagnostics_menu ;;
      3) manage_routing_menu ;;
      4) manage_network_services_menu ;;
      5) manage_data_transfer_menu ;;
      6) manage_run "$(_menu_t manage_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure ;;
      7) manage_uninstall_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_menu
