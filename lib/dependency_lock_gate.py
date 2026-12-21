#!/usr/bin/env python3
"""Read-only pre-install check for digest-bound Docker Compose image references."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from typing import Any

from dependency_lock import (
    DependencyLockError,
    canonical_bytes,
    load_lock_file_with_bytes,
    validate_lock,
)

MAX_COMPOSE_BYTES = 8 * 1024 * 1024
DIGEST_REFERENCE_RE = re.compile(r"^[a-z0-9][a-z0-9./:-]*@sha256:[0-9a-f]{64}$")


class DependencyLockGateError(ValueError):
    """The rendered Compose model is not fully bound to the dependency lock."""


def _fail(message: str) -> None:
    raise DependencyLockGateError(message)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"Compose JSON contains duplicate object key: {key}")
        result[key] = value
    return result


def _parse_compose(raw: bytes) -> dict[str, Any]:
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_COMPOSE_BYTES:
        _fail(f"Compose JSON must be non-empty and at most {MAX_COMPOSE_BYTES} bytes")
    try:
        value = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DependencyLockGateError("Compose config is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        _fail("Compose config root must be an object")
    return value


def validate_compose_binding(
    lock_document: dict[str, Any],
    lock_raw: bytes,
    compose_raw: bytes,
    *,
    host_distribution: str,
    host_release: str,
    host_architecture: str,
) -> dict[str, Any]:
    """Require every rendered service image to match an immutable lock entry."""
    try:
        validate_lock(lock_document)
        canonical_lock = canonical_bytes(lock_document)
    except DependencyLockError as exc:
        raise DependencyLockGateError(f"dependency lock is invalid: {exc}") from exc

    if not isinstance(lock_raw, bytes) or lock_raw != canonical_lock:
        _fail("dependency lock bytes are not the canonical bytes validated by the producer")

    platform = lock_document["platform"]
    expected_host = {
        "distribution": platform["distribution"],
        "release": platform["release"],
        "architecture": platform["architecture"],
    }
    supplied_host = {
        "distribution": host_distribution,
        "release": host_release,
        "architecture": host_architecture,
    }
    if any(
        not isinstance(value, str) or not value or value != value.strip()
        for value in supplied_host.values()
    ):
        _fail("host platform values must be non-empty, unpadded strings")
    if (
        host_distribution != host_distribution.lower()
        or host_architecture != host_architecture.lower()
    ):
        _fail("host distribution and architecture must use canonical lower-case identifiers")
    if supplied_host != expected_host:
        _fail("host distribution/release/architecture do not match the dependency lock platform")

    compose = _parse_compose(compose_raw)
    services = compose.get("services")
    if not isinstance(services, dict) or not services:
        _fail("rendered Compose config must contain a non-empty services object")

    locked_images = {
        item["resolved"]["reference"]
        for item in lock_document["dependencies"]
        if item["kind"] == "oci-image"
    }
    if not locked_images:
        _fail("dependency lock contains no OCI image entries")

    service_images: list[dict[str, str]] = []
    for service_name in sorted(services):
        service = services[service_name]
        if not isinstance(service_name, str) or not service_name:
            _fail("Compose service names must be non-empty strings")
        if not isinstance(service, dict):
            _fail(f"Compose service {service_name!r} must be an object")

        if "build" in service and service["build"] not in (None, False, ""):
            _fail(
                f"Compose service {service_name!r} has a build context; "
                "build inputs are not represented by this dependency lock"
            )

        image = service.get("image")
        if not isinstance(image, str) or not image:
            _fail(f"Compose service {service_name!r} must declare an image")
        if DIGEST_REFERENCE_RE.fullmatch(image) is None:
            _fail(f"Compose service {service_name!r} image is not repository@sha256:digest")
        if image not in locked_images:
            _fail(f"Compose service {service_name!r} references an image absent from the dependency lock")

        if "platform" in service:
            service_platform = service["platform"]
            expected = f"linux/{platform['architecture']}"
            if not isinstance(service_platform, str) or service_platform != expected:
                _fail(
                    f"Compose service {service_name!r} platform must equal {expected!r} "
                    "when explicitly set"
                )

        if service.get("pull_policy") == "build":
            _fail(f"Compose service {service_name!r} uses pull_policy=build")

        service_images.append({"service": service_name, "image": image})

    return {
        "status": "READY",
        "lock_sha256": hashlib.sha256(lock_raw).hexdigest(),
        "compose_sha256": hashlib.sha256(compose_raw).hexdigest(),
        "platform": expected_host,
        "service_count": len(service_images),
        "locked_oci_reference_count": len(locked_images),
        "services": service_images,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fail-closed, read-only gate for rendered Compose image digest binding."
    )
    parser.add_argument("--lock", required=True, help="canonical dependency lock file")
    parser.add_argument("--host-distribution", required=True)
    parser.add_argument("--host-release", required=True)
    parser.add_argument("--host-architecture", required=True)
    args = parser.parse_args(argv)

    try:
        lock_document, lock_raw = load_lock_file_with_bytes(args.lock)
        compose_raw = sys.stdin.buffer.read(MAX_COMPOSE_BYTES + 1)
        result = validate_compose_binding(
            lock_document,
            lock_raw,
            compose_raw,
            host_distribution=args.host_distribution,
            host_release=args.host_release,
            host_architecture=args.host_architecture,
        )
    except (DependencyLockError, DependencyLockGateError) as exc:
        print(f"DEPENDENCY LOCK GATE BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
