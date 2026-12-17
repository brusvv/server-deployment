#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
source "$SD_ROOT/lib/domain-validation.sh"
[[ -r /etc/os-release ]] || die "$(sd_msg "Cannot identify OS" "Не удалось определить операционную систему.")"
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == debian || "${ID:-}" == ubuntu ]] || die "$(sd_msg "Supported OS: Debian/Ubuntu; found ${ID:-unknown}" "Поддерживаются только Debian и Ubuntu. Обнаружено: ${ID:-unknown}")"
# VPS A / Entry is only a host-preparation profile today. It does not
# install Panel, Node, WEB or HAProxy, so application domains are not a
# prerequisite for this stage. All other profiles retain strict domain checks.
if [[ "${SD_INSTALL_PROFILE:-}" == "remnawave-cascade-entry" ]]; then
  info "$(sd_msg "Entry host preflight: application-domain checks are not applicable to host preparation." "Предварительная проверка входного узла: проверка доменов приложений не требуется для подготовки хоста.")"
else
  require_domains
  validate_domain_list "Домены SNI/WEB/Selfmask Remnawave" "$REMNAWAVE_SNI_DOMAINS $WEB_DOMAIN ${SELFMASK_DOMAIN:-}"
  validate_domain_list "Список доменов для перенаправления HTTP" "$HTTP_REDIRECT_DOMAINS" 1
  bash "$SD_ROOT/checks/domains.sh"
fi
bash "$SD_ROOT/checks/ports.sh"
info "$(sd_msg "Preflight completed" "Предварительные проверки завершены.")"
