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
HAProxy must own public TCP/443 only after the guarded cutover. Do not leave the
public Xray inbound bound to 0.0.0.0:443 once HAProxy takes that port.

In the selected Remnawave Config Profile (currently observed profile name:
StealConfig), add a second inbound with:
- unique tag, for example Steal-Haproxy;
- listen=127.0.0.1 and port=1443 (or XRAY_LOOPBACK_HOST/XRAY_LOOPBACK_PORT);
- protocol VLESS, the same transport and REALITY structure/security values as
  the current Steal inbound;
- the same REALITY fallback target /dev/shm/nginx.sock and xver=1;
- set streamSettings.sockopt.acceptProxyProtocol=true on this dedicated
  inbound only. The temporary HAProxy SNI bootstrap always sends PROXY v1.
- apply the Config Profile to the intended local Node and restart/redeploy it.
- do not manually change XRAY_SEND_PROXY or
  XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED in services.env. The combined
  bootstrap manager backs up services.env and sets both flags only after
  the operator's typed READY attestation.
- Never enable acceptProxyProtocol on the existing public :443 inbound.

Do not copy static user UUIDs into settings.clients. Remnawave manages the VLESS
client list; the Config Profile may contain an empty clients array and the Node's
effective config is populated by Panel/user access state. After adding the inbound,
enable it on the Node under Nodes -> Management -> Node Card -> Core Configuration,
keeping the existing Steal inbound enabled as well.

Then edit every Internal Squad that currently grants access to Steal and enable
Steal-Haproxy in the same squad(s). This lets the same users be provisioned on
the loopback inbound. Do NOT create or repoint a public Host to Steal-Haproxy yet.
Without a Host linked to it, the additional inbound is not published as a client
endpoint; in particular, no Host/subscription must expose port 1443.

Keep all existing public Host(s) bound to Steal while it is still serving public
:443. Record their Address, visibility, Remark, SNI, fingerprint, flow and other
Advanced Options before the later switch. At final cutover, after HAProxy has
successfully taken public :443, repoint each applicable public Host from Steal
to Steal-Haproxy and explicitly set the Host's external Port back to 443.
A Host normally inherits the inbound port, so leaving the inherited value would
publish the internal port 1443. Preserve the public Address/SNI and other
intended client-facing overrides. Do not perform this Host change during the
bootstrap phase.

Keep the existing public inbound on :443 unchanged for now. Apply/redeploy the
Node, then prove that both the original public inbound and the new loopback
listener are active and that the Node remains Online. Test actual client traffic
through the MTProxyL/HAProxy bootstrap listener (24443) with HAProxy sending
PROXY protocol before removing the old public inbound.

Only during the final 443 cutover remove or disable the old public :443 inbound
and keep the loopback inbound. Restart/redeploy the Node, verify :443 is now
free, then run the HAProxy stage with HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443.
Do not enable acceptProxyProtocol on the original public listener while clients
connect directly to it: direct clients do not send a PROXY header.

Keep XRAY_SEND_PROXY and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED coordinated:
when PROXY protocol is enabled, set both to 1 only after acceptProxyProtocol=true
is saved on the loopback inbound and the Node has loaded the updated profile.
When XRAY_SEND_PROXY=0, acceptProxyProtocol must remain false/absent. The
HAProxy stage refuses to add send-proxy unless the listener requirement and
explicit operator confirmation are enabled.

No Remnawave profile, Node or Host is changed by this helper.
Automatic Remnawave mutation remains disabled until the installed Panel's
OpenAPI schema, profile selection, inbound identifier and update payload are
pinned and tested.
EOF
