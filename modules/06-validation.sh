#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
bash "$SD_ROOT/checks/domains.sh"
bash "$SD_ROOT/checks/ports.sh"
# Extended+ must not report success over stopped or unhealthy containers. Reuse
# the read-only audit that the Remnawave stage already enforces after install.
if [[ "${SD_INSTALL_PROFILE:-}" == "remnawave-extended-plus" &&
      "${SD_MODE:-check}" == "run" && "${SD_DRY_RUN:-0}" != "1" ]]; then
  bash "$SD_ROOT/checks/remnawave-container-audit.sh"
fi
if [[ "${SD_STRICT_SERVICE_ACCEPTANCE:-0}" == "1" ]]; then
 bash "$SD_ROOT/checks/services.sh" --strict
 info "$(sd_msg "Required-service acceptance passed for the explicit SD_REQUIRED_SERVICES set. This does not prove Node rollout or full application health." "Строгая проверка обязательных сервисов пройдена для явного списка SD_REQUIRED_SERVICES. Это не подтверждает rollout Node или полную работоспособность приложения.")"
else
 bash "$SD_ROOT/checks/services.sh"
 info "$(sd_msg "Diagnostic checks completed. This is not strict service acceptance or runtime acceptance; warnings must be reviewed." "Диагностические проверки завершены. Это не строгая проверка сервисов и не runtime acceptance; предупреждения требуют проверки.")"
fi
