"""Strict, side-effect-free schema for the resource ownership ledger.

This module validates claims; it does not inspect the host or authorize mutations.
Live identity must be revalidated by resource-specific inspectors before use.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

SCHEMA_VERSION = 1
RESOURCE_TYPES = {"systemd_unit", "compose_project", "filesystem_path", "remote_api_object"}
LIFECYCLE_STATES = {"PLANNED", "ACTIVE", "DECOMMISSIONING", "REMOVED", "RECOVERY_REQUIRED"}
OWNERSHIP_METHODS = {"CREATED", "ADOPTED"}

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_PROVIDER_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@:-]+\.(?:service|timer)$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RFC3339_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$")
_SECRET_KEY_RE = re.compile(r"(?:token|password|passwd|secret|private.?key|credential)", re.I)


class OwnershipError(ValueError):
    """Raised when an ownership ledger document violates its schema."""


def _keys(value: dict[str, Any], required: set[str], optional: set[str], path: str) -> None:
    if any(not isinstance(key, str) for key in value):
        raise OwnershipError(f"{path} keys must be strings")
    missing = required - set(value)
    unknown = set(value) - required - optional
    if missing:
        raise OwnershipError(f"{path} missing required key(s): {', '.join(sorted(missing))}")
    if unknown:
        raise OwnershipError(f"{path} contains unknown key(s): {', '.join(sorted(unknown))}")


def _text(value: Any, path: str, *, pattern: re.Pattern[str] | None = None, max_length: int = 512) -> str:
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise OwnershipError(f"{path} must be a non-empty string of at most {max_length} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise OwnershipError(f"{path} contains a control character")
    if pattern is not None and not pattern.fullmatch(value):
        raise OwnershipError(f"{path} has an invalid format")
    return value


def _uuid(value: Any, path: str) -> str:
    text = _text(value, path, max_length=36)
    try:
        parsed = uuid.UUID(text)
    except (ValueError, AttributeError) as exc:
        raise OwnershipError(f"{path} must be a canonical UUID") from exc
    if str(parsed) != text:
        raise OwnershipError(f"{path} must be a lowercase canonical UUID")
    return text


def _timestamp(value: Any, path: str) -> None:
    text = _text(value, path, pattern=_RFC3339_UTC_RE, max_length=40)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OwnershipError(f"{path} must be an RFC3339 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise OwnershipError(f"{path} must use an explicit UTC offset")


def _absolute_path(value: Any, path: str) -> str:
    text = _text(value, path, max_length=4096)
    pure = PurePosixPath(text)
    if not pure.is_absolute() or text == "/" or ".." in pure.parts or str(pure) != text:
        raise OwnershipError(f"{path} must be a normalized absolute non-root path")
    return text


def _digest(value: Any, path: str) -> str:
    return _text(value, path, pattern=_SHA256_RE, max_length=64)


def _identity(resource_type: str, value: Any, installation_id: str, path: str) -> None:
    if not isinstance(value, dict):
        raise OwnershipError(f"{path} must be an object")

    if resource_type == "systemd_unit":
        legacy_keys = {"unit_name", "fragment_path", "fragment_sha256", "exec_start_sha256"}
        typed_keys = {"unit_name", "fragment_path", "fragment_sha256", "directive_name", "directive_sha256"}
        if set(value) == legacy_keys:
            # Preserve schema-v1 service records written before timer support.
            _keys(value, legacy_keys, set(), path)
            unit_name = _text(value["unit_name"], f"{path}.unit_name", pattern=_UNIT_RE, max_length=255)
            if not unit_name.endswith(".service"):
                raise OwnershipError(f"{path}.unit_name legacy identity is valid only for service units")
            _absolute_path(value["fragment_path"], f"{path}.fragment_path")
            _digest(value["fragment_sha256"], f"{path}.fragment_sha256")
            _digest(value["exec_start_sha256"], f"{path}.exec_start_sha256")
            return
        _keys(value, typed_keys, set(), path)
        unit_name = _text(value["unit_name"], f"{path}.unit_name", pattern=_UNIT_RE, max_length=255)
        _absolute_path(value["fragment_path"], f"{path}.fragment_path")
        _digest(value["fragment_sha256"], f"{path}.fragment_sha256")
        directive_name = _text(value["directive_name"], f"{path}.directive_name", max_length=32)
        expected_directive = "ExecStart" if unit_name.endswith(".service") else "OnCalendar" if unit_name.endswith(".timer") else None
        if directive_name != expected_directive:
            raise OwnershipError(f"{path}.directive_name does not match the systemd unit type")
        _digest(value["directive_sha256"], f"{path}.directive_sha256")
        return

    if resource_type == "compose_project":
        _keys(value, {"project_name", "project_dir", "compose_files", "installation_label_value"}, set(), path)
        _text(value["project_name"], f"{path}.project_name", pattern=_IDENTIFIER_RE, max_length=64)
        _absolute_path(value["project_dir"], f"{path}.project_dir")
        files = value["compose_files"]
        if not isinstance(files, list) or not files:
            raise OwnershipError(f"{path}.compose_files must be a non-empty array")
        seen: set[str] = set()
        for index, item in enumerate(files):
            item_path = f"{path}.compose_files[{index}]"
            if not isinstance(item, dict):
                raise OwnershipError(f"{item_path} must be an object")
            _keys(item, {"path", "sha256"}, set(), item_path)
            relative = _text(item["path"], f"{item_path}.path", max_length=1024)
            pure = PurePosixPath(relative)
            if pure.is_absolute() or ".." in pure.parts or str(pure) != relative or relative == ".":
                raise OwnershipError(f"{item_path}.path must be a normalized relative path")
            if relative in seen:
                raise OwnershipError(f"{path}.compose_files contains duplicate paths")
            seen.add(relative)
            _digest(item["sha256"], f"{item_path}.sha256")
        if _text(value["installation_label_value"], f"{path}.installation_label_value", max_length=36) != installation_id:
            raise OwnershipError(f"{path}.installation_label_value must match installation_id")
        return

    if resource_type == "filesystem_path":
        _keys(value, {"path", "device", "inode", "marker_sha256"}, set(), path)
        _absolute_path(value["path"], f"{path}.path")
        for key in ("device", "inode"):
            number = value[key]
            if type(number) is not int or number < 0 or (key == "inode" and number == 0):
                raise OwnershipError(f"{path}.{key} must be a valid non-negative integer")
        _digest(value["marker_sha256"], f"{path}.marker_sha256")
        return

    if resource_type == "remote_api_object":
        _keys(value, {"object_type", "object_id"}, set(), path)
        _text(value["object_type"], f"{path}.object_type", pattern=_IDENTIFIER_RE, max_length=64)
        _text(value["object_id"], f"{path}.object_id", max_length=512)
        return

    raise OwnershipError(f"{path} has an unsupported resource type")


def _reject_secret_keys(value: Any, path: str = "ledger") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str) and _SECRET_KEY_RE.search(key):
                raise OwnershipError(f"{path}.{key} is secret-like; secrets must never be stored in the ledger")
            _reject_secret_keys(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secret_keys(child, f"{path}[{index}]")


def validate_ledger(document: Any) -> dict[str, Any]:
    """Validate a parsed ledger document and return it unchanged.

    This validates data shape only. It is not proof of ownership and must never
    be used as a substitute for live resource inspection/revalidation.
    """
    if not isinstance(document, dict):
        raise OwnershipError("ledger root must be an object")
    _keys(document, {"schema_version", "installation_id", "resources"}, set(), "ledger")
    if type(document["schema_version"]) is not int or document["schema_version"] != SCHEMA_VERSION:
        raise OwnershipError(f"unsupported ledger schema_version; expected {SCHEMA_VERSION}")

    installation_id = _uuid(document["installation_id"], "ledger.installation_id")
    resources = document["resources"]
    if not isinstance(resources, list):
        raise OwnershipError("ledger.resources must be an array")

    seen_ids: set[str] = set()
    seen_identities: set[str] = set()
    for index, record in enumerate(resources):
        path = f"ledger.resources[{index}]"
        if not isinstance(record, dict):
            raise OwnershipError(f"{path} must be an object")
        required = {"resource_id", "resource_type", "component", "provider", "identity", "ownership", "evidence", "lifecycle"}
        _keys(record, required, set(), path)

        resource_id = _uuid(record["resource_id"], f"{path}.resource_id")
        if resource_id in seen_ids:
            raise OwnershipError(f"duplicate resource_id: {resource_id}")
        seen_ids.add(resource_id)

        resource_type = _text(record["resource_type"], f"{path}.resource_type", max_length=64)
        if resource_type not in RESOURCE_TYPES:
            raise OwnershipError(f"{path}.resource_type is unsupported")
        _text(record["component"], f"{path}.component", pattern=_IDENTIFIER_RE, max_length=64)
        _text(record["provider"], f"{path}.provider", pattern=_PROVIDER_RE, max_length=64)
        _identity(resource_type, record["identity"], installation_id, f"{path}.identity")
        identity_key = json.dumps([resource_type, record["identity"]], sort_keys=True, separators=(",", ":"))
        if identity_key in seen_identities:
            raise OwnershipError(f"duplicate resource identity at {path}")
        seen_identities.add(identity_key)

        ownership = record["ownership"]
        if not isinstance(ownership, dict):
            raise OwnershipError(f"{path}.ownership must be an object")
        _keys(ownership, {"method", "operation_id", "workflow", "recorded_at", "attestation_id"}, set(), f"{path}.ownership")
        method = _text(ownership["method"], f"{path}.ownership.method", max_length=16)
        if method not in OWNERSHIP_METHODS:
            raise OwnershipError(f"{path}.ownership.method is unsupported")
        _uuid(ownership["operation_id"], f"{path}.ownership.operation_id")
        _text(ownership["workflow"], f"{path}.ownership.workflow", pattern=_IDENTIFIER_RE, max_length=64)
        _timestamp(ownership["recorded_at"], f"{path}.ownership.recorded_at")
        attestation = ownership["attestation_id"]
        if method == "ADOPTED":
            _uuid(attestation, f"{path}.ownership.attestation_id")
        elif attestation is not None:
            raise OwnershipError(f"{path}.ownership.attestation_id must be null for CREATED resources")

        lifecycle = _text(record["lifecycle"], f"{path}.lifecycle", max_length=32)
        if lifecycle not in LIFECYCLE_STATES:
            raise OwnershipError(f"{path}.lifecycle is unsupported")

        evidence = record["evidence"]
        if not isinstance(evidence, list):
            raise OwnershipError(f"{path}.evidence must be an array")
        if lifecycle == "ACTIVE" and not evidence:
            raise OwnershipError(f"{path}.evidence must not be empty for ACTIVE resources")
        # RECOVERY_REQUIRED may be recorded before the first read-back after
        # an interrupted create or a process crash. ACTIVE may never omit it.
        for evidence_index, item in enumerate(evidence):
            evidence_path = f"{path}.evidence[{evidence_index}]"
            if not isinstance(item, dict):
                raise OwnershipError(f"{evidence_path} must be an object")
            _keys(item, {"kind", "value", "observed_at"}, set(), evidence_path)
            _text(item["kind"], f"{evidence_path}.kind", pattern=_IDENTIFIER_RE, max_length=64)
            _text(item["value"], f"{evidence_path}.value", max_length=1024)
            _timestamp(item["observed_at"], f"{evidence_path}.observed_at")

    _reject_secret_keys(document)
    return document
