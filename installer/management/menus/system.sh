#!/usr/bin/env bash
# Task-area screens for the Server Deployment management TUI.
# Shared menu helpers and runtime configuration are initialized by manage.sh.

manage_backups_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_backups)" "$(_menu_t manage_backups_notice)"
    _menu_option '1.' "$(_menu_t manage_backup_create)"
    _menu_option '2.' "$(_menu_t manage_backup_list)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_backup_create)" bash "$ROOT_DIR/modules/07-backup.sh" create ;;
      2) manage_run "$(_menu_t manage_backup_list)" bash "$ROOT_DIR/modules/07-backup.sh" list ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_audit() {
  local role
  _menu_title "$(_menu_t manage_role)"
  printf '  1. %s\n' "$(_menu_t role_entry)"
  printf '  2. %s\n' "$(_menu_t role_exit)"
  printf '  0. %s\n\n' "$(_menu_t back)"
  role="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
  case "$role" in
    1) role=A ;;
    2) role=B ;;
    0) return 0 ;;
    *) _menu_warn "$(_menu_t manage_invalid)"; manage_pause; return 0 ;;
  esac
  printf '\n  %s\n' "$(_menu_t manage_audit_warning)"
  manage_run "$(_menu_t manage_audit)" management_action diagnostics.cascade.audit --role "$role"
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_audit ;;
      2) manage_run "$(_menu_t manage_validate)" management_action system.validate ;;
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_quick_route)" management_action routing.domain.inspect.quick ;;
      2) manage_run "$(_menu_t manage_quick_route_all)" management_action routing.domain.inspect.quick --all-inbounds ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}
