#!/usr/bin/env bash
# Task-area screens for the Server Deployment management TUI.
# Shared menu helpers and runtime configuration are initialized by manage.sh.

manage_external_panel_launch() {
  local description="$1"
  shift
  printf '\n  %s\n\n' "$description"
  if "$@"; then
    printf '\n  %s\n' "$(_menu_t manage_external_returned)"
  else
    local status=$?
    _menu_warn "$(_menu_t manage_external_failed): $status"
  fi
  manage_pause
}

manage_external_panels_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_external_panels)" "$(_menu_t manage_external_panels_notice)"
    _menu_option '1.' "$(_menu_t manage_egames_menu)"
    _menu_option '2.' "$(_menu_t manage_mtproxyl_menu)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1)
        if [[ -x /usr/local/bin/remnawave_reverse ]]; then
          manage_external_panel_launch "$(_menu_t manage_egames_menu)" /usr/local/bin/remnawave_reverse
        elif command -v remnawave_reverse >/dev/null 2>&1; then
          manage_external_panel_launch "$(_menu_t manage_egames_menu)" remnawave_reverse
        elif [[ -x /usr/local/remnawave_reverse/remnawave_reverse ]]; then
          manage_external_panel_launch "$(_menu_t manage_egames_menu)" /usr/local/remnawave_reverse/remnawave_reverse
        else
          _menu_warn "$(_menu_t manage_egames_not_installed)"
          manage_pause
        fi
        ;;
      2)
        if command -v mtproxyl >/dev/null 2>&1; then
          manage_external_panel_launch "$(_menu_t manage_mtproxyl_menu)" mtproxyl
        elif [[ -x "${MTProxyL_DIR:-/opt/mtproxyl}/mtproxyl.sh" ]]; then
          manage_external_panel_launch "$(_menu_t manage_mtproxyl_menu)" bash "${MTProxyL_DIR:-/opt/mtproxyl}/mtproxyl.sh"
        else
          _menu_warn "$(_menu_t manage_mtproxyl_not_installed)"
          manage_pause
        fi
        ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}
