#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"

for service in "${XRAY_SERVICE_HINT:-}" "${HAPROXY_SERVICE:-}"; do
 [[ -n "$service" ]] || continue

 if systemctl list-unit-files "$service" --no-legend 2>/dev/null | grep -q "$service"; then
  if systemctl is-active --quiet "$service"; then
   info "$(sd_msg "$service active" "$service активен")"
  else
   warn "$(sd_msg "$service installed but inactive" "$service установлен, но не активен")"
  fi
  continue
 fi

 # RemnaNode is deployed as a Docker container by the supported eGamesAPI
 # Panel + Node flow; it is not necessarily a systemd unit.
 if command -v docker >/dev/null 2>&1 &&
    docker inspect --format '{{.State.Running}}' "$service" >/dev/null 2>&1; then
  container_state="$(docker inspect --format '{{.State.Running}}' "$service" 2>/dev/null || true)"
  if [[ "$container_state" == "true" ]]; then
   info "$(sd_msg "Docker container $service is running" "Docker-контейнер $service запущен")"
  else
   warn "$(sd_msg "Docker container $service is not running" "Docker-контейнер $service не запущен")"
  fi
  continue
 fi

 warn "$(sd_msg "$service not found as a systemd unit or Docker container" "$service не найден как systemd-служба или Docker-контейнер")"
done
