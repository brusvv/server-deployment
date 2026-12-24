#!/usr/bin/env bash
# shellcheck disable=SC2034
# Minimal single-host Remnawave installation: Panel + local Node only.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-standard"
# shellcheck disable=SC2034
PROFILE_TITLE="Стандартная установка Remnawave — панель + узел"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Установка через eGamesAPI: панель Remnawave + локальный узел Node, а также встроенная страница подписок и обратный прокси. После проверки контейнеров можно отдельно настроить общий API-токен Remnawave; отказ от него не блокирует базовую установку. Разработчики eGamesAPI не рекомендуют совмещать Panel и Node на одном сервере для production."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  validate
)

# Backup and API authentication are optional; API setup can be configured later from Manage server.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(backup api)
