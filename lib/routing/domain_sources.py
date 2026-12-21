#!/usr/bin/env python3
"""Validated runtime overrides for Client Whitelist domain sources.

The reviewed manifest in the repository stays immutable. Operator changes live
under /var/lib/server-deployment and are bound to generated-artifact provenance.
"""
from __future__ import annotations

import copy
from contextlib import nullcontext
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any

import yaml

from routing.client_whitelist_candidate import ordered_lock_lease
from routing.common.models import (
    DomainRule,
    NetworkRule,
    RoutingDataError,
    parse_rule_lines,
)

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_OVERRIDE_FILE = (
    DEFAULT_STATE_DIR / "routing" / "sources" / "client-whitelist-overrides.yaml"
)
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9!._-]{0,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_FILE_BYTES = 256 * 1024


class DomainSourceError(ValueError):
    """Invalid or unsafe operator-managed domain source configuration."""


class _UniqueSafeLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader: _UniqueSafeLoader, node, deep: bool = False):
    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            if key in mapping:
                raise DomainSourceError(f"duplicate YAML key: {key!r}")
        except TypeError as exc:
            raise DomainSourceError("YAML keys must be scalar/hashable") from exc
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping
)


def _string_list(value: Any, label: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise DomainSourceError(f"{label} must be a YAML list")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise DomainSourceError(f"{label}[{index}] must be a non-empty string")
        token = item.strip()
        if token != item:
            raise DomainSourceError(f"{label}[{index}] has leading/trailing whitespace")
        result.append(token)
    if not allow_empty and not result:
        raise DomainSourceError(f"{label} must not be empty")
    if len(result) != len(set(result)):
        raise DomainSourceError(f"{label} contains duplicate entries")
    return result


def parse_domain_source_document_text(raw: bytes | str) -> dict[str, Any]:
    """Parse editor YAML while rejecting duplicate keys."""
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        if not isinstance(text, str) or len(text.encode("utf-8")) > _MAX_FILE_BYTES:
            raise DomainSourceError("source override document exceeds 256 KiB")
        document = yaml.load(text, Loader=_UniqueSafeLoader)
    except DomainSourceError:
        raise
    except (UnicodeError, yaml.YAMLError) as exc:
        raise DomainSourceError(f"invalid source override YAML: {exc}") from exc
    return validate_domain_source_document(document)


def validate_domain_source_document(document: Any) -> dict[str, Any]:
    """Validate a complete source override document and normalize its structure."""
    if not isinstance(document, dict):
        raise DomainSourceError("source override document must be a YAML mapping")
    if set(document) != {"schema_version", "dlc", "client_whitelist"}:
        missing = {"schema_version", "dlc", "client_whitelist"} - set(document)
        unknown = set(document) - {"schema_version", "dlc", "client_whitelist"}
        details = []
        if missing:
            details.append("missing keys: " + ", ".join(sorted(missing)))
        if unknown:
            details.append("unknown keys: " + ", ".join(sorted(map(str, unknown))))
        raise DomainSourceError("invalid source override schema (" + "; ".join(details) + ")")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise DomainSourceError("schema_version must be integer 1")

    dlc = document["dlc"]
    client = document["client_whitelist"]
    if not isinstance(dlc, dict) or set(dlc) != {"tags"}:
        raise DomainSourceError("dlc must contain exactly the tags list")
    if not isinstance(client, dict) or set(client) != {"extra_domains", "extra_cidrs"}:
        raise DomainSourceError(
            "client_whitelist must contain exactly extra_domains and extra_cidrs"
        )

    tags = _string_list(dlc["tags"], "dlc.tags")
    if any(not _TAG_RE.fullmatch(tag) for tag in tags):
        raise DomainSourceError("dlc.tags contains an unsafe tag name")

    domains = _string_list(
        client["extra_domains"], "client_whitelist.extra_domains", allow_empty=True
    )
    try:
        parsed_domains = parse_rule_lines(
            domains, expected="domains", default_domain_kind="suffix",
            drop_shadowed_exact=False,
        )
    except RoutingDataError as exc:
        raise DomainSourceError(f"invalid client whitelist domain source: {exc}") from exc
    if len(parsed_domains) != len(domains):
        raise DomainSourceError(
            "client_whitelist.extra_domains contains duplicate or covered entries"
        )

    cidrs = _string_list(
        client["extra_cidrs"], "client_whitelist.extra_cidrs"
    )
    try:
        parsed_cidrs = parse_rule_lines(cidrs, expected="ipv4")
    except RoutingDataError as exc:
        raise DomainSourceError(f"invalid client whitelist IPv4 CIDR source: {exc}") from exc
    if len(parsed_cidrs) != len(cidrs):
        raise DomainSourceError("client_whitelist.extra_cidrs contains duplicate entries")

    return {
        "schema_version": 1,
        "dlc": {"tags": tags},
        "client_whitelist": {
            "extra_domains": domains,
            "extra_cidrs": cidrs,
        },
    }


def render_source_document(manifest: dict[str, Any]) -> dict[str, Any]:
    """Build the editable document from the manifest's current effective values."""
    return validate_domain_source_document({
        "schema_version": 1,
        "dlc": {"tags": list(manifest["dlc"]["tags"])},
        "client_whitelist": {
            "extra_domains": list(manifest["client_whitelist"]["extra_domains"]),
            "extra_cidrs": list(manifest["client_whitelist"]["extra_cidrs"]),
        },
    })


_READ_FROM_PATH = object()


def load_source_override(
    path: str | Path = DEFAULT_OVERRIDE_FILE, *, raw_content: bytes | None | object = _READ_FROM_PATH,
) -> tuple[dict[str, Any] | None, str | None]:
    """Load operator overrides and return their raw SHA-256; missing means use defaults."""
    source = Path(path)
    for component in (source, *source.parents):
        if component.is_symlink():
            raise DomainSourceError(f"symlink in domain source override path: {component}")
    if raw_content is _READ_FROM_PATH:
        try:
            parent_info = source.parent.stat()
            if stat.S_IMODE(parent_info.st_mode) & 0o077:
                raise DomainSourceError("domain source override directory must have mode 0700")
            descriptor = os.open(
                source,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
            )
        except FileNotFoundError:
            return None, None
        except DomainSourceError:
            raise
        except OSError as exc:
            raise DomainSourceError(f"cannot safely open domain source overrides: {exc}") from exc
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise DomainSourceError("domain source override must be a regular file")
            if stat.S_IMODE(info.st_mode) != 0o600:
                raise DomainSourceError("domain source override must have mode 0600")
            if info.st_size <= 0 or info.st_size > _MAX_FILE_BYTES:
                raise DomainSourceError("domain source override is empty or exceeds 256 KiB")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(descriptor, min(65536, _MAX_FILE_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > _MAX_FILE_BYTES:
                    raise DomainSourceError("domain source override exceeds 256 KiB")
            raw = b"".join(chunks)
        except DomainSourceError:
            raise
        except OSError as exc:
            raise DomainSourceError(f"cannot read domain source overrides: {exc}") from exc
        finally:
            os.close(descriptor)
    else:
        raw = raw_content
        if raw is None:
            return None, None
        if not isinstance(raw, bytes) or not raw or len(raw) > _MAX_FILE_BYTES:
            raise DomainSourceError("domain source override is empty or exceeds 256 KiB")
        try:
            info = source.stat(follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info is not None and (
            not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise DomainSourceError("domain source override must be a regular file with mode 0600")
        try:
            parent_info = source.parent.stat()
        except FileNotFoundError:
            parent_info = None
        if parent_info is not None and stat.S_IMODE(parent_info.st_mode) & 0o077:
            raise DomainSourceError("domain source override directory must have mode 0700")
    try:
        parsed = yaml.load(raw.decode("utf-8"), Loader=_UniqueSafeLoader)
    except DomainSourceError:
        raise
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise DomainSourceError(f"cannot read domain source overrides: {exc}") from exc
    document = validate_domain_source_document(parsed)
    return document, hashlib.sha256(raw).hexdigest()


def apply_source_document(
    manifest: dict[str, Any],
    overrides: dict[str, Any],
    *,
    digest: str | None,
    path: str | Path = DEFAULT_OVERRIDE_FILE,
) -> dict[str, Any]:
    """Return a copy of the base manifest with a validated operator document overlaid."""
    document = validate_domain_source_document(overrides)
    effective = copy.deepcopy(manifest)
    effective["dlc"]["tags"] = list(document["dlc"]["tags"])
    effective["client_whitelist"]["extra_domains"] = list(
        document["client_whitelist"]["extra_domains"]
    )
    effective["client_whitelist"]["extra_cidrs"] = list(
        document["client_whitelist"]["extra_cidrs"]
    )
    if digest is not None:
        if not _SHA256_RE.fullmatch(digest):
            raise DomainSourceError("operator source override SHA-256 is invalid")
        effective["_source_overrides_sha256"] = digest
        effective["_source_overrides_path"] = str(Path(path))
    return effective


def apply_source_override(
    manifest: dict[str, Any],
    *,
    path: str | Path = DEFAULT_OVERRIDE_FILE,
    raw_content: bytes | None | object = _READ_FROM_PATH,
) -> dict[str, Any]:
    """Return a copy of the base manifest with operator values overlaid."""
    overrides, digest = load_source_override(path, raw_content=raw_content)
    if overrides is None:
        return copy.deepcopy(manifest)
    return apply_source_document(manifest, overrides, digest=digest, path=path)


def write_source_override(
    document: dict[str, Any],
    *,
    path: str | Path = DEFAULT_OVERRIDE_FILE,
    lock_held: bool = False,
) -> str:
    """Write only staged/custom overrides; active override needs a reviewed action plan."""
    target = Path(path).expanduser().absolute()
    if target == Path(DEFAULT_OVERRIDE_FILE).expanduser().absolute():
        raise DomainSourceError(
            "active Client Whitelist source override must be changed through "
            "protection_manager.save_domain_source_overrides and its reviewed ActionPlan"
        )
    return _write_source_override_locked(document, path=target, lock_held=lock_held)


def _write_source_override_locked(
    document: dict[str, Any],
    *,
    path: str | Path = DEFAULT_OVERRIDE_FILE,
    lock_held: bool = False,
) -> str:
    """Internal writer used only while save_domain_source_overrides holds the plan lock."""
    validated = validate_domain_source_document(document)
    target = Path(path).expanduser().absolute()
    for component in (target, *target.parents):
        if component.is_symlink():
            raise DomainSourceError(f"symlink in domain source output path: {component}")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    content = yaml.safe_dump(
        validated,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).encode("utf-8")
    lock_path = parent / ".client-whitelist-overrides.lock"
    lock_context = nullcontext() if lock_held else ordered_lock_lease((lock_path,))
    with lock_context:
        descriptor, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(parent))
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            final_info = target.stat()
            if (
                target.read_bytes() != content
                or not stat.S_ISREG(final_info.st_mode)
                or stat.S_IMODE(final_info.st_mode) != 0o600
            ):
                raise DomainSourceError("domain source override failed final read-back or permission verification")
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    return hashlib.sha256(content).hexdigest()
