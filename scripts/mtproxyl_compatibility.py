#!/usr/bin/env python3
"""Strict loader for the reviewed MTProxyL compatibility registry."""
from __future__ import annotations

import json
import pathlib
import re
from typing import Any

REGISTRY_PATH = pathlib.Path(__file__).resolve().parents[1] / "config" / "mtproxyl-compatibility.json"
_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA64 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_WEB_SOURCES = {
    "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
    "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
}


class CompatibilityRegistryError(ValueError):
    """Raised when the local compatibility policy is missing or malformed."""


def load_registry(path: pathlib.Path | str = REGISTRY_PATH) -> dict[str, Any]:
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CompatibilityRegistryError(f"cannot read compatibility registry: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise CompatibilityRegistryError("unsupported compatibility registry schema")
    if data.get("upstream") != "Liafanx/MTProxyL":
        raise CompatibilityRegistryError("unexpected MTProxyL upstream")
    versions = data.get("versions")
    if not isinstance(versions, dict) or not versions:
        raise CompatibilityRegistryError("registry versions must be a non-empty object")
    for version, entry in versions.items():
        if not isinstance(version, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)", version):
            raise CompatibilityRegistryError(f"invalid registry version: {version!r}")
        if not isinstance(entry, dict) or entry.get("status") not in {"verified", "blocked", "incompatible"}:
            raise CompatibilityRegistryError(f"invalid registry entry for {version}")
        if entry.get("status") == "verified":
            if not isinstance(entry.get("commit"), str) or not _SHA40.fullmatch(entry["commit"]):
                raise CompatibilityRegistryError(f"invalid pinned commit for {version}")
            if not isinstance(entry.get("installer_blob"), str) or not _SHA40.fullmatch(entry["installer_blob"]):
                raise CompatibilityRegistryError(f"invalid installer blob for {version}")
            if not isinstance(entry.get("archive_sha256"), str) or not _SHA64.fullmatch(entry["archive_sha256"]):
                raise CompatibilityRegistryError(f"invalid archive digest for {version}")
            sources = entry.get("web_source_blobs")
            if not isinstance(sources, dict) or set(sources) != _REQUIRED_WEB_SOURCES:
                raise CompatibilityRegistryError(f"invalid WEB source pin set for {version}")
            if any(not isinstance(value, str) or not _SHA40.fullmatch(value) for value in sources.values()):
                raise CompatibilityRegistryError(f"invalid WEB source blob for {version}")
            if not isinstance(entry.get("topology"), str) or not entry["topology"].strip():
                raise CompatibilityRegistryError(f"missing reviewed topology for {version}")
    return data


def verified_version(version: str, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    data = registry if registry is not None else load_registry()
    entry = data.get("versions", {}).get(version)
    if not isinstance(entry, dict) or entry.get("status") != "verified":
        raise CompatibilityRegistryError(f"MTProxyL {version} is not Verified by the compatibility registry")
    return entry
