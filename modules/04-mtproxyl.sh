#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

assert_public_ports_free() {
 local port output
 command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required to verify public port ownership before MTProxyL installer hand-off."
 for port in "${PUBLIC_HTTP_PORT:-80}" "${PUBLIC_HTTPS_PORT:-443}"; do
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "Invalid configured public TCP port: $port"
  (( port >= 1 && port <= 65535 )) || die "Configured public TCP port is out of range: $port"
  output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
   die "Could not inspect TCP port $port; refusing MTProxyL installer hand-off."
  [[ -z "$output" ]] ||
   die "Public TCP port $port is already occupied. MTProxyL may activate its frontend during Selfmask/WEB setup; stop here and use the coordinated cutover plan. Existing listeners are never stopped by this stage."
 done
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
if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 if ! run_layout_check; then
  warn "MTProxyL integration is not ready; this was a read-only inspection."
 fi
 info "Read-only MTProxyL check complete; no installer or service was started."
 exit 0
fi
bootstrap_port="${MTPROXYL_BOOTSTRAP_PORT:-}"
[[ "$bootstrap_port" =~ ^[0-9]{1,5}$ ]] ||
 die "Set MTPROXYL_BOOTSTRAP_PORT to an unused temporary TCP port (for example 24443) before running the MTProxyL installer."
(( 10#$bootstrap_port >= 1024 && 10#$bootstrap_port <= 65535 )) ||
 die "MTPROXYL_BOOTSTRAP_PORT must be between 1024 and 65535."
[[ "$bootstrap_port" != "443" && "$bootstrap_port" != "80" ]] ||
 die "The MTProxyL bootstrap port must not be public HTTP/HTTPS port 80 or 443."

command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required to verify the MTProxyL bootstrap port."
bootstrap_listeners="$(ss -H -lnt "( sport = :$bootstrap_port )" 2>/dev/null || true)"
[[ -z "$bootstrap_listeners" ]] || {
 die "MTProxyL bootstrap port $bootstrap_port is already occupied. Choose another port; refusing to start the third-party installer."
}

public_443_listeners="$(ss -H -lntp "( sport = :443 )" 2>/dev/null || true)"
if [[ -n "$public_443_listeners" ]]; then
 warn "Public TCP/443 is currently occupied. Keep that service running and choose $bootstrap_port in the MTProxyL 'Порт прокси' prompt."
 while IFS= read -r listener; do [[ -n "$listener" ]] && warn "  $listener"; done <<< "$public_443_listeners"
fi

cat <<EOF
MTProxyL hand-off. Pin and review its installer before execution.
Use temporary public PROXY_PORT=$bootstrap_port during initial setup; do not choose 443 while another service owns it.
MTProxyL's WEB + Selfmask setup activates its managed HAProxy frontend; Server Deployment will move that listener to 443 only through the explicit cutover gate.
EOF
if [[ -n "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
 [[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
 [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "Installer must be a regular, non-symlink file."
 bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "MTProxyL installer failed Bash syntax validation."
 assert_public_ports_free
 if confirm "Run reviewed local MTProxyL installer?"; then
  if ! ( : > /dev/tty ) 2>/dev/null; then die "The local MTProxyL installer requires a controlling TTY; refusing to persist potentially sensitive installer output in logs."; fi
  info "MTProxyL installer output is sent directly to the terminal and is not written to the run log."
  if bash "$MTPROXYL_INSTALLER_LOCAL" > /dev/tty 2>&1; then
   info "MTProxyL installer completed; interactive output was not persisted."
  else
   status=$?
   err "MTProxyL installer failed with exit code $status; review terminal output (not stored in the run log)."
   # Exit 10 is reserved by the parent installer for an intentional optional-stage skip.
   # Do not let an external installer failure masquerade as a user-declined setup.
   if (( status == 10 )); then exit 11; fi
   exit "$status"
  fi
 else
  exit 10
 fi
else
 warn "Set MTPROXYL_INSTALLER_LOCAL to enable this optional hand-off."; exit 10
fi
