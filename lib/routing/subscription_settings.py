#!/usr/bin/env python3
"""Manage Remnawave Subscription Response Rules and delivery settings.

This module ports the eGamesAPI subscription-rules workflow to a separate,
least-privilege Panel API token. It only changes /api/subscription-settings.
Subscription Template objects are inspected separately and are never created
or modified by this module.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import stat
import sys
import tempfile
import uuid as uuidlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402

DEFAULT_STATE_FILE = remnawave_api.DEFAULT_SUBSCRIPTION_SETTINGS_STATE_FILE
DEFAULT_BACKUP_DIR = remnawave_api.DEFAULT_STATE_DIR / "routing" / "subscription-settings" / "backups"
SETTINGS_PATH = "/api/subscription-settings"
BACKUP_KIND = "server-deployment-subscription-settings"
BACKUP_SCHEMA = 1
KEEP_BACKUPS = 10

WEBVIEW_TOKENS = (
    "YaSearchBrowser YaSearchApp HuaweiBrowser SamsungBrowser MiuiBrowser "
    "MiBrowser UCBrowser QQBrowser Quark HeyTapBrowser VivoBrowser"
)
BROWSER_ENGINE_TOKENS = (
    "Mozilla AppleWebKit Gecko Chrome Chromium CriOS Safari Firefox FxiOS "
    "Edg OPR Opera YaBrowser Vivaldi DuckDuckGo Whale Puffin"
)
ALLOWED_BACKUP_FIELDS = {
    "responseRules",
    "hwidSettings",
    "serveJsonAtBaseSubscription",
}
# XRAY_BASE64 is a generic text/base64 response and does not use a JSON
# Subscription Template object. Only the format-specific response types below
# can reach one of the five Panel Subscription Templates.
RESPONSE_FORMATS = {
    "XRAY_JSON": "xray",
    "MIHOMO": "mihomo",
    "STASH": "stash",
    "CLASH": "clash",
    "SINGBOX": "singbox",
}


class SubscriptionSettingsError(RuntimeError):
    """Subscription Settings discovery, preview or apply failed."""


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_json_bytes(value)).hexdigest()


def _reject_symlink_components(path: Path) -> None:
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                raise SubscriptionSettingsError(
                    f"symlink in protected path is not allowed: {component}"
                )
        except OSError as exc:
            raise SubscriptionSettingsError(
                f"cannot inspect protected path {component}: {exc}"
            ) from exc


def _ensure_private_dir(path: Path) -> None:
    _reject_symlink_components(path)
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)
        info = path.stat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
            raise SubscriptionSettingsError(
                f"backup directory must be a real directory with mode 0700: {path}"
            )
    except OSError as exc:
        raise SubscriptionSettingsError(
            f"cannot prepare private backup directory {path}: {exc}"
        ) from exc


def _atomic_private_json(path: Path, value: Any) -> None:
    _reject_symlink_components(path)
    _ensure_private_dir(path.parent)
    if path.exists() and (path.is_symlink() or not path.is_file()):
        raise SubscriptionSettingsError(f"backup target is not a regular file: {path}")
    fd = -1
    temporary = ""
    try:
        fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=True) as stream:
            fd = -1
            stream.write(_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError as exc:
        raise SubscriptionSettingsError(
            f"cannot write private backup {path}: {exc}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_private_json(path: Path) -> dict[str, Any]:
    _reject_symlink_components(path)
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise SubscriptionSettingsError(f"backup is not a regular file: {path}")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise SubscriptionSettingsError(f"backup must have mode 0600: {path}")
        if stat.S_IMODE(path.parent.stat().st_mode) != 0o700:
            raise SubscriptionSettingsError(f"backup directory must have mode 0700: {path.parent}")
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except SubscriptionSettingsError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise SubscriptionSettingsError(f"cannot read backup {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise SubscriptionSettingsError(f"backup must contain a JSON object: {path}")
    return value


def _api_call(
    panel: dict[str, Any],
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    api_call_fn: Callable | None = None,
) -> Any:
    if api_call_fn is not None:
        if body is None:
            return api_call_fn(panel, method, path)
        return api_call_fn(panel, method, path, body)
    if body is None:
        return remnawave_api.api_call(panel, method, path)
    return remnawave_api.api_call(panel, method, path, body)


def load_panel(
    state_file: str | Path = DEFAULT_STATE_FILE,
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    panel = remnawave_api.get_managed_config(
        state_file,
        consumers=("subscription-settings",),
        api_call_fn=api_call_fn,
    )
    if not isinstance(panel, dict) or not panel.get("token"):
        raise SubscriptionSettingsError(
            "dedicated Subscription Settings API token is not configured; "
            "choose 'Configure API token' in the Client Subscriptions menu"
        )
    return panel


def get_settings(
    panel: dict[str, Any],
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    result = _api_call(panel, "GET", SETTINGS_PATH, api_call_fn=api_call_fn)
    if not isinstance(result, dict):
        raise SubscriptionSettingsError(
            "Panel Subscription Settings response is incompatible; expected an object"
        )
    raw_uuid = result.get("uuid")
    if not isinstance(raw_uuid, str):
        raise SubscriptionSettingsError(
            "Panel Subscription Settings response has no UUID"
        )
    try:
        normalized_uuid = str(uuidlib.UUID(raw_uuid))
    except (ValueError, TypeError, AttributeError) as exc:
        raise SubscriptionSettingsError(
            "Panel Subscription Settings returned an invalid UUID"
        ) from exc
    if normalized_uuid != raw_uuid.lower():
        raise SubscriptionSettingsError(
            "Panel Subscription Settings UUID is not canonical"
        )
    response_rules = result.get("responseRules")
    if response_rules is not None:
        if not isinstance(response_rules, dict):
            raise SubscriptionSettingsError(
                "Panel responseRules is neither an object nor null"
            )
        if "rules" in response_rules and not isinstance(response_rules["rules"], list):
            raise SubscriptionSettingsError("Panel responseRules.rules is not an array")
    hwid = result.get("hwidSettings")
    if hwid is not None and not isinstance(hwid, dict):
        raise SubscriptionSettingsError("Panel hwidSettings is neither an object nor null")
    return result


def _language(language: str | None = None) -> str:
    value = language or os.environ.get("SD_LANGUAGE", "ru")
    return "en" if value.lower().startswith("en") else "ru"


def _localized(language: str, ru: str, en: str) -> str:
    return en if language == "en" else ru


def _supports_color() -> bool:
    return (
        bool(getattr(sys.stdout, "isatty", lambda: False)())
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM", "") != "dumb"
    )


def _menu_color(value: str, style: str) -> str:
    if not _supports_color():
        return value
    return f"\033[{style}m{value}\033[0m"


def _read_line(prompt: str) -> str:
    """Read terminal text with replacement for malformed bytes instead of crashing."""
    binary_stdin = getattr(sys.stdin, "buffer", None)
    if binary_stdin is None:
        return input(prompt).strip()
    sys.stdout.write(prompt)
    sys.stdout.flush()
    raw = binary_stdin.readline()
    if raw == b"":
        raise EOFError
    if not isinstance(raw, bytes):
        raw = str(raw).encode(getattr(sys.stdin, "encoding", None) or "utf-8", errors="replace")
    return raw.decode(getattr(sys.stdin, "encoding", None) or "utf-8", errors="replace").strip()


def _read_confirmation(prompt: str, expected: str = "APPLY") -> bool:
    """Accept only the exact ASCII token; malformed/non-ASCII terminal bytes cancel safely."""
    expected_bytes = expected.encode("ascii")
    binary_stdin = getattr(sys.stdin, "buffer", None)
    if binary_stdin is None:
        return input(prompt).strip() == expected
    sys.stdout.write(prompt)
    sys.stdout.flush()
    raw = binary_stdin.readline()
    return isinstance(raw, bytes) and raw.strip() == expected_bytes


def _menu_option(number: str, label: str) -> None:
    print(f"  {_menu_color(number + '.', '1;36')} {label}")


def _rule(
    name: str,
    description: str,
    response_type: str,
    conditions: list[dict[str, Any]],
    *,
    operator: str = "AND",
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "enabled": True,
        "operator": operator,
        "conditions": conditions,
        "responseType": response_type,
    }


def _condition(
    header: str,
    operator: str,
    value: str,
    *,
    case_sensitive: bool = False,
) -> dict[str, Any]:
    return {
        "headerName": header,
        "operator": operator,
        "value": value,
        "caseSensitive": case_sensitive,
    }


def build_preset(
    current_settings: dict[str, Any],
    mode: str,
    *,
    language: str | None = None,
) -> dict[str, Any]:
    """Build an eGamesAPI-compatible Response Rules preset without touching other settings."""
    lang = _language(language)
    if mode not in {"standard", "strict", "strict_v2rayn_base64", "allow_all"}:
        raise SubscriptionSettingsError(f"unsupported client preset: {mode}")

    previous = current_settings.get("responseRules")
    if previous is None:
        previous = {"version": "1", "rules": [], "settings": {}}
    if not isinstance(previous, dict):
        raise SubscriptionSettingsError("current responseRules is not an object")
    current_rules = previous.get("rules", [])
    if not isinstance(current_rules, list):
        raise SubscriptionSettingsError("current responseRules.rules is not an array")

    previous_settings = previous.get("settings") or {}
    if not isinstance(previous_settings, dict):
        raise SubscriptionSettingsError("current responseRules.settings is not an object")
    path_setting = previous_settings.get("disableSubscriptionAccessByPath")
    if not isinstance(path_setting, bool):
        path_setting = False

    rules: list[dict[str, Any]] = []

    if mode in {"strict", "strict_v2rayn_base64"}:
        rules.extend([
            _rule(
                _localized(lang, "Happ, INCY и RenoarX с HWID", "Happ, INCY and RenoarX with HWID"),
                _localized(lang, "Полный Xray JSON для клиентов с идентификатором устройства", "Full Xray JSON for clients with a device identifier"),
                "XRAY_JSON",
                [
                    _condition("user-agent", "REGEX", "^(Happ|INCY|RenoarX)/"),
                    _condition("x-hwid", "REGEX", "^[a-zA-Z0-9=-]{10,64}$", case_sensitive=True),
                ],
            ),
            _rule(
                _localized(lang, "Клиенты Clash с HWID", "Clash clients with HWID"),
                _localized(lang, "Конфигурация Mihomo для поддерживаемых Clash-клиентов", "Mihomo configuration for supported Clash clients"),
                "MIHOMO",
                [
                    _condition("user-agent", "REGEX", "^(FlClash ?X|koala-clash|prizrak-box|rabbit(hole)?|clash-?mi|Flowvy|ClodClash)/"),
                    _condition("x-hwid", "REGEX", "^[a-zA-Z0-9=-]{10,64}$", case_sensitive=True),
                ],
            ),
            _rule(
                _localized(lang, "Sing-box-клиенты с HWID", "Sing-box clients with HWID"),
                _localized(lang, "Формат Sing-box для поддерживаемых клиентов", "Sing-box format for supported clients"),
                "SINGBOX",
                [
                    _condition("user-agent", "REGEX", "^(karing|inhive|throne|deskbox)/"),
                    _condition("x-hwid", "REGEX", "^[a-zA-Z0-9=-]{10,64}$", case_sensitive=True),
                ],
            ),
        ])

        if mode == "strict_v2rayn_base64":
            v2rayn_rule = _rule(
                _localized(lang, "v2rayN — принудительно Base64", "v2rayN — force Base64"),
                _localized(lang, "Отдельное правило игнорирует глобальную настройку JSON на базовом URL", "This explicit rule overrides the global JSON-at-base setting"),
                "XRAY_BASE64",
                [_condition("user-agent", "REGEX", "^v2rayN/")],
            )
            v2rayn_rule["responseModifications"] = {
                "ignoreServeJsonAtBaseSubscription": True,
                "disableHwidCheck": True,
            }
            rules.append(v2rayn_rule)
            known_apps_pattern = "^(v2rayNG|v2raytun|V2Box|Streisand|Shadowrocket|sing-box|Karing|FlClash|Flowvy|prizrak-box|koala-clash|rabbit|clash-?mi|inhive|renoarx|throne|deskbox|sfa|sfi|sfm|sft|ktor-client|ClodClash)"
        else:
            known_apps_pattern = "^(v2rayN|v2rayNG|v2raytun|V2Box|Streisand|Shadowrocket|sing-box|Karing|FlClash|Flowvy|prizrak-box|koala-clash|rabbit|clash-?mi|inhive|renoarx|throne|deskbox|sfa|sfi|sfm|sft|ktor-client|ClodClash)"

        rules.append(_rule(
            _localized(lang, "Известные приложения — Base64", "Known applications — Base64"),
            _localized(lang, "Совместимый Base64-список для остальных известных клиентов", "Compatible Base64 list for other known clients"),
            "XRAY_BASE64",
            [_condition("user-agent", "REGEX", known_apps_pattern)],
        ))

    if mode != "allow_all":
        rules.extend([
            _rule(
                _localized(lang, "Открытие ссылки в браузере", "Subscription link opened in a browser"),
                _localized(lang, "HTML для запросов с Accept: text/html", "HTML for requests with Accept: text/html"),
                "BROWSER",
                [_condition("accept", "CONTAINS", "text/html")],
            ),
            _rule(
                _localized(lang, "Встроенные браузеры", "In-app browsers"),
                _localized(lang, "HTML для мобильных встроенных браузеров", "HTML for common mobile in-app browsers"),
                "BROWSER",
                [_condition("user-agent", "CONTAINS", token) for token in WEBVIEW_TOKENS.split()],
                operator="OR",
            ),
            _rule(
                _localized(lang, "Обычные браузеры", "Regular browsers"),
                _localized(lang, "HTML для браузеров и движков WebKit/Chromium/Gecko", "HTML for WebKit/Chromium/Gecko browsers"),
                "BROWSER",
                [_condition("user-agent", "CONTAINS", token) for token in BROWSER_ENGINE_TOKENS.split()],
                operator="OR",
            ),
        ])

    if mode in {"strict", "strict_v2rayn_base64"}:
        fallback_type = "STATUS_CODE_404"
        fallback_name = _localized(lang, "Все остальные запросы — 404", "All other requests — 404")
        fallback_description = _localized(lang, "Отклоняет неподдерживаемые приложения и неизвестные запросы", "Rejects unsupported clients and unknown requests")
    else:
        fallback_type = "XRAY_BASE64"
        fallback_name = _localized(lang, "Все остальные клиенты — Base64", "All other clients — Base64")
        fallback_description = _localized(lang, "Совместимый конфиг для остальных приложений", "Compatible config for other applications")

    rules.append(_rule(fallback_name, fallback_description, fallback_type, []))

    new_response_rules = copy.deepcopy(previous)
    new_response_rules["version"] = str(previous.get("version") or "1")
    new_settings = copy.deepcopy(previous_settings)
    new_settings["disableSubscriptionAccessByPath"] = path_setting
    new_response_rules["settings"] = new_settings
    new_response_rules["rules"] = rules
    return new_response_rules


def delivery_map(settings: dict[str, Any]) -> dict[str, Any]:
    """Describe which Subscription Template formats enabled Response Rules can reach."""
    response_rules = settings.get("responseRules")
    rules = response_rules.get("rules", []) if isinstance(response_rules, dict) else []
    if not isinstance(rules, list):
        rules = []
    enabled = [item for item in rules if isinstance(item, dict) and item.get("enabled") is True]
    formats: set[str] = set()
    browser_rules = 0
    base64_rules = 0
    non_template_rules: list[dict[str, str]] = []
    unsupported: list[dict[str, str]] = []
    overrides: list[dict[str, str]] = []
    template_resolution_modifiers: list[dict[str, str]] = []
    known_non_template_responses = {
        "BLOCK", "STATUS_CODE_404", "STATUS_CODE_451", "SOCKET_DROP",
    }
    for item in enabled:
        response_type = item.get("responseType")
        if response_type == "BROWSER":
            browser_rules += 1
        elif response_type == "XRAY_BASE64":
            base64_rules += 1
        elif isinstance(response_type, str) and response_type in RESPONSE_FORMATS:
            formats.add(RESPONSE_FORMATS[response_type])
        elif isinstance(response_type, str) and response_type in known_non_template_responses:
            non_template_rules.append({
                "rule": str(item.get("name") or "unnamed"),
                "response_type": response_type,
            })
        elif isinstance(response_type, str):
            unsupported.append({
                "rule": str(item.get("name") or "unnamed"),
                "response_type": response_type,
            })
        modifications = item.get("responseModifications")
        if isinstance(modifications, dict):
            template_override = modifications.get("subscriptionTemplate")
            if isinstance(template_override, str) and template_override:
                overrides.append({
                    "rule": str(item.get("name") or "unnamed"),
                    "subscription_template": template_override,
                })
            for modifier in (
                "ignoreHostXrayJsonTemplate",
                "ignoreServeJsonAtBaseSubscription",
            ):
                if modifications.get(modifier) is True:
                    template_resolution_modifiers.append({
                        "rule": str(item.get("name") or "unnamed"),
                        "modifier": modifier,
                    })
    if not response_rules or not enabled:
        status = "NO_ACTIVE_RESPONSE_RULES"
    else:
        status = "ACTIVE"
    return {
        "mode": "READ_ONLY_SUBSCRIPTION_TEMPLATE_DELIVERY_MAP",
        "status": status,
        "enabled_rule_count": len(enabled),
        "browser_rule_count": browser_rules,
        "generic_xray_base64_rule_count": base64_rules,
        "non_template_response_count": len(non_template_rules),
        "non_template_responses": non_template_rules,
        "template_formats_reachable": sorted(formats),
        "template_formats_not_selected": sorted(set(RESPONSE_FORMATS.values()) - formats),
        "unsupported_response_types": unsupported,
        "subscription_template_overrides": overrides,
        "template_resolution_modifiers": template_resolution_modifiers,
        "note": (
            "This is a response-type map, not proof of which Host-level Xray template or "
            "per-user External Squad override the Panel will finally resolve."
        ),
    }


def status_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    response_rules = settings.get("responseRules")
    rules = response_rules.get("rules", []) if isinstance(response_rules, dict) else []
    if not isinstance(rules, list):
        rules = []
    enabled = [item for item in rules if isinstance(item, dict) and item.get("enabled") is True]
    hwid = settings.get("hwidSettings")
    if not isinstance(hwid, dict):
        hwid = {}
    response_settings = response_rules.get("settings", {}) if isinstance(response_rules, dict) else {}
    if not isinstance(response_settings, dict):
        response_settings = {}
    return {
        "response_rule_count": len(rules),
        "enabled_response_rule_count": len(enabled),
        "hwid_enabled": hwid.get("enabled") is True,
        "hwid_fallback_device_limit": hwid.get("fallbackDeviceLimit", 3),
        "serve_json_at_base_subscription": settings.get("serveJsonAtBaseSubscription") is True,
        "disable_subscription_access_by_path": response_settings.get("disableSubscriptionAccessByPath") is True,
        "delivery_map": delivery_map(settings),
        "rules": [
            {
                "name": item.get("name"),
                "enabled": item.get("enabled") is True,
                "response_type": item.get("responseType"),
                "conditions": copy.deepcopy(item.get("conditions", [])),
            }
            for item in rules if isinstance(item, dict)
        ],
    }


def _backup_file_name(backup_dir: Path) -> Path:
    _ensure_private_dir(backup_dir)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = backup_dir / f"subscription-settings-{timestamp}.json"
    suffix = 1
    while candidate.exists():
        candidate = backup_dir / f"subscription-settings-{timestamp}-{suffix}.json"
        suffix += 1
    return candidate


def write_backup(
    settings: dict[str, Any],
    *,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
) -> Path:
    backup_dir = Path(backup_dir)
    snapshot = {
        key: copy.deepcopy(settings[key])
        for key in ALLOWED_BACKUP_FIELDS
        if key in settings
    }
    document = {
        "schema_version": BACKUP_SCHEMA,
        "kind": BACKUP_KIND,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "settings_uuid": settings["uuid"],
        "settings": snapshot,
        "sha256": _sha256(snapshot),
    }
    target = _backup_file_name(backup_dir)
    _atomic_private_json(target, document)
    backups = sorted(
        (item for item in backup_dir.glob("subscription-settings-*.json") if item.is_file() and not item.is_symlink()),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for old in backups[KEEP_BACKUPS:]:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def list_backups(
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
) -> list[dict[str, Any]]:
    directory = Path(backup_dir)
    if not directory.exists():
        return []
    _reject_symlink_components(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise SubscriptionSettingsError(f"backup path is not a directory: {directory}")
    entries: list[dict[str, Any]] = []
    for path in sorted(
        directory.glob("subscription-settings-*.json"),
        key=lambda item: item.stat().st_mtime if item.exists() else 0,
        reverse=True,
    ):
        if path.is_symlink() or not path.is_file():
            continue
        document = _read_private_json(path)
        if document.get("schema_version") != BACKUP_SCHEMA or document.get("kind") != BACKUP_KIND:
            raise SubscriptionSettingsError(f"unsupported or invalid response-rules backup: {path.name}")
        snapshot = document.get("settings")
        if not isinstance(snapshot, dict) or document.get("sha256") != _sha256(snapshot):
            raise SubscriptionSettingsError(f"response-rules backup checksum mismatch: {path.name}")
        response_rules = snapshot.get("responseRules")
        rules = response_rules.get("rules", []) if isinstance(response_rules, dict) else []
        hwid = snapshot.get("hwidSettings")
        response_settings = response_rules.get("settings", {}) if isinstance(response_rules, dict) else {}
        entries.append({
            "path": str(path),
            "name": path.name,
            "created_at": document.get("created_at"),
            "rule_count": len(rules) if isinstance(rules, list) else 0,
            "hwid_enabled": hwid.get("enabled") is True if isinstance(hwid, dict) else None,
            "json_at_base": snapshot.get("serveJsonAtBaseSubscription") is True,
            "extra_paths_blocked": response_settings.get("disableSubscriptionAccessByPath") is True
            if isinstance(response_settings, dict) else None,
        })
    return entries


def _backup_document(path: str | Path, *, backup_dir: str | Path = DEFAULT_BACKUP_DIR) -> dict[str, Any]:
    target = Path(path)
    directory = Path(backup_dir)
    _reject_symlink_components(target)
    try:
        if target.parent.resolve() != directory.resolve():
            raise SubscriptionSettingsError("backup must be selected from the managed backup directory")
    except OSError as exc:
        raise SubscriptionSettingsError(f"cannot resolve backup path: {exc}") from exc
    document = _read_private_json(target)
    if document.get("schema_version") != BACKUP_SCHEMA or document.get("kind") != BACKUP_KIND:
        raise SubscriptionSettingsError("backup schema or kind is not supported")
    snapshot = document.get("settings")
    if not isinstance(snapshot, dict) or document.get("sha256") != _sha256(snapshot):
        raise SubscriptionSettingsError("backup checksum does not match")
    if set(snapshot) - ALLOWED_BACKUP_FIELDS:
        raise SubscriptionSettingsError("backup contains unexpected settings fields")
    return document


def _rollback_fields(
    panel: dict[str, Any],
    before: dict[str, Any],
    fields: tuple[str, ...],
    *,
    api_call_fn: Callable | None,
) -> list[str]:
    try:
        current = get_settings(panel, api_call_fn=api_call_fn)
    except Exception:
        current = None
    if current is not None and all(current.get(field) == before.get(field) for field in fields):
        return []
    body = {"uuid": before["uuid"]}
    body.update({field: copy.deepcopy(before.get(field)) for field in fields})
    try:
        _api_call(panel, "PATCH", SETTINGS_PATH, body, api_call_fn=api_call_fn)
        restored = get_settings(panel, api_call_fn=api_call_fn)
        mismatches = [field for field in fields if restored.get(field) != before.get(field)]
        if mismatches:
            return ["rollback read-back mismatch for: " + ", ".join(mismatches)]
        return []
    except Exception as exc:
        return [f"rollback failed: {exc}"]


def _apply_fields(
    panel: dict[str, Any],
    before: dict[str, Any],
    desired: dict[str, Any],
    *,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    fields = tuple(desired)
    if not fields or set(fields) - ALLOWED_BACKUP_FIELDS:
        raise SubscriptionSettingsError("attempted to update unsupported Subscription Settings fields")
    if all(before.get(key) == value for key, value in desired.items()):
        return {"applied": False, "reason": "already_current", "changed_fields": []}

    latest = get_settings(panel, api_call_fn=api_call_fn)
    if latest.get("uuid") != before.get("uuid") or any(
        latest.get(field) != before.get(field) for field in fields
    ):
        raise SubscriptionSettingsError(
            "Subscription Settings changed after preview; no stale overwrite was attempted"
        )

    backup = write_backup(before, backup_dir=backup_dir)
    body = {"uuid": before["uuid"]}
    body.update(copy.deepcopy(desired))
    attempted = False
    try:
        attempted = True
        _api_call(panel, "PATCH", SETTINGS_PATH, body, api_call_fn=api_call_fn)
        read_back = get_settings(panel, api_call_fn=api_call_fn)
        mismatches = [field for field in fields if read_back.get(field) != desired[field]]
        if mismatches:
            raise SubscriptionSettingsError(
                "Panel read-back did not match the requested fields: " + ", ".join(mismatches)
            )
    except BaseException as original:
        rollback_errors = _rollback_fields(
            panel, before, fields, api_call_fn=api_call_fn
        ) if attempted else []
        if rollback_errors:
            raise SubscriptionSettingsError(
                "Subscription Settings apply failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
                + f". Recovery backup: {backup}"
            ) from original
        raise SubscriptionSettingsError(
            "Subscription Settings apply failed; attempted fields were restored. "
            f"Recovery backup: {backup}. Cause: {original}"
        ) from original

    return {
        "applied": True,
        "changed_fields": list(fields),
        "backup": str(backup),
        "sha256": _sha256(desired),
    }


def preview_preset(
    panel: dict[str, Any],
    mode: str,
    *,
    language: str | None = None,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    before = get_settings(panel, api_call_fn=api_call_fn)
    rules = build_preset(before, mode, language=language)
    old_rules = before.get("responseRules")
    old_items = old_rules.get("rules", []) if isinstance(old_rules, dict) else []
    new_items = rules["rules"]
    return {
        "mode": "READ_ONLY_SUBSCRIPTION_RESPONSE_RULES_PREVIEW",
        "preset": mode,
        "old_rule_count": len(old_items) if isinstance(old_items, list) else 0,
        "new_rule_count": len(new_items),
        "changed": old_rules != rules,
        "preserved_disable_subscription_access_by_path": rules["settings"].get("disableSubscriptionAccessByPath") is True,
        "rules": [
            {
                "name": item["name"],
                "response_type": item["responseType"],
                "conditions": len(item["conditions"]),
            }
            for item in new_items
        ],
        "sha256": _sha256(rules),
    }


def apply_preset(
    panel: dict[str, Any],
    mode: str,
    *,
    confirmed: bool = False,
    language: str | None = None,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise SubscriptionSettingsError("preset apply requires explicit operator confirmation")
    before = get_settings(panel, api_call_fn=api_call_fn)
    new_rules = build_preset(before, mode, language=language)
    return _apply_fields(
        panel,
        before,
        {"responseRules": new_rules},
        backup_dir=backup_dir,
        api_call_fn=api_call_fn,
    )


def set_hwid_limit(
    panel: dict[str, Any],
    limit: int,
    *,
    confirmed: bool = False,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise SubscriptionSettingsError("HWID changes require explicit operator confirmation")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise SubscriptionSettingsError("HWID fallback device limit must be an integer from 1 to 20")
    before = get_settings(panel, api_call_fn=api_call_fn)
    current = before.get("hwidSettings")
    if not isinstance(current, dict):
        current = {}
    updated = copy.deepcopy(current)
    updated["enabled"] = True
    updated["fallbackDeviceLimit"] = limit
    updated.setdefault("maxDevicesAnnounce", None)
    return _apply_fields(
        panel, before, {"hwidSettings": updated},
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )


def disable_hwid(
    panel: dict[str, Any],
    *,
    confirmed: bool = False,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise SubscriptionSettingsError("HWID changes require explicit operator confirmation")
    before = get_settings(panel, api_call_fn=api_call_fn)
    current = before.get("hwidSettings")
    if not isinstance(current, dict):
        current = {}
    updated = copy.deepcopy(current)
    updated["enabled"] = False
    updated.setdefault("fallbackDeviceLimit", 3)
    updated.setdefault("maxDevicesAnnounce", None)
    return _apply_fields(
        panel, before, {"hwidSettings": updated},
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )


def toggle_json_at_base(
    panel: dict[str, Any],
    *,
    enabled: bool,
    confirmed: bool = False,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True or not isinstance(enabled, bool):
        raise SubscriptionSettingsError("JSON at base URL change requires explicit confirmation")
    before = get_settings(panel, api_call_fn=api_call_fn)
    return _apply_fields(
        panel, before, {"serveJsonAtBaseSubscription": enabled},
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )


def toggle_extra_paths(
    panel: dict[str, Any],
    *,
    enabled: bool,
    confirmed: bool = False,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True or not isinstance(enabled, bool):
        raise SubscriptionSettingsError("extra subscription path change requires explicit confirmation")
    before = get_settings(panel, api_call_fn=api_call_fn)
    current = before.get("responseRules")
    if not isinstance(current, dict) or not isinstance(current.get("rules"), list) or not current["rules"]:
        raise SubscriptionSettingsError(
            "apply a Response Rules preset before changing access to /json, /stash or /mihomo"
        )
    updated = copy.deepcopy(current)
    settings = updated.get("settings") or {}
    if not isinstance(settings, dict):
        raise SubscriptionSettingsError("current responseRules.settings is not an object")
    settings["disableSubscriptionAccessByPath"] = not enabled
    updated["settings"] = settings
    return _apply_fields(
        panel, before, {"responseRules": updated},
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )


def restore_backup(
    panel: dict[str, Any],
    backup_path: str | Path,
    *,
    confirmed: bool = False,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise SubscriptionSettingsError("backup restore requires explicit operator confirmation")
    document = _backup_document(backup_path, backup_dir=backup_dir)
    before = get_settings(panel, api_call_fn=api_call_fn)
    if document.get("settings_uuid") != before.get("uuid"):
        raise SubscriptionSettingsError(
            "backup belongs to a different Panel Subscription Settings UUID"
        )
    snapshot = document["settings"]
    restore_fields = tuple(key for key in ALLOWED_BACKUP_FIELDS if key in snapshot)
    if not restore_fields:
        raise SubscriptionSettingsError("backup contains no restorable settings")
    desired = {key: copy.deepcopy(snapshot[key]) for key in restore_fields}
    return _apply_fields(
        panel, before, desired,
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _require_tty() -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SubscriptionSettingsError(_localized(_language(), "Изменение Subscription Settings требует интерактивного терминала.", "Subscription Settings changes require an interactive TTY."))


def _print_status(settings: dict[str, Any]) -> None:
    state = status_snapshot(settings)
    lang = _language()
    print(_localized(lang, "СОСТОЯНИЕ ПОДПИСОК", "SUBSCRIPTION SETTINGS"))
    print(_localized(lang, f"Response Rules: {state['enabled_response_rule_count']} включено / всего {state['response_rule_count']}", f"Response Rules: {state['enabled_response_rule_count']} enabled / {state['response_rule_count']} total"))
    enabled = _localized(lang, "ВКЛ", "ON") if state["hwid_enabled"] else _localized(lang, "ВЫКЛ", "OFF")
    print(_localized(lang, f"HWID: {enabled} (лимит {state['hwid_fallback_device_limit']})", f"HWID: {enabled} (limit {state['hwid_fallback_device_limit']})"))
    json_state = _localized(lang, "ВКЛ", "ON") if state["serve_json_at_base_subscription"] else _localized(lang, "ВЫКЛ", "OFF")
    print(_localized(lang, f"JSON на базовом URL: {json_state}", f"JSON at base URL: {json_state}"))
    path_state = _localized(lang, "заблокированы", "blocked") if state["disable_subscription_access_by_path"] else _localized(lang, "разрешены", "allowed")
    print(_localized(lang, f"Дополнительные пути: {path_state}", f"Extra paths: {path_state}"))
    for item in state["rules"]:
        marker = "✓" if item["enabled"] else "✗"
        print(f"  {marker} {item['name']} -> {item['response_type']}")
        for condition in item["conditions"]:
            if isinstance(condition, dict):
                print(
                    "      "
                    + str(condition.get("headerName", "?"))
                    + " "
                    + str(condition.get("operator", "?"))
                    + " "
                    + json.dumps(condition.get("value", ""), ensure_ascii=False)
                )
    mapped = state["delivery_map"]
    formats = ", ".join(mapped["template_formats_reachable"]) or _localized(lang, "нет", "none")
    print(_localized(lang, "Доступные форматы шаблонов: " + formats, "Template formats reachable: " + formats))
    print(_localized(lang, f"Общие правила Base64: {mapped['generic_xray_base64_rule_count']}", f"Generic Base64 rules: {mapped['generic_xray_base64_rule_count']}"))
    if mapped["status"] != "ACTIVE":
        print(_localized(
            lang,
            "ПРЕДУПРЕЖДЕНИЕ: нет активных Response Rules; некоторые версии Panel могут отвечать 403 на запросы подписки.",
            "WARNING: no active Response Rules; some Panel versions may return 403 for subscription requests.",
        ))
    if mapped["subscription_template_overrides"]:
        print(_localized(lang, "Переопределения Subscription Template требуют отдельной проверки.", "Subscription Template overrides require separate inspection."))


def _require_settings_panel(state_file: str | Path, api_call_fn: Callable | None):
    panel = load_panel(state_file, api_call_fn=api_call_fn)
    return panel, get_settings(panel, api_call_fn=api_call_fn)


def _confirmed(prompt: str) -> bool:
    return _read_confirmation(prompt, "APPLY")


def _run_apply_preset(
    panel: dict[str, Any],
    mode: str,
    *,
    backup_dir: str | Path,
    api_call_fn: Callable | None = None,
) -> int:
    before = get_settings(panel, api_call_fn=api_call_fn)
    desired = build_preset(before, mode)
    current = before.get("responseRules")
    old_items = current.get("rules", []) if isinstance(current, dict) else []
    print(json.dumps({
        "preset": mode,
        "current_rules": len(old_items) if isinstance(old_items, list) else 0,
        "new_rules": len(desired["rules"]),
        "rule_order_matters": True,
        "path_access_preserved": desired["settings"].get("disableSubscriptionAccessByPath") is True,
        "rules": [{"name": x["name"], "response_type": x["responseType"]} for x in desired["rules"]],
    }, ensure_ascii=False, indent=2))
    if before.get("responseRules") == desired:
        print(_localized(_language(), "Пресет уже активен; запись в Panel и резервная копия не требуются.", "Preset is already active; no Panel write or backup was needed."))
        return 0
    if not _confirmed(_localized(_language(), "Будет заменён весь список Response Rules. Введи APPLY: ", "This replaces the entire Response Rules list. Type APPLY: ")):
        print(_localized(_language(), "Отменено; настройки Panel не изменены.", "Cancelled; Panel settings were not changed."))
        return 10
    result = _apply_fields(
        panel, before, {"responseRules": desired},
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )
    _print_json(result)
    print(_localized(_language(), "Изменения вступят в силу при следующем запросе подписки. Перед строгим режимом проверь поддерживаемые клиенты.", "Changes apply to the next subscription request. Test the supported clients before enabling strict mode."))
    return 0


def _run_hwid(panel: dict[str, Any], *, backup_dir: str | Path, api_call_fn: Callable | None = None) -> int:
    settings = get_settings(panel, api_call_fn=api_call_fn)
    current = settings.get("hwidSettings")
    enabled = isinstance(current, dict) and current.get("enabled") is True
    if enabled:
        if not _confirmed(_localized(_language(), "HWID включён. Введи APPLY, чтобы отключить лимит устройств: ", "HWID is enabled. Type APPLY to disable the device limit: ")):
            print(_localized(_language(), "Отменено; настройки HWID не изменены.", "Cancelled; HWID settings were not changed."))
            return 10
        result = disable_hwid(panel, confirmed=True, backup_dir=backup_dir, api_call_fn=api_call_fn)
    else:
        current_limit = current.get("fallbackDeviceLimit", 3) if isinstance(current, dict) else 3
        entered = _read_line(_localized(_language(), f"Резервный лимит устройств (1-20) [{current_limit}]: ", f"Fallback device limit (1-20) [{current_limit}]: "))
        if entered:
            try:
                limit = int(entered, 10)
            except ValueError as exc:
                raise SubscriptionSettingsError(_localized(_language(), "Лимит HWID должен быть числом от 1 до 20.", "HWID device limit must be a number from 1 to 20.")) from exc
        else:
            limit = current_limit
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 20:
            raise SubscriptionSettingsError(_localized(_language(), "Лимит HWID должен быть числом от 1 до 20.", "HWID device limit must be a number from 1 to 20."))
        print(_localized(_language(), "Клиенты, не отправляющие x-hwid, могут перестать получать подписки, пока включён этот лимит.", "Clients that do not send x-hwid may stop receiving subscriptions while this limit is enabled."))
        if not _confirmed(_localized(_language(), f"Включить HWID с резервным лимитом {limit}? Введи APPLY: ", f"Enable HWID with a fallback limit of {limit}? Type APPLY: ")):
            print(_localized(_language(), "Отменено; настройки HWID не изменены.", "Cancelled; HWID settings were not changed."))
            return 10
        result = set_hwid_limit(panel, limit, confirmed=True, backup_dir=backup_dir, api_call_fn=api_call_fn)
    _print_json(result)
    return 0


def _run_toggle(
    panel: dict[str, Any],
    field: str,
    *,
    backup_dir: str | Path,
    api_call_fn: Callable | None = None,
) -> int:
    settings = get_settings(panel, api_call_fn=api_call_fn)
    if field == "json":
        current = settings.get("serveJsonAtBaseSubscription") is True
        enabled = not current
        prompt = _localized(
            _language(),
            f"Установить JSON на базовом URL подписки: {'ВКЛ' if enabled else 'ВЫКЛ'}? Введи APPLY: ",
            f"Set JSON at the base subscription URL to {'ON' if enabled else 'OFF'}? Type APPLY: ",
        )
        if not _confirmed(prompt):
            print(_localized(_language(), "Отменено; настройки Panel не изменены.", "Cancelled; Panel settings were not changed."))
            return 10
        result = toggle_json_at_base(
            panel, enabled=enabled, confirmed=True,
            backup_dir=backup_dir, api_call_fn=api_call_fn,
        )
    elif field == "paths":
        response_rules = settings.get("responseRules")
        rules_settings = response_rules.get("settings", {}) if isinstance(response_rules, dict) else {}
        blocked = rules_settings.get("disableSubscriptionAccessByPath") is True
        enabled = blocked
        action = "block" if enabled else "allow"
        action_ru = "ЗАБЛОКИРОВАТЬ" if enabled else "РАЗРЕШИТЬ"
        if not _confirmed(_localized(_language(), f"Дополнительные пути подписки: {action_ru}? Введи APPLY: ", f"Set extra subscription paths to {action.upper()}? Type APPLY: ")):
            print(_localized(_language(), "Отменено; настройки Panel не изменены.", "Cancelled; Panel settings were not changed."))
            return 10
        result = toggle_extra_paths(
            panel, enabled=enabled, confirmed=True,
            backup_dir=backup_dir, api_call_fn=api_call_fn,
        )
    else:
        raise SubscriptionSettingsError(_localized(_language(), "Неизвестный переключатель Subscription Settings.", "Unknown Subscription Settings toggle."))
    _print_json(result)
    return 0


def _run_restore(
    panel: dict[str, Any],
    *,
    backup_dir: str | Path,
    api_call_fn: Callable | None = None,
) -> int:
    backups = list_backups(backup_dir)
    if not backups:
        print(_localized(_language(), "Резервные копии Subscription Settings не найдены.", "No Subscription Settings backups were found."))
        return 10
    print(_localized(_language(), "РЕЗЕРВНЫЕ КОПИИ SUBSCRIPTION SETTINGS", "SUBSCRIPTION SETTINGS BACKUPS"))
    for index, item in enumerate(backups, start=1):
        hwid_state = "unknown" if item["hwid_enabled"] is None else ("on" if item["hwid_enabled"] else "off")
        flags = f"HWID={hwid_state}, JSON-base={'on' if item['json_at_base'] else 'off'}"
        print(_localized(_language(), f"  {index}. {item['created_at']} · {item['rule_count']} правил · {flags} · {item['name']}", f"  {index}. {item['created_at']} · {item['rule_count']} rules · {flags} · {item['name']}"))
    print(_localized(_language(), "  0. Назад", "  0. Back"))
    answer = _read_line(_localized(_language(), "Выбери номер резервной копии: ", "Choose a backup number: "))
    if answer == "0":
        return 10
    if not answer.isdigit() or not 1 <= int(answer) <= len(backups):
        raise SubscriptionSettingsError(_localized(_language(), "Некорректный выбор резервной копии.", "Invalid backup selection."))
    selected = backups[int(answer) - 1]
    if not _confirmed(_localized(
        _language(),
        f"Восстановить все сохранённые настройки подписки из {selected['name']}? Сначала будет создана резервная копия текущих настроек. Введи APPLY: ",
        f"Restore all saved subscription settings from {selected['name']}? Current settings will be backed up first. Type APPLY: ",
    )):
        print(_localized(_language(), "Отменено; настройки Panel не изменены.", "Cancelled; Panel settings were not changed."))
        return 10
    result = restore_backup(
        panel, selected["path"], confirmed=True,
        backup_dir=backup_dir, api_call_fn=api_call_fn,
    )
    _print_json(result)
    return 0


def interactive_menu(
    state_file: str | Path = DEFAULT_STATE_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
) -> int:
    _require_tty()
    language = _language()
    while True:
        print()
        print(_menu_color(_localized(language, "ПОДПИСКИ И ПРАВИЛА ОТВЕТОВ", "SUBSCRIPTIONS & RESPONSE RULES"), "1;36"))
        print(_menu_color("  ──────────────────────────────────────────────────────", "2;37"))
        options = [
            ("1", _localized(language, "Настроить отдельный API-токен", "Configure dedicated API token")),
            ("2", _localized(language, "Состояние и карта доставки шаблонов", "Status and template delivery map")),
            ("3", _localized(language, "Пресет «Клиенты и браузеры»", "Preset: Clients and browsers")),
            ("4", _localized(language, "Строгий пресет: Happ/INCY + устройства", "Strict preset: Happ/INCY + devices")),
            ("5", _localized(language, "Строгий: Happ/INCY + устройства; v2rayN — Base64", "Strict: Happ/INCY + devices; v2rayN — Base64")),
            ("6", _localized(language, "Разрешить всех (Base64)", "Allow everyone (Base64)")),
            ("7", _localized(language, "Лимит устройств HWID", "HWID device limit")),
            ("8", _localized(language, "JSON на базовом URL подписки", "JSON at base subscription URL")),
            ("9", _localized(language, "Доступ к дополнительным путям", "Additional subscription paths")),
            ("10", _localized(language, "Список резервных копий", "List backups")),
            ("11", _localized(language, "Восстановить настройки подписки из копии", "Restore Subscription Settings backup")),
        ]
        for number, label in options:
            _menu_option(number, label)
        print(_menu_color("  ──────────────────────────────────────────────────────", "2;37"))
        _menu_option("0", _localized(language, "Назад", "Back"))
        choice = _read_line(_menu_color(
            _localized(language, "Выберите действие: ", "Choose an action: "), "1;36"
        ))
        if choice == "0":
            return 0
        if choice == "1":
            remnawave_api.configure_api(
                state_file=state_file,
                consumers=("subscription-settings",),
                token_name=remnawave_api.SUBSCRIPTION_SETTINGS_TOKEN_NAME,
            )
            continue
        if choice == "10":
            backups = list_backups(backup_dir)
            if not backups:
                print(_localized(language, "Резервных копий пока нет.", "No backups were found."))
            else:
                print(_localized(language, "РЕЗЕРВНЫЕ КОПИИ НАСТРОЕК ПОДПИСКИ", "SUBSCRIPTION SETTINGS BACKUPS"))
                for index, item in enumerate(backups, start=1):
                    flags = (
                        f"HWID={'on' if item['hwid_enabled'] else 'off' if item['hwid_enabled'] is not None else 'unknown'}, "
                        f"JSON-base={'on' if item['json_at_base'] else 'off'}"
                    )
                    print(_localized(language, f"  {index}. {item['created_at']} · {item['rule_count']} правил · {flags} · {item['name']}", f"  {index}. {item['created_at']} · {item['rule_count']} rules · {flags} · {item['name']}"))
            continue
        if choice in {"2", "3", "4", "5", "6", "7", "8", "9", "11"}:
            panel = load_panel(state_file)
            if choice == "2":
                settings = get_settings(panel)
                _print_status(settings)
            elif choice == "3":
                _run_apply_preset(panel, "standard", backup_dir=backup_dir)
            elif choice == "4":
                print(_localized(
                    language,
                    "ВНИМАНИЕ: неподдерживаемые приложения могут получить 404. Проверьте клиентов до использования строгого режима.",
                    "WARNING: unsupported clients may receive 404. Test your clients before using strict mode.",
                ))
                _run_apply_preset(panel, "strict", backup_dir=backup_dir)
            elif choice == "5":
                print(_menu_color(_localized(
                    language,
                    "v2rayN получит Base64 без HWID; остальные условия строгого пресета сохраняются.",
                    "v2rayN receives Base64 without HWID; the remaining strict-preset rules stay unchanged.",
                ), "33"))
                _run_apply_preset(panel, "strict_v2rayn_base64", backup_dir=backup_dir)
            elif choice == "6":
                _run_apply_preset(panel, "allow_all", backup_dir=backup_dir)
            elif choice == "7":
                _run_hwid(panel, backup_dir=backup_dir)
            elif choice == "8":
                _run_toggle(panel, "json", backup_dir=backup_dir)
            elif choice == "9":
                _run_toggle(panel, "paths", backup_dir=backup_dir)
            elif choice == "11":
                _run_restore(panel, backup_dir=backup_dir)
            continue
        print(_localized(language, "Некорректный выбор.", "Invalid selection."))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_localized(
        _language(),
        "Управление Response Rules, настройками доставки подписок и лимитами устройств Remnawave.",
        "Manage Remnawave Response Rules, subscription delivery settings and device limits.",
    ))
    parser.add_argument(
        "action",
        choices=("menu", "status", "delivery-map", "preview-preset", "apply-preset"),
    )
    parser.add_argument("--preset", choices=("standard", "strict", "strict_v2rayn_base64", "allow_all"))
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    args = parser.parse_args(argv)
    try:
        if args.action == "menu":
            return interactive_menu(args.state_file, args.backup_dir)
        if args.action == "status":
            panel, settings = _require_settings_panel(args.state_file, None)
            _print_status(settings)
            return 0
        if args.action == "delivery-map":
            panel, settings = _require_settings_panel(args.state_file, None)
            _print_json(delivery_map(settings))
            return 0
        if args.action == "preview-preset":
            if not args.preset:
                raise SubscriptionSettingsError("--preset is required for preview-preset")
            panel = load_panel(args.state_file)
            _print_json(preview_preset(panel, args.preset))
            return 0
        if args.action == "apply-preset":
            if not args.preset:
                raise SubscriptionSettingsError("--preset is required for apply-preset")
            _require_tty()
            panel = load_panel(args.state_file)
            return _run_apply_preset(panel, args.preset, backup_dir=args.backup_dir)
        return 1
    except KeyboardInterrupt:
        print(_localized(_language(), "ИНФО: операция отменена; дальнейшие изменения не запрашивались.", "INFO: operation cancelled; no further changes requested."), file=sys.stderr)
        return 130
    except (SubscriptionSettingsError, remnawave_api.RemnawaveAPIError) as exc:
        print(f"{_localized(_language(), 'ОШИБКА', 'ERROR')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
