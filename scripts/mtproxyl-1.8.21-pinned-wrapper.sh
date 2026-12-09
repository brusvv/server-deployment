#!/usr/bin/env bash
# Pinned MTProxyL 1.8.21 bootstrap for Remnawave -> MTProxyL HAProxy.
# This is intentionally a one-shot installer wrapper. It does not alter UFW.
set -Eeuo pipefail

readonly UPSTREAM_COMMIT="10b789b29a079be295a3bf850660832716a8bb83"
readonly UPSTREAM_BLOB_SHA="c91373ffcebefdc5938233bd2fe7e0fb6ce926f1"
readonly UPSTREAM_VERSION="1.8.21"

die() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

info() {
  printf 'INFO: %s\n' "$*"
}

warn() {
  printf 'WARNING: %s\n' "$*" >&2
}

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
SD_ROOT="${SD_ROOT:-$(cd -- "$SCRIPT_DIR/.." && pwd -P)}"
DOMAINS_FILE="${SD_DOMAINS_FILE:-$SD_ROOT/config/domains.env}"
PORTS_FILE="$SD_ROOT/config/ports.env"
SERVICES_FILE="$SD_ROOT/config/services.env"
UPSTREAM_INSTALLER="$SD_ROOT/vendor/mtproxyl/$UPSTREAM_VERSION/install.sh"

MODE="${1:-install}"
case "$MODE" in
  install) ;;
  --check) ;;
  *) die "Usage: $0 [--check]" ;;
esac
shift || true
[[ $# -eq 0 ]] || die "Unexpected extra arguments"

[[ "$(id -u)" -eq 0 ]] || die "Run this wrapper as root."
[[ -f "$PORTS_FILE" && ! -L "$PORTS_FILE" ]] || die "Missing regular config file: $PORTS_FILE"
[[ -f "$SERVICES_FILE" && ! -L "$SERVICES_FILE" ]] || die "Missing regular config file: $SERVICES_FILE"
[[ -f "$DOMAINS_FILE" && ! -L "$DOMAINS_FILE" ]] || die "Missing regular config file: $DOMAINS_FILE"
[[ -f "$UPSTREAM_INSTALLER" && ! -L "$UPSTREAM_INSTALLER" ]] || die "Pinned MTProxyL installer is missing or is a symlink: $UPSTREAM_INSTALLER"

command -v ss >/dev/null 2>&1 || die "ss (iproute2) is required."
command -v git >/dev/null 2>&1 || die "git is required to verify the vendored upstream file."
command -v getent >/dev/null 2>&1 || die "getent is required for DNS preflight."

# These are trusted local project configuration files, also sourced by Server Deployment.
set -a
# shellcheck disable=SC1090
source "$PORTS_FILE"
# shellcheck disable=SC1090
source "$SERVICES_FILE"
# shellcheck disable=SC1090
source "$DOMAINS_FILE"
set +a

# Normalize hostnames because DNS names are case-insensitive.
SELFMASK_DOMAIN="${SELFMASK_DOMAIN:-}"; SELFMASK_DOMAIN="${SELFMASK_DOMAIN,,}"
WEB_DOMAIN="${WEB_DOMAIN:-}"; WEB_DOMAIN="${WEB_DOMAIN,,}"
PANEL_DOMAIN="${PANEL_DOMAIN:-}"; PANEL_DOMAIN="${PANEL_DOMAIN,,}"
SUBSCRIPTION_DOMAIN="${SUBSCRIPTION_DOMAIN:-}"; SUBSCRIPTION_DOMAIN="${SUBSCRIPTION_DOMAIN,,}"
SELFSTEAL_DOMAIN="${SELFSTEAL_DOMAIN:-}"; SELFSTEAL_DOMAIN="${SELFSTEAL_DOMAIN,,}"
REMNAWAVE_SNI_DOMAINS="${REMNAWAVE_SNI_DOMAINS:-}"; REMNAWAVE_SNI_DOMAINS="${REMNAWAVE_SNI_DOMAINS,,}"

domain_valid() {
  local value="$1"
  [[ ${#value} -le 253 ]] || return 1
  [[ "$value" == "${value,,}" ]] || return 1
  [[ "$value" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]
}

require_domain() {
  local key="$1" value="$2"
  [[ -n "$value" ]] || die "$key is empty in config/domains.env."
  domain_valid "$value" || die "$key is not a valid lowercase ASCII/IDNA hostname in config/domains.env."
}

same_domain() {
  [[ "${1,,}" == "${2,,}" ]]
}

require_domain "SELFMASK_DOMAIN" "${SELFMASK_DOMAIN:-}"
require_domain "WEB_DOMAIN" "${WEB_DOMAIN:-}"

for key in PANEL_DOMAIN SUBSCRIPTION_DOMAIN SELFSTEAL_DOMAIN; do
  value="${!key:-}"
  [[ -z "$value" ]] || require_domain "$key" "$value"
done

declare -a remnawave_names=()
for value in "${PANEL_DOMAIN:-}" "${SUBSCRIPTION_DOMAIN:-}" "${SELFSTEAL_DOMAIN:-}"; do
  [[ -n "$value" ]] && remnawave_names+=("$value")
done
read -r -a extra_sni <<< "${REMNAWAVE_SNI_DOMAINS//,/ }"
for value in "${extra_sni[@]:-}"; do
  [[ -n "$value" ]] || continue
  require_domain "REMNAWAVE_SNI_DOMAINS entry" "$value"
  remnawave_names+=("$value")
done

same_domain "$SELFMASK_DOMAIN" "$WEB_DOMAIN" && die "SELFMASK_DOMAIN and WEB_DOMAIN must be different."
for value in "${remnawave_names[@]:-}"; do
  if same_domain "$SELFMASK_DOMAIN" "$value"; then
    die "SELFMASK_DOMAIN must not overlap with Remnawave SNI domains."
  fi
  if same_domain "$WEB_DOMAIN" "$value"; then
    die "WEB_DOMAIN must not overlap with Remnawave SNI domains."
  fi
done

bootstrap_port="${MTPROXYL_BOOTSTRAP_PORT:-24443}"
http_port="${PUBLIC_HTTP_PORT:-80}"
xray_host="${XRAY_LOOPBACK_HOST:-127.0.0.1}"
xray_port="${XRAY_LOOPBACK_PORT:-1443}"
[[ "$bootstrap_port" =~ ^[0-9]{1,5}$ ]] || die "MTPROXYL_BOOTSTRAP_PORT must be numeric."
(( 10#$bootstrap_port >= 1024 && 10#$bootstrap_port <= 65535 )) || die "MTPROXYL_BOOTSTRAP_PORT must be between 1024 and 65535."
[[ "$bootstrap_port" != "80" && "$bootstrap_port" != "443" ]] || die "Bootstrap port must not be 80 or 443."
[[ "$http_port" == "80" ]] || die "This reviewed MTProxyL bootstrap expects PUBLIC_HTTP_PORT=80."
[[ "$xray_host" == "127.0.0.1" && "$xray_port" == "1443" ]] || die "This reviewed bootstrap expects Xray at 127.0.0.1:1443."

listener_80="$(ss -H -lntp "( sport = :$http_port )" 2>/dev/null)" || die "Could not inspect TCP/$http_port."
[[ -z "$listener_80" ]] || die "TCP/$http_port is occupied. Refusing installer hand-off."
listener_bootstrap="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" || die "Could not inspect TCP/$bootstrap_port."
[[ -z "$listener_bootstrap" ]] || die "TCP/$bootstrap_port is occupied. Refusing installer hand-off."

listener_443="$(ss -H -lntp '( sport = :443 )' 2>/dev/null)" || die "Could not inspect TCP/443."
[[ -n "$listener_443" && "$listener_443" == *rw-core* ]] || die "Expected current rw-core listener on public TCP/443; refusing to continue."
listener_xray="$(ss -H -lntp "( sport = :$xray_port )" 2>/dev/null)" || die "Could not inspect Xray loopback port."
[[ -n "$listener_xray" && "$listener_xray" == *127.0.0.1:$xray_port* && "$listener_xray" == *rw-core* ]] || die "Expected rw-core listener on 127.0.0.1:$xray_port; refusing to continue."

if [[ -e /opt/mtproxyl/mtproxyl.sh || -e /opt/mtproxyl/settings.conf || -e /opt/mtproxyl-haproxy/sbin/haproxy ]]; then
  die "An MTProxyL installation already exists. This bootstrap wrapper is for a clean first install only."
fi

actual_blob="$(git -C "$SD_ROOT" hash-object "$UPSTREAM_INSTALLER")" || die "Could not hash the vendored installer."
[[ "$actual_blob" == "$UPSTREAM_BLOB_SHA" ]] || die "Vendored MTProxyL installer hash mismatch; restore the pinned file from Git."
bash -n "$UPSTREAM_INSTALLER" || die "Pinned upstream installer failed bash -n."

getent ahostsv4 "$SELFMASK_DOMAIN" >/dev/null 2>&1 || die "SELFMASK_DOMAIN has no resolvable IPv4 A record from this VPS."
getent ahostsv4 "$WEB_DOMAIN" >/dev/null 2>&1 || die "WEB_DOMAIN has no resolvable IPv4 A record from this VPS."

info "MTProxyL upstream version: $UPSTREAM_VERSION"
info "Pinned upstream commit: $UPSTREAM_COMMIT"
info "Bootstrap TCP port: $bootstrap_port"
info "Xray listeners: public :443 and loopback 127.0.0.1:$xray_port"
info "WEB and Selfmask domain checks passed; actual names are intentionally not printed."

if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
  warn "UFW is active. Pinned Selfmask Let's Encrypt path adds ALLOW rules for TCP/80 and TCP/443."
  warn "This wrapper does not change UFW. TCP/$bootstrap_port will remain blocked until a separate operator-approved rule is added."
fi

if [[ "$MODE" == "--check" ]]; then
  info "Preflight only: no MTProxyL installer, firewall rule or service was changed."
  exit 0
fi

[[ -t 0 && -t 1 ]] || die "Interactive controlling TTY required. Run through the Server Deployment MTProxyL stage."
export MTPROXYL_BRANCH="$UPSTREAM_COMMIT"

info "Starting pinned MTProxyL install arguments (Manager / binary Telemt / combined / shared / embedded HAProxy)."
exec bash "$UPSTREAM_INSTALLER" -- \
  --mode manager \
  --engine binary \
  --proxy-mode combined \
  --port "$bootstrap_port" \
  --web yes \
  --web-layout shared \
  --front haproxy \
  --selfmask "$SELFMASK_DOMAIN" \
  --selfmask-cert letsencrypt \
  --web-domain "$WEB_DOMAIN" \
  --zapret2 no \
  --syn-limiter off \
  --meko no
