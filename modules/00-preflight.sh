#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
source "$SD_ROOT/lib/domain-validation.sh"
[[ -r /etc/os-release ]] || die "Cannot identify OS"
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == debian || "${ID:-}" == ubuntu ]] || die "Supported OS: Debian/Ubuntu; found ${ID:-unknown}"
# VPS A / Entry is only a host-preparation profile today. It does not
# install Panel, Node, WEB or HAProxy, so application domains are not a
# prerequisite for this stage. All other profiles retain strict domain checks.
if [[ "${SD_INSTALL_PROFILE:-}" == "remnawave-cascade-entry" ]]; then
  info "Entry host preflight: application-domain checks are not applicable to host preparation."
else
  require_domains
  validate_domain_list "Remnawave SNI/WEB/Selfmask" "$REMNAWAVE_SNI_DOMAINS $WEB_DOMAIN ${SELFMASK_DOMAIN:-}"
  validate_domain_list "HTTP redirect allowlist" "$HTTP_REDIRECT_DOMAINS" 1
  bash "$SD_ROOT/checks/domains.sh"
fi
bash "$SD_ROOT/checks/ports.sh"
info "Preflight completed"
