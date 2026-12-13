#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
export SD_ROOT="$ROOT_DIR"
source "$ROOT_DIR/lib/common.sh"
source "$ROOT_DIR/lib/config.sh"
load_config
: "${MTProxyL_DIR:=/opt/mtproxyl}"
: "${MTPROXYL_HAPROXY_DIR:=/opt/mtproxyl-haproxy}"
: "${WARP_STATE_DIR:="${STATE_DIR:-/var/lib/server-deployment}/warp-masque"}"
require_root

_sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}

[[ -r /dev/tty && -w /dev/tty ]] || die "$(_sd_msg "Component removal requires an interactive terminal." "Удаление компонентов требует интерактивного терминала.")"
command -v systemctl >/dev/null 2>&1 || die "$(_sd_msg "systemd is required for managed component removal." "Для управляемого удаления компонентов требуется systemd.")"

declare -a compose_files=() services=() paths=()
declare -A service_seen=()
add_path() {
  local path="$1"
  [[ -n "$path" && "$path" == /* && "$path" != "/" ]] || return 0
  case "/$path/" in */../*) die "$(_sd_msg "Unsafe configured removal path: $path" "Небезопасный путь удаления в конфигурации: $path")";; esac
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
add_path "$MTPROXYL_HAPROXY_DIR"
add_path "$WARP_STATE_DIR"
add_path "$STATE_DIR"

printf '\n%s\n' "$(_sd_msg "SERVER DEPLOYMENT — COMPONENT REMOVAL" "SERVER DEPLOYMENT — УДАЛЕНИЕ КОМПОНЕНТОВ")"
printf '\n%s\n' "$(_sd_msg "Detected Compose files:" "Обнаруженные Compose-файлы:")"
if (("${#compose_files[@]}" == 0)); then printf '  %s\n' "$(_sd_msg "none" "нет")"; else printf '  %s\n' "${compose_files[@]}"; fi
printf '\n%s\n' "$(_sd_msg "Detected managed services:" "Обнаруженные управляемые службы:")"
if (("${#services[@]}" == 0)); then printf '  %s\n' "$(_sd_msg "none" "нет")"; else printf '  %s\n' "${services[@]}"; fi
printf '\n%s\n' "$(_sd_msg "Detected paths queued for removal:" "Пути, подготовленные к удалению:")"
if (("${#paths[@]}" == 0)); then printf '  %s\n' "$(_sd_msg "none" "нет")"; else printf '  %s\n' "${paths[@]}"; fi
# Discovery is not ownership. Until the ownership ledger is implemented and
# resource creation/adoption paths record verifiable identities, this legacy
# remover cannot prove that discovered resources belong to this installation.
# Fail closed before confirmation or side effects.
die "$(_sd_msg "Component removal is temporarily disabled: resource ownership cannot yet be proven. Unknown services, Compose projects and paths are preserved." "Удаление компонентов временно отключено: владение ресурсами пока нельзя подтвердить. Неизвестные службы, Compose-проекты и каталоги будут сохранены.")"

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
cat <<'NOTICE'

ВНИМАНИЕ: это необратимое действие. Будут остановлены и удалены контейнеры
этого Compose-проекта и его сети. Именованные/анонимные тома и образы
сохраняются. Контейнеры-сироты не удаляются. Также будут удалены каталоги
MTProxyL/HAProxy и состояние
Server Deployment (включая ключи регистрации WARP и общий API-токен Remnawave).
Резервная копия файлов проекта НЕ содержит Docker volumes и базу данных.

Эта процедура не очищает firewall хоста, не удаляет сертификаты, общие с
другими сайтами, не удаляет Docker и не удаляет произвольные системные пакеты.
Маршруты WARP в Config Profile Remnawave нужно отключить отдельно до удаления Panel.
NOTICE
  printf "Каскадные маршруты VPS A и записи WARP в Config Profile удалённого сервера не изменяются. Отключи их отдельно до удаления локальной Panel.\n"
  confirm "Проверь список ресурсов. Продолжить удаление?" || { info "$(_sd_msg "Removal cancelled." "Удаление отменено.")"; exit 0; }
  read -e -r -p "$(_ui_prompt_text "Введи точное слово REMOVE, чтобы безвозвратно удалить перечисленные данные: ")" answer </dev/tty
else
cat <<'NOTICE'

WARNING: This is destructive. Containers and networks for this Compose project
are removed. Named/anonymous volumes and images are preserved. Orphan
containers are not removed.
Configured MTProxyL/HAProxy directories and Server Deployment state (including
WARP registration keys and the shared Remnawave API token) are also removed.
A project file backup does NOT contain Docker volumes/database.

This routine does not flush the host firewall, remove certificates shared with
other sites, uninstall Docker, or delete arbitrary system packages. WARP routes
in a Remnawave Config Profile must be disabled separately before Panel removal.
NOTICE
  printf "Remote VPS A cascade routes and WARP Config Profile entries are not modified by this local removal. Disable them separately before deleting the local Panel.\n"
  confirm "$(_sd_msg "Review the detected resources and continue?" "Проверь список ресурсов. Продолжить удаление?")" || { info "$(_sd_msg "Removal cancelled." "Удаление отменено.")"; exit 0; }
  read -e -r -p "$(_ui_prompt_text "Type the exact word REMOVE to permanently destroy the listed application data: ")" answer </dev/tty
fi
[[ "$answer" == REMOVE ]] || { info "$(_sd_msg "Removal cancelled; confirmation phrase did not match." "Удаление отменено: подтверждающая фраза не совпала.")"; exit 0; }

# Stop and verify every managed service before touching Compose resources or files.
# Any command error or indeterminate state is a hard stop.
for unit in "${services[@]}"; do
  if ! systemctl disable --now "$unit"; then
    die "$(_sd_msg "Could not stop/disable $unit; no files or Docker resources were removed." "Не удалось остановить/отключить $unit; файлы и Docker-ресурсы не удалялись.")"
  fi
  active_status=0
  systemctl is-active --quiet "$unit" || active_status=$?
  case "$active_status" in
    1) ;;
    0) die "$(_sd_msg "Service $unit is still active; refusing removal." "Служба $unit всё ещё активна; удаление отменено.")" ;;
    *) die "$(_sd_msg "Could not verify service state for $unit; refusing removal." "Не удалось проверить состояние службы $unit; удаление отменено.")" ;;
  esac
done

# Compose down deliberately preserves all volumes and images. Do not remove
# orphans: they may have been created by another deployment using this project.
for compose in "${compose_files[@]}"; do
  dir="$(dirname -- "$compose")"
  if docker compose version >/dev/null 2>&1; then
    (cd "$dir" && docker compose down)
  elif docker-compose version >/dev/null 2>&1; then
    (cd "$dir" && docker-compose down)
  else
    die "$(_sd_msg "Compose file found but Docker Compose is unavailable; refusing to remove files while containers may still run." "Найден Compose-файл, но Docker Compose недоступен. Отказ от удаления файлов, пока контейнеры могут работать.")"
  fi
done

for unit in "${services[@]}"; do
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
    "$REMNAWAVE_DIR"|"${MTProxyL_DIR}"|"${MTPROXYL_HAPROXY_DIR}"|"${WARP_STATE_DIR}"|"$STATE_DIR")
      rm -rf --one-file-system -- "$p"
      info "$(_sd_msg "Removed $p" "Удалено: $p")"
      ;;
    *)
      warn "$(_sd_msg "Skipped path outside the explicit removal allowlist: $p" "Пропущен путь вне разрешённого списка удаления: $p")"
      ;;
  esac
done

info "$(_sd_msg "Known component removal finished. Review firewall rules and certificates manually; shared host resources were intentionally left untouched." "Удаление известных компонентов завершено. Проверь firewall и сертификаты вручную; общие ресурсы хоста намеренно не затрагивались.")"
