#!/usr/bin/env bash
# shellcheck disable=SC2034
# Minimal single-host Remnawave installation: Panel + local Node only.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-standard"
# shellcheck disable=SC2034
PROFILE_TITLE="Обычная установка Remnawave — Panel + Node"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Установка eGamesAPI: Remnawave Panel + локальная Node, а также bundled subscription page/reverse proxy. После проверки контейнеров можно отдельно настроить общий Remnawave API token; отказ от него не блокирует базовую установку. Важно: upstream не рекомендует комбинированный Panel + Node режим для production."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  validate
)

# API authentication is optional and can be configured later from Manage server.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(api)
