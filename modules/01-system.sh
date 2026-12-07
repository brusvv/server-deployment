#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
require_root

_ui_heading "Подготовка системы"
_ui_note info "Будут установлены базовые сетевые и системные зависимости."
confirm "Установить обязательные пакеты и создать системные каталоги?" ||
  die "Required system preparation was declined; the profile cannot continue."

export DEBIAN_FRONTEND=noninteractive

_ui_step "1/3" "Обновление индексов пакетов"
if apt-get -o Dpkg::Use-Pty=0 update -qq; then
  _ui_status success "Индексы пакетов обновлены."
else
  result=$?
  _ui_status error "Не удалось обновить индексы пакетов."
  exit "$result"
fi

_ui_step "2/3" "Установка обязательных пакетов"
if apt-get -o Dpkg::Use-Pty=0 install -y -qq \
  ca-certificates curl git jq openssl socat iproute2 dnsutils \
  gettext-base python3 python3-yaml; then
  _ui_status success "Обязательные пакеты установлены."
else
  result=$?
  _ui_status error "Не удалось установить обязательные пакеты."
  exit "$result"
fi

_ui_step "3/3" "Создание каталогов состояния и резервных копий"
install -d -m 0700 "$STATE_DIR" "$BACKUP_DIR"
install -d -m 0750 /var/log/server-deployment
_ui_status success "Системная подготовка завершена."
info "Required system preparation completed."
