#!/usr/bin/env bash
# Read-only post-install audit of the pinned eGamesAPI Panel + Node topology.
set -Eeuo pipefail

_audit_msg() { local en="$1" ru="$2"; if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi; }
die() { printf '%s: %s\n' "$(_audit_msg "ERROR" "ОШИБКА")" "$(_audit_msg "$1" "$2")" >&2; exit 1; }
info() { printf '%s: %s\n' "$(_audit_msg "INFO" "ИНФО")" "$(_audit_msg "$1" "$2")"; }

command -v docker >/dev/null 2>&1 || die "Docker CLI is unavailable." "Docker CLI недоступен."
running="$(docker ps --format '{{.Names}}')" || die "Cannot query running Docker containers." "Не удалось получить список запущенных контейнеров Docker."

required_containers=(
  remnawave-db
  remnawave-redis
  remnawave
  remnawave-nginx
  remnawave-subscription-page
  remnanode
)
for container in "${required_containers[@]}"; do
  grep -Fxq -- "$container" <<< "$running" || die "Required eGamesAPI container is not running: $container" "Обязательный контейнер eGamesAPI не запущен: $container"
  state="$(docker inspect --format '{{.State.Status}}' "$container")" || die "Cannot inspect container state: $container" "Не удалось проверить состояние контейнера: $container"
  [[ "$state" == "running" ]] || die "Container $container is not running (state: $state)." "Контейнер $container не запущен (состояние: $state)."

  image_ref="$(docker inspect --format '{{.Config.Image}}' "$container")" || die "Cannot inspect image reference: $container" "Не удалось получить ссылку на образ контейнера: $container"
  image_id="$(docker inspect --format '{{.Image}}' "$container")" || die "Cannot inspect image ID: $container" "Не удалось получить ID образа контейнера: $container"
  repo_digests="$(docker image inspect --format '{{join .RepoDigests ","}}' "$image_id" 2>/dev/null || true)"
  info "Container image: $container ref=$image_ref image_id=$image_id repo_digests=${repo_digests:-unavailable}" "Образ контейнера: $container ref=$image_ref image_id=$image_id repo_digests=${repo_digests:-недоступно}"
done

wait_for_healthy() {
  local container="$1" health
  for _ in {1..40}; do
    health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container")" ||
      die "Cannot inspect health status: $container" "Не удалось проверить health status контейнера: $container"
    case "$health" in
      healthy)
        info "Container health is healthy: $container" "Health status контейнера — healthy: $container"
        return 0
        ;;
      unhealthy)
        die "Container $container is not healthy (health: unhealthy)." "Контейнер $container не прошёл health check (health: unhealthy)."
        ;;
      starting)
        sleep 3
        ;;
      *)
        die "Container $container has no usable health check (health: $health)." "Для контейнера $container отсутствует пригодная health check (health: $health)."
        ;;
    esac
  done
  die "Container $container did not become healthy within 120 seconds (last status: $health)." "Контейнер $container не стал healthy за 120 секунд (последний статус: $health)."
}

for container in remnawave-db remnawave-redis remnawave; do
  wait_for_healthy "$container"
done

info "All expected eGamesAPI Panel + Node containers are running; database, cache and Panel health checks are healthy." "Все ожидаемые контейнеры eGamesAPI Panel + Node запущены; health check базы данных, кеша и Panel пройдены."
info "Image references, local image IDs and available repository digests are displayed in this audit output; no durable dependency lock/manifest is written yet." "Ссылки на образы, локальные image ID и доступные repository digest отображаются в этом отчёте; постоянный lock/manifest зависимостей пока не сохраняется."
