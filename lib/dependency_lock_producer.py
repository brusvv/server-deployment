#!/usr/bin/env python3
"""Build and atomically publish one immutable dependency lock from resolved entries.

The producer deliberately does not resolve mutable references. OCI, Git,
release-archive and APT resolvers must supply already-resolved immutable
records; this module validates the complete set and publishes it as one lock.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path
from typing import Any

from dependency_lock import (
    MAX_LOCK_BYTES,
    DependencyLockError,
    canonical_bytes,
    validate_lock,
)

MAX_BUNDLE_BYTES = MAX_LOCK_BYTES
BASENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
LOCK_MODE = 0o600


class DependencyLockProducerError(RuntimeError):
    """The bundle or publication target is unsafe or invalid."""


class PublicationConflictError(DependencyLockProducerError):
    """The destination state differs from the caller's expected state."""


class PublicationUncertainError(DependencyLockProducerError):
    """The rename happened but durable publication/read-back was not proven."""


def _fail(message: str) -> None:
    raise DependencyLockProducerError(message)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"JSON document contains duplicate object key: {key}")
        result[key] = value
    return result


def _decode_json_object(raw: bytes, context: str) -> dict[str, Any]:
    try:
        value = json.loads(
            raw.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DependencyLockProducerError(f"{context}: input is not valid UTF-8 JSON") from exc
    if not isinstance(value, dict):
        _fail(f"{context}: root JSON value must be an object")
    return value


def _stat_signature(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read_fd_bounded(fd: int, maximum: int, context: str) -> bytes:
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode):
        _fail(f"{context}: input must be a regular file")
    if before.st_nlink != 1:
        _fail(f"{context}: hard-linked input is not accepted")
    if before.st_uid != os.geteuid():
        _fail(f"{context}: input must be owned by the effective user")
    if before.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        _fail(f"{context}: group/world-writable input is not accepted")
    if before.st_size < 0 or before.st_size > maximum:
        _fail(f"{context}: input exceeds the {maximum}-byte limit")

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, min(65536, maximum - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > maximum:
            _fail(f"{context}: input exceeds the {maximum}-byte limit")
        chunks.append(chunk)

    after = os.fstat(fd)
    if _stat_signature(before) != _stat_signature(after):
        _fail(f"{context}: input changed while being read")
    return b"".join(chunks)


def _open_parent_directory(path: str | os.PathLike[str]) -> tuple[int, str]:
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw.startswith("/") or raw.endswith("/"):
        _fail("path must be absolute and include a filename")
    raw_parts = raw.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts[1:-1]):
        _fail("path contains an empty, dot or parent-traversal component")
    name = raw_parts[-1]
    if BASENAME_RE.fullmatch(name) is None:
        _fail("filename must be a canonical basename of at most 128 characters")

    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory_fd = os.open("/", flags | nofollow)
    try:
        for component in raw_parts[1:-1]:
            next_fd = os.open(component, flags | nofollow, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        info = os.fstat(directory_fd)
        if not stat.S_ISDIR(info.st_mode):
            _fail("parent path is not a directory")
        if info.st_uid != os.geteuid():
            _fail("parent directory must be owned by the effective user")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            _fail("parent directory must not be group/world writable")
        return directory_fd, name
    except OSError as exc:
        os.close(directory_fd)
        raise DependencyLockProducerError(
            f"parent directory path cannot be opened safely: {type(exc).__name__}"
        ) from exc
    except Exception:
        os.close(directory_fd)
        raise


def load_resolution_bundle(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Read a bounded private bundle without following its path components."""
    directory_fd, name = _open_parent_directory(path)
    file_fd = -1
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        file_fd = os.open(name, flags, dir_fd=directory_fd)
        raw = _read_fd_bounded(file_fd, MAX_BUNDLE_BYTES, "resolution bundle")
    except OSError as exc:
        raise DependencyLockProducerError(
            f"resolution bundle cannot be opened safely: {type(exc).__name__}"
        ) from exc
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        os.close(directory_fd)

    bundle = _decode_json_object(raw, "resolution bundle")
    required = {"created_at", "platform", "dependencies"}
    if set(bundle) != required:
        _fail("resolution bundle must contain exactly created_at, platform and dependencies")
    if not isinstance(bundle["platform"], dict):
        _fail("resolution bundle platform must be an object")
    if not isinstance(bundle["dependencies"], list) or not bundle["dependencies"]:
        _fail("resolution bundle dependencies must be a non-empty array")

    document = {
        "schema_version": 1,
        "manifest_type": "server-deployment-dependency-lock",
        "created_at": bundle["created_at"],
        "platform": bundle["platform"],
        "dependencies": sorted(
            bundle["dependencies"],
            key=lambda item: item.get("id", "") if isinstance(item, dict) else "",
        ),
    }
    try:
        validate_lock(document)
    except DependencyLockError as exc:
        raise DependencyLockProducerError(f"resolved dependency set is invalid: {exc}") from exc
    return document


def build_lock_bytes(document: dict[str, Any]) -> bytes:
    try:
        validate_lock(document)
        payload = canonical_bytes(document)
    except DependencyLockError as exc:
        raise DependencyLockProducerError(f"dependency lock is invalid: {exc}") from exc
    if len(payload) > MAX_LOCK_BYTES:
        _fail(f"dependency lock exceeds the {MAX_LOCK_BYTES}-byte limit")
    return payload


def _read_regular_at(
    directory_fd: int,
    name: str,
    *,
    maximum: int,
    context: str,
    require_private: bool,
) -> tuple[bytes, os.stat_result]:
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(name, flags, dir_fd=directory_fd)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            _fail(f"{context}: target must be a single-link regular file")
        if before.st_uid != os.geteuid():
            _fail(f"{context}: target must be owned by the effective user")
        if require_private and stat.S_IMODE(before.st_mode) != LOCK_MODE:
            _fail(f"{context}: target must have mode 0600")
        if before.st_size < 0 or before.st_size > maximum:
            _fail(f"{context}: target exceeds the {maximum}-byte limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, maximum - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > maximum:
                _fail(f"{context}: target exceeds the {maximum}-byte limit")
            chunks.append(chunk)
        after = os.fstat(fd)
        if _stat_signature(before) != _stat_signature(after):
            _fail(f"{context}: target changed while being read")
        named = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (named.st_dev, named.st_ino) != (after.st_dev, after.st_ino):
            _fail(f"{context}: directory entry changed while being read")
        return b"".join(chunks), after
    finally:
        os.close(fd)


def _validate_existing_lock(raw: bytes) -> None:
    document = _decode_json_object(raw, "existing dependency lock")
    try:
        validate_lock(document)
        canonical = canonical_bytes(document)
    except DependencyLockError as exc:
        raise DependencyLockProducerError(f"existing dependency lock is invalid: {exc}") from exc
    if canonical != raw:
        _fail("existing dependency lock is not in canonical serialization")


def _open_publication_lock(directory_fd: int, name: str) -> int:
    lock_name = f".{name}.lock"
    flags = (
        os.O_RDWR
        | os.O_CREAT
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(lock_name, flags, LOCK_MODE, dir_fd=directory_fd)
    except OSError as exc:
        raise DependencyLockProducerError(
            f"publication lock cannot be opened safely: {type(exc).__name__}"
        ) from exc
    try:
        info = os.fstat(fd)
        named = os.stat(lock_name, dir_fd=directory_fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != LOCK_MODE
            or (named.st_dev, named.st_ino) != (info.st_dev, info.st_ino)
        ):
            _fail("publication lock is not a private, single-link file owned by the effective user")
        fcntl.flock(fd, fcntl.LOCK_EX)
        named_after = os.stat(lock_name, dir_fd=directory_fd, follow_symlinks=False)
        if (named_after.st_dev, named_after.st_ino) != (info.st_dev, info.st_ino):
            _fail("publication lock directory entry changed while acquiring the lock")
        return fd
    except Exception:
        os.close(fd)
        raise


def _safe_unlink_temp(directory_fd: int, name: str, expected: os.stat_result) -> None:
    try:
        named = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if (
        named.st_dev == expected.st_dev
        and named.st_ino == expected.st_ino
        and stat.S_ISREG(named.st_mode)
        and named.st_nlink == 1
        and named.st_uid == os.geteuid()
    ):
        os.unlink(name, dir_fd=directory_fd)


def publish_lock(
    payload: bytes,
    output_path: str | os.PathLike[str],
    *,
    expected_current_sha256: str | None = None,
) -> dict[str, Any]:
    """Atomically publish canonical lock bytes with serialized SHA-256 CAS.

    With no expected hash, publication is create-only. Updating an existing
    lock requires the exact SHA-256 of its canonical current bytes. If rename
    succeeds but directory fsync or read-back fails, PublicationUncertainError
    is raised and the published path is intentionally left untouched.
    """
    if not isinstance(payload, bytes) or not payload or len(payload) > MAX_LOCK_BYTES:
        _fail("lock payload must be non-empty bytes within the lock size limit")
    _validate_existing_lock(payload)
    new_sha = hashlib.sha256(payload).hexdigest()
    if expected_current_sha256 is not None and SHA256_RE.fullmatch(expected_current_sha256) is None:
        _fail("expected current SHA-256 must be 64 lowercase hexadecimal characters")

    directory_fd, name = _open_parent_directory(output_path)
    lock_fd = -1
    temp_fd = -1
    temp_name: str | None = None
    temp_info: os.stat_result | None = None
    renamed = False
    previous_sha: str | None = None
    try:
        lock_fd = _open_publication_lock(directory_fd, name)

        try:
            existing, _ = _read_regular_at(
                directory_fd,
                name,
                maximum=MAX_LOCK_BYTES,
                context="existing dependency lock",
                require_private=True,
            )
        except FileNotFoundError:
            existing = None

        if existing is None:
            if expected_current_sha256 is not None:
                raise PublicationConflictError(
                    "expected an existing dependency lock, but destination is absent"
                )
        else:
            _validate_existing_lock(existing)
            previous_sha = hashlib.sha256(existing).hexdigest()
            if expected_current_sha256 is None:
                raise PublicationConflictError(
                    "destination already exists; provide its exact SHA-256 for compare-and-swap"
                )
            if previous_sha != expected_current_sha256:
                raise PublicationConflictError(
                    "destination SHA-256 changed; compare-and-swap rejected the update"
                )

        temp_name = f".{name}.tmp.{os.getpid()}.{secrets.token_hex(8)}"
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        temp_fd = os.open(temp_name, flags, LOCK_MODE, dir_fd=directory_fd)
        temp_info = os.fstat(temp_fd)
        if (
            not stat.S_ISREG(temp_info.st_mode)
            or temp_info.st_nlink != 1
            or temp_info.st_uid != os.geteuid()
            or stat.S_IMODE(temp_info.st_mode) != LOCK_MODE
        ):
            _fail("temporary lock file has unexpected identity or permissions")

        view = memoryview(payload)
        written = 0
        while written < len(view):
            amount = os.write(temp_fd, view[written:])
            if amount <= 0:
                _fail("temporary lock write made no forward progress")
            written += amount
        os.fsync(temp_fd)

        temp_named = os.stat(temp_name, dir_fd=directory_fd, follow_symlinks=False)
        temp_after = os.fstat(temp_fd)
        identity_before = (
            temp_info.st_dev, temp_info.st_ino, temp_info.st_uid,
            stat.S_IMODE(temp_info.st_mode), temp_info.st_nlink,
        )
        identity_after = (
            temp_after.st_dev, temp_after.st_ino, temp_after.st_uid,
            stat.S_IMODE(temp_after.st_mode), temp_after.st_nlink,
        )
        if (
            (temp_named.st_dev, temp_named.st_ino) != (temp_after.st_dev, temp_after.st_ino)
            or identity_before != identity_after
        ):
            _fail("temporary lock identity changed before publication")

        os.close(temp_fd)
        temp_fd = -1
        os.replace(
            temp_name,
            name,
            src_dir_fd=directory_fd,
            dst_dir_fd=directory_fd,
        )
        renamed = True
        temp_name = None

        try:
            os.fsync(directory_fd)
        except OSError as exc:
            raise PublicationUncertainError(
                "lock rename completed but parent-directory fsync failed; preserve the file and reconcile its SHA-256"
            ) from exc

        try:
            readback, _ = _read_regular_at(
                directory_fd,
                name,
                maximum=MAX_LOCK_BYTES,
                context="published dependency lock read-back",
                require_private=True,
            )
            _validate_existing_lock(readback)
        except Exception as exc:
            raise PublicationUncertainError(
                "lock rename completed but safe read-back failed; preserve the file and reconcile its SHA-256"
            ) from exc
        if readback != payload:
            raise PublicationUncertainError(
                "lock rename completed but read-back bytes differ; preserve the file and reconcile manually"
            )

        return {
            "status": "PUBLISHED",
            "path": os.fspath(output_path),
            "sha256": new_sha,
            "bytes": len(payload),
            "previous_sha256": previous_sha,
        }
    except (DependencyLockProducerError, PublicationConflictError, PublicationUncertainError):
        raise
    except OSError as exc:
        if renamed:
            raise PublicationUncertainError(
                f"lock rename completed but post-publication I/O failed ({type(exc).__name__}); preserve and reconcile"
            ) from exc
        raise DependencyLockProducerError(
            f"dependency lock publication failed before rename: {type(exc).__name__}"
        ) from exc
    finally:
        if temp_fd >= 0:
            os.close(temp_fd)
        if temp_name is not None and temp_info is not None:
            _safe_unlink_temp(directory_fd, temp_name, temp_info)
        if lock_fd >= 0:
            os.close(lock_fd)
        os.close(directory_fd)


def produce_lock(
    bundle_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    *,
    expected_current_sha256: str | None = None,
) -> dict[str, Any]:
    document = load_resolution_bundle(bundle_path)
    payload = build_lock_bytes(document)
    return publish_lock(
        payload,
        output_path,
        expected_current_sha256=expected_current_sha256,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", required=True, help="private JSON bundle containing already-resolved dependency entries")
    parser.add_argument("--output", required=True, help="absolute lock path in a private, owned directory")
    parser.add_argument(
        "--expect-current-sha256",
        help="exact SHA-256 of the current canonical lock; omitted means create-only",
    )
    args = parser.parse_args(argv)
    try:
        result = produce_lock(
            args.bundle,
            args.output,
            expected_current_sha256=args.expect_current_sha256,
        )
    except PublicationUncertainError as exc:
        print(f"DEPENDENCY LOCK PUBLICATION UNCERTAIN: {exc}", file=sys.stderr)
        return 3
    except DependencyLockProducerError as exc:
        print(f"DEPENDENCY LOCK PRODUCER ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
