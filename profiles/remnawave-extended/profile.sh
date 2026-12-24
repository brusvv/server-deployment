#!/usr/bin/env bash
# shellcheck disable=SC2034
# Extended single-host profile with optional proxy and routing integrations.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-extended"
# shellcheck disable=SC2034
PROFILE_TITLE="Remnawave — расширенная установка"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Расширенное развёртывание через eGamesAPI: панель Remnawave + локальный узел Node, общий API-токен и единый необязательный входящий стек Xray + MTProxyL + HAProxy. WARP/MASQUE настраивается отдельно. Разработчики eGamesAPI не рекомендуют совмещать Panel и Node на одном сервере для production. HAProxy использует конфигурацию MTProxyL и требует заранее подготовленный loopback inbound Xray."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  proxy-stack
  validate
  warp-masque
)

# Backup and these integrations are optional; the core eGamesAPI Panel + Node stage is mandatory.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(backup api proxy-stack warp-masque)
