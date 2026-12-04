#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

# Pin eGamesAPI to a reviewed upstream commit. The complete checkout is used
# so its bundled src/ modules are loaded locally instead of tracking main.
readonly EGAMES_REPO="https://github.com/eGamesAPI/remnawave-reverse-proxy.git"
readonly EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"
readonly EGAMES_VERSION="3.8.4"

if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
  cat <<'EOF'
Установка Remnawave через eGamesAPI из зафиксированного коммита.
Для профиля «один сервер» выберите:
  1. Install Remnawave Components
  1. Install panel and node on one server

ВНИМАНИЕ: upstream eGamesAPI не рекомендует комбинированный режим Panel + Node
для production. Для production рекомендуются отдельные режимы Panel-only / Node-only.

Коммит скрипта eGamesAPI зафиксирован, но в генерируемом Compose используются
изменяемые теги образов (включая backend:3 и latest). При отсутствии встроенных
модулей/языковых файлов возможна загрузка из SOURCE_BRANCH=main; также установщик
может динамически загрузить установщик Docker. Фиксация коммита не фиксирует эти
зависимости и теги образов.
EOF
else
  cat <<'EOF'
eGamesAPI Remnawave Reverse-Proxy will be launched from a pinned source commit.
For this single-host profile, select:
  1. Install Remnawave Components
  1. Install panel and node on one server

IMPORTANT: eGamesAPI documents the combined Panel + Node mode as not recommended
for production. It recommends separate Panel-only / Node-only deployment modes.

The eGamesAPI script commit is pinned, but its generated Compose file uses mutable
image tags (including backend:3 and latest tags). It also uses SOURCE_BRANCH=main
for fallback module/language downloads when bundled files are missing, and may fetch
Docker's installer dynamically. Pinning the script commit does not pin those
dependencies or image tags.
EOF
fi

if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
  confirm "Понимаю ограничение комбинированной установки Panel + Node; продолжить?" ||
    die "Установка eGamesAPI не подтверждена."
else
  confirm "I understand the single-server Panel + Node limitation; continue with eGamesAPI?" ||
    die "eGamesAPI installation was not confirmed."
fi

[[ -r /dev/tty && -w /dev/tty ]] ||
  die "eGamesAPI setup requires an interactive terminal."

# Reuse configured values; ask only for domains that are still missing.
read_domain() {
  local prompt="$1" value="${2:-}"
  if [[ -z "$value" ]]; then
    while true; do
      read -r -p "$prompt " value </dev/tty || die "Could not read domain from the terminal."
      [[ -n "$value" ]] && break
      if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
        printf 'Домен обязателен.\n' >&2
      else
        printf 'A domain value is required.\n' >&2
      fi
    done
  else
    if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
      printf 'Используется значение из config/domains.env: %s\n' "$prompt" >&2
    else
      printf 'Using configured value for %s\n' "$prompt" >&2
    fi
  fi
  printf '%s' "$value"
}

if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
  PANEL_DOMAIN="$(read_domain 'Домен панели Remnawave (например, panel.example.com):' "${PANEL_DOMAIN:-}")"
  SUBSCRIPTION_DOMAIN="$(read_domain 'Домен страницы подписок (например, sub.example.com):' "${SUBSCRIPTION_DOMAIN:-${SUB_DOMAIN:-}}")"
  SELFSTEAL_DOMAIN="$(read_domain 'Домен Node Selfsteal (например, node.example.com):' "${SELFSTEAL_DOMAIN:-}")"
else
  PANEL_DOMAIN="$(read_domain 'Panel domain (e.g. panel.example.com):' "${PANEL_DOMAIN:-}")"
  SUBSCRIPTION_DOMAIN="$(read_domain 'Subscription domain (e.g. sub.example.com):' "${SUBSCRIPTION_DOMAIN:-${SUB_DOMAIN:-}}")"
  SELFSTEAL_DOMAIN="$(read_domain 'Node Selfsteal domain (e.g. node.example.com):' "${SELFSTEAL_DOMAIN:-}")"
fi
# eGamesAPI's combined installer expects SUB_DOMAIN; keep the project-facing
# name SUBSCRIPTION_DOMAIN in domains.env and bridge it here.
SUB_DOMAIN="$SUBSCRIPTION_DOMAIN"
export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE

have git || die "git is required to retrieve the pinned eGamesAPI source."

work_dir="$(mktemp -d /tmp/egamesapi-installer.XXXXXX)"
cleanup() { rm -rf -- "$work_dir"; }
trap cleanup EXIT

git -C "$work_dir" init -q
git -C "$work_dir" remote add origin "$EGAMES_REPO"
git -C "$work_dir" fetch --quiet --depth 1 origin "$EGAMES_COMMIT" ||
  die "Could not fetch pinned eGamesAPI commit $EGAMES_COMMIT."
git -C "$work_dir" checkout --quiet --detach FETCH_HEAD
actual_commit="$(git -C "$work_dir" rev-parse HEAD)"
[[ "$actual_commit" == "$EGAMES_COMMIT" ]] ||
  die "eGamesAPI source commit mismatch: expected $EGAMES_COMMIT, got $actual_commit."

installer="$work_dir/install_remnawave.sh"
[[ -s "$installer" && -d "$work_dir/src" ]] ||
  die "Pinned eGamesAPI checkout is missing the installer or bundled src directory."
grep -Fq "SCRIPT_VERSION=\"$EGAMES_VERSION\"" "$installer" ||
  die "Pinned eGamesAPI installer version does not match expected $EGAMES_VERSION."
head -n 1 "$installer" | grep -q '^#!/bin/bash$' ||
  die "Downloaded eGamesAPI installer has an unexpected file header."
python3 "$SD_ROOT/lib/egamesapi-prefill.py" "$work_dir" ||
  die "Could not safely prepare eGamesAPI language/domain prefill."
bash -n "$installer" || die "Patched eGamesAPI installer failed bash syntax validation."

info "Launching eGamesAPI $EGAMES_VERSION ($EGAMES_COMMIT)."
info "Choose menu item 1, then item 1 (Panel + Node on one server)."
if ! ( : > /dev/tty ) 2>/dev/null; then die "The eGamesAPI installer requires a controlling TTY; refusing to run where its generated admin credentials could be captured in logs."; fi
info "eGamesAPI interactive output is sent directly to the terminal and is not written to the run log because its completion banner contains admin credentials."
if bash "$installer" > /dev/tty 2>&1; then
  info "eGamesAPI installer completed; sensitive interactive output was not persisted."
else
  status=$?
  err "eGamesAPI installer failed with exit code $status; review the terminal output (not stored in the run log)."
  exit "$status"
fi

have docker || die "eGamesAPI returned without making the Docker CLI available."
bash "$SD_ROOT/checks/remnawave-container-audit.sh"

# Harden the generated Nginx response before declaring the eGamesAPI stage complete.
# The helper backs up the host config, validates it inside the container and reloads
# only remnawave-nginx; it is idempotent and restores the backup on failure.
bash "$SD_ROOT/checks/remnawave-nginx-hardening.sh" --apply
