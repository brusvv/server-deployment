#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
load_config
source "$SD_ROOT/lib/port-discovery.sh"
require_root

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
 info "$(sd_msg "MANUAL HAND-OFF: this stage only describes the required Remnawave Config Profile changes; it does not configure or verify them." "РУЧНОЙ ЭТАП: этот модуль только описывает необходимые изменения Config Profile Remnawave; он не настраивает и не проверяет их автоматически.")"
 exit 0
fi

if [[ -f "$SD_PORT_PLAN_FILE" && ! -L "$SD_PORT_PLAN_FILE" ]]; then
 load_port_plan
 info "$(sd_msg "Using the pending HAProxy port plan as the Xray target." "Для Xray используется ожидающий применения план портов HAProxy.")"
fi

printf '%s\n' "$(sd_msg "Target Xray inbound: $XRAY_LOOPBACK_HOST:$XRAY_LOOPBACK_PORT" "Целевой inbound Xray: $XRAY_LOOPBACK_HOST:$XRAY_LOOPBACK_PORT")"
printf '%s\n' "$(sd_msg "Expected fallback socket: $NGINX_SOCKET" "Ожидаемый fallback socket: $NGINX_SOCKET")"
if [[ -S "$NGINX_SOCKET" ]]; then
 info "$(sd_msg "Fallback socket exists" "Fallback socket существует.")"
else
 warn "$(sd_msg "Fallback socket not found; eGamesAPI may not be installed yet." "Fallback socket не найден. Возможно, eGamesAPI ещё не установлен.")"
fi
print_guidance() {
 local line style
 while IFS= read -r line || [[ -n "$line" ]]; do
  if [[ -z "$line" ]]; then printf '\n'; continue; fi
  style=""
  case "$line" in
   "HAProxy "*|"В выбранном Config Profile"*|"После добавления inbound"*|"Затем открой"*|"Все существующие публичные Host"*|"Пока оставь"*|"Финальное переключение"*|"Не включай acceptProxyProtocol"*|"На этапе ручной подготовки"*|"Этот этап не изменяет"*) style="1;36" ;;
   "- "*) style="1;32" ;;
   "Не "*|"не меняй "*|"не включай "*|"не переназначай "*|"НЕ "*) style="1;33" ;;
  esac
  if [[ -n "$style" ]]; then
   _ui_color "$style" "$line"; printf '\n'
  else
   printf '%s\n' "$line"
  fi
 done
}

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
print_guidance <<'EOF'
HAProxy должен занять публичный TCP/443 только после контролируемого переключения.
После передачи этого порта HAProxy старый публичный inbound Xray не должен
продолжать прослушивать 0.0.0.0:443.

Установка MTProxyL/Telemt и встроенного HAProxy не требует заранее созданного
loopback inbound. Для включения SNI-маршрута позднее обязательно подготовь
выделенный inbound 127.0.0.1:1443 и перезапусти Node. Если его пока нет,
установщик подготовит MTProxyL, но оставит SNI bootstrap выключенным.

В выбранном Config Profile Remnawave (сейчас используется профиль StealConfig)
добавь второй inbound со следующими параметрами:
- уникальный tag, например Steal-Haproxy;
- listen=127.0.0.1 и port=1443 (либо значения XRAY_LOOPBACK_HOST/XRAY_LOOPBACK_PORT);
- протокол VLESS и та же транспортная конфигурация и параметры REALITY, что у
  текущего inbound Steal;
- тот же fallback REALITY: /dev/shm/nginx.sock и xver=1;
- установи streamSettings.sockopt.acceptProxyProtocol=true только для этого
  выделенного inbound. Временный SNI bootstrap от HAProxy отправляет PROXY v1.
- примени Config Profile к нужной локальной Node и перезапусти/переразвёрни её;
- не меняй вручную XRAY_SEND_PROXY и
  XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED в services.env. Менеджер bootstrap
  создаёт резервную копию services.env и включает оба флага только после того,
  как оператор явно подтвердит готовность вводом READY;
- никогда не включай acceptProxyProtocol на существующем публичном inbound :443.

Не добавляй статические UUID пользователей в settings.clients. Список VLESS-клиентов
ведёт Remnawave: в Config Profile массив clients может быть пустым, а итоговая
конфигурация Node наполняется на основе пользователей и выданных им доступов.

После добавления inbound включи его в настройках Node:
Nodes → Management → карточка Node → Core Configuration.
Существующий inbound Steal при этом оставь включённым.

Затем открой каждый Internal Squad, который сейчас предоставляет доступ к Steal,
и включи Steal-Haproxy в тех же группах. Это позволит выдавать тем же пользователям
доступ через loopback inbound. Пока НЕ создавай публичный Host для Steal-Haproxy
и не переназначай на него существующий Host. Без привязанного Host новый inbound
не публикуется как клиентская точка подключения. Порт 1443 не должен появиться
в публичной Host/подписке.

Все существующие публичные Host оставь привязанными к Steal, пока он обслуживает
публичный :443. Перед будущим переключением зафиксируй их Address, видимость,
Remark, SNI, fingerprint, flow и прочие Advanced Options. Только после того,
как HAProxy успешно займёт публичный :443, переназначь каждый нужный публичный
Host с Steal на Steal-Haproxy и явно укажи внешний Port=443.
Обычно Host наследует порт inbound; если не изменить его вручную, наружу может
попасть внутренний порт 1443. Сохрани публичный Address/SNI и остальные клиентские
параметры. На этапе bootstrap Host менять нельзя.

Пока оставь существующий публичный inbound на :443 без изменений. Примени профиль
и перезапусти/переразвёрни Node. Убедись, что Node остаётся Online, исходный
публичный inbound работает, а новый loopback listener действительно запущен.
Затем проверь реальный клиентский трафик через bootstrap-вход MTProxyL/HAProxy
(24443), при этом HAProxy должен отправлять PROXY protocol. Только после этого
можно планировать удаление старого публичного inbound.

Финальное переключение :443 — отдельный этап. Только тогда отключи или удали
старый публичный inbound :443, оставив loopback inbound. Перезапусти Node,
убедись, что порт :443 освободился, и только после этого запускай этап HAProxy
с HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443.

Не включай acceptProxyProtocol на исходном публичном inbound, пока клиенты
подключаются к нему напрямую: прямые подключения не отправляют PROXY-заголовок.

На этапе ручной подготовки Xray оставь XRAY_SEND_PROXY и
XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED в безопасном состоянии 0. Не редактируй
эти флаги вручную. Менеджер SNI lifecycle создаёт резервную копию services.env
и меняет оба значения на 1 только после ввода READY. Это подтверждает, что
acceptProxyProtocol=true сохранён на loopback inbound и Node уже загрузила
обновлённый профиль. При ошибке менеджер восстанавливает прежние значения.

Этот этап не изменяет Config Profile, Node или Host в Remnawave.
Автоматическое изменение Remnawave пока отключено: сначала необходимо закрепить
и проверить OpenAPI-схему установленной Panel, выбор профиля, идентификатор
inbound и формат запроса обновления.
EOF
else
print_guidance <<'EOF'
HAProxy must own public TCP/443 only after the guarded cutover. Do not leave the
public Xray inbound bound to 0.0.0.0:443 once HAProxy takes that port.

In the selected Remnawave Config Profile (currently observed profile name:
StealConfig), add a second inbound with:
- unique tag, for example Steal-Haproxy;
- listen=127.0.0.1 and port=1443 (or XRAY_LOOPBACK_HOST/XRAY_LOOPBACK_PORT);
- protocol VLESS, the same transport and REALITY structure/security values as
  the current Steal inbound;
- the same REALITY fallback target /dev/shm/nginx.sock and xver=1;
- set streamSettings.sockopt.acceptProxyProtocol=true on this dedicated
  inbound only. The temporary HAProxy SNI bootstrap always sends PROXY v1.
- apply the Config Profile to the intended local Node and restart/redeploy it.
- do not manually change XRAY_SEND_PROXY or
  XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED in services.env. The combined
  bootstrap manager backs up services.env and sets both flags only after
  the operator's typed READY attestation.
- Never enable acceptProxyProtocol on the existing public :443 inbound.

Do not copy static user UUIDs into settings.clients. Remnawave manages the VLESS
client list; the Config Profile may contain an empty clients array and the Node's
effective config is populated by Panel/user access state. After adding the inbound,
enable it on the Node under Nodes -> Management -> Node Card -> Core Configuration,
keeping the existing Steal inbound enabled as well.

Then edit every Internal Squad that currently grants access to Steal and enable
Steal-Haproxy in the same squad(s). This lets the same users be provisioned on
the loopback inbound. Do NOT create or repoint a public Host to Steal-Haproxy yet.
Without a Host linked to it, the additional inbound is not published as a client
endpoint; in particular, no Host/subscription must expose port 1443.

Keep all existing public Host(s) bound to Steal while it is still serving public
:443. Record their Address, visibility, Remark, SNI, fingerprint, flow and other
Advanced Options before the later switch. At final cutover, after HAProxy has
successfully taken public :443, repoint each applicable public Host from Steal
to Steal-Haproxy and explicitly set the Host's external Port back to 443.
A Host normally inherits the inbound port, so leaving the inherited value would
publish the internal port 1443. Preserve the public Address/SNI and other
intended client-facing overrides. Do not perform this Host change during the
bootstrap phase.

Keep the existing public inbound on :443 unchanged for now. Apply/redeploy the
Node, then prove that both the original public inbound and the new loopback
listener are active and that the Node remains Online. Test actual client traffic
through the MTProxyL/HAProxy bootstrap listener (24443) with HAProxy sending
PROXY protocol before removing the old public inbound.

Only during the final 443 cutover remove or disable the old public :443 inbound
and keep the loopback inbound. Restart/redeploy the Node, verify :443 is now
free, then run the HAProxy stage with HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443.
Do not enable acceptProxyProtocol on the original public listener while clients
connect directly to it: direct clients do not send a PROXY header.

Keep XRAY_SEND_PROXY and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED at their safe
default 0 during manual Xray preparation. Do not edit these flags directly.
The SNI lifecycle manager backs up services.env and sets both to 1 only after
the operator types READY to attest that acceptProxyProtocol=true is saved on
the loopback inbound and the Node has loaded the updated profile. On failure
it restores the original flag values.

No Remnawave profile, Node or Host is changed by this helper.
Automatic Remnawave mutation remains disabled until the installed Panel's
OpenAPI schema, profile selection, inbound identifier and update payload are
pinned and tested.
EOF
fi
has_controlling_tty() {
 local tty_fd
 # -r/-w on the /dev/tty device node only checks filesystem permissions.
 # Open it to prove this process actually has a controlling terminal.
 if ! { exec {tty_fd}<>/dev/tty; } 2>/dev/null; then
  return 1
 fi
 if [[ ! -t "$tty_fd" ]]; then
  exec {tty_fd}>&-
  return 1
 fi
 exec {tty_fd}>&-
 return 0
}

api_state_file="${SD_REMNAWAVE_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json}"
if has_controlling_tty && \
   python3 "$SD_ROOT/lib/remnawave_api.py" status --state-file "$api_state_file" >/dev/null 2>&1; then
 info "$(sd_msg "A read-only Config Profile inspection is available. Select the profile by number." "Доступна проверка Config Profile только для чтения. Выбери профиль по номеру.")"
 if python3 "$SD_ROOT/lib/remnawave_api.py" inspect-config-profile \
     --state-file "$api_state_file" \
     --loopback-host "$XRAY_LOOPBACK_HOST" \
     --loopback-port "$XRAY_LOOPBACK_PORT" </dev/tty >/dev/tty 2>&1; then
  info "$(sd_msg "Config Profile settings passed the read-only loopback/PROXY-protocol check." "Настройки Config Profile прошли read-only проверку loopback и PROXY protocol.")"
 else
  inspect_result=$?
  if (( inspect_result == 2 )); then
   warn "$(sd_msg "Selected Config Profile does not yet satisfy the loopback/PROXY-protocol requirements." "Выбранный Config Profile пока не соответствует требованиям loopback/PROXY protocol.")"
  else
   info "$(sd_msg "Config Profile inspection was skipped or unavailable; manual verification is still required." "Проверка Config Profile пропущена или недоступна; ручная проверка всё равно обязательна.")"
  fi
 fi
else
 info "$(sd_msg "Config Profile API token is not configured; skipping optional read-only Panel inspection." "API-токен Config Profile не настроен; дополнительная read-only проверка Panel пропущена.")"
fi

warn "$(sd_msg "MANUAL RUNTIME HAND-OFF REQUIRED: this stage never changes the Config Profile. Even after a read-only configuration PASS, redeploy the Node and independently verify the loopback listener before enabling HAProxy." "ТРЕБУЕТСЯ РУЧНАЯ ПРОВЕРКА RUNTIME: этот этап не изменяет Config Profile. Даже после read-only PASS необходимо перезапустить Node и отдельно проверить loopback listener до включения HAProxy.")"
exit 12
