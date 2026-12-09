#!/usr/bin/env bash
set -Eeuo pipefail

source "$SD_ROOT/lib/common.sh"
require_root

ZONE_FILE="${SD_RU_ZONE_FILE:-/etc/nftables.d/ru.zone}"
ZONE_DIR="$(dirname -- "$ZONE_FILE")"
STATE_ROOT="${STATE_DIR:-/var/lib/server-deployment}"
GENERATED_LIST="$STATE_ROOT/routing/generated/client-whitelist.txt"
PROTECTION_MANAGER="$SD_ROOT/lib/routing/protection_manager.py"
CLIENT_PROTECTION="$SD_ROOT/lib/routing/client_protection.py"
SERVER_GUARD="$SD_ROOT/lib/routing/server_guard.py"
NFT_GUARD="$SD_ROOT/lib/routing/nft_guard.py"
EXTENDED_PLUS_JOURNAL="$SD_ROOT/lib/routing/extended_plus_journal.py"
JOURNAL_FILE="$STATE_ROOT/routing/extended-plus-journal.json"
RUN_ID=""
REMWAVE_API="$SD_ROOT/lib/remnawave_api.py"
API_STATE_FILE="${SD_REMNAWAVE_API_STATE_FILE:-$STATE_ROOT/remnawave/api.json}"
WHITELIST_API_STATE_FILE="${SD_CLIENT_WHITELIST_API_STATE_FILE:-$STATE_ROOT/remnawave/client-whitelist-api.json}"
applied_components=()

extract_component_backup_path() {
  local output_file="$1"
  python3 - "$output_file" <<'PY'
import json
import re
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
decoder = json.JSONDecoder()
found = []

for offset, char in enumerate(text):
    if char != "{":
        continue
    try:
        value, _ = decoder.raw_decode(text[offset:])
    except json.JSONDecodeError:
        continue
    if not isinstance(value, dict):
        continue
    # Accept only the known top-level component result shapes. Do not search
    # arbitrary Panel/config payloads for a user-controlled key named backup.
    template_result = value.get("template_apply")
    if isinstance(template_result, dict):
        candidate = template_result.get("backup")
    elif value.get("applied") is True:
        candidate = value.get("backup")
    else:
        candidate = None
    if isinstance(candidate, str) and candidate.startswith("/"):
        found.append(candidate)

if not found:
    for match in re.finditer(r"(?:Recovery backup|recovery backup):\s*(/[^\s]+)", text, re.IGNORECASE):
        found.append(match.group(1).rstrip(".,;:"))

print(found[-1] if found else "")
PY
}

run_tty() {
  local label="$1"
  shift
  local output_dir output_file backup_path result
  local -a journal_args
  [[ -n "$RUN_ID" ]] || die "Extended+ journal was not initialized before component apply."

  output_dir="$STATE_ROOT/routing/staging"
  mkdir -p -- "$output_dir"
  chmod 0700 "$output_dir"
  output_dir="$(cd -- "$output_dir" && pwd -P)"
  output_file="$(mktemp "$output_dir/.extended-plus-output.XXXXXX")"
  chmod 0600 "$output_file"

  python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" component-start "$RUN_ID" --component "$label" --capture-path "$output_file" >/dev/null || {
    rm -f -- "$output_file"
    die "Could not record the start and capture path of $label in the Extended+ journal."
  }

  # Preserve the interactive TTY while capturing the final JSON result so the
  # exact component backup path can be written to the durable execution journal.
  if "$@" </dev/tty 2>&1 | tee /dev/tty >"$output_file"; then
    backup_path="$(extract_component_backup_path "$output_file")"
    journal_args=(python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" component-success "$RUN_ID" --component "$label")
    if [[ -n "$backup_path" ]]; then
      journal_args+=(--backup-path "$backup_path" --backup-role pre_apply)
    fi
    if "${journal_args[@]}" >/dev/null; then
      rm -f -- "$output_file"
      applied_components+=("$label")
      return 0
    fi
    die "The $label apply succeeded, but its journal update failed. Captured output (including any backup path) was retained at $output_file. Inspect the journal before retrying."
  else
    result=$?
    backup_path="$(extract_component_backup_path "$output_file")"
    journal_args=(python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" component-fail "$RUN_ID" --component "$label" --exit-code "$result" --error "$label apply command exited with status $result")
    if [[ -n "$backup_path" ]]; then
      journal_args+=(--backup-path "$backup_path" --backup-role recovery)
    fi
    if ! "${journal_args[@]}" >/dev/null; then
      warn "Could not persist the failed component state; journal may remain IN_PROGRESS. Captured output was retained at $output_file."
    else
      rm -f -- "$output_file"
    fi
    printf "\\nERROR: %s failed (exit %s).\\n" "$label" "$result" >&2
    if (("${#applied_components[@]}" > 0)); then
      printf "Already applied successfully: %s\\n" "${applied_components[*]}" >&2
      printf "Review these components before retrying; the stage does not pretend to be a cross-system transaction.\\n" >&2
    fi
    exit "$result"
  fi
}

prepare_ru_zone() {
  local download backup_dir backup temp_file
  command -v curl >/dev/null 2>&1 || die "curl is required to download the IPdeny ru.zone source."
  [[ ! -L "$ZONE_FILE" ]] || die "RU-zone target must not be a symlink: $ZONE_FILE"
  install -d -m 0755 "$ZONE_DIR"
  temp_file="$(mktemp "$ZONE_DIR/.ru.zone.download.XXXXXX")"
  trap 'rm -f -- "$temp_file"' RETURN
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 180 \
    https://www.ipdeny.com/ipblocks/data/countries/ru.zone \
    -o "$temp_file" || die "Could not download the IPdeny RU-zone snapshot."

  PYTHONPATH="$SD_ROOT/lib" python3 - "$temp_file" <<'PY'
import sys
from routing.server_guard import load_ru_zone
zone = load_ru_zone(sys.argv[1])
print(
    "RU-zone validated: "
    f"{zone.raw_record_count} records, "
    f"{zone.unique_network_count} unique IPv4 networks, "
    f"SHA-256 {zone.sha256}"
)
PY

  if [[ -e "$ZONE_FILE" ]]; then
    [[ -f "$ZONE_FILE" ]] || die "Existing RU-zone target is not a regular file: $ZONE_FILE"
    backup_dir="$STATE_ROOT/routing/backups/ru-zone"
    install -d -m 0700 "$backup_dir"
    chmod 0700 "$backup_dir"
    backup="$backup_dir/ru.zone.$(date -u +%Y%m%dT%H%M%SZ).bak"
    install -o root -g root -m 0600 "$ZONE_FILE" "$backup"
    info "Previous RU-zone snapshot backed up to $backup"
  fi

  download="$ZONE_DIR/.ru.zone.install.$$"
  install -o root -g root -m 0644 "$temp_file" "$download"
  mv -f -- "$download" "$ZONE_FILE"
  chmod 0644 "$ZONE_FILE"
  info "Validated RU-zone snapshot installed at $ZONE_FILE"
  rm -f -- "$temp_file"
  trap - RETURN
}

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  info "Extended+ check-only mode: no DLC fetch, token setup, Panel write or firewall change."
  python3 "$PROTECTION_MANAGER" status --ru-zone "$ZONE_FILE"
  exit 0
fi

if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
  die "Extended+ Routing & Protection requires a controlling terminal; refusing headless setup."
fi

cat <<'EOF'
Extended+ — Foreign Single Routing & Protection

This stage will prepare the pinned DLC source and RU-zone snapshot, build the
Client Whitelist, then preview and explicitly apply three components:

  1. Client Whitelist — updates the five supported Subscription Templates.
  2. Xray Server RU Guard — updates the selected Remnawave Config Profile.
  3. nftables RU Guard — host-wide IPv4 filtering for new OUTPUT/FORWARD traffic.

Important scope:
  - The selected Xray Config Profile affects all traffic that uses that profile;
    these rules are not restricted to one inbound.
  - nftables Guard is host-wide, not limited to Xray or MTProxyL.
  - nftables Guard does not manage IPv6.
  - Each apply has its own typed APPLY confirmation and backup/read-back checks.
  - If a later apply fails, earlier successful applies remain in place.
EOF

printf '\n'
confirm "I understand the host-wide nftables scope and want to prepare Extended+?" || {
  info "Extended+ Routing & Protection declined; no routing rules or Panel templates changed."
  exit 10
}

prepare_ru_zone

info "Preparing the manifest-pinned Domain List Community checkout."
python3 "$PROTECTION_MANAGER" prepare-dlc --ru-zone "$ZONE_FILE"

info "Checking and building the Client Whitelist source artifact."
python3 "$PROTECTION_MANAGER" client-source-preview --ru-zone "$ZONE_FILE"
python3 "$PROTECTION_MANAGER" client-build --ru-zone "$ZONE_FILE" --output "$GENERATED_LIST"

info "Validating the dedicated Client Whitelist API token created during the initial Panel authorization."
python3 "$REMWAVE_API" status-client-whitelist --state-file "$WHITELIST_API_STATE_FILE" >/dev/null ||
  die "Client Whitelist API token is missing or invalid; rerun Extended+ API setup from Manage server."

printf "\n"
printf "Config Profiles returned by the local Remnawave Panel:\n"
profile_output="$(python3 "$REMWAVE_API" list-config-profiles --state-file "$API_STATE_FILE")" ||
  die "Could not retrieve Config Profiles from the local Remnawave Panel."
printf "%s\n" "$profile_output"

profile_count=$(printf '%s\n' "$profile_output" | awk '/^[[:space:]]*[0-9]+[.] / { count++ } END { print count+0 }')
(( profile_count > 0 )) || die "The local Panel returned no selectable Config Profiles."
printf "\nSelect the Config Profile active on the RemnaNode installed on THIS VPS.\n"
printf "Do not select a profile belonging only to another VPS.\n"
while true; do
  read -r -p "Config Profile number [1-$profile_count]: " profile_choice </dev/tty
  [[ "$profile_choice" =~ ^[0-9]+$ ]] || { warn "Enter a number from 1 to $profile_count."; continue; }
  (( profile_choice >= 1 && profile_choice <= profile_count )) || { warn "Enter a number from 1 to $profile_count."; continue; }
  PROFILE_NAME=$(printf '%s\n' "$profile_output" | sed -n "s/^[[:space:]]*${profile_choice}[.] //p")
  [[ -n "$PROFILE_NAME" ]] || { warn "The selected profile could not be resolved."; continue; }
  profile_confirm=""
  read -r -p "Confirm '$PROFILE_NAME' is active on the local RemnaNode. Type YES: " profile_confirm </dev/tty
  [[ "$profile_confirm" == "YES" ]] && break
  warn "Profile selection was not confirmed; choose again."
done

info "Single-server topology selected; VPS-A outbound selection is not required."
info "The optional VPS-A selector remains available for a separate cascade deployment."

info "Previewing all three components before any live apply."
python3 "$CLIENT_PROTECTION" install-preview --expanded-list "$GENERATED_LIST"
python3 "$SERVER_GUARD" preview --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
python3 "$NFT_GUARD" preview --ru-zone "$ZONE_FILE"

printf '\nAll previews passed. Each apply below asks for the exact word APPLY.\n'

RUN_ID="$(python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" begin --profile "$PROFILE_NAME" --owner-pid "$$")" ||
  die "Could not initialize the durable Extended+ execution journal."
info "Extended+ execution journal: $JOURNAL_FILE (run $RUN_ID)"

run_tty "Client Whitelist" \
  python3 "$CLIENT_PROTECTION" install-enable --expanded-list "$GENERATED_LIST"

run_tty "Xray Server Guard" \
  python3 "$SERVER_GUARD" apply --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"

run_tty "nftables Guard" \
  python3 "$NFT_GUARD" apply --ru-zone "$ZONE_FILE"
python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" finish "$RUN_ID" >/dev/null ||
  die "All three applies returned success, but the Extended+ journal could not be finalized. Inspect the journal before retrying."

cat <<'EOF'

Extended+ Routing & Protection applied successfully.

Next actions:
  - Redeploy/restart the local RemnaNode so the updated Xray Config Profile is loaded.
  - Verify the actual client egress and RU blocking behavior.
  - Confirm nftables persistence after a reboot and test both IPv4 and IPv6 policy.
EOF
info "Applied components successfully."

printf '\n'
read -r -p "Enable automatic routing source refresh? Default is weekly. Panel and firewall are never changed by this updater. [y/N]: " auto_update_answer </dev/tty
case "$auto_update_answer" in
  y|Y|yes|YES)
    printf '%s\n' '  1. Weekly - recommended' '  2. Daily'
    read -r -p "Schedule [1/2]: " auto_update_schedule </dev/tty
    case "$auto_update_schedule" in
      2) auto_update_schedule=daily ;;
      *) auto_update_schedule=weekly ;;
    esac
    if STATE_DIR="$STATE_ROOT" SD_RU_ZONE_FILE="$ZONE_FILE" python3 "$SD_ROOT/lib/routing/source_auto_update.py" configure --enable --schedule "$auto_update_schedule"; then
      info "Routing source auto-update enabled ($auto_update_schedule)."
    else
      warn "Could not enable the source auto-update timer. Extended+ remains installed; enable it later from Manage → Routing."
    fi
    ;;
  *)
    info "Routing source auto-update remains disabled. Enable it later from Manage → Routing."
    ;;
esac
