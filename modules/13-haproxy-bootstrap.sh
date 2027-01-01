#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
load_config
case "${INGRESS_PROVIDER:-MTPROXYL_MANAGED}" in
  MTPROXYL_MANAGED) ;;
  EXTERNAL_HAPROXY)
    die "$(sd_msg "EXTERNAL_HAPROXY is not supported by this MTProxyL-managed stage; refusing to change the embedded HAProxy topology." "Режим EXTERNAL_HAPROXY не поддерживается этим этапом MTProxyL; изменение встроенной топологии HAProxy запрещено.")"
    ;;
  *)
    die "Unsupported INGRESS_PROVIDER: ${INGRESS_PROVIDER}"
    ;;
esac

require_root

settings="${MTPROXYL_SETTINGS:-${MTProxyL_DIR:-/opt/mtproxyl}/settings.conf}"
config="${HAPROXY_CONFIG:-${MTProxyL_DIR:-/opt/mtproxyl}/haproxy-custom.cfg}"
binary="${HAPROXY_BIN:-/opt/mtproxyl-haproxy/sbin/haproxy}"
service="${HAPROXY_SERVICE:-mtproxyl-haproxy.service}"
bootstrap_port="${HAPROXY_SNI_BOOTSTRAP_PORT:-24444}"
xray_host="${XRAY_LOOPBACK_HOST:-127.0.0.1}"
xray_port="${XRAY_LOOPBACK_PORT:-1443}"
telemt_host="${MTPROXYL_DIRECT_BACKEND_HOST:-127.0.0.1}"
xray_hint="${XRAY_LISTENER_PROCESS_HINT:-rw-core}"
telemt_hint="${MTPROXYL_LISTENER_PROCESS_HINT:-logwatchd}"

[[ "$bootstrap_port" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "HAPROXY_SNI_BOOTSTRAP_PORT must be a TCP port." "HAPROXY_SNI_BOOTSTRAP_PORT должен задавать TCP-порт.")"
(( 10#$bootstrap_port >= 1024 && 10#$bootstrap_port <= 65535 )) ||
 die "$(sd_msg "HAPROXY_SNI_BOOTSTRAP_PORT must be in the range 1024..65535." "HAPROXY_SNI_BOOTSTRAP_PORT должен быть в диапазоне 1024–65535.")"
[[ "$xray_port" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "XRAY_LOOPBACK_PORT must be a TCP port." "XRAY_LOOPBACK_PORT должен задавать TCP-порт.")"
[[ "$xray_host" == "127.0.0.1" ]] || die "$(sd_msg "Bootstrap Xray target must be loopback 127.0.0.1." "Адрес Xray для bootstrap должен быть loopback 127.0.0.1.")"
[[ "$telemt_host" == "127.0.0.1" ]] || die "$(sd_msg "Bootstrap Telemt target must be loopback 127.0.0.1." "Адрес Telemt для bootstrap должен быть loopback 127.0.0.1.")"
[[ "$XRAY_LISTENER_REQUIRED" == "1" ]] ||
 die "$(sd_msg "XRAY_LISTENER_REQUIRED=1 is required for the SNI bootstrap stage." "Для этапа SNI bootstrap требуется XRAY_LISTENER_REQUIRED=1.")"
[[ "${XRAY_SEND_PROXY:-0}" == "1" && "${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}" == "1" ]] ||
 die "$(sd_msg "Confirm acceptProxyProtocol=true on the dedicated Xray inbound, then set XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 and XRAY_SEND_PROXY=1." "Сначала проверь acceptProxyProtocol=true на выделенном inbound Xray, затем установи XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 и XRAY_SEND_PROXY=1.")"

[[ -f "$settings" && ! -L "$settings" ]] || die "$(sd_msg "MTProxyL settings file is missing or not a regular file: $settings" "Файл настроек MTProxyL отсутствует или не является обычным файлом: $settings")"
[[ -f "$config" && ! -L "$config" && -s "$config" ]] ||
 die "$(sd_msg "MTProxyL custom HAProxy config is missing or empty: $config" "Пользовательская конфигурация HAProxy от MTProxyL отсутствует или пуста: $config")"
[[ -x "$binary" && ! -L "$binary" ]] || die "$(sd_msg "MTProxyL HAProxy binary is missing or not executable: $binary" "Исполняемый файл HAProxy от MTProxyL отсутствует или не имеет права на запуск: $binary")"
command -v ss >/dev/null 2>&1 || die "$(sd_msg "ss (iproute2) is required." "Для проверки портов требуется ss (пакет iproute2).")"
command -v systemctl >/dev/null 2>&1 || die "$(sd_msg "systemctl is required." "Требуется systemctl.")"
command -v python3 >/dev/null 2>&1 || die "$(sd_msg "python3 is required." "Требуется python3.")"

grep -Eq "^[[:space:]]*FRONT_SERVER=['\"]haproxy['\"]" "$settings" ||
 die "$(sd_msg "MTProxyL FRONT_SERVER must be haproxy." "В настройках MTProxyL параметр FRONT_SERVER должен иметь значение haproxy.")"
grep -Eq "^[[:space:]]*NGINX_CUSTOM_ENABLED=['\"]true['\"]" "$settings" ||
 die "$(sd_msg "Enable the MTProxyL custom frontend config before running this stage." "Перед запуском этого этапа включи пользовательскую конфигурацию фронтенда MTProxyL.")"
grep -Eq "^[[:space:]]*SELFMASK_ENABLED=['\"]true['\"]" "$settings" ||
 die "$(sd_msg "Selfmask must remain enabled for the current bootstrap-only layout." "В текущей схеме только с bootstrap компонент Selfmask должен оставаться включённым.")"
grep -Eq "^[[:space:]]*WEB_ENABLED=['\"]false['\"]" "$settings" ||
 die "$(sd_msg "This bootstrap stage is only for WEB_ENABLED=false; use the shared-WEB stage for a WEB-enabled layout." "Этот этап bootstrap предназначен только для WEB_ENABLED=false. Для схемы с включённым WEB используй отдельный этап общей WEB-конфигурации.")"

if grep -Eq "^[[:space:]]*PROXY_PROTOCOL=['\"]true['\"]" "$settings"; then
 die "$(sd_msg "MTProxyL Telemt PROXY_PROTOCOL=true is not supported by this bootstrap backend yet." "Текущий bootstrap backend пока не поддерживает PROXY_PROTOCOL=true для Telemt в MTProxyL.")"
fi

unit_definition="$(systemctl cat "$service" 2>/dev/null)" ||
 die "$(sd_msg "Cannot read systemd unit $service." "Не удалось прочитать systemd unit $service.")"
grep -Fq -- "$config" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not reference the active custom config $config." "Systemd unit $service не использует активную пользовательскую конфигурацию $config.")"
grep -Fq -- "$binary" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not use the configured HAProxy binary $binary." "Systemd unit $service не использует указанный исполняемый файл HAProxy $binary.")"

# Read PROXY_PORT as data; do not source settings.conf as shell code.
telemt_port="$(python3 - "$settings" <<'PY'
import re, sys
path = sys.argv[1]
pattern = re.compile(r"""^PROXY_PORT=(?:'([^']*)'|"([^"]*)")\s*$""")
for raw in open(path, encoding="utf-8"):
    match = pattern.fullmatch(raw.strip())
    if match:
        print(next(value for value in match.groups() if value is not None))
        break
else:
    raise SystemExit(1)
PY
)" || die "$(sd_msg "Could not read MTProxyL PROXY_PORT." "Не удалось прочитать PROXY_PORT из настроек MTProxyL.")"
[[ "$telemt_port" =~ ^[0-9]{1,5}$ ]] ||
 die "$(sd_msg "MTProxyL PROXY_PORT is invalid: $telemt_port" "Недопустимое значение MTProxyL PROXY_PORT: $telemt_port")"
(( 10#$telemt_port >= 1 && 10#$telemt_port <= 65535 )) ||
 die "$(sd_msg "MTProxyL PROXY_PORT is outside the valid TCP range." "Значение MTProxyL PROXY_PORT выходит за допустимый диапазон TCP-портов.")"
[[ "$bootstrap_port" != "$telemt_port" && "$bootstrap_port" != "$xray_port" &&
   "$bootstrap_port" != "80" && "$bootstrap_port" != "443" ]] ||
 die "$(sd_msg "Bootstrap port must be distinct from 80, 443, Telemt and Xray." "Порт bootstrap должен отличаться от портов 80, 443, Telemt и Xray.")"

# Keep the current direct services as backends. Do not stop or move either.
telemt_listener="$(ss -H -lntp "( sport = :$telemt_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect Telemt listener on port $telemt_port." "Не удалось проверить прослушивание порта Telemt $telemt_port.")"
[[ -n "$telemt_listener" ]] ||
 die "$(sd_msg "Telemt is not listening on port $telemt_port." "Telemt не прослушивает порт $telemt_port.")"
grep -Eq "(0\.0\.0\.0|127\.0\.0\.1):$telemt_port" <<< "$telemt_listener" ||
 die "$(sd_msg "Telemt must be reachable through IPv4 loopback or wildcard on port $telemt_port." "Telemt должен быть доступен через IPv4 loopback или адрес 0.0.0.0 на порту $telemt_port.")"
grep -Fq "$telemt_hint" <<< "$telemt_listener" ||
 die "$(sd_msg "Port $telemt_port is not owned by the expected Telemt process hint '$telemt_hint'." "Порт $telemt_port не принадлежит ожидаемому процессу Telemt ($telemt_hint).")"

xray_listener="$(ss -H -lntp "( sport = :$xray_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect Xray listener on port $xray_port." "Не удалось проверить прослушивание порта Xray $xray_port.")"
grep -Fq "127.0.0.1:$xray_port" <<< "$xray_listener" ||
 die "$(sd_msg "Dedicated Xray inbound is not listening on 127.0.0.1:$xray_port." "Выделенный inbound Xray не прослушивает 127.0.0.1:$xray_port.")"
grep -Fq "$xray_hint" <<< "$xray_listener" ||
 die "$(sd_msg "Port $xray_port is not owned by the expected Xray process hint '$xray_hint'." "Порт $xray_port не принадлежит ожидаемому процессу Xray ($xray_hint).")"

public_xray="$(ss -H -lntp "( sport = :443 )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect current public TCP/443 owner." "Не удалось определить текущего владельца публичного TCP/443.")"
grep -Eq "(0\.0\.0\.0|\*):443" <<< "$public_xray" ||
 die "$(sd_msg "The existing public Xray listener on TCP/443 was not found; refusing to proceed on an unexpected baseline." "Не найден существующий публичный listener Xray на TCP/443. Продолжение запрещено: текущее состояние сервера отличается от ожидаемого.")"
grep -Fq "$xray_hint" <<< "$public_xray" ||
 die "$(sd_msg "Public TCP/443 is not owned by the expected Xray process hint '$xray_hint'." "Публичный TCP/443 не принадлежит ожидаемому процессу Xray ($xray_hint).")"

bootstrap_listener="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect bootstrap port $bootstrap_port." "Не удалось проверить bootstrap-порт $bootstrap_port.")"
[[ -z "$bootstrap_listener" ]] ||
 die "$(sd_msg "Bootstrap TCP port $bootstrap_port is already occupied; active config will not be changed." "Bootstrap-порт TCP/$bootstrap_port уже занят. Активная конфигурация не будет изменена.")"

if ! systemctl is-active --quiet "$service"; then
 if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == 1 ]]; then
  warn "$(sd_msg "$service is not active; live application would require the service to be active." "$service не запущен. Для применения изменений служба должна быть активна.")"
 else
  die "$(sd_msg "$service is not active." "$service не запущен.")"
 fi
fi

tmp="$(mktemp "${config}.bootstrap.XXXXXX")"
# shellcheck disable=SC2317,SC2329 # Invoked indirectly by the EXIT trap.
cleanup(){ rm -f -- "$tmp" "${new_file:-}" "${restore_file:-}"; }
trap cleanup EXIT

source_sha="$(sha256sum < "$config")"
python3 "$SD_ROOT/lib/haproxy_bootstrap_config.py" "$config" "$tmp" \
 --settings "$settings" \
 --port "$bootstrap_port" \
 --xray-host "$xray_host" --xray-port "$xray_port" \
 --telemt-host "$telemt_host" --telemt-port "$telemt_port" \
 --domains "$REMNAWAVE_SNI_DOMAINS" \
 --panel-domain "${PANEL_DOMAIN:-}" \
 --subscription-domain "${SUBSCRIPTION_DOMAIN:-}" \
 --selfsteal-domain "${SELFSTEAL_DOMAIN:-}" \
 --xray-send-proxy "$XRAY_SEND_PROXY" ||
 die "$(sd_msg "Could not prepare the bootstrap SNI HAProxy candidate." "Не удалось подготовить временную SNI-конфигурацию HAProxy.")"

"$binary" -c -q -f "$tmp" || die "$(sd_msg "HAProxy rejected the bootstrap candidate; active config was not changed." "HAProxy отклонил временную конфигурацию bootstrap. Активная конфигурация не изменена.")"
info "$(sd_msg "Bootstrap SNI candidate passed HAProxy syntax validation." "Временная SNI-конфигурация прошла проверку синтаксиса HAProxy.")"
info "$(sd_msg "Target: *:$bootstrap_port; Remnawave SNI -> $xray_host:$xray_port; default -> $telemt_host:$telemt_port." "Маршрутизация: *:$bootstrap_port; SNI Remnawave → $xray_host:$xray_port; остальные подключения → $telemt_host:$telemt_port.")"
info "$(sd_msg "Existing public Xray :443, Xray loopback :$xray_port, Telemt :$telemt_port, HTTP :80 and Selfmask loopback listener remain separate." "Существующие listener остаются раздельными: публичный Xray :443, Xray loopback :$xray_port, Telemt :$telemt_port, HTTP :80 и Selfmask loopback.")"
info "$(sd_msg "No firewall rules will be changed by this stage." "На этом этапе правила firewall не изменяются.")"

if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == "1" ]]; then
 info "$(sd_msg "Read-only bootstrap SNI check complete; no active config or service was changed." "Предварительная проверка SNI bootstrap завершена. Активная конфигурация и службы не изменялись.")"
 exit 0
fi

if ! ( : > /dev/tty ) 2>/dev/null; then
 die "$(sd_msg "Applying the HAProxy bootstrap listener requires an interactive terminal." "Для включения listener HAProxy bootstrap требуется интерактивный терминал.")"
fi
confirm "$(sd_msg "Add the temporary SNI bootstrap listener on TCP/$bootstrap_port and reload $service?" "Добавить временный SNI bootstrap listener на TCP/$bootstrap_port и перезагрузить $service?")" || {
 info "$(sd_msg "Bootstrap SNI change cancelled; active config was not changed." "Изменение SNI bootstrap отменено. Активная конфигурация не изменена.")"
 exit 10
}

[[ "$(sha256sum < "$config")" == "$source_sha" ]] ||
 die "$(sd_msg "HAProxy config changed while this stage was preparing it; nothing was written. Review the change and retry." "Конфигурация HAProxy изменилась во время подготовки; ничего не записано. Проверьте изменения и повторите.")"

backup="${config}.before-sni-bootstrap.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
cp -a -- "$config" "$backup"
chmod go-rwx "$backup" 2>/dev/null || true
new_file="${config}.bootstrap-new.$$"
restore_file="${config}.bootstrap-restore.$$"
install -m "$(stat -c '%a' "$config")" "$tmp" "$new_file"
chown --reference="$config" "$new_file"
mv -f -- "$new_file" "$config"

haproxy_owns_port() {
 ss -H -lntp "( sport = :$1 )" 2>/dev/null | grep -Eq 'users:\(\("haproxy",'
}
still_owned_by() {
 local port="$1" process="$2" output
 output="$(ss -H -lntp "( sport = :$port )" 2>/dev/null || true)"
 grep -Fq "$process" <<< "$output"
}

if systemctl reload "$service" &&
   systemctl is-active --quiet "$service" &&
   haproxy_owns_port "$bootstrap_port" &&
   still_owned_by "$telemt_port" "$telemt_hint" &&
   still_owned_by "$xray_port" "$xray_hint" &&
   still_owned_by 443 "$xray_hint"; then
 info "$(sd_msg "Bootstrap SNI listener activated successfully on TCP/$bootstrap_port." "Временный SNI listener успешно включён на TCP/$bootstrap_port.")"
 info "$(sd_msg "Backup: $backup" "Резервная копия: $backup")"
 info "$(sd_msg "UFW was not modified. Add a source-restricted allow rule for the test client on TCP/$bootstrap_port before external testing." "Правила UFW не изменялись. Перед внешним тестом добавь разрешающее правило только для IP тестового клиента на TCP/$bootstrap_port.")"
 exit 0
fi

err "$(sd_msg "HAProxy reload or post-reload listener verification failed; restoring the previous config." "Не удалось перезагрузить HAProxy или проверить listener после перезагрузки. Восстанавливается предыдущая конфигурация.")"
cp -a -- "$backup" "$restore_file"
mv -f -- "$restore_file" "$config"
if systemctl reload "$service" && systemctl is-active --quiet "$service"; then
 err "$(sd_msg "Previous config restored and reloaded. The bootstrap listener change was rolled back." "Предыдущая конфигурация восстановлена и применена. Изменение bootstrap listener отменено.")"
else
 err "$(sd_msg "Previous config restored on disk, but reload also failed. Inspect $service immediately." "Предыдущая конфигурация восстановлена на диске, но повторная перезагрузка также завершилась ошибкой. Немедленно проверь $service.")"
fi
exit 1
