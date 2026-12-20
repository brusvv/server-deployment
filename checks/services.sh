#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"

strict=0
case "${1:-}" in
  "") ;;
  --strict) strict=1 ;;
  *) die "$(sd_msg "Unknown services check option: ${1}" "Неизвестный параметр проверки сервисов: ${1}")" ;;
esac

if (( strict )); then
  required=()
  if [[ -n "${SD_REQUIRED_SERVICES:-}" ]]; then
    [[ "$SD_REQUIRED_SERVICES" != *  (( ${#required[@]} > 0 )) || die "$(sd_msg "Strict service acceptance requires an explicit SD_REQUIRED_SERVICES list; no service set is inferred." "Для строгой проверки требуется явный список SD_REQUIRED_SERVICES; набор сервисов автоматически не определяется.")"

  failed=0
  for service in "${required[@]}"; do
    [[ "$service" =~ ^[A-Za-z0-9][A-Za-z0-9_.@:-]*$ ]] || {
      err "$(sd_msg "Invalid required service/container name: $service" "Недопустимое имя обязательного сервиса/контейнера: $service")"
      failed=1
      continue
    }

    if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$service"; then
      info "$(sd_msg "$service active (systemd)" "$service активен (systemd)")"
      continue
    fi

    container_state=""
    if command -v docker >/dev/null 2>&1; then
      container_state="$(docker inspect --format '{{.State.Running}}' "$service" 2>/dev/null || true)"
    fi
    if [[ "$container_state" == "true" ]]; then
      info "$(sd_msg "$service running (Docker)" "$service запущен (Docker)")"
    else
      err "$(sd_msg "Required service/container $service is not active or running." "Обязательный сервис/контейнер $service не активен и не запущен.")"
      failed=1
    fi
  done

  (( failed == 0 )) || exit 1
  info "$(sd_msg "All explicitly required services/containers are active." "Все явно перечисленные обязательные сервисы/контейнеры активны.")"
  exit 0
fi

# Diagnostic mode is deliberately non-authoritative. Warnings do not prove
# runtime acceptance; a strict check needs an explicit required-service list.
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
\\n'* && "$SD_REQUIRED_SERVICES" != *  (( ${#required[@]} > 0 )) || die "$(sd_msg "Strict service acceptance requires an explicit SD_REQUIRED_SERVICES list; no service set is inferred." "Для строгой проверки требуется явный список SD_REQUIRED_SERVICES; набор сервисов автоматически не определяется.")"

  failed=0
  for service in "${required[@]}"; do
    [[ "$service" =~ ^[A-Za-z0-9][A-Za-z0-9_.@:-]*$ ]] || {
      err "$(sd_msg "Invalid required service/container name: $service" "Недопустимое имя обязательного сервиса/контейнера: $service")"
      failed=1
      continue
    }

    if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$service"; then
      info "$(sd_msg "$service active (systemd)" "$service активен (systemd)")"
      continue
    fi

    container_state=""
    if command -v docker >/dev/null 2>&1; then
      container_state="$(docker inspect --format '{{.State.Running}}' "$service" 2>/dev/null || true)"
    fi
    if [[ "$container_state" == "true" ]]; then
      info "$(sd_msg "$service running (Docker)" "$service запущен (Docker)")"
    else
      err "$(sd_msg "Required service/container $service is not active or running." "Обязательный сервис/контейнер $service не активен и не запущен.")"
      failed=1
    fi
  done

  (( failed == 0 )) || exit 1
  info "$(sd_msg "All explicitly required services/containers are active." "Все явно перечисленные обязательные сервисы/контейнеры активны.")"
  exit 0
fi

# Diagnostic mode is deliberately non-authoritative. Warnings do not prove
# runtime acceptance; a strict check needs an explicit required-service list.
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
\\r'* ]] || die "$(sd_msg "SD_REQUIRED_SERVICES must be one whitespace-separated line; newline characters are rejected." "SD_REQUIRED_SERVICES должен быть одной строкой со списком через пробел; символы перевода строки запрещены.")"
    read -r -a required <<< "$SD_REQUIRED_SERVICES"
  fi
  (( ${#required[@]} > 0 )) || die "$(sd_msg "Strict service acceptance requires an explicit SD_REQUIRED_SERVICES list; no service set is inferred." "Для строгой проверки требуется явный список SD_REQUIRED_SERVICES; набор сервисов автоматически не определяется.")"

  failed=0
  for service in "${required[@]}"; do
    [[ "$service" =~ ^[A-Za-z0-9][A-Za-z0-9_.@:-]*$ ]] || {
      err "$(sd_msg "Invalid required service/container name: $service" "Недопустимое имя обязательного сервиса/контейнера: $service")"
      failed=1
      continue
    }

    if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$service"; then
      info "$(sd_msg "$service active (systemd)" "$service активен (systemd)")"
      continue
    fi

    container_state=""
    if command -v docker >/dev/null 2>&1; then
      container_state="$(docker inspect --format '{{.State.Running}}' "$service" 2>/dev/null || true)"
    fi
    if [[ "$container_state" == "true" ]]; then
      info "$(sd_msg "$service running (Docker)" "$service запущен (Docker)")"
    else
      err "$(sd_msg "Required service/container $service is not active or running." "Обязательный сервис/контейнер $service не активен и не запущен.")"
      failed=1
    fi
  done

  (( failed == 0 )) || exit 1
  info "$(sd_msg "All explicitly required services/containers are active." "Все явно перечисленные обязательные сервисы/контейнеры активны.")"
  exit 0
fi

# Diagnostic mode is deliberately non-authoritative. Warnings do not prove
# runtime acceptance; a strict check needs an explicit required-service list.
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
