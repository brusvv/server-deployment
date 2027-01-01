#!/usr/bin/env bash
# Dynamic stable-release MTProxyL bootstrap for Remnawave -> MTProxyL HAProxy.
# This is intentionally a one-shot installer wrapper. It does not alter UFW.
set -Eeuo pipefail

readonly UPSTREAM_BLOB_SHA="c91373ffcebefdc5938233bd2fe7e0fb6ce926f1"
SELECTED_VERSION="${MTPROXYL_VERSION:-}"
if [[ "${1:-install}" == "--check" && -z "$SELECTED_VERSION" ]]; then SELECTED_VERSION="1.8.21"; fi
[[ "${1:-install}" == "--check" || -n "$SELECTED_VERSION" ]] || { printf "MTPROXYL_VERSION must be set by the release selector.\\n" >&2; exit 1; }
UPSTREAM_VERSION="$SELECTED_VERSION"
UPSTREAM_COMMIT=""
PINNED_ARCHIVE_SHA256=""

die() {
  local message="$1"
  [[ "${SD_LANGUAGE:-en}" != ru* ]] || message="$2"
  printf '%s: %s\n' "$(ui_msg "ERROR" "ОШИБКА")" "$message" >&2
  exit 1
}

info() {
  local message="$1"
  [[ "${SD_LANGUAGE:-en}" != ru* ]] || message="$2"
  printf '%s: %s\n' "$(ui_msg "INFO" "ИНФО")" "$message"
}

warn() {
  local message="$1"
  [[ "${SD_LANGUAGE:-en}" != ru* ]] || message="$2"
  printf '%s: %s\n' "$(ui_msg "WARNING" "ВНИМАНИЕ")" "$message" >&2
}

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
SD_ROOT="${SD_ROOT:-$(cd -- "$SCRIPT_DIR/.." && pwd -P)}"

case "${SD_LANGUAGE:-}" in
  ru*) export SD_LANGUAGE=ru ;;
  en*) export SD_LANGUAGE=en ;;
  *)

  language_home="${HOME:-/root}"
  if [[ -n "${SUDO_USER:-}" ]] && command -v getent >/dev/null 2>&1; then
    language_home="$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6 || true)"
  fi
  language_config="${XDG_CONFIG_HOME:-${language_home:-/root}/.config}"
  if [[ -n "${SUDO_USER:-}" ]]; then language_config="${language_home:-/root}/.config"; fi
  saved_language=""
  if [[ -r "$language_config/server-deployment/selected_language" ]]; then
    IFS= read -r saved_language < "$language_config/server-deployment/selected_language" || true
  fi
  case "$saved_language" in ru*) export SD_LANGUAGE=ru ;; en*) export SD_LANGUAGE=en ;; *) export SD_LANGUAGE=en ;; esac
  ;;
esac
ui_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
DOMAINS_FILE="${SD_DOMAINS_FILE:-$SD_ROOT/config/domains.env}"
PORTS_FILE="$SD_ROOT/config/ports.env"
SERVICES_FILE="$SD_ROOT/config/services.env"
# The install.sh blob is identical across upstream releases 1.8.21–1.8.24.
UPSTREAM_INSTALLER="$SD_ROOT/vendor/mtproxyl/1.8.21/install.sh"

MODE="${1:-install}"
case "$MODE" in
  install) ;;
  --check) ;;
  *) die "$(ui_msg "Usage: $0 [--check]" "Использование: $0 [--check]")" "Использование: $0 [--check]" ;;
esac
shift || true
[[ $# -eq 0 ]] || die "$(ui_msg "Unexpected extra arguments" "Обнаружены лишние аргументы командной строки")" "Обнаружены лишние аргументы командной строки"

[[ "$(id -u)" -eq 0 ]] || die "$(ui_msg "Run this wrapper as root." "Запусти этот установщик от имени root.")" "Запусти этот установщик от имени root."
[[ -f "$PORTS_FILE" && ! -L "$PORTS_FILE" ]] || die "$(ui_msg "Missing regular config file: $PORTS_FILE" "Не найден обычный файл конфигурации: $PORTS_FILE")" "Не найден обычный файл конфигурации: $PORTS_FILE"
[[ -f "$SERVICES_FILE" && ! -L "$SERVICES_FILE" ]] || die "$(ui_msg "Missing regular config file: $SERVICES_FILE" "Не найден обычный файл конфигурации: $SERVICES_FILE")" "Не найден обычный файл конфигурации: $SERVICES_FILE"
[[ -f "$DOMAINS_FILE" && ! -L "$DOMAINS_FILE" ]] || die "$(ui_msg "Missing regular config file: $DOMAINS_FILE" "Не найден обычный файл конфигурации: $DOMAINS_FILE")" "Не найден обычный файл конфигурации: $DOMAINS_FILE"
[[ -f "$UPSTREAM_INSTALLER" && ! -L "$UPSTREAM_INSTALLER" ]] || die "$(ui_msg "Reviewed MTProxyL bootstrap installer is missing or is a symlink: $UPSTREAM_INSTALLER" "Проверенный bootstrap-установщик MTProxyL отсутствует или является символической ссылкой: $UPSTREAM_INSTALLER")" "Проверенный bootstrap-установщик MTProxyL отсутствует или является символической ссылкой: $UPSTREAM_INSTALLER"

command -v ss >/dev/null 2>&1 || die "$(ui_msg "ss (iproute2) is required." "Требуется ss (iproute2).")" "Требуется ss (iproute2)."
command -v git >/dev/null 2>&1 || die "$(ui_msg "git is required to verify the vendored upstream file." "Для проверки встроенного файла upstream требуется git.")" "Для проверки встроенного файла upstream требуется git."
command -v getent >/dev/null 2>&1 || die "$(ui_msg "getent is required for DNS preflight." "Для предварительной проверки DNS требуется getent.")" "Для предварительной проверки DNS требуется getent."
command -v python3 >/dev/null 2>&1 || die "$(ui_msg "python3 is required for MTProxyL release verification." "Для проверки релиза MTProxyL требуется python3.")" "Для проверки релиза MTProxyL требуется python3."

# These are trusted local project configuration files, also sourced by Server Deployment.
set -a
# shellcheck disable=SC1090
source "$PORTS_FILE"
# shellcheck disable=SC1090
source "$SERVICES_FILE"
# shellcheck disable=SC1090
source "$DOMAINS_FILE"
set +a

case "${INGRESS_PROVIDER:-MTPROXYL_MANAGED}" in
  MTPROXYL_MANAGED) ;;
  EXTERNAL_HAPROXY)
    die "EXTERNAL_HAPROXY is not supported by this MTProxyL-managed stage; refusing to change the embedded HAProxy topology." "Режим EXTERNAL_HAPROXY не поддерживается этим этапом MTProxyL; изменение встроенной топологии HAProxy запрещено."
    ;;
  *)
    die "Unsupported INGRESS_PROVIDER: ${INGRESS_PROVIDER}" "Неподдерживаемое значение INGRESS_PROVIDER: ${INGRESS_PROVIDER}"
    ;;
esac


# Normalize hostnames because DNS names are case-insensitive.
SELFMASK_DOMAIN="${SELFMASK_DOMAIN:-}"; SELFMASK_DOMAIN="${SELFMASK_DOMAIN,,}"
WEB_DOMAIN="${WEB_DOMAIN:-}"; WEB_DOMAIN="${WEB_DOMAIN,,}"
PANEL_DOMAIN="${PANEL_DOMAIN:-}"; PANEL_DOMAIN="${PANEL_DOMAIN,,}"
SUBSCRIPTION_DOMAIN="${SUBSCRIPTION_DOMAIN:-}"; SUBSCRIPTION_DOMAIN="${SUBSCRIPTION_DOMAIN,,}"
SELFSTEAL_DOMAIN="${SELFSTEAL_DOMAIN:-}"; SELFSTEAL_DOMAIN="${SELFSTEAL_DOMAIN,,}"
REMNAWAVE_SNI_DOMAINS="${REMNAWAVE_SNI_DOMAINS:-}"; REMNAWAVE_SNI_DOMAINS="${REMNAWAVE_SNI_DOMAINS,,}"

domain_valid() {
  local value="$1"
  [[ ${#value} -le 253 ]] || return 1
  [[ "$value" == "${value,,}" ]] || return 1
  [[ "$value" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]
}

require_domain() {
  local key="$1" value="$2"
  [[ -n "$value" ]] || die "$(ui_msg "$key is empty in config/domains.env." "В config/domains.env не задано значение $key.")" "В config/domains.env не задано значение $key."
  domain_valid "$value" || die "$(ui_msg "$key is not a valid lowercase ASCII/IDNA hostname in config/domains.env." "$key в config/domains.env не является корректным lowercase ASCII/IDNA hostname.")" "$key в config/domains.env не является корректным lowercase ASCII/IDNA hostname."
}

same_domain() {
  [[ "${1,,}" == "${2,,}" ]]
}

require_domain "SELFMASK_DOMAIN" "${SELFMASK_DOMAIN:-}"
require_domain "WEB_DOMAIN" "${WEB_DOMAIN:-}"

for key in PANEL_DOMAIN SUBSCRIPTION_DOMAIN SELFSTEAL_DOMAIN; do
  value="${!key:-}"
  [[ -z "$value" ]] || require_domain "$key" "$value"
done

declare -a remnawave_names=()
for value in "${PANEL_DOMAIN:-}" "${SUBSCRIPTION_DOMAIN:-}" "${SELFSTEAL_DOMAIN:-}"; do
  [[ -n "$value" ]] && remnawave_names+=("$value")
done
read -r -a extra_sni <<< "${REMNAWAVE_SNI_DOMAINS//,/ }"
for value in "${extra_sni[@]:-}"; do
  [[ -n "$value" ]] || continue
  require_domain "REMNAWAVE_SNI_DOMAINS entry" "$value"
  remnawave_names+=("$value")
done

same_domain "$SELFMASK_DOMAIN" "$WEB_DOMAIN" && die "$(ui_msg "SELFMASK_DOMAIN and WEB_DOMAIN must be different." "SELFMASK_DOMAIN и WEB_DOMAIN должны различаться.")" "SELFMASK_DOMAIN и WEB_DOMAIN должны различаться."
for value in "${remnawave_names[@]:-}"; do
  if same_domain "$SELFMASK_DOMAIN" "$value"; then
    die "$(ui_msg "SELFMASK_DOMAIN must not overlap with Remnawave SNI domains." "SELFMASK_DOMAIN не должен совпадать с доменами SNI Remnawave.")" "SELFMASK_DOMAIN не должен совпадать с доменами SNI Remnawave."
  fi
  if same_domain "$WEB_DOMAIN" "$value"; then
    die "$(ui_msg "WEB_DOMAIN must not overlap with Remnawave SNI domains." "WEB_DOMAIN не должен совпадать с доменами SNI Remnawave.")" "WEB_DOMAIN не должен совпадать с доменами SNI Remnawave."
  fi
done

bootstrap_port="${MTPROXYL_BOOTSTRAP_PORT:-24443}"
http_port="${PUBLIC_HTTP_PORT:-80}"
xray_host="${XRAY_LOOPBACK_HOST:-127.0.0.1}"
xray_port="${XRAY_LOOPBACK_PORT:-1443}"
[[ "$bootstrap_port" =~ ^[0-9]{1,5}$ ]] || die "$(ui_msg "MTPROXYL_BOOTSTRAP_PORT must be numeric." "MTPROXYL_BOOTSTRAP_PORT должен быть числом.")" "MTPROXYL_BOOTSTRAP_PORT должен быть числом."
(( 10#$bootstrap_port >= 1024 && 10#$bootstrap_port <= 65535 )) || die "$(ui_msg "MTPROXYL_BOOTSTRAP_PORT must be between 1024 and 65535." "MTPROXYL_BOOTSTRAP_PORT должен находиться в диапазоне 1024–65535.")" "MTPROXYL_BOOTSTRAP_PORT должен находиться в диапазоне 1024–65535."
[[ "$bootstrap_port" != "80" && "$bootstrap_port" != "443" ]] || die "$(ui_msg "Bootstrap port must not be 80 or 443." "Порт bootstrap не должен быть равен 80 или 443.")" "Порт bootstrap не должен быть равен 80 или 443."
[[ "$http_port" == "80" ]] || die "$(ui_msg "This reviewed MTProxyL bootstrap expects PUBLIC_HTTP_PORT=80." "Для проверенного bootstrap MTProxyL требуется PUBLIC_HTTP_PORT=80.")" "Для проверенного bootstrap MTProxyL требуется PUBLIC_HTTP_PORT=80."
[[ "$xray_host" == "127.0.0.1" && "$xray_port" == "1443" ]] || die "$(ui_msg "This reviewed bootstrap expects Xray at 127.0.0.1:1443." "Для проверенного bootstrap требуется Xray на 127.0.0.1:1443.")" "Для проверенного bootstrap требуется Xray на 127.0.0.1:1443."

listener_80="$(ss -H -lntp "( sport = :$http_port )" 2>/dev/null)" || die "$(ui_msg "Could not inspect TCP/$http_port." "Не удалось проверить TCP/$http_port.")" "Не удалось проверить TCP/$http_port."
[[ -z "$listener_80" ]] || die "$(ui_msg "TCP/$http_port is occupied. Refusing installer hand-off." "TCP/$http_port занят. Передача управления установщику запрещена.")" "TCP/$http_port занят. Передача управления установщику запрещена."
listener_bootstrap="$(ss -H -lntp "( sport = :$bootstrap_port )" 2>/dev/null)" || die "$(ui_msg "Could not inspect TCP/$bootstrap_port." "Не удалось проверить TCP/$bootstrap_port.")" "Не удалось проверить TCP/$bootstrap_port."
[[ -z "$listener_bootstrap" ]] || die "$(ui_msg "TCP/$bootstrap_port is occupied. Refusing installer hand-off." "TCP/$bootstrap_port занят. Передача управления установщику запрещена.")" "TCP/$bootstrap_port занят. Передача управления установщику запрещена."

listener_443="$(ss -H -lntp '( sport = :443 )' 2>/dev/null)" || die "$(ui_msg "Could not inspect TCP/443." "Не удалось проверить TCP/443.")" "Не удалось проверить TCP/443."
[[ -n "$listener_443" && "$listener_443" == *rw-core* ]] || die "$(ui_msg "Expected current rw-core listener on public TCP/443; refusing to continue." "Ожидался текущий listener rw-core на публичном TCP/443. Продолжение запрещено.")" "Ожидался текущий listener rw-core на публичном TCP/443. Продолжение запрещено."
# MTProxyL/Telemt installation does not depend on the dedicated Xray loopback inbound.
# The SNI bootstrap stage performs the strict 127.0.0.1:1443 check before routing is enabled.


if [[ -e /opt/mtproxyl/mtproxyl.sh || -e /opt/mtproxyl/settings.conf || -e /opt/mtproxyl-haproxy/sbin/haproxy ]]; then
  die "$(ui_msg "An MTProxyL installation already exists. This bootstrap wrapper is for a clean first install only." "Установка MTProxyL уже существует. Этот bootstrap wrapper предназначен только для чистой первой установки.")" "Установка MTProxyL уже существует. Этот bootstrap wrapper предназначен только для чистой первой установки."
fi

actual_blob="$(git -C "$SD_ROOT" hash-object "$UPSTREAM_INSTALLER")" || die "$(ui_msg "Could not hash the reviewed bootstrap installer." "Не удалось вычислить хеш проверенного bootstrap-установщика.")" "Не удалось вычислить хеш проверенного bootstrap-установщика."
[[ "$actual_blob" == "$UPSTREAM_BLOB_SHA" ]] || die "$(ui_msg "MTProxyL bootstrap installer hash mismatch; restore the reviewed file from Git." "Хеш bootstrap-установщика MTProxyL не совпадает. Восстанови проверенный файл из Git.")" "Хеш bootstrap-установщика MTProxyL не совпадает. Восстанови проверенный файл из Git."
bash -n "$UPSTREAM_INSTALLER" || die "$(ui_msg "MTProxyL bootstrap installer failed bash -n." "Bootstrap-установщик MTProxyL не прошёл проверку bash -n.")" "Bootstrap-установщик MTProxyL не прошёл проверку bash -n."

if [[ "$MODE" != "--check" ]]; then
  release_pin="$(python3 "$SD_ROOT/scripts/mtproxyl_release_discovery.py" --resolve-version "$SELECTED_VERSION")" || die "$(ui_msg "Could not verify selected MTProxyL release metadata." "Не удалось проверить метаданные выбранного релиза MTProxyL.")" "Не удалось проверить метаданные выбранного релиза MTProxyL."
  read -r UPSTREAM_COMMIT PINNED_ARCHIVE_SHA256 <<< "$release_pin"
  [[ "$UPSTREAM_COMMIT" =~ ^[0-9a-f]{40}$ && "$PINNED_ARCHIVE_SHA256" =~ ^[0-9a-f]{64}$ ]] || die "$(ui_msg "Selected release metadata is malformed." "Метаданные выбранного релиза имеют неверный формат.")" "Метаданные выбранного релиза имеют неверный формат."
fi

getent ahostsv4 "$SELFMASK_DOMAIN" >/dev/null 2>&1 || die "$(ui_msg "SELFMASK_DOMAIN has no resolvable IPv4 A record from this VPS." "Для SELFMASK_DOMAIN не найдена разрешаемая IPv4 A-запись с этого VPS.")" "Для SELFMASK_DOMAIN не найдена разрешаемая IPv4 A-запись с этого VPS."
# WEB is intentionally disabled during bootstrap. Its DNS and :443 path are
# checked by the later WEB/cutover preflight, not by this temporary MTProto leg.

info "$(ui_msg "MTProxyL upstream version: $UPSTREAM_VERSION" "Версия upstream MTProxyL: $UPSTREAM_VERSION")" "Версия upstream MTProxyL: $UPSTREAM_VERSION"
if [[ -n "$UPSTREAM_COMMIT" ]]; then info "$(ui_msg "Resolved upstream commit: $UPSTREAM_COMMIT" "Разрешённый upstream commit: $UPSTREAM_COMMIT")" "Разрешённый upstream commit: $UPSTREAM_COMMIT"; fi
info "$(ui_msg "Bootstrap TCP port: $bootstrap_port" "Временный TCP-порт bootstrap: $bootstrap_port")" "Временный TCP-порт bootstrap: $bootstrap_port"
info "$(ui_msg "Existing public Xray listener on :443 verified; loopback :$xray_port is checked later before SNI bootstrap." "Существующий публичный Xray listener :443 проверен; loopback :$xray_port будет проверен отдельно перед включением SNI bootstrap.")" "Существующий публичный Xray listener :443 проверен; loopback :$xray_port будет проверен отдельно перед включением SNI bootstrap."
info "$(ui_msg "Selfmask DNS passed. WEB remains disabled during the :24443 bootstrap phase." "DNS Selfmask проверен. WEB остаётся выключенным на этапе bootstrap через :24443.")" "DNS Selfmask проверен. WEB остаётся выключенным на этапе bootstrap через :24443."

if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then
  warn "$(ui_msg "UFW is active. MTProxyL Selfmask Let's Encrypt path adds ALLOW rules for TCP/80 and TCP/443." "UFW активен. Сценарий Selfmask Let's Encrypt MTProxyL добавляет правила ALLOW для TCP/80 и TCP/443.")" "UFW активен. Сценарий Selfmask Let's Encrypt MTProxyL добавляет правила ALLOW для TCP/80 и TCP/443."
  warn "$(ui_msg "This wrapper does not change UFW. TCP/$bootstrap_port will remain blocked until a separate operator-approved rule is added." "Этот wrapper не изменяет UFW. TCP/$bootstrap_port останется заблокированным, пока оператор отдельно не добавит разрешающее правило.")" "Этот wrapper не изменяет UFW. TCP/$bootstrap_port останется заблокированным, пока оператор отдельно не добавит разрешающее правило."
fi

if [[ "$MODE" == "--check" ]]; then
  info "$(ui_msg "Preflight only: no MTProxyL installer, firewall rule or service was changed." "Только предварительная проверка: установщик MTProxyL, правила firewall и службы не изменялись.")" "Только предварительная проверка: установщик MTProxyL, правила firewall и службы не изменялись."
  exit 0
fi

[[ -t 0 && -t 1 ]] || die "$(ui_msg "Interactive controlling TTY required. Run through the Server Deployment MTProxyL stage." "Требуется интерактивный управляющий TTY. Запусти через этап MTProxyL в Server Deployment.")" "Требуется интерактивный управляющий TTY. Запусти через этап MTProxyL в Server Deployment."
export MTPROXYL_BRANCH="$UPSTREAM_COMMIT"

info "$(ui_msg "Starting MTProxyL $SELECTED_VERSION bootstrap (Manager / binary Telemt / MTProto only / embedded HAProxy / WEB disabled)." "Запуск bootstrap MTProxyL $SELECTED_VERSION (Manager / binary Telemt / только MTProto / встроенный HAProxy / WEB выключен).")" "Запуск bootstrap MTProxyL $SELECTED_VERSION (Manager / binary Telemt / только MTProto / встроенный HAProxy / WEB выключен)."
PATCHED_INSTALLER="$(mktemp "${TMPDIR:-/tmp}/mtproxyl-${SELECTED_VERSION}-verified.XXXXXX")" || die "$(ui_msg "Could not create a temporary MTProxyL installer copy." "Не удалось создать временную копию установщика MTProxyL.")" "Не удалось создать временную копию установщика MTProxyL."
trap 'rm -f -- "${PATCHED_INSTALLER:-}"' EXIT
python3 "$SD_ROOT/scripts/mtproxyl_pinned_installer.py" \
  --source "$UPSTREAM_INSTALLER" \
  --destination "$PATCHED_INSTALLER" \
  --expected-sha256 "$PINNED_ARCHIVE_SHA256" \
  --bootstrap || die "$(ui_msg "Could not add the immutable archive digest check to the pinned installer." "Не удалось добавить проверку закреплённой суммы архива в установщик.")" "Не удалось добавить проверку закреплённой суммы архива в установщик."
chmod 0700 "$PATCHED_INSTALLER"
export MTPROXYL_EXPECTED_ARCHIVE_SHA256="$PINNED_ARCHIVE_SHA256"
export MTPROXYL_BINENGINE_PATCHER="$SD_ROOT/scripts/mtproxyl_pinned_installer.py"
export MTPROXYL_TELEMT_RESOLVER="$SD_ROOT/scripts/telemt_release_discovery.py"
[[ -r "$MTPROXYL_TELEMT_RESOLVER" ]] || die "$(ui_msg "Telemt release resolver is missing." "Не найден resolver релизов Telemt.")" "Не найден resolver релизов Telemt."
python3 -m py_compile "$MTPROXYL_TELEMT_RESOLVER" || die "$(ui_msg "Telemt release resolver failed Python syntax validation." "Resolver релизов Telemt не прошёл проверку Python.")" "Resolver релизов Telemt не прошёл проверку Python."
bash "$PATCHED_INSTALLER" -- \
  --mode manager \
  --engine binary \
  --proxy-mode mtproto \
  --port "$bootstrap_port" \
  --web no \
  --front haproxy \
  --selfmask "$SELFMASK_DOMAIN" \
  --selfmask-cert letsencrypt \
  --zapret2 no \
  --syn-limiter off \
  --meko no
