#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

# Pin eGamesAPI to a reviewed upstream commit. The complete checkout is used
# so its bundled src/ modules are loaded locally instead of tracking main.
readonly EGAMES_REPO="https://github.com/eGamesAPI/remnawave-reverse-proxy.git"
readonly EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"
readonly EGAMES_VERSION="3.8.4"

if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then
  ui_title="Установка Remnawave"
  ui_source="Источник: eGamesAPI $EGAMES_VERSION."
  ui_pinned="Коммит установщика закреплён: $EGAMES_COMMIT."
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
else
  ui_title="Remnawave installation"
  ui_source="Source: eGamesAPI $EGAMES_VERSION."
  ui_pinned="Installer commit pinned: $EGAMES_COMMIT."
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
fi

_ui_heading "$ui_title"
_ui_status info "$ui_source"
_ui_status info "$ui_pinned"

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
[[ -s "$SERVER_DEPLOYMENT_API_HELPER" ]] ||
  die "$(sd_msg "Server Deployment Remnawave API helper is missing." "Не найден модуль Server Deployment для работы с API Remnawave.")"
export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE SERVER_DEPLOYMENT_API_HELPER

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

installer="$work_dir/install_remnawave.sh"
[[ -s "$installer" && -d "$work_dir/src" ]] ||
  die "$(sd_msg "Pinned eGamesAPI checkout is missing the installer or bundled src directory." "В закреплённой копии eGamesAPI отсутствует установщик или каталог bundled src.")"
grep -Fq "SCRIPT_VERSION=\"$EGAMES_VERSION\"" "$installer" ||
  die "$(sd_msg "Pinned eGamesAPI installer version does not match expected $EGAMES_VERSION." "Версия установщика eGamesAPI не совпадает с ожидаемой $EGAMES_VERSION.")"
head -n 1 "$installer" | grep -q '^#!/bin/bash$' ||
  die "$(sd_msg "Downloaded eGamesAPI installer has an unexpected file header." "У загруженного установщика eGamesAPI неожиданный заголовок файла.")"
python3 "$SD_ROOT/lib/egamesapi-prefill.py" "$work_dir" ||
  die "$(sd_msg "Could not safely prepare eGamesAPI language/domain prefill." "Не удалось безопасно подготовить язык и предварительное заполнение доменов eGamesAPI.")"
bash -n "$installer" || die "$(sd_msg "Patched eGamesAPI installer failed Bash syntax validation." "Установщик eGamesAPI после внесения изменений не прошёл проверку синтаксиса Bash.")"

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

# eGamesAPI 3.8.4 writes a literal placeholder for the bundled Node SECRET_KEY.
# The Panel generates the real JSON key only after an operator creates the Node.
compose_file="/opt/remnawave/docker-compose.yml"
if [[ -f "$compose_file" ]] && grep -Fq 'PUBLIC KEY FROM REMNAWAVE-PANEL' "$compose_file"; then
  _ui_note warning "$(sd_msg "The bundled Node still has eGamesAPI's placeholder SECRET_KEY." "В Node остался шаблонный SECRET_KEY от eGamesAPI.")"
  printf '%s\\n' "$(sd_msg "Open Remnawave → Nodes → Management, create the local Node, and copy its Secret Key. Paste the complete key below as one line; input is hidden." "Открой Remnawave → Nodes → Management, создай локальную Node и скопируй её Secret Key. Вставь полный ключ ниже одной строкой; ввод скрыт.")"
  local_secret=""
  IFS= read -r -s -p "$(sd_msg "Node SECRET_KEY: " "SECRET_KEY Node: ")" local_secret </dev/tty || die "$(sd_msg "Could not read Node SECRET_KEY." "Не удалось прочитать SECRET_KEY Node.")"
  printf '\\n'
  [[ -n "$local_secret" ]] || die "$(sd_msg "Node SECRET_KEY cannot be empty." "SECRET_KEY Node не может быть пустым.")"
  printf '%s' "$local_secret" | python3 "$SD_ROOT/lib/remnanode-secret.py" "$compose_file" ||
    die "$(sd_msg "The supplied Node SECRET_KEY is invalid; Compose was not restarted." "Переданный SECRET_KEY Node некорректен; Compose не перезапускался.")"
  unset local_secret
  (cd /opt/remnawave && docker compose config >/dev/null) ||
    die "$(sd_msg "Generated Compose configuration is invalid." "Сгенерированная конфигурация Compose некорректна.")"
  (cd /opt/remnawave && docker compose up -d --force-recreate remnanode) ||
    die "$(sd_msg "Could not recreate Remnawave Node with its generated key." "Не удалось пересоздать Remnawave Node с выданным ключом.")"
fi

bash "$SD_ROOT/checks/remnawave-container-audit.sh"

# Harden the generated Nginx response before declaring the eGamesAPI stage complete.
# The helper backs up the host config, validates it inside the container and reloads
# only remnawave-nginx; it is idempotent and restores the backup on failure.
bash "$SD_ROOT/checks/remnawave-nginx-hardening.sh" --apply
