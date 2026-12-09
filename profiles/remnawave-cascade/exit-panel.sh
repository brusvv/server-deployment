#!/usr/bin/env bash
# shellcheck disable=SC2034
# VPS B hosts the Panel and local Exit Node, plus the separate MTProxy stack.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-cascade-exit-panel"
# shellcheck disable=SC2034
PROFILE_TITLE="Каскад Remnawave — VPS B / Panel + Exit"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Роль зарубежного сервера с Panel и локальным Exit Node через закреплённый eGamesAPI installer. После проверки Panel можно отдельно настроить общий Remnawave API token. Upstream не рекомендует объединённый Panel + Node режим для production. Входящий стек MTProxyL + HAProxy выбирается одним необязательным этапом и требует Xray на loopback. Живой A→B bridge автоматически не создаётся."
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
