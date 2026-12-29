#!/usr/bin/env python3
"""Shared Remnawave Panel API authentication and secure token storage."""
from __future__ import annotations

import argparse
import base64
import getpass
import ipaddress
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

_LIB = str(Path(__file__).resolve().parent)
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import durable_fs  # noqa: E402

DEFAULT_API_URL = "http://127.0.0.1:3000"
DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_STATE_FILE = Path(
    os.environ.get(
        "SD_REMNAWAVE_API_STATE_FILE",
        str(DEFAULT_STATE_DIR / "remnawave" / "api.json"),
    )
)
# Every Server Deployment feature consumes the same protected credential file.
# The old per-feature paths remain migration-only and are never used as active
# credential stores after the unified token is configured.
DEFAULT_CLIENT_WHITELIST_STATE_FILE = DEFAULT_STATE_FILE
DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE = DEFAULT_STATE_FILE
DEFAULT_ROUTE_INSPECTOR_STATE_FILE = DEFAULT_STATE_FILE
DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE = DEFAULT_STATE_FILE
LEGACY_TOKEN_STATE_FILES = (
    DEFAULT_STATE_DIR / "remnawave" / "client-whitelist-api.json",
    DEFAULT_STATE_DIR / "remnawave" / "client-host-inspector-api.json",
    DEFAULT_STATE_DIR / "remnawave" / "route-inspector-api.json",
    DEFAULT_STATE_DIR / "remnawave" / "subscription-settings-api.json",
)
TOKEN_NAME = "server-deployment"


def _operator_text(english: str, russian: str, **values: object) -> str:
    template = russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english
    return template.format(**values)
TOKEN_EXPIRES_DAYS = 365
TOKEN_SCOPE_REQUIREMENTS = {
    "config-profiles": {
        "resource": "config-profiles",
        "endpoints": (
            ("GET", "/config-profiles", "config-profiles:list"),
            ("GET", "/config-profiles/{uuid}", "config-profiles:get"),
            ("PATCH", "/config-profiles", "config-profiles:update"),
        ),
    },
    "subscription-templates": {
        "resource": "subscription-template",
        "endpoints": (
            ("GET", "/subscription-templates", "subscription-template:list"),
            ("GET", "/subscription-templates/{uuid}", "subscription-template:get"),
            ("PATCH", "/subscription-templates", "subscription-template:update"),
        ),
    },
    "client-host-inspector": {
        "resource": "hosts",
        "endpoints": (
            ("GET", "/hosts", "hosts:list"),
        ),
    },
    # Narrow write capability used only for explicit Xray Host/template binding.
    "client-host-manager": {
        "resource": "hosts",
        "endpoints": (
            ("GET", "/hosts", "hosts:list"),
            ("PATCH", "/hosts", "hosts:update"),
        ),
    },
    # Global Subscription Settings access for Response Rules/HWID.
    "subscription-settings": {
        "resource": "subscription-settings",
        "endpoints": (
            ("GET", "/subscription-settings", "subscription-settings:get"),
            ("PATCH", "/subscription-settings", "subscription-settings:update"),
        ),
    },
    # Read-only Node/Profile discovery used by the Route Inspector.
    "route-inspector": {
        "resources": {
            "nodes": (("GET", "/nodes", "nodes:list"),),
            "config-profiles": (
                ("GET", "/config-profiles", "config-profiles:list"),
            ),
        },
        "optional_resources": {
            # Config Profile details enrich the inspector but are not required
            # for Node/Profile selection or the local Core TestRoute call.
            "config-profiles": (
                ("GET", "/config-profiles/{uuid}", "config-profiles:get"),
                ("GET", "/config-profiles/{uuid}/computed-config", "config-profiles:get-computed"),
            ),
            "users": (("GET", "/users", "users:list"),),
        },
    },
}
# One scoped token covers every Server Deployment API consumer. The union is
# deliberately limited to exact per-endpoint scopes; no resource-wide or
# wildcard permissions are requested.
ALL_TOKEN_CONSUMERS = tuple(TOKEN_SCOPE_REQUIREMENTS)
SHARED_TOKEN_CONSUMERS = ALL_TOKEN_CONSUMERS
PROFILE_LIST_PATH = "/api/config-profiles"
SUBSCRIPTION_TEMPLATE_LIST_PATH = "/api/subscription-templates"


class RemnawaveAPIError(RuntimeError):
    """Unexpected or unsafe Remnawave API state."""


class RemnawaveAuthError(RemnawaveAPIError):
    """Remnawave explicitly rejected the supplied credentials."""


def unwrap_response(data):
    return data.get("response", data) if isinstance(data, dict) else data


def is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_api_url(value: str) -> tuple[str, bool]:
    try:
        parsed = urllib.parse.urlsplit(value.strip())
        host = parsed.hostname
        port = parsed.port
    except (AttributeError, ValueError):
        raise RemnawaveAPIError("Invalid Remnawave API URL") from None

    if parsed.scheme not in ("http", "https") or not host:
        raise RemnawaveAPIError("Remnawave API URL must use HTTP(S)")
    if parsed.username is not None or parsed.password is not None:
        raise RemnawaveAPIError("Credentials must not be embedded in the Remnawave API URL")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise RemnawaveAPIError("Remnawave API URL must not contain a path, query or fragment")

    local = is_loopback_host(host)
    if parsed.scheme == "http" and not local:
        raise RemnawaveAPIError("Plain HTTP is allowed only for a loopback Remnawave Backend URL")
    _ = port  # Validate the optional port syntax and range.
    return value.strip().rstrip("/"), local


def api_headers(url: str, token: str | None = None) -> dict[str, str]:
    _, local = normalize_api_url(url)
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    # Remnawave's ProxyCheckMiddleware requires these when using its local
    # Backend directly, as the eGamesAPI setup does. Never spoof them for a
    # public reverse-proxy URL.
    if local:
        headers.update({
            "X-Forwarded-For": "127.0.0.1",
            "X-Forwarded-Proto": "https",
            "X-Remnawave-Client-Type": "browser",
        })
    return headers


def http_json(url: str, method: str, headers: dict[str, str], body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            raw = response.read()
            response_status = getattr(response, "status", "unknown")
            response_content_type = response.headers.get("Content-Type", "unknown")
            response_path = urllib.parse.urlsplit(response.geturl()).path
    except urllib.error.HTTPError as exc:
        # Authentication failures stay deliberately generic. For other HTTP
        # errors, expose only whitelisted diagnostic fields from Remnawave's
        # documented error DTO; never dump the response body or request headers.
        if exc.code in (401, 403):
            raise RemnawaveAuthError(
                f"Remnawave rejected the supplied credentials (HTTP {exc.code})"
            ) from None
        try:
            error_body = exc.read(32768)
        except OSError:
            error_body = b""
        detail = _panel_http_error_detail(error_body)
        suffix = f": {detail}" if detail else ""
        raise RemnawaveAPIError(
            f"Remnawave API returned HTTP {exc.code}{suffix}"
        ) from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RemnawaveAPIError(f"Remnawave API request failed: {exc}") from None

    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        # Never include the response body here: POST /api/tokens returns the
        # one-time API secret inside JSON. Metadata identifies HTML/proxy
        # responses without leaking a token or arbitrary upstream content.
        request_path = urllib.parse.urlsplit(url).path
        content_type = " ".join(str(response_content_type).split())[:100]
        final_path = response_path or request_path
        detail = (
            f" for {method.upper()} {request_path} "
            f"(HTTP {response_status}, Content-Type: {content_type}, "
            f"{len(raw)} bytes; final path: {final_path})"
        )
        if method.upper() == "POST" and request_path.rstrip("/") == "/api/tokens":
            detail += (
                ". Token creation may have reached the Panel; check its API-token "
                "list for a newly created entry before retrying"
            )
        raise RemnawaveAPIError(
            "Remnawave API returned invalid JSON" + detail
        ) from None


def _safe_panel_message(value: str) -> str:
    """Bound and redact a human-readable message from a Panel error DTO."""
    message = " ".join(value.split())
    message = re.sub(r"(?i)\bbearer\s+[^\s,;]+", "Bearer [redacted]", message)
    message = re.sub(
        r"\b[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{8,}\b",
        "[redacted-jwt]",
        message,
    )
    message = re.sub(
        r"(?i)\b(token|secret|password)(\s*[:=]\s*)[^\s,;]+",
        r"\1\2[redacted]",
        message,
    )
    return message[:240]


def _panel_http_error_detail(raw: bytes) -> str:
    """Extract safe diagnostics from Remnawave's typed HTTP error responses."""
    if not raw:
        return ""
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except (TypeError, ValueError):
        return ""
    if not isinstance(payload, dict):
        return ""

    details: list[str] = []
    error_code = payload.get("errorCode")
    if isinstance(error_code, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", error_code):
        details.append(error_code)

    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        details.append(_safe_panel_message(message))
    elif isinstance(message, list):
        safe_messages = [
            _safe_panel_message(item)
            for item in message[:4]
            if isinstance(item, str) and item.strip()
        ]
        if safe_messages:
            details.append("; ".join(safe_messages))

    # Remnawave validation errors expose path/code/validation separately.
    # Include only field paths and validator identifiers, never raw values
    # or per-field message strings that could echo submitted data.
    errors = payload.get("errors")
    if isinstance(errors, list):
        validation_items = []
        for item in errors[:5]:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            if not isinstance(path, list):
                path = [path] if isinstance(path, str) else []
            safe_path = [
                part for part in path
                if isinstance(part, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", part)
            ]
            validator = item.get("validation") or item.get("code")
            if safe_path and isinstance(validator, str) and re.fullmatch(
                r"[A-Za-z0-9_.-]{1,80}", validator
            ):
                validation_items.append(f"{'.'.join(safe_path)} ({validator})")
        if validation_items:
            details.append("validation: " + ", ".join(validation_items))

    return " — ".join(part for part in details if part)[:600]

def api_call(
    panel: dict,
    method: str,
    path: str,
    body=None,
    *,
    http_json_fn: Callable = http_json,
):
    url, _ = normalize_api_url(panel.get("url", ""))
    token = panel.get("token")
    if not isinstance(token, str) or not token:
        raise RemnawaveAPIError("No Remnawave API token is configured")
    if not path.startswith("/") or path.startswith("//") or "?" in path or "#" in path:
        raise RemnawaveAPIError("API path must be an absolute path without query or fragment")
    return unwrap_response(
        http_json_fn(url + path, method, api_headers(url, token), body)
    )


def dispatch_api_call(
    panel: dict[str, Any],
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    api_call_fn: Callable | None = None,
) -> Any:
    """Call the injected transport or ``api_call``, omitting an absent body."""
    transport = api_call if api_call_fn is None else api_call_fn
    if body is None:
        return transport(panel, method, path)
    return transport(panel, method, path, body)


def admin_api_headers(url: str, admin_access_token: str) -> dict[str, str]:
    """Build browser-client headers required for admin-JWT management endpoints."""
    headers = api_headers(url, admin_access_token)
    # Remnawave requires this marker for admin JWT requests, including when
    # the Panel is reached through an HTTPS reverse proxy. Forwarded-IP/proto
    # headers remain limited to loopback by api_headers().
    headers["X-Remnawave-Client-Type"] = "browser"
    return headers


def resolve_token_scopes(
    scope_catalog: dict,
    *,
    consumers: Iterable[str] = ("config-profiles",),
    include_optional: bool = True,
) -> list[str]:
    """Resolve exact endpoint scopes only for the requested API consumers."""
    selected = tuple(dict.fromkeys(consumers))
    if not selected or any(item not in TOKEN_SCOPE_REQUIREMENTS for item in selected):
        raise RemnawaveAPIError("Unsupported or empty API token consumer selection")
    catalog = unwrap_response(scope_catalog)
    if not isinstance(catalog, dict) or catalog.get("wildcard") != "*":
        raise RemnawaveAPIError(
            "Panel scope catalog is incompatible; refusing to create a wildcard API token"
        )
    resources = catalog.get("resources")
    if not isinstance(resources, list):
        raise RemnawaveAPIError(
            "Panel scope catalog is incompatible; refusing to create a wildcard API token"
        )

    resolved: list[str] = []
    for consumer in selected:
        requirement = TOKEN_SCOPE_REQUIREMENTS[consumer]
        resource_map = requirement.get("resources") or {
            requirement["resource"]: requirement["endpoints"]
        }
        for resource_name, required_endpoints in resource_map.items():
            resource_matches = [
                item for item in resources
                if isinstance(item, dict) and item.get("resource") == resource_name
            ]
            if len(resource_matches) != 1:
                raise RemnawaveAPIError(
                    f"Panel scope catalog does not uniquely describe {resource_name}; "
                    "refusing a wildcard API token"
                )
            endpoints = resource_matches[0].get("endpoints")
            if not isinstance(endpoints, list):
                raise RemnawaveAPIError(
                    f"Panel scope catalog has no {resource_name} endpoint permissions; "
                    "refusing a wildcard token"
                )
            for method, expected_path, expected_scope in required_endpoints:
                matches = []
                for endpoint in endpoints:
                    if not isinstance(endpoint, dict):
                        continue
                    endpoint_method = endpoint.get("method")
                    endpoint_path = endpoint.get("path")
                    if not isinstance(endpoint_method, str) or not isinstance(endpoint_path, str):
                        continue
                    normalized_path = "/" + endpoint_path.strip().lstrip("/")
                    if normalized_path.startswith("/api/"):
                        normalized_path = normalized_path[4:]
                    if endpoint_method.upper() == method and normalized_path == expected_path:
                        matches.append(endpoint)
                if len(matches) != 1:
                    raise RemnawaveAPIError(
                        f"Panel scope catalog does not uniquely describe {method} {expected_path}; "
                        "refusing a wildcard API token"
                    )
                scope = matches[0].get("key")
                if scope != expected_scope:
                    raise RemnawaveAPIError(
                        f"Panel did not advertise the required fine-grained scope {expected_scope} "
                        f"for {method} {expected_path}; refusing a broader API token"
                    )
                resolved.append(expected_scope)

        optional_map = requirement.get("optional_resources", {}) if include_optional else {}
        if isinstance(optional_map, dict):
            for resource_name, optional_endpoints in optional_map.items():
                optional_resources = [
                    item for item in resources
                    if isinstance(item, dict) and item.get("resource") == resource_name
                ]
                if len(optional_resources) != 1:
                    continue
                optional_catalog = optional_resources[0].get("endpoints")
                if not isinstance(optional_catalog, list):
                    continue
                for method, expected_path, expected_scope in optional_endpoints:
                    normalized_matches = []
                    for endpoint in optional_catalog:
                        if not isinstance(endpoint, dict):
                            continue
                        endpoint_method = endpoint.get("method")
                        endpoint_path = endpoint.get("path")
                        if not isinstance(endpoint_method, str) or not isinstance(endpoint_path, str):
                            continue
                        normalized_path = "/" + endpoint_path.strip().lstrip("/")
                        if normalized_path.startswith("/api/"):
                            normalized_path = normalized_path[4:]
                        if endpoint_method.upper() == method and normalized_path == expected_path:
                            normalized_matches.append(endpoint)
                    if len(normalized_matches) == 1 and normalized_matches[0].get("key") == expected_scope:
                        resolved.append(expected_scope)

    return list(dict.fromkeys(resolved))


def jwt_role(token: str) -> str | None:
    """Read the role claim for a preflight check; this does not verify the JWT signature."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
        role = claims.get("role")
        return role if isinstance(role, str) else None
    except (IndexError, ValueError, TypeError, UnicodeEncodeError, json.JSONDecodeError):
        return None


def read_config(path: Path | str = DEFAULT_STATE_FILE) -> dict:
    target = Path(path)
    if target.is_symlink():
        raise RemnawaveAPIError(f"Refusing a symlinked API state file: {target}")
    if not target.exists():
        return {}
    if not target.is_file():
        raise RemnawaveAPIError(f"API state path is not a regular file: {target}")
    if target.stat().st_mode & 0o077:
        raise RemnawaveAPIError(f"Unsafe permissions on {target}; expected 0600")

    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RemnawaveAPIError(f"Cannot read Remnawave API state: {exc}") from None
    if not isinstance(data, dict):
        raise RemnawaveAPIError("Remnawave API state must be a JSON object")
    return data


def save_config(config: dict, path: Path | str = DEFAULT_STATE_FILE) -> None:
    target = Path(path)
    if target.is_symlink():
        raise RemnawaveAPIError(f"Refusing to overwrite a symlinked API state file: {target}")
    durable_fs.ensure_directory(target.parent, 0o700)
    os.chmod(target.parent, 0o700)
    text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    durable_fs.replace_bytes(target, text.encode("utf-8"))

def _restore_failed_token_state(
    target: Path,
    *,
    expected_new: bytes,
    original: bytes | None,
    original_mode: int,
) -> bool:
    """Restore the pre-rotation state only while the published file is ours.

    Return False when the path changed unexpectedly or restoration failed. In
    that case the newly minted token must remain active to avoid stranding a
    state file that may already reference it.
    """
    try:
        if target.is_symlink():
            return False
        if target.exists():
            if not target.is_file():
                return False
            current = target.read_bytes()
            if original is not None and current == original:
                return True
            if current != expected_new:
                return False
            if original is None:
                target.unlink()
                durable_fs.sync_directory(target.parent)
            else:
                durable_fs.replace_bytes(
                    target, original, mode=original_mode
                )
        elif original is not None:
            # The old file disappeared unexpectedly. Recreate it only when the
            # path is still absent; replace_bytes is atomic for readers.
            durable_fs.replace_bytes(target, original, mode=original_mode)
        return True
    except OSError:
        return False


def _call(
    panel: dict,
    method: str,
    path: str,
    body=None,
    *,
    api_call_fn: Callable | None = None,
    http_json_fn: Callable = http_json,
):
    if api_call_fn is not None:
        return dispatch_api_call(panel, method, path, body, api_call_fn=api_call_fn)
    return api_call(panel, method, path, body, http_json_fn=http_json_fn)


def _assert_token_consumers(
    panel: dict,
    consumers: Iterable[str],
) -> None:
    """Validate a managed token against the exact endpoint contract of its consumers."""
    selected = tuple(dict.fromkeys(consumers))
    stored_consumers = panel.get("consumers") or ["config-profiles"]
    if (
        not isinstance(stored_consumers, list)
        or any(not isinstance(item, str) or item not in TOKEN_SCOPE_REQUIREMENTS for item in stored_consumers)
        or not set(selected).issubset(set(stored_consumers))
    ):
        raise RemnawaveAPIError(
            "Stored managed API token is not authorized for " + ", ".join(selected)
        )

    is_shared_token = set(stored_consumers) == set(SHARED_TOKEN_CONSUMERS)
    scope_consumers = SHARED_TOKEN_CONSUMERS if is_shared_token else selected
    required_scopes: set[str] = set()
    allowed_scopes: set[str] = set()
    # Only permissions that belong to these consumers are acceptable. A token
    # for Route Inspector must not smuggle in Config Profile write permission
    # merely because another Server Deployment consumer legitimately needs it.
    # The one canonical shared token is the explicit exception: validate its
    # complete reviewed union regardless of which consumer is asking to use it.
    for consumer in scope_consumers:
        requirement = TOKEN_SCOPE_REQUIREMENTS[consumer]
        resource_map = requirement.get("resources") or {
            requirement["resource"]: requirement.get("endpoints", ())
        }
        for endpoints in resource_map.values():
            for endpoint in endpoints:
                if isinstance(endpoint, (tuple, list)) and len(endpoint) == 3:
                    scope = endpoint[2]
                    required_scopes.add(scope)
                    allowed_scopes.add(scope)
        optional_map = requirement.get("optional_resources", {})
        if isinstance(optional_map, dict):
            for endpoints in optional_map.values():
                for endpoint in endpoints:
                    if isinstance(endpoint, (tuple, list)) and len(endpoint) == 3:
                        allowed_scopes.add(endpoint[2])

    scopes = panel.get("scopes")
    if scopes is None and selected == ("config-profiles",) and not is_shared_token:
        # Backwards compatibility for older Config Profiles-only tokens.
        return
    if not isinstance(scopes, list) or any(not isinstance(scope, str) for scope in scopes):
        raise RemnawaveAPIError(
            "Stored managed API token scopes do not exactly match the known endpoint permissions"
        )
    stored_scopes = set(scopes)
    if not required_scopes.issubset(stored_scopes) or not stored_scopes.issubset(allowed_scopes):
        raise RemnawaveAPIError(
            "Stored managed API token scopes do not exactly match the requested consumers"
        )
    if is_shared_token:
        # The canonical shared token has one reviewed scope contract. Do not
        # silently accept optional or newly introduced permissions.
        shared_required_scopes = {
            endpoint[2]
            for consumer_name, consumer_requirement in TOKEN_SCOPE_REQUIREMENTS.items()
            for endpoints in (
                consumer_requirement.get("resources") or {
                    consumer_requirement.get("resource"): consumer_requirement.get("endpoints", ())
                }
            ).values()
            for endpoint in endpoints
        }
        if stored_scopes != shared_required_scopes:
            raise RemnawaveAPIError(
                "The shared Server Deployment token has extra or missing scopes; "
                "expected the exact reviewed least-privilege scope set"
            )




def validate_panel_token(
    panel: dict,
    *,
    consumers: Iterable[str] = ("config-profiles",),
    api_call_fn: Callable | None = None,
    http_json_fn: Callable = http_json,
) -> dict:
    selected = tuple(dict.fromkeys(consumers))
    if not selected or any(item not in TOKEN_SCOPE_REQUIREMENTS for item in selected):
        raise RemnawaveAPIError("Unsupported or empty API token consumer selection")
    results: dict[str, dict] = {}
    for consumer in selected:
        if consumer in {"client-host-inspector", "client-host-manager"}:
            hosts = _call(
                panel, "GET", "/api/hosts",
                api_call_fn=api_call_fn, http_json_fn=http_json_fn,
            )
            if not isinstance(hosts, list):
                raise RemnawaveAPIError("Panel API response is incompatible; expected Host list")
            results[consumer] = {"hosts": hosts}
            continue
        if consumer == "subscription-settings":
            settings = _call(
                panel,
                "GET",
                "/api/subscription-settings",
                api_call_fn=api_call_fn,
                http_json_fn=http_json_fn,
            )
            if not isinstance(settings, dict) or not isinstance(settings.get("uuid"), str):
                raise RemnawaveAPIError(
                    "Panel API response is incompatible; expected Subscription Settings UUID"
                )
            results[consumer] = settings
            continue
        if consumer == "route-inspector":
            nodes = _call(panel, "GET", "/api/nodes", api_call_fn=api_call_fn, http_json_fn=http_json_fn)
            profiles = _call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn, http_json_fn=http_json_fn)
            node_items = nodes if isinstance(nodes, list) else (
                nodes.get("nodes") if isinstance(nodes, dict) else None
            )
            if not isinstance(node_items, list):
                raise RemnawaveAPIError("Panel API response is incompatible; expected Node list")
            if not isinstance(profiles, dict) or not isinstance(profiles.get("configProfiles"), list):
                raise RemnawaveAPIError("Panel API response is incompatible; expected response.configProfiles")
            results[consumer] = {
                "nodes": node_items,
                "configProfiles": profiles["configProfiles"],
            }
            continue
        if consumer == "config-profiles":
            path, expected_key = PROFILE_LIST_PATH, "configProfiles"
        else:
            path, expected_key = SUBSCRIPTION_TEMPLATE_LIST_PATH, "templates"
        result = _call(
            panel,
            "GET",
            path,
            api_call_fn=api_call_fn,
            http_json_fn=http_json_fn,
        )
        if not isinstance(result, dict) or not isinstance(result.get(expected_key), list):
            raise RemnawaveAPIError(
                f"Panel API response is incompatible; expected response.{expected_key}"
            )
        results[consumer] = result

    return results[selected[0]] if len(selected) == 1 else results


def _delete_legacy_file(path: Path) -> None:
    try:
        if path.is_file() and not path.is_symlink():
            path.unlink()
    except OSError:
        # The canonical copy has already been saved. A leftover duplicate is
        # less dangerous than failing a working integration after migration.
        pass


def get_managed_config(
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    legacy_paths: Iterable[Path | str] = (),
    consumers: Iterable[str] = ("config-profiles",),
    api_call_fn: Callable | None = None,
    http_json_fn: Callable = http_json,
) -> dict | None:
    """Return a validated managed token, migrating trusted legacy stores once."""
    canonical = Path(state_file)
    current = read_config(canonical)
    if current and current.get("tokenSource") != "server-deployment":
        raise RemnawaveAPIError(
            f"Refusing to overwrite unmanaged credentials in {canonical}"
        )
    if current.get("tokenSource") == "server-deployment":
        _assert_token_consumers(current, consumers)
        validate_panel_token(
            current, consumers=consumers, api_call_fn=api_call_fn, http_json_fn=http_json_fn
        )
        return current

    for raw_path in legacy_paths:
        legacy = Path(raw_path)
        if legacy == canonical:
            continue
        candidate = read_config(legacy)
        # Manually supplied tokens are intentionally not promoted to the
        # shared store. Only tokens previously minted by this project qualify.
        if candidate.get("tokenSource") != "server-deployment":
            continue
        try:
            _assert_token_consumers(candidate, consumers)
        except RemnawaveAPIError:
            continue
        try:
            validate_panel_token(
                candidate, consumers=consumers, api_call_fn=api_call_fn, http_json_fn=http_json_fn
            )
        except RemnawaveAuthError:
            continue
        save_config(candidate, canonical)
        _delete_legacy_file(legacy)
        print(_operator_text("Migrated managed Remnawave API credentials from {legacy} to shared storage.", "Перенесены управляемые учётные данные API Remnawave из {legacy} в общее хранилище.", legacy=legacy))
        return candidate
    return None


def revoke_api_token(
    url: str,
    token_uuid: str,
    admin_access_token: str,
    *,
    http_json_fn: Callable = http_json,
):
    """Revoke a just-created token using the admin JWT (API tokens cannot call this endpoint)."""
    try:
        import uuid
        normalized_uuid = str(uuid.UUID(token_uuid))
    except (ValueError, TypeError, AttributeError):
        raise RemnawaveAPIError("Panel returned an invalid API token UUID; automatic revocation is unavailable") from None

    normalized_url, _ = normalize_api_url(url)
    return http_json_fn(
        normalized_url + "/api/tokens/" + urllib.parse.quote(normalized_uuid, safe=""),
        "DELETE",
        admin_api_headers(normalized_url, admin_access_token),
    )


def create_api_token(
    url: str,
    local: bool,
    *,
    consumers: Iterable[str] = ("config-profiles",),
    token_name: str = TOKEN_NAME,
    include_optional_scopes: bool = True,
    admin_access_token: str | None = None,
    http_json_fn: Callable = http_json,
    input_fn: Callable = input,
    password_fn: Callable = getpass.getpass,
) -> tuple[str, str, str, list[str]]:
    if admin_access_token is None:
        print(_operator_text("\nRemnawave administrator authorization is required to create a Server Deployment API token.", "\nДля создания API-токена Server Deployment требуется авторизация администратора Remnawave."))
        username = input_fn(_operator_text("Panel administrator login: ", "Логин администратора Panel: ")).strip()
        password = password_fn(_operator_text("Panel administrator password (hidden): ", "Пароль администратора Panel (ввод скрыт): "))
        if not username or not password:
            raise RemnawaveAPIError(_operator_text("Administrator login and password are required to create an API token", "Для создания API-токена необходимо указать логин и пароль администратора."))

        auth = unwrap_response(
            http_json_fn(
                url + "/api/auth/login",
                "POST",
                api_headers(url),
                {"username": username, "password": password},
            )
        )
        access_token = auth.get("accessToken") if isinstance(auth, dict) else None
    else:
        # The pinned eGamesAPI installer already has a short-lived admin JWT
        # in memory while it provisions Panel + Node. Accept it only over
        # stdin, verify its ADMIN role claim, and never persist or print it.
        access_token = admin_access_token
        print(_operator_text("Using the in-memory administrator session supplied by the Remnawave installer.", "Используется сессия администратора из памяти, переданная установщиком Remnawave."))

    if not isinstance(access_token, str) or not access_token or jwt_role(access_token) != "ADMIN":
        raise RemnawaveAPIError(
            _operator_text("Remnawave authorization did not provide an administrator access token", "Авторизация Remnawave не вернула access token администратора.")
        )

    # Read the Panel's own permission catalog so this remains compatible
    # with its exact deployed API version. Fail closed if fine-grained scopes
    # cannot be resolved; never silently fall back to wildcard access.
    scope_catalog = http_json_fn(
        url + "/api/tokens/scopes",
        "GET",
        admin_api_headers(url, access_token),
    )
    consumers = tuple(dict.fromkeys(consumers))
    scopes = resolve_token_scopes(
        scope_catalog, consumers=consumers, include_optional=include_optional_scopes
    )
    print(_operator_text(
        "Requesting API scopes for {consumers}: {scopes}; token expires in {days} days.",
        "Запрашиваются разрешения API для {consumers}: {scopes}; срок действия токена — {days} дней.",
        consumers=", ".join(consumers), scopes=", ".join(scopes), days=TOKEN_EXPIRES_DAYS,
    ))
    minted = unwrap_response(
        http_json_fn(
            url + "/api/tokens",
            "POST",
            admin_api_headers(url, access_token),
            {
                "name": token_name,
                "expiresInDays": TOKEN_EXPIRES_DAYS,
                "scopes": scopes,
            },
        )
    )
    token_uuid = minted.get("uuid") if isinstance(minted, dict) else None
    token = minted.get("token") if isinstance(minted, dict) else None
    if not isinstance(token_uuid, str) or not token_uuid:
        raise RemnawaveAPIError(_operator_text(
            "Panel response did not include the new API token UUID; automatic cleanup cannot be guaranteed",
            "Ответ Panel не содержит UUID нового API-токена; автоматический отзыв токена не может быть гарантирован.",
        ))
    if not isinstance(token, str) or not token:
        # The token row may already exist even if the one-time secret is absent.
        # Revoke it immediately while the admin JWT is still in memory.
        try:
            revoke_api_token(url, token_uuid, access_token, http_json_fn=http_json_fn)
        except Exception as cleanup_error:
            print(_operator_text(
                "WARNING: Could not revoke incomplete API token {uuid}: {error}",
                "ВНИМАНИЕ: не удалось отозвать неполный API-токен {uuid}: {error}",
                uuid=token_uuid, error=cleanup_error,
            ), file=sys.stderr)
        raise RemnawaveAPIError(_operator_text(
            "Could not create Server Deployment API token; the Panel returned no token",
            "Не удалось создать API-токен Server Deployment: Panel не вернула значение токена.",
        ))
    return token, token_uuid, access_token, scopes


def _read_existing_candidates(
    state_file: Path,
    legacy_paths: Iterable[Path | str],
) -> list[tuple[Path, dict]]:
    candidates: list[tuple[Path, dict]] = []
    for path in (state_file, *(Path(item) for item in legacy_paths)):
        if any(existing_path == path for existing_path, _ in candidates):
            continue
        data = read_config(path)
        if data.get("tokenSource") == "server-deployment":
            candidates.append((path, data))
    return candidates


def configure_api(
    url: str | None = None,
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    legacy_paths: Iterable[Path | str] = (),
    consumers: Iterable[str] = ("config-profiles",),
    token_name: str = TOKEN_NAME,
    include_optional_scopes: bool = True,
    admin_access_token: str | None = None,
    http_json_fn: Callable = http_json,
    api_call_fn: Callable | None = None,
    input_fn: Callable = input,
    password_fn: Callable = getpass.getpass,
) -> dict:
    consumers = tuple(dict.fromkeys(consumers))
    if not consumers or any(item not in TOKEN_SCOPE_REQUIREMENTS for item in consumers):
        raise RemnawaveAPIError("Unsupported or empty API token consumer selection")
    target = Path(state_file)
    target_data = read_config(target)
    if target_data and target_data.get("tokenSource") != "server-deployment":
        raise RemnawaveAPIError(
            f"Refusing to overwrite unmanaged credentials in {target}; move them aside or explicitly migrate them first"
        )
    # A previous Server Deployment token may cover only an older subset of
    # consumers. It is a migration candidate, not a reason to abort setup.
    candidates = _read_existing_candidates(target, legacy_paths)
    default_url = next(
        (config.get("url") for _, config in candidates if config.get("url")),
        DEFAULT_API_URL,
    )
    if url is None:
        entered = input_fn(_operator_text("Remnawave API URL [{url}]: ", "URL API Remnawave [{url}]: ", url=default_url)).strip()
        url = entered or default_url
    normalized_url, local = normalize_api_url(url)
    refresh_candidate: tuple[Path, dict] | None = None
    rejected_saved_candidates: list[tuple[Path, dict]] = []

    for candidate_path, candidate in candidates:
        if candidate.get("url") != normalized_url or not candidate.get("token"):
            continue

        # A previous per-feature token may legitimately cover only a subset
        # of the requested shared consumers. Validate its own stored contract
        # before treating it as a migration candidate. Corrupt scope metadata
        # must never be silently discarded in favour of a newly minted token.
        stored_consumers = candidate.get("consumers") or ["config-profiles"]
        if not isinstance(stored_consumers, list):
            raise RemnawaveAPIError(
                f"Stored managed API token consumer metadata is invalid in {candidate_path}; refusing replacement"
            )
        stored_consumers = tuple(dict.fromkeys(stored_consumers))
        _assert_token_consumers(candidate, stored_consumers)
        candidate_covers_request = set(consumers).issubset(set(stored_consumers))
        validation_consumers = consumers if candidate_covers_request else stored_consumers
        if candidate_covers_request:
            _assert_token_consumers(candidate, consumers)

        try:
            validate_panel_token(
                candidate,
                consumers=validation_consumers,
                api_call_fn=api_call_fn,
                http_json_fn=http_json_fn,
            )
        except RemnawaveAuthError:
            rejected_saved_candidates.append((candidate_path, candidate))
            print(_operator_text(
                "A saved Server Deployment API token was rejected by the Panel; replacement requires explicit confirmation.",
                "Panel отклонил сохранённый API-токен Server Deployment; замена требует явного подтверждения.",
            ))
            continue

        # A valid old token that does not cover the requested consumer set is
        # retained as a migration input; minting a shared token is intentional.
        if not candidate_covers_request:
            continue

        candidate_scopes = set(candidate.get("scopes") or [])
        can_enrich_profile = bool(
            candidate_scopes.intersection({
                "config-profiles:get",
                "config-profiles:get-computed",
            })
        )
        if consumers == ("route-inspector",) and not can_enrich_profile:
            answer = input_fn(_operator_text(
                "The saved Route Inspector token is valid but has list-only Config Profile access. Recreate it to add optional read-only profile details advertised by the Panel? [y/N]: ",
                "Сохранённый токен Route Inspector действителен, но имеет доступ только к списку Config Profile. Пересоздать его и добавить необязательное чтение подробностей профиля, поддерживаемых Panel? [y/N]: ",
            )).strip().lower()
            if answer in ("y", "yes"):
                refresh_candidate = (candidate_path, candidate)
                print(_operator_text("Creating a replacement Route Inspector token; the saved token will remain active until validation succeeds.", "Создаётся новый токен Route Inspector; старый останется активен, пока новый не пройдёт проверку."))
                break
        if candidate_path != target:
            save_config(candidate, target)
            _delete_legacy_file(candidate_path)
            print(_operator_text("Migrated managed Remnawave API credentials to shared storage.", "Управляемые учётные данные API Remnawave перенесены в общее хранилище."))
        return candidate

    if rejected_saved_candidates:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise RemnawaveAPIError(
                "A saved Server Deployment API token was rejected by the Panel; "
                "refusing to mint a replacement without interactive confirmation"
            )
        try:
            answer = input_fn(_operator_text(
                "A saved Server Deployment API token was rejected by the Panel. Create a replacement token now? [y/N]: ",
                "Panel отклонил сохранённый API-токен Server Deployment. Создать токен на замену сейчас? [y/N]: ",
            )).strip().lower()
        except (UnicodeDecodeError, EOFError):
            raise RemnawaveAPIError(
                "Saved API token replacement was not confirmed; no new token was created"
            ) from None
        if answer not in ("y", "yes", "д", "да"):
            raise RemnawaveAPIError(
                "Saved API token replacement was declined; no new token was created"
            )

    # Keep an exact before-image so a post-os.replace fsync error or failed
    # read-back cannot destroy the previously working credentials.
    original_state = target.read_bytes() if target.is_file() and not target.is_symlink() else None
    original_mode = (target.stat().st_mode & 0o777) if original_state is not None else 0o600

    token, token_uuid, admin_access_token, scopes = create_api_token(
        normalized_url,
        local,
        consumers=consumers,
        token_name=token_name,
        include_optional_scopes=include_optional_scopes,
        admin_access_token=admin_access_token,
        http_json_fn=http_json_fn,
        input_fn=input_fn,
        password_fn=password_fn,
    )
    panel = {
        **target_data,
        "url": normalized_url,
        "token": token,
        "tokenSource": "server-deployment",
        "tokenUuid": token_uuid,
        "scopes": scopes,
        "consumers": list(consumers),
    }
    expected_new_state = (json.dumps(panel, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        result = validate_panel_token(
            panel,
            consumers=consumers,
            api_call_fn=api_call_fn,
            http_json_fn=http_json_fn,
        )
        save_config(panel, target)
        if read_config(target) != panel:
            raise RemnawaveAPIError(
                "Stored Remnawave API state did not match the newly validated token"
            )
    except BaseException as setup_error:
        # Restore the previous credentials before revoking the new token. A
        # directory-fsync failure may be raised after os.replace has already
        # published the new file, so an ordinary exception is not proof that
        # the old state is still present.
        restored = _restore_failed_token_state(
            target,
            expected_new=expected_new_state,
            original=original_state,
            original_mode=original_mode,
        )
        if restored:
            try:
                revoke_api_token(
                    normalized_url,
                    token_uuid,
                    admin_access_token,
                    http_json_fn=http_json_fn,
                )
            except Exception as cleanup_error:
                print(_operator_text(
                    "WARNING: API token {uuid} may still be active; automatic revocation failed: {error}",
                    "ВНИМАНИЕ: API-токен {uuid} может оставаться активным; автоматический отзыв не удался: {error}",
                    uuid=token_uuid, error=cleanup_error,
                ), file=sys.stderr)
        else:
            print(_operator_text(
                "WARNING: Could not safely restore the previous API state; the new token {uuid} was left active to avoid breaking the stored credentials.",
                "ВНИМАНИЕ: не удалось безопасно восстановить прежнее состояние API; новый токен {uuid} оставлен активным, чтобы не нарушить сохранённые учётные данные.",
                uuid=token_uuid,
            ), file=sys.stderr)

        if isinstance(setup_error, RemnawaveAPIError):
            raise
        if isinstance(setup_error, Exception):
            raise RemnawaveAPIError(
                f"Could not validate or store the newly created API token: {setup_error}"
            ) from None
        raise
    # Retire any previous Server Deployment-managed per-feature tokens only
    # after the replacement shared token has passed every API read check and
    # has been persisted. Never touch tokens not marked as project-managed.
    superseded: set[str] = set()
    for old_path, old_panel in candidates:
        old_uuid = old_panel.get("tokenUuid")
        if not isinstance(old_uuid, str) or not old_uuid or old_uuid == token_uuid or old_uuid in superseded:
            continue
        superseded.add(old_uuid)
        try:
            revoke_api_token(
                normalized_url, old_uuid, admin_access_token, http_json_fn=http_json_fn
            )
        except Exception as cleanup_error:
            print(_operator_text(
                "WARNING: obsolete Server Deployment token {uuid} may still be active; revoke it in Remnawave Settings → API Tokens: {error}",
                "ВНИМАНИЕ: устаревший токен Server Deployment {uuid} может оставаться активным; отзови его в Remnawave Settings → API Tokens: {error}",
                uuid=old_uuid, error=cleanup_error,
            ), file=sys.stderr)
        else:
            if old_path != target:
                _delete_legacy_file(old_path)

    if refresh_candidate:
        old_path, old_panel = refresh_candidate
        if old_path != target:
            _delete_legacy_file(old_path)
        old_uuid = old_panel.get("tokenUuid")
        if isinstance(old_uuid, str) and old_uuid and old_uuid != token_uuid:
            try:
                revoke_api_token(
                    normalized_url,
                    old_uuid,
                    admin_access_token,
                    http_json_fn=http_json_fn,
                )
            except Exception as cleanup_error:
                print(_operator_text(
                    "WARNING: the new Route Inspector token is active, but the previous token could not be revoked: {error}",
                    "ВНИМАНИЕ: новый токен Route Inspector активен, но предыдущий токен не удалось отозвать: {error}",
                    error=cleanup_error,
                ), file=sys.stderr)
    if local:
        print(_operator_text("Using local Remnawave Backend; trusted reverse-proxy headers enabled.", "Используется локальный Remnawave Backend; доверенные заголовки reverse proxy включены."))
    else:
        print(_operator_text("Using HTTPS reverse-proxy URL; forwarded headers are provided by the proxy.", "Используется HTTPS reverse proxy; forwarded-заголовки предоставляет прокси."))
    if len(consumers) == 1:
        consumer = consumers[0]
        if consumer == "route-inspector":
            print(_operator_text(
                "Remnawave API connected; {nodes} Nodes and {profiles} Config Profiles found.",
                "API Remnawave подключён; найдено Node: {nodes}, Config Profile: {profiles}.",
                nodes=len(result["nodes"]), profiles=len(result["configProfiles"]),
            ))
        elif consumer == "subscription-settings":
            print(_operator_text("Remnawave API connected; Subscription Settings read/update permissions validated.", "API Remnawave подключён; права чтения и обновления Subscription Settings проверены."))
        else:
            result_key = "configProfiles" if consumer == "config-profiles" else "templates"
            print(_operator_text("Remnawave API connected; {count} {key} found.", "API Remnawave подключён; найдено элементов {key}: {count}.", count=len(result[result_key]), key=result_key))
    else:
        print(_operator_text(
            "Remnawave API connected; one '{token}' token validated for {consumer_count} consumers with {scope_count} exact endpoint scopes.",
            "API Remnawave подключён; один токен '{token}' проверен для потребителей: {consumer_count}, точных разрешений endpoint: {scope_count}.",
            token=token_name, consumer_count=len(consumers), scope_count=len(scopes),
        ))
        print(_operator_text("Granted scopes: {scopes}", "Выданные разрешения: {scopes}", scopes=", ".join(scopes)))
    print(_operator_text("Credentials stored in {target} with directory/file permissions 0700/0600.", "Учётные данные сохранены в {target}; права каталога/файла — 0700/0600.", target=target))
    return panel




def configure_shared_api(
    url: str | None = None,
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    http_json_fn: Callable = http_json,
    input_fn: Callable = input,
    password_fn: Callable = getpass.getpass,
    admin_access_token: str | None = None,
) -> dict:
    """Create or reuse the single least-privilege Server Deployment API token."""
    return configure_api(
        url=url,
        state_file=state_file,
        legacy_paths=LEGACY_TOKEN_STATE_FILES,
        consumers=SHARED_TOKEN_CONSUMERS,
        token_name=TOKEN_NAME,
        include_optional_scopes=False,
        admin_access_token=admin_access_token,
        http_json_fn=http_json_fn,
        input_fn=input_fn,
        password_fn=password_fn,
    )




def configure_extended_plus_tokens(
    *,
    config_state_file: Path | str = DEFAULT_STATE_FILE,
    whitelist_state_file: Path | str = DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    host_inspector_state_file: Path | str = DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE,
    url: str | None = None,
    http_json_fn: Callable = http_json,
    input_fn: Callable = input,
    password_fn: Callable = getpass.getpass,
) -> dict[str, dict]:
    """Compatibility entry point: Extended+ now uses the same single shared token."""
    panel = configure_shared_api(
        url=url,
        state_file=config_state_file,
        http_json_fn=http_json_fn,
        input_fn=input_fn,
        password_fn=password_fn,
    )
    return {consumer: panel for consumer in SHARED_TOKEN_CONSUMERS}



def list_config_profiles(
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    http_json_fn: Callable = http_json,
) -> list[dict]:
    """Return a validated Config Profile list for numbered operator selection."""
    panel = get_managed_config(state_file, consumers=("config-profiles",), http_json_fn=http_json_fn)
    if not panel:
        raise RemnawaveAPIError("Config Profile API token is not configured; run Extended+ API setup first")
    result = api_call(panel, "GET", PROFILE_LIST_PATH, http_json_fn=http_json_fn)
    profiles = result.get("configProfiles") if isinstance(result, dict) else None
    if not isinstance(profiles, list):
        raise RemnawaveAPIError("Panel API response is incompatible; expected Config Profile list")

    normalized: list[dict[str, str]] = []
    seen_uuids: set[str] = set()
    uuid_pattern = (
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    for index, item in enumerate(profiles):
        if not isinstance(item, dict):
            raise RemnawaveAPIError(
                f"Panel Config Profile list item {index} is not an object"
            )
        name, raw_uuid = item.get("name"), item.get("uuid")
        if (
            not isinstance(name, str)
            or not name.strip()
            or name != name.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise RemnawaveAPIError(
                f"Panel Config Profile list item {index} has an invalid name"
            )
        if (
            not isinstance(raw_uuid, str)
            or raw_uuid != raw_uuid.strip()
            or not re.fullmatch(uuid_pattern, raw_uuid)
        ):
            raise RemnawaveAPIError(
                f"Panel Config Profile list item {index} has an invalid UUID"
            )
        canonical_uuid = raw_uuid.lower()
        if canonical_uuid in seen_uuids:
            raise RemnawaveAPIError(
                "Panel Config Profile list contains a duplicate UUID"
            )
        seen_uuids.add(canonical_uuid)
        normalized.append({"name": name, "uuid": canonical_uuid})
    return normalized

def get_config_profile(
    profile_uuid: str,
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    http_json_fn: Callable = http_json,
) -> dict:
    """Read one Config Profile by UUID; this helper never sends a write request."""
    if not isinstance(profile_uuid, str) or not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        profile_uuid,
    ):
        raise RemnawaveAPIError("Invalid Config Profile UUID")
    panel = get_managed_config(
        state_file, consumers=("config-profiles",), http_json_fn=http_json_fn
    )
    if not panel:
        raise RemnawaveAPIError(
            "Config Profile API token is not configured; run Extended+ API setup first"
        )
    canonical_uuid = profile_uuid.lower()
    path = PROFILE_LIST_PATH + "/" + urllib.parse.quote(canonical_uuid, safe="")
    result = api_call(panel, "GET", path, http_json_fn=http_json_fn)
    if not isinstance(result, dict):
        raise RemnawaveAPIError("Panel API response is incompatible; expected Config Profile object")
    returned_uuid = result.get("uuid")
    if not isinstance(returned_uuid, str) or returned_uuid.lower() != canonical_uuid:
        raise RemnawaveAPIError("Panel returned a different Config Profile UUID")
    result["uuid"] = canonical_uuid
    config = result.get("config")
    name = result.get("name")
    if not isinstance(name, str) or not name.strip() or not isinstance(config, dict):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected profile name and config object"
        )
    if not isinstance(result.get("inbounds"), list):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected top-level inbounds metadata list"
        )
    if not isinstance(config.get("inbounds"), list):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected config.inbounds list"
        )
    nodes = result.get("nodes", [])
    if nodes is not None and not isinstance(nodes, list):
        raise RemnawaveAPIError("Panel API response is incompatible; expected nodes list")
    return result


def inspect_config_profile(
    profile_uuid: str,
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    loopback_host: str = "127.0.0.1",
    loopback_port: int = 1443,
    http_json_fn: Callable = http_json,
) -> dict:
    """Read and validate the selected profile's loopback inbound without mutation."""
    profile = get_config_profile(profile_uuid, state_file, http_json_fn=http_json_fn)
    import remnawave_config_inspector
    return remnawave_config_inspector.inspect_profile(
        profile, loopback_host=loopback_host, loopback_port=loopback_port
    )


def print_config_profile_inspection(
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    loopback_host: str = "127.0.0.1",
    loopback_port: int = 1443,
    input_fn: Callable = input,
) -> int:
    """Offer numbered Config Profile selection and print a secret-safe inspection."""
    profiles = list_config_profiles(state_file)
    if not profiles:
        print(_operator_text(
            "No Config Profiles were returned by Remnawave.",
            "Remnawave не вернул ни одного Config Profile.",
        ))
        return 10
    print(_operator_text("CONFIG PROFILES", "ПРОФИЛИ CONFIG"))
    for index, profile in enumerate(profiles, start=1):
        # Names are not unique in Remnawave; show the stable identity beside
        # each label so the operator can distinguish same-name profiles.
        print(f"  {index}. {profile['name']} [{profile['uuid']}]")
    try:
        selected = input_fn(_operator_text(
            "Select Config Profile number [0 to cancel]: ",
            "Выбери номер Config Profile [0 — отмена]: ",
        )).strip()
    except (EOFError, UnicodeDecodeError, KeyboardInterrupt):
        print(_operator_text(
            "Config Profile inspection cancelled: terminal input unavailable.",
            "Проверка Config Profile отменена: ввод из терминала недоступен.",
        ))
        return 10
    if selected == "0":
        print(_operator_text("Config Profile inspection cancelled.", "Проверка Config Profile отменена."))
        return 10
    if not re.fullmatch(r"[0-9]{1,6}", selected):
        raise RemnawaveAPIError("Invalid Config Profile selection")
    index = int(selected)
    if not 1 <= index <= len(profiles):
        raise RemnawaveAPIError("Invalid Config Profile selection")
    profile = profiles[index - 1]
    report = inspect_config_profile(
        profile["uuid"], state_file,
        loopback_host=loopback_host, loopback_port=loopback_port,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("status") == "PASS" else 2

def print_config_profiles(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    profiles = list_config_profiles(state_file)
    if not profiles:
        print(_operator_text("No Config Profiles were returned by Remnawave.", "Remnawave не вернул ни одного Config Profile."))
        return 10
    print(_operator_text("CONFIG PROFILES", "ПРОФИЛИ CONFIG"))
    for index, profile in enumerate(profiles, start=1):
        print(f"  {index}. {profile['name']}")
    return 0

def report_status(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    config = read_config(state_file)
    if config.get("tokenSource") != "server-deployment" or not config.get("token"):
        print(_operator_text("Remnawave API: not configured.", "API Remnawave: не настроен."))
        return 10
    print(_operator_text("Remnawave API: configured ({url}).", "API Remnawave: настроен ({url}).", url=config.get("url", "URL unavailable")))
    print(_operator_text("Token name: server-deployment", "Имя токена: server-deployment"))
    scopes = config.get("scopes")
    if isinstance(scopes, list) and all(isinstance(scope, str) for scope in scopes):
        print(_operator_text("Stored endpoint scopes ({count}): {scopes}", "Сохранённые разрешения endpoint ({count}): {scopes}", count=len(scopes), scopes=", ".join(scopes)))
    else:
        print(_operator_text("Stored scope metadata is missing; reconfigure the shared token to audit its exact permissions.", "Метаданные разрешений отсутствуют; перенастрой общий токен, чтобы проверить точный набор прав."))
    print(_operator_text("Token value is intentionally not displayed.", "Значение токена намеренно не отображается."))
    return 0


def initial_setup(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    # The eGamesAPI install hook may have already provisioned the shared token
    # using the one-time ADMIN JWT in the same Panel install session. Read and
    # validate existing state without converting failures into "not configured".
    configured = read_config(state_file)
    if configured:
        if configured.get("tokenSource") != "server-deployment":
            raise RemnawaveAPIError(
                f"Refusing to overwrite unmanaged credentials in {state_file}"
            )
        stored_consumers = configured.get("consumers") or ["config-profiles"]
        if not isinstance(stored_consumers, list):
            raise RemnawaveAPIError(
                f"Stored managed API token consumer metadata is invalid in {state_file}"
            )
        _assert_token_consumers(configured, stored_consumers)
        if not configured.get("token"):
            raise RemnawaveAPIError(
                f"Stored managed API token is incomplete in {state_file}; refusing replacement"
            )
        if set(stored_consumers) == set(SHARED_TOKEN_CONSUMERS):
            _assert_token_consumers(configured, SHARED_TOKEN_CONSUMERS)
            print(_operator_text("Shared Server Deployment API token is already configured; reusing it.", "Общий API-токен Server Deployment уже настроен; используется существующий."))
            return 0
        print(_operator_text(
            "A valid legacy Server Deployment token is stored for a subset of consumers; explicit confirmation is required to create the shared token.",
            "Сохранён действующий старый токен Server Deployment для части потребителей; для создания общего токена требуется явное подтверждение.",
        ))
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(_operator_text("Remnawave API setup skipped: an interactive terminal is required.", "Настройка API Remnawave пропущена: требуется интерактивный терминал."))
        return 10
    try:
        answer = input(_operator_text("Configure the shared Remnawave API token now? [y/N]: ", "Настроить общий API-токен Remnawave сейчас? [y/N]: ")).strip().lower()
    except (UnicodeDecodeError, EOFError):
        print(_operator_text(
            "Remnawave API setup skipped: terminal input could not be decoded. Retry later from Manage server using an English keyboard and y/n.",
            "Настройка API Remnawave пропущена: не удалось декодировать ввод терминала. Повтори позже через Manage server, используя английскую раскладку и y/n.",
        ))
        return 10
    if answer not in ("y", "yes", "д", "да"):
        print(_operator_text("Remnawave API setup skipped; it can be configured later from Manage server.", "Настройка API Remnawave пропущена; её можно выполнить позже через Manage server."))
        return 10
    configure_shared_api(state_file=state_file)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text("Manage the shared Server Deployment API token for Remnawave.", "Управление общим API-токеном Server Deployment для Remnawave."))
    parser.add_argument(
        "action",
        choices=(
            "initial", "configure", "status",
            "configure-client-whitelist", "status-client-whitelist",
            "configure-route-inspector", "status-route-inspector",
            "configure-subscription-settings", "status-subscription-settings",
            "configure-extended-plus", "configure-from-admin-jwt", "list-config-profiles", "inspect-config-profile",
        ),
        help=_operator_text("configure/status the single shared Server Deployment API token", "настройка/проверка единого общего API-токена Server Deployment"),
    )
    parser.add_argument("--state-file", default=None)
    parser.add_argument("--whitelist-state-file", default=None)
    parser.add_argument("--url", default=None)
    parser.add_argument("--loopback-host", default=os.environ.get("XRAY_LOOPBACK_HOST", "127.0.0.1"))
    parser.add_argument("--loopback-port", type=int, default=int(os.environ.get("XRAY_LOOPBACK_PORT", "1443")))
    args = parser.parse_args(argv)
    try:
        state_file = args.state_file or str(DEFAULT_STATE_FILE)
        if args.action in (
            "status", "status-client-whitelist", "status-route-inspector",
            "status-subscription-settings",
        ):
            return report_status(state_file)
        if args.action == "initial":
            return initial_setup(Path(state_file))
        if args.action == "list-config-profiles":
            return print_config_profiles(state_file)
        if args.action == "inspect-config-profile":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise RemnawaveAPIError("Interactive Config Profile selection requires a TTY")
            return print_config_profile_inspection(
                state_file, loopback_host=args.loopback_host,
                loopback_port=args.loopback_port,
            )
        if args.action == "configure-from-admin-jwt":
            raw = sys.stdin.read(16385)
            admin_access_token = raw.strip()
            if (
                not admin_access_token
                or len(admin_access_token) > 16384
                or any(character.isspace() for character in admin_access_token)
                or jwt_role(admin_access_token) != "ADMIN"
            ):
                raise RemnawaveAPIError(
                    _operator_text("Expected one ADMIN access token on stdin; token was not accepted", "В stdin ожидался один ADMIN access token; токен не принят.")
                )
            configure_shared_api(
                url=args.url,
                state_file=state_file,
                admin_access_token=admin_access_token,
            )
            return 0
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise RemnawaveAPIError(_operator_text("Interactive Remnawave API configuration requires a TTY", "Для интерактивной настройки API Remnawave требуется TTY."))
        configure_shared_api(state_file=state_file)
        return 0
    except RemnawaveAPIError as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
