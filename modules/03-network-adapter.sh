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

printf 'Target Xray inbound: %s:%s\n' "$XRAY_LOOPBACK_HOST" "$XRAY_LOOPBACK_PORT"
printf 'Expected fallback socket: %s\n' "$NGINX_SOCKET"
if [[ -S "$NGINX_SOCKET" ]]; then
 info "Fallback socket exists"
else
 warn "Fallback socket not found; eGamesAPI may not be installed yet."
fi
cat <<'EOF'
HAProxy must own public TCP/443. Do not leave the Xray inbound bound to 0.0.0.0:443.
In the selected Remnawave Config Profile, first ADD a second Xray inbound
on 127.0.0.1:1443 (or XRAY_LOOPBACK_HOST:XRAY_LOOPBACK_PORT). Give it a unique
tag. Copy the current inbound's VLESS/REALITY credentials and security settings,
preserving dest=/dev/shm/nginx.sock and xver=1. Add
streamSettings.sockopt.acceptProxyProtocol=true to this loopback inbound so it
accepts the PROXY header sent by HAProxy.

Keep the existing public inbound on :443 unchanged for now. Restart/redeploy
the Node, then prove that both the original public inbound and the new loopback
listener are active. Test the loopback listener through HAProxy on the temporary
bootstrap port before removing the old public inbound.

Only during the final 443 cutover remove the old public :443 inbound and keep
the loopback inbound. Restart/redeploy the Node, verify :443 is now free, then
run the HAProxy stage with HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443. Do not enable
acceptProxyProtocol on the original public listener while clients connect
directly to it: direct clients do not send a PROXY header.

In config/services.env, keep XRAY_SEND_PROXY=0 until the loopback inbound is
confirmed to have acceptProxyProtocol=true and Node has loaded the updated
profile. Then set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 and XRAY_SEND_PROXY=1.
The HAProxy stage refuses to add send-proxy unless the listener requirement
and this explicit operator confirmation are enabled.

No Remnawave profile was changed by this helper.
Automatic mutation remains disabled until the installed panel's OpenAPI schema,
profile selection, inbound identifier and update payload are pinned and tested.
EOF
