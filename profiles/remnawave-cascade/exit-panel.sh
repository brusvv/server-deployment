#!/usr/bin/env bash
# shellcheck disable=SC2034
# VPS B hosts the Panel and local Exit Node, plus the separate MTProxy stack.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-cascade-exit-panel"
# shellcheck disable=SC2034
PROFILE_TITLE="Каскад Remnawave — VPS B / панель + выходной узел"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Роль зарубежного сервера с панелью Remnawave и локальным выходным узлом Node через закреплённый установщик eGamesAPI. После проверки панели можно отдельно настроить общий API-токен Remnawave. Разработчики eGamesAPI не рекомендуют совмещать Panel и Node на одном сервере для production. Входящий стек MTProxyL + HAProxy подключается одним необязательным этапом и требует Xray inbound на loopback. Рабочий A→B bridge автоматически не создаётся."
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

# These components are optional; the core eGamesAPI Panel + Node stage is mandatory.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(api proxy-stack warp-masque)
