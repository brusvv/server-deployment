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
printf '\n%s\n' "$(_sd_msg "Detected paths (not authorized for removal):" "Обнаруженные пути (удаление не разрешено):")"
if (("${#paths[@]}" == 0)); then printf '  %s\n' "$(_sd_msg "none" "нет")"; else printf '  %s\n' "${paths[@]}"; fi
# Discovery is not ownership. Until the ownership ledger is implemented and
# resource creation/adoption paths record verifiable identities, this legacy
# remover cannot prove that discovered resources belong to this installation.
# Fail closed before confirmation or side effects.
die "$(_sd_msg "Component removal is temporarily disabled: resource ownership cannot yet be proven. Unknown services, Compose projects and paths are preserved." "Удаление компонентов временно отключено: владение ресурсами пока нельзя подтвердить. Неизвестные службы, Compose-проекты и каталоги будут сохранены.")"
