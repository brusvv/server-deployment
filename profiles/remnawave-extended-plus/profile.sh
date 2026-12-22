#!/usr/bin/env bash
# shellcheck disable=SC2034
# Extended+ is the foreign single-host role: Panel + Node and guarded routing.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-extended-plus"
# shellcheck disable=SC2034
PROFILE_TITLE="Remnawave Extended+ — зарубежный сервер с защитой"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Расширенная установка на одном зарубежном сервере: панель Remnawave + локальный узел Node. Обязательные этапы: общий API-токен для Config Profile и настройка защиты — Client Whitelist, Xray Server RU Guard и nftables RU Guard, действующий на всём хосте. Профиль предназначен для одиночного зарубежного сервера, а не для VPS A / RU Entry или VPS B / Cascade Exit."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  proxy-stack
  validate
  routing-protection
  warp-masque
)

# Panel API auth and Routing & Protection are required. Proxy extras and WARP remain optional.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(backup proxy-stack warp-masque)
