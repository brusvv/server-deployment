#!/usr/bin/env bash
# Routing management screens. Shared helpers and configuration are initialized by manage.sh.

manage_client_whitelist_menu() {
  local choice data state
  while true; do
    data="$(management_action routing.clientwhitelist.inspect 2>/dev/null)" || data=""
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
      APPLYING|DISABLING|RECOVERY_REQUIRED)
        _menu_option '1.' "$(_menu_t manage_client_whitelist_status)"
        _menu_option '2.' "$(_menu_t manage_client_whitelist_disable_preview)"
        _menu_option '3.' "$(_menu_t manage_client_whitelist_preserve_third)"
        _menu_option '4.' "$(_menu_t manage_routing_setup_whitelist_api)"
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
      ACTIVE:1|OFF:1|APPLYING:1|DISABLING:1|RECOVERY_REQUIRED:1|UNKNOWN:1) manage_run "$(_menu_t manage_client_whitelist_status)" management_action routing.clientwhitelist.inspect ;;
      ACTIVE:2|OFF:2) manage_run "$(_menu_t manage_client_protection_preview)" management_action routing.clientprotection.preview ;;
      OFF:3) manage_run "$(_menu_t manage_client_protection_enable)" python3 "$ROOT_DIR/lib/routing/client_protection.py" apply ;;
      ACTIVE:3|APPLYING:2|DISABLING:2|RECOVERY_REQUIRED:2) manage_run "$(_menu_t manage_client_whitelist_disable_preview)" management_action routing.clientwhitelist.disablepreview ;;
      ACTIVE:4) manage_run "$(_menu_t manage_client_whitelist_disable)" python3 "$ROOT_DIR/lib/routing/client_protection.py" disable ;;
      ACTIVE:5|OFF:4|RECOVERY_REQUIRED:4|UNKNOWN:2) manage_run "$(_menu_t manage_routing_setup_whitelist_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure-client-whitelist ;;
      ACTIVE:6) manage_run "$(_menu_t manage_client_whitelist_reconcile)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-reconcile-state ;;
      APPLYING:3|DISABLING:3|RECOVERY_REQUIRED:3) manage_run "$(_menu_t manage_client_whitelist_preserve_third)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-recovery-resolve ;;
      APPLYING:4|DISABLING:4|RECOVERY_REQUIRED:4) manage_run "$(_menu_t manage_routing_setup_whitelist_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure-client-whitelist ;;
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
      2) manage_run "$(_menu_t manage_client_templates_inspect)" management_action remnawave.clienttemplates.inspect ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}
