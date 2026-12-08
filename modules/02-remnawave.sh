#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

# Resolve the current upstream default branch at install time. The actual
# commit and SCRIPT_VERSION are recorded after resolution; no release is pinned.
readonly EGAMES_REPO="https://github.com/eGamesAPI/remnawave-reverse-proxy.git"
readonly EGAMES_BRANCH="main"

if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  if ! command -v docker >/dev/null 2>&1; then
    warn "Docker is not installed; eGamesAPI/Remnawave is not ready on this host."
  else
    containers="$(docker ps -a --format '{{.Names}} {{.Status}}' 2>/dev/null)" ||
      die "Could not inspect Docker containers in check-only mode."
    if [[ -n "$containers" ]]; then
      printf '%s\n' "$containers" | grep -E '^(remnawave-db|remnawave-redis|remnawave|remnawave-nginx|remnawave-subscription-page|remnanode) ' || true
    else
      warn "No Docker containers found; eGamesAPI/Remnawave has not been installed."
    fi
  fi
  info "Check-only: no eGamesAPI source was fetched, no installer was run and no containers or files were changed."
  exit 0
fi

if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
  ui_title="Установка Remnawave"
  ui_source="Источник: eGamesAPI, актуальный upstream branch $EGAMES_BRANCH."
  ui_latest="Будут загружены актуальные версия и commit из upstream."
  ui_path_title="Путь выбора в меню eGamesAPI"
  ui_main_menu="Главное меню: [1] Install Remnawave Components"
  ui_submenu="Подменю: [1] Install panel and node on one server"
  ui_path_value="Ваш выбор: 1 → 1"
  ui_combined_warning="Комбинированный режим Panel + Node upstream не рекомендует для production."
  ui_combined_detail="Для production upstream рекомендует раздельные режимы Panel-only / Node-only."
  ui_dependency_warning="Upstream может использовать изменяемые Docker image tags и динамические зависимости."
  ui_image_limit="В Compose используются изменяемые теги Docker-образов (включая backend:3 и latest)."
  ui_source_limit="При отсутствии bundled-модулей/языковых файлов возможна загрузка из SOURCE_BRANCH=main."
  ui_docker_limit="Установщик может динамически загружать установщик Docker."
  ui_pin_summary="Фактические версия, commit и локальные image IDs/digests будут записаны в state."
  ui_confirm="Понимаю ограничение комбинированной установки Panel + Node; продолжить?"
  ui_declined="Установка eGamesAPI не подтверждена."
  ui_choice_hint="Путь выбора eGamesAPI: 1 → 1 (Panel + Node на одном сервере)."
else
  ui_title="Remnawave installation"
  ui_source="Source: eGamesAPI current upstream branch $EGAMES_BRANCH."
  ui_latest="The latest upstream version and commit will be resolved before installation."
  ui_path_title="Selection path in the eGamesAPI menu"
  ui_main_menu="Main menu: [1] Install Remnawave Components"
  ui_submenu="Submenu: [1] Install panel and node on one server"
  ui_path_value="Selection: 1 → 1"
  ui_combined_warning="Upstream does not recommend combined Panel + Node mode for production."
  ui_combined_detail="For production, upstream recommends separate Panel-only / Node-only deployments."
  ui_dependency_warning="Upstream may use mutable Docker image tags and dynamically resolved dependencies."
  ui_image_limit="The generated Compose file uses mutable Docker image tags (including backend:3 and latest)."
  ui_source_limit="Missing bundled modules or language files may be fetched from SOURCE_BRANCH=main."
  ui_docker_limit="The installer may download Docker's installer dynamically."
  ui_pin_summary="Resolved version, commit and local image IDs/digests will be recorded in protected state."
  ui_confirm="I understand the single-server Panel + Node limitation; continue with eGamesAPI?"
  ui_declined="eGamesAPI installation was not confirmed."
  ui_choice_hint="eGamesAPI menu path: 1 → 1 (Panel + Node on one server)."
fi

_ui_heading "$ui_title"
_ui_status info "$ui_source"
_ui_status info "$ui_latest"

_ui_step "1" "$ui_path_title"
printf "  %s\n" "$ui_main_menu"
printf "  %s\n" "$ui_submenu"
printf "  "
_ui_color "1;36" "$ui_path_value"
printf "\n"

_ui_note warning "$ui_combined_warning"
printf "  %s\n" "$ui_combined_detail"

_ui_note danger "$ui_dependency_warning"
printf "  • %s\n" "$ui_image_limit"
printf "  • %s\n" "$ui_source_limit"
printf "  • %s\n" "$ui_docker_limit"
printf "  %s\n" "$ui_pin_summary"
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
info "$ui_choice_hint"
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
