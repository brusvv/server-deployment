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
  local choice profile profile_name profile_selection selection_status state backup
  if profile_selection="$(management_action protection.xrayserverguard.profiles.select)"; then
    :
  else
    selection_status=$?
    if [[ "$selection_status" == "10" ]]; then return 0; fi
    return "$selection_status"
  fi
  profile="$(manage_json_field "$profile_selection" uuid 2>/dev/null || true)"
  profile_name="$(manage_json_field "$profile_selection" name 2>/dev/null || true)"
  if [[ -z "$profile" || -z "$profile_name" ]]; then
    _menu_warn "$(_menu_t manage_invalid)"
    return 1
  fi
  while true; do
    state="$(manage_xray_server_guard_state "$profile")"
    _menu_title "$(_menu_t manage_xray_server_guard)" "$(_menu_t manage_xray_server_guard_notice)"
    printf '  %s: %s\n' "$(_menu_t manage_routing_profile_name)" "$profile_name"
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
  local path preview can_restore conflicts current_status
  path="$(installer_menu_read "$(_menu_t manage_backup_path_prompt)")" || { installer_menu_back_on_input_end $?; return $?; }
  path="${path:-latest}"

  # Resolve the default or a bare filename inside the private routing backup directory.
  # Absolute paths and explicit relative paths remain exactly as entered and are
  # subsequently checked by the fail-closed restore preview.
  if [[ "$path" == "latest" || ( "$path" != /* && "$path" != */* ) ]]; then
    path="$(python3 - "$ROOT_DIR" "$path" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
requested = sys.argv[2]
sys.path.insert(0, str(root / "lib" / "routing"))
import nft_guard

backup_dir = Path(nft_guard.DEFAULT_BACKUP_DIR)
if requested == "latest":
    candidates = [
        item for item in backup_dir.glob("nft-ru-guard-disable-*.json")
        if not item.is_symlink() and item.is_file()
    ]
    candidates.sort(key=lambda item: item.stat().st_mtime_ns, reverse=True)
    if not candidates:
        print("No nftables Guard recovery backups were found.", file=sys.stderr)
        raise SystemExit(1)
    print(candidates[0])
else:
    print(backup_dir / requested)
PY
    )" || {
      _menu_warn "$(_menu_t manage_failed)"
      manage_pause
      return 1
    }
  fi

  if ! preview="$(management_action protection.nftablesguard.restorepreview --backup "$path")"; then
    _menu_warn "$(_menu_t manage_failed)"
    manage_pause
    return 1
  fi

  can_restore="$(manage_json_field "$preview" can_restore_without_overwriting_external_state 2>/dev/null || true)"
  current_status="$(manage_json_field "$preview" current_status 2>/dev/null || true)"
  printf '\n  %s\n' "$(_menu_t manage_routing_nft_guard_restore_preview)"
  printf '  %s: %s\n' "$(_menu_t manage_backup_path_prompt)" "$path"
  printf '  Current nftables Guard state: %s\n' "${current_status:-UNKNOWN}"
  printf '%s\n' "$preview"
  if [[ "$can_restore" != "true" ]]; then
    conflicts="$(manage_json_field "$preview" conflicts 2>/dev/null || true)"
    _menu_warn "$(_menu_t manage_routing_nft_guard_restore_conflict)"
    [[ -n "$conflicts" ]] && printf '  %s\\n' "$conflicts"
    manage_pause
    return 1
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
