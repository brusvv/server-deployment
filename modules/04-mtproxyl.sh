#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
source "$SD_ROOT/lib/ingress/provider-stage-guard.sh"
load_config
sd_require_ingress_provider_stage mtproxyl
require_root

assert_bootstrap_ports_safe() {
 local port output
 command -v ss >/dev/null 2>&1 || die "$(sd_msg "ss (iproute2) is required to verify port ownership before MTProxyL installer hand-off." "Для проверки портов перед запуском установщика MTProxyL требуется ss (пакет iproute2).")"
 # HTTP-01 and the generated MTProxyL HTTP frontend need a free public :80.
 port="${PUBLIC_HTTP_PORT:-80}"
 [[ "$port" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "Invalid configured public HTTP port: $port" "Указан некорректный публичный HTTP-порт: $port")"
 (( 10#$port >= 1 && 10#$port <= 65535 )) || die "$(sd_msg "Configured public HTTP port is out of range: $port" "Указанный публичный HTTP-порт вне допустимого диапазона: $port")"
 output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
  die "$(sd_msg "Could not inspect TCP port $port; refusing MTProxyL installer hand-off." "Не удалось проверить TCP-порт $port. Запуск установщика MTProxyL отменён.")"
 [[ -z "$output" ]] ||
  die "$(sd_msg "Public HTTP port $port is already occupied. MTProxyL may activate its HTTP-01 frontend; stop here and resolve the conflict. Existing listeners are never stopped by this stage." "Публичный HTTP-порт $port уже занят. MTProxyL может включить фронтенд HTTP-01. Остановись и устрани конфликт. Этот этап никогда не останавливает существующие listener.")"

 port="${MTPROXYL_BOOTSTRAP_PORT:-}"
 [[ "$port" =~ ^[0-9]{1,5}$ ]] ||
  die "$(sd_msg "Set MTPROXYL_BOOTSTRAP_PORT to an unused temporary TCP port (for example 24443) before running the MTProxyL installer." "Перед запуском установщика MTProxyL укажи свободный временный TCP-порт в MTPROXYL_BOOTSTRAP_PORT, например 24443.")"
 (( 10#$port >= 1024 && 10#$port <= 65535 )) ||
  die "$(sd_msg "MTPROXYL_BOOTSTRAP_PORT must be between 1024 and 65535." "MTPROXYL_BOOTSTRAP_PORT должен быть в диапазоне 1024–65535.")"
 [[ "$port" != "443" && "$port" != "80" ]] ||
  die "$(sd_msg "The MTProxyL bootstrap port must not be public HTTP/HTTPS port 80 or 443." "Порт bootstrap MTProxyL не должен совпадать с публичным HTTP/HTTPS-портом 80 или 443.")"
 output="$(ss -H -lnt "( sport = :$port )" 2>/dev/null)" ||
  die "$(sd_msg "Could not inspect bootstrap TCP port $port; refusing MTProxyL installer hand-off." "Не удалось проверить временный TCP-порт $port. Запуск установщика MTProxyL отменён.")"
 [[ -z "$output" ]] ||
  die "$(sd_msg "MTProxyL bootstrap port $port is already occupied. Choose another port; refusing to start the third-party installer." "Порт bootstrap MTProxyL $port уже занят. Выбери другой порт. Запуск стороннего установщика запрещён.")"

 # Xray is expected to continue owning public :443 while the MTProxyL frontend
 # is first prepared on the separate bootstrap port.
 output="$(ss -H -lntp "( sport = :443 )" 2>/dev/null || true)"
 if [[ -n "$output" ]]; then
  warn "$(sd_msg "Public TCP/443 is occupied; this is allowed during bootstrap. Keep its current owner running." "Публичный TCP/443 уже занят. На этапе bootstrap это допустимо; не останавливай текущий процесс-владелец порта.")"
  while IFS= read -r listener; do [[ -n "$listener" ]] && warn "  $listener"; done <<< "$output"
 fi
}

# --check / --dry-run must never start an operator-supplied third-party installer.
# The initial bootstrap deliberately uses WEB_ENABLED=false; the WEB + Selfmask
# shared-layout readiness checker is reserved for the later public :443 cutover.
if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
  warn "$(sd_msg "MTPROXYL_INSTALLER_LOCAL is not set; optional proxy-stack installer preflight was skipped." "MTPROXYL_INSTALLER_LOCAL не задан. Предварительная проверка необязательного этапа прокси пропущена.")"
  exit 10
 fi
 [[ "$MTPROXYL_INSTALLER_LOCAL" == "$SD_ROOT/scripts/mtproxyl-bootstrap-wrapper.sh" ]] || die "$(sd_msg "Only the repository's reviewed MTProxyL bootstrap wrapper is accepted." "Допускается только проверенный bootstrap-wrapper MTProxyL из репозитория.")"
 [[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]] || die "$(sd_msg "Reviewed bootstrap wrapper must be a regular, non-symlink file." "Установщик должен быть обычным файлом, а не символической ссылкой.")"
 bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "$(sd_msg "Reviewed MTProxyL bootstrap wrapper failed Bash syntax validation." "Установщик MTProxyL не прошёл проверку синтаксиса Bash.")"
 bash "$MTPROXYL_INSTALLER_LOCAL" --check
 info "$(sd_msg "Read-only MTProxyL bootstrap preflight complete; no installer or service was started." "Предварительная проверка MTProxyL bootstrap завершена. Установщик и службы не запускались.")"
 exit 0
fi
# Keep the bootstrap port deterministic when the optional setting is absent.
MTPROXYL_BOOTSTRAP_PORT="${MTPROXYL_BOOTSTRAP_PORT:-24443}"
export MTPROXYL_BOOTSTRAP_PORT
bootstrap_port="$MTPROXYL_BOOTSTRAP_PORT"
if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
 warn "$(sd_msg "Set MTPROXYL_INSTALLER_LOCAL to enable this optional hand-off." "Чтобы включить этот необязательный этап, задай MTPROXYL_INSTALLER_LOCAL.")"; exit 10
fi
[[ "$MTPROXYL_INSTALLER_LOCAL" == "$SD_ROOT/scripts/mtproxyl-bootstrap-wrapper.sh" ]] || die "$(sd_msg "Only the repository's reviewed MTProxyL bootstrap wrapper is accepted." "Допускается только проверенный bootstrap-wrapper MTProxyL из репозитория.")"
[[ -f "$MTPROXYL_INSTALLER_LOCAL" && ! -L "$MTPROXYL_INSTALLER_LOCAL" ]]
bash -n "$MTPROXYL_INSTALLER_LOCAL" || die "$(sd_msg "Reviewed MTProxyL bootstrap wrapper failed Bash syntax validation." "Закреплённый wrapper MTProxyL не прошёл проверку синтаксиса Bash.")"

assert_bootstrap_ports_safe
if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
cat <<EOF
Передача управления установщику MTProxyL. Перед запуском закрепи и проверь локальную копию установщика.
Используй временный MTProto PROXY_PORT=${bootstrap_port}. На этом этапе WEB остаётся выключенным: проверенная схема shared WEB MTProxyL требует публичный TCP/443.
MTProxyL устанавливает движок Telemt и встроенный компонент HAProxy/Selfmask. Затем Server Deployment включает штатный режим пользовательской конфигурации MTProxyL и добавляет только временный SNI listener на TCP/24444.
Существующий публичный Xray :443 не переносится и не изменяется.
EOF
else
cat <<EOF
MTProxyL bootstrap hand-off. Pin and review the local installer before execution.
Use temporary MTProto PROXY_PORT=$bootstrap_port; WEB stays disabled during this phase because the reviewed MTProxyL shared-WEB topology requires public TCP/443.
MTProxyL installs the Telemt engine and embedded HAProxy/Selfmask holder. Server Deployment then enables MTProxyL's native custom-config mode and adds only the temporary SNI listener on TCP/24444.
The existing Xray public :443 is not moved or modified.
EOF
fi
if confirm "$(sd_msg "Run reviewed local MTProxyL installer?" "Запустить проверенный локальный установщик MTProxyL?")"; then
 if ! ( : > /dev/tty ) 2>/dev/null; then die "$(sd_msg "The local MTProxyL installer requires a controlling TTY; refusing to persist potentially sensitive installer output in logs." "Локальному установщику MTProxyL требуется управляющий терминал. Запуск без TTY запрещён, чтобы чувствительный вывод не попал в журналы.")"; fi
 # Do not contact GitHub or ask for a version until the operator has confirmed
 # this optional stage. Declining must remain an offline, clean optional skip.
 selected_version="$(python3 "$SD_ROOT/scripts/mtproxyl_release_discovery.py" --choose)" || {
  status=$?
  [[ "$status" == 10 ]] && exit 10
  die "$(sd_msg "MTProxyL release discovery or version selection failed." "Не удалось получить релизы MTProxyL или выбрать версию.")"
 }
 # The wrapper resolves the selected stable release commit and archive digest dynamically.
 export MTPROXYL_VERSION="$selected_version"
 info "$(sd_msg "MTProxyL installer output is sent directly to the terminal and is not written to the run log." "Вывод установщика MTProxyL направляется напрямую в терминал и не записывается в журнал запуска.")"
 if bash "$MTPROXYL_INSTALLER_LOCAL" > /dev/tty 2>&1; then
  info "$(sd_msg "MTProxyL installer completed; interactive output was not persisted." "Установщик MTProxyL завершил работу. Его интерактивный вывод не сохранялся.")"
 else
  status=$?
  err "$(sd_msg "MTProxyL installer failed with exit code $status; review terminal output (not stored in the run log)." "Установщик MTProxyL завершился с кодом $status. Проверь вывод в терминале: в журнал запуска он не сохранялся.")"
  if (( status == 10 )); then exit 11; fi
  exit "$status"
 fi
else
 exit 10
fi
