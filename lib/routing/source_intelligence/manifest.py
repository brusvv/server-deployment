"""Strict YAML source-catalog parser with duplicate-key and schema rejection."""

from __future__ import annotations

import hashlib
from typing import Any

import yaml

from routing.source_intelligence.contracts import (
    QualityRules, SourceContractError, SourceLimits, SourceSpec,
)


_MAX_MANIFEST_BYTES = 256 * 1024
_MAX_SOURCES = 256
_ROOT_KEYS = {"schema_version", "sources"}
_SOURCE_KEYS = {
    "id", "type", "provider", "format", "policy", "required",
    "url", "revision", "limits", "quality",
}
_LIMIT_KEYS = {"max_download_bytes", "max_records", "max_networks", "max_line_bytes"}
_QUALITY_KEYS = {
    "min_networks", "reject_empty", "max_age_seconds",
    "max_growth_factor", "min_baseline_ratio",
}


class SourceManifestError(ValueError):
    """Invalid source catalog."""


class _UniqueSafeLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader: _UniqueSafeLoader, node, deep: bool = False):
    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise SourceManifestError("YAML mapping keys must be scalar/hashable") from exc
        if duplicate:
            raise SourceManifestError(f"duplicate YAML key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping
)


def _mapping(value: Any, label: str, allowed: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SourceManifestError(f"{label} must be a mapping")
    unknown = set(value) - allowed
    if unknown:
        raise SourceManifestError(
            f"{label} contains unknown keys: {', '.join(sorted(map(str, unknown)))}"
        )
    return value


def _optional_int(value: Any, label: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int:
        raise SourceManifestError(f"{label} must be an integer or null")
    return value


def _optional_number(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SourceManifestError(f"{label} must be a number or null")
    return float(value)


def parse_source_manifest(raw: bytes | str) -> tuple[SourceSpec, ...]:
    """Parse and validate a complete source catalog without fetching any source."""
    if isinstance(raw, bytes):
        if len(raw) > _MAX_MANIFEST_BYTES:
            raise SourceManifestError("source manifest exceeds 256 KiB")
        try:
            text = raw.decode("utf-8")
        except UnicodeError as exc:
            raise SourceManifestError("source manifest must be UTF-8") from exc
    elif isinstance(raw, str):
        try:
            encoded = raw.encode("utf-8")
        except UnicodeError as exc:
            raise SourceManifestError("source manifest must be valid Unicode") from exc
        if len(encoded) > _MAX_MANIFEST_BYTES:
            raise SourceManifestError("source manifest exceeds 256 KiB")
        text = raw
    else:
        raise SourceManifestError("source manifest must be bytes or text")

    try:
        document = yaml.load(text, Loader=_UniqueSafeLoader)
    except SourceManifestError:
        raise
    except yaml.YAMLError as exc:
        raise SourceManifestError(f"invalid source manifest YAML: {exc}") from exc

    root = _mapping(document, "source manifest", _ROOT_KEYS)
    if set(root) != _ROOT_KEYS:
        raise SourceManifestError("source manifest must contain exactly schema_version and sources")
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise SourceManifestError("schema_version must be integer 1")
    if not isinstance(root["sources"], list):
        raise SourceManifestError("sources must be a YAML list")
    if len(root["sources"]) > _MAX_SOURCES:
        raise SourceManifestError(f"source manifest may contain at most {_MAX_SOURCES} sources")

    parsed: list[SourceSpec] = []
    source_ids: set[str] = set()
    for index, value in enumerate(root["sources"]):
        label = f"sources[{index}]"
        item = _mapping(value, label, _SOURCE_KEYS)
        required_keys = {"id", "type", "provider", "format", "policy", "required"}
        missing = required_keys - set(item)
        if missing:
            raise SourceManifestError(
                f"{label} is missing required keys: {', '.join(sorted(missing))}"
            )

        limits_doc = _mapping(item.get("limits", {}), f"{label}.limits", _LIMIT_KEYS)
        quality_doc = _mapping(item.get("quality", {}), f"{label}.quality", _QUALITY_KEYS)
        try:
            limits = SourceLimits(
                max_download_bytes=limits_doc.get("max_download_bytes", 10 * 1024 * 1024),
                max_records=limits_doc.get("max_records", 250_000),
                max_networks=limits_doc.get("max_networks", 500_000),
                max_line_bytes=limits_doc.get("max_line_bytes", 4096),
            )
            quality = QualityRules(
                min_networks=quality_doc.get("min_networks", 1),
                reject_empty=quality_doc.get("reject_empty", True),
                max_age_seconds=_optional_int(
                    quality_doc.get("max_age_seconds", 86_400),
                    f"{label}.quality.max_age_seconds",
                ),
                max_growth_factor=_optional_number(
                    quality_doc.get("max_growth_factor", 3.0),
                    f"{label}.quality.max_growth_factor",
                ),
                min_baseline_ratio=_optional_number(
                    quality_doc.get("min_baseline_ratio", 0.25),
                    f"{label}.quality.min_baseline_ratio",
                ),
            )
            spec = SourceSpec(
                source_id=item["id"],
                source_type=item["type"],
                provider=item["provider"],
                format=item["format"],
                policy=item["policy"],
                required=item["required"],
                url=item.get("url"),
                revision=item.get("revision"),
                limits=limits,
                quality=quality,
            )
        except (SourceContractError, TypeError) as exc:
            raise SourceManifestError(f"{label}: {exc}") from exc

        if spec.source_id in source_ids:
            raise SourceManifestError(f"duplicate source id: {spec.source_id}")
        source_ids.add(spec.source_id)
        parsed.append(spec)

    return tuple(sorted(parsed, key=lambda source: source.source_id))


def source_manifest_sha256(raw: bytes | str) -> str:
    """Return the digest of the exact source-manifest bytes supplied by the caller."""
    payload = raw if isinstance(raw, bytes) else raw.encode("utf-8")
    if len(payload) > _MAX_MANIFEST_BYTES:
        raise SourceManifestError("source manifest exceeds 256 KiB")
    return hashlib.sha256(payload).hexdigest()
