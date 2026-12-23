#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/egamesapi-install-state.sh"
require_root

# Fresh-install hand-off only: never replay the pinned upstream installer over
# an existing or partially-created Panel/Node deployment.
egamesapi_install_state_check

# Pin eGamesAPI to a reviewed upstream commit. The complete checkout is used
# so its bundled src/ modules are loaded locally instead of tracking main.
readonly EGAMES_REPO="https://github.com/eGamesAPI/remnawave-reverse-proxy.git"
readonly EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"
readonly EGAMES_TREE_SHA="1d489eea6bbcc9744896c0f40436302b7c829ab8"
readonly EGAMES_VERSION="3.8.4"

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  ui_title="Установка Remnawave"
  ui_source="Источник: eGamesAPI $EGAMES_VERSION."
  ui_pinned="Коммит и Git tree установщика закреплены: $EGAMES_COMMIT / $EGAMES_TREE_SHA."
  ui_path_title="Путь выбора в меню eGamesAPI"
  ui_main_menu="Главное меню: [1] Установка компонентов Remnawave (Install Remnawave Components)"
  ui_submenu="Подменю: [1] Установить панель и узел на одном сервере (Install panel and node on one server)"
  ui_path_value="Ваш выбор: 1 → 1"
  ui_combined_warning="Разработчики eGamesAPI не рекомендуют комбинированную установку Panel + Node для production."
  ui_combined_detail="Для production рекомендуется раздельное размещение: только Panel или только Node."
  ui_dependency_warning="Закреплённый коммит не гарантирует неизменность всего окружения установки."
  ui_image_limit="В Compose используются изменяемые теги Docker-образов, включая backend:3 и latest."
  ui_source_limit="Если bundled-модули или языковые файлы отсутствуют, установщик может загрузить их из SOURCE_BRANCH=main."
  ui_docker_limit="Установщик может дополнительно загрузить установщик Docker во время выполнения."
  ui_pin_summary="Закрепление коммита скрипта не фиксирует версии всех его зависимостей."
  ui_confirm="Я понимаю ограничения комбинированной установки Panel + Node. Продолжить?"
  ui_declined="Установка eGamesAPI не подтверждена."
  ui_choice_hint="Путь в меню eGamesAPI: 1 → 1 (Panel + Node на одном сервере)."
  ui_backend_warning="Управляемый сценарий поддерживает только Nginx. Выбор Caddy будет отменён до установки или удаления существующей конфигурации."
else
  ui_title="Remnawave installation"
  ui_source="Source: eGamesAPI $EGAMES_VERSION."
  ui_pinned="Installer commit and Git tree pinned: $EGAMES_COMMIT / $EGAMES_TREE_SHA."
  ui_path_title="Selection path in the eGamesAPI menu"
  ui_main_menu="Main menu: [1] Install Remnawave Components"
  ui_submenu="Submenu: [1] Install panel and node on one server"
  ui_path_value="Selection: 1 → 1"
  ui_combined_warning="Upstream does not recommend combined Panel + Node mode for production."
  ui_combined_detail="For production, upstream recommends separate Panel-only / Node-only deployments."
  ui_dependency_warning="Pinning the installer commit does not pin the entire installation environment."
  ui_image_limit="The generated Compose file uses mutable Docker image tags (including backend:3 and latest)."
  ui_source_limit="Missing bundled modules or language files may be fetched from SOURCE_BRANCH=main."
  ui_docker_limit="The installer may download Docker's installer dynamically."
  ui_pin_summary="Pinning the script commit does not make all dependencies immutable."
  ui_confirm="I understand the single-server Panel + Node limitation; continue with eGamesAPI?"
  ui_declined="eGamesAPI installation was not confirmed."
  ui_choice_hint="eGamesAPI menu path: 1 → 1 (Panel + Node on one server)."
  ui_backend_warning="The managed installation path supports Nginx only. Caddy is rejected before install or destructive reinstall."
fi

_ui_heading "$ui_title"
_ui_status info "$ui_source"
_ui_status info "$ui_pinned"
_ui_note warning "$ui_backend_warning"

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
confirm "$ui_confirm" || die "$ui_declined"

[[ -r /dev/tty && -w /dev/tty ]] ||
  die "$(sd_msg "eGamesAPI setup requires an interactive terminal." "Для установки eGamesAPI требуется интерактивный терминал.")"

# Reuse configured values; ask only for domains that are still missing.
read_domain() {
  local prompt="$1" value="${2:-}"
  if [[ -z "$value" ]]; then
    while true; do
      read -r -p "$prompt " value </dev/tty || die "$(sd_msg "Could not read domain from the terminal." "Не удалось получить домен из терминала.")"
      [[ -n "$value" ]] && break
      if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
        printf 'Домен обязателен.\n' >&2
      else
        printf 'A domain value is required.\n' >&2
      fi
    done
  else
    if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
      printf 'Используется значение из config/domains.env: %s\n' "$prompt" >&2
    else
      printf 'Using configured value for %s\n' "$prompt" >&2
    fi
  fi
  printf '%s' "$value"
}

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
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
SERVER_DEPLOYMENT_API_HELPER="$SD_ROOT/lib/remnawave_api.py"
SERVER_DEPLOYMENT_SECRET_HELPER="$SD_ROOT/lib/remnanode-secret.py"
SERVER_DEPLOYMENT_BACKUP_HELPER_PIN="$SD_ROOT/lib/backup-restore-source-pin.py"
SERVER_DEPLOYMENT_COMPOSE_GATE="$SD_ROOT/lib/dependency_lock_gate.py"
SERVER_DEPLOYMENT_DIGEST_HELPER="$SD_ROOT/lib/egamesapi-digest-admission.py"
[[ -s "$SERVER_DEPLOYMENT_BACKUP_HELPER_PIN" ]] ||
  die "$(sd_msg "Server Deployment backup/restore source pin helper is missing." "Не найден модуль Server Deployment для закрепления источника Backup/Restore.")"
[[ -s "$SERVER_DEPLOYMENT_SECRET_HELPER" ]] ||
  die "$(sd_msg "Server Deployment Node secret helper is missing." "Не найден модуль Server Deployment для безопасной настройки SECRET_KEY Node.")"
[[ -s "$SERVER_DEPLOYMENT_API_HELPER" ]] ||
  die "$(sd_msg "Server Deployment Remnawave API helper is missing." "Не найден модуль Server Deployment для работы с API Remnawave.")"
[[ -s "$SERVER_DEPLOYMENT_COMPOSE_GATE" ]] ||
  die "$(sd_msg "Server Deployment Compose digest gate is missing." "Не найден модуль Server Deployment для проверки digest в Compose.")"
[[ -s "$SERVER_DEPLOYMENT_DIGEST_HELPER" ]] ||
  die "$(sd_msg "Server Deployment eGamesAPI digest admission helper is missing." "Не найден модуль Server Deployment для закрепления образов eGamesAPI.")"
SERVER_DEPLOYMENT_MANAGED_INSTALL=1
export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE SERVER_DEPLOYMENT_API_HELPER SERVER_DEPLOYMENT_SECRET_HELPER SERVER_DEPLOYMENT_BACKUP_HELPER_PIN SERVER_DEPLOYMENT_COMPOSE_GATE SERVER_DEPLOYMENT_DIGEST_HELPER SERVER_DEPLOYMENT_MANAGED_INSTALL

have git || die "$(sd_msg "git is required to retrieve the pinned eGamesAPI source." "Для загрузки закреплённой версии eGamesAPI требуется git.")"

work_dir="$(mktemp -d /tmp/egamesapi-installer.XXXXXX)"
cleanup() { rm -rf -- "$work_dir"; }
trap cleanup EXIT

git -C "$work_dir" init -q
git -C "$work_dir" remote add origin "$EGAMES_REPO"
git -C "$work_dir" fetch --quiet --depth 1 origin "$EGAMES_COMMIT" ||
  die "$(sd_msg "Could not fetch pinned eGamesAPI commit $EGAMES_COMMIT." "Не удалось получить закреплённый коммит eGamesAPI $EGAMES_COMMIT.")"
git -C "$work_dir" checkout --quiet --detach FETCH_HEAD
actual_commit="$(git -C "$work_dir" rev-parse HEAD)"
[[ "$actual_commit" == "$EGAMES_COMMIT" ]] ||
  die "$(sd_msg "eGamesAPI source commit mismatch: expected $EGAMES_COMMIT, got $actual_commit." "Коммит исходников eGamesAPI не совпадает с ожидаемым: ожидался $EGAMES_COMMIT, получен $actual_commit.")"
actual_tree="$(git -C "$work_dir" rev-parse 'HEAD^{tree}')"
[[ "$actual_tree" == "$EGAMES_TREE_SHA" ]] ||
  die "$(sd_msg "eGamesAPI source tree mismatch: expected $EGAMES_TREE_SHA, got $actual_tree." "Git tree eGamesAPI не совпадает с ожидаемым: ожидался $EGAMES_TREE_SHA, получен $actual_tree.")"

installer="$work_dir/install_remnawave.sh"
[[ -s "$installer" && -d "$work_dir/src" ]] ||
  die "$(sd_msg "Pinned eGamesAPI checkout is missing the installer or bundled src directory." "В закреплённой копии eGamesAPI отсутствует установщик или каталог bundled src.")"
grep -Fq "SCRIPT_VERSION=\"$EGAMES_VERSION\"" "$installer" ||
  die "$(sd_msg "Pinned eGamesAPI installer version does not match expected $EGAMES_VERSION." "Версия установщика eGamesAPI не совпадает с ожидаемой $EGAMES_VERSION.")"
head -n 1 "$installer" | grep -q '^#!/bin/bash$' ||
  die "$(sd_msg "Downloaded eGamesAPI installer has an unexpected file header." "У загруженного установщика eGamesAPI неожиданный заголовок файла.")"
dependency_lock_dir="/var/lib/server-deployment/dependency-locks"
dependency_lock_path="$(python3 "$SERVER_DEPLOYMENT_DIGEST_HELPER" "$work_dir" "$EGAMES_COMMIT" "$EGAMES_TREE_SHA" --lock-dir "$dependency_lock_dir")" ||
  die "$(sd_msg "Could not resolve and pin every eGamesAPI container image; installation is blocked before upstream execution." "Не удалось разрешить и закрепить все образы контейнеров eGamesAPI; установка остановлена до запуска upstream.")"
[[ -s "$dependency_lock_path" ]] ||
  die "$(sd_msg "The eGamesAPI dependency lock was not published." "Dependency lock eGamesAPI не был опубликован.")"
SERVER_DEPLOYMENT_DEPENDENCY_LOCK="$dependency_lock_path"
export SERVER_DEPLOYMENT_DEPENDENCY_LOCK SERVER_DEPLOYMENT_COMPOSE_GATE

python3 "$SD_ROOT/lib/egamesapi-prefill.py" "$work_dir" "$EGAMES_COMMIT" ||
  die "$(sd_msg "Could not safely prepare eGamesAPI language/domain prefill." "Не удалось безопасно подготовить язык и предварительное заполнение доменов eGamesAPI.")"
for upstream_shell in \
  "$installer" \
  "$work_dir/src/nginx/install_panel_node.sh" \
  "$work_dir/src/nginx/install_panel.sh" \
  "$work_dir/src/nginx/install_node.sh" \
  "$work_dir/src/nginx/install_sub.sh" \
  "$work_dir/src/modules/tinyauth.sh"; do
  bash -n "$upstream_shell" ||
    die "$(sd_msg "Patched eGamesAPI shell source failed syntax validation." "Изменённый shell-код eGamesAPI не прошёл проверку синтаксиса.")"
done

info "$(sd_msg "Launching eGamesAPI $EGAMES_VERSION ($EGAMES_COMMIT)." "Запускается eGamesAPI $EGAMES_VERSION ($EGAMES_COMMIT).")"
info "$ui_choice_hint"
if ! ( : > /dev/tty ) 2>/dev/null; then die "$(sd_msg "The eGamesAPI installer requires a controlling TTY; refusing to run where its generated admin credentials could be captured in logs." "Установщику eGamesAPI требуется управляющий терминал. Запуск без TTY запрещён, чтобы сгенерированные учётные данные администратора не попали в журналы.")"; fi
info "$(sd_msg "eGamesAPI interactive output is sent directly to the terminal and is not written to the run log because its completion banner contains admin credentials." "Интерактивный вывод eGamesAPI направляется прямо в терминал и не записывается в журнал: итоговый экран содержит учётные данные администратора.")"
if bash "$installer" > /dev/tty 2>&1; then
  info "$(sd_msg "eGamesAPI installer completed; sensitive interactive output was not persisted." "Установщик eGamesAPI завершил работу. Чувствительный интерактивный вывод не сохранялся.")"
else
  status=$?
  err "$(sd_msg "eGamesAPI installer failed with exit code $status; review the terminal output (not stored in the run log)." "Установщик eGamesAPI завершился с кодом $status. Проверь вывод в терминале: в журнал запуска он не сохранялся.")"
  exit "$status"
fi

have docker || die "$(sd_msg "eGamesAPI returned without making the Docker CLI available." "После завершения eGamesAPI команда Docker CLI недоступна.")"

bash "$SD_ROOT/checks/remnawave-container-audit.sh"

python3 "$SD_ROOT/checks/remnawave-dependency-lock-readback.py" \
  --lock "$SERVER_DEPLOYMENT_DEPENDENCY_LOCK" \
  --evidence-dir "$dependency_lock_dir/runtime-readback" ||
  die "$(sd_msg "Installed container RepoDigest provenance does not match the pre-install dependency lock." "RepoDigest установленных контейнеров не совпадают с dependency lock до установки.")"

# Harden the generated Nginx response before declaring the eGamesAPI stage complete.
# The helper backs up the host config, validates it inside the container and reloads
# only remnawave-nginx; it is idempotent and restores the backup on failure.
bash "$SD_ROOT/checks/remnawave-nginx-hardening.sh" --apply
