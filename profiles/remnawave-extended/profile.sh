#!/usr/bin/env bash
# shellcheck disable=SC2034
# Extended single-host profile with optional proxy and routing integrations.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-extended"
# shellcheck disable=SC2034
PROFILE_TITLE="Remnawave + дополнительные компоненты"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Расширенное развёртывание через eGamesAPI: Panel + локальная Node, общий Remnawave API token, сетевой адаптер и единый необязательный входящий стек MTProxyL + HAProxy; WARP/MASQUE настраивается отдельно. Upstream не рекомендует объединённый Panel + Node режим для production. HAProxy адаптирует конфигурацию MTProxyL и требует готовый Xray loopback inbound."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  adapter
  proxy-stack
  validate
  warp-masque
)

# These components are optional; the core eGamesAPI Panel + Node stage is mandatory.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(api proxy-stack warp-masque)
