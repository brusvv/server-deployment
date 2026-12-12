#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
SCRIPT="$ROOT/checks/cascade-audit.sh"

tmp="$(mktemp -d "/tmp/cascade-audit-i18n.XXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
bin="$tmp/bin"
mkdir -p "$bin"

write_stub() {
    local name="$1" body="$2"
    printf '%s\n' "$body" > "$bin/$name"
    chmod 0755 "$bin/$name"
}

write_stub date '#!/bin/sh
printf "%s\n" "2026-12-11T00:00:00+00:00"'
write_stub hostname '#!/bin/sh
printf "%s\n" "audit-test.local"'
write_stub uname '#!/bin/sh
printf "%s\n" "test-kernel"'
write_stub getconf '#!/bin/sh
printf "%s\n" "4"'
write_stub free '#!/bin/sh
printf "%s\n" "Mem: 1Gi 0Gi 1Gi"'
write_stub df '#!/bin/sh
printf "%s\n" "Filesystem Size Used Avail Use% Mounted on"'
# shellcheck disable=SC2016
write_stub ip '#!/bin/sh
printf "%s\n" "lo UNKNOWN 127.0.0.1/8"
if [ "$1" = route ]; then printf "%s\n" "default via 192.0.2.1 dev eth0"; fi'
write_stub ss '#!/bin/sh
printf "%s\n" "State Recv-Q Send-Q Local Address:Port Peer Address:Port"'
write_stub systemctl '#!/bin/sh
exit 0'
# shellcheck disable=SC2016
write_stub docker '#!/bin/sh
case "$1" in
  ps) printf "%s\n" "NAMES IMAGE STATUS PORTS" ;;
  compose) printf "%s\n" "NAME STATUS CONFIG FILES" ;;
  *) exit 0 ;;
esac'
write_stub ufw '#!/bin/sh
printf "%s\n" "Status: inactive"'
write_stub nft '#!/bin/sh
printf "%s\n" "table inet filter {}"'
write_stub iptables '#!/bin/sh
printf "%s\n" "-P INPUT ACCEPT"'

ru="$(PATH="$bin:$PATH" SD_LANGUAGE=ru bash "$SCRIPT" A)"
en="$(PATH="$bin:$PATH" SD_LANGUAGE=en bash "$SCRIPT" A)"
ru_locale="$(PATH="$bin:$PATH" SD_LANGUAGE=ru_RU bash "$SCRIPT" A)"

[[ "$ru" == *"Метаданные аудита"* ]]
[[ "$ru" == *"Сетевые интерфейсы и маршруты"* ]]
[[ "$ru" == *"-- маршруты --"* ]]
[[ "$ru_locale" == *"Метаданные аудита"* ]]
[[ "$ru_locale" == *"-- маршруты --"* ]]
[[ "$ru_locale" != *"Audit metadata"* ]]
[[ "$ru" == *"Справочные порты каскадной схемы"* ]]
[[ "$ru" == *"VPS A должна быть входной клиентской Node"* ]]
[[ "$ru" == *"Безопасность"* ]]
[[ "$ru" == *"Аудит выполняется только для чтения"* ]]
[[ "$en" == *"Audit metadata"* ]]
[[ "$en" == *"Interfaces and routes"* ]]
[[ "$en" == *"Cascade-specific reference ports"* ]]
[[ "$en" == *"VPS A is expected to be the client Entry Node"* ]]
[[ "$en" == *"This audit is read-only"* ]]

ru_b="$(PATH="$bin:$PATH" SD_LANGUAGE=ru bash "$SCRIPT" B)"
en_b="$(PATH="$bin:$PATH" SD_LANGUAGE=en bash "$SCRIPT" B)"
[[ "$ru_b" == *"VPS B должна размещать Panel и выходную Node"* ]]
[[ "$ru_b" == *"Проверка конфигурации Nginx Remnawave"* ]]
[[ "$ru_b" == *"Проверка заголовков ответа подписки"* ]]
[[ "$en_b" == *"VPS B is expected to host Panel + Exit Node"* ]]
[[ "$en_b" == *"Subscription response-header review (manual, Panel B)"* ]]

printf '%s\n' "Cascade audit bilingual output tests passed."
