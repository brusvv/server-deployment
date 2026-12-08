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
    choice="$(installer_menu_read "  $(_menu_t choice) [1/3/0]: ")" || return 0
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
  local choice
  while true; do
    _menu_title "$(_menu_t manage_routing_generation_source)" "$(_menu_t manage_routing_generation_source_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_generation_source_github)"
    _menu_option '2.' "$(_menu_t manage_routing_generation_source_local)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_generation_source_github)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set github ;;
      2) manage_run "$(_menu_t manage_routing_generation_source_local)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set local ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_domain_sources_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_domain_sources)" "$(_menu_t manage_domain_sources_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_prepare_dlc)"
    _menu_option '2.' "$(_menu_t manage_routing_source_preview)"
    _menu_option '3.' "$(_menu_t manage_routing_build_whitelist)"
    _menu_option '4.' "$(_menu_t manage_routing_sources_show)"
    _menu_option '5.' "$(_menu_t manage_routing_sources_edit)"
    _menu_option '6.' "$(_menu_t manage_routing_source_provider)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–7/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_prepare_dlc)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc ;;
      2) manage_run "$(_menu_t manage_routing_source_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-source-preview ;;
      3) manage_run "$(_menu_t manage_routing_build_whitelist)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-build ;;
      4) manage_run "$(_menu_t manage_routing_sources_show)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-show ;;
      5) manage_run "$(_menu_t manage_routing_sources_edit)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit ;;
      6) manage_run "$(_menu_t manage_routing_source_provider)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select ;;
      7) manage_generation_source_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_client_whitelist_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_client_whitelist)" "$(_menu_t manage_client_whitelist_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_setup_whitelist_api)"
    _menu_option '2.' "$(_menu_t manage_client_protection_preview)"
    _menu_option '3.' "$(_menu_t manage_client_protection_apply)"
    _menu_option '4.' "$(_menu_t manage_client_whitelist_status)"
    _menu_option '5.' "$(_menu_t manage_client_whitelist_disable_preview)"
    _menu_option '6.' "$(_menu_t manage_client_whitelist_disable)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–6/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_setup_whitelist_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure-client-whitelist ;;
      2) manage_run "$(_menu_t manage_client_protection_preview)" python3 "$ROOT_DIR/lib/routing/client_protection.py" preview ;;
      3) manage_run "$(_menu_t manage_client_protection_apply)" python3 "$ROOT_DIR/lib/routing/client_protection.py" apply ;;
      4) manage_run "$(_menu_t manage_client_whitelist_status)" python3 "$ROOT_DIR/lib/routing/client_protection.py" status ;;
      5) manage_run "$(_menu_t manage_client_whitelist_disable_preview)" python3 "$ROOT_DIR/lib/routing/client_protection.py" disable-preview ;;
      6) manage_run "$(_menu_t manage_client_whitelist_disable)" python3 "$ROOT_DIR/lib/routing/client_protection.py" disable ;;
      0) return 0 ;;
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
    _menu_option '3.' "$(_menu_t manage_client_whitelist)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/3/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_client_rules_configure)" python3 "$ROOT_DIR/lib/routing/subscription_settings.py" menu ;;
      2) manage_run "$(_menu_t manage_client_templates_inspect)" python3 "$ROOT_DIR/lib/routing/whitelist/api.py" inspect-client-xray ;;
      3) manage_client_whitelist_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_xray_server_guard_menu() {
  local choice profile_name backup_path
  while true; do
    _menu_title "$(_menu_t manage_xray_server_guard)" "$(_menu_t manage_xray_server_guard_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_server_guard_preview)"
    _menu_option '2.' "$(_menu_t manage_routing_server_guard_apply)"
    _menu_option '3.' "$(_menu_t manage_routing_server_guard_backups)"
    _menu_option '4.' "$(_menu_t manage_routing_server_guard_rollback_preview)"
    _menu_option '5.' "$(_menu_t manage_routing_server_guard_rollback)"
    _menu_option '6.' "$(_menu_t manage_routing_server_guard_allowlist_status)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–6/0]: ")" || return 0
    case "$choice" in
      1)
        profile_name="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || return 0
        profile_name="${profile_name:-StealConfig}"
        manage_run "$(_menu_t manage_routing_server_guard_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" server-guard-preview --profile-name "$profile_name"
        ;;
      2)
        profile_name="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || return 0
        profile_name="${profile_name:-StealConfig}"
        manage_run "$(_menu_t manage_routing_server_guard_apply)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile_name"
        ;;
      3)
        profile_name="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || return 0
        profile_name="${profile_name:-StealConfig}"
        manage_run "$(_menu_t manage_routing_server_guard_backups)" python3 "$ROOT_DIR/lib/routing/server_guard.py" list-backups --profile-name "$profile_name"
        ;;
      4)
        profile_name="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || return 0
        profile_name="${profile_name:-StealConfig}"
        backup_path="$(installer_menu_read "  Backup path or filename [latest]: ")" || return 0
        if [[ -n "$backup_path" ]]; then
          manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile_name" --backup "$backup_path"
        else
          manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback-preview --profile-name "$profile_name"
        fi
        ;;
      5)
        profile_name="$(installer_menu_read "  $(_menu_t manage_routing_profile_name) [StealConfig]: ")" || return 0
        profile_name="${profile_name:-StealConfig}"
        backup_path="$(installer_menu_read "  Backup path or filename [latest]: ")" || return 0
        if [[ -n "$backup_path" ]]; then
          manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile_name" --backup "$backup_path"
        else
          manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile_name"
        fi
        ;;
      6)
        manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status
        ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_nftables_guard_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_nftables_guard)" "$(_menu_t manage_nftables_guard_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
    _menu_option '2.' "$(_menu_t manage_routing_nft_guard_apply)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_nft_guard_preview)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" nftables-guard-preview ;;
      2) manage_run "$(_menu_t manage_routing_nft_guard_apply)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      0) return 0 ;;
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
  local choice
  while true; do
    _menu_title "$(_menu_t manage_source_updates)" "$(_menu_t manage_source_updates_notice)"
    _menu_option '1.' "$(_menu_t manage_routing_auto_status)"
    _menu_option '2.' "$(_menu_t manage_routing_auto_enable_weekly)"
    _menu_option '3.' "$(_menu_t manage_routing_auto_enable_daily)"
    _menu_option '4.' "$(_menu_t manage_routing_auto_disable)"
    _menu_option '5.' "$(_menu_t manage_routing_auto_run)"
    _menu_option '6.' "$(_menu_t manage_routing_auto_report)"
    _menu_option '7.' "$(_menu_t manage_routing_auto_approve)"
    _menu_option '8.' "$(_menu_t manage_routing_auto_rollback)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–8/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_auto_status)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" status ;;
      2) manage_run "$(_menu_t manage_routing_auto_enable_weekly)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule weekly ;;
      3) manage_run "$(_menu_t manage_routing_auto_enable_daily)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --enable --schedule daily ;;
      4) manage_run "$(_menu_t manage_routing_auto_disable)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" configure --disable ;;
      5) manage_run "$(_menu_t manage_routing_auto_run)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" run-now ;;
      6) manage_run "$(_menu_t manage_routing_auto_report)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" report ;;
      7) manage_run "$(_menu_t manage_routing_auto_approve)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" approve-pending ;;
      8) manage_run "$(_menu_t manage_routing_auto_rollback)" python3 "$ROOT_DIR/lib/routing/source_auto_update.py" rollback-latest ;;
      0) return 0 ;;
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
    _menu_option '2.' "$(_menu_t manage_route_diagnostics)"
    _menu_option '3.' "$(_menu_t manage_domain_sources)"
    _menu_option '4.' "$(_menu_t manage_client_subscriptions)"
    _menu_option '5.' "$(_menu_t manage_server_protection)"
    _menu_option '6.' "$(_menu_t manage_source_updates)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–6/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_routing_status)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" status ;;
      2) manage_route_diagnostics_menu ;;
      3) manage_domain_sources_menu ;;
      4) manage_client_subscriptions_menu ;;
      5) manage_server_protection_menu ;;
      6) manage_source_updates_menu ;;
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

manage_network_services_menu() {
  local choice
  while true; do
    _menu_title "$(_menu_t manage_network_services)" "$(_menu_t manage_network_services_notice)"
    _menu_option '1.' "$(_menu_t manage_warp)"
    _menu_option '2.' "$(_menu_t manage_bridge)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1/2/0]: ")" || return 0
    case "$choice" in
      1) manage_run "$(_menu_t manage_warp)" python3 "$ROOT_DIR/lib/warp_masque.py" menu ;;
      2) manage_run "$(_menu_t manage_bridge)" bash "$ROOT_DIR/install.sh" --configure-bridge ;;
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
    _menu_option '4.' "$(_menu_t manage_data_transfer)"
    _menu_option '5.' "$(_menu_t manage_api)"
    _menu_option '6.' "$(_menu_t manage_network_services)"
    _menu_option '7.' "$(_menu_t manage_uninstall)"
    printf '\n  ──────────────────────────────────────────────────────\n'
    _menu_option '0.' "$(_menu_t manage_back)"
    printf '\n'
    choice="$(installer_menu_read "  $(_menu_t choice) [1–7/0]: ")" || return 0
    case "$choice" in
      1) manage_backups_menu ;;
      2) manage_diagnostics_menu ;;
      3) manage_routing_menu ;;
      4) manage_data_transfer_menu ;;
      5) manage_run "$(_menu_t manage_api)" python3 "$ROOT_DIR/lib/remnawave_api.py" configure ;;
      6) manage_network_services_menu ;;
      7) manage_uninstall_menu ;;
      0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_menu
