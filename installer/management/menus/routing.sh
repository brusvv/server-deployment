#!/usr/bin/env bash
# Task-area screens for the Server Deployment management TUI.
# Shared menu helpers and runtime configuration are initialized by manage.sh.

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
        choice="$(installer_menu_read "  $(_menu_t choice) [1/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
        case "$choice" in 1) manage_run "$(_menu_t manage_routing_generation_source_switch_local)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set local ;; 0) return 0 ;; *) _menu_warn "$(_menu_t manage_invalid)" ;; esac
        ;;
      local)
        printf '  %s: %s\n\n' "$(_menu_t manage_component_status)" "$(_menu_t manage_state_local)"
        _menu_option '1.' "$(_menu_t manage_routing_generation_source_switch_github)"
        choice="$(installer_menu_read "  $(_menu_t choice) [1/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
        case "$choice" in 1) manage_run "$(_menu_t manage_routing_generation_source_switch_github)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set github ;; 0) return 0 ;; *) _menu_warn "$(_menu_t manage_invalid)" ;; esac
        ;;
      *)
        manage_component_status_line UNKNOWN
        _menu_option '1.' "$(_menu_t manage_routing_generation_source_github)"
        _menu_option '2.' "$(_menu_t manage_routing_generation_source_local)"
        choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/4/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_source_provider)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select ;;
      2) manage_generation_source_menu ;;
      3) manage_run "$(_menu_t manage_routing_sources_edit)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit ;;
      4) manage_run "$(_menu_t manage_routing_sources_show)" management_action routing.sources.list ;;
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1–5/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_domain_source_settings_menu ;;
      2) manage_run "$(_menu_t manage_routing_prepare_dlc)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc ;;
      3) manage_run "$(_menu_t manage_routing_source_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-source-preview ;;
      4) manage_run "$(_menu_t manage_routing_update_whitelist)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-update ;;
      5) manage_run "$(_menu_t manage_routing_sources_show)" management_action routing.sources.list ;;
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
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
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

manage_xray_server_guard_menu() {
  local choice profile state backup
  profile="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || { installer_menu_back_on_input_end $?; return $?; }
  profile="${profile:-StealConfig}"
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
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
    backup=""
    case "$state:$choice" in
      ACTIVE:1|OFF:1|DRIFT:1|UNTRACKED_ACTIVE:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_server_guard_inspect)" python3 "$ROOT_DIR/lib/routing/server_guard.py" inspect --profile-name "$profile" ;;
      ACTIVE:2|OFF:2|DRIFT:2|UNTRACKED_ACTIVE:2|UNKNOWN:2) manage_run "$(_menu_t manage_routing_server_guard_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" preview --profile-name "$profile" ;;
      OFF:3) manage_run "$(_menu_t manage_routing_server_guard_apply)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:3) manage_run "$(_menu_t manage_routing_server_guard_update)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:4)
        backup="$(installer_menu_read "  $(_menu_t manage_backup_path_prompt)")" || { installer_menu_back_on_input_end $?; return $?; }
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile"; fi ;;
      ACTIVE:5)
        backup="$(installer_menu_read "  $(_menu_t manage_backup_path_prompt)")" || { installer_menu_back_on_input_end $?; return $?; }
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile"; fi ;;
      ACTIVE:6|OFF:4|DRIFT:3|UNTRACKED_ACTIVE:3|UNKNOWN:3) manage_run "$(_menu_t manage_routing_server_guard_backups)" python3 "$ROOT_DIR/lib/routing/server_guard.py" list-backups --profile-name "$profile" ;;
      ACTIVE:7|OFF:5|DRIFT:4|UNTRACKED_ACTIVE:4|UNKNOWN:4) manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_nftables_guard_menu() {
  local choice data table rules hook state
  while true; do
    data="$(python3 "$ROOT_DIR/lib/routing/nft_guard.py" preview 2>/dev/null)" || data=""
    table="$(manage_json_field "$data" existing_table 2>/dev/null || true)"
    rules="$(manage_json_field "$data" rules_file_exists 2>/dev/null || true)"
    hook="$(manage_json_field "$data" hook_file_exists 2>/dev/null || true)"
    if [[ -z "$data" ]]; then state=UNKNOWN
    elif [[ "$table" == true ]]; then state=ACTIVE
    elif [[ "$table" == false && "$rules" == false && "$hook" == false ]]; then state=OFF
    else state=UNKNOWN; fi
    _menu_title "$(_menu_t manage_nftables_guard)" "$(_menu_t manage_nftables_guard_notice)"
    manage_component_status_line "$state"
    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_update)"
        printf '  %s\n' "$(_menu_t manage_nft_guard_disable_unavailable)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_apply)"
        ;;
      *) _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)" ;;
    esac
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$state:$choice" in
      ACTIVE:1|OFF:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_nft_guard_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" nftables-guard-preview ;;
      ACTIVE:2) manage_run "$(_menu_t manage_routing_nft_guard_update)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      OFF:2) manage_run "$(_menu_t manage_routing_nft_guard_apply)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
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
    data="$(management_action routing.sourceupdates.inspect 2>/dev/null)" || data=""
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
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$state:$choice" in
      ACTIVE:1|OFF:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_auto_status)" management_action routing.sourceupdates.inspect ;;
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1–9/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_status)" management_action routing.status.inspect ;;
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
