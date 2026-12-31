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
HOST_BINDING_CLI="$SD_ROOT/lib/routing/whitelist/host_binding_cli.py"
SERVER_GUARD="$SD_ROOT/lib/routing/server_guard.py"
NFT_GUARD="$SD_ROOT/lib/routing/nft_guard.py"
PROFILE_SELECTOR="$SD_ROOT/lib/routing/profile_selector.py"
SOURCE_UPDATE="$SD_ROOT/lib/routing/source_auto_update.py"
IPV6_ZONE_FILE="${SD_RU_IPV6_ZONE_FILE:-/etc/nftables.d/ru6.zone}"
REMWAVE_API="$SD_ROOT/lib/remnawave_api.py"
API_STATE_FILE="${SD_REMNAWAVE_API_STATE_FILE:-$STATE_ROOT/remnawave/api.json}"
WHITELIST_API_STATE_FILE="${SD_CLIENT_WHITELIST_API_STATE_FILE:-$API_STATE_FILE}"
EXTENDED_PLUS_JOURNAL="$SD_ROOT/lib/routing/extended_plus_journal.py"
INSTALLER_JOURNAL_CLI="$SD_ROOT/lib/installer_execution_journal_cli.py"
JOURNAL_FILE="$STATE_ROOT/routing/extended-plus-journal.json"
RUN_ID=""
stage_mutation_started=0
applied_components=()

# Cancellation is harmless only before the first local or remote mutation.
# Once preparation starts, preserve a fail-closed result for the outer installer.
exit_on_interrupt() {
  if (( stage_mutation_started != 0 )); then
    warn "Interrupted after routing preparation started; the result may be partial. Inspect the Extended+ journal before retrying."
    exit 11
  fi
  exit 130
}

exit_on_exit() {
  local result=$?
  trap - EXIT
  if (( stage_mutation_started != 0 )) && (( result == 10 || result == 130 )); then
    warn "Routing preparation or apply had already started; converting cancellation to a fail-closed result (11)."
    exit 11
  fi
  exit "$result"
}

trap 'exit_on_exit' EXIT
trap 'exit_on_interrupt' INT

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
    printf '%s\n  python3 %s --journal %s resolve-recovery %s --note "..."\n' \
      "$(_sd_msg "A new run stays blocked until you check all recorded components and record the result:" "Новый запуск заблокирован, пока ты не проверишь все записанные компоненты и не зафиксируешь результат:")" \
      "$EXTENDED_PLUS_JOURNAL" "$JOURNAL_FILE" "$RUN_ID" >&2
    # The Extended+ journal is now RECOVERY_REQUIRED. Do not propagate an inner
    # skip/cancel code (notably 10) to the outer installer: it would falsely
    # classify the entire routing stage as NO_CHANGE after earlier applies.
    exit 11
  fi
}

run_host_binding() {
  local result_file result=0 outcome="" backup="" line failure_code
  local -a backup_args=()
  [[ -n "$RUN_ID" ]] || die "Extended+ journal was not initialized before Host binding."

  result_file="$(mktemp "$STATE_ROOT/routing/.host-binding-result-$RUN_ID.XXXXXX")"
  chmod 0600 "$result_file"
  printf 'outcome=UNKNOWN\n' > "$result_file"
  python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
    component-start "$RUN_ID" --component "Xray Host Binding" --capture-path "$result_file" >/dev/null || {
      rm -f -- "$result_file"
      die "Could not record Xray Host Binding start; no Panel apply was started."
    }

  if python3 "$HOST_BINDING_CLI" apply --config-profile-uuid "$PROFILE_UUID" \
      --result-file "$result_file" </dev/tty >/dev/tty 2>/dev/tty; then
    result=0
  else
    result=$?
  fi
  while IFS= read -r line; do
    case "$line" in
      outcome=*) outcome="${line#outcome=}" ;;
      backup=*) backup="${line#backup=}" ;;
    esac
  done < "$result_file"

  if (( result == 0 )) && [[ "$outcome" == APPLIED || "$outcome" == NO_CHANGE ]]; then
    if [[ -n "$backup" ]]; then backup_args=(--backup-path "$backup" --backup-role pre_apply); fi
    python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
      component-success "$RUN_ID" --component "Xray Host Binding" "${backup_args[@]}" >/dev/null || \
      die "Host Binding succeeded, but its Extended+ journal result could not be persisted."
    rm -f -- "$result_file"
    applied_components+=("Xray Host Binding")
    return 0
  fi

  failure_code="$result"
  (( failure_code != 0 )) || failure_code=1
  if [[ -n "$backup" ]]; then backup_args=(--backup-path "$backup" --backup-role recovery); fi
  case "$outcome" in
    NO_CHANGE|CANCELLED|ROLLED_BACK)
      python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
        component-fail "$RUN_ID" --component "Xray Host Binding" --exit-code "$failure_code" \
        --error "Host Binding apply ended with $outcome; no unresolved Panel mutation was reported" \
        "${backup_args[@]}" >/dev/null || die "Could not persist the Host Binding failure result."
      rm -f -- "$result_file"
      ;;
    *)
      python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" \
        component-fail "$RUN_ID" --component "Xray Host Binding" --exit-code "$failure_code" \
        --error "Host Binding apply outcome is $outcome; inspect its recovery backup and Panel read-back" \
        --recovery-required "${backup_args[@]}" >/dev/null || die "Could not persist Host Binding recovery-required state."
      printf '%s\n  python3 %s --journal %s resolve-recovery %s --note "..."\n' \
        "$(_sd_msg "Host Binding outcome is uncertain; inspect the Panel and recovery backup before retrying:" "Результат Host Binding не подтверждён; перед повтором проверь Panel и резервную копию:")" \
        "$EXTENDED_PLUS_JOURNAL" "$JOURNAL_FILE" "$RUN_ID" >&2
      # Keep the private result file: capture_path remains in the journal so
      # an operator can inspect the last known outcome and recovery backup.
      ;;
  esac
  return "$failure_code"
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

prepare_ru_ipv6_zone() {
  if STATE_DIR="$STATE_ROOT" SD_RU_IPV6_ZONE_FILE="$IPV6_ZONE_FILE" SD_RU_ZONE_FILE="$ZONE_FILE" \
    python3 "$SOURCE_UPDATE" prepare-ipv6-zone; then
    info "$(_sd_msg "IPv6 RU-zone is ready for the DNS overlap check. The nftables Guard does not enforce IPv6." "IPv6 RU-zone готова для проверки пересечений DNS. nftables Guard не применяет ограничения к IPv6.")"
  elif [[ -e "$IPV6_ZONE_FILE" ]]; then
    warn "$(_sd_msg "IPv6 RU-zone could not be refreshed; the previous snapshot $IPV6_ZONE_FILE is kept and may be outdated." "Не удалось обновить IPv6 RU-zone; сохранена предыдущая копия $IPV6_ZONE_FILE, она может быть устаревшей.")"
  else
    warn "$(_sd_msg "IPv6 RU-zone is unavailable: IPv6 overlap is NOT checked. Server Guard will stop if an ALLOW domain has AAAA answers." "IPv6 RU-zone недоступна: пересечения IPv6 НЕ проверяются. Server Guard остановится, если у домена ALLOW есть ответы AAAA.")"
  fi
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
четыре компонента:

  1. Xray Host Binding — связывает выбранный Config Profile с Xray Subscription Template и Host.
  2. Client Whitelist — обновляет пять поддерживаемых Subscription Templates.
  3. Xray Server RU Guard — обновляет выбранный Config Profile Remnawave.
  4. nftables RU Guard — фильтрует новые IPv4-соединения в OUTPUT/FORWARD на всём хосте.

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
Client Whitelist, then preview and explicitly apply four components:

  1. Xray Host Binding — links the selected Config Profile to its Xray Subscription Template and Host.
  2. Client Whitelist — updates the five supported Subscription Templates.
  3. Xray Server RU Guard — updates the selected Remnawave Config Profile.
  4. nftables RU Guard — host-wide IPv4 filtering for new OUTPUT/FORWARD traffic.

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

info "$(_sd_msg "Validating the dedicated Client Whitelist API token created during the initial Panel authorization." "Проверка отдельного API-токена Client Whitelist, созданного при первоначальной авторизации в Panel.")"
python3 "$REMWAVE_API" status-client-whitelist --state-file "$WHITELIST_API_STATE_FILE" >/dev/null ||
  die "$(_sd_msg "Client Whitelist API token is missing or invalid; rerun Extended+ API setup from Manage server." "API-токен Client Whitelist отсутствует или недействителен. Повтори настройку API для Extended+ через меню управления сервером.")"

selection_file="$(mktemp)"
selection_status=0
python3 "$PROFILE_SELECTOR" select --state-file "$API_STATE_FILE" --result-file "$selection_file" </dev/tty ||
  selection_status=$?
mapfile -t selection <"$selection_file"
rm -f -- "$selection_file"
if (( selection_status != 0 || ${#selection[@]} != 4 )); then
  die "$(_sd_msg "No Config Profile was proven for the local RemnaNode; nothing was applied." "Не удалось подтвердить Config Profile локальной RemnaNode; ничего не применялось.")"
fi
PROFILE_UUID="${selection[0]}"
PROFILE_NAME="${selection[1]}"
PROFILE_FORMAT="${selection[2]}"
PROFILE_CANDIDATES="${selection[3]}"

python3 "$PROFILE_SELECTOR" verify --state-file "$API_STATE_FILE" --uuid "$PROFILE_UUID" \
  --name "$PROFILE_NAME" --format "$PROFILE_FORMAT" --candidates "$PROFILE_CANDIDATES" ||
  die "$(_sd_msg "Config Profile selection is stale; no component apply was started." "Выбор Config Profile устарел; применение компонентов не начиналось.")"

JOURNAL_OWNER_PID="$BASHPID"
RUN_ID="$(python3 "$EXTENDED_PLUS_JOURNAL" --journal "$JOURNAL_FILE" begin --profile "$PROFILE_UUID" --owner-pid "$JOURNAL_OWNER_PID")" || \
  die "Could not initialize the durable Extended+ execution journal; no Panel or firewall apply was started."
info "$(_sd_msg "Extended+ execution journal initialized: $JOURNAL_FILE" "Журнал выполнения Extended+ инициализирован: $JOURNAL_FILE")"
if [[ -n "${SD_INSTALL_RUN_ID:-}" ]]; then
  python3 "$INSTALLER_JOURNAL_CLI" link "$SD_INSTALL_RUN_ID" routing-protection \
    --kind extended-plus --operation-id "$RUN_ID" --journal-ref "routing/extended-plus-journal.json" >/dev/null ||
    die "Could not link the Extended+ journal to the active installer run; no routing preparation was started."
fi

stage_mutation_started=1
prepare_ru_zone
prepare_ru_ipv6_zone
python3 -c 'import dns.query' 2>/dev/null || warn "$(_sd_msg "python3-dnspython is not installed: the ALLOW DNS check cannot be verified and nothing will be applied. Install it with: apt-get install python3-dnspython" "Пакет python3-dnspython не установлен: DNS-проверку ALLOW нельзя выполнить, и ничего не будет применено. Установи: apt-get install python3-dnspython")"

info "$(_sd_msg "Preparing the manifest-pinned Domain List Community checkout." "Подготавливается закреплённая в манифесте копия Domain List Community.")"
python3 "$PROTECTION_MANAGER" prepare-dlc-stage --ru-zone "$ZONE_FILE" ||
  die "$(_sd_msg "Could not prepare the pinned Domain List Community source; nothing was applied. Fix the reported error, then rerun only this stage: --run --stage routing-protection" "Не удалось подготовить закреплённый источник Domain List Community; ничего не применялось. Устрани указанную ошибку и повтори только этот этап: --run --stage routing-protection")"

info "$(_sd_msg "Checking and building the Client Whitelist source artifact." "Проверка и сборка исходного артефакта Client Whitelist.")"
python3 "$PROTECTION_MANAGER" client-source-preview --ru-zone "$ZONE_FILE"
python3 "$PROTECTION_MANAGER" client-build --ru-zone "$ZONE_FILE" --output "$GENERATED_LIST"


info "$(_sd_msg "Single-server topology selected; VPS-A outbound selection is not required." "Выбрана топология одного сервера; выбирать исходящий узел VPS A не требуется.")"
info "$(_sd_msg "The optional VPS-A selector remains available for a separate cascade deployment." "Выбор VPS A остаётся доступен для отдельного каскадного развёртывания.")"

info "$(_sd_msg "Previewing Xray Host binding, Server Guard and nftables before live changes." "Проверка привязки Xray Host, Server Guard и nftables до изменения конфигурации.")"
python3 "$HOST_BINDING_CLI" preview --config-profile-uuid "$PROFILE_UUID"
python3 "$SERVER_GUARD" preview --state-file "$API_STATE_FILE" --profile-name "$PROFILE_UUID" --ru-zone "$ZONE_FILE" --ru-zone-ipv6 "$IPV6_ZONE_FILE" --require-verified-dns
python3 "$NFT_GUARD" preview --ru-zone "$ZONE_FILE"

python3 "$PROFILE_SELECTOR" verify --state-file "$API_STATE_FILE" --uuid "$PROFILE_UUID" \
  --name "$PROFILE_NAME" --format "$PROFILE_FORMAT" --candidates "$PROFILE_CANDIDATES" ||
  die "$(_sd_msg "Config Profile selection is stale; no component apply was started." "Выбор Config Profile устарел; применение компонентов не начиналось.")"

printf '\\n%s\\n' "$(_sd_msg "All initial previews passed. Host binding and the remaining component applies each require the exact word APPLY." "Все первоначальные проверки пройдены. Для привязки Host и применения остальных компонентов потребуется отдельно ввести точное слово APPLY.")"

if run_host_binding; then
  :
else
  host_binding_exit=$?
  # Preparation may already have changed local routing state. Do not let an
  # inner CANCELLED/NO_CHANGE/ROLLED_BACK code mark the outer mutating stage
  # as harmless NO_CHANGE after those earlier mutations.
  if (( stage_mutation_started != 0 )) && (( host_binding_exit == 10 || host_binding_exit == 130 )); then
    exit 11
  fi
  exit "$host_binding_exit"
fi

info "$(_sd_msg "Previewing Client Whitelist after the Xray proxy outbound is available." "Проверка Client Whitelist после подготовки Xray proxy outbound.")"
python3 "$CLIENT_PROTECTION" install-preview --expanded-list "$GENERATED_LIST"

run_tty "Client Whitelist" "$(_sd_msg "Client Whitelist apply" "Применение Client Whitelist")" \
  python3 "$CLIENT_PROTECTION" install-enable --expanded-list "$GENERATED_LIST"

run_tty "Xray Server Guard" "$(_sd_msg "Xray Server Guard apply" "Применение Xray Server Guard")" \
  python3 "$SERVER_GUARD" apply --profile-name "$PROFILE_UUID" --ru-zone "$ZONE_FILE" \
  --ru-zone-ipv6 "$IPV6_ZONE_FILE" --state-file "$API_STATE_FILE" \
  --expected-profile-name "$PROFILE_NAME" --expected-profile-format "$PROFILE_FORMAT" \
  --expected-candidates "$PROFILE_CANDIDATES"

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
auto_update_failed=0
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
      auto_update_failed=1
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
      auto_update_failed=1
    fi
    ;;
esac

if (( auto_update_failed != 0 )); then
  warn "$(_sd_msg "The routing components remain applied, but auto-update scheduler state is unverified. Inspect systemd ownership before retrying this stage." "Компоненты маршрутизации применены, но состояние таймера автообновления не подтверждено. Перед повтором проверь ownership systemd.")"
  exit 11
fi
