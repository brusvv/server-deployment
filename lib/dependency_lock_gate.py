#!/usr/bin/env python3
"""Read-only pre-install check for digest-bound Docker Compose image references."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import stat
import sys
from pathlib import Path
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


def detect_host_platform(
    os_release_path: str | os.PathLike[str] = "/etc/os-release",
    *,
    machine: str | None = None,
) -> dict[str, str]:
    """Read the actual OS identity and normalize the host CPU architecture."""
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = -1
    try:
        fd = os.open(os.fspath(os_release_path), flags)
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_size < 0
            or before.st_size > 64 * 1024
            or before.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            _fail("/etc/os-release must resolve to a bounded, non-writable regular file")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(8192, 64 * 1024 - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > 64 * 1024:
                _fail("/etc/os-release exceeds the 64 KiB limit")
            chunks.append(chunk)
        after = os.fstat(fd)
        before_sig = (
            before.st_dev, before.st_ino, before.st_mode, before.st_size,
            before.st_mtime_ns, before.st_ctime_ns,
        )
        after_sig = (
            after.st_dev, after.st_ino, after.st_mode, after.st_size,
            after.st_mtime_ns, after.st_ctime_ns,
        )
        if before_sig != after_sig:
            _fail("/etc/os-release changed while being read")
    except DependencyLockGateError:
        raise
    except OSError as exc:
        raise DependencyLockGateError(
            f"cannot read host OS identity: {type(exc).__name__}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)

    try:
        lines = b"".join(chunks).decode("utf-8", errors="strict").splitlines()
    except UnicodeDecodeError as exc:
        raise DependencyLockGateError("/etc/os-release is not valid UTF-8") from exc

    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, raw_value = line.partition("=")
        if not separator:
            _fail("/etc/os-release contains a malformed assignment")
        if key not in {"ID", "VERSION_ID"}:
            continue
        if key in values:
            _fail(f"/etc/os-release contains duplicate {key}")
        try:
            parsed = shlex.split(raw_value, comments=False, posix=True)
        except ValueError as exc:
            raise DependencyLockGateError(f"/etc/os-release has malformed {key}") from exc
        if len(parsed) != 1 or not parsed[0]:
            _fail(f"/etc/os-release has an empty or ambiguous {key}")
        values[key] = parsed[0]

    distribution = values.get("ID", "")
    release = values.get("VERSION_ID", "")
    if (
        re.fullmatch(r"[a-z0-9]+", distribution) is None
        or not release
        or len(release) > 64
        or not release.isprintable()
        or release != release.strip()
    ):
        _fail("/etc/os-release must provide canonical ID and VERSION_ID values")

    observed_machine = machine if machine is not None else platform.machine()
    architecture_aliases = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
    }
    architecture = architecture_aliases.get(observed_machine.lower())
    if architecture is None:
        _fail(f"unsupported host machine architecture: {observed_machine!r}")

    return {
        "distribution": distribution,
        "release": release,
        "architecture": architecture,
    }


def validate_compose_binding(
    lock_document: dict[str, Any],
    lock_raw: bytes,
    compose_raw: bytes,
    *,
    host_distribution: str | None = None,
    host_release: str | None = None,
    host_architecture: str | None = None,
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
    supplied_values = (host_distribution, host_release, host_architecture)
    if all(value is None for value in supplied_values):
        supplied_host = detect_host_platform()
    elif any(value is None for value in supplied_values):
        _fail("host platform test override must supply distribution, release and architecture together")
    else:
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
    args = parser.parse_args(argv)

    try:
        lock_document, lock_raw = load_lock_file_with_bytes(args.lock)
        compose_raw = sys.stdin.buffer.read(MAX_COMPOSE_BYTES + 1)
        result = validate_compose_binding(
            lock_document,
            lock_raw,
            compose_raw,
        )
    except (DependencyLockError, DependencyLockGateError) as exc:
        print(f"DEPENDENCY LOCK GATE BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
