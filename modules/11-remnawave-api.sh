#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

state_file="${SD_REMNAWAVE_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json}"
whitelist_state_file="${SD_CLIENT_WHITELIST_API_STATE_FILE:-${STATE_DIR:-/var/lib/server-deployment}/remnawave/client-whitelist-api.json}"
extended_plus_required=0
if [[ "${SD_INSTALL_PROFILE:-}" == "remnawave-extended-plus" ]]; then
  extended_plus_required=1
  info "$(sd_msg "Extended+ requires the shared Server Deployment API token for Config Profiles, subscription protection and diagnostics. Declining setup or failing validation stops Extended+ before Routing & Protection." "Для Extended+ требуется общий API-токен Server Deployment: он используется для Config Profiles, защиты подписок и диагностики. Отказ от настройки или ошибка проверки остановит Extended+ до этапа «Маршрутизация и защита».")"
fi

if (( extended_plus_required )); then
  info "$(sd_msg "Extended+ API setup provisions one least-privilege token named server-deployment for all Server Deployment API consumers." "Настройка API для Extended+ создаёт один токен server-deployment с минимально необходимыми правами для всех API-модулей Server Deployment.")"
fi

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  if python3 "$SD_ROOT/lib/remnawave_api.py" status --state-file "$state_file"; then
    info "$(sd_msg "Shared Server Deployment API token is configured." "Общий API-токен Server Deployment настроен.")"
  else
    result=$?
    if (( result == 10 )); then
      info "$(sd_msg "Shared Server Deployment API token is not configured; no changes made in check/dry-run mode." "Общий API-токен Server Deployment не настроен. В режиме check/dry-run изменения не вносятся.")"
    else
      warn "$(sd_msg "Could not read shared Remnawave API state; inspect its permissions and JSON." "Не удалось прочитать состояние общего API Remnawave. Проверь права доступа и корректность JSON-файла.")"
    fi
  fi
  exit 0
fi

if [[ ! -r /dev/tty || ! -w /dev/tty ]]; then
  if (( extended_plus_required )); then
    warn "$(sd_msg "Extended+ cannot continue without an interactive API-token setup; Routing & Protection will not run." "Extended+ не может продолжить без интерактивной настройки API-токена. Этап «Маршрутизация и защита» запущен не будет.")"
  else
    info "$(sd_msg "Shared Server Deployment API token setup skipped: no controlling terminal is available." "Настройка общего API-токена Server Deployment пропущена: управляющий терминал недоступен.")"
  fi
  exit 10
fi

# The stage runner tees ordinary output to the protected run log. Send the
# credential prompt and API setup UI directly to the controlling TTY instead.
if (( extended_plus_required )); then
  if python3 "$SD_ROOT/lib/remnawave_api.py" configure-extended-plus --state-file "$state_file" --whitelist-state-file "$whitelist_state_file" </dev/tty >/dev/tty 2>/dev/tty; then
    info "$(sd_msg "Extended+ API credentials setup completed." "Настройка учётных данных API для Extended+ завершена.")"
  else
    result=$?
    warn "$(sd_msg "Extended+ API token setup failed. The profile stops before Routing & Protection; resolve the API issue, then continue from the api stage; do not rerun the whole profile." "Не удалось настроить API-токен Extended+. Профиль остановится до этапа «Маршрутизация и защита». Устрани проблему API и продолжи с этапа api; весь профиль повторно не запускай.")"
    exit 11
  fi
elif python3 "$SD_ROOT/lib/remnawave_api.py" initial --state-file "$state_file" </dev/tty >/dev/tty 2>/dev/tty; then
  info "$(sd_msg "Shared Server Deployment API token setup completed." "Настройка общего API-токена Server Deployment завершена.")"
else
  result=$?
  if (( result == 10 )); then
    if (( extended_plus_required )); then
      warn "$(sd_msg "Extended+ API setup was declined. The profile stops before Routing & Protection; configure the token from Manage server, then continue from the api stage; do not rerun the whole profile." "Настройка API для Extended+ отклонена. Профиль остановится до этапа «Маршрутизация и защита». Настрой токен через меню управления сервером и продолжи с этапа api; весь профиль повторно не запускай.")"
    else
      info "$(sd_msg "Shared Server Deployment API token setup skipped; it can be configured later from Manage server." "Настройка общего API-токена Server Deployment пропущена. Её можно выполнить позже через меню управления сервером.")"
      # Preserve the installer contract: 10 means an intentional optional skip.
      exit 10
    fi
  else
    if (( extended_plus_required )); then
      warn "$(sd_msg "Extended+ API setup failed. The base Remnawave components remain installed, but the profile stops before Routing & Protection; resolve the API issue, then continue from the api stage; do not rerun the whole profile." "Не удалось настроить API Extended+. Базовые компоненты Remnawave остаются установленными, но профиль остановится до этапа «Маршрутизация и защита». Устрани проблему API и продолжи с этапа api; весь профиль повторно не запускай.")"
    else
      warn "$(sd_msg "Shared Server Deployment API token setup did not complete. Base Remnawave installation remains intact; retry from Manage server." "Настройка общего API-токена Server Deployment не завершилась. Базовая установка Remnawave сохранена; повтори настройку через меню управления сервером.")"
    fi
  fi
  # Return a failure status; installer/main.sh decides whether the current
  # profile declared this API stage optional or mandatory.
  exit 11
fi
