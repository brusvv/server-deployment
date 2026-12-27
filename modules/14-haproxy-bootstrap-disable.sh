#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
load_config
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
[[ "$xray_host" == "127.0.0.1" ]] || die "$(sd_msg "Bootstrap Xray target must be loopback 127.0.0.1." "Адрес Xray для bootstrap должен быть loopback 127.0.0.1.")"
[[ "$telemt_host" == "127.0.0.1" ]] || die "$(sd_msg "Bootstrap Telemt target must be loopback 127.0.0.1." "Адрес Telemt для bootstrap должен быть loopback 127.0.0.1.")"
[[ -f "$settings" && ! -L "$settings" ]] || die "$(sd_msg "MTProxyL settings file is missing or unsafe: $settings" "Файл настроек MTProxyL отсутствует или небезопасен: $settings")"
[[ -f "$config" && ! -L "$config" && -s "$config" ]] || die "$(sd_msg "HAProxy custom config is missing or unsafe: $config" "Пользовательская конфигурация HAProxy отсутствует или небезопасна: $config")"
[[ -x "$binary" && ! -L "$binary" ]] || die "$(sd_msg "HAProxy binary is missing or not executable: $binary" "Исполняемый файл HAProxy отсутствует или не имеет права на запуск: $binary")"
command -v ss >/dev/null 2>&1 || die "$(sd_msg "ss (iproute2) is required." "Для проверки портов требуется ss (пакет iproute2).")"
command -v systemctl >/dev/null 2>&1 || die "$(sd_msg "systemctl is required." "Требуется systemctl.")"
command -v python3 >/dev/null 2>&1 || die "$(sd_msg "python3 is required." "Требуется python3.")"

grep -Eq "^[[:space:]]*FRONT_SERVER=['\"]haproxy['\"]" "$settings" ||
 die "$(sd_msg "MTProxyL FRONT_SERVER must be haproxy." "В настройках MTProxyL параметр FRONT_SERVER должен иметь значение haproxy.")"
grep -Eq "^[[:space:]]*NGINX_CUSTOM_ENABLED=['\"]true['\"]" "$settings" ||
 die "$(sd_msg "MTProxyL custom HAProxy config must remain enabled." "Пользовательский режим конфигурации HAProxy в MTProxyL должен оставаться включённым.")"
grep -Eq "^[[:space:]]*SELFMASK_ENABLED=['\"]true['\"]" "$settings" ||
 die "$(sd_msg "Selfmask must remain enabled." "Компонент Selfmask должен оставаться включённым.")"
grep -Eq "^[[:space:]]*WEB_ENABLED=['\"]false['\"]" "$settings" ||
 die "$(sd_msg "This SNI bootstrap disable stage expects the current WEB_ENABLED=false layout." "Этап отключения SNI bootstrap рассчитан на текущую схему с WEB_ENABLED=false.")"

unit_definition="$(systemctl cat "$service" 2>/dev/null)" ||
 die "$(sd_msg "Cannot read systemd unit $service." "Не удалось прочитать systemd unit $service.")"
grep -Fq -- "$config" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not reference the configured HAProxy file." "Systemd unit $service не использует указанный файл конфигурации HAProxy.")"
grep -Fq -- "$binary" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not use the configured HAProxy binary." "Systemd unit $service не использует указанный исполняемый файл HAProxy.")"
systemctl is-active --quiet "$service" || die "$(sd_msg "$service must be active before removing the managed listener." "Перед удалением управляемого listener служба $service должна быть запущена.")"

telemt_port="$(python3 - "$settings" <<'PY'
import re, sys
pattern = re.compile(r"""^PROXY_PORT=(?:'([^']*)'|"([^"]*)")\s*$""")
for raw in open(sys.argv[1], encoding="utf-8"):
    match = pattern.fullmatch(raw.strip())
    if match:
        print(next(value for value in match.groups() if value is not None))
        break
else:
    raise SystemExit(1)
PY
)" || die "$(sd_msg "Could not read MTProxyL PROXY_PORT." "Не удалось прочитать PROXY_PORT из настроек MTProxyL.")"
[[ "$telemt_port" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "MTProxyL PROXY_PORT is invalid." "Недопустимое значение MTProxyL PROXY_PORT.")"
(( 10#$telemt_port >= 1 && 10#$telemt_port <= 65535 )) || die "$(sd_msg "MTProxyL PROXY_PORT is outside the valid TCP range." "Значение MTProxyL PROXY_PORT выходит за допустимый диапазон TCP-портов.")"

telemt_listener="$(ss -H -lntp "( sport = :$telemt_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect Telemt listener." "Не удалось проверить listener Telemt.")"
[[ -n "$telemt_listener" ]] || die "$(sd_msg "Telemt is not listening on port $telemt_port." "Telemt не прослушивает порт $telemt_port.")"
grep -Fq "$telemt_hint" <<< "$telemt_listener" ||
 die "$(sd_msg "Telemt port $telemt_port is not owned by expected process '$telemt_hint'." "Порт Telemt $telemt_port не принадлежит ожидаемому процессу $telemt_hint.")"
xray_listener="$(ss -H -lntp "( sport = :$xray_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect dedicated Xray listener." "Не удалось проверить listener выделенного inbound Xray.")"
grep -Fq "127.0.0.1:$xray_port" <<< "$xray_listener" ||
 die "$(sd_msg "Dedicated Xray inbound is not listening on 127.0.0.1:$xray_port." "Выделенный inbound Xray не прослушивает 127.0.0.1:$xray_port.")"
grep -Fq "$xray_hint" <<< "$xray_listener" ||
 die "$(sd_msg "Dedicated Xray inbound is not owned by expected process '$xray_hint'." "Выделенный inbound Xray не принадлежит ожидаемому процессу $xray_hint.")"
public_xray="$(ss -H -lntp "( sport = :443 )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect public Xray listener." "Не удалось проверить публичный listener Xray.")"
grep -Eq "(0\.0\.0\.0|\*):443" <<< "$public_xray" ||
 die "$(sd_msg "The existing public listener on TCP/443 was not found." "Не найден существующий публичный listener на TCP/443.")"
grep -Fq "$xray_hint" <<< "$public_xray" ||
 die "$(sd_msg "Public TCP/443 is not owned by expected Xray process '$xray_hint'." "Публичный TCP/443 не принадлежит ожидаемому процессу Xray $xray_hint.")"

listener="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ||
 die "$(sd_msg "Could not inspect bootstrap listener." "Не удалось проверить bootstrap listener.")"
if [[ -n "$listener" ]] && ! grep -Fq 'haproxy' <<< "$listener"; then
 die "$(sd_msg "Bootstrap port $bootstrap_port is occupied by a process other than HAProxy; refusing to touch it." "Bootstrap-порт $bootstrap_port занят процессом, отличным от HAProxy. Изменять его запрещено.")"
fi

tmp="$(mktemp "${config}.bootstrap-disable.XXXXXX")"
new_file=""
restore_file=""
# shellcheck disable=SC2317,SC2329 # Invoked indirectly by the EXIT trap.
cleanup(){ rm -f -- "$tmp" "${new_file:-}" "${restore_file:-}"; }
trap cleanup EXIT

source_sha="$(sha256sum < "$config")"
python3 "$SD_ROOT/lib/haproxy_bootstrap_config.py" "$config" "$tmp" --remove-bootstrap ||
 die "$(sd_msg "Could not remove the managed SNI bootstrap block." "Не удалось удалить управляемый блок SNI bootstrap.")"
"$binary" -c -q -f "$tmp" || die "$(sd_msg "HAProxy rejected the config without the SNI block; active config was not changed." "HAProxy отклонил конфигурацию без блока SNI. Активная конфигурация не изменена.")"
info "$(sd_msg "HAProxy candidate without the managed SNI listener passed syntax validation." "Конфигурация HAProxy без управляемого SNI listener прошла проверку синтаксиса.")"

if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == "1" ]]; then
 info "$(sd_msg "Read-only disable preflight complete; active config and service were not changed." "Предварительная проверка отключения завершена. Активная конфигурация и служба не изменялись.")"
 exit 0
fi

confirm "$(sd_msg "Remove the managed SNI bootstrap listener on TCP/$bootstrap_port and reload $service?" "Удалить управляемый SNI bootstrap listener на TCP/$bootstrap_port и перезагрузить $service?")" || {
 info "$(sd_msg "Disable cancelled; active config was not changed." "Отключение отменено. Активная конфигурация не изменена.")"
 exit 10
}

[[ "$(sha256sum < "$config")" == "$source_sha" ]] ||
 die "$(sd_msg "HAProxy config changed while this stage was preparing it; nothing was written. Review the change and retry." "Конфигурация HAProxy изменилась во время подготовки; ничего не записано. Проверьте изменения и повторите.")"

backup="${config}.before-sni-bootstrap-disable.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
cp -a -- "$config" "$backup"
chmod go-rwx "$backup" 2>/dev/null || true
new_file="${config}.bootstrap-disable-new.$$"
restore_file="${config}.bootstrap-disable-restore.$$"
install -m "$(stat -c '%a' "$config")" "$tmp" "$new_file"
chown --reference="$config" "$new_file"
mv -f -- "$new_file" "$config"

still_owned_by() {
 local port="$1" process="$2" output
 output="$(ss -H -lntp "( sport = :$port )" 2>/dev/null || true)"
 grep -Fq "$process" <<< "$output"
}

if systemctl reload "$service" &&
   systemctl is-active --quiet "$service" &&
   [[ -z "$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" ]] &&
   still_owned_by "$telemt_port" "$telemt_hint" &&
   still_owned_by "$xray_port" "$xray_hint" &&
   still_owned_by 443 "$xray_hint"; then
 info "$(sd_msg "Managed SNI bootstrap listener removed from HAProxy." "Управляемый SNI bootstrap listener удалён из HAProxy.")"
 info "$(sd_msg "Public Xray :443, dedicated Xray :$xray_port and Telemt :$telemt_port remain present." "Публичный Xray :443, выделенный Xray :$xray_port и Telemt :$telemt_port продолжают работать.")"
 info "$(sd_msg "HTTP :80, Selfmask and firewall rules were not modified." "HTTP :80, Selfmask и правила firewall не изменялись.")"
 info "$(sd_msg "Backup: $backup" "Резервная копия: $backup")"
 exit 0
fi

err "$(sd_msg "HAProxy reload or post-disable verification failed; restoring the previous config." "Не удалось перезагрузить HAProxy или проверить состояние после отключения. Восстанавливается предыдущая конфигурация.")"
cp -a -- "$backup" "$restore_file"
mv -f -- "$restore_file" "$config"
if systemctl reload "$service" && systemctl is-active --quiet "$service"; then
 err "$(sd_msg "Previous HAProxy config restored and reloaded. Disable was rolled back." "Предыдущая конфигурация HAProxy восстановлена и применена. Отключение отменено.")"
else
 err "$(sd_msg "Previous config restored on disk, but reload also failed. Inspect $service immediately." "Предыдущая конфигурация восстановлена на диске, но повторная перезагрузка также завершилась ошибкой. Немедленно проверь $service.")"
fi
exit 1
