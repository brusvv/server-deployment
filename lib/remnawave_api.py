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
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

DEFAULT_API_URL = "http://127.0.0.1:3000"
DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_STATE_FILE = Path(
    os.environ.get(
        "SD_REMNAWAVE_API_STATE_FILE",
        str(DEFAULT_STATE_DIR / "remnawave" / "api.json"),
    )
)
DEFAULT_CLIENT_WHITELIST_STATE_FILE = (
    DEFAULT_STATE_DIR / "remnawave" / "client-whitelist-api.json"
)
DEFAULT_CLIENT_HOST_INSPECTOR_STATE_FILE = (
    DEFAULT_STATE_DIR / "remnawave" / "client-host-inspector-api.json"
)
DEFAULT_ROUTE_INSPECTOR_STATE_FILE = (
    DEFAULT_STATE_DIR / "remnawave" / "route-inspector-api.json"
)
DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE = (
    DEFAULT_STATE_DIR / "remnawave" / "subscription-settings-api.json"
)
TOKEN_NAME = "server-deployment-api"
CLIENT_WHITELIST_TOKEN_NAME = "sd-client-whitelist"
CLIENT_HOST_INSPECTOR_TOKEN_NAME = "sd-client-host-inspector"
ROUTE_INSPECTOR_TOKEN_NAME = "sd-route-inspector"
SUBSCRIPTION_SETTINGS_TOKEN_NAME = "sd-subscription-settings"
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
    # Separate global Subscription Settings access for Response Rules/HWID.
    "subscription-settings": {
        "resource": "subscription-settings",
        "endpoints": (
            ("GET", "/subscription-settings", "subscription-settings:get"),
            ("PATCH", "/subscription-settings", "subscription-settings:update"),
        ),
    },
    # Separate least-privilege token used only to populate Route Inspector menus.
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

        optional_map = requirement.get("optional_resources", {})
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
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    descriptor, temporary = tempfile.mkstemp(
        prefix="." + target.name + ".", dir=str(target.parent)
    )
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(config, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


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
        if body is None:
            return api_call_fn(panel, method, path)
        return api_call_fn(panel, method, path, body)
    return api_call(panel, method, path, body, http_json_fn=http_json_fn)


def _assert_token_consumers(
    panel: dict,
    consumers: Iterable[str],
) -> None:
    selected = tuple(dict.fromkeys(consumers))
    stored_consumers = panel.get("consumers") or ["config-profiles"]
    if (
        not isinstance(stored_consumers, list)
        or any(not isinstance(item, str) for item in stored_consumers)
        or not set(selected).issubset(set(stored_consumers))
    ):
        raise RemnawaveAPIError(
            "Stored managed API token is not authorized for " + ", ".join(selected)
        )

    required_scopes: set[str] = set()
    for consumer in selected:
        requirement = TOKEN_SCOPE_REQUIREMENTS[consumer]
        resource_map = requirement.get("resources")
        if isinstance(resource_map, dict):
            endpoint_groups = resource_map.values()
        else:
            endpoint_groups = (requirement.get("endpoints", ()),)
        for endpoints in endpoint_groups:
            for endpoint in endpoints:
                if isinstance(endpoint, (tuple, list)) and len(endpoint) == 3:
                    required_scopes.add(endpoint[2])
    scopes = panel.get("scopes")
    if scopes is None and selected == ("config-profiles",):
        # Backwards compatibility for older Config Profiles tokens issued
        # before this project started persisting the scope metadata.
        return
    if (
        not isinstance(scopes, list)
        or any(not isinstance(scope, str) for scope in scopes)
    ):
        raise RemnawaveAPIError(
            "Stored managed API token scopes do not exactly match the requested consumers"
        )
    stored_scopes = set(scopes)
    optional_scopes: set[str] = set()
    for consumer in selected:
        requirement = TOKEN_SCOPE_REQUIREMENTS[consumer]
        optional_map = requirement.get("optional_resources", {})
        if isinstance(optional_map, dict):
            for endpoints in optional_map.values():
                for endpoint in endpoints:
                    if isinstance(endpoint, (tuple, list)) and len(endpoint) == 3:
                        optional_scopes.add(endpoint[2])
    allowed_scopes = required_scopes | optional_scopes
    # Optional Route Inspector features may be granted independently. Keep the
    # mandatory Node/Profile list scopes required, but accept any subset of the
    # exact read-only optional scopes advertised by the Panel. This preserves
    # existing list-only tokens while allowing a later token to add profile
    # details or user lookup without broadening access.
    if not required_scopes.issubset(stored_scopes) or not stored_scopes.issubset(allowed_scopes):
        raise RemnawaveAPIError(
            "Stored managed API token scopes do not exactly match the requested consumers"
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
        if consumer == "client-host-inspector":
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
        print(f"Migrated managed Remnawave API credentials from {legacy} to shared storage.")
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
    http_json_fn: Callable = http_json,
    input_fn: Callable = input,
    password_fn: Callable = getpass.getpass,
) -> tuple[str, str, str, list[str]]:
    print("\nRemnawave administrator authorization is required to create a Server Deployment API token.")
    username = input_fn("Panel administrator login: ").strip()
    password = password_fn("Panel administrator password (hidden): ")
    if not username or not password:
        raise RemnawaveAPIError("Administrator login and password are required to create an API token")

    headers = api_headers(url)
    auth = unwrap_response(
        http_json_fn(
            url + "/api/auth/login",
            "POST",
            headers,
            {"username": username, "password": password},
        )
    )
    access_token = auth.get("accessToken") if isinstance(auth, dict) else None
    if not access_token or jwt_role(access_token) != "ADMIN":
        raise RemnawaveAPIError(
            "Remnawave login did not return an administrator access token"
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
    scopes = resolve_token_scopes(scope_catalog, consumers=consumers)
    print(
        "Requesting API scopes for " + ", ".join(consumers) + ": "
        + ", ".join(scopes)
        + f"; token expires in {TOKEN_EXPIRES_DAYS} days."
    )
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
        raise RemnawaveAPIError(
            "Panel response did not include the new API token UUID; automatic cleanup cannot be guaranteed"
        )
    if not isinstance(token, str) or not token:
        # The token row may already exist even if the one-time secret is absent.
        # Revoke it immediately while the admin JWT is still in memory.
        try:
            revoke_api_token(url, token_uuid, access_token, http_json_fn=http_json_fn)
        except Exception as cleanup_error:
            print(
                f"WARNING: Could not revoke incomplete API token {token_uuid}: {cleanup_error}",
                file=sys.stderr,
            )
        raise RemnawaveAPIError(
            "Could not create Server Deployment API token; the Panel returned no token"
        )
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
    if target_data and target_data.get("tokenSource") == "server-deployment":
        _assert_token_consumers(target_data, consumers)
    candidates = _read_existing_candidates(target, legacy_paths)
    default_url = next(
        (config.get("url") for _, config in candidates if config.get("url")),
        DEFAULT_API_URL,
    )
    if url is None:
        entered = input_fn(f"Remnawave API URL [{default_url}]: ").strip()
        url = entered or default_url
    normalized_url, local = normalize_api_url(url)
    refresh_candidate: tuple[Path, dict] | None = None

    for candidate_path, candidate in candidates:
        if candidate.get("url") != normalized_url or not candidate.get("token"):
            continue
        try:
            _assert_token_consumers(candidate, consumers)
        except RemnawaveAPIError:
            continue
        try:
            validate_panel_token(
                candidate,
                consumers=consumers,
                api_call_fn=api_call_fn,
                http_json_fn=http_json_fn,
            )
        except RemnawaveAuthError:
            print("Saved Server Deployment API token was rejected; requesting a replacement.")
            continue
        candidate_scopes = set(candidate.get("scopes") or [])
        can_enrich_profile = bool(
            candidate_scopes.intersection({
                "config-profiles:get",
                "config-profiles:get-computed",
            })
        )
        if consumers == ("route-inspector",) and not can_enrich_profile:
            answer = input_fn(
                "The saved Route Inspector token is valid but has list-only Config Profile access. "
                "Recreate it to add optional read-only profile details advertised by the Panel? [y/N]: "
            ).strip().lower()
            if answer in ("y", "yes"):
                refresh_candidate = (candidate_path, candidate)
                print("Creating a replacement Route Inspector token; the saved token will remain active until validation succeeds.")
                break
        if candidate_path != target:
            save_config(candidate, target)
            _delete_legacy_file(candidate_path)
            print("Migrated managed Remnawave API credentials to shared storage.")
        return candidate

    token, token_uuid, admin_access_token, scopes = create_api_token(
        normalized_url,
        local,
        consumers=consumers,
        token_name=token_name,
        http_json_fn=http_json_fn,
        input_fn=input_fn,
        password_fn=password_fn,
    )
    panel = {
        "url": normalized_url,
        "token": token,
        "tokenSource": "server-deployment",
        "tokenUuid": token_uuid,
        "scopes": scopes,
        "consumers": list(consumers),
    }
    try:
        result = validate_panel_token(
            panel,
            consumers=consumers,
            api_call_fn=api_call_fn,
            http_json_fn=http_json_fn,
        )
        save_config(panel, target)
    except BaseException as setup_error:
        # A minted token must not remain active when validation or local
        # persistence fails. DELETE requires the short-lived admin JWT.
        try:
            revoke_api_token(
                normalized_url,
                token_uuid,
                admin_access_token,
                http_json_fn=http_json_fn,
            )
        except Exception as cleanup_error:
            print(
                f"WARNING: API token {token_uuid} may still be active; automatic revocation failed: {cleanup_error}",
                file=sys.stderr,
            )
        else:
            # save_config is atomic, but a post-replace filesystem error can
            # still leave the newly written token file behind.
            try:
                if target.is_file() and not target.is_symlink():
                    if read_config(target) == panel:
                        target.unlink()
            except (OSError, RemnawaveAPIError):
                pass

        if isinstance(setup_error, RemnawaveAPIError):
            raise
        if isinstance(setup_error, Exception):
            raise RemnawaveAPIError(
                f"Could not validate or store the newly created API token: {setup_error}"
            ) from None
        raise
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
                print(
                    "WARNING: the new Route Inspector token is active, but the previous token "
                    f"could not be revoked: {cleanup_error}",
                    file=sys.stderr,
                )
    if local:
        print("Using local Remnawave Backend; trusted reverse-proxy headers enabled.")
    else:
        print("Using HTTPS reverse-proxy URL; forwarded headers are provided by the proxy.")
    if len(consumers) == 1:
        consumer = consumers[0]
        if consumer == "route-inspector":
            print(
                "Remnawave API connected; "
                f"{len(result['nodes'])} Nodes and "
                f"{len(result['configProfiles'])} Config Profiles found."
            )
        elif consumer == "subscription-settings":
            print("Remnawave API connected; Subscription Settings read/update permissions validated.")
        else:
            result_key = "configProfiles" if consumer == "config-profiles" else "templates"
            print(f"Remnawave API connected; {len(result[result_key])} {result_key} found.")
    else:
        counts = ", ".join(
            f"{consumer}: {len(result[consumer].get('configProfiles' if consumer == 'config-profiles' else 'templates', []))}"
            for consumer in consumers
        )
        print(f"Remnawave API connected; {counts}.")
    print(f"Credentials stored in {target} with directory/file permissions 0700/0600.")
    return panel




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
    """Provision three least-privilege Extended+ tokens after one admin login."""
    targets = {
        "config-profiles": (Path(config_state_file), TOKEN_NAME),
        "subscription-templates": (Path(whitelist_state_file), CLIENT_WHITELIST_TOKEN_NAME),
        "client-host-inspector": (
            Path(host_inspector_state_file), CLIENT_HOST_INSPECTOR_TOKEN_NAME
        ),
    }
    existing_configs: dict[str, dict] = {}
    for consumer, (target, _token_name) in targets.items():
        current = read_config(target)
        if current and current.get("tokenSource") != "server-deployment":
            raise RemnawaveAPIError(f"Refusing to overwrite unmanaged credentials in {target}")
        if current.get("tokenSource") == "server-deployment":
            existing_configs[consumer] = current

    default_url = next(
        (item.get("url") for item in existing_configs.values() if item.get("url")),
        DEFAULT_API_URL,
    )
    if url is None:
        entered = input_fn(f"Remnawave API URL [{default_url}]: ").strip()
        url = entered or default_url
    normalized_url, local = normalize_api_url(url)

    results: dict[str, dict] = {}
    missing: list[str] = []
    for consumer, (target, _token_name) in targets.items():
        current = existing_configs.get(consumer)
        if not current or current.get("url") != normalized_url or not current.get("token"):
            missing.append(consumer)
            continue
        try:
            _assert_token_consumers(current, (consumer,))
            validate_panel_token(current, consumers=(consumer,), http_json_fn=http_json_fn)
        except RemnawaveAuthError:
            print(f"Saved {consumer} token was rejected; requesting a replacement.")
            missing.append(consumer)
        except RemnawaveAPIError as exc:
            if "not authorized" in str(exc) or "scopes" in str(exc):
                missing.append(consumer)
            else:
                raise
        else:
            results[consumer] = current
    if not missing:
        print("All three Extended+ API tokens are already configured and validated.")
        return results

    print("\nOne administrator sign-in will provision the missing least-privilege tokens.")
    username = input_fn("Panel administrator login: ").strip()
    password = password_fn("Panel administrator password (hidden): ")
    if not username or not password:
        raise RemnawaveAPIError("Administrator login and password are required")
    auth = unwrap_response(http_json_fn(
        normalized_url + "/api/auth/login", "POST", api_headers(normalized_url),
        {"username": username, "password": password},
    ))
    admin_access_token = auth.get("accessToken") if isinstance(auth, dict) else None
    if not admin_access_token or jwt_role(admin_access_token) != "ADMIN":
        raise RemnawaveAPIError("Remnawave login did not return an administrator access token")
    scope_catalog = http_json_fn(
        normalized_url + "/api/tokens/scopes", "GET",
        admin_api_headers(normalized_url, admin_access_token),
    )

    created: list[tuple[str, Path, dict]] = []
    persisted: list[tuple[Path, dict | None]] = []
    try:
        for consumer in missing:
            target, token_name = targets[consumer]
            scopes = resolve_token_scopes(scope_catalog, consumers=(consumer,))
            print(f"Creating {consumer} token with scopes: " + ", ".join(scopes))
            minted = unwrap_response(http_json_fn(
                normalized_url + "/api/tokens", "POST",
                admin_api_headers(normalized_url, admin_access_token),
                {
                    "name": token_name, "expiresInDays": TOKEN_EXPIRES_DAYS,
                    "scopes": scopes,
                },
            ))
            token_uuid = minted.get("uuid") if isinstance(minted, dict) else None
            token = minted.get("token") if isinstance(minted, dict) else None
            if not isinstance(token_uuid, str) or not token_uuid:
                raise RemnawaveAPIError(f"Panel did not return a token UUID for {consumer}")
            if not isinstance(token, str) or not token:
                try:
                    revoke_api_token(normalized_url, token_uuid, admin_access_token, http_json_fn=http_json_fn)
                except Exception as cleanup_error:
                    print(f"WARNING: incomplete {consumer} token may still be active: {cleanup_error}", file=sys.stderr)
                raise RemnawaveAPIError(f"Panel did not return a token secret for {consumer}")
            panel = {
                "url": normalized_url, "token": token,
                "tokenSource": "server-deployment", "tokenUuid": token_uuid,
                "scopes": scopes, "consumers": [consumer],
            }
            created.append((consumer, target, panel))
            validate_panel_token(panel, consumers=(consumer,), http_json_fn=http_json_fn)

        # All new tokens are validated before any credential file changes.
        for consumer, target, panel in created:
            previous = existing_configs.get(consumer)
            persisted.append((target, previous))
            save_config(panel, target)
            results[consumer] = panel
            print(f"{consumer} token validated and stored in {target} (permissions 0700/0600).")
    except BaseException as setup_error:
        # Restore any old local state that had already been replaced.
        for target, previous in reversed(persisted):
            try:
                if previous is None:
                    if target.is_file() and not target.is_symlink():
                        target.unlink()
                else:
                    save_config(previous, target)
            except Exception as restore_error:
                print(f"WARNING: could not restore previous token file {target}: {restore_error}", file=sys.stderr)
        for consumer, _target, panel in reversed(created):
            try:
                revoke_api_token(normalized_url, panel['tokenUuid'], admin_access_token, http_json_fn=http_json_fn)
            except Exception as cleanup_error:
                print(f"WARNING: {consumer} token may still be active; revocation failed: {cleanup_error}", file=sys.stderr)
        if isinstance(setup_error, RemnawaveAPIError):
            raise
        if isinstance(setup_error, Exception):
            raise RemnawaveAPIError(f"Could not complete Extended+ API setup: {setup_error}") from None
        raise
    print("Extended+ API setup completed; administrator credentials were not stored.")
    return results

def list_config_profiles(
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    http_json_fn: Callable = http_json,
) -> list[dict]:
    """Return a validated Config Profile list for numbered operator selection."""
    panel = get_managed_config(state_file, consumers=('config-profiles',), http_json_fn=http_json_fn)
    if not panel:
        raise RemnawaveAPIError("Config Profile API token is not configured; run Extended+ API setup first")
    result = api_call(panel, "GET", PROFILE_LIST_PATH, http_json_fn=http_json_fn)
    profiles = result.get('configProfiles') if isinstance(result, dict) else None
    if not isinstance(profiles, list):
        raise RemnawaveAPIError("Panel API response is incompatible; expected Config Profile list")
    normalized = []
    for item in profiles:
        if not isinstance(item, dict):
            continue
        name, uuid = item.get('name'), item.get('uuid')
        if isinstance(name, str) and name.strip() and isinstance(uuid, str) and uuid.strip():
            normalized.append({'name': name.strip(), 'uuid': uuid.strip()})
    return normalized


def get_config_profile(
    profile_uuid: str,
    state_file: Path | str = DEFAULT_STATE_FILE,
    *,
    http_json_fn: Callable = http_json,
) -> dict:
    """Read one Config Profile by UUID; this helper never sends a write request."""
    if not isinstance(profile_uuid, str) or not re.fullmatch(
        r"[0-9a-fA-F-]{16,64}", profile_uuid
    ):
        raise RemnawaveAPIError("Invalid Config Profile UUID")
    panel = get_managed_config(
        state_file, consumers=("config-profiles",), http_json_fn=http_json_fn
    )
    if not panel:
        raise RemnawaveAPIError(
            "Config Profile API token is not configured; run Extended+ API setup first"
        )
    path = "/api/config-profiles/" + urllib.parse.quote(profile_uuid, safe="")
    result = api_call(panel, "GET", path, http_json_fn=http_json_fn)
    if not isinstance(result, dict):
        raise RemnawaveAPIError("Panel API response is incompatible; expected Config Profile object")
    if result.get("uuid") != profile_uuid:
        raise RemnawaveAPIError("Panel returned a different Config Profile UUID")
    config = result.get("config")
    if not isinstance(result.get("name"), str) or not isinstance(config, dict):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected profile name and config object"
        )
    # ConfigProfileDto exposes two different arrays: top-level `inbounds`
    # contains normalized inbound metadata, while `config.inbounds` contains
    # the raw Xray config consumed by the readiness inspector.
    if not isinstance(result.get("inbounds"), list):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected top-level inbounds metadata list"
        )
    if not isinstance(config.get("inbounds"), list):
        raise RemnawaveAPIError(
            "Panel API response is incompatible; expected config.inbounds list"
        )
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
    # Keep the inspector import local so existing API consumers do not need
    # to import a second module unless this read-only feature is requested.
    import importlib.util
    inspector_path = Path(__file__).with_name("remnawave_config_inspector.py")
    spec = importlib.util.spec_from_file_location("remnawave_config_inspector", inspector_path)
    if spec is None or spec.loader is None:
        raise RemnawaveAPIError("Config Profile inspector module is unavailable")
    inspector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inspector)
    return inspector.inspect_profile(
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
        print("No Config Profiles were returned by Remnawave.")
        return 10
    print("CONFIG PROFILES")
    for index, profile in enumerate(profiles, start=1):
        print(f"  {index}. {profile['name']}")
    try:
        selected = input_fn("Select Config Profile number [0 to cancel]: ").strip()
    except (EOFError, UnicodeDecodeError):
        print("Config Profile inspection cancelled: terminal input unavailable.")
        return 10
    if selected == "0":
        print("Config Profile inspection cancelled.")
        return 10
    if not selected.isdigit() or not 1 <= int(selected) <= len(profiles):
        raise RemnawaveAPIError("Invalid Config Profile selection")
    profile = profiles[int(selected) - 1]
    report = inspect_config_profile(
        profile["uuid"], state_file,
        loopback_host=loopback_host, loopback_port=loopback_port,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 2


def print_config_profiles(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    profiles = list_config_profiles(state_file)
    if not profiles:
        print("No Config Profiles were returned by Remnawave.")
        return 10
    print("CONFIG PROFILES")
    for index, profile in enumerate(profiles, start=1):
        print(f"  {index}. {profile['name']}")
    return 0

def report_status(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    config = read_config(state_file)
    if config.get("tokenSource") != "server-deployment" or not config.get("token"):
        print("Remnawave API: not configured.")
        return 10
    print(f"Remnawave API: configured ({config.get('url', 'URL unavailable')}).")
    print("Token value is intentionally not displayed.")
    return 0


def initial_setup(state_file: Path | str = DEFAULT_STATE_FILE) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Remnawave API setup skipped: an interactive terminal is required.")
        return 10
    try:
        answer = input("Configure the shared Remnawave API token now? [y/N]: ").strip().lower()
    except (UnicodeDecodeError, EOFError):
        print(
            "Remnawave API setup skipped: terminal input could not be decoded. "
            "Retry later from Manage server using an English keyboard and y/n."
        )
        return 10
    if answer not in ("y", "yes", "д", "да"):
        print("Remnawave API setup skipped; it can be configured later from Manage server.")
        return 10
    configure_api(state_file=state_file)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("initial", "configure", "status", "configure-client-whitelist", "status-client-whitelist", "configure-route-inspector", "status-route-inspector", "configure-subscription-settings", "status-subscription-settings", "configure-extended-plus", "list-config-profiles", "inspect-config-profile"),
        help="configure/status shared Config Profile, Client Whitelist and Host Inspector tokens",
    )
    parser.add_argument("--state-file", default=None)
    parser.add_argument("--whitelist-state-file", default=None)
    parser.add_argument("--loopback-host", default=os.environ.get("XRAY_LOOPBACK_HOST", "127.0.0.1"))
    parser.add_argument("--loopback-port", type=int, default=int(os.environ.get("XRAY_LOOPBACK_PORT", "1443")))
    args = parser.parse_args(argv)
    try:
        whitelist_consumer = args.action.endswith("client-whitelist")
        route_inspector_consumer = args.action.endswith("route-inspector")
        subscription_settings_consumer = args.action.endswith("subscription-settings")
        consumers = (
            ("route-inspector",) if route_inspector_consumer
            else (("subscription-settings",) if subscription_settings_consumer
                  else (("subscription-templates",) if whitelist_consumer else ("config-profiles",)))
        )
        default_state = (
            DEFAULT_ROUTE_INSPECTOR_STATE_FILE if route_inspector_consumer
            else (DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE if subscription_settings_consumer
                  else (DEFAULT_CLIENT_WHITELIST_STATE_FILE if whitelist_consumer else DEFAULT_STATE_FILE))
        )
        state_file = args.state_file or str(default_state)
        if args.action in ("status", "status-client-whitelist", "status-route-inspector", "status-subscription-settings"):
            return report_status(state_file)
        if args.action == "initial":
            return initial_setup(state_file)
        if args.action == "list-config-profiles":
            return print_config_profiles(state_file)
        if args.action == "inspect-config-profile":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise RemnawaveAPIError("Interactive Config Profile selection requires a TTY")
            return print_config_profile_inspection(
                state_file, loopback_host=args.loopback_host,
                loopback_port=args.loopback_port,
            )
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise RemnawaveAPIError("Interactive Remnawave API configuration requires a TTY")
        if args.action == "configure-extended-plus":
            configure_extended_plus_tokens(
                config_state_file=state_file,
                whitelist_state_file=args.whitelist_state_file or str(DEFAULT_CLIENT_WHITELIST_STATE_FILE),
            )
            return 0
        configure_api(
            state_file=state_file,
            consumers=consumers,
            token_name=(
                ROUTE_INSPECTOR_TOKEN_NAME
                if route_inspector_consumer
                else (SUBSCRIPTION_SETTINGS_TOKEN_NAME if subscription_settings_consumer
                      else (CLIENT_WHITELIST_TOKEN_NAME if whitelist_consumer else TOKEN_NAME))
            ),
        )
        return 0
    except RemnawaveAPIError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
