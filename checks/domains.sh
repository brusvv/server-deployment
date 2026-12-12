#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
remnawave_raw="${REMNAWAVE_SNI_DOMAINS:-}"
redirect_raw="${HTTP_REDIRECT_DOMAINS:-}"
remnawave_raw="${remnawave_raw//,/ }"
redirect_raw="${redirect_raw//,/ }"
read -r -a remnawave_domains <<< "$remnawave_raw"
read -r -a redirect_domains <<< "$redirect_raw"
if [[ "${#redirect_domains[@]}" -eq 1 && "${redirect_domains[0],,}" == "all" ]]; then
 redirect_domains=()
fi
for domain in "${remnawave_domains[@]}" "${WEB_DOMAIN:-}" "${redirect_domains[@]}"; do
 [[ -n "$domain" ]] || continue
 if getent ahosts "$domain" >/dev/null 2>&1; then
  info "$(sd_msg "$domain resolves" "$domain разрешается в DNS")"
 else
  warn "$(sd_msg "$domain does not resolve" "$domain не разрешается в DNS")"
 fi
done
