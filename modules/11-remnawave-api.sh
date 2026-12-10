#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

state_file="${SD_REMNAWAVE_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json}"
whitelist_state_file="${SD_CLIENT_WHITELIST_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/client-whitelist-api.json}"
extended_plus_required=0
if [[ "${SD_INSTALL_PROFILE:-}" == "remnawave-extended-plus" ]]; then
  extended_plus_required=1
  info "Extended+ requires the shared Server Deployment API token for Config Profiles, subscription protection and diagnostics. Declining setup or failing validation stops Extended+ before Routing & Protection."
fi

if (( extended_plus_required )); then
  info "Extended+ API setup provisions one least-privilege token named server-deployment for all Server Deployment API consumers."
fi

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  if python3 "$SD_ROOT/lib/remnawave_api.py" status --state-file "$state_file"; then
    info "Shared Server Deployment API token is configured."
  else
    result=$?
    if (( result == 10 )); then
      info "Shared Server Deployment API token is not configured; no changes made in check/dry-run mode."
    else
      warn "Could not read shared Remnawave API state; inspect its permissions and JSON."
    fi
  fi
  exit 0
fi

if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
  if (( extended_plus_required )); then
    warn "Extended+ cannot continue without an interactive API-token setup; Routing & Protection will not run."
  else
    info "Shared Server Deployment API token setup skipped: no controlling terminal is available."
  fi
  exit 10
fi

# The stage runner tees ordinary output to the protected run log. Send the
# credential prompt and API setup UI directly to the controlling TTY instead.
if (( extended_plus_required )); then
  if python3 "$SD_ROOT/lib/remnawave_api.py" configure-extended-plus --state-file "$state_file" --whitelist-state-file "$whitelist_state_file" </dev/tty >/dev/tty 2>/dev/tty; then
    info "Extended+ API credentials setup completed."
  else
    result=$?
    warn "Extended+ API token setup failed. The profile stops before Routing & Protection; resolve the API issue and rerun Extended+."
    exit 11
  fi
elif python3 "$SD_ROOT/lib/remnawave_api.py" initial --state-file "$state_file" </dev/tty >/dev/tty 2>/dev/tty; then
  info "Shared Server Deployment API token setup completed."
else
  result=$?
  if (( result == 10 )); then
    if (( extended_plus_required )); then
      warn "Extended+ API setup was declined. The profile stops before Routing & Protection; configure the token from Manage server and rerun Extended+."
    else
      info "Shared Server Deployment API token setup skipped; it can be configured later from Manage server."
    fi
  else
    if (( extended_plus_required )); then
      warn "Extended+ API setup failed. The base Remnawave components remain installed, but the profile stops before Routing & Protection; resolve the API issue and rerun Extended+."
    else
      warn "Shared Server Deployment API token setup did not complete. Base Remnawave installation remains intact; retry from Manage server."
    fi
  fi
  # Return a failure status; installer/main.sh decides whether the current
  # profile declared this API stage optional or mandatory.
  exit 11
fi
