#!/usr/bin/env bash
set -Eeuo pipefail
load_config(){
 local file allexport_was_enabled=0
 case "$-" in *a*) allexport_was_enabled=1;; esac
 set -a
 for file in "$SD_ROOT/config/ports.env" "$SD_ROOT/config/services.env" "$SD_ROOT/config/ingress.env" "$SD_ROOT/config/domains.env"; do
  [[ -f "$file" ]] || { [[ "$file" == */domains.env || "$file" == */ingress.env ]] && continue; die "$(sd_msg "Missing config: $file" "Не найден файл конфигурации: $file")"; }
  # shellcheck disable=SC1090
  source "$file"
 done
 # Backup archives can be written and browsed independently. Existing setups
 # retain the historical single-directory behavior unless overridden.
 BACKUP_SOURCE_DIR="${BACKUP_SOURCE_DIR:-${BACKUP_DIR:-/var/backups/server-deployment}}"

 # Additional Xray SNI names are independent from Panel, subscription,
 # Selfsteal and WEB hostnames. Empty is a supported configuration.
 # Optional HAProxy ingress provider is deliberately not defaulted here: a missing
 # value on an existing host must be resolved from verified runtime or operator input.
 INGRESS_PROVIDER="${INGRESS_PROVIDER:-}"
 REMNAWAVE_SNI_DOMAINS="${REMNAWAVE_SNI_DOMAINS:-}"
 SELFMASK_DOMAIN="${SELFMASK_DOMAIN:-}"
 # HTTP redirects are opt-in to preserve the existing strict behavior.
 HTTP_REDIRECT_DOMAINS="${HTTP_REDIRECT_DOMAINS:-}"
 ACME_WEBROOT_HOST="${ACME_WEBROOT_HOST:-127.0.0.1}"
 ACME_WEBROOT_PORT="${ACME_WEBROOT_PORT:-18080}"
 XRAY_LISTENER_REQUIRED="${XRAY_LISTENER_REQUIRED:-0}"
 # The cascade bridge is opt-in. Validate its saved settings even when disabled.
 SS_BRIDGE_ENABLED="${SS_BRIDGE_ENABLED:-0}"
 SS_BRIDGE_PORT="${SS_BRIDGE_PORT:-9999}"
 SS_BRIDGE_BIND="${SS_BRIDGE_BIND:-0.0.0.0}"
 SS_BRIDGE_NETWORK="${SS_BRIDGE_NETWORK:-tcp,udp}"
 SS_BRIDGE_METHOD="${SS_BRIDGE_METHOD:-chacha20-ietf-poly1305}"
 case "$SS_BRIDGE_ENABLED" in
  0|1) ;;
  *) die "$(sd_msg "SS_BRIDGE_ENABLED must be 0 (disabled) or 1 (enabled)" "SS_BRIDGE_ENABLED должен быть равен 0 (выключено) или 1 (включено)")" ;;
 esac
 [[ "$SS_BRIDGE_PORT" =~ ^[0-9]{1,5}$ ]] || die "$(sd_msg "SS_BRIDGE_PORT must be an integer from 1 to 65535" "SS_BRIDGE_PORT должен быть целым числом от 1 до 65535")"
 local bridge_port_number
 bridge_port_number=$((10#$SS_BRIDGE_PORT))
 (( bridge_port_number >= 1 && bridge_port_number <= 65535 && bridge_port_number != 2222 )) || die "$(sd_msg "SS_BRIDGE_PORT must be from 1 to 65535, except 2222 (node control port)" "SS_BRIDGE_PORT должен быть в диапазоне 1–65535, кроме 2222 (порт управления Node)")"
 SS_BRIDGE_PORT="$bridge_port_number"
 if (( allexport_was_enabled == 0 )); then set +a; fi
}
require_domains(){
 : "${WEB_DOMAIN:?Set WEB_DOMAIN in config/domains.env}"
}
