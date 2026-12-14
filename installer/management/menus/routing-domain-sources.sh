#!/usr/bin/env bash
# Routing management screens. Shared helpers and configuration are initialized by manage.sh.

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
