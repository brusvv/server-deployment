#!/usr/bin/env bash
# Routing management screens. Shared helpers and configuration are initialized by manage.sh.

manage_xray_server_guard_state() {
  local profile="$1" list count rollback state preview changed
  list="$(management_action protection.xrayserverguard.backups.list --profile-name "$profile" 2>/dev/null)" || { printf UNKNOWN; return; }
  count="$(manage_json_field "$list" backups.length 2>/dev/null || true)"
  rollback="$(management_action protection.xrayserverguard.rollbackpreview --profile-name "$profile" 2>/dev/null)" || rollback=""
  if [[ -n "$rollback" ]]; then
    state="$(manage_json_field "$rollback" state 2>/dev/null || true)"
    case "$state" in READY_TO_ROLLBACK) printf ACTIVE; return ;; ALREADY_RESTORED) printf OFF; return ;; esac
  fi
  if [[ "$count" =~ ^[0-9]+$ ]] && (( count > 0 )); then printf DRIFT; return; fi
  preview="$(management_action protection.xrayserverguard.preview --profile-name "$profile" 2>/dev/null)" || preview=""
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
      ACTIVE:1|OFF:1|DRIFT:1|UNTRACKED_ACTIVE:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_server_guard_inspect)" management_action protection.xrayserverguard.inspect --profile-name "$profile" ;;
      ACTIVE:2|OFF:2|DRIFT:2|UNTRACKED_ACTIVE:2|UNKNOWN:2) manage_run "$(_menu_t manage_routing_server_guard_preview)" management_action protection.xrayserverguard.preview --profile-name "$profile" ;;
      OFF:3) manage_run "$(_menu_t manage_routing_server_guard_apply)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:3) manage_run "$(_menu_t manage_routing_server_guard_update)" python3 "$ROOT_DIR/lib/routing/server_guard.py" apply --profile-name "$profile" ;;
      ACTIVE:4)
        backup="$(installer_menu_read "  $(_menu_t manage_backup_path_prompt)")" || { installer_menu_back_on_input_end $?; return $?; }
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" management_action protection.xrayserverguard.rollbackpreview --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback_preview)" management_action protection.xrayserverguard.rollbackpreview --profile-name "$profile"; fi ;;
      ACTIVE:5)
        backup="$(installer_menu_read "  $(_menu_t manage_backup_path_prompt)")" || { installer_menu_back_on_input_end $?; return $?; }
        if [[ -n "$backup" ]]; then manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile" --backup "$backup"
        else manage_run "$(_menu_t manage_routing_server_guard_rollback)" python3 "$ROOT_DIR/lib/routing/server_guard.py" rollback --profile-name "$profile"; fi ;;
      ACTIVE:6|OFF:4|DRIFT:3|UNTRACKED_ACTIVE:3|UNKNOWN:3) manage_run "$(_menu_t manage_routing_server_guard_backups)" management_action protection.xrayserverguard.backups.list --profile-name "$profile" ;;
      ACTIVE:7|OFF:5|DRIFT:4|UNTRACKED_ACTIVE:4|UNKNOWN:4) manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" management_action protection.xrayserverguard.allowlist.inspect ;;
      *:0) return 0 ;;
      *) _menu_warn "$(_menu_t manage_invalid)" ;;
    esac
  done
}

manage_nft_guard_restore_menu() {
  local backup_dir="$STATE_DIR/routing/backups" choice preview can_restore path
  local -a backups=()
  if [[ -d "$backup_dir" ]]; then
    mapfile -t backups < <(find "$backup_dir" -maxdepth 1 -type f -name 'nft-ru-guard-disable-*.json' -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2-)
  fi
  if (( ${#backups[@]} == 0 )); then
    _menu_warn "$(_menu_t manage_routing_nft_guard_no_backups)"
    manage_pause
    return 0
  fi

  printf '\\n  %s\\n\\n' "$(_menu_t manage_routing_nft_guard_restore)"
  local index=1
  for path in "${backups[@]}"; do
    printf '  %s. %s\\n' "$index" "$(basename -- "$path")"
    ((index+=1))
  done
  printf '\\n'
  choice="$(installer_menu_read "  $(_menu_t choice) [0–${#backups[@]}]: ")" || { installer_menu_back_on_input_end $?; return $?; }
  [[ "$choice" =~ ^[0-9]+$ ]] || { _menu_warn "$(_menu_t manage_invalid)"; return 0; }
  (( 10#$choice == 0 )) && return 0
  (( 10#$choice >= 1 && 10#$choice <= ${#backups[@]} )) || { _menu_warn "$(_menu_t manage_invalid)"; return 0; }
  path="${backups[$((10#$choice-1))]}"

  if ! preview="$(management_action protection.nftablesguard.restorepreview --backup "$path")"; then
    _menu_warn "$(_menu_t manage_routing_nft_guard_backup_invalid)"
    manage_pause
    return 0
  fi
  printf '\\n%s\\n%s\\n' "$(_menu_t manage_routing_nft_guard_restore_preview)" "$preview"
  can_restore="$(manage_json_field "$preview" can_restore_without_overwriting_external_state 2>/dev/null || true)"
  if [[ "$can_restore" != true ]]; then
    _menu_warn "$(_menu_t manage_routing_nft_guard_restore_conflict)"
    manage_pause
    return 0
  fi
  manage_run "$(_menu_t manage_routing_nft_guard_restore)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore --backup "$path"
}

manage_nftables_guard_menu() {
  local choice data state
  while true; do
    data="$(management_action protection.nftablesguard.status 2>/dev/null)" || data=""
    state="$(manage_json_field "$data" status 2>/dev/null || true)"
    case "$state" in ACTIVE|OFF|RECOVERY_REQUIRED) ;; *) state=UNKNOWN ;; esac

    _menu_title "$(_menu_t manage_nftables_guard)" "$(_menu_t manage_nftables_guard_notice)"
    manage_component_status_line "$state"
    case "$state" in
      ACTIVE)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_update)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_disable_preview)"
        _menu_option '4.' "$(_menu_t manage_routing_nft_guard_disable)"
        ;;
      OFF)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_preview)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_apply)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_restore)"
        ;;
      RECOVERY_REQUIRED)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_status)"
        _menu_option '2.' "$(_menu_t manage_routing_nft_guard_disable_preview)"
        _menu_option '3.' "$(_menu_t manage_routing_nft_guard_disable)"
        _menu_option '4.' "$(_menu_t manage_routing_nft_guard_restore)"
        ;;
      *)
        _menu_option '1.' "$(_menu_t manage_routing_nft_guard_status)"
        ;;
    esac
    printf '\\n  ──────────────────────────────────────────────────────\\n'
    _menu_option '0.' "$(_menu_t back)"
    printf '\\n'
    choice="$(installer_menu_read "  $(_menu_t choice): ")" || { installer_menu_back_on_input_end $?; return $?; }
    case "$state:$choice" in
      ACTIVE:1|OFF:1) manage_run "$(_menu_t manage_routing_nft_guard_preview)" management_action protection.nftablesguard.preview ;;
      ACTIVE:2) manage_run "$(_menu_t manage_routing_nft_guard_update)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      ACTIVE:3|RECOVERY_REQUIRED:2) manage_run "$(_menu_t manage_routing_nft_guard_disable_preview)" management_action protection.nftablesguard.disablepreview ;;
      ACTIVE:4|RECOVERY_REQUIRED:3) manage_run "$(_menu_t manage_routing_nft_guard_disable)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable ;;
      OFF:2) manage_run "$(_menu_t manage_routing_nft_guard_apply)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;
      OFF:3|RECOVERY_REQUIRED:4) manage_nft_guard_restore_menu ;;
      RECOVERY_REQUIRED:1|UNKNOWN:1) manage_run "$(_menu_t manage_routing_nft_guard_status)" management_action protection.nftablesguard.status ;;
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
