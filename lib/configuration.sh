#!/usr/bin/env bash
# Safe adapter from validated JSON data to exported process variables.
# It never sources settings and never evaluates generated shell code.

sd_configuration_load() {
  local config_file="${1:-${SD_ROOT:?SD_ROOT is not set}/config/settings.json}"
  local output key encoded value

  output="$(python3 "$SD_ROOT/lib/configuration/cli.py" export-env --config "$config_file")" || {
    if declare -F die >/dev/null 2>&1; then
      die "Canonical settings could not be loaded; no configuration values were exported."
    fi
    printf 'ERROR: canonical settings could not be loaded.\n' >&2
    return 1
  }

  while IFS=$'\t' read -r key encoded; do
    case "$key" in
      INGRESS_PROVIDER|MTProxyL_DIR|MTPROXYL_SETTINGS|MTPROXYL_BOOTSTRAP_PORT|HAPROXY_CONFIG|HAPROXY_BIN|HAPROXY_SERVICE|HAPROXY_SNI_BOOTSTRAP_PORT|MTPROXYL_DIRECT_BACKEND_HOST|MTPROXYL_LISTENER_PROCESS_HINT|EXTERNAL_HAPROXY_PACKAGE|EXTERNAL_HAPROXY_BIN|EXTERNAL_HAPROXY_CONFIG|EXTERNAL_HAPROXY_SERVICE|PUBLIC_HTTP_PORT|PUBLIC_HTTPS_PORT|HAPROXY_TARGET_PUBLIC_HTTPS_PORT|XRAY_LOOPBACK_HOST|XRAY_LOOPBACK_PORT|MTPROTO_BACKEND_HOST|MTPROTO_BACKEND_PORT|WEB_HTTP_HOST|WEB_HTTP_PORT|WEB_TLS_HOST|WEB_TLS_PORT|SELFSTEAL_PORT|ACME_WEBROOT_HOST|ACME_WEBROOT_PORT|REMNAWAVE_DIR|NGINX_SOCKET|STATE_DIR|XRAY_SERVICE_HINT|XRAY_LISTENER_REQUIRED|XRAY_SEND_PROXY|XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED|XRAY_LISTENER_PROCESS_HINT|ACME_LISTENER_PROCESS_HINT|MTPROTO_LISTENER_PROCESS_HINT|WEB_HTTP_LISTENER_PROCESS_HINT|STATIC_LISTENER_PROCESS_HINT|SELFSTEAL_BACKEND_PROCESS_HINT|PANEL_DOMAIN|SUBSCRIPTION_DOMAIN|SELFSTEAL_DOMAIN|SELFMASK_DOMAIN|WEB_DOMAIN|REMNAWAVE_SNI_DOMAINS|BACKUP_DIR|BACKUP_SOURCE_DIR|SS_BRIDGE_ENABLED|SS_BRIDGE_PORT|WARP_MASQUE_ENABLED|WARP_MASQUE_TRANSPORT|WARP_MASQUE_TAG|WARP_MASQUE_ENDPOINT_PORT|WARP_MASQUE_SERVER_NAME|WARP_MASQUE_API_URL|WARP_MASQUE_PANEL_API_URL|WARP_MASQUE_CLIENT_VERSION|WARP_MASQUE_MIN_XRAY_VERSION|WARP_MASQUE_STATE_DIR|WARP_MASQUE_BACKUP_DIR|HTTP_REDIRECT_DOMAINS)
        ;;
      *)
        if declare -F die >/dev/null 2>&1; then
          die "Configuration adapter rejected an unknown exported key: $key"
        fi
        printf 'ERROR: configuration adapter rejected unknown key: %s\n' "$key" >&2
        return 1
        ;;
    esac
    value="$(printf '%s' "$encoded" | base64 --decode)" || {
      printf 'ERROR: could not decode configuration value for %s\n' "$key" >&2
      return 1
    }
    # The key is restricted to the schema-owned allowlist above; export assignment data, not code.
    export "$key=$value"
  done <<< "$output"
}
