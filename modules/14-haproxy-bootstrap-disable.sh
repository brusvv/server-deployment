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
[[ "$xray_host" == "127.0.0.1" ]] || die "Bootstrap Xray target must be loopback 127.0.0.1."
[[ "$telemt_host" == "127.0.0.1" ]] || die "Bootstrap Telemt target must be loopback 127.0.0.1."
[[ -f "$settings" && ! -L "$settings" ]] || die "MTProxyL settings file is missing or unsafe: $settings"
[[ -f "$config" && ! -L "$config" && -s "$config" ]] || die "HAProxy custom config is missing or unsafe: $config"
[[ -x "$binary" && ! -L "$binary" ]] || die "HAProxy binary is missing or not executable: $binary"
command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required."
command -v systemctl >/dev/null 2>&1 || die "systemctl is required."
command -v python3 >/dev/null 2>&1 || die "python3 is required."

grep -Eq "^[[:space:]]*FRONT_SERVER=['\"]haproxy['\"]" "$settings" ||
 die "MTProxyL FRONT_SERVER must be haproxy."
grep -Eq "^[[:space:]]*NGINX_CUSTOM_ENABLED=['\"]true['\"]" "$settings" ||
 die "MTProxyL custom HAProxy config must remain enabled."
grep -Eq "^[[:space:]]*SELFMASK_ENABLED=['\"]true['\"]" "$settings" ||
 die "Selfmask must remain enabled."
grep -Eq "^[[:space:]]*WEB_ENABLED=['\"]false['\"]" "$settings" ||
 die "This SNI bootstrap disable stage expects the current WEB_ENABLED=false layout."

unit_definition="$(systemctl cat "$service" 2>/dev/null)" ||
 die "Cannot read systemd unit $service."
grep -Fq -- "$config" <<< "$unit_definition" ||
 die "Systemd unit $service does not reference the configured HAProxy file."
grep -Fq -- "$binary" <<< "$unit_definition" ||
 die "Systemd unit $service does not use the configured HAProxy binary."
systemctl is-active --quiet "$service" || die "$service must be active before removing the managed listener."

telemt_port="$(python3 - "$settings" <<'PY'
import re, sys
pattern = re.compile(r"""^PROXY_PORT=(?:'([^']*)'|"([^"]*)")\s*$""")
for raw in open(sys.argv[1], encoding="utf-8"):
    match = pattern.fullmatch(raw.strip())
    if match:
        print(next(value for value in match.groups() if value is not None))
        break
else:
    raise SystemExit("PROXY_PORT is missing from MTProxyL settings")
PY
)" || die "Could not read MTProxyL PROXY_PORT."
[[ "$telemt_port" =~ ^[0-9]{1,5}$ ]] || die "MTProxyL PROXY_PORT is invalid."
(( 10#$telemt_port >= 1 && 10#$telemt_port <= 65535 )) || die "MTProxyL PROXY_PORT is outside the valid TCP range."

telemt_listener="$(ss -H -lntp "( sport = :$telemt_port )" 2>/dev/null)" ||
 die "Could not inspect Telemt listener."
[[ -n "$telemt_listener" ]] || die "Telemt is not listening on port $telemt_port."
grep -Fq "$telemt_hint" <<< "$telemt_listener" ||
 die "Telemt port $telemt_port is not owned by expected process '$telemt_hint'."
xray_listener="$(ss -H -lntp "( sport = :$xray_port )" 2>/dev/null)" ||
 die "Could not inspect dedicated Xray listener."
grep -Fq "127.0.0.1:$xray_port" <<< "$xray_listener" ||
 die "Dedicated Xray inbound is not listening on 127.0.0.1:$xray_port."
grep -Fq "$xray_hint" <<< "$xray_listener" ||
 die "Dedicated Xray inbound is not owned by expected process '$xray_hint'."
public_xray="$(ss -H -lntp "( sport = :443 )" 2>/dev/null)" ||
 die "Could not inspect public Xray listener."
grep -Eq "(0\.0\.0\.0|\*):443" <<< "$public_xray" ||
 die "The existing public listener on TCP/443 was not found."
grep -Fq "$xray_hint" <<< "$public_xray" ||
 die "Public TCP/443 is not owned by expected Xray process '$xray_hint'."

listener="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ||
 die "Could not inspect bootstrap listener."
if [[ -n "$listener" ]] && ! grep -Fq 'haproxy' <<< "$listener"; then
 die "Bootstrap port $bootstrap_port is occupied by a process other than HAProxy; refusing to touch it."
fi

tmp="$(mktemp "${config}.bootstrap-disable.XXXXXX")"
new_file=""
restore_file=""
# shellcheck disable=SC2317 # Invoked indirectly by the EXIT trap.
cleanup(){ rm -f -- "$tmp" "${new_file:-}" "${restore_file:-}"; }
trap cleanup EXIT

python3 "$SD_ROOT/lib/haproxy_bootstrap_config.py" "$config" "$tmp" --remove-bootstrap ||
 die "Could not remove the managed SNI bootstrap block."
"$binary" -c -q -f "$tmp" || die "HAProxy rejected the config without the SNI block; active config was not changed."
info "HAProxy candidate without the managed SNI listener passed syntax validation."

if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == "1" ]]; then
 info "Read-only disable preflight complete; active config and service were not changed."
 exit 0
fi

confirm "Remove the managed SNI bootstrap listener on TCP/$bootstrap_port and reload $service?" || {
 info "Disable cancelled; active config was not changed."
 exit 10
}

backup="${config}.before-sni-bootstrap-disable.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
cp -a -- "$config" "$backup"
chmod go-rwx "$backup" 2>/dev/null || true
new_file="${config}.bootstrap-disable-new.$$"
restore_file="${config}.bootstrap-disable-restore.$$"
install -m "$(stat -c '%a' "$config")" "$tmp" "$new_file"
chown --reference="$config" "$new_file"
mv -f -- "$new_file" "$config"

still_owned_by() {
 local port="$1" process="$2" output
 output="$(ss -H -lntp "( sport = :$port )" 2>/dev/null || true)"
 grep -Fq "$process" <<< "$output"
}

if systemctl reload "$service" &&
   systemctl is-active --quiet "$service" &&
   [[ -z "$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ]] &&
   still_owned_by "$telemt_port" "$telemt_hint" &&
   still_owned_by "$xray_port" "$xray_hint" &&
   still_owned_by 443 "$xray_hint"; then
 info "Managed SNI bootstrap listener removed from HAProxy."
 info "Public Xray :443, dedicated Xray :$xray_port and Telemt :$telemt_port remain present."
 info "HTTP :80, Selfmask and firewall rules were not modified."
 info "Backup: $backup"
 exit 0
fi

err "HAProxy reload or post-disable verification failed; restoring the previous config."
cp -a -- "$backup" "$restore_file"
mv -f -- "$restore_file" "$config"
if systemctl reload "$service" && systemctl is-active --quiet "$service"; then
 err "Previous HAProxy config restored and reloaded. Disable was rolled back."
else
 err "Previous config restored on disk, but reload also failed. Inspect $service immediately."
fi
exit 1
