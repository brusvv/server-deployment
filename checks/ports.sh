#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
validate_port_value() {
 local name="$1" value="$2" number
 [[ "$value" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "$name must be a numeric TCP/UDP port from 1 to 65535; got '$value'." "$name должен быть числовым TCP/UDP-портом от 1 до 65535; получено '$value'.")"
 number=$((10#$value))
 (( number >= 1 && number <= 65535 )) || die "$(sd_msg "$name is outside the valid port range 1-65535." "$name находится вне допустимого диапазона портов 1–65535.")"
 printf '%s' "$number"
}

PUBLIC_HTTP_PORT="$(validate_port_value PUBLIC_HTTP_PORT "${PUBLIC_HTTP_PORT:-}")"
PUBLIC_HTTPS_PORT="$(validate_port_value PUBLIC_HTTPS_PORT "${PUBLIC_HTTPS_PORT:-}")"
[[ "$PUBLIC_HTTP_PORT" != "$PUBLIC_HTTPS_PORT" ]] || die "$(sd_msg "PUBLIC_HTTP_PORT and PUBLIC_HTTPS_PORT must be different." "PUBLIC_HTTP_PORT и PUBLIC_HTTPS_PORT должны различаться.")"

if [[ "${SS_BRIDGE_ENABLED:-0}" == "1" ]]; then
 SS_BRIDGE_PORT="$(validate_port_value SS_BRIDGE_PORT "${SS_BRIDGE_PORT:-}")"
 [[ "$SS_BRIDGE_PORT" != "$PUBLIC_HTTP_PORT" && "$SS_BRIDGE_PORT" != "$PUBLIC_HTTPS_PORT" ]] ||
  die "$(sd_msg "SS_BRIDGE_PORT must not overlap the public HTTP/HTTPS ports." "SS_BRIDGE_PORT не должен совпадать с публичными HTTP/HTTPS-портами.")"
fi

if ! command -v ss >/dev/null 2>&1; then
 warn "$(sd_msg "ss (iproute2) is unavailable; port occupancy checks are skipped, not assumed free. The System stage installs iproute2; rerun validation afterward." "ss (iproute2) недоступен; проверка занятости портов пропущена — порты не считаются свободными. Этап System устанавливает iproute2; повтори проверку после установки.")"
 exit 0
fi

for port in "$PUBLIC_HTTP_PORT" "$PUBLIC_HTTPS_PORT"; do
 if ss -H -lnt "( sport = :$port )" 2>/dev/null | grep -q .; then
  warn "$(sd_msg "TCP $port is occupied" "TCP-порт $port занят")"
  ss -lntp "( sport = :$port )" || true
 else
  info "$(sd_msg "TCP $port is free" "TCP-порт $port свободен")"
 fi
done

# The optional bridge listener is checked only when explicitly enabled.
# Check TCP and UDP independently; the bridge needs both transports.
if [[ "${SS_BRIDGE_ENABLED:-0}" == "1" ]]; then
 if ss -H -lnt "( sport = :$SS_BRIDGE_PORT )" 2>/dev/null | grep -q .; then
  ss -lntp "( sport = :$SS_BRIDGE_PORT )" || true
  die "$(sd_msg "TCP $SS_BRIDGE_PORT is occupied; choose another SS_BRIDGE_PORT" "TCP-порт $SS_BRIDGE_PORT занят; выбери другое значение SS_BRIDGE_PORT")"
 else
  info "$(sd_msg "TCP $SS_BRIDGE_PORT is free" "TCP-порт $SS_BRIDGE_PORT свободен")"
 fi
 if ss -H -lnu "( sport = :$SS_BRIDGE_PORT )" 2>/dev/null | grep -q .; then
  ss -lnup "( sport = :$SS_BRIDGE_PORT )" || true
  die "$(sd_msg "UDP $SS_BRIDGE_PORT is occupied; choose another SS_BRIDGE_PORT" "UDP-порт $SS_BRIDGE_PORT занят; выбери другое значение SS_BRIDGE_PORT")"
 else
  info "$(sd_msg "UDP $SS_BRIDGE_PORT is free" "UDP-порт $SS_BRIDGE_PORT свободен")"
 fi
else
 info "$(sd_msg "Shadowsocks bridge disabled; skip bridge listener port checks." "Shadowsocks Bridge отключён; проверка его портов пропущена.")"
fi
