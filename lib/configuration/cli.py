#!/usr/bin/env python3
"""Command-line boundary for validated settings; output is data, never shell code."""
from __future__ import annotations

import argparse
import base64
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.configuration.loader import DEFAULT_CONFIG_PATH, load_settings
from lib.configuration.schema import ConfigurationError


EXPORTS: dict[str, tuple[str, ...]] = {
    "INGRESS_PROVIDER": ("ingress", "provider"),
    "MTPROXYL_DIR": ("ingress", "mtproxyl_managed", "mtproxyl_dir"),
    "MTPROXYL_SETTINGS": ("ingress", "mtproxyl_managed", "settings_path"),
    "MTPROXYL_BOOTSTRAP_PORT": ("ingress", "mtproxyl_managed", "bootstrap_port"),
    "HAPROXY_CONFIG": ("ingress", "mtproxyl_managed", "haproxy_config"),
    "HAPROXY_BIN": ("ingress", "mtproxyl_managed", "haproxy_binary"),
    "HAPROXY_SERVICE": ("ingress", "mtproxyl_managed", "haproxy_service"),
    "HAPROXY_SNI_BOOTSTRAP_PORT": ("ingress", "mtproxyl_managed", "sni_bootstrap_port"),
    "MTPROXYL_DIRECT_BACKEND_HOST": ("ingress", "mtproxyl_managed", "direct_backend_host"),
    "MTPROXYL_LISTENER_PROCESS_HINT": ("ingress", "mtproxyl_managed", "listener_process_hint"),
    "EXTERNAL_HAPROXY_PACKAGE": ("ingress", "external_haproxy", "package"),
    "EXTERNAL_HAPROXY_BIN": ("ingress", "external_haproxy", "binary_path"),
    "EXTERNAL_HAPROXY_CONFIG": ("ingress", "external_haproxy", "config_path"),
    "EXTERNAL_HAPROXY_SERVICE": ("ingress", "external_haproxy", "service_unit"),
    "PUBLIC_HTTP_PORT": ("network", "public_http_port"),
    "PUBLIC_HTTPS_PORT": ("network", "public_https_port"),
    "HAPROXY_TARGET_PUBLIC_HTTPS_PORT": ("network", "haproxy_target_public_https_port"),
    "XRAY_LOOPBACK_HOST": ("network", "xray_loopback_host"),
    "XRAY_LOOPBACK_PORT": ("network", "xray_loopback_port"),
    "MTPROTO_BACKEND_HOST": ("network", "mtproto_backend_host"),
    "MTPROTO_BACKEND_PORT": ("network", "mtproto_backend_port"),
    "WEB_HTTP_HOST": ("network", "web_http_host"),
    "WEB_HTTP_PORT": ("network", "web_http_port"),
    "WEB_TLS_HOST": ("network", "web_tls_host"),
    "WEB_TLS_PORT": ("network", "web_tls_port"),
    "SELFSTEAL_PORT": ("network", "selfsteal_port"),
    "ACME_WEBROOT_HOST": ("network", "acme_webroot_host"),
    "ACME_WEBROOT_PORT": ("network", "acme_webroot_port"),
    "REMNAWAVE_DIR": ("services", "remnawave_dir"),
    "NGINX_SOCKET": ("services", "nginx_socket"),
    "STATE_DIR": ("services", "state_dir"),
    "XRAY_SERVICE_HINT": ("services", "xray_service_hint"),
    "XRAY_LISTENER_REQUIRED": ("services", "xray_listener_required"),
    "XRAY_SEND_PROXY": ("services", "xray_proxy_protocol", "send_proxy"),
    "XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED": ("services", "xray_proxy_protocol", "receiver_confirmed"),
    "XRAY_LISTENER_PROCESS_HINT": ("services", "process_hints", "xray_listener"),
    "ACME_LISTENER_PROCESS_HINT": ("services", "process_hints", "acme_listener"),
    "MTPROTO_LISTENER_PROCESS_HINT": ("services", "process_hints", "mtproto_listener"),
    "WEB_HTTP_LISTENER_PROCESS_HINT": ("services", "process_hints", "web_http_listener"),
    "STATIC_LISTENER_PROCESS_HINT": ("services", "process_hints", "static_listener"),
    "SELFSTEAL_BACKEND_PROCESS_HINT": ("services", "process_hints", "selfsteal_backend"),
    "PANEL_DOMAIN": ("domains", "panel"),
    "SUBSCRIPTION_DOMAIN": ("domains", "subscription"),
    "SELFSTEAL_DOMAIN": ("domains", "selfsteal"),
    "SELFMASK_DOMAIN": ("domains", "selfmask"),
    "WEB_DOMAIN": ("domains", "web"),
    "REMNAWAVE_SNI_DOMAINS": ("domains", "remnawave_sni"),
    "BACKUP_DIR": ("backup", "directory"),
    "BACKUP_SOURCE_DIR": ("backup", "source_directory"),
    "SS_BRIDGE_ENABLED": ("cascade", "shadowsocks_bridge", "enabled"),
    "SS_BRIDGE_PORT": ("cascade", "shadowsocks_bridge", "port"),
    "WARP_MASQUE_ENABLED": ("warp_masque", "enabled"),
    "WARP_MASQUE_TRANSPORT": ("warp_masque", "transport"),
    "WARP_MASQUE_TAG": ("warp_masque", "tag"),
    "WARP_MASQUE_ENDPOINT_PORT": ("warp_masque", "endpoint_port"),
    "WARP_MASQUE_SERVER_NAME": ("warp_masque", "server_name"),
    "WARP_MASQUE_API_URL": ("warp_masque", "api_url"),
    "WARP_MASQUE_PANEL_API_URL": ("warp_masque", "panel_api_url"),
    "WARP_MASQUE_CLIENT_VERSION": ("warp_masque", "client_version"),
    "WARP_MASQUE_MIN_XRAY_VERSION": ("warp_masque", "min_xray_version"),
    "WARP_MASQUE_STATE_DIR": ("warp_masque", "state_directory"),
    "WARP_MASQUE_BACKUP_DIR": ("warp_masque", "backup_directory"),
}


def _get_path(settings: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = settings
    for part in path:
        value = value[part]
    return value


def _render_value(key: str, value: Any, settings: dict[str, Any]) -> str:
    if key == "HTTP_REDIRECT_DOMAINS":
        policy = settings["domains"]["http_redirect"]
        if policy["mode"] == "disabled":
            return ""
        if policy["mode"] == "all":
            return "all"
        return ",".join(policy["domains"])
    if isinstance(value, bool):
        return "1" if value else "0"
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(value)
    return str(value)


def export_env(settings: dict[str, Any]) -> str:
    """Return allowlisted key<TAB>base64(value) records for the Bash adapter."""
    records = []
    for key, path in EXPORTS.items():
        value = _render_value(key, _get_path(settings, path), settings)
        encoded = base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii")
        records.append(f"{key}\t{encoded}")
    redirect = _render_value("HTTP_REDIRECT_DOMAINS", None, settings)
    records.append("HTTP_REDIRECT_DOMAINS\t" + base64.urlsafe_b64encode(redirect.encode("utf-8")).decode("ascii"))
    return "\n".join(records)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate or safely export canonical Server Deployment settings")
    parser.add_argument("command", choices=("validate", "export-env"))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
        if args.command == "validate":
            print(f"Configuration valid (schema v{settings['schema_version']}).")
        else:
            print(export_env(settings))
        return 0
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
