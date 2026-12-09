#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
load_config
source "$SD_ROOT/lib/port-discovery.sh"
require_root

if [[ -f "$SD_PORT_PLAN_FILE" && ! -L "$SD_PORT_PLAN_FILE" ]]; then
 load_port_plan
 info "Using the pending HAProxy port plan as the Xray target."
fi

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 info "MANUAL HAND-OFF: this stage only describes the required Remnawave Config Profile changes; it does not configure or verify them."
 exit 0
fi

printf 'Target Xray inbound: %s:%s\n' "$XRAY_LOOPBACK_HOST" "$XRAY_LOOPBACK_PORT"
printf 'Expected fallback socket: %s\n' "$NGINX_SOCKET"
if [[ -S "$NGINX_SOCKET" ]]; then
 info "Fallback socket exists"
else
 warn "Fallback socket not found; eGamesAPI may not be installed yet."
fi
cat <<'EOF'
HAProxy must own public TCP/443. Do not leave the Xray inbound bound to 0.0.0.0:443.
In the selected Remnawave Config Profile, prepare the Xray inbound on
127.0.0.1:1443 (or XRAY_LOOPBACK_HOST:XRAY_LOOPBACK_PORT), preserving REALITY,
dest=/dev/shm/nginx.sock and xver=1. Add streamSettings.sockopt.acceptProxyProtocol=true
to this loopback inbound so it accepts the PROXY header sent by HAProxy.

Do not enable acceptProxyProtocol on the current public inbound while direct
clients still connect to it: those clients do not send a PROXY header. Perform
the profile change as part of the coordinated 443 cutover, then restart/redeploy
the Node and prove that the loopback listener is active before enabling HAProxy.

In config/services.env, keep XRAY_SEND_PROXY=0 until the loopback inbound is
confirmed to have acceptProxyProtocol=true and Node has loaded the updated
profile. Then set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 and XRAY_SEND_PROXY=1.
The HAProxy stage refuses to add send-proxy unless the listener requirement
and this explicit operator confirmation are enabled.

No Remnawave profile was changed by this helper.
Automatic mutation remains disabled until the installed panel's OpenAPI schema,
profile selection, inbound identifier and update payload are pinned and tested.
EOF

# When the least-privilege Config Profile token is already configured, offer a
# read-only inspection of the selected profile. This never patches the Panel.
api_state_file="${SD_REMNAWAVE_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json}"
if [[ -r /dev/tty && -w /dev/tty ]] && \
   python3 "$SD_ROOT/lib/remnawave_api.py" status --state-file "$api_state_file" >/dev/null 2>&1; then
  info "A read-only Config Profile inspection is available. Select the profile by number."
  if python3 "$SD_ROOT/lib/remnawave_api.py" inspect-config-profile \
      --state-file "$api_state_file" \
      --loopback-host "$XRAY_LOOPBACK_HOST" \
      --loopback-port "$XRAY_LOOPBACK_PORT" </dev/tty >/dev/tty 2>&1; then
    info "Config Profile settings passed the read-only loopback/PROXY-protocol check."
  else
    inspect_result=$?
    if (( inspect_result == 2 )); then
      warn "Selected Config Profile does not yet satisfy the loopback/PROXY-protocol requirements."
    else
      info "Config Profile inspection was skipped or unavailable; manual verification is still required."
    fi
  fi
else
  info "Config Profile API token is not configured; skipping optional read-only Panel inspection."
fi

warn "MANUAL RUNTIME HAND-OFF REQUIRED: this stage never changes the Config Profile. Even after a read-only configuration PASS, redeploy the Node and independently verify the loopback listener before enabling HAProxy."
exit 12
