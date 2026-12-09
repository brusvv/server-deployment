#!/usr/bin/env bash
set -Eeuo pipefail

# One profile-level choice for the MTProxyL + HAProxy ingress stack.
# The existing individual stages remain available for explicit CLI use.
source "$SD_ROOT/lib/common.sh"
require_root

run_component() {
  local label="$1" module="$2"
  info "===== $label ====="
  bash "$SD_ROOT/modules/$module"
}

confirm_xray_ready() {
  local answer send_proxy="${XRAY_SEND_PROXY:-0}" accept_confirmed="${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}"
  case "$send_proxy:$accept_confirmed" in
    0:0|1:1) ;;
    *)
      warn "XRAY_SEND_PROXY and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED must match (both 0 or both 1)."
      return 2
      ;;
  esac
  if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
    return 0
  fi
  if ! ( : > /dev/tty ) 2>/dev/null; then
    warn "The combined proxy setup requires a controlling terminal for the Xray readiness confirmation."
    return 1
  fi
  {
    printf '\nBefore MTProxyL/HAProxy setup, verify in Remnawave:\n'
    printf '  • the dedicated inbound is enabled on 127.0.0.1:1443 and the local Node is Online;\n'
    printf '  • the inbound is enabled for the same Internal Squads as the existing Steal inbound;\n'
    printf '  • the effective acceptProxyProtocol setting matches XRAY_SEND_PROXY=%s.\n' "$send_proxy"
    if [[ "$send_proxy" == "1" ]]; then
      printf '  • acceptProxyProtocol=true is saved on this inbound only; XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=%s.\n' "$accept_confirmed"
    else
      printf '  • acceptProxyProtocol is false/absent; no PROXY header will be sent by HAProxy.\n'
    fi
    printf '  • the existing public Xray :443 and production Hosts remain unchanged.\n\n'
    read -r -p "Type READY after applying and verifying the Node profile: " answer
  } </dev/tty
  [[ "$answer" == "READY" ]]
}

# Check the reviewed local MTProxyL installer before asking the operator
# to prepare Xray. A missing optional installer should be reported as a skip,
# not discovered only after the READY attestation.
if [[ "${SD_MODE:-run}" != "check" && "${SD_DRY_RUN:-0}" != "1" ]]; then
  if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
    info "Proxy stack skipped: set MTPROXYL_INSTALLER_LOCAL to the reviewed local MTProxyL installer."
    exit 10
  fi
  [[ "$MTPROXYL_INSTALLER_LOCAL" == /* ]] || die "MTPROXYL_INSTALLER_LOCAL must be an absolute path."
  [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "MTProxyL installer must be a regular, non-symlink file."
  bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "MTProxyL installer failed Bash syntax validation."
fi

# The adapter stage is guidance-only; fold it into this single profile-level
# option so users who skip the proxy stack are not asked to prepare Xray for it.
if run_component "Xray network adapter preparation" "03-network-adapter.sh"; then
  :
else
  result=$?
  warn "Could not display the Xray adapter preparation step (exit $result)."
  exit "$result"
fi
if confirm_xray_ready; then
  :
else
  result=$?
  if [[ "$result" == "2" ]]; then
    warn "Proxy stack cannot proceed while the PROXY-protocol flags are inconsistent."
    exit 1
  fi
  info "Proxy stack skipped; Xray loopback readiness was not confirmed."
  exit 10
fi

# MTProxyL is the base layer. If the operator declines its installer hand-off,
# the whole optional stack is skipped and HAProxy is not started independently.
if run_component "MTProxyL installation" "04-mtproxyl.sh"; then
  :
else
  result=$?
  case "$result" in
    10)
      info "Proxy stack skipped; HAProxy integration was not started."
      exit 10
      ;;
    11)
      warn "MTProxyL hand-off did not complete. HAProxy integration was not started."
      exit 11
      ;;
    *)
      warn "MTProxyL installation failed (exit $result). HAProxy integration was not started."
      exit "$result"
      ;;
  esac
fi

# HAProxy is configured only after the MTProxyL installer has completed.
# A declined/cancelled HAProxy apply leaves MTProxyL installed but reports the
# combined feature as partial instead of falsely marking the stack as complete.
if run_component "HAProxy integration" "05-haproxy.sh"; then
  info "MTProxyL + HAProxy ingress setup completed."
  exit 0
else
  result=$?
  case "$result" in
    10|11)
      warn "MTProxyL is installed, but HAProxy integration is not active. The proxy stack is PARTIAL."
      warn "Complete it later with: sudo ./install.sh --run --stage haproxy"
      exit 11
      ;;
    *)
      warn "HAProxy integration failed after MTProxyL installation (exit $result). Review the HAProxy stage before continuing."
      exit "$result"
      ;;
  esac
fi
