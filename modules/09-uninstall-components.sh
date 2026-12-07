#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
export SD_ROOT="$ROOT_DIR"
source "$ROOT_DIR/lib/common.sh"
source "$ROOT_DIR/lib/config.sh"
load_config
: "${MTProxyL_DIR:=/opt/mtproxyl}"
require_root

[[ -r /dev/tty && -w /dev/tty ]] || die "Component removal requires an interactive terminal."
command -v systemctl >/dev/null 2>&1 || die "systemd is required for managed component removal."

declare -a compose_files=() services=() paths=()
declare -A service_seen=()
add_path() {
  local path="$1"
  [[ -n "$path" && "$path" == /* && "$path" != "/" ]] || return 0
  case "/$path/" in */../*) die "Unsafe configured removal path: $path";; esac
  if [[ -e "$path" || -L "$path" ]]; then
    paths+=("$path")
  fi
  return 0
}
add_service() {
  local unit="$1"
  [[ -n "$unit" && -z "${service_seen[$unit]:-}" ]] || return 0
  service_seen["$unit"]=1
  services+=("$unit")
}

for p in "$REMNAWAVE_DIR/docker-compose.yml" "$REMNAWAVE_DIR/compose.yml" "$REMNAWAVE_DIR/compose.yaml"; do
  [[ -f "$p" && ! -L "$p" ]] && compose_files+=("$p")
done
while IFS= read -r unit; do
  [[ -n "$unit" ]] && add_service "$unit"
done < <(systemctl list-unit-files --type=service --no-legend 2>/dev/null | awk '{print $1}' | grep -E '^(mtproxyl|telemt)([-@][A-Za-z0-9_.@-]+)?[.]service$' || true)
if [[ -n "${HAPROXY_SERVICE:-}" ]] && systemctl list-unit-files --type=service --no-legend 2>/dev/null | awk '{print $1}' | grep -Fxq "$HAPROXY_SERVICE"; then
  add_service "$HAPROXY_SERVICE"
fi

add_path "$REMNAWAVE_DIR"
add_path "$MTProxyL_DIR"
add_path "/opt/mtproxyl-haproxy"
add_path "/var/lib/server-deployment/warp-masque"
add_path "$STATE_DIR"

printf '\nSERVER DEPLOYMENT — COMPONENT REMOVAL\n'
printf '\nDetected Compose files:\n'
if (("${#compose_files[@]}" == 0)); then printf '  none\n'; else printf '  %s\n' "${compose_files[@]}"; fi
printf '\nDetected managed services:\n'
if (("${#services[@]}" == 0)); then printf '  none\n'; else printf '  %s\n' "${services[@]}"; fi
printf '\nDetected paths queued for removal:\n'
if (("${#paths[@]}" == 0)); then printf '  none\n'; else printf '  %s\n' "${paths[@]}"; fi
cat <<'NOTICE'

WARNING: This is destructive. Remnawave containers, Compose networks and named
volumes are removed. Database contents stored in those volumes are destroyed.
Configured MTProxyL/HAProxy directories and Server Deployment state (including
WARP registration keys and the shared Remnawave API token) are also removed.
A project file backup does NOT contain Docker volumes/database.

This routine does not flush the host firewall, remove certificates shared with
other sites, uninstall Docker, or delete arbitrary system packages. WARP routes
in a Remnawave Config Profile must be disabled separately before Panel removal.
NOTICE
printf "Remote VPS A cascade routes and WARP Config Profile entries are not modified by this local removal. Disable them separately before deleting the local Panel.\n"
confirm "Review the detected resources and continue?" || { info "Removal cancelled."; exit 0; }
read -r -p "Type REMOVE to permanently destroy the listed application data: " answer </dev/tty
[[ "$answer" == REMOVE ]] || { info "Removal cancelled; confirmation phrase did not match."; exit 0; }

for compose in "${compose_files[@]}"; do
  dir="$(dirname -- "$compose")"
  if docker compose version >/dev/null 2>&1; then
    (cd "$dir" && docker compose down --volumes --remove-orphans)
  elif docker-compose version >/dev/null 2>&1; then
    (cd "$dir" && docker-compose down --volumes --remove-orphans)
  else
    die "Compose file found but Docker Compose is unavailable; refusing to remove files while containers may still run."
  fi
done

for unit in "${services[@]}"; do
  systemctl disable --now "$unit" || warn "Could not stop/disable $unit"
  unit_path="$(systemctl show -p FragmentPath --value "$unit" 2>/dev/null || true)"
  if [[ -n "$unit_path" && "$unit_path" == /etc/systemd/system/* && -e "$unit_path" ]]; then
    rm -f -- "$unit_path"
  fi
done
systemctl daemon-reload

declare -A seen_paths=()
for p in "${paths[@]}"; do
  [[ -n "${seen_paths[$p]:-}" ]] && continue
  seen_paths["$p"]=1
  case "$p" in
    "$REMNAWAVE_DIR"|"$MTProxyL_DIR"|/opt/mtproxyl-haproxy|/var/lib/server-deployment/warp-masque|"$STATE_DIR")
      rm -rf --one-file-system -- "$p"
      info "Removed $p"
      ;;
    *)
      warn "Skipped path outside the explicit removal allowlist: $p"
      ;;
  esac
done

info "Known component removal finished. Review firewall rules and certificates manually; shared host resources were intentionally left untouched."
