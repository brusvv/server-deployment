#!/usr/bin/env bash
# Task-area screens for the Server Deployment management TUI.
# Shared menu helpers and runtime configuration are initialized by manage.sh.

manage_data_transfer_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_data_transfer)" "$(_menu_t manage_data_transfer_notice)"
    _menu_option '1.' "$(_menu_t manage_users_migration)"
    _menu_option '2.' "$(_menu_t manage_users_audit)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_users_migration)" bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" migrate ;;
      2) manage_run "$(_menu_t manage_users_audit)" bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" audit ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_haproxy_bootstrap_menu() {
  local choice data state port send_proxy accept_confirmed
  local helper="$ROOT_DIR/lib/haproxy_bootstrap_manager.py"
  local -a manager_args=(--services-env "$ROOT_DIR/config/services.env" --config "$HAPROXY_CONFIG" --service "$HAPROXY_SERVICE")
  while true; do
    data="$(management_action haproxy.bootstrap.inspect --json 2>/dev/null)" || data=""
    state="$(manage_json_field "$data" state 2>/dev/null || true)"
    port="$(manage_json_field "$data" bootstrap_port 2>/dev/null || true)"
    send_proxy="$(manage_json_field "$data" xray_send_proxy 2>/dev/null || true)"
    accept_confirmed="$(manage_json_field "$data" xray_accept_proxy_protocol_confirmed 2>/dev/null || true)"
    [[ -n "$state" ]] || state=UNKNOWN

    _menu_title "$(_menu_t manage_haproxy_bootstrap)" "$(_menu_t manage_haproxy_bootstrap_notice)"
    printf '  %s: ' "$(_menu_t manage_component_status)"
    case "$state" in
      ACTIVE) printf '%s\n' "$(_menu_t manage_state_active)" ;;
      OFF) printf '%s\n' "$(_menu_t manage_state_inactive)" ;;
      DEGRADED) printf '%s\n' "$(_menu_t manage_haproxy_bootstrap_degraded)" ;;
      CONFLICT) printf '%s\n' "$(_menu_t manage_haproxy_bootstrap_conflict)" ;;
      *) printf '%s\n' "$(_menu_t manage_state_unknown)" ;;
    esac
    [[ -n "$port" ]] && printf '  TCP/%s · XRAY_SEND_PROXY=%s · ACCEPT_CONFIRMATION=%s\n\n' "$port" "${send_proxy:-?}" "${accept_confirmed:-?}"

    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_haproxy_bootstrap_status)"
        _menu_option '2.' "$(_menu_t manage_haproxy_bootstrap_disable)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_haproxy_bootstrap_status)"
        _menu_option '2.' "$(_menu_t manage_haproxy_bootstrap_enable)"
        ;;
      DEGRADED)
        _menu_option '1.' "$(_menu_t manage_haproxy_bootstrap_status)"
        _menu_option '2.' "$(_menu_t manage_haproxy_bootstrap_disable)"
        ;;
      *)
        _menu_option '1.' "$(_menu_t manage_haproxy_bootstrap_status)"
        ;;
    esac
    _menu_option '3.' "$(_menu_t manage_haproxy_xray_inbound)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$state:$choice" in
      ACTIVE:1|OFF:1|DEGRADED:1|CONFLICT:1|UNKNOWN:1)
        manage_run "$(_menu_t manage_haproxy_bootstrap_status)" management_action haproxy.bootstrap.inspect ;;
      OFF:2)
        manage_run "$(_menu_t manage_haproxy_bootstrap_enable)" python3 "$helper" "${manager_args[@]}" enable ;;
      ACTIVE:2|DEGRADED:2)
        manage_run "$(_menu_t manage_haproxy_bootstrap_disable)" python3 "$helper" "${manager_args[@]}" disable ;;
      *:3)
        manage_run "$(_menu_t manage_haproxy_xray_inbound)" python3 "$ROOT_DIR/lib/routing/haproxy_xray_inbound.py" menu ;;
      *:0) return 0 ;;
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
    _menu_option '3.' "$(_menu_t manage_mtproxyl_runtime)"
    _menu_option '4.' "$(_menu_t manage_haproxy_bootstrap)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/4/0]: ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$choice" in
      1) manage_run "$(_menu_t manage_warp)" python3 "$ROOT_DIR/lib/warp_masque.py" menu ;;
      2) manage_run "$(_menu_t manage_bridge)" bash "$ROOT_DIR/install.sh" --configure-bridge ;;
      3) manage_run "$(_menu_t manage_mtproxyl_runtime)" management_action mtproxyl.runtime.inspect ;;
      4) manage_haproxy_bootstrap_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}
