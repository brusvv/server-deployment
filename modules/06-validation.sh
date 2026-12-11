#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
bash "$SD_ROOT/checks/domains.sh"
bash "$SD_ROOT/checks/ports.sh"
bash "$SD_ROOT/checks/services.sh"
info "$(sd_msg "Validation completed; review warnings for components not installed yet." "Проверка завершена. Изучи предупреждения о компонентах, которые ещё не установлены.")"
