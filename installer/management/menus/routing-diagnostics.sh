#!/usr/bin/env bash
# Routing management screens. Shared helpers and configuration are initialized by manage.sh.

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
