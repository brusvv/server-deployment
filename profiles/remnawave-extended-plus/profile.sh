#!/usr/bin/env bash
# shellcheck disable=SC2034
# Extended+ is the foreign single-host role: Panel + Node and guarded routing.
# shellcheck disable=SC2034
PROFILE_ID="remnawave-extended-plus"
# shellcheck disable=SC2034
PROFILE_TITLE="Remnawave Extended+ — Foreign Single + защита"
# shellcheck disable=SC2034
PROFILE_DESCRIPTION="Расширенная одиночная установка Panel + локальная Node. Обязательные этапы: общий Config Profile API token и Routing & Protection — Client Whitelist, Xray Server RU Guard и host-wide nftables RU Guard. Предназначен для зарубежного одиночного сервера, не для VPS A / RU Entry и не для VPS B / Cascade Exit."
# shellcheck disable=SC2034
PROFILE_STAGES=(
  preflight
  backup
  system
  remnawave
  api
  adapter
  mtproxyl
  haproxy
  validate
  routing-protection
  warp-masque
)

# Panel API auth and Routing & Protection are required. Proxy extras and WARP remain optional.
# shellcheck disable=SC2034
PROFILE_OPTIONAL_STAGES=(backup mtproxyl haproxy warp-masque)
