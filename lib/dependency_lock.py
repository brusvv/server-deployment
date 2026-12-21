#!/usr/bin/env python3
"""Fail-closed, read-only validator for immutable dependency lock manifests.

This module does not resolve, download, install, or mutate dependencies.
It validates evidence already resolved by a separately reviewed producer.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import stat
import sys
import urllib.parse
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MANIFEST_TYPE = "server-deployment-dependency-lock"
MAX_LOCK_BYTES = 1024 * 1024
POLICIES = {"latest", "pinned", "custom"}
KINDS = {"oci-image", "git-source", "release-archive", "apt-package"}

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,127}$")
IMAGE_RE = re.compile(
    r"^(?:(?:[a-z0-9.-]+(?::[0-9]{1,5})?)/)?"
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*$"
)
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
GIT_OBJECT_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
ARCH_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class DependencyLockError(ValueError):
    """Raised when a dependency lock is malformed or not immutable."""


def _fail(message: str) -> None:
    raise DependencyLockError(message)


def _exact_keys(value: Any, expected: set[str], context: str) -> None:
    if not isinstance(value, dict):
        _fail(f"{context} must be an object")
    actual = set(value)
    missing = expected - actual
    extra = actual - expected
    if missing:
        _fail(f"{context} is missing keys: {', '.join(sorted(missing))}")
    if extra:
        _fail(f"{context} has unsupported keys: {', '.join(sorted(extra))}")


def _text(value: Any, context: str, *, maximum: int = 512) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        _fail(f"{context} must be a non-empty string of at most {maximum} characters")
    if not value.isprintable() or value != value.strip():
        _fail(f"{context} contains whitespace padding or non-printable characters")
    return value


def _https_url(value: Any, context: str) -> str:
    value = _text(value, context, maximum=2048)
    try:
        parsed = urllib.parse.urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        _fail(f"{context} is not a valid HTTPS URL: {exc}")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        _fail(f"{context} must be HTTPS without credentials or a fragment")
    return value


def _sha256(value: Any, context: str) -> str:
    value = _text(value, context, maximum=71)
    if SHA256_RE.fullmatch(value) is None:
        _fail(f"{context} must be sha256 followed by exactly 64 lowercase hex characters")
    return value


def _git_object(value: Any, context: str) -> str:
    value = _text(value, context, maximum=64)
    if GIT_OBJECT_RE.fullmatch(value) is None:
        _fail(f"{context} must be a 40- or 64-character lowercase Git object id")
    return value


def _version(value: Any, context: str) -> str:
    value = _text(value, context, maximum=128)
    if any(ch in value for ch in ("\n", "\r", "\t", "/", "\\", "@")):
        _fail(f"{context} contains an invalid version delimiter")
    return value


def _check_pinned_request(policy: str, requested: str, resolved_version: str, context: str) -> None:
    if policy == "pinned" and requested != resolved_version:
        _fail(f"{context}: pinned selection must equal the resolved version")


def _validate_dependency(item: Any, index: int) -> str:
    context = f"dependencies[{index}]"
    _exact_keys(item, {"id", "kind", "selection", "resolved"}, context)

    dependency_id = _text(item["id"], f"{context}.id", maximum=128)
    if ID_RE.fullmatch(dependency_id) is None or ".." in dependency_id or "//" in dependency_id:
        _fail(f"{context}.id is not a canonical lower-case dependency identifier")

    kind = _text(item["kind"], f"{context}.kind", maximum=32)
    if kind not in KINDS:
        _fail(f"{context}.kind is unsupported: {kind}")

    selection = item["selection"]
    _exact_keys(selection, {"policy", "requested"}, f"{context}.selection")
    policy = _text(selection["policy"], f"{context}.selection.policy", maximum=16)
    if policy not in POLICIES:
        _fail(f"{context}.selection.policy must be latest, pinned, or custom")
    requested = _text(selection["requested"], f"{context}.selection.requested", maximum=256)

    resolved = item["resolved"]
    if kind == "oci-image":
        _exact_keys(
            resolved,
            {"repository", "version", "digest", "reference", "architecture"},
            f"{context}.resolved",
        )
        repository = _text(resolved["repository"], f"{context}.resolved.repository", maximum=512)
        if IMAGE_RE.fullmatch(repository) is None:
            _fail(f"{context}.resolved.repository must be a lower-case OCI repository without a tag")
        version = _version(resolved["version"], f"{context}.resolved.version")
        digest = _sha256(resolved["digest"], f"{context}.resolved.digest")
        reference = _text(resolved["reference"], f"{context}.resolved.reference", maximum=1024)
        image_architecture = _text(
            resolved["architecture"], f"{context}.resolved.architecture", maximum=32
        )
        if ARCH_RE.fullmatch(image_architecture) is None:
            _fail(f"{context}.resolved.architecture is invalid")
        if reference != f"{repository}@{digest}":
            _fail(f"{context}.resolved.reference must be repository@digest; mutable tags are not lockable")
        _check_pinned_request(policy, requested, version, context)

    elif kind == "git-source":
        _exact_keys(
            resolved,
            {"repository", "version", "commit", "tree"},
            f"{context}.resolved",
        )
        _https_url(resolved["repository"], f"{context}.resolved.repository")
        version = _version(resolved["version"], f"{context}.resolved.version")
        _git_object(resolved["commit"], f"{context}.resolved.commit")
        _git_object(resolved["tree"], f"{context}.resolved.tree")
        _check_pinned_request(policy, requested, version, context)

    elif kind == "release-archive":
        _exact_keys(
            resolved,
            {"repository", "version", "tag", "asset", "source_commit", "sha256"},
            f"{context}.resolved",
        )
        _https_url(resolved["repository"], f"{context}.resolved.repository")
        version = _version(resolved["version"], f"{context}.resolved.version")
        tag = _text(resolved["tag"], f"{context}.resolved.tag", maximum=128)
        asset = _text(resolved["asset"], f"{context}.resolved.asset", maximum=255)
        if asset in {".", ".."} or "/" in asset or "\\" in asset:
            _fail(f"{context}.resolved.asset must be a single safe filename")
        _git_object(resolved["source_commit"], f"{context}.resolved.source_commit")
        _sha256(resolved["sha256"], f"{context}.resolved.sha256")
        if policy == "pinned" and requested not in {version, tag}:
            _fail(f"{context}: pinned archive request must equal its version or tag")

    elif kind == "apt-package":
        _exact_keys(
            resolved,
            {"name", "version", "architecture", "repository", "snapshot_id", "index_sha256"},
            f"{context}.resolved",
        )
        name = _text(resolved["name"], f"{context}.resolved.name", maximum=128)
        if re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", name) is None:
            _fail(f"{context}.resolved.name is not a valid lower-case package name")
        version = _version(resolved["version"], f"{context}.resolved.version")
        architecture = _text(resolved["architecture"], f"{context}.resolved.architecture", maximum=32)
        if ARCH_RE.fullmatch(architecture) is None:
            _fail(f"{context}.resolved.architecture is invalid")
        _https_url(resolved["repository"], f"{context}.resolved.repository")
        snapshot_id = _text(resolved["snapshot_id"], f"{context}.resolved.snapshot_id", maximum=255)
        _sha256(resolved["index_sha256"], f"{context}.resolved.index_sha256")
        _check_pinned_request(policy, requested, version, context)

    return dependency_id


def validate_lock(document: Any) -> dict[str, Any]:
    """Validate a parsed lock document and return it unchanged."""
    _exact_keys(
        document,
        {"schema_version", "manifest_type", "created_at", "platform", "dependencies"},
        "lock",
    )
    if type(document["schema_version"]) is not int or document["schema_version"] != SCHEMA_VERSION:
        _fail(f"unsupported schema_version; expected {SCHEMA_VERSION}")
    if document["manifest_type"] != MANIFEST_TYPE:
        _fail(f"manifest_type must be {MANIFEST_TYPE!r}")

    created_at = _text(document["created_at"], "created_at", maximum=40)
    if not created_at.endswith("Z"):
        _fail("created_at must be an explicit UTC timestamp ending in Z")
    try:
        parsed_time = dt.datetime.fromisoformat(created_at[:-1] + "+00:00")
    except ValueError:
        _fail("created_at must be a valid ISO-8601 UTC timestamp")
    if parsed_time.utcoffset() != dt.timedelta(0):
        _fail("created_at must use UTC")

    platform = document["platform"]
    _exact_keys(platform, {"distribution", "release", "architecture"}, "platform")
    distribution = _text(platform["distribution"], "platform.distribution", maximum=64).lower()
    release = _text(platform["release"], "platform.release", maximum=64)
    architecture = _text(platform["architecture"], "platform.architecture", maximum=32)
    if distribution != platform["distribution"] or ARCH_RE.fullmatch(architecture) is None:
        _fail("platform distribution and architecture must use canonical lower-case identifiers")
    if any(ch in release for ch in ("\n", "\r", "\t", "/", "\\")):
        _fail("platform.release is invalid")

    dependencies = document["dependencies"]
    if not isinstance(dependencies, list) or not dependencies:
        _fail("dependencies must be a non-empty array")
    seen: set[str] = set()
    previous = ""
    for index, item in enumerate(dependencies):
        dependency_id = _validate_dependency(item, index)
        if item["kind"] == "oci-image" and item["resolved"]["architecture"] != architecture:
            _fail(
                f"dependencies[{index}].resolved.architecture must match platform.architecture"
            )
        if (
            item["kind"] == "apt-package"
            and item["resolved"]["architecture"] not in {architecture, "all"}
        ):
            _fail(
                f"dependencies[{index}].resolved.architecture must match platform.architecture or be all"
            )
        if dependency_id in seen:
            _fail(f"duplicate dependency id: {dependency_id}")
        if dependency_id <= previous:
            _fail("dependencies must be sorted by id for deterministic lock output")
        seen.add(dependency_id)
        previous = dependency_id
    return document


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def load_lock_file(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read a bounded regular file without following a final-component symlink."""
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        raise DependencyLockError(f"cannot safely open dependency lock: {exc}") from exc
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode):
            _fail("dependency lock must be a regular file")
        if metadata.st_size > MAX_LOCK_BYTES:
            _fail(f"dependency lock exceeds {MAX_LOCK_BYTES} bytes")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_LOCK_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_LOCK_BYTES:
                _fail(f"dependency lock exceeds {MAX_LOCK_BYTES} bytes")
        raw = b"".join(chunks)
    finally:
        os.close(fd)

    try:
        text = raw.decode("utf-8", errors="strict")
        document = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DependencyLockError(f"dependency lock is not valid UTF-8 JSON: {exc}") from exc
    return validate_lock(document)


def canonical_bytes(document: dict[str, Any]) -> bytes:
    """Return canonical JSON bytes suitable for hashing and provenance records."""
    validate_lock(document)
    return json.dumps(
        document,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock_file", type=Path, help="dependency lock JSON to validate")
    parser.add_argument("--sha256", action="store_true", help="print the canonical lock SHA-256")
    args = parser.parse_args(argv)
    try:
        document = load_lock_file(args.lock_file)
        if args.sha256:
            print(hashlib.sha256(canonical_bytes(document)).hexdigest())
        else:
            print(f"Dependency lock valid: {len(document['dependencies'])} immutable entries.")
    except DependencyLockError as exc:
        print(f"DEPENDENCY LOCK ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
