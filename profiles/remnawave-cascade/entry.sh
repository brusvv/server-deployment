#!/usr/bin/env bash
# shellcheck disable=SC2034
# VPS A is the Russian client-facing Entry.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-cascade-entry"
# shellcheck disable=SC2034
PROFILE_TITLE="Каскад Remnawave — VPS A / входной узел"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Подготовка VPS A в роли входного сервера для российских клиентов. Профиль выполняет предварительные проверки, создаёт резервную копию и устанавливает базовые системные пакеты. Он не устанавливает и не регистрирует Remnawave Node, не создаёт VLESS inbound и не настраивает маршрутизацию A→B. Панель, eGamesAPI, Exit Node и MTProxyL на этом сервере не устанавливаются."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  validate
)
