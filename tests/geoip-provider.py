#!/usr/bin/env python3
"""Offline regressions for the typed Xray GeoIP provider and protobuf validator."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.geoip_provider import (  # noqa: E402
    GeoIPProviderError,
    XRAY_RULES_REPOSITORY,
    inspect_geoip_database,
    load_provider_config,
    validate_provider_artifact,
    validate_provider_document,
    validate_selected_tags,
    write_provider_config,
)


def varint(value: int) -> bytes:
    output = bytearray()
    while value > 0x7F:
        output.append((value & 0x7F) | 0x80)
        value >>= 7
    output.append(value)
    return bytes(output)


def field(number: int, wire: int, value: bytes | int) -> bytes:
    key = varint((number << 3) | wire)
    if wire == 0:
        return key + varint(int(value))
    raw = bytes(value)
    return key + varint(len(raw)) + raw


def cidr(ip: bytes, prefix: int) -> bytes:
    return field(1, 2, ip) + field(2, 0, prefix)


def geoip(code: str, *networks: tuple[bytes, int]) -> bytes:
    body = field(1, 2, code.encode())
    for ip, prefix in networks:
        body += field(2, 2, cidr(ip, prefix))
    return body


database = (
    field(1, 2, geoip("ru", (bytes((203, 0, 113, 0)), 24)))
    + field(1, 2, geoip("private", (bytes((10, 0, 0, 0)), 8), (bytes(16), 128)))
)
inventory = inspect_geoip_database(database)
assert inventory["format"] == "xray-geoiplist-protobuf"
assert inventory["entry_count"] == 2
assert inventory["tags"] == ["private", "ru"]
assert inventory["sha256"] == hashlib.sha256(database).hexdigest()

base = {
    "schema_version": 1,
    "provider_id": "xray-rules-dat",
    "repository": XRAY_RULES_REPOSITORY,
    "release": "2026.12.15",
    "edition": "lite",
    "asset": "geoip-lite.dat",
    "sha256": hashlib.sha256(database).hexdigest(),
    "tags": ["ru", "private"],
}
assert validate_provider_document(base)["edition"] == "lite"
assert validate_provider_artifact(base, database)["selected_tags"] == ["ru", "private"]
assert validate_selected_tags(["ru"], inventory["tags"]) == ["ru"]

for invalid in (
    dict(base, repository="https://github.com/attacker/geoip"),
    dict(base, provider_id=[]),
    dict(base, edition=[]),
    dict(base, edition="full"),
    dict(base, asset="geosite.dat"),
    dict(base, sha256="A" * 64),
    dict(base, tags=["missing"]),
    dict(base, tags=["ru", "ru"]),
    dict(base, extra="not-allowed"),
):
    try:
        validate_provider_document(invalid)
    except GeoIPProviderError:
        pass
    else:
        raise AssertionError(f"invalid GeoIP provider document accepted: {invalid}")

try:
    validate_provider_artifact(dict(base, sha256="0" * 64), database)
except GeoIPProviderError as exc:
    assert "SHA-256" in str(exc)
else:
    raise AssertionError("GeoIP checksum mismatch was accepted")

for invalid_raw in (
    b"",
    b"not-a-protobuf",
    field(1, 2, field(1, 2, b"ru")),  # entry lacks CIDR
    field(1, 2, field(1, 2, b"ru") + field(2, 2, cidr(b"123", 24))),
    field(1, 2, geoip("bad tag", (bytes((1, 2, 3, 4)), 32))),
    field(1, 2, geoip("ru", (bytes((1, 2, 3, 4)), 33))),
    field(1, 2, geoip("ru", (bytes((1, 2, 3, 4)), 32)))
    + field(1, 2, geoip("ru", (bytes((5, 6, 7, 8)), 32))),
):
    try:
        inspect_geoip_database(invalid_raw)
    except GeoIPProviderError:
        pass
    else:
        raise AssertionError(f"invalid Xray GeoIPList accepted: {invalid_raw!r}")

with tempfile.TemporaryDirectory() as temp:
    path = Path(temp) / "state" / "routing" / "sources" / "geoip-provider.yaml"
    digest = write_provider_config(base, path=path)
    loaded, stored_digest = load_provider_config(path)
    assert loaded == base
    assert digest == stored_digest
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700

print("Xray GeoIP provider contract and protobuf validation passed.")
