#!/usr/bin/env python3
"""Typed Xray GeoIP database provider contract and GeoIPList validator.

GeoIP is deliberately separate from the Git-based GeoSite/domain-list provider.
This module validates the protobuf wire format used by Xray GeoIPList files;
it does not download, activate, or replace a runtime database.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_PROVIDER_FILE = DEFAULT_STATE_DIR / "routing" / "sources" / "geoip-provider.yaml"
XRAY_RULES_REPOSITORY = "https://github.com/XTLS/Xray-rules-dat"
_BUILTIN_ASSETS = {
    "lite": "geoip-lite.dat",
    "full": "geoip-full.dat",
}
_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RELEASE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ASSET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.dat$")
_MAX_DATABASE_BYTES = 64 * 1024 * 1024
_MAX_ENTRIES = 200_000
_MAX_CIDRS_PER_ENTRY = 1_000_000


class GeoIPProviderError(ValueError):
    """Invalid, unsafe, or incompatible Xray GeoIP provider data."""


def _varint(raw: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(raw) and shift < 70:
        byte = raw[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
    raise GeoIPProviderError("GeoIP protobuf contains a truncated or oversized varint")


def _fields(raw: bytes):
    """Yield (field_number, wire_type, value) with strict bounds checking."""
    offset = 0
    while offset < len(raw):
        key, offset = _varint(raw, offset)
        number, wire = key >> 3, key & 7
        if number == 0:
            raise GeoIPProviderError("GeoIP protobuf contains field number zero")
        if wire == 0:
            value, offset = _varint(raw, offset)
        elif wire == 1:
            end = offset + 8
            if end > len(raw):
                raise GeoIPProviderError("GeoIP protobuf contains a truncated fixed64 field")
            value, offset = raw[offset:end], end
        elif wire == 2:
            size, offset = _varint(raw, offset)
            end = offset + size
            if end > len(raw):
                raise GeoIPProviderError("GeoIP protobuf contains a truncated length-delimited field")
            value, offset = raw[offset:end], end
        elif wire == 5:
            end = offset + 4
            if end > len(raw):
                raise GeoIPProviderError("GeoIP protobuf contains a truncated fixed32 field")
            value, offset = raw[offset:end], end
        else:
            raise GeoIPProviderError(f"GeoIP protobuf uses unsupported wire type {wire}")
        yield number, wire, value


def _single_varint(fields: list[tuple[int, int, Any]], number: int, *, default: int | None = None) -> int:
    values = [value for field, wire, value in fields if field == number]
    if not values and default is not None:
        return default
    if len(values) != 1 or not isinstance(values[0], int):
        raise GeoIPProviderError(f"GeoIP protobuf field {number} is missing or duplicated")
    return values[0]


def _parse_cidr(raw: bytes) -> None:
    fields = list(_fields(raw))
    if any(number == 1 and wire != 2 for number, wire, _ in fields) or any(number == 2 and wire != 0 for number, wire, _ in fields):
        raise GeoIPProviderError("GeoIP database contains a CIDR field with an invalid wire type")
    ip_values = [value for number, wire, value in fields if number == 1 and wire == 2]
    if len(ip_values) != 1 or not isinstance(ip_values[0], bytes) or len(ip_values[0]) not in (4, 16):
        raise GeoIPProviderError("GeoIP database contains a CIDR with an invalid IP address")
    prefix = _single_varint(fields, 2)
    if prefix > len(ip_values[0]) * 8:
        raise GeoIPProviderError("GeoIP database contains a CIDR prefix outside its address width")


def _parse_geoip_entry(raw: bytes) -> str:
    fields = list(_fields(raw))
    if any((number == 1 and wire != 2) or (number == 2 and wire != 2) or (number == 3 and wire != 0) for number, wire, _ in fields):
        raise GeoIPProviderError("GeoIP database entry contains a field with an invalid wire type")
    code_values = [value for number, wire, value in fields if number == 1 and wire == 2]
    if len(code_values) != 1 or not isinstance(code_values[0], bytes):
        raise GeoIPProviderError("GeoIP database entry has no unique category code")
    try:
        code = code_values[0].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GeoIPProviderError("GeoIP category code is not valid UTF-8") from exc
    if not _TAG_RE.fullmatch(code):
        raise GeoIPProviderError(f"GeoIP database contains an invalid category code: {code!r}")
    cidrs = [value for number, wire, value in fields if number == 2 and wire == 2]
    if not cidrs or len(cidrs) > _MAX_CIDRS_PER_ENTRY:
        raise GeoIPProviderError(f"GeoIP category {code!r} has no CIDRs or exceeds the CIDR limit")
    for cidr in cidrs:
        _parse_cidr(cidr)
    reverse = [value for number, wire, value in fields if number == 3]
    if len(reverse) > 1 or (reverse and reverse[0] not in (0, 1)):
        raise GeoIPProviderError(f"GeoIP category {code!r} has an invalid reverse_match flag")
    return code


def inspect_geoip_database(raw: bytes) -> dict[str, Any]:
    """Validate an Xray GeoIPList protobuf and return its actual category inventory."""
    if not isinstance(raw, bytes) or not raw or len(raw) > _MAX_DATABASE_BYTES:
        raise GeoIPProviderError("GeoIP database is empty, not bytes, or exceeds the 64 MiB limit")
    fields = list(_fields(raw))
    if any(number == 1 and wire != 2 for number, wire, _ in fields):
        raise GeoIPProviderError("GeoIPList entry field has an invalid wire type")
    entries = [value for number, wire, value in fields if number == 1 and wire == 2]
    if not entries or len(entries) > _MAX_ENTRIES:
        raise GeoIPProviderError("File is not a non-empty Xray GeoIPList or exceeds the entry limit")
    tags: list[str] = []
    for entry in entries:
        tags.append(_parse_geoip_entry(entry))
    if len(tags) != len(set(tags)):
        raise GeoIPProviderError("GeoIP database contains duplicate category codes")
    return {
        "format": "xray-geoiplist-protobuf",
        "entry_count": len(entries),
        "tags": sorted(tags, key=str.casefold),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }



def _read_remote(url: str, *, limit: int, opener=urlopen) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"api.github.com", "github.com"} or parsed.username or parsed.password or parsed.fragment:
        raise GeoIPProviderError("GeoIP release URL is not an approved HTTPS GitHub URL")
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "server-deployment-geoip-provider",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with opener(request, timeout=30) as response:
            raw = response.read(limit + 1)
    except Exception as exc:
        raise GeoIPProviderError(f"Cannot retrieve GeoIP release resource: {exc}") from exc
    if len(raw) > limit:
        raise GeoIPProviderError("GeoIP release resource exceeds its size limit")
    return raw


def _validate_release_asset_url(url: Any, release: str, asset: str) -> str:
    if not isinstance(url, str):
        raise GeoIPProviderError("GeoIP release asset has no download URL")
    parsed = urlsplit(url)
    expected_path = f"/XTLS/Xray-rules-dat/releases/download/{release}/{asset}"
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.path != expected_path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise GeoIPProviderError("GeoIP release asset URL does not match the pinned XTLS release and asset")
    return url


def discover_xray_release(*, release: str | None = None, edition: str = "lite", opener=urlopen) -> dict[str, Any]:
    """Resolve one official Xray-rules-dat release asset and its upstream SHA-256."""
    if edition not in _BUILTIN_ASSETS:
        raise GeoIPProviderError("Xray GeoIP edition must be lite or full")
    if release is not None and (not isinstance(release, str) or not _RELEASE_RE.fullmatch(release)):
        raise GeoIPProviderError("Requested Xray GeoIP release tag is invalid")
    endpoint = "https://api.github.com/repos/XTLS/Xray-rules-dat/releases/"
    endpoint += "latest" if release is None else "tags/" + quote(release, safe="")
    try:
        metadata = json.loads(_read_remote(endpoint, limit=1024 * 1024, opener=opener).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GeoIPProviderError("Xray GeoIP release metadata is not valid JSON") from exc
    if not isinstance(metadata, dict) or metadata.get("draft") is not False or metadata.get("prerelease") is not False:
        raise GeoIPProviderError("Xray GeoIP release is not a published stable release")
    tag = metadata.get("tag_name")
    if not isinstance(tag, str) or not _RELEASE_RE.fullmatch(tag) or (release is not None and tag != release):
        raise GeoIPProviderError("Xray GeoIP release tag does not match the requested pin")
    asset_name = _BUILTIN_ASSETS[edition]
    checksum_name = asset_name + ".sha256sum"
    assets = metadata.get("assets")
    if not isinstance(assets, list):
        raise GeoIPProviderError("Xray GeoIP release has no asset inventory")
    by_name = {item.get("name"): item for item in assets if isinstance(item, dict) and isinstance(item.get("name"), str)}
    binary = by_name.get(asset_name)
    checksum = by_name.get(checksum_name)
    if not isinstance(binary, dict) or not isinstance(checksum, dict):
        raise GeoIPProviderError(f"Xray release is missing {asset_name} or its SHA-256 file")
    size = binary.get("size")
    if type(size) is not int or size <= 0 or size > _MAX_DATABASE_BYTES:
        raise GeoIPProviderError("Xray GeoIP release asset size is invalid or exceeds the database limit")
    asset_url = _validate_release_asset_url(binary.get("browser_download_url"), tag, asset_name)
    checksum_url = _validate_release_asset_url(checksum.get("browser_download_url"), tag, checksum_name)
    checksum_raw = _read_remote(checksum_url, limit=1024, opener=opener)
    pattern = rb"\s*([0-9a-f]{64})\s+\*?" + re.escape(asset_name.encode("ascii")) + rb"\s*"
    match = re.fullmatch(pattern, checksum_raw)
    if match is None:
        raise GeoIPProviderError("Xray GeoIP SHA-256 asset has an invalid or mismatched filename")
    return {
        "provider_id": "xray-rules-dat",
        "repository": XRAY_RULES_REPOSITORY,
        "release": tag,
        "edition": edition,
        "asset": asset_name,
        "asset_url": asset_url,
        "checksum_url": checksum_url,
        "sha256": match.group(1).decode("ascii"),
        "size_bytes": size,
        "published_at": metadata.get("published_at"),
    }


def download_xray_geoip(discovery: dict[str, Any], *, opener=urlopen) -> tuple[bytes, dict[str, Any]]:
    """Download a discovered official asset, enforce size/SHA-256 and parse GeoIPList."""
    if not isinstance(discovery, dict) or discovery.get("provider_id") != "xray-rules-dat":
        raise GeoIPProviderError("GeoIP download requires an Xray release discovery result")
    edition = discovery.get("edition")
    asset = _BUILTIN_ASSETS.get(edition)
    release = discovery.get("release")
    if asset is None or not isinstance(release, str) or not _RELEASE_RE.fullmatch(release) or discovery.get("asset") != asset:
        raise GeoIPProviderError("GeoIP release discovery result has an invalid edition, tag or asset")
    url = _validate_release_asset_url(discovery.get("asset_url"), release, asset)
    digest = discovery.get("sha256")
    size = discovery.get("size_bytes")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest) or type(size) is not int or size <= 0 or size > _MAX_DATABASE_BYTES:
        raise GeoIPProviderError("GeoIP release discovery result has invalid size or SHA-256")
    raw = _read_remote(url, limit=_MAX_DATABASE_BYTES, opener=opener)
    if len(raw) != size:
        raise GeoIPProviderError("Downloaded GeoIP asset size does not match the release metadata")
    if hashlib.sha256(raw).hexdigest() != digest:
        raise GeoIPProviderError("Downloaded GeoIP asset SHA-256 does not match the upstream checksum")
    inspection = inspect_geoip_database(raw)
    return raw, {**discovery, **inspection}


def validate_selected_tags(selected: Any, available: list[str]) -> list[str]:
    if not isinstance(selected, list) or not selected:
        raise GeoIPProviderError("At least one GeoIP category must be selected")
    if any(not isinstance(tag, str) or not _TAG_RE.fullmatch(tag) for tag in selected):
        raise GeoIPProviderError("Selected GeoIP categories contain an invalid tag")
    if len(selected) != len(set(selected)):
        raise GeoIPProviderError("Selected GeoIP categories contain duplicates")
    missing = sorted(set(selected) - set(available), key=str.casefold)
    if missing:
        raise GeoIPProviderError("Selected GeoIP categories are absent from the pinned database: " + ", ".join(missing))
    return list(selected)


def validate_provider_document(value: Any) -> dict[str, Any]:
    required = {"schema_version", "provider_id", "repository", "release", "edition", "asset", "sha256", "tags"}
    if not isinstance(value, dict) or set(value) != required:
        raise GeoIPProviderError("GeoIP provider document has an invalid schema")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise GeoIPProviderError("Unsupported GeoIP provider schema_version")
    provider_id = value["provider_id"]
    if not isinstance(provider_id, str) or provider_id not in {"xray-rules-dat", "custom"}:
        raise GeoIPProviderError("Unsupported GeoIP provider_id")
    repository = value["repository"]
    parsed = urlsplit(repository) if isinstance(repository, str) else None
    if (
        parsed is None or parsed.scheme != "https" or parsed.hostname != "github.com"
        or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment
        or not re.fullmatch(r"/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", parsed.path)
    ):
        raise GeoIPProviderError("GeoIP repository must be a public GitHub owner/repository URL")
    repository = "https://github.com" + parsed.path
    if provider_id == "xray-rules-dat" and repository != XRAY_RULES_REPOSITORY:
        raise GeoIPProviderError("Xray rules provider repository cannot be substituted")
    release = value["release"]
    edition = value["edition"]
    asset = value["asset"]
    if not isinstance(release, str) or not _RELEASE_RE.fullmatch(release):
        raise GeoIPProviderError("GeoIP release must be an immutable release tag")
    if not isinstance(edition, str) or edition not in {"lite", "full", "custom"}:
        raise GeoIPProviderError("GeoIP edition must be lite, full, or custom")
    if not isinstance(asset, str) or not _ASSET_RE.fullmatch(asset):
        raise GeoIPProviderError("GeoIP asset must be a .dat filename")
    if provider_id == "xray-rules-dat":
        if edition not in _BUILTIN_ASSETS or asset != _BUILTIN_ASSETS[edition]:
            raise GeoIPProviderError("Xray rules GeoIP edition and release asset do not match")
    elif edition != "custom":
        raise GeoIPProviderError("Custom GeoIP provider must use edition=custom")
    digest = value["sha256"]
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise GeoIPProviderError("GeoIP asset SHA-256 must be a full lowercase digest")
    tags = value["tags"]
    if not isinstance(tags, list) or not tags:
        raise GeoIPProviderError("At least one GeoIP category must be selected")
    if any(not isinstance(tag, str) or not _TAG_RE.fullmatch(tag) for tag in tags):
        raise GeoIPProviderError("GeoIP provider tags contain an invalid category")
    if len(tags) != len(set(tags)):
        raise GeoIPProviderError("GeoIP provider tags contain duplicates")
    return {
        "schema_version": 1, "provider_id": provider_id, "repository": repository,
        "release": release, "edition": edition, "asset": asset,
        "sha256": digest, "tags": list(tags),
    }


def validate_provider_artifact(document: dict[str, Any], raw: bytes) -> dict[str, Any]:
    config = validate_provider_document(document)
    inspection = inspect_geoip_database(raw)
    if inspection["sha256"] != config["sha256"]:
        raise GeoIPProviderError("Downloaded GeoIP database SHA-256 does not match the pinned provider config")
    validate_selected_tags(config["tags"], inspection["tags"])
    return {**inspection, "provider_id": config["provider_id"], "repository": config["repository"],
            "release": config["release"], "edition": config["edition"], "asset": config["asset"],
            "selected_tags": config["tags"]}


def _private_path(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise GeoIPProviderError(f"Symlink in GeoIP provider path: {component}")


def load_provider_config(path: str | Path = DEFAULT_PROVIDER_FILE) -> tuple[dict[str, Any] | None, str | None]:
    target = Path(path)
    _private_path(target)
    try:
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        raise GeoIPProviderError(f"Cannot open GeoIP provider config: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise GeoIPProviderError("GeoIP provider config must be a regular file with mode 0600")
        if info.st_size <= 0 or info.st_size > 64 * 1024:
            raise GeoIPProviderError("GeoIP provider config is empty or too large")
        chunks = []
        total = 0
        while True:
            block = os.read(fd, min(65536, 65537 - total))
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > 65536:
                raise GeoIPProviderError("GeoIP provider config exceeds 64 KiB")
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    try:
        import yaml
        parsed = yaml.safe_load(raw.decode("utf-8"))
    except Exception as exc:
        raise GeoIPProviderError(f"Cannot parse GeoIP provider config: {exc}") from exc
    return validate_provider_document(parsed), hashlib.sha256(raw).hexdigest()


def write_provider_config(document: dict[str, Any], *, path: str | Path = DEFAULT_PROVIDER_FILE) -> str:
    import yaml
    validated = validate_provider_document(document)
    target = Path(path).expanduser().absolute()
    _private_path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    raw = yaml.safe_dump(validated, allow_unicode=True, sort_keys=False).encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(target.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        os.chmod(target, 0o600)
        dir_fd = os.open(target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return hashlib.sha256(raw).hexdigest()



def _path_fingerprint(path: str | Path, *, limit: int) -> str | None:
    """Return a bounded SHA-256 for an absent or regular no-follow file."""
    target = Path(path).expanduser().absolute()
    _private_path(target)
    try:
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise GeoIPProviderError(f"Cannot inspect GeoIP plan path {target}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size < 0 or info.st_size > limit:
            raise GeoIPProviderError(f"GeoIP plan path is not a bounded regular file: {target}")
        digest = hashlib.sha256()
        total = 0
        while True:
            block = os.read(fd, min(1024 * 1024, limit + 1 - total))
            if not block:
                break
            total += len(block)
            if total > limit:
                raise GeoIPProviderError(f"GeoIP plan path exceeds its size limit: {target}")
            digest.update(block)
        if total != info.st_size:
            raise GeoIPProviderError(f"GeoIP plan path changed while being inspected: {target}")
        return digest.hexdigest()
    finally:
        os.close(fd)


def _canonical_plan_digest(plan: dict[str, Any]) -> str:
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    encoded = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_geoip_preview_plan(
    discovery: dict[str, Any],
    raw: bytes,
    selected_tags: list[str],
    *,
    config_path: str | Path = DEFAULT_PROVIDER_FILE,
    artifact_path: str | Path,
) -> dict[str, Any]:
    """Build a read-only, digest-bound plan; it never writes or activates an artifact."""
    if not isinstance(discovery, dict) or discovery.get("provider_id") != "xray-rules-dat":
        raise GeoIPProviderError("GeoIP preview requires a verified Xray release discovery result")
    edition = discovery.get("edition")
    asset = _BUILTIN_ASSETS.get(edition)
    release = discovery.get("release")
    if asset is None or not isinstance(release, str) or not _RELEASE_RE.fullmatch(release):
        raise GeoIPProviderError("GeoIP preview release metadata is invalid")
    asset_url = _validate_release_asset_url(discovery.get("asset_url"), release, asset)
    if discovery.get("asset") != asset:
        raise GeoIPProviderError("GeoIP preview asset does not match the selected edition")
    inspection = inspect_geoip_database(raw)
    if type(discovery.get("size_bytes")) is not int or discovery["size_bytes"] != len(raw):
        raise GeoIPProviderError("GeoIP preview database size does not match release metadata")
    if discovery.get("sha256") != inspection["sha256"]:
        raise GeoIPProviderError("GeoIP preview database SHA-256 does not match release metadata")
    if not isinstance(discovery.get("checksum_url"), str):
        raise GeoIPProviderError("GeoIP preview is missing the upstream checksum reference")
    checksum_url = _validate_release_asset_url(discovery["checksum_url"], release, asset + ".sha256sum")
    chosen = validate_selected_tags(selected_tags, inspection["tags"])
    document = validate_provider_document({
        "schema_version": 1,
        "provider_id": "xray-rules-dat",
        "repository": XRAY_RULES_REPOSITORY,
        "release": release,
        "edition": edition,
        "asset": asset,
        "sha256": inspection["sha256"],
        "tags": chosen,
    })
    import yaml
    candidate_config = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8")
    config_target = Path(config_path).expanduser().absolute()
    artifact_target = Path(artifact_path).expanduser().absolute()
    config, config_digest = load_provider_config(config_target)
    del config  # The digest is the concurrency token; no existing selection is mutated.
    plan = {
        "schema_version": 1,
        "operation": "geoip.provider.preview",
        "provider_id": "xray-rules-dat",
        "repository": XRAY_RULES_REPOSITORY,
        "release": release,
        "edition": edition,
        "asset": asset,
        "asset_url": asset_url,
        "checksum_url": checksum_url,
        "sha256": inspection["sha256"],
        "size_bytes": len(raw),
        "entry_count": inspection["entry_count"],
        "available_tags": inspection["tags"],
        "selected_tags": chosen,
        "config_path": str(config_target),
        "current_config_sha256": config_digest,
        "candidate_config_sha256": hashlib.sha256(candidate_config).hexdigest(),
        "artifact_path": str(artifact_target),
        "current_artifact_sha256": _path_fingerprint(artifact_target, limit=_MAX_DATABASE_BYTES),
        "artifact_sha256": inspection["sha256"],
    }
    plan["plan_sha256"] = _canonical_plan_digest(plan)
    return plan


def revalidate_geoip_preview_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """Verify plan integrity and reject config/artifact changes since preview."""
    if not isinstance(plan, dict) or plan.get("schema_version") != 1 or plan.get("operation") != "geoip.provider.preview":
        raise GeoIPProviderError("Unsupported GeoIP preview plan")
    if plan.get("plan_sha256") != _canonical_plan_digest(plan):
        raise GeoIPProviderError("GeoIP preview plan digest is invalid")
    config_path = plan.get("config_path")
    artifact_path = plan.get("artifact_path")
    if not isinstance(config_path, str) or not isinstance(artifact_path, str):
        raise GeoIPProviderError("GeoIP preview plan paths are invalid")
    _, config_digest = load_provider_config(config_path)
    if config_digest != plan.get("current_config_sha256"):
        raise GeoIPProviderError("GeoIP provider config changed after preview; rebuild the plan")
    artifact_digest = _path_fingerprint(artifact_path, limit=_MAX_DATABASE_BYTES)
    if artifact_digest != plan.get("current_artifact_sha256"):
        raise GeoIPProviderError("GeoIP artifact target changed after preview; rebuild the plan")
    return {
        "valid": True,
        "plan_sha256": plan["plan_sha256"],
        "config_unchanged": True,
        "artifact_target_unchanged": True,
    }

def provider_summary(path: str | Path = DEFAULT_PROVIDER_FILE) -> dict[str, Any]:
    config, digest = load_provider_config(path)
    if config is None:
        return {
            "provider_id": "xray-rules-dat", "repository": XRAY_RULES_REPOSITORY,
            "release": None, "edition": None, "asset": None, "sha256": None,
            "tags": None, "override_active": False,
        }
    return {**config, "config_sha256": digest, "override_active": True}


__all__ = [
    "DEFAULT_PROVIDER_FILE", "GeoIPProviderError", "XRAY_RULES_REPOSITORY",
    "build_geoip_preview_plan", "discover_xray_release", "download_xray_geoip", "inspect_geoip_database", "load_provider_config", "provider_summary", "revalidate_geoip_preview_plan",
    "validate_provider_artifact", "validate_provider_document",
    "validate_selected_tags", "write_provider_config",
]
