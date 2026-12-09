#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

assert_bootstrap_ports_safe() {
 local port output
 command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required to verify port ownership before MTProxyL installer hand-off."
 # HTTP-01 and the generated MTProxyL HTTP frontend need a free public :80.
 port="${PUBLIC_HTTP_PORT:-80}"
 [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "Invalid configured public HTTP port: $port"
 (( 10#$port >= 1 && 10#$port <= 65535 )) || die "Configured public HTTP port is out of range: $port"
 output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
  die "Could not inspect TCP port $port; refusing MTProxyL installer hand-off."
 [[ -z "$output" ]] ||
  die "Public HTTP port $port is already occupied. MTProxyL may activate its HTTP-01 frontend; stop here and resolve the conflict. Existing listeners are never stopped by this stage."

 port="${MTPROXYL_BOOTSTRAP_PORT:-}"
 [[ "$port" =~ ^[0-9]{1,5}$ ]] ||
  die "Set MTPROXYL_BOOTSTRAP_PORT to an unused temporary TCP port (for example 24443) before running the MTProxyL installer."
 (( 10#$port >= 1024 && 10#$port <= 65535 )) ||
  die "MTPROXYL_BOOTSTRAP_PORT must be between 1024 and 65535."
 [[ "$port" != "443" && "$port" != "80" ]] ||
  die "The MTProxyL bootstrap port must not be public HTTP/HTTPS port 80 or 443."
 output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
  die "Could not inspect bootstrap TCP port $port; refusing MTProxyL installer hand-off."
 [[ -z "$output" ]] ||
  die "MTProxyL bootstrap port $port is already occupied. Choose another port; refusing to start the third-party installer."

 # Xray is expected to continue owning public :443 while the MTProxyL frontend
 # is first prepared on the separate bootstrap port.
 output="$(ss -H -lntp "( sport = :443 )" 2>/dev/null || true)"
 if [[ -n "$output" ]]; then
  warn "Public TCP/443 is occupied; this is allowed during bootstrap. Keep its current owner running."
  while IFS= read -r listener; do [[ -n "$listener" ]] && warn "  $listener"; done <<< "$output"
 fi
}

run_layout_check() {
 python3 "$SD_ROOT/checks/mtproxyl-readiness.py" \
  --settings "${MTPROXYL_SETTINGS:-/opt/mtproxyl/settings.conf}" \
  --config "${HAPROXY_CONFIG:-/opt/mtproxyl/haproxy-custom.cfg}" \
  --web-domain "${WEB_DOMAIN:-}" \
  --selfmask-domain "${SELFMASK_DOMAIN:-}" \
  --selfmask-port "${SELFSTEAL_PORT:-8444}" \
  --remnawave-sni-domains "${REMNAWAVE_SNI_DOMAINS:-}" \
  --panel-domain "${PANEL_DOMAIN:-}" \
  --subscription-domain "${SUBSCRIPTION_DOMAIN:-}" \
  --selfsteal-domain "${SELFSTEAL_DOMAIN:-}"
}

# --check / --dry-run must never start an operator-supplied third-party installer.
# The initial bootstrap deliberately uses WEB_ENABLED=false; the WEB + Selfmask
# shared-layout readiness checker is reserved for the later public :443 cutover.
if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
  warn "MTPROXYL_INSTALLER_LOCAL is not set; optional proxy-stack installer preflight was skipped."
  exit 10
 fi
 [[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
 [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "Installer must be a regular, non-symlink file."
 bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "MTProxyL installer failed Bash syntax validation."
 "$MTPROXYL_INSTALLER_LOCAL" --check
 info "Read-only MTProxyL bootstrap preflight complete; no installer or service was started."
 exit 0
fi
bootstrap_port="${MTPROXYL_BOOTSTRAP_PORT:-}"
if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
 warn "Set MTPROXYL_INSTALLER_LOCAL to enable this optional hand-off."; exit 10
fi
[[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
[[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "Installer must be a regular, non-symlink file."
bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "MTProxyL installer failed Bash syntax validation."

assert_bootstrap_ports_safe
cat <<EOF
MTProxyL bootstrap hand-off. Pin and review the local installer before execution.
Use temporary MTProto PROXY_PORT=$bootstrap_port; WEB stays disabled during this phase because the pinned MTProxyL 1.8.21 WEB path requires public TCP/443.
MTProxyL installs the Telemt engine and embedded HAProxy/Selfmask holder. Server Deployment then enables MTProxyL's native custom-config mode and adds only the temporary SNI listener on TCP/24444.
The existing Xray public :443 is not moved or modified.
EOF

if confirm "Run reviewed local MTProxyL installer?"; then
 if ! ( : > /dev/tty ) 2>/dev/null; then die "The local MTProxyL installer requires a controlling TTY; refusing to persist potentially sensitive installer output in logs."; fi
 info "MTProxyL installer output is sent directly to the terminal and is not written to the run log."
 if bash "$MTPROXYL_INSTALLER_LOCAL" > /dev/tty 2>&1; then
  info "MTProxyL installer completed; interactive output was not persisted."
 else
  status=$?
  err "MTProxyL installer failed with exit code $status; review terminal output (not stored in the run log)."
  if (( status == 10 )); then exit 11; fi
  exit "$status"
 fi
else
 exit 10
fi
