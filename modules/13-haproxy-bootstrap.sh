#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
load_config
require_root

settings="${MTPROXYL_SETTINGS:-${MTProxyL_DIR:-/opt/mtproxyl}/settings.conf}"
config="${HAPROXY_CONFIG:-${MTProxyL_DIR:-/opt/mtproxyl}/haproxy-custom.cfg}"
binary="${HAPROXY_BIN:-/opt/mtproxyl-haproxy/sbin/haproxy}"
service="${HAPROXY_SERVICE:-mtproxyl-haproxy.service}"
bootstrap_port="${HAPROXY_SNI_BOOTSTRAP_PORT:-24444}"
xray_host="${XRAY_LOOPBACK_HOST:-127.0.0.1}"
xray_port="${XRAY_LOOPBACK_PORT:-1443}"
telemt_host="${MTPROXYL_DIRECT_BACKEND_HOST:-127.0.0.1}"
xray_hint="${XRAY_LISTENER_PROCESS_HINT:-rw-core}"
telemt_hint="${MTPROXYL_LISTENER_PROCESS_HINT:-logwatchd}"

[[ "$bootstrap_port" =~ ^[0-9]{1,5}$ ]] || die "HAPROXY_SNI_BOOTSTRAP_PORT must be a TCP port."
(( 10#$bootstrap_port >= 1024 && 10#$bootstrap_port <= 65535 )) ||
 die "HAPROXY_SNI_BOOTSTRAP_PORT must be in the range 1024..65535."
[[ "$xray_port" =~ ^[0-9]{1,5}$ ]] || die "XRAY_LOOPBACK_PORT must be a TCP port."
[[ "$xray_host" == "127.0.0.1" ]] || die "Bootstrap Xray target must be loopback 127.0.0.1."
[[ "$telemt_host" == "127.0.0.1" ]] || die "Bootstrap Telemt target must be loopback 127.0.0.1."
[[ "$XRAY_LISTENER_REQUIRED" == "1" ]] ||
 die "XRAY_LISTENER_REQUIRED=1 is required for the SNI bootstrap stage."
[[ "${XRAY_SEND_PROXY:-0}" == "1" && "${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}" == "1" ]] ||
 die "Confirm acceptProxyProtocol=true on the dedicated Xray inbound, then set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 and XRAY_SEND_PROXY=1."

[[ -f "$settings" && ! -L "$settings" ]] || die "MTProxyL settings file is missing or not a regular file: $settings"
[[ -f "$config" && ! -L "$config" && -s "$config" ]] ||
 die "MTProxyL custom HAProxy config is missing or empty: $config"
[[ -x "$binary" && ! -L "$binary" ]] || die "MTProxyL HAProxy binary is missing or not executable: $binary"
command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required."
command -v systemctl >/dev/null 2>&1 || die "systemctl is required."
command -v python3 >/dev/null 2>&1 || die "python3 is required."

grep -Eq "^[[:space:]]*FRONT_SERVER=['\"]haproxy['\"]" "$settings" ||
 die "MTProxyL FRONT_SERVER must be haproxy."
grep -Eq "^[[:space:]]*NGINX_CUSTOM_ENABLED=['\"]true['\"]" "$settings" ||
 die "Enable the MTProxyL custom frontend config before running this stage."
grep -Eq "^[[:space:]]*SELFMASK_ENABLED=['\"]true['\"]" "$settings" ||
 die "Selfmask must remain enabled for the current bootstrap-only layout."
grep -Eq "^[[:space:]]*WEB_ENABLED=['\"]false['\"]" "$settings" ||
 die "This bootstrap stage is only for WEB_ENABLED=false; use the shared-WEB stage for a WEB-enabled layout."

if grep -Eq "^[[:space:]]*PROXY_PROTOCOL=['\"]true['\"]" "$settings"; then
 die "MTProxyL Telemt PROXY_PROTOCOL=true is not supported by this bootstrap backend yet."
fi

unit_definition="$(systemctl cat "$service" 2>/dev/null)" ||
 die "Cannot read systemd unit $service."
grep -Fq -- "$config" <<< "$unit_definition" ||
 die "Systemd unit $service does not reference the active custom config $config."
grep -Fq -- "$binary" <<< "$unit_definition" ||
 die "Systemd unit $service does not use the configured HAProxy binary $binary."

# Read PROXY_PORT as data; do not source settings.conf as shell code.
telemt_port="$(python3 - "$settings" <<'PY'
import re, sys
path = sys.argv[1]
pattern = re.compile(r"""^PROXY_PORT=(?:'([^']*)'|"([^"]*)")\s*$""")
for raw in open(path, encoding="utf-8"):
    match = pattern.fullmatch(raw.strip())
    if match:
        print(next(value for value in match.groups() if value is not None))
        break
else:
    raise SystemExit("PROXY_PORT is missing from MTProxyL settings")
PY
)" || die "Could not read MTProxyL PROXY_PORT."
[[ "$telemt_port" =~ ^[0-9]{1,5}$ ]] ||
 die "MTProxyL PROXY_PORT is invalid: $telemt_port"
(( 10#$telemt_port >= 1 && 10#$telemt_port <= 65535 )) ||
 die "MTProxyL PROXY_PORT is outside the valid TCP range."
[[ "$bootstrap_port" != "$telemt_port" && "$bootstrap_port" != "$xray_port" &&
   "$bootstrap_port" != "80" && "$bootstrap_port" != "443" ]] ||
 die "Bootstrap port must be distinct from 80, 443, Telemt and Xray."

# Keep the current direct services as backends. Do not stop or move either.
telemt_listener="$(ss -H -lntp "( sport = :$telemt_port )" 2>/dev/null)" ||
 die "Could not inspect Telemt listener on port $telemt_port."
[[ -n "$telemt_listener" ]] ||
 die "Telemt is not listening on port $telemt_port."
grep -Eq "(0\.0\.0\.0|127\.0\.0\.1):$telemt_port" <<< "$telemt_listener" ||
 die "Telemt must be reachable through IPv4 loopback or wildcard on port $telemt_port."
grep -Fq "$telemt_hint" <<< "$telemt_listener" ||
 die "Port $telemt_port is not owned by the expected Telemt process hint '$telemt_hint'."

xray_listener="$(ss -H -lntp "( sport = :$xray_port )" 2>/dev/null)" ||
 die "Could not inspect Xray listener on port $xray_port."
grep -Fq "127.0.0.1:$xray_port" <<< "$xray_listener" ||
 die "Dedicated Xray inbound is not listening on 127.0.0.1:$xray_port."
grep -Fq "$xray_hint" <<< "$xray_listener" ||
 die "Port $xray_port is not owned by the expected Xray process hint '$xray_hint'."

public_xray="$(ss -H -lntp "( sport = :443 )" 2>/dev/null)" ||
 die "Could not inspect current public TCP/443 owner."
grep -Eq "(0\.0\.0\.0|\*):443" <<< "$public_xray" ||
 die "The existing public Xray listener on TCP/443 was not found; refusing to proceed on an unexpected baseline."
grep -Fq "$xray_hint" <<< "$public_xray" ||
 die "Public TCP/443 is not owned by the expected Xray process hint '$xray_hint'."

bootstrap_listener="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ||
 die "Could not inspect bootstrap port $bootstrap_port."
[[ -z "$bootstrap_listener" ]] ||
 die "Bootstrap TCP port $bootstrap_port is already occupied; active config will not be changed."

if ! systemctl is-active --quiet "$service"; then
 if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == 1 ]]; then
  warn "$service is not active; live application would require the service to be active."
 else
  die "$service is not active."
 fi
fi

tmp="$(mktemp "${config}.bootstrap.XXXXXX")"
# shellcheck disable=SC2317 # Invoked indirectly by the EXIT trap.
cleanup(){ rm -f -- "$tmp" "${new_file:-}" "${restore_file:-}"; }
trap cleanup EXIT

python3 "$SD_ROOT/lib/haproxy_bootstrap_config.py" "$config" "$tmp" \
 --settings "$settings" \
 --port "$bootstrap_port" \
 --xray-host "$xray_host" --xray-port "$xray_port" \
 --telemt-host "$telemt_host" --telemt-port "$telemt_port" \
 --domains "$REMNAWAVE_SNI_DOMAINS" \
 --panel-domain "${PANEL_DOMAIN:-}" \
 --subscription-domain "${SUBSCRIPTION_DOMAIN:-}" \
 --selfsteal-domain "${SELFSTEAL_DOMAIN:-}" \
 --xray-send-proxy "$XRAY_SEND_PROXY" ||
 die "Could not prepare the bootstrap SNI HAProxy candidate."

"$binary" -c -q -f "$tmp" || die "HAProxy rejected the bootstrap candidate; active config was not changed."
info "Bootstrap SNI candidate passed HAProxy syntax validation."
info "Target: *:$bootstrap_port; Remnawave SNI -> $xray_host:$xray_port; default -> $telemt_host:$telemt_port."
info "Existing public Xray :443, Xray loopback :$xray_port, Telemt :$telemt_port, HTTP :80 and Selfmask loopback listener remain separate."
info "No firewall rules will be changed by this stage."

if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == "1" ]]; then
 info "Read-only bootstrap SNI check complete; no active config or service was changed."
 exit 0
fi

if ! ( : > /dev/tty ) 2>/dev/null; then
 die "Applying the HAProxy bootstrap listener requires an interactive terminal."
fi
confirm "Add the temporary SNI bootstrap listener on TCP/$bootstrap_port and reload $service?" || {
 info "Bootstrap SNI change cancelled; active config was not changed."
 exit 10
}

backup="${config}.before-sni-bootstrap.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
cp -a -- "$config" "$backup"
chmod go-rwx "$backup" 2>/dev/null || true
new_file="${config}.bootstrap-new.$$"
restore_file="${config}.bootstrap-restore.$$"
install -m "$(stat -c '%a' "$config")" "$tmp" "$new_file"
chown --reference="$config" "$new_file"
mv -f -- "$new_file" "$config"

haproxy_owns_port() {
 ss -H -lntp "( sport = :$1 )" 2>/dev/null | grep -Eq 'users:\(\("haproxy",'
}
still_owned_by() {
 local port="$1" process="$2" output
 output="$(ss -H -lntp "( sport = :$port )" 2>/dev/null || true)"
 grep -Fq "$process" <<< "$output"
}

if systemctl reload "$service" &&
   systemctl is-active --quiet "$service" &&
   haproxy_owns_port "$bootstrap_port" &&
   still_owned_by "$telemt_port" "$telemt_hint" &&
   still_owned_by "$xray_port" "$xray_hint" &&
   still_owned_by 443 "$xray_hint"; then
 info "Bootstrap SNI listener activated successfully on TCP/$bootstrap_port."
 info "Backup: $backup"
 info "UFW was not modified. Add a source-restricted allow rule for the test client on TCP/$bootstrap_port before external testing."
 exit 0
fi

err "HAProxy reload or post-reload listener verification failed; restoring the previous config."
cp -a -- "$backup" "$restore_file"
mv -f -- "$restore_file" "$config"
if systemctl reload "$service" && systemctl is-active --quiet "$service"; then
 err "Previous config restored and reloaded. The bootstrap listener change was rolled back."
else
 err "Previous config restored on disk, but reload also failed. Inspect $service immediately."
fi
exit 1
