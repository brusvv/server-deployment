#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]; then
  ui_title="Подготовка системы"
  ui_note="Будут установлены базовые сетевые и системные зависимости."
  ui_confirm="Установить обязательные пакеты и создать системные каталоги?"
  ui_declined="Обязательная подготовка системы отклонена; профиль не может продолжить работу."
  ui_step_update="Обновление индексов пакетов"
  ui_update_ok="Индексы пакетов обновлены."
  ui_update_error="Не удалось обновить индексы пакетов."
  ui_step_install="Установка обязательных пакетов"
  ui_install_ok="Обязательные пакеты установлены."
  ui_install_error="Не удалось установить обязательные пакеты."
  ui_step_dirs="Создание каталогов состояния и резервных копий"
  ui_complete="Системная подготовка завершена."
else
  ui_title="System preparation"
  ui_note="The required base networking and system dependencies will be installed."
  ui_confirm="Install required base packages and create system directories?"
  ui_declined="Required system preparation was declined; the profile cannot continue."
  ui_step_update="Updating package indexes"
  ui_update_ok="Package indexes updated."
  ui_update_error="Could not update package indexes."
  ui_step_install="Installing required packages"
  ui_install_ok="Required packages installed."
  ui_install_error="Could not install required packages."
  ui_step_dirs="Creating state and backup directories"
  ui_complete="System preparation completed."
fi

_ui_heading "$ui_title"
_ui_note info "$ui_note"
confirm "$ui_confirm" || die "$ui_declined"

export DEBIAN_FRONTEND=noninteractive

_ui_step "1/3" "$ui_step_update"
if apt-get -o Dpkg::Use-Pty=0 update -qq; then
  _ui_status success "$ui_update_ok"
else
  result=$?
  _ui_status error "$ui_update_error"
  exit "$result"
fi

_ui_step "2/3" "$ui_step_install"
if apt-get -o Dpkg::Use-Pty=0 install -y -qq \
  ca-certificates curl git jq openssl socat iproute2 dnsutils \
  gettext-base python3 python3-yaml; then
  _ui_status success "$ui_install_ok"
else
  result=$?
  _ui_status error "$ui_install_error"
  exit "$result"
fi

_ui_step "3/3" "$ui_step_dirs"
install -d -m 0700 "$STATE_DIR" "$BACKUP_DIR"
install -d -m 0750 /var/log/server-deployment
_ui_status success "$ui_complete"
