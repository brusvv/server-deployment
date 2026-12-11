#!/usr/bin/env bash
# Read-only inventory for the Remnawave A<->B cascade.
# This script deliberately avoids reading .env files, service environments,
# Docker inspect output, private keys, certificates, or process command lines.
set -Eeuo pipefail

ROLE="${1:-}"
case "$ROLE" in
  A|B) ;;
  *) if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then echo "Использование: sudo bash checks/cascade-audit.sh A|B" >&2
     else echo "Usage: sudo bash checks/cascade-audit.sh A|B" >&2; fi; exit 2 ;;
esac

_audit_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
section() { printf '\n===== %s =====\n' "$(_audit_msg "$1" "$2")"; }
have() { command -v "$1" >/dev/null 2>&1; }

section "Audit metadata" "Метаданные аудита"
printf '%s\n' "$(_audit_msg "Role label: VPS $ROLE" "Роль узла: VPS $ROLE")"
printf '%s\n' "$(_audit_msg "Timestamp: $(date -Is 2>/dev/null || date)" "Время: $(date -Is 2>/dev/null || date)")"
printf '%s\n' "$(_audit_msg "Hostname: $(hostname -f 2>/dev/null || hostname)" "Имя узла: $(hostname -f 2>/dev/null || hostname)")"
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  printf '%s\n' "$(_audit_msg "OS: ${PRETTY_NAME:-unknown} ${VERSION_ID:-} (${ID:-})" "ОС: ${PRETTY_NAME:-unknown} ${VERSION_ID:-} (${ID:-})")"
fi
printf '%s\n' "$(_audit_msg "Kernel: $(uname -r)" "Ядро: $(uname -r)")"
printf '%s\n' "$(_audit_msg "CPU: $(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown) vCPU(s)" "CPU: $(getconf _NPROCESSORS_ONLN 2>/dev/null || echo unknown) виртуальных ядер")"
free -h 2>/dev/null || true
df -h / 2>/dev/null || true

section "Interfaces and routes" "Сетевые интерфейсы и маршруты"
if have ip; then
  ip -br address 2>/dev/null || true
  echo "-- routes --"
  ip route 2>/dev/null || true
  ip -6 route 2>/dev/null || true
else
  echo "$(_audit_msg "ip command unavailable" "команда ip недоступна")"
fi

section "Listening sockets" "Прослушиваемые сокеты"
if have ss; then
  # No process arguments are printed, only listener address/port and process name/PID.
  ss -lntup 2>/dev/null || ss -lnt 2>/dev/null || true
else
  echo "$(_audit_msg "ss command unavailable" "команда ss недоступна")"
fi

section "Relevant systemd services" "Связанные службы systemd"
if have systemctl; then
  systemctl list-units --type=service --all --no-legend 2>/dev/null \
    | grep -Ei 'haproxy|mtproxy|telemt|xray|remna|nginx|docker|containerd|certbot' \
    || echo "$(_audit_msg "No matching systemd units listed" "Подходящие юниты systemd не найдены")"
else
  echo "$(_audit_msg "systemctl unavailable" "systemctl недоступен")"
fi

section "Docker inventory (names/images/status/ports only)" "Список Docker (только имена, образы, состояние и порты)"
if have docker; then
  docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}' 2>/dev/null \
    || echo "$(_audit_msg "Docker query unavailable" "Не удалось получить сведения Docker")"
  echo "$(_audit_msg "-- compose projects --" "-- проекты Compose --")"
  docker compose ls 2>/dev/null || true
else
  echo "$(_audit_msg "Docker not installed" "Docker не установлен")"
fi

section "Firewall status" "Состояние firewall"
if have ufw; then
  ufw status verbose 2>/dev/null || true
else
  echo "$(_audit_msg "UFW not installed" "UFW не установлен")"
fi
if have nft; then
  echo "$(_audit_msg "-- nftables ruleset (read-only) --" "-- правила nftables (только чтение) --")"
  nft list ruleset 2>/dev/null || echo "$(_audit_msg "nftables ruleset unavailable" "Набор правил nftables недоступен")"
elif have iptables; then
  echo "$(_audit_msg "-- iptables rules (read-only) --" "-- правила iptables (только чтение) --")"
  iptables -S 2>/dev/null || true
fi

section "Cascade-specific reference ports" "Справочные порты каскадной схемы"
case "$ROLE" in
  A)
    if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
      cat <<'INFO'
VPS A должна быть входной клиентской Node (Entry).
Проверь фактические XHTTP listener и управляющий listener Node Remnawave.
Panel на VPS B должна иметь доступ к настроенному управляющему порту Node
на VPS A (значение по умолчанию в eGamesAPI bridge helper — 2222/tcp; проверь реальное значение).
VPS A не должна публиковать входящий Shadowsocks-порт стороны B.
INFO
    else
    cat <<'INFO'
VPS A is expected to be the client Entry Node.
Inspect actual XHTTP listener(s) and the Remnawave Node control listener.
The Panel on B must be able to reach A's configured Node control port
(default 2222/tcp in the eGamesAPI bridge helper; verify the real value).
A should not expose the B-side Shadowsocks inbound port.
INFO
    fi
    ;;
  B)
    if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
      cat <<'INFO'
VPS B должна размещать Panel и выходную Node (Exit).
Справочные публичные WEB-порты: 80/tcp и 443/tcp (HAProxy).
Необязательный bridge listener: используй SS_BRIDGE_ENABLED и SS_BRIDGE_PORT из config/ports.env (по умолчанию выключен; порт 9999/tcp+udp).
Исторический backend MTProto: 127.0.0.1:15443/tcp (проверь текущую конфигурацию Telemt/HAProxy).
Трафик Panel -> локальная Node по возможности должен оставаться внутри сервера.
INFO
    else
    cat <<'INFO'
VPS B is expected to host Panel + Exit Node.
Reference public web ingress: 80/tcp and 443/tcp (HAProxy).
Optional bridge listener: use SS_BRIDGE_ENABLED and SS_BRIDGE_PORT from config/ports.env (default disabled; port 9999/tcp+udp).
Historical MTProto backend: 127.0.0.1:15443/tcp (verify current Telemt/HAProxy config).
Panel -> local Node control traffic should remain internal where possible.
INFO
    fi
    section "Remnawave Nginx fingerprint (read-only)" "Проверка конфигурации Nginx Remnawave (только чтение)"
    nginx_conf="/opt/remnawave/nginx.conf"
    if [[ -f "$nginx_conf" ]]; then
      if grep -Eq '^[[:space:]]*server_tokens[[:space:]]+off;' "$nginx_conf"; then
        echo "$(_audit_msg "PASS: server_tokens off is present in /opt/remnawave/nginx.conf" "PASS: директива server_tokens off присутствует в /opt/remnawave/nginx.conf")"
      else
        echo "$(_audit_msg "WARN: server_tokens off is missing from /opt/remnawave/nginx.conf" "WARN: в /opt/remnawave/nginx.conf отсутствует server_tokens off")"
      fi
    else
      echo "$(_audit_msg "WARN: /opt/remnawave/nginx.conf not found; confirm actual eGamesAPI install path" "WARN: /opt/remnawave/nginx.conf не найден; проверь фактический каталог установки eGamesAPI")"
    fi
    if have docker && docker container inspect remnawave-nginx >/dev/null 2>&1; then
      docker exec remnawave-nginx nginx -t 2>&1 || echo "$(_audit_msg "FAIL: remnawave-nginx config test failed" "FAIL: проверка конфигурации remnawave-nginx не пройдена")"
    else
      echo "$(_audit_msg "WARN: remnawave-nginx container is not present" "WARN: контейнер remnawave-nginx отсутствует")"
    fi
    if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
      cat <<'HEADERS'
Проверка заголовков ответа подписки (вручную, Panel B):
- Settings -> Subscription Settings -> Custom Response Headers
- Удали support-url, если он указывает на https://dummy.docs.rw
- Сохрани ключ profile-title; измени его VALUE на нужное название бренда
- Проверь profile-web-page-url и другие пользовательские заголовки на demo-домены
- Отдельно проверь subscription-page brandingSettings.supportUrl
Не добавляй UUID подписок и полные ссылки подписок в вывод аудита.
HEADERS
    else
    cat <<'HEADERS'
Subscription response-header review (manual, Panel B):
- Settings -> Subscription Settings -> Custom Response Headers
- Remove support-url if it points to https://dummy.docs.rw
- Keep the profile-title key; change its VALUE to the intended brand
- Inspect profile-web-page-url and all other custom headers for demo domains
- Check subscription-page brandingSettings.supportUrl separately
Do not put subscription UUIDs or full subscription URLs in audit output.
HEADERS
    fi
    ;;
esac

section "Safety" "Безопасность"
if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
    cat <<'INFO'
Аудит выполняется только для чтения. Он не перезапускает службы, не меняет правила firewall,
не читает секреты и переменные окружения контейнеров, не изменяет Xray/HAProxy.
В выводе могут присутствовать публичные/частные IP-адреса, имена узлов и исходные адреса правил firewall.
Перед передачей за пределы команды проверь и при необходимости скрой эти данные.
INFO
  else
cat <<'INFO'
This audit is read-only. It does not restart services, change firewall rules,
read secrets, inspect container environment variables, or modify Xray/HAProxy.
The output may contain public/private IP addresses, hostnames, and firewall
source addresses. Review/redact those before sharing it outside your team.
INFO
  fi
