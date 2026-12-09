#!/usr/bin/env bash
set -Eeuo pipefail

# One profile-level option for the temporary Remnawave -> MTProxyL ingress.
# The final WEB + public :443 cutover is deliberately a later, separately
# gated operation. Individual lower-level stages remain available by CLI.
source "$SD_ROOT/lib/common.sh"
require_root

ROOT="$SD_ROOT"
MTPROXYL_DIR="${MTProxyL_DIR:-/opt/mtproxyl}"
MTPROXYL_CLI="$MTPROXYL_DIR/mtproxyl.sh"
MTPROXYL_SETTINGS="${MTPROXYL_SETTINGS:-$MTPROXYL_DIR/settings.conf}"
HAPROXY_CONFIG="${HAPROXY_CONFIG:-$MTPROXYL_DIR/haproxy-custom.cfg}"
HAPROXY_BIN="${HAPROXY_BIN:-/opt/mtproxyl-haproxy/sbin/haproxy}"
HAPROXY_SERVICE="${HAPROXY_SERVICE:-mtproxyl-haproxy.service}"
MANAGER="$ROOT/lib/haproxy_bootstrap_manager.py"

run_component() {
  local label="$1" module="$2"
  info "===== $label ====="
  bash "$ROOT/modules/$module"
}

is_mtproxyl_installed() {
  [[ -x "$MTPROXYL_CLI" && -f "$MTPROXYL_SETTINGS" && -x "$HAPROXY_BIN" && -f "$HAPROXY_CONFIG" ]]
}

mtproxyl_footprint_exists() {
  [[ -e "$MTPROXYL_CLI" || -e "$MTPROXYL_SETTINGS" || -e "$HAPROXY_BIN" || -e "$HAPROXY_CONFIG" ]]
}

custom_config_is_active() {
  local raw
  raw="$(bash "$MTPROXYL_CLI" selfmask nginx-config status 2>/dev/null)" || return 1
  python3 - "$raw" <<'PY'
import json, sys
lines = [line for line in sys.argv[1].splitlines() if line.strip()]
if not lines:
    raise SystemExit(1)
try:
    data = json.loads(lines[-1])
except (json.JSONDecodeError, TypeError):
    raise SystemExit(1)
raise SystemExit(0 if (
    data.get("enabled") is True
    and data.get("active") is True
    and data.get("front") == "haproxy"
) else 1)
PY
}

print_custom_config_status() {
  local raw
  raw="$(bash "$MTPROXYL_CLI" selfmask nginx-config status 2>/dev/null)" || {
    warn "Could not read MTProxyL custom-config status."
    return 1
  }
  printf '%s\n' "$raw"
}

enable_custom_config() {
  if custom_config_is_active; then
    info "MTProxyL custom HAProxy config is already enabled."
    return 0
  fi

  if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
    warn "MTProxyL custom HAProxy config is not active yet."
    print_custom_config_status || true
    return 10
  fi

  if ! ( : > /dev/tty ) 2>/dev/null; then
    warn "Enabling MTProxyL custom config requires a controlling terminal."
    return 1
  fi

  info "Enabling the supported MTProxyL custom-config mode."
  info "MTProxyL will keep using this file; Server Deployment will own only its marked SNI block."
  if ! bash "$MTPROXYL_CLI" selfmask nginx-config on </dev/tty >/dev/tty 2>&1; then
    warn "MTProxyL custom-config activation failed."
    return 1
  fi

  if custom_config_is_active; then
    info "MTProxyL custom HAProxy config is enabled and active."
    return 0
  fi

  warn "MTProxyL custom-config activation was cancelled or did not become active."
  print_custom_config_status || true
  return 10
}

bootstrap_status() {
  python3 "$MANAGER" \
    --services-env "$ROOT/config/services.env" \
    --config "$HAPROXY_CONFIG" \
    --service "$HAPROXY_SERVICE" \
    status --json
}

run_bootstrap_manager() {
  python3 "$MANAGER" \
    --services-env "$ROOT/config/services.env" \
    --config "$HAPROXY_CONFIG" \
    --service "$HAPROXY_SERVICE" \
    enable
}

# If the complete MTProxyL installation already exists, resume its bootstrap
# configuration instead of running the clean-install-only pinned wrapper again.
if is_mtproxyl_installed; then
  info "MTProxyL + HAProxy are already installed; resuming SNI bootstrap setup."
elif mtproxyl_footprint_exists; then
  warn "A partial MTProxyL installation was detected. The clean installer will not be re-run over existing files."
  warn "Inspect MTProxyL paths and services manually, then use the SNI ingress menu to resume once the installation is consistent."
  exit 11
else
  # The wrapper is deliberately a clean-install-only pinned installer.
  if [[ "${SD_MODE:-run}" != "check" && "${SD_DRY_RUN:-0}" != "1" ]]; then
    if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
      info "Proxy stack skipped: set MTPROXYL_INSTALLER_LOCAL to the reviewed pinned MTProxyL wrapper."
      exit 10
    fi
    if [[ "$MTPROXYL_INSTALLER_LOCAL" != /* || ! -f "$MTPROXYL_INSTALLER_LOCAL" || -L "$MTPROXYL_INSTALLER_LOCAL" ]]; then
      warn "MTProxyL installer must be an absolute path to a regular, non-symlink file."
      exit 11
    fi
    if ! bash -n "$MTPROXYL_INSTALLER_LOCAL"; then
      warn "MTProxyL installer failed Bash syntax validation."
      exit 11
    fi
  fi

  # Xray adapter preparation is shown only when this optional stack is selected.
  if run_component "Xray loopback inbound preparation" "03-network-adapter.sh"; then
    :
  else
    result=$?
    warn "Could not complete the Xray adapter preparation step (exit $result)."
    exit "$result"
  fi

  # The lifecycle manager sets both guard flags after its READY attestation.
  # A pre-existing one-sided manual edit is ambiguous and must be inspected.
  case "${XRAY_SEND_PROXY:-0}:${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}" in
    0:0|1:1) ;;
    *)
      warn "XRAY_SEND_PROXY and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED are inconsistent; inspect services.env before continuing."
      exit 11
      ;;
  esac

  if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
    # Module 04 delegates to the pinned wrapper's read-only --check mode.
    if run_component "MTProxyL bootstrap preflight" "04-mtproxyl.sh"; then
      info "MTProxyL bootstrap preflight only; no installer or service was started."
      exit 0
    else
      result=$?
      if [[ "$result" == "10" ]]; then
        info "Proxy stack skipped: no reviewed MTProxyL installer was supplied."
        exit 10
      fi
      warn "MTProxyL bootstrap preflight did not pass (exit $result)."
      exit 11
    fi
  fi

  if run_component "MTProxyL installation (WEB disabled during bootstrap)" "04-mtproxyl.sh"; then
    :
  else
    result=$?
    case "$result" in
      10)
        info "Proxy stack skipped; MTProxyL was not installed."
        exit 10
        ;;
      11)
        warn "MTProxyL hand-off did not complete; HAProxy bootstrap was not started."
        exit 11
        ;;
      *)
        warn "MTProxyL installation failed (exit $result); HAProxy bootstrap was not started."
        exit 11
        ;;
    esac
  fi
fi

if [[ ! -x "$MTPROXYL_CLI" || ! -f "$MTPROXYL_SETTINGS" || ! -x "$HAPROXY_BIN" || ! -f "$HAPROXY_CONFIG" ]]; then
  warn "MTProxyL installation is partial: expected CLI, settings, HAProxy binary or active config is missing."
  exit 11
fi

# MTProxyL 1.8.21 supports this lifecycle operation through its own CLI.
# Do not edit settings.conf or manufacture a custom HAProxy config ourselves.
if enable_custom_config; then
  :
else
  result=$?
  case "$result" in
    10)
      warn "MTProxyL is installed, but custom HAProxy config is not enabled. Proxy stack is PARTIAL."
      exit 11
      ;;
    *)
      warn "Could not activate MTProxyL custom HAProxy config (exit $result). Proxy stack is PARTIAL."
      exit 11
      ;;
  esac
fi

# The pinned MTProxyL installer normally starts its selected engine. Calling
# the native start command is idempotent and also repairs an installed-but-
# stopped Telemt service before the SNI preflight checks its backend listener.
if [[ "${SD_MODE:-run}" != "check" && "${SD_DRY_RUN:-0}" != "1" ]]; then
  info "Ensuring the MTProxyL-managed Telemt engine is running."
  if ! bash "$MTPROXYL_CLI" start; then
    warn "MTProxyL could not start its selected proxy engine; SNI bootstrap is not safe to apply."
    exit 11
  fi
fi

status_json="$(bootstrap_status)" || {
  warn "Could not inspect SNI bootstrap state."
  exit 11
}
state="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("state", "UNKNOWN"))' <<<"$status_json")"
case "$state" in
  ACTIVE)
    info "Remnawave SNI bootstrap is already ACTIVE; no additional reload is needed."
    exit 0
    ;;
  OFF)
    ;;
  *)
    printf '%s\n' "$status_json"
    warn "SNI bootstrap state is $state; automatic enable is blocked. Inspect it from Manage server → Network Services → Remnawave SNI ingress."
    exit 11
    ;;
esac

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  warn "MTProxyL is ready and its custom HAProxy config is active, but the SNI bootstrap is not enabled yet."
  warn "A normal interactive run will ask for READY, set the PROXY-protocol guard flags and apply the temporary listener."
  exit 0
fi

# This single manager owns the READY attestation, two guard flags, read-only
# HAProxy preflight, apply, post-check and rollback. No separate HAProxy button.
if run_bootstrap_manager; then
  info "MTProxyL + HAProxy bootstrap completed. Temporary public test entry: TCP/${HAPROXY_SNI_BOOTSTRAP_PORT:-24444}."
  info "WEB remains disabled and public Xray :443 remains untouched."
  info "The source-restricted firewall allowance and final public :443 cutover are separate acceptance steps."
  exit 0
else
  result=$?
  case "$result" in
    10|11)
      warn "MTProxyL is installed, but the SNI bootstrap is not fully active. Proxy stack is PARTIAL."
      warn "Use Manage server → Network Services → Remnawave SNI ingress to inspect or complete it."
      exit 11
      ;;
    *)
      warn "SNI bootstrap enable failed (exit $result). Review the manager diagnostics before retrying."
      exit 11
      ;;
  esac
fi
