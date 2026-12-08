#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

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
cat <<'EOF'
MTProxyL hand-off. Pin and review its installer before execution.
Configure internal loopback listeners first; do not bind public 80/443 until HAProxy is ready.
EOF
if [[ -n "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
 [[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
 [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "Installer must be a regular, non-symlink file."
 bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "MTProxyL installer failed Bash syntax validation."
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
