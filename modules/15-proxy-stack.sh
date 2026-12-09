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
