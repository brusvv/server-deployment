"""Strict schema v1 for the clean-install Server Deployment settings document."""
from __future__ import annotations

import copy
import ipaddress
import re
from urllib.parse import urlsplit
from typing import Any

SCHEMA_VERSION = 1

DEFAULTS: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "ingress": {
        "provider": "MTPROXYL_MANAGED",
        "mtproxyl_managed": {
            "mtproxyl_dir": "/opt/mtproxyl",
            "settings_path": "/opt/mtproxyl/settings.conf",
            "bootstrap_port": 24443,
            "haproxy_config": "/opt/mtproxyl/haproxy-custom.cfg",
            "haproxy_binary": "/opt/mtproxyl-haproxy/sbin/haproxy",
            "haproxy_service": "mtproxyl-haproxy.service",
            "sni_bootstrap_port": 24444,
            "direct_backend_host": "127.0.0.1",
            "listener_process_hint": "logwatchd",
        },
        "external_haproxy": {
            "package": "haproxy",
            "binary_path": "/usr/sbin/haproxy",
            "config_path": "/etc/haproxy/haproxy.cfg",
            "service_unit": "haproxy.service",
        },
    },
    "network": {
        "public_http_port": 80,
        "public_https_port": 443,
        "haproxy_target_public_https_port": None,
        "xray_loopback_host": "127.0.0.1",
        "xray_loopback_port": 1443,
        "mtproto_backend_host": "127.0.0.1",
        "mtproto_backend_port": 15443,
        "web_http_host": "127.0.0.1",
        "web_http_port": 15080,
        "web_tls_host": "127.0.0.1",
        "web_tls_port": 15444,
        "selfsteal_port": 8444,
        "acme_webroot_host": "127.0.0.1",
        "acme_webroot_port": 18080,
    },
    "services": {
        "remnawave_dir": "/opt/remnawave",
        "nginx_socket": "/dev/shm/nginx.sock",
        "state_dir": "/var/lib/server-deployment",
        "xray_service_hint": "remnanode",
        "xray_listener_required": True,
        "xray_proxy_protocol": {
            "send_proxy": False,
            "receiver_confirmed": False,
        },
        "process_hints": {
            "xray_listener": "rw-core",
            "acme_listener": None,
            "mtproto_listener": "mtproxyl-telemt",
            "web_http_listener": "mtproxyl-telemt",
            "static_listener": None,
            "selfsteal_backend": None,
        },
    },
    "domains": {
        "panel": None,
        "subscription": None,
        "selfsteal": None,
        "selfmask": None,
        "web": None,
        "remnawave_sni": [],
        "http_redirect": {"mode": "disabled", "domains": []},
    },
    "backup": {
        "directory": "/var/backups/server-deployment",
        "source_directory": None,
    },
    "cascade": {
        "shadowsocks_bridge": {
            "enabled": False,
            "port": 9999,
        },
    },
    "warp_masque": {
        "enabled": False,
        "transport": "h2",
        "tag": "warp-masque",
        "endpoint_port": 443,
        "server_name": "consumer-masque.cloudflareclient.com",
        "api_url": "https://api.cloudflareclient.com/v0a4471/reg",
        "panel_api_url": "http://127.0.0.1:3000",
        "client_version": "a-6.35-4471",
        "min_xray_version": "26.10.31",
        "state_directory": "/var/lib/server-deployment/warp-masque",
        "backup_directory": "/var/backups/server-deployment/warp-masque",
    },
}

_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_PROCESS_RE = re.compile(r"^[A-Za-z0-9_.:@-]{1,128}$")
_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@:-]+\.service$")
_PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{0,127}$")
_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}$")
_TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SECRET_KEY_RE = re.compile(r"(?:token|password|passwd|secret|private.?key|credential)", re.I)


class ConfigurationError(ValueError):
    """Raised when the settings document violates schema or safety policy."""


def _merge_and_typecheck(value: Any, default: Any, path: str) -> Any:
    if isinstance(default, dict):
        if not isinstance(value, dict):
            raise ConfigurationError(f"{path} must be an object")
        secret_keys = [key for key in value if isinstance(key, str) and _SECRET_KEY_RE.search(key)]
        if secret_keys:
            raise ConfigurationError(f"{path}.{secret_keys[0]} is secret-like; secrets must use a dedicated store")
        unknown = set(value) - set(default)
        if unknown:
            raise ConfigurationError(f"{path} contains unknown key(s): {', '.join(sorted(unknown))}")
        result = copy.deepcopy(default)
        for key, child in value.items():
            result[key] = _merge_and_typecheck(child, default[key], f"{path}.{key}")
        return result

    if default is None:
        if value is not None and not isinstance(value, str):
            raise ConfigurationError(f"{path} must be a string or null")
        return value

    if isinstance(default, bool):
        if type(value) is not bool:
            raise ConfigurationError(f"{path} must be a boolean")
        return value

    if isinstance(default, int):
        if type(value) is not int:
            raise ConfigurationError(f"{path} must be an integer")
        return value

    if isinstance(default, str):
        if not isinstance(value, str):
            raise ConfigurationError(f"{path} must be a string")
        return value

    if isinstance(default, list):
        if not isinstance(value, list):
            raise ConfigurationError(f"{path} must be an array")
        return value

    raise ConfigurationError(f"{path} has an unsupported schema declaration")


def _check_string(value: str, path: str, *, allow_empty: bool = False) -> None:
    if any(char in value for char in ("\x00", "\n", "\r")):
        raise ConfigurationError(f"{path} contains a forbidden control character")
    if not allow_empty and not value:
        raise ConfigurationError(f"{path} must not be empty")


def _hostname(value: str, path: str) -> None:
    _check_string(value, path)
    if len(value) > 253 or not _HOST_RE.fullmatch(value):
        raise ConfigurationError(f"{path} must be a lowercase ASCII DNS hostname")


def _host_or_ip(value: str, path: str) -> None:
    _check_string(value, path)
    try:
        ipaddress.ip_address(value)
    except ValueError:
        _hostname(value, path)


def _port(value: Any, path: str, *, allow_null: bool = False) -> None:
    if value is None and allow_null:
        return
    if type(value) is not int or not 1 <= value <= 65535:
        raise ConfigurationError(f"{path} must be an integer from 1 to 65535")


def _absolute_path(value: str, path: str) -> None:
    _check_string(value, path)
    if not value.startswith("/") or value == "/" or ".." in value.split("/"):
        raise ConfigurationError(f"{path} must be an absolute non-root path without parent traversal")


def _process_hint(value: str | None, path: str) -> None:
    if value is None:
        return
    _check_string(value, path)
    if not _PROCESS_RE.fullmatch(value):
        raise ConfigurationError(f"{path} has an invalid process-name hint")


def _url(value: str, path: str, *, allow_local_http: bool = False) -> None:
    _check_string(value, path)
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        _ = parsed.port  # Force validation of any explicit port.
    except ValueError as exc:
        raise ConfigurationError(f"{path} is malformed: {exc}") from exc
    if not hostname or parsed.username or parsed.password or parsed.fragment:
        raise ConfigurationError(f"{path} must be a valid URL without credentials or fragment")
    local = hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not (allow_local_http and local and parsed.scheme == "http"):
        raise ConfigurationError(f"{path} must use HTTPS")


def _reject_secret_fields(value: Any, path: str = "settings") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if _SECRET_KEY_RE.search(key):
                raise ConfigurationError(f"{path}.{key} is secret-like; secrets must use a dedicated store")
            _reject_secret_fields(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secret_fields(child, f"{path}[{index}]")


def validate_settings(document: Any) -> dict[str, Any]:
    """Apply schema defaults, reject unknown fields, and validate every value."""
    if not isinstance(document, dict):
        raise ConfigurationError("settings root must be an object")
    if "schema_version" not in document:
        raise ConfigurationError("schema_version is required")
    if type(document["schema_version"]) is not int or document["schema_version"] != SCHEMA_VERSION:
        raise ConfigurationError(f"unsupported schema_version; expected {SCHEMA_VERSION}")

    settings = _merge_and_typecheck(document, DEFAULTS, "settings")
    _reject_secret_fields(settings)

    ingress = settings["ingress"]
    if ingress["provider"] not in {"MTPROXYL_MANAGED", "EXTERNAL_HAPROXY"}:
        raise ConfigurationError("ingress.provider must be MTPROXYL_MANAGED or EXTERNAL_HAPROXY")

    managed = ingress["mtproxyl_managed"]
    for key in ("mtproxyl_dir", "settings_path", "haproxy_config", "haproxy_binary"):
        _absolute_path(managed[key], f"ingress.mtproxyl_managed.{key}")
    for key in ("bootstrap_port", "sni_bootstrap_port"):
        _port(managed[key], f"ingress.mtproxyl_managed.{key}")
    if managed["bootstrap_port"] in {80, 443} or managed["sni_bootstrap_port"] in {80, 443}:
        raise ConfigurationError("MTProxyL bootstrap ports must not be public HTTP/HTTPS ports")
    if managed["bootstrap_port"] == managed["sni_bootstrap_port"]:
        raise ConfigurationError("MTProxyL bootstrap and SNI bootstrap ports must differ")
    _host_or_ip(managed["direct_backend_host"], "ingress.mtproxyl_managed.direct_backend_host")
    _process_hint(managed["listener_process_hint"], "ingress.mtproxyl_managed.listener_process_hint")
    if not _UNIT_RE.fullmatch(managed["haproxy_service"]):
        raise ConfigurationError("ingress.mtproxyl_managed.haproxy_service must be a systemd .service unit")

    external = ingress["external_haproxy"]
    if not _PACKAGE_RE.fullmatch(external["package"]):
        raise ConfigurationError("ingress.external_haproxy.package is invalid")
    for key in ("binary_path", "config_path"):
        _absolute_path(external[key], f"ingress.external_haproxy.{key}")
    if not _UNIT_RE.fullmatch(external["service_unit"]):
        raise ConfigurationError("ingress.external_haproxy.service_unit must be a systemd .service unit")

    network = settings["network"]
    for key, value in network.items():
        if key.endswith("_port"):
            _port(value, f"network.{key}", allow_null=key == "haproxy_target_public_https_port")
        elif key.endswith("_host"):
            _host_or_ip(value, f"network.{key}")
    if network["public_http_port"] == network["public_https_port"]:
        raise ConfigurationError("public HTTP and HTTPS ports must differ")

    services = settings["services"]
    _absolute_path(services["remnawave_dir"], "services.remnawave_dir")
    _absolute_path(services["nginx_socket"], "services.nginx_socket")
    _absolute_path(services["state_dir"], "services.state_dir")
    _process_hint(services["xray_service_hint"], "services.xray_service_hint")
    if type(services["xray_listener_required"]) is not bool:
        raise ConfigurationError("services.xray_listener_required must be a boolean")
    proxy = services["xray_proxy_protocol"]
    if proxy["send_proxy"] and not proxy["receiver_confirmed"]:
        raise ConfigurationError("Xray PROXY sender cannot be enabled before receiver acceptance is confirmed")
    for key, value in services["process_hints"].items():
        _process_hint(value, f"services.process_hints.{key}")

    domains = settings["domains"]
    for key in ("panel", "subscription", "selfsteal", "selfmask", "web"):
        if domains[key] is not None:
            _hostname(domains[key], f"domains.{key}")
    sni = domains["remnawave_sni"]
    if any(not isinstance(item, str) for item in sni):
        raise ConfigurationError("domains.remnawave_sni must contain only strings")
    for index, item in enumerate(sni):
        _hostname(item, f"domains.remnawave_sni[{index}]")
    if len(set(sni)) != len(sni):
        raise ConfigurationError("domains.remnawave_sni must not contain duplicates")
    redirect = domains["http_redirect"]
    if redirect["mode"] not in {"disabled", "all", "allowlist"}:
        raise ConfigurationError("domains.http_redirect.mode must be disabled, all or allowlist")
    if any(not isinstance(item, str) for item in redirect["domains"]):
        raise ConfigurationError("domains.http_redirect.domains must contain only strings")
    for index, item in enumerate(redirect["domains"]):
        _hostname(item, f"domains.http_redirect.domains[{index}]")
    if len(set(redirect["domains"])) != len(redirect["domains"]):
        raise ConfigurationError("domains.http_redirect.domains must not contain duplicates")
    if redirect["mode"] == "allowlist" and not redirect["domains"]:
        raise ConfigurationError("HTTP redirect allowlist mode requires at least one domain")
    if redirect["mode"] != "allowlist" and redirect["domains"]:
        raise ConfigurationError("HTTP redirect domains are only valid in allowlist mode")

    backup = settings["backup"]
    _absolute_path(backup["directory"], "backup.directory")
    if backup["source_directory"] is None:
        backup["source_directory"] = backup["directory"]
    _absolute_path(backup["source_directory"], "backup.source_directory")

    bridge = settings["cascade"]["shadowsocks_bridge"]
    _port(bridge["port"], "cascade.shadowsocks_bridge.port")
    if bridge["port"] == 2222:
        raise ConfigurationError("cascade.shadowsocks_bridge.port must not be 2222 (Node control port)")

    warp = settings["warp_masque"]
    if warp["transport"] not in {"h2", "h3"}:
        raise ConfigurationError("warp_masque.transport must be h2 or h3")
    if not _TAG_RE.fullmatch(warp["tag"]):
        raise ConfigurationError("warp_masque.tag is invalid")
    _port(warp["endpoint_port"], "warp_masque.endpoint_port")
    _hostname(warp["server_name"], "warp_masque.server_name")
    _url(warp["api_url"], "warp_masque.api_url")
    _url(warp["panel_api_url"], "warp_masque.panel_api_url", allow_local_http=True)
    for key in ("state_directory", "backup_directory"):
        _absolute_path(warp[key], f"warp_masque.{key}")
    _check_string(warp["client_version"], "warp_masque.client_version")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", warp["client_version"]):
        raise ConfigurationError("warp_masque.client_version is invalid")
    if not _VERSION_RE.fullmatch(warp["min_xray_version"]):
        raise ConfigurationError("warp_masque.min_xray_version must be a dotted numeric version")

    return settings
