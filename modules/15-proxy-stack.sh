#!/usr/bin/env bash
set -Eeuo pipefail

# One profile-level option for the temporary Remnawave -> MTProxyL ingress.
# The final WEB + public :443 cutover is deliberately a later, separately
# gated operation. Individual lower-level stages remain available by CLI.
source "$SD_ROOT/lib/common.sh"
require_root

ROOT="$SD_ROOT"
MTPROXYL_INSTALLER_LOCAL="${MTPROXYL_INSTALLER_LOCAL:-$ROOT/scripts/mtproxyl-bootstrap-wrapper.sh}"
# Module 04 runs in a child Bash process and must receive the reviewed wrapper path.
export MTPROXYL_INSTALLER_LOCAL
MTPROXYL_DIR="${MTProxyL_DIR:-/opt/mtproxyl}"
MTPROXYL_CLI="$MTPROXYL_DIR/mtproxyl.sh"
MTPROXYL_SETTINGS="${MTPROXYL_SETTINGS:-$MTPROXYL_DIR/settings.conf}"
HAPROXY_CONFIG="${HAPROXY_CONFIG:-$MTPROXYL_DIR/haproxy-custom.cfg}"
HAPROXY_BIN="${HAPROXY_BIN:-/opt/mtproxyl-haproxy/sbin/haproxy}"
HAPROXY_SERVICE="${HAPROXY_SERVICE:-mtproxyl-haproxy.service}"
MANAGER="$ROOT/lib/haproxy_bootstrap_manager.py"

# Resolve ingress ownership before any adapter preparation or third-party installer
# hand-off. Discovery is read-only; an ambiguous existing host must be configured
# explicitly in config/ingress.env.
resolve_ingress_mode() {
  local footprint=0
  mtproxyl_footprint_exists && footprint=1
  INGRESS_PROVIDER="${INGRESS_PROVIDER:-}" MTProxyL_DIR="$MTPROXYL_DIR" \
    python3 - "$ROOT" "$footprint" <<'PY'
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from lib.haproxy_mode import is_new_install, resolve_ingress_provider
from lib.haproxy_runtime import DiscoveryError, discover_haproxy_runtime

root = Path(sys.argv[1])
footprint = sys.argv[2] == "1"
try:
    runtime = discover_haproxy_runtime()
except DiscoveryError as exc:
    print(json.dumps({"status": "DISCOVERY_FAILED", "provider": None, "reason": str(exc)}))
    raise SystemExit(0)

config = {"INGRESS_PROVIDER": __import__("os").environ.get("INGRESS_PROVIDER", "")}
result = resolve_ingress_provider(
    config,
    runtime,
    new_install=is_new_install(runtime, mtproxyl_footprint=footprint),
)
print(json.dumps(result, sort_keys=True))
PY
}

ingress_resolution="$(resolve_ingress_mode)" || {
  warn "$(sd_msg "Could not resolve HAProxy ingress ownership." "Не удалось определить владельца HAProxy ingress.")"
  exit 11
}
ingress_status="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("status", "UNKNOWN"))' <<<"$ingress_resolution")"
ingress_provider="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("provider") or "")' <<<"$ingress_resolution")"
case "$ingress_status" in
  RESOLVED) ;;
  *)
    warn "$(sd_msg "HAProxy ingress ownership is ambiguous or runtime discovery failed. No proxy component was started." "Владелец HAProxy ingress не определён или runtime discovery завершился ошибкой. Компоненты прокси не запускались.")"
    printf '%s\\n' "$ingress_resolution" >&2
    warn "$(sd_msg "For an existing host, copy config/ingress.env.example to config/ingress.env and set INGRESS_PROVIDER explicitly after reviewing current listeners and services." "Для существующего сервера скопируй config/ingress.env.example в config/ingress.env и явно задай INGRESS_PROVIDER после проверки действующих listener и служб.")"
    exit 11
    ;;
esac

case "$ingress_provider" in
  MTPROXYL_MANAGED) ;;
  EXTERNAL_HAPROXY)
    if mtproxyl_footprint_exists; then
      warn "$(sd_msg "EXTERNAL_HAPROXY is selected but MTProxyL-owned files still exist. WP1 does not migrate or stop the existing stack; refusing to continue." "Выбран EXTERNAL_HAPROXY, но обнаружены файлы стека под управлением MTProxyL. WP1 не выполняет миграцию и не останавливает существующий стек; продолжение запрещено.")"
      exit 11
    fi
    if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
      info "$(sd_msg "EXTERNAL_HAPROXY selected. Read-only check complete; no service or configuration was changed." "Выбран EXTERNAL_HAPROXY. Read-only проверка завершена; службы и конфигурация не изменялись.")"
      exit 0
    fi
    warn "$(sd_msg "EXTERNAL_HAPROXY is selected. Independent HAProxy provisioning is not part of WP1; no service was started." "Выбран EXTERNAL_HAPROXY. Установка независимого HAProxy не входит в WP1; службы не запускались.")"
    exit 12
    ;;
  *)
    warn "$(sd_msg "Unsupported HAProxy ingress provider." "Неподдерживаемый режим HAProxy ingress.")"
    exit 11
    ;;
esac

run_component() {
  local label="$1" module="$2"
  local display_label="$label"
  case "$label" in
    "Xray loopback inbound preparation")
      display_label="$(sd_msg "$label" "Подготовка loopback inbound Xray")" ;;
    "MTProxyL bootstrap preflight")
      display_label="$(sd_msg "$label" "Предварительная проверка MTProxyL bootstrap")" ;;
    "MTProxyL installation (WEB disabled during bootstrap)")
      display_label="$(sd_msg "$label" "Установка MTProxyL (WEB выключен на этапе bootstrap)")" ;;
  esac
  info "===== $display_label ====="
  bash "$ROOT/modules/$module"
}

is_mtproxyl_installed() {
  [[ -x "$MTPROXYL_CLI" && -f "$MTPROXYL_SETTINGS" && -x "$HAPROXY_BIN" && -f "$HAPROXY_CONFIG" ]]
}

mtproxyl_footprint_exists() {
  [[ -e "$MTPROXYL_CLI" || -e "$MTPROXYL_SETTINGS" || -e "$HAPROXY_BIN" || -e "$HAPROXY_CONFIG" ]]
}

custom_config_is_active() {
  local raw
  raw="$(bash "$MTPROXYL_CLI" selfmask nginx-config status 2>/dev/null)" || return 1
  python3 - "$raw" <<'PY'
import json, sys
lines = [line for line in sys.argv[1].splitlines() if line.strip()]
if not lines:
    raise SystemExit(1)
try:
    data = json.loads(lines[-1])
except (json.JSONDecodeError, TypeError):
    raise SystemExit(1)
raise SystemExit(0 if (
    data.get("enabled") is True
    and data.get("active") is True
    and data.get("front") == "haproxy"
) else 1)
PY
}

print_custom_config_status() {
  local raw
  raw="$(bash "$MTPROXYL_CLI" selfmask nginx-config status 2>/dev/null)" || {
    warn "$(sd_msg "Could not read MTProxyL custom-config status." "Не удалось получить состояние пользовательской конфигурации MTProxyL.")"
    return 1
  }
  printf '%s\n' "$raw"
}

enable_custom_config() {
  if custom_config_is_active; then
    info "$(sd_msg "MTProxyL custom HAProxy config is already enabled." "Пользовательская конфигурация HAProxy в MTProxyL уже включена.")"
    return 0
  fi

  if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
    warn "$(sd_msg "MTProxyL custom HAProxy config is not active yet." "Пользовательская конфигурация HAProxy в MTProxyL пока не активна.")"
    print_custom_config_status || true
    return 10
  fi

  if ! ( : > /dev/tty ) 2>/dev/null; then
    warn "$(sd_msg "Enabling MTProxyL custom config requires a controlling terminal." "Для включения пользовательской конфигурации MTProxyL требуется интерактивный терминал.")"
    return 1
  fi

  info "$(sd_msg "Enabling the supported MTProxyL custom-config mode." "Включается поддерживаемый режим пользовательской конфигурации MTProxyL.")"
  info "$(sd_msg "MTProxyL will keep using this file; Server Deployment will own only its marked SNI block." "MTProxyL продолжит использовать этот файл. Server Deployment будет изменять только выделенный маркерами блок SNI.")"
  if ! bash "$MTPROXYL_CLI" selfmask nginx-config on </dev/tty >/dev/tty 2>&1; then
    warn "$(sd_msg "MTProxyL custom-config activation failed." "Не удалось включить пользовательскую конфигурацию MTProxyL.")"
    return 1
  fi

  if custom_config_is_active; then
    info "$(sd_msg "MTProxyL custom HAProxy config is enabled and active." "Пользовательская конфигурация HAProxy в MTProxyL включена и активна.")"
    return 0
  fi

  warn "$(sd_msg "MTProxyL custom-config activation was cancelled or did not become active." "Включение пользовательской конфигурации MTProxyL отменено или она не перешла в активное состояние.")"
  print_custom_config_status || true
  return 10
}

bootstrap_status() {
  python3 "$MANAGER" \
    --services-env "$ROOT/config/services.env" \
    --config "$HAPROXY_CONFIG" \
    --service "$HAPROXY_SERVICE" \
    status --json
}

run_bootstrap_manager() {
  python3 "$MANAGER" \
    --services-env "$ROOT/config/services.env" \
    --config "$HAPROXY_CONFIG" \
    --service "$HAPROXY_SERVICE" \
    enable --start-upstream "$MTPROXYL_CLI"
}

xray_loopback_is_ready() {
  local host="${XRAY_LOOPBACK_HOST:-127.0.0.1}"
  local port="${XRAY_LOOPBACK_PORT:-1443}"
  local process_hint="${XRAY_LISTENER_PROCESS_HINT:-rw-core}"
  local expected_owner listener

  [[ "$host" == "127.0.0.1" ]] || return 1
  [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || return 1
  (( port <= 65535 )) || return 1
  [[ -n "$process_hint" ]] || return 1
  listener="$(ss -H -lntp "( sport = :$port )" 2>/dev/null)" || return 1
  expected_owner="users:((\"$process_hint\",pid="
  [[ "$listener" == *"127.0.0.1:$port"* && "$listener" == *"$expected_owner"* ]]
}

# If the complete MTProxyL installation already exists, resume its bootstrap
# configuration instead of running the clean-install-only reviewed bootstrap wrapper again.
if is_mtproxyl_installed; then
  info "$(sd_msg "MTProxyL + HAProxy are already installed; resuming SNI bootstrap setup." "MTProxyL и HAProxy уже установлены. Продолжается настройка SNI bootstrap.")"
elif mtproxyl_footprint_exists; then
  warn "$(sd_msg "A partial MTProxyL installation was detected. The clean installer will not be re-run over existing files." "Обнаружена неполная установка MTProxyL. Повторный запуск чистого установщика поверх существующих файлов запрещён.")"
  warn "$(sd_msg "Inspect MTProxyL paths and services manually, then use the SNI ingress menu to resume once the installation is consistent." "Проверь пути и службы MTProxyL вручную. Когда установка будет приведена в согласованное состояние, продолжи через меню SNI-входа.")"
  exit 11
else
  # The wrapper is deliberately a clean-install-only reviewed bootstrap wrapper.
  if [[ "${SD_MODE:-run}" != "check" && "${SD_DRY_RUN:-0}" != "1" ]]; then
    readonly REVIEWED_MTPROXYL_WRAPPER="$ROOT/scripts/mtproxyl-bootstrap-wrapper.sh"
    if [[ -z "${MTPROXYL_INSTALLER_LOCAL:-}" ]]; then
      info "$(sd_msg "Proxy stack skipped: set MTPROXYL_INSTALLER_LOCAL to the repository's reviewed MTProxyL bootstrap wrapper." "Этап прокси пропущен: укажи MTPROXYL_INSTALLER_LOCAL — путь к проверенному bootstrap-wrapper из репозитория.")"
      exit 10
    fi
    # Canonicalize the requested path to reject path tricks such as "..".
    # The wrapper separately verifies the immutable vendored upstream blob.
    requested_wrapper=
    expected_wrapper=
    requested_wrapper="$(realpath -e -- "$MTPROXYL_INSTALLER_LOCAL" 2>/dev/null)" || {
      warn "$(sd_msg "Reviewed MTProxyL bootstrap wrapper path cannot be resolved." "Не удалось разрешить путь проверенного bootstrap-wrapper MTProxyL.")"
      exit 11
    }
    expected_wrapper="$(realpath -e -- "$REVIEWED_MTPROXYL_WRAPPER" 2>/dev/null)" || {
      warn "$(sd_msg "Reviewed MTProxyL bootstrap wrapper is missing." "Закреплённый wrapper MTProxyL отсутствует.")"
      exit 11
    }
    if [[ "$requested_wrapper" != "$expected_wrapper" || ! -f "$expected_wrapper" || -L "$REVIEWED_MTPROXYL_WRAPPER" ]]; then
      warn "$(sd_msg "Unreviewed MTProxyL installer path. The proxy stack accepts only the repository's reviewed bootstrap wrapper." "Путь к установщику MTProxyL не проверен. Этап прокси принимает только проверенный bootstrap-wrapper из репозитория.")"
      exit 11
    fi
    if [[ ! -f "$REVIEWED_MTPROXYL_WRAPPER" || -L "$REVIEWED_MTPROXYL_WRAPPER" ]]; then
      warn "$(sd_msg "Reviewed MTProxyL bootstrap wrapper is missing or is not a regular file." "Закреплённый wrapper MTProxyL отсутствует или не является обычным файлом.")"
      exit 11
    fi
    if ! bash -n "$MTPROXYL_INSTALLER_LOCAL"; then
      warn "$(sd_msg "MTProxyL installer failed Bash syntax validation." "Установщик MTProxyL не прошёл проверку синтаксиса Bash.")"
      exit 11
    fi
  fi

  # Xray adapter preparation is a manual SNI hand-off, not a prerequisite for
  # installing the independent MTProxyL/HAProxy bootstrap. Keep SNI OFF until
  # the operator adds the loopback inbound, redeploys Node and passes the
  # lifecycle manager's READY + live-listener preflight.
  if run_component "Xray loopback inbound preparation" "03-network-adapter.sh"; then
    :
  else
    result=$?
    if (( result == 12 )); then
      warn "$(sd_msg "Xray loopback preparation is a manual follow-up. Continuing with MTProxyL/HAProxy installation; the SNI route will remain OFF until the live inbound is verified." "Подготовка loopback Xray — отдельный ручной этап. Продолжается установка MTProxyL/HAProxy; SNI-маршрут останется OFF до проверки действующего inbound.")"
    else
      warn "$(sd_msg "Could not inspect the Xray adapter hand-off (exit $result); refusing proxy installation." "Не удалось проверить передачу Xray adapter (код $result). Установка прокси запрещена.")"
      exit 11
    fi
  fi

  # The lifecycle manager sets both guard flags after its READY attestation.
  # A pre-existing one-sided manual edit is ambiguous and must be inspected.
  case "${XRAY_SEND_PROXY:-0}:${XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED:-0}" in
    0:0|1:1) ;;
    *)
      warn "$(sd_msg "XRAY_SEND_PROXY and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED are inconsistent; inspect services.env before continuing." "Значения XRAY_SEND_PROXY и XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED противоречат друг другу. Перед продолжением проверь services.env.")"
      exit 11
      ;;
  esac

  if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
    # Module 04 delegates to the reviewed bootstrap wrapper's read-only --check mode.
    if run_component "MTProxyL bootstrap preflight" "04-mtproxyl.sh"; then
      info "$(sd_msg "MTProxyL bootstrap preflight only; no installer or service was started." "Выполнена только предварительная проверка MTProxyL bootstrap. Установщик и службы не запускались.")"
      exit 0
    else
      result=$?
      if [[ "$result" == "10" ]]; then
        info "$(sd_msg "Proxy stack skipped: no reviewed MTProxyL installer was supplied." "Этап прокси пропущен: проверенный установщик MTProxyL не указан.")"
        exit 10
      fi
      warn "$(sd_msg "MTProxyL bootstrap preflight did not pass (exit $result)." "Предварительная проверка MTProxyL bootstrap не пройдена (код выхода $result).")"
      exit 11
    fi
  fi

  if run_component "MTProxyL installation (WEB disabled during bootstrap)" "04-mtproxyl.sh"; then
    :
  else
    result=$?
    case "$result" in
      10)
        info "$(sd_msg "Proxy stack skipped; MTProxyL was not installed." "Этап прокси пропущен: MTProxyL не установлен.")"
        exit 10
        ;;
      11)
        warn "$(sd_msg "MTProxyL hand-off did not complete; HAProxy bootstrap was not started." "Передача управления установщику MTProxyL не завершилась. HAProxy bootstrap не запускался.")"
        exit 11
        ;;
      *)
        warn "$(sd_msg "MTProxyL installation failed (exit $result); HAProxy bootstrap was not started." "Установка MTProxyL завершилась ошибкой (код выхода $result). HAProxy bootstrap не запускался.")"
        exit 11
        ;;
    esac
  fi
fi

if [[ ! -x "$MTPROXYL_CLI" || ! -f "$MTPROXYL_SETTINGS" || ! -x "$HAPROXY_BIN" || ! -f "$HAPROXY_CONFIG" ]]; then
  warn "$(sd_msg "MTProxyL installation is partial: expected CLI, settings, HAProxy binary or active config is missing." "Установка MTProxyL не завершена: отсутствует CLI, файл настроек, исполняемый файл HAProxy или активная конфигурация.")"
  exit 11
fi

# Reviewed MTProxyL releases support this lifecycle operation through their own CLI.
# Do not edit settings.conf or manufacture a custom HAProxy config ourselves.
if enable_custom_config; then
  :
else
  result=$?
  case "$result" in
    10)
      warn "$(sd_msg "MTProxyL is installed, but custom HAProxy config is not enabled. Proxy stack is PARTIAL." "MTProxyL установлен, но пользовательская конфигурация HAProxy не включена. Состояние прокси-компонентов: ЧАСТИЧНО ГОТОВО.")"
      exit 11
      ;;
    *)
      warn "$(sd_msg "Could not activate MTProxyL custom HAProxy config (exit $result). Proxy stack is PARTIAL." "Не удалось включить пользовательскую конфигурацию HAProxy в MTProxyL (код выхода $result). Состояние прокси-компонентов: ЧАСТИЧНО ГОТОВО.")"
      exit 11
      ;;
  esac
fi

status_json="$(bootstrap_status)" || {
  warn "$(sd_msg "Could not inspect SNI bootstrap state." "Не удалось определить состояние SNI bootstrap.")"
  exit 11
}
state="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("state", "UNKNOWN"))' <<<"$status_json")"
case "$state" in
  ACTIVE)
    # A persisted ACTIVE SNI state is not enough after a reboot: Xray may have
    # failed to start. Never restart the MTProxyL engine on stale listener state.
    if ! xray_loopback_is_ready; then
      warn "$(sd_msg "SNI manager is ACTIVE, but the live Xray loopback listener is missing or has the wrong owner. The SNI route was not restarted." "SNI manager в состоянии ACTIVE, но действующий loopback listener Xray отсутствует или имеет неверного владельца. SNI route не перезапускался.")"
      exit 12
    fi
    if [[ "${SD_MODE:-run}" != "check" && "${SD_DRY_RUN:-0}" != "1" ]]; then
      info "$(sd_msg "The managed SNI listener is ACTIVE and the live Xray listener is verified; ensuring its MTProxyL upstream is running." "Управляемый SNI listener АКТИВЕН, живой listener Xray проверен; проверяется запуск upstream MTProxyL.")"
      if ! bash "$MTPROXYL_CLI" start; then
        warn "$(sd_msg "MTProxyL could not start its selected proxy engine." "MTProxyL не смог запустить выбранный прокси-движок.")"
        exit 11
      fi
    fi
    info "$(sd_msg "Remnawave SNI bootstrap is already ACTIVE; no additional reload is needed." "SNI bootstrap Remnawave уже АКТИВЕН. Дополнительная перезагрузка не требуется.")"
    exit 0
    ;;
  OFF)
    if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
      warn "$(sd_msg "MTProxyL is ready and its custom HAProxy config is active, but the SNI bootstrap is not enabled yet." "MTProxyL готов, пользовательская конфигурация HAProxy активна, но SNI bootstrap ещё не включён.")"
      warn "$(sd_msg "A normal interactive run will check the dedicated Xray loopback inbound before asking for READY." "При обычном интерактивном запуске перед запросом READY будет проверен выделенный loopback inbound Xray.")"
      exit 0
    fi
    # MTProxyL/Telemt can be installed before the dedicated Xray inbound exists.
    # Defer only the SNI route until the expected loopback listener is present.
    xray_port="${XRAY_LOOPBACK_PORT:-1443}"
    if ! xray_loopback_is_ready; then
      warn "$(sd_msg "MTProxyL + HAProxy bootstrap is installed on its separate MTProto bootstrap port, but the SNI/HAProxy ingress remains OFF because Xray is not listening on the verified 127.0.0.1:$xray_port endpoint. Add the dedicated Steal-Haproxy inbound to the Config Profile, enable it for the local Node, apply the profile and restart the Node. Then resume from Manage server → Network Services → Remnawave SNI ingress." "Bootstrap MTProxyL + HAProxy установлен на отдельном временном MTProto-порту, но SNI/HAProxy ingress остаётся выключенным, поскольку Xray не прослушивает проверенный endpoint 127.0.0.1:$xray_port. Добавь выделенный inbound Steal-Haproxy в Config Profile, включи его для локальной Node, примени профиль и перезапусти Node. Затем продолжи через «Управление сервером → Сетевые компоненты → SNI-вход Remnawave».")"
      exit 12
    fi
    ;;
  *)
    printf '%s\n' "$status_json"
    warn "$(sd_msg "SNI bootstrap state is $state; automatic enable is blocked. Inspect it from Manage server → Network Services → Remnawave SNI ingress." "Состояние SNI bootstrap: $state. Автоматическое включение заблокировано. Проверь его в меню «Управление сервером → Сетевые компоненты → SNI-вход Remnawave».")"
    exit 11
    ;;
esac

# This single manager owns the READY attestation, two guard flags, read-only
# HAProxy preflight, apply, post-check and rollback. No separate HAProxy button.
if run_bootstrap_manager; then
  info "$(sd_msg "MTProxyL + HAProxy bootstrap completed. Temporary public test entry: TCP/${HAPROXY_SNI_BOOTSTRAP_PORT:-24444}." "Подготовка MTProxyL + HAProxy bootstrap завершена. Временная публичная точка входа для теста: TCP/${HAPROXY_SNI_BOOTSTRAP_PORT:-24444}.")"
  info "$(sd_msg "WEB remains disabled and public Xray :443 remains untouched." "WEB остаётся выключенным, публичный Xray :443 не изменялся.")"
  info "$(sd_msg "The source-restricted firewall allowance and final public :443 cutover are separate acceptance steps." "Разрешение firewall только для выбранного IP-источника и финальное переключение публичного :443 выполняются отдельными этапами приёмки.")"
  exit 0
else
  result=$?
  case "$result" in
    10|11)
      warn "$(sd_msg "MTProxyL is installed, but the SNI bootstrap is not fully active. Proxy stack is PARTIAL." "MTProxyL установлен, но SNI bootstrap активирован не полностью. Состояние прокси-компонентов: ЧАСТИЧНО ГОТОВО.")"
      warn "$(sd_msg "Use Manage server → Network Services → Remnawave SNI ingress to inspect or complete it." "Для проверки или завершения настройки открой «Управление сервером → Сетевые компоненты → SNI-вход Remnawave».")"
      exit 11
      ;;
    *)
      warn "$(sd_msg "SNI bootstrap enable failed (exit $result). Review the manager diagnostics before retrying." "Не удалось включить SNI bootstrap (код выхода $result). Перед повторной попыткой изучи диагностику менеджера.")"
      exit 11
      ;;
  esac
fi
