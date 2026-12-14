#!/usr/bin/env bash
# Routing management screens. Shared helpers and configuration are initialized by manage.sh.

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
