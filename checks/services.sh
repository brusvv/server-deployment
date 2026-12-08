#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"

for service in "${XRAY_SERVICE_HINT:-}" "${HAPROXY_SERVICE:-}"; do
 [[ -n "$service" ]] || continue

 if systemctl list-unit-files "$service" --no-legend 2>/dev/null | grep -q "$service"; then
  if systemctl is-active --quiet "$service"; then
   info "$service active"
  else
   warn "$service installed but inactive"
  fi
  continue
 fi

 # RemnaNode is deployed as a Docker container by the supported eGamesAPI
 # Panel + Node flow; it is not necessarily a systemd unit.
 if command -v docker >/dev/null 2>&1 &&
    docker inspect --format '{{.State.Running}}' "$service" >/dev/null 2>&1; then
  container_state="$(docker inspect --format '{{.State.Running}}' "$service" 2>/dev/null || true)"
  if [[ "$container_state" == "true" ]]; then
   info "Docker container $service is running"
  else
   warn "Docker container $service is not running"
  fi
  continue
 fi

 warn "$service not found as a systemd unit or Docker container"
done
