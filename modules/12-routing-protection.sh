#!/usr/bin/env bash
set -Eeuo pipefail

source "$SD_ROOT/lib/common.sh"
require_root

ZONE_FILE="${SD_RU_ZONE_FILE:-/etc/nftables.d/ru.zone}"
ZONE_DIR="$(dirname -- "$ZONE_FILE")"
STATE_ROOT="${STATE_DIR:-/var/lib/server-deployment}"
GENERATED_LIST="$STATE_ROOT/routing/generated/client-whitelist.txt"
PROTECTION_MANAGER="$SD_ROOT/lib/routing/protection_manager.py"
WHITELIST_API="$SD_ROOT/lib/routing/whitelist/api.py"
SERVER_GUARD="$SD_ROOT/lib/routing/server_guard.py"
NFT_GUARD="$SD_ROOT/lib/routing/nft_guard.py"
REMWAVE_API="$SD_ROOT/lib/remnawave_api.py"
applied_components=()

run_tty() {
  local label="$1"
  shift
  if "$@" </dev/tty >/dev/tty 2>/dev/tty; then
    return 0
  else
    local result=$?
    printf '\nERROR: %s failed (exit %s).\n' "$label" "$result" >&2
    if (("${#applied_components[@]}" > 0)); then
      printf 'Already applied successfully: %s\n' "${applied_components[*]}" >&2
      printf 'Review these components before retrying; the stage does not pretend to be a cross-system transaction.\n' >&2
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

info "Configuring the dedicated least-privilege Client Whitelist API token."
run_tty "Client Whitelist API token setup" \
  python3 "$REMWAVE_API" configure-client-whitelist

printf '\n'
printf 'Enter the exact Config Profile name attached to the local RemnaNode on this VPS.\n'
printf 'Do not select a profile that belongs only to another VPS.\n'
read -r -p "Config Profile name: " PROFILE_NAME </dev/tty
[[ -n "$PROFILE_NAME" && "$PROFILE_NAME" == "${PROFILE_NAME//[$'\t\r\n']/}" ]] || die "A non-empty exact Config Profile name is required."
read -r -p "Confirm that '$PROFILE_NAME' is active on this VPS Node. Type YES: " profile_confirm </dev/tty
[[ "$profile_confirm" == "YES" ]] || die "Local Node/Profile association was not confirmed."

info "Previewing all three components before any live apply."
python3 "$WHITELIST_API" preview --expanded-list "$GENERATED_LIST"
python3 "$SERVER_GUARD" preview --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
python3 "$NFT_GUARD" preview --ru-zone "$ZONE_FILE"

printf '\nAll previews passed. Each apply below asks for the exact word APPLY.\n'

run_tty "Client Whitelist apply" \
  python3 "$WHITELIST_API" apply --expanded-list "$GENERATED_LIST"
applied_components+=("Client Whitelist")

run_tty "Xray Server Guard apply" \
  python3 "$SERVER_GUARD" apply --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
applied_components+=("Xray Server Guard")

run_tty "nftables Guard apply" \
  python3 "$NFT_GUARD" apply --ru-zone "$ZONE_FILE"
applied_components+=("nftables Guard")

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
    printf '  1. Weekly (recommended)\n  2. Daily\n'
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
\t\r\n']/}" ]] || die "A non-empty exact Config Profile name is required."
read -r -p "Confirm that '$PROFILE_NAME' is active on this VPS Node. Type YES: " profile_confirm </dev/tty
[[ "$profile_confirm" == "YES" ]] || die "Local Node/Profile association was not confirmed."

info "Previewing all three components before any live apply."
python3 "$WHITELIST_API" preview --expanded-list "$GENERATED_LIST"
python3 "$SERVER_GUARD" preview --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
python3 "$NFT_GUARD" preview --ru-zone "$ZONE_FILE"

printf '\nAll previews passed. Each apply below asks for the exact word APPLY.\n'

run_tty "Client Whitelist apply" \
  python3 "$WHITELIST_API" apply --expanded-list "$GENERATED_LIST"
applied_components+=("Client Whitelist")

run_tty "Xray Server Guard apply" \
  python3 "$SERVER_GUARD" apply --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
applied_components+=("Xray Server Guard")

run_tty "nftables Guard apply" \
  python3 "$NFT_GUARD" apply --ru-zone "$ZONE_FILE"
applied_components+=("nftables Guard")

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
    printf '  1. Weekly (recommended)\n  2. Daily\n'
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
