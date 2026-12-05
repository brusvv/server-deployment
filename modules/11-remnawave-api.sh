#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

state_file="${SD_REMNAWAVE_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json}"

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  if python3 "$SD_ROOT/lib/remnawave_api.py" status --state-file "$state_file"; then
    info "Shared Remnawave API credentials are configured."
  else
    result=$?
    if (( result == 10 )); then
      info "Shared Remnawave API setup is not configured; no changes made in check/dry-run mode."
    else
      warn "Could not read shared Remnawave API state; inspect its permissions and JSON."
    fi
  fi
  exit 0
fi

if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
  info "Shared Remnawave API setup skipped: no controlling terminal is available."
  exit 10
fi

# The stage runner tees ordinary output to the protected run log. Send the
# credential prompt and API setup UI directly to the controlling TTY instead.
if python3 "$SD_ROOT/lib/remnawave_api.py" initial --state-file "$state_file" </dev/tty >/dev/tty 2>/dev/tty; then
  info "Shared Remnawave API setup completed."
else
  result=$?
  if (( result == 10 )); then
    info "Shared Remnawave API setup skipped; it can be configured later from Manage server."
  else
    warn "Shared Remnawave API setup did not complete. Base Remnawave installation remains intact; retry from Manage server."
  fi
  # The shared API token is an optional integration. Signal a distinct
  # optional-failure status so profile orchestration can continue but report it.
  exit 11
fi
