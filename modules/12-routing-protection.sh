#!/usr/bin/env bash
set -Eeuo pipefail

source "$SD_ROOT/lib/common.sh"
require_root

ZONE_FILE="${SD_RU_ZONE_FILE:-/etc/nftables.d/ru.zone}"
ZONE_DIR="$(dirname -- "$ZONE_FILE")"
STATE_ROOT="${STATE_DIR:-/var/lib/server-deployment}"
GENERATED_LIST="$STATE_ROOT/routing/generated/client-whitelist.txt"
PROTECTION_MANAGER="$SD_ROOT/lib/routing/protection_manager.py"
CLIENT_PROTECTION="$SD_ROOT/lib/routing/client_protection.py"
SERVER_GUARD="$SD_ROOT/lib/routing/server_guard.py"
NFT_GUARD="$SD_ROOT/lib/routing/nft_guard.py"
REMWAVE_API="$SD_ROOT/lib/remnawave_api.py"
API_STATE_FILE="${SD_REMNAWAVE_API_STATE_FILE:-$STATE_ROOT/remnawave/api.json}"
WHITELIST_API_STATE_FILE="${SD_CLIENT_WHITELIST_API_STATE_FILE:-$STATE_ROOT/remnawave/client-whitelist-api.json}"
EXTENDED_PLUS_JOURNAL="$SD_ROOT/lib/routing/extended_plus_journal.py"
JOURNAL_FILE="$STATE_ROOT/routing/extended-plus-journal.json"
RUN_ID=""
applied_components=()

_sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}

run_tty() {
  local component="$1" label="$2"
  shift 2
  local result
  [[ -n "$RUN_ID" ]] || die "Extended+ journal was not initialized before component apply."

  python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
    component-start "$RUN_ID" --component "$component" >/dev/null || {
      die "Could not record the start of $component in the Extended+ journal; no component apply was started."
    }

  if "$@" </dev/tty >/dev/tty 2>/dev/tty; then
    if python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
      component-success "$RUN_ID" --component "$component" >/dev/null; then
      applied_components+=("$component")
      return 0
    fi
    warn "The $component apply succeeded, but its journal update failed. Inspect the journal before retrying."
    exit 1
  else
    result=$?
    if ! python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
      component-fail "$RUN_ID" --component "$component" --exit-code "$result" \
      --error "$component apply command exited with status $result" --recovery-required >/dev/null; then
      warn "Could not persist the failed $component state; the journal may remain IN_PROGRESS."
    fi
    if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
      printf '\nОШИБКА: этап «%s» завершился с кодом %s.\n' "$label" "$result" >&2
    else
      printf '\nERROR: %s failed (exit %s).\n' "$label" "$result" >&2
    fi
    if (("${#applied_components[@]}" > 0)); then
      printf '%s: %s\n' "$(_sd_msg "Already applied successfully" "Уже успешно применено")" "${applied_components[*]}" >&2
      printf '%s\n' "$(_sd_msg "Review these components before retrying; this stage is not a cross-system transaction." "Перед повторным запуском проверь эти компоненты: этап не является транзакцией между разными системами.")" >&2
    fi
    exit "$result"
  fi
}

prepare_ru_zone() {
  local download backup_dir backup temp_file
  command -v curl >/dev/null 2>&1 || die "$(_sd_msg "curl is required to download the IPdeny ru.zone source." "Для загрузки списка IPdeny ru.zone требуется curl.")"
  [[ ! -L "$ZONE_FILE" ]] || die "$(_sd_msg "RU-zone target must not be a symlink: $ZONE_FILE" "Файл RU-zone не должен быть символической ссылкой: $ZONE_FILE")"
  install -d -m 0755 "$ZONE_DIR"
  temp_file="$(mktemp "$ZONE_DIR/.ru.zone.download.XXXXXX")"
  trap 'rm -f -- "$temp_file"' RETURN
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 180 \
    https://www.ipdeny.com/ipblocks/data/countries/ru.zone \
    -o "$temp_file" || die "$(_sd_msg "Could not download the IPdeny RU-zone snapshot." "Не удалось загрузить снимок RU-zone с IPdeny.")"

  PYTHONPATH="$SD_ROOT/lib" python3 - "$temp_file" <<'PY'
import sys
from routing.server_guard import load_ru_zone
zone = load_ru_zone(sys.argv[1])
print(
    "RU-zone validated: "
    f"{zone.raw_record_count} records, "
    f"{zone.unique_network_count} unique IPv4 networks, "
    f"SHA-256 {zone.sha256}"
)
PY

  if [[ -f "$ZONE_FILE" ]] && cmp -s -- "$temp_file" "$ZONE_FILE"; then
    chown root:root -- "$ZONE_FILE"
    chmod 0644 "$ZONE_FILE"
    info "$(_sd_msg "RU-zone snapshot is already current: $ZONE_FILE" "Копия RU-zone уже актуальна: $ZONE_FILE")"
    rm -f -- "$temp_file"
    trap - RETURN
    return 0
  fi

  if [[ -e "$ZONE_FILE" ]]; then
    [[ -f "$ZONE_FILE" ]] || die "$(_sd_msg "Existing RU-zone target is not a regular file: $ZONE_FILE" "Существующий файл RU-zone не является обычным файлом: $ZONE_FILE")"
    backup_dir="$STATE_ROOT/routing/backups/ru-zone"
    install -d -m 0700 "$backup_dir"
    chmod 0700 "$backup_dir"
    backup="$backup_dir/ru.zone.$(date -u +%Y%m%dT%H%M%SZ).bak"
    install -o root -g root -m 0600 "$ZONE_FILE" "$backup"
    info "$(_sd_msg "Previous RU-zone snapshot backed up to $backup" "Предыдущая копия RU-zone сохранена: $backup")"
  fi

  download="$ZONE_DIR/.ru.zone.install.$$"
  install -o root -g root -m 0644 "$temp_file" "$download"
  mv -f -- "$download" "$ZONE_FILE"
  chmod 0644 "$ZONE_FILE"
  info "$(_sd_msg "Validated RU-zone snapshot installed at $ZONE_FILE" "Проверенная копия RU-zone установлена: $ZONE_FILE")"
  rm -f -- "$temp_file"
  trap - RETURN
}

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  info "$(_sd_msg "Extended+ check-only mode: no DLC fetch, token setup, Panel write or firewall change." "Режим проверки Extended+: загрузка DLC, настройка токена, запись в Panel и изменение firewall не выполняются.")"
  python3 "$PROTECTION_MANAGER" status --ru-zone "$ZONE_FILE"
  exit 0
fi

if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
  die "$(_sd_msg "Extended+ Routing & Protection requires a controlling terminal; refusing headless setup." "Для настройки защиты Extended+ нужен интерактивный терминал. Запуск без терминала запрещён.")"
fi

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
cat <<'EOF'
Extended+ — маршрутизация и защита для одного зарубежного сервера

Этап подготовит закреплённый источник DLC и снимок RU-zone, соберёт Client
Whitelist, затем покажет предварительный план и отдельно предложит применить
три компонента:

  1. Client Whitelist — обновляет пять поддерживаемых Subscription Templates.
  2. Xray Server RU Guard — обновляет выбранный Config Profile Remnawave.
  3. nftables RU Guard — фильтрует новые IPv4-соединения в OUTPUT/FORWARD на всём хосте.

Область воздействия:
  - Выбранный Xray Config Profile влияет на весь трафик, использующий этот профиль;
    правила не ограничиваются одним inbound.
  - nftables Guard действует на весь хост, а не только на Xray или MTProxyL.
  - nftables Guard не управляет IPv6.
  - Перед применением каждого компонента требуется отдельно ввести APPLY;
    выполняются резервное копирование и проверка результата.
  - При ошибке более позднего этапа уже успешно применённые компоненты остаются включёнными.
EOF
else
cat <<'EOF'
Extended+ — Foreign Single Routing & Protection

This stage will prepare the pinned DLC source and RU-zone snapshot, build the
Client Whitelist, then preview and explicitly apply three components:

  1. Client Whitelist — updates the five supported Subscription Templates.
  2. Xray Server RU Guard — updates the selected Remnawave Config Profile.
  3. nftables RU Guard — host-wide IPv4 filtering for new OUTPUT/FORWARD traffic.

Important scope:
  - The selected Xray Config Profile affects all traffic that uses that profile;
    these rules are not restricted to one inbound.
  - nftables Guard is host-wide, not limited to Xray or MTProxyL.
  - nftables Guard does not manage IPv6.
  - Each apply has its own typed APPLY confirmation and backup/read-back checks.
  - If a later apply fails, earlier successful applies remain in place.
EOF
fi

printf '\n'
confirm "$(_sd_msg "I understand the host-wide nftables scope and want to prepare Extended+?" "Я понимаю, что nftables Guard действует на весь хост, и хочу продолжить настройку Extended+?")" || {
  info "$(_sd_msg "Extended+ Routing & Protection declined; no routing rules or Panel templates changed." "Настройка защиты Extended+ отменена; правила маршрутизации и шаблоны Panel не изменены.")"
  exit 10
}

prepare_ru_zone

info "$(_sd_msg "Preparing the manifest-pinned Domain List Community checkout." "Подготавливается закреплённая в манифесте копия Domain List Community.")"
python3 "$PROTECTION_MANAGER" prepare-dlc-stage --ru-zone "$ZONE_FILE" ||
  die "$(_sd_msg "Could not prepare the pinned Domain List Community source; nothing was applied. Fix the reported error, then rerun only this stage: --run --stage routing-protection" "Не удалось подготовить закреплённый источник Domain List Community; ничего не применялось. Устрани указанную ошибку и повтори только этот этап: --run --stage routing-protection")"

info "$(_sd_msg "Checking and building the Client Whitelist source artifact." "Проверка и сборка исходного артефакта Client Whitelist.")"
python3 "$PROTECTION_MANAGER" client-source-preview --ru-zone "$ZONE_FILE"
python3 "$PROTECTION_MANAGER" client-build --ru-zone "$ZONE_FILE" --output "$GENERATED_LIST"

info "$(_sd_msg "Validating the dedicated Client Whitelist API token created during the initial Panel authorization." "Проверка отдельного API-токена Client Whitelist, созданного при первоначальной авторизации в Panel.")"
python3 "$REMWAVE_API" status-client-whitelist --state-file "$WHITELIST_API_STATE_FILE" >/dev/null ||
  die "$(_sd_msg "Client Whitelist API token is missing or invalid; rerun Extended+ API setup from Manage server." "API-токен Client Whitelist отсутствует или недействителен. Повтори настройку API для Extended+ через меню управления сервером.")"

printf "\n"
printf "%s\n" "$(_sd_msg "Config Profiles returned by the local Remnawave Panel:" "Список Config Profiles из локальной панели Remnawave:")"
profile_output="$(python3 "$REMWAVE_API" list-config-profiles --state-file "$API_STATE_FILE")" ||
  die "$(_sd_msg "Could not retrieve Config Profiles from the local Remnawave Panel." "Не удалось получить Config Profiles из локальной панели Remnawave.")"
printf "%s\n" "$profile_output"

profile_count=$(printf '%s\n' "$profile_output" | awk '/^[[:space:]]*[0-9]+[.] / { count++ } END { print count+0 }')
(( profile_count > 0 )) || die "$(_sd_msg "The local Panel returned no selectable Config Profiles." "Локальная панель не вернула доступных для выбора Config Profiles.")"
if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  printf "\nВыбери Config Profile, который использует RemnaNode на ЭТОМ VPS.\n"
  printf "Не выбирай профиль, относящийся только к другому VPS.\n"
else
  printf "\nSelect the Config Profile active on the RemnaNode installed on THIS VPS.\n"
  printf "Do not select a profile belonging only to another VPS.\n"
fi
while true; do
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
    read -e -r -p "$(_ui_prompt_text "Номер Config Profile [1-$profile_count]: ")" profile_choice </dev/tty
  else
    read -e -r -p "$(_ui_prompt_text "Config Profile number [1-$profile_count]: ")" profile_choice </dev/tty
  fi
  [[ "$profile_choice" =~ ^[0-9]+$ ]] || { warn "$(_sd_msg "Enter a number from 1 to $profile_count." "Введи номер от 1 до $profile_count.")"; continue; }
  (( profile_choice >= 1 && profile_choice <= profile_count )) || { warn "$(_sd_msg "Enter a number from 1 to $profile_count." "Введи номер от 1 до $profile_count.")"; continue; }
  PROFILE_NAME=$(printf '%s\n' "$profile_output" | sed -n "s/^[[:space:]]*${profile_choice}[.] //p")
  [[ -n "$PROFILE_NAME" ]] || { warn "$(_sd_msg "The selected profile could not be resolved." "Не удалось определить выбранный профиль.")"; continue; }
  profile_confirm=""
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
    read -e -r -p "$(_ui_prompt_text "Подтверди, что '$PROFILE_NAME' активен на локальной RemnaNode. Введи точное слово YES: ")" profile_confirm </dev/tty
  else
    read -e -r -p "$(_ui_prompt_text "Confirm '$PROFILE_NAME' is active on the local RemnaNode. Type the exact word YES: ")" profile_confirm </dev/tty
  fi
  [[ "$profile_confirm" == "YES" ]] && break
  warn "$(_sd_msg "Profile selection was not confirmed; choose again." "Выбор профиля не подтверждён. Выбери его ещё раз.")"
done

info "$(_sd_msg "Single-server topology selected; VPS-A outbound selection is not required." "Выбрана топология одного сервера; выбирать исходящий узел VPS A не требуется.")"
info "$(_sd_msg "The optional VPS-A selector remains available for a separate cascade deployment." "Выбор VPS A остаётся доступен для отдельного каскадного развёртывания.")"

info "$(_sd_msg "Previewing all three components before any live apply." "Выполняется предварительная проверка всех трёх компонентов до внесения изменений.")"
python3 "$CLIENT_PROTECTION" install-preview --expanded-list "$GENERATED_LIST"
python3 "$SERVER_GUARD" preview --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"
python3 "$NFT_GUARD" preview --ru-zone "$ZONE_FILE"

printf '\n%s\n' "$(_sd_msg "All previews passed. Each apply below asks for the exact word APPLY." "Все предварительные проверки пройдены. Для каждого применения ниже потребуется ввести точное слово APPLY.")"

RUN_ID="$(python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" begin --profile "$PROFILE_NAME" --owner-pid "$$")" || \
  die "Could not initialize the durable Extended+ execution journal; no component apply was started."
info "$(_sd_msg "Extended+ execution journal initialized: $JOURNAL_FILE" "Журнал выполнения Extended+ инициализирован: $JOURNAL_FILE")"

run_tty "Client Whitelist" "$(_sd_msg "Client Whitelist apply" "Применение Client Whitelist")" \
  python3 "$CLIENT_PROTECTION" install-enable --expanded-list "$GENERATED_LIST"

run_tty "Xray Server Guard" "$(_sd_msg "Xray Server Guard apply" "Применение Xray Server Guard")" \
  python3 "$SERVER_GUARD" apply --profile-name "$PROFILE_NAME" --ru-zone "$ZONE_FILE"

run_tty "nftables Guard" "$(_sd_msg "nftables Guard apply" "Применение nftables Guard")" \
  python3 "$NFT_GUARD" apply --ru-zone "$ZONE_FILE"

python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" finish "$RUN_ID" >/dev/null || \
  die "All three component applies returned success, but the Extended+ journal could not be finalized. Inspect the journal before retrying."

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
cat <<'EOF'

Защита Extended+ успешно применена.

Следующие действия:
  - Перезапусти локальную RemnaNode, чтобы загрузить обновлённый Xray Config Profile.
  - Проверь реальный исходящий трафик клиента и блокировку RU-направлений.
  - Проверь сохранение правил nftables после перезагрузки; отдельно проверь IPv4 и IPv6.
EOF
else
cat <<'EOF'

Extended+ Routing & Protection applied successfully.

Next actions:
  - Redeploy/restart the local RemnaNode so the updated Xray Config Profile is loaded.
  - Verify the actual client egress and RU blocking behavior.
  - Confirm nftables persistence after a reboot and test both IPv4 and IPv6 policy.
EOF
fi
info "$(_sd_msg "Applied components successfully." "Компоненты успешно применены.")"

printf '\n'
if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  read -e -r -p "$(_ui_prompt_text "Включить автоматическое обновление источников маршрутизации? По умолчанию — раз в неделю. Panel и firewall этим обновлением не изменяются. [y/N]: ")" auto_update_answer </dev/tty
else
  read -e -r -p "$(_ui_prompt_text "Enable automatic routing source refresh? Default is weekly. Panel and firewall are never changed by this updater. [y/N]: ")" auto_update_answer </dev/tty
fi
case "$auto_update_answer" in
  y|Y|yes|YES)
    if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
      printf '%s\n' '  1. Еженедельно — рекомендуется' '  2. Ежедневно'
      read -e -r -p "$(_ui_prompt_text "Периодичность [1/2]: ")" auto_update_schedule </dev/tty
    else
      printf '%s\n' '  1. Weekly - recommended' '  2. Daily'
      read -e -r -p "$(_ui_prompt_text "Schedule [1/2]: ")" auto_update_schedule </dev/tty
    fi
    case "$auto_update_schedule" in
      2) auto_update_schedule=daily ;;
      *) auto_update_schedule=weekly ;;
    esac
    if STATE_DIR="$STATE_ROOT" SD_RU_ZONE_FILE="$ZONE_FILE" python3 "$SD_ROOT/lib/routing/source_auto_update.py" configure --enable --schedule "$auto_update_schedule"; then
      info "$(_sd_msg "Routing source auto-update enabled ($auto_update_schedule)." "Автоматическое обновление источников включено ($auto_update_schedule).")"
    else
      warn "$(_sd_msg "Could not enable the source auto-update timer. Extended+ remains installed; enable it later from Manage → Routing." "Не удалось включить таймер автообновления источников. Extended+ остаётся установленным; включи обновление позже через меню управления → Маршрутизация.")"
    fi
    ;;
  *)
    if [[ -n "$auto_update_answer" && "$auto_update_answer" != "n" && "$auto_update_answer" != "N" && "$auto_update_answer" != "no" && "$auto_update_answer" != "NO" ]]; then
      warn "$(_sd_msg "Unrecognized response; use y or n. Auto-update will be explicitly disabled." "Ответ не распознан. Используй y или n. Автообновление будет явно выключено.")"
    fi
    if STATE_DIR="$STATE_ROOT" SD_RU_ZONE_FILE="$ZONE_FILE" python3 "$SD_ROOT/lib/routing/source_auto_update.py" configure --disable; then
      info "$(_sd_msg "Routing source auto-update is disabled. Enable it later from Manage → Routing." "Автоматическое обновление источников оставлено выключенным. Его можно включить позже через меню управления → Маршрутизация.")"
    else
      warn "$(_sd_msg "Could not verify scheduler disable. The updater config guard is disabled; existing units were preserved. Inspect ownership before retrying." "Не удалось подтвердить отключение таймера. Конфигурация обновления выключена; существующие units сохранены. Перед повтором проверь ownership.")"
    fi
    ;;
esac
