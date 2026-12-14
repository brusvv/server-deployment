#!/usr/bin/env bash
# Routing navigation facade. Domain screens are kept in focused task-area modules.
# Shared helpers and runtime configuration are initialized by manage.sh.

source "$ROOT_DIR/installer/management/menus/routing-domain-sources.sh"
source "$ROOT_DIR/installer/management/menus/routing-client-whitelist.sh"
source "$ROOT_DIR/installer/management/menus/routing-protection.sh"
source "$ROOT_DIR/installer/management/menus/routing-source-updates.sh"
source "$ROOT_DIR/installer/management/menus/routing-diagnostics.sh"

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
