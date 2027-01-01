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

source "$SD_ROOT/lib/port-discovery.sh"
require_root
require_domains

config="${HAPROXY_CONFIG:?HAPROXY_CONFIG is not set}"
binary="${HAPROXY_BIN:-haproxy}"
service="${HAPROXY_SERVICE:?HAPROXY_SERVICE is not set}"
settings="${MTPROXYL_SETTINGS:-$MTProxyL_DIR/settings.conf}"
HTTP_REDIRECT_DOMAINS="${HTTP_REDIRECT_DOMAINS:-}"
ACME_WEBROOT_HOST="${ACME_WEBROOT_HOST:-127.0.0.1}"
ACME_WEBROOT_PORT="${ACME_WEBROOT_PORT:-18080}"
XRAY_LISTENER_REQUIRED="${XRAY_LISTENER_REQUIRED:-0}"
XRAY_SEND_PROXY="${XRAY_SEND_PROXY:-0}"
XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}"

case "$XRAY_SEND_PROXY" in 0|1) ;; *) die "$(sd_msg "XRAY_SEND_PROXY must be 0 or 1." "XRAY_SEND_PROXY должен иметь значение 0 или 1.")" ;; esac
case "$XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED" in 0|1) ;; *) die "$(sd_msg "XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED must be 0 or 1." "XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED должен иметь значение 0 или 1.")" ;; esac
if [[ "$XRAY_SEND_PROXY" == 1 ]]; then
 [[ "$XRAY_LISTENER_REQUIRED" == 1 ]] || die "$(sd_msg "XRAY_SEND_PROXY=1 requires XRAY_LISTENER_REQUIRED=1." "При XRAY_SEND_PROXY=1 параметр XRAY_LISTENER_REQUIRED должен быть равен 1.")"
 [[ "$XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED" == 1 ]] ||
  die "$(sd_msg "XRAY_SEND_PROXY=1 requires confirmation that the loopback Xray inbound has acceptProxyProtocol=true and has been restarted." "XRAY_SEND_PROXY=1 можно включить только после подтверждения, что на loopback inbound Xray задан acceptProxyProtocol=true и Node перезапущена.")"
fi

# This stage intentionally patches the active MTProxyL custom config.
# It never renders or replaces the complete HAProxy configuration.
if [[ ! -f "$config" || -L "$config" || ! -s "$config" || ! -x "$binary" || ! -f "$settings" ]]; then
 if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == 1 ]]; then
  warn "$(sd_msg "MTProxyL active HAProxy config, binary or settings not found; integration check skipped." "Не найдены активная конфигурация HAProxy от MTProxyL, исполняемый файл или настройки. Проверка интеграции пропущена.")"
  exit 0
 fi
 warn "$(sd_msg "MTProxyL/HAProxy prerequisites are absent; optional HAProxy integration skipped." "Не выполнены предварительные условия MTProxyL/HAProxy. Необязательный этап интеграции HAProxy пропущен.")"
 exit 10
fi

grep -Eq "^[[:space:]]*FRONT_SERVER=['\"]haproxy['\"]" "$settings" ||
 die "$(sd_msg "MTProxyL FRONT_SERVER is not set to haproxy." "В настройках MTProxyL параметр FRONT_SERVER не установлен в haproxy.")"
grep -Eq "^[[:space:]]*NGINX_CUSTOM_ENABLED=['\"]true['\"]" "$settings" ||
 die "$(sd_msg "MTProxyL custom config mode is not enabled; refusing to modify a non-active config." "Пользовательский режим конфигурации MTProxyL не включён. Изменять неактивный файл конфигурации запрещено.")"

python3 "$SD_ROOT/checks/mtproxyl-readiness.py" \
 --settings "$settings" --config "$config" \
 --web-domain "$WEB_DOMAIN" --selfmask-domain "${SELFMASK_DOMAIN:-}" \
 --selfmask-port "${SELFSTEAL_PORT:-8444}" \
 --remnawave-sni-domains "$REMNAWAVE_SNI_DOMAINS" \
 --panel-domain "${PANEL_DOMAIN:-}" \
 --subscription-domain "${SUBSCRIPTION_DOMAIN:-}" \
 --selfsteal-domain "${SELFSTEAL_DOMAIN:-}" ||
 die "$(sd_msg "MTProxyL WEB + Selfmask layout is not ready; refusing to patch or reload HAProxy." "Схема MTProxyL WEB + Selfmask ещё не готова. Изменение конфигурации и перезагрузка HAProxy запрещены.")"

unit_definition="$(systemctl cat "$service" 2>/dev/null)" || die "$(sd_msg "Cannot read systemd unit $service." "Не удалось прочитать systemd unit $service.")"
grep -Fq -- "$config" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not reference $config; refusing to reload a different config." "Systemd unit $service не использует файл $config. Перезагрузка другой конфигурации запрещена.")"
grep -Fq -- "$binary" <<< "$unit_definition" ||
 die "$(sd_msg "Systemd unit $service does not use $binary; configure HAPROXY_BIN to match the active service." "Systemd unit $service не использует $binary. Укажи в HAPROXY_BIN путь к исполняемому файлу активной службы.")"
if ! systemctl is-active --quiet "$service"; then
 if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == 1 ]]; then
  warn "$(sd_msg "$service is not active; a reload will require an active service." "$service не запущен. Для перезагрузки конфигурации служба должна быть активна.")"
 else
  die "$(sd_msg "$service is not active." "$service не запущен.")"
 fi
fi

have python3 || die "$(sd_msg "python3 is required for safe HAProxy config editing." "Для безопасного изменения конфигурации HAProxy требуется python3.")"
have ss || die "$(sd_msg "ss (iproute2) is required for listener discovery." "Для обнаружения сетевых listener требуется ss (пакет iproute2).")"

declare -A DISCOVERED=()
while IFS='=' read -r key value; do
 case "$key" in
  PUBLIC_HTTP_PORT|PUBLIC_HTTPS_PORT|XRAY_BACKEND_PRESENT|XRAY_LOOPBACK_HOST|XRAY_LOOPBACK_PORT|MTPROTO_BACKEND_HOST|MTPROTO_BACKEND_PORT|WEB_TLS_HOST|WEB_TLS_PORT|WEB_HTTP_HOST|WEB_HTTP_PORT|SELFSTEAL_BACKEND_HOST|SELFSTEAL_BACKEND_PORT|STATIC_BACKEND_HOST|STATIC_BACKEND_PORT|SELFSTEAL_PORT|ACME_BACKEND_PRESENT|ACME_WEBROOT_HOST|ACME_WEBROOT_PORT)
   DISCOVERED["$key"]="$value"
   ;;
  *) die "$(sd_msg "Unexpected value returned by HAProxy discovery: $key" "Обнаружение HAProxy вернуло неожиданный параметр: $key")";;
 esac
done < <(discover_haproxy_ports "$config")
XRAY_BACKEND_PRESENT="${DISCOVERED[XRAY_BACKEND_PRESENT]}"

for key in PUBLIC_HTTP_PORT PUBLIC_HTTPS_PORT XRAY_BACKEND_PRESENT XRAY_LOOPBACK_HOST XRAY_LOOPBACK_PORT MTPROTO_BACKEND_HOST MTPROTO_BACKEND_PORT WEB_TLS_HOST WEB_TLS_PORT WEB_HTTP_HOST WEB_HTTP_PORT SELFSTEAL_BACKEND_HOST SELFSTEAL_BACKEND_PORT STATIC_BACKEND_HOST STATIC_BACKEND_PORT SELFSTEAL_PORT ACME_BACKEND_PRESENT ACME_WEBROOT_HOST ACME_WEBROOT_PORT; do
 [[ -n "${DISCOVERED[$key]:-}" ]] || die "$(sd_msg "Discovery did not return $key." "Не удалось получить параметр $key при обнаружении конфигурации.")"
done

if [[ "$SD_MODE" == check || "$SD_DRY_RUN" == 1 ]]; then
 info "$(sd_msg "Discovered HAProxy port layout:" "Обнаружена схема портов HAProxy:")"
 for key in PUBLIC_HTTP_PORT PUBLIC_HTTPS_PORT XRAY_LOOPBACK_PORT MTPROTO_BACKEND_PORT WEB_TLS_PORT WEB_HTTP_PORT SELFSTEAL_BACKEND_PORT STATIC_BACKEND_PORT SELFSTEAL_PORT; do
  info "  $key=${DISCOVERED[$key]}"
 done
 if [[ "${DISCOVERED[XRAY_BACKEND_PRESENT]}" == false ]]; then
  warn "$(sd_msg "Remnawave backend is absent; using configured initial target ${DISCOVERED[XRAY_LOOPBACK_HOST]}:${DISCOVERED[XRAY_LOOPBACK_PORT]}." "Backend Remnawave не обнаружен. Используется заданная начальная цель ${DISCOVERED[XRAY_LOOPBACK_HOST]}:${DISCOVERED[XRAY_LOOPBACK_PORT]}.")"
 fi
 if [[ "$XRAY_SEND_PROXY" == 1 ]]; then
  info "$(sd_msg "Remnawave backend PROXY protocol: enabled (Xray acceptProxyProtocol confirmation recorded)." "PROXY protocol для backend Remnawave включён: подтверждение acceptProxyProtocol в Xray сохранено.")"
 else
  info "$(sd_msg "Remnawave backend PROXY protocol: disabled (safe default)." "PROXY protocol для backend Remnawave выключен (безопасное значение по умолчанию).")"
 fi
 if [[ -n "${HTTP_REDIRECT_DOMAINS//[[:space:]]/}" ]]; then
  info "$(sd_msg "HTTP redirects enabled for: $HTTP_REDIRECT_DOMAINS" "Перенаправление HTTP включено для доменов: $HTTP_REDIRECT_DOMAINS")"
  info "$(sd_msg "ACME webroot target: ${DISCOVERED[ACME_WEBROOT_HOST]}:${DISCOVERED[ACME_WEBROOT_PORT]}" "Цель ACME webroot: ${DISCOVERED[ACME_WEBROOT_HOST]}:${DISCOVERED[ACME_WEBROOT_PORT]}")"
 else
  info "$(sd_msg "HTTP redirects remain disabled (HTTP_REDIRECT_DOMAINS is empty)." "Перенаправление HTTP выключено: HTTP_REDIRECT_DOMAINS не задан.")"
 fi
 info "$(sd_msg "Check-only mode: no port plan or active config was changed." "Режим проверки: план портов и активная конфигурация не изменялись.")"
 exit 0
fi

if ! ( : > /dev/tty ) 2>/dev/null; then die "$(sd_msg "Interactive HAProxy setup requires a terminal (/dev/tty). Run this stage from an interactive shell." "Для интерактивной настройки HAProxy требуется терминал (/dev/tty). Запусти этот этап из интерактивной оболочки.")"; fi
confirm_tty() {
 local answer
 [[ "$SD_MODE" == run && "$SD_DRY_RUN" == 0 ]] || return 1
 [[ "${SD_ASSUME_YES:-0}" == 1 ]] && return 0
 local suffix="[y/N]"
 local prompt
 prompt="$(_ui_prompt_text "$1 $suffix ")"
 read -e -r -p "$prompt" answer </dev/tty
 case "${answer,,}" in y|yes) return 0 ;; *) return 1 ;; esac
}
haproxy_bind_ready() {
 local port="$1"
 ss -H -lntp "( sport = :$port )" 2>/dev/null | grep -Eq 'users:\(\("haproxy",'
}

# Use the active MTProxyL layout automatically. A previously saved pending
# plan is resumed without asking the operator to re-enter every backend port.
if [[ -f "$SD_PORT_PLAN_FILE" && ! -L "$SD_PORT_PLAN_FILE" ]]; then
 load_port_plan
 info "$(sd_msg "Using the saved HAProxy port plan: $SD_PORT_PLAN_FILE" "Используется сохранённый план портов HAProxy: $SD_PORT_PLAN_FILE")"
else
 for key in "${!DISCOVERED[@]}"; do printf -v "$key" '%s' "${DISCOVERED[$key]}"; done
 info "$(sd_msg "Using the recommended port layout discovered from the active MTProxyL config." "Используется рекомендуемая схема портов, обнаруженная в активной конфигурации MTProxyL.")"
fi

# Preserve the active public ports unless the operator explicitly requests
# a public HTTPS cutover. This prevents a routine adapter run from stealing
# :443 from the current Xray listener.
CURRENT_PUBLIC_HTTP_PORT="${DISCOVERED[PUBLIC_HTTP_PORT]}"
CURRENT_PUBLIC_HTTPS_PORT="${DISCOVERED[PUBLIC_HTTPS_PORT]}"
PUBLIC_HTTP_PORT="$CURRENT_PUBLIC_HTTP_PORT"
PUBLIC_HTTPS_PORT="$CURRENT_PUBLIC_HTTPS_PORT"
if [[ -n "${HAPROXY_TARGET_PUBLIC_HTTPS_PORT:-}" ]]; then
 PUBLIC_HTTPS_PORT="$HAPROXY_TARGET_PUBLIC_HTTPS_PORT"
fi

for key in PUBLIC_HTTP_PORT PUBLIC_HTTPS_PORT XRAY_LOOPBACK_PORT MTPROTO_BACKEND_PORT WEB_TLS_PORT WEB_HTTP_PORT SELFSTEAL_BACKEND_PORT STATIC_BACKEND_PORT SELFSTEAL_PORT; do
 validate_tcp_port "$key" "${!key}"
done
if [[ -n "${HTTP_REDIRECT_DOMAINS//[[:space:]]/}" ]]; then
 validate_tcp_port ACME_WEBROOT_PORT "$ACME_WEBROOT_PORT"
fi
[[ "$PUBLIC_HTTP_PORT" != "$PUBLIC_HTTPS_PORT" ]] || die "$(sd_msg "Public HTTP and HTTPS ports must be different." "Публичные HTTP- и HTTPS-порты должны различаться.")"
[[ "$WEB_TLS_PORT" != "$SELFSTEAL_PORT" ]] || die "$(sd_msg "WEB TLS and Selfmask local bind ports must be different." "Локальные порты WEB TLS и Selfmask должны различаться.")"
for internal_port in "$WEB_TLS_PORT" "$SELFSTEAL_PORT"; do
 [[ "$internal_port" != "$PUBLIC_HTTP_PORT" && "$internal_port" != "$PUBLIC_HTTPS_PORT" ]] ||
  die "$(sd_msg "An internal HAProxy bind cannot reuse a public entry port ($internal_port)." "Внутренний bind HAProxy не может использовать публичный входной порт $internal_port.")"
done

declare -A backend_endpoint_owner=()
register_backend_endpoint() {
 local label="$1" host="$2" port="$3" endpoint previous
 endpoint="${host}|${port}"
 previous="${backend_endpoint_owner[$endpoint]:-}"
 if [[ -n "$previous" ]]; then
  if [[ "$label" == "Static backend" && "$previous" == "Selfmask backend" ]] ||
     [[ "$label" == "Selfmask backend" && "$previous" == "Static backend" ]]; then
   return 0
  fi
  die "$(sd_msg "$label and $previous use the same backend endpoint $host:$port." "Backend «$label» и «$previous» используют один адрес назначения: $host:$port.")"
 fi
 backend_endpoint_owner["$endpoint"]="$label"
}
register_backend_endpoint "Xray" "${DISCOVERED[XRAY_LOOPBACK_HOST]}" "$XRAY_LOOPBACK_PORT"
register_backend_endpoint "MTProto" "${DISCOVERED[MTPROTO_BACKEND_HOST]}" "$MTPROTO_BACKEND_PORT"
register_backend_endpoint "WEB HTTP" "${DISCOVERED[WEB_HTTP_HOST]}" "$WEB_HTTP_PORT"
register_backend_endpoint "WEB TLS" "${DISCOVERED[WEB_TLS_HOST]}" "$WEB_TLS_PORT"
register_backend_endpoint "Selfmask backend" "${DISCOVERED[SELFSTEAL_BACKEND_HOST]}" "$SELFSTEAL_BACKEND_PORT"
register_backend_endpoint "Static backend" "${DISCOVERED[STATIC_BACKEND_HOST]}" "$STATIC_BACKEND_PORT"
if [[ -n "${HTTP_REDIRECT_DOMAINS//[[:space:]]/}" ]]; then
 register_backend_endpoint "ACME webroot" "${DISCOVERED[ACME_WEBROOT_HOST]}" "${DISCOVERED[ACME_WEBROOT_PORT]}"
fi

info "$(sd_msg "Current public HTTPS bind: $CURRENT_PUBLIC_HTTPS_PORT" "Текущий публичный HTTPS-порт: $CURRENT_PUBLIC_HTTPS_PORT")"
info "$(sd_msg "Target public HTTPS bind:  $PUBLIC_HTTPS_PORT" "Целевой публичный HTTPS-порт: $PUBLIC_HTTPS_PORT")"
info "$(sd_msg "Selected target port layout:" "Выбранная схема целевых портов:")"
for key in PUBLIC_HTTP_PORT PUBLIC_HTTPS_PORT XRAY_LOOPBACK_PORT MTPROTO_BACKEND_PORT WEB_TLS_PORT WEB_HTTP_PORT SELFSTEAL_BACKEND_PORT STATIC_BACKEND_PORT SELFSTEAL_PORT; do
 info "  $key=${!key}"
done

# Public binds remain unchanged unless an explicit target is configured.
# Changed internal and public target ports must be free before reload.
READY=1
for key in WEB_TLS_PORT SELFSTEAL_PORT; do
 current="${DISCOVERED[$key]}"
 target="${!key}"
 if [[ "$target" != "$current" ]] && ss -H -lnt "( sport = :$target )" 2>/dev/null | grep -q .; then
  warn "$(sd_msg "$key target port $target is occupied; the plan will remain pending." "Целевой порт $target для $key уже занят. План останется в состоянии ожидания.")"
  READY=0
 fi
done

# Public HTTPS port migration is opt-in. If the target differs, every
# existing listener on it is a blocker; do not rely on a failed HAProxy reload
# to discover that Xray or another process still owns the port.
if [[ "$PUBLIC_HTTPS_PORT" != "$CURRENT_PUBLIC_HTTPS_PORT" ]]; then
 target_listeners="$(ss -H -lnt "( sport = :$PUBLIC_HTTPS_PORT )" 2>/dev/null || true)"
 if [[ -n "$target_listeners" ]]; then
  warn "$(sd_msg "Requested public HTTPS port $PUBLIC_HTTPS_PORT is already occupied:" "Запрошенный публичный HTTPS-порт $PUBLIC_HTTPS_PORT уже занят:")"
  while IFS= read -r listener; do [[ -n "$listener" ]] && warn "  $listener"; done <<< "$target_listeners"
  READY=0
 fi
fi

if [[ "$XRAY_LISTENER_REQUIRED" == 1 ]]; then
 check_backend_listener "Xray" "$XRAY_LOOPBACK_HOST" "$XRAY_LOOPBACK_PORT" "${XRAY_LISTENER_PROCESS_HINT:-rw-core}" || READY=0
else
 warn "$(sd_msg "Xray listener validation is deferred (XRAY_LISTENER_REQUIRED=0); expected target is $XRAY_LOOPBACK_HOST:$XRAY_LOOPBACK_PORT." "Проверка listener Xray отложена (XRAY_LISTENER_REQUIRED=0). Ожидаемая цель: $XRAY_LOOPBACK_HOST:$XRAY_LOOPBACK_PORT.")"
fi
check_backend_listener "MTProto" "$MTPROTO_BACKEND_HOST" "$MTPROTO_BACKEND_PORT" "${MTPROTO_LISTENER_PROCESS_HINT:-edgeguardd}" || READY=0
check_backend_listener "WEB HTTP" "$WEB_HTTP_HOST" "$WEB_HTTP_PORT" "${WEB_HTTP_LISTENER_PROCESS_HINT:-edgeguardd}" || READY=0
check_backend_listener "MTProxyL Selfmask backend" "$SELFSTEAL_BACKEND_HOST" "$SELFSTEAL_BACKEND_PORT" "${SELFSTEAL_BACKEND_PROCESS_HINT:-${STATIC_LISTENER_PROCESS_HINT:-}}" || READY=0
check_backend_listener "MTProxyL static backend" "$STATIC_BACKEND_HOST" "$STATIC_BACKEND_PORT" "${STATIC_LISTENER_PROCESS_HINT:-}" || READY=0
if [[ -n "${HTTP_REDIRECT_DOMAINS//[[:space:]]/}" ]]; then
 check_backend_listener "ACME webroot" "${DISCOVERED[ACME_WEBROOT_HOST]}" "${DISCOVERED[ACME_WEBROOT_PORT]}" "${ACME_LISTENER_PROCESS_HINT:-}" || READY=0
fi

if (( READY == 0 )); then
 save_port_plan
 warn "$(sd_msg "Services are not ready for the selected ports. The active HAProxy config was NOT changed and was NOT reloaded." "Службы не готовы к работе на выбранных портах. Активная конфигурация HAProxy НЕ изменялась и НЕ перезагружалась.")"
 warn "$(sd_msg "Configure the backend services, then rerun: sudo ./install.sh --run --stage haproxy" "Настрой backend-службы, затем повтори запуск: sudo ./install.sh --run --stage haproxy")"
 exit 10
fi

tmp="$(mktemp "${config}.server-deployment.XXXXXX")"
# shellcheck disable=SC2317 # Invoked by EXIT trap.
# shellcheck disable=SC2329
cleanup(){ rm -f -- "$tmp" "${new_file:-}" "${restore_file:-}"; }
trap cleanup EXIT

python3 "$SD_ROOT/lib/haproxy_config.py" "$config" "$tmp" \
 --domains "$REMNAWAVE_SNI_DOMAINS" --web-domain "$WEB_DOMAIN" \
 --redirect-domains "$HTTP_REDIRECT_DOMAINS" \
 --acme-host "${DISCOVERED[ACME_WEBROOT_HOST]}" --acme-port "${DISCOVERED[ACME_WEBROOT_PORT]}" \
 --http-port "$PUBLIC_HTTP_PORT" --https-port "$PUBLIC_HTTPS_PORT" \
 --xray-host "$XRAY_LOOPBACK_HOST" --xray-port "$XRAY_LOOPBACK_PORT" \
 --xray-send-proxy "$XRAY_SEND_PROXY" \
 --mtproto-host "$MTPROTO_BACKEND_HOST" --mtproto-port "$MTPROTO_BACKEND_PORT" \
 --web-tls-host "$WEB_TLS_HOST" --web-tls-port "$WEB_TLS_PORT" \
 --web-http-host "$WEB_HTTP_HOST" --web-http-port "$WEB_HTTP_PORT" \
 --static-host "$STATIC_BACKEND_HOST" --static-port "$STATIC_BACKEND_PORT" \
 --selfsteal-backend-host "$SELFSTEAL_BACKEND_HOST" --selfsteal-backend-port "$SELFSTEAL_BACKEND_PORT" \
 --selfsteal-port "$SELFSTEAL_PORT" || die "$(sd_msg "Could not prepare HAProxy config candidate." "Не удалось подготовить проверочный вариант конфигурации HAProxy.")"

"$binary" -c -q -f "$tmp" || die "$(sd_msg "HAProxy rejected the proposed config; active config was not changed." "HAProxy отклонил предлагаемую конфигурацию. Активная конфигурация не изменена.")"
info "$(sd_msg "HAProxy candidate passed syntax validation." "Новый вариант конфигурации прошёл проверку синтаксиса HAProxy.")"

if cmp -s "$tmp" "$config"; then
 rm -f -- "$SD_PORT_PLAN_FILE"
 info "$(sd_msg "HAProxy config is already synchronized; no change or reload needed." "Конфигурация HAProxy уже актуальна. Изменения и перезагрузка не требуются.")"
 exit 0
fi

confirm_tty "$(sd_msg "Apply the selected port layout and Remnawave SNI routing to $config, then reload $service?" "Применить выбранную схему портов и маршрутизацию SNI Remnawave в $config, затем перезагрузить $service?")" || {
 info "$(sd_msg "HAProxy integration cancelled; active config was not changed." "Настройка HAProxy отменена. Активная конфигурация не изменена.")"
 exit 10
}

backup="${config}.before-server-deployment.$(date -u +%Y%m%dT%H%M%SZ).${BASHPID}"
cp -a -- "$config" "$backup"
chmod go-rwx "$backup" 2>/dev/null || true
new_file="${config}.server-deployment-new.$$"
restore_file="${config}.server-deployment-restore.$$"
install -m "$(stat -c '%a' "$config")" "$tmp" "$new_file"
chown --reference="$config" "$new_file"
mv -f -- "$new_file" "$config"

if systemctl reload "$service" && systemctl is-active --quiet "$service" &&
   haproxy_bind_ready "$PUBLIC_HTTP_PORT" && haproxy_bind_ready "$PUBLIC_HTTPS_PORT" &&
   haproxy_bind_ready "$WEB_TLS_PORT" && haproxy_bind_ready "$SELFSTEAL_PORT"; then
 rm -f -- "$SD_PORT_PLAN_FILE"
 info "$(sd_msg "HAProxy config updated and $service reloaded successfully." "Конфигурация HAProxy обновлена, служба $service успешно перезагружена.")"
 info "$(sd_msg "Backup: $backup" "Резервная копия: $backup")"
 exit 0
fi

err "$(sd_msg "HAProxy reload failed; restoring the previous config." "Не удалось перезагрузить HAProxy. Восстанавливается предыдущая конфигурация.")"
cp -a -- "$backup" "$restore_file"
mv -f -- "$restore_file" "$config"
if systemctl reload "$service"; then
 err "$(sd_msg "Previous config restored and reloaded. The deployment change was rolled back." "Предыдущая конфигурация восстановлена и применена. Изменение отменено.")"
else
 err "$(sd_msg "Previous config restored on disk, but reload also failed. Inspect $service immediately." "Предыдущая конфигурация восстановлена на диске, но повторная перезагрузка также завершилась ошибкой. Немедленно проверь $service.")"
fi
exit 1
