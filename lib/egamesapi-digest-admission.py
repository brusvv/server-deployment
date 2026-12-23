#!/usr/bin/env python3
"""Pin the exact Nginx eGamesAPI installer image set and gate every Compose up.

This helper only edits a temporary, exact-commit eGamesAPI checkout. It
resolves OCI references to immutable digests, publishes a private lock, pins
all upstream Nginx/TinyAuth image references, and wraps supported Compose
deployment calls with a read-only admission gate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import dependency_lock_gate
import dependency_lock_producer
from dependency_lock import DependencyLockError
from oci_image_resolver import OCIResolutionError, resolve_oci_image

UPSTREAM_REPOSITORY = "https://github.com/eGamesAPI/remnawave-reverse-proxy.git"
UPSTREAM_COMMIT = "93e6631aae5f7bff28eadfc45faab43150cc22c6"
UPSTREAM_TREE = "1d489eea6bbcc9744896c0f40436302b7c829ab8"
UPSTREAM_VERSION = "3.8.4"

# Git blob IDs are from the immutable upstream commit, before project patches.
PINNED_UPSTREAM_BLOBS = {
    "install_remnawave.sh": "a0b4ebbbb78f0c777c1cd4a9964ad4a9bf52d4a7",
    "src/nginx/install_panel_node.sh": "355f9526850eaa9b659c471818303231bd2054da",
    "src/nginx/install_panel.sh": "99466bc9af7e5bbf89c5d8e11af87689f3cf521b",
    "src/nginx/install_node.sh": "b94a354f7dfbcdf466bb296af65e1b4f150d9330",
    "src/nginx/install_sub.sh": "976cf1564e03b4885f238acd3339c6147367f32a",
    "src/modules/tinyauth.sh": "7129fb5c57b8868a344c93fc0b4620673c69f63d",
}

IMAGE_SPECS = (
    ("postgres:18.6", "oci/postgres", "pinned"),
    ("remnawave/backend:3", "oci/remnawave-backend", "latest"),
    ("valkey/valkey:9.1.2-alpine", "oci/valkey", "pinned"),
    ("nginx:1.30", "oci/nginx", "pinned"),
    ("remnawave/subscription-page:latest", "oci/remnawave-subscription-page", "latest"),
    ("remnawave/node:latest", "oci/remnawave-node", "latest"),
    ("ghcr.io/maposia/remnawave-tinyauth:v5", "oci/remnawave-tinyauth", "pinned"),
)

IMAGE_OCCURRENCES = {
    "src/nginx/install_panel_node.sh": {
        "postgres:18.6": 1,
        "remnawave/backend:3": 1,
        "valkey/valkey:9.1.2-alpine": 1,
        "nginx:1.30": 1,
        "remnawave/subscription-page:latest": 1,
        "remnawave/node:latest": 1,
    },
    "src/nginx/install_panel.sh": {
        "postgres:18.6": 1,
        "remnawave/backend:3": 1,
        "valkey/valkey:9.1.2-alpine": 1,
        "nginx:1.30": 1,
        "remnawave/subscription-page:latest": 1,
    },
    "src/nginx/install_node.sh": {
        "nginx:1.30": 1,
        "remnawave/node:latest": 1,
    },
    "src/nginx/install_sub.sh": {
        "nginx:1.30": 1,
        "remnawave/subscription-page:latest": 1,
    },
    "src/modules/tinyauth.sh": {
        "ghcr.io/maposia/remnawave-tinyauth:v5": 2,
    },
}
COMPOSE_UP_OCCURRENCES = {
    "src/nginx/install_panel_node.sh": 2,
    "src/nginx/install_panel.sh": 2,
    "src/nginx/install_node.sh": 1,
    "src/nginx/install_sub.sh": 1,
}
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_GIT_OUTPUT = 128 * 1024


class DigestAdmissionError(RuntimeError):
    """Pinned source, image resolution, lock publication or patch validation failed."""


def _fail(message: str) -> None:
    raise DigestAdmissionError(message)


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _fail(f"cannot verify pinned eGamesAPI Git checkout ({type(exc).__name__})")
    if result.returncode != 0 or len(result.stdout) > MAX_GIT_OUTPUT:
        _fail(f"pinned eGamesAPI Git verification failed ({' '.join(args[:2])})")
    try:
        return result.stdout.decode("ascii", errors="strict").strip()
    except UnicodeDecodeError:
        _fail("pinned eGamesAPI Git metadata is not ASCII")


def _git_blob_sha(raw: bytes) -> str:
    header = f"blob {len(raw)}\0".encode("ascii")
    return hashlib.sha1(header + raw).hexdigest()


def _stat_signature(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_uid,
        info.st_gid, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def _open_source_parent(root: Path, relative: str) -> tuple[int, str]:
    parts = Path(relative).parts
    if not parts or any(part in {"", ".", ".."} for part in parts) or Path(relative).is_absolute():
        _fail("pinned upstream relative path is not canonical")
    directory_fd = os.open(
        root,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        for component in parts[:-1]:
            next_fd = os.open(
                component,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=directory_fd,
            )
            info = os.fstat(next_fd)
            if not stat.S_ISDIR(info.st_mode):
                os.close(next_fd)
                _fail("pinned upstream path contains a non-directory component")
            os.close(directory_fd)
            directory_fd = next_fd
        return directory_fd, parts[-1]
    except Exception:
        os.close(directory_fd)
        raise


def _read_pinned_file(root: Path, relative: str, expected_blob: str) -> tuple[bytes, os.stat_result]:
    parent_fd, name = _open_source_parent(root, relative)
    fd = -1
    try:
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid != os.geteuid()
            or before.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            _fail(f"pinned upstream path is not a private, single-link regular file: {relative}")
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(name, flags, dir_fd=parent_fd)
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            _fail(f"pinned upstream path changed before read: {relative}")
        if opened.st_size < 0 or opened.st_size > MAX_SOURCE_BYTES:
            _fail(f"pinned upstream source exceeds the size limit: {relative}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_SOURCE_BYTES - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                _fail(f"pinned upstream source exceeds the size limit: {relative}")
            chunks.append(chunk)
        after = os.fstat(fd)
        named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if _stat_signature(opened) != _stat_signature(after):
            _fail(f"pinned upstream source changed while being read: {relative}")
        if (named.st_dev, named.st_ino) != (after.st_dev, after.st_ino):
            _fail(f"pinned upstream directory entry changed while being read: {relative}")
        raw = b"".join(chunks)
    except OSError as exc:
        _fail(f"cannot safely read pinned upstream source {relative}: {type(exc).__name__}")
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)
    actual_blob = _git_blob_sha(raw)
    if actual_blob != expected_blob:
        _fail(
            f"pinned upstream blob mismatch for {relative}: "
            f"expected {expected_blob}, got {actual_blob}"
        )
    git_blob = _git(root, "rev-parse", f"HEAD:{relative}")
    if git_blob != expected_blob:
        _fail(f"pinned Git tree blob mismatch for {relative}")
    return raw, before

def _verify_checkout(
    root: Path,
    expected_commit: str,
    expected_tree: str,
    expected_blobs: dict[str, str],
) -> dict[str, str]:
    if not root.is_absolute() or root.is_symlink():
        _fail("eGamesAPI checkout path must be absolute and must not be a symlink")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        _fail(f"eGamesAPI checkout path cannot be resolved: {type(exc).__name__}")
    if resolved != root or not root.is_dir() or (root / ".git").is_symlink():
        _fail("eGamesAPI checkout path is not a canonical Git worktree")
    commit = _git(root, "rev-parse", "--verify", "HEAD")
    tree = _git(root, "rev-parse", "HEAD^{tree}")
    if commit != expected_commit or tree != expected_tree:
        _fail(
            "eGamesAPI source identity mismatch: "
            f"expected {expected_commit}/{expected_tree}, got {commit}/{tree}"
        )
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    if status:
        _fail("eGamesAPI checkout must be clean before digest admission patching")
    if not isinstance(expected_blobs, dict):
        _fail("pinned upstream blob map is malformed")
    raw_committed_at = _git(root, "show", "-s", "--format=%cI", "HEAD")
    try:
        committed_at = dt.datetime.fromisoformat(raw_committed_at.replace("Z", "+00:00"))
        if committed_at.tzinfo is None:
            raise ValueError("commit timestamp has no timezone")
        committed_at = committed_at.astimezone(dt.timezone.utc).replace(microsecond=0)
        stable_created_at = committed_at.isoformat().replace("+00:00", "Z")
    except ValueError:
        _fail("pinned eGamesAPI commit has an invalid committer timestamp")
    return {"commit": commit, "tree": tree, "committed_at": stable_created_at}


def _ensure_private_directory(path: Path) -> None:
    if not path.is_absolute():
        _fail("dependency lock directory must be absolute")
    parts = path.parts
    if not parts or parts[0] != "/" or any(part in {"", ".", ".."} for part in parts[1:]):
        _fail("dependency lock directory path is not canonical")
    directory_fd = os.open("/", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        for index, component in enumerate(parts[1:]):
            try:
                next_fd = os.open(
                    component,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=directory_fd,
                )
            except FileNotFoundError:
                os.mkdir(component, 0o700, dir_fd=directory_fd)
                os.fsync(directory_fd)
                next_fd = os.open(
                    component,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=directory_fd,
                )
            info = os.fstat(next_fd)
            is_final = index == len(parts[1:]) - 1
            if not stat.S_ISDIR(info.st_mode):
                os.close(next_fd)
                _fail("dependency lock path contains a non-directory component")
            if info.st_uid not in {0, os.geteuid()}:
                os.close(next_fd)
                _fail("dependency lock path contains a directory with an unexpected owner")
            if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                if not (not is_final and info.st_mode & stat.S_ISVTX):
                    os.close(next_fd)
                    _fail("dependency lock path contains a group/world-writable directory")
            if is_final and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
                os.close(next_fd)
                _fail("dependency lock directory must be owned by the installer user with mode 0700")
            os.close(directory_fd)
            directory_fd = next_fd
    except OSError as exc:
        _fail(f"dependency lock directory cannot be opened safely: {type(exc).__name__}")
    finally:
        os.close(directory_fd)


def _read_existing_lock(path: Path) -> bytes:
    directory_fd, name = dependency_lock_producer._open_parent_directory(path)
    try:
        raw, _info = dependency_lock_producer._read_regular_at(
            directory_fd,
            name,
            maximum=dependency_lock_producer.MAX_LOCK_BYTES,
            context="existing digest admission lock",
            require_private=True,
        )
        dependency_lock_producer._validate_existing_lock(raw)
        # A previous publisher may have completed rename but failed its
        # directory fsync. Re-sync and re-read before treating identical bytes
        # as a reusable, durable lock.
        os.fsync(directory_fd)
        durable_readback, _info = dependency_lock_producer._read_regular_at(
            directory_fd,
            name,
            maximum=dependency_lock_producer.MAX_LOCK_BYTES,
            context="durable existing digest admission lock read-back",
            require_private=True,
        )
        if durable_readback != raw:
            _fail("existing digest admission lock changed during durability reconciliation")
        dependency_lock_producer._validate_existing_lock(durable_readback)
        return durable_readback
    except (OSError, dependency_lock_producer.DependencyLockProducerError) as exc:
        raise DigestAdmissionError(f"existing digest admission lock is unsafe: {exc}") from exc
    finally:
        os.close(directory_fd)


def _publish_idempotent_lock(path: Path, payload: bytes) -> dict[str, Any]:
    expected_sha = hashlib.sha256(payload).hexdigest()
    try:
        return dependency_lock_producer.publish_lock(payload, path)
    except dependency_lock_producer.PublicationConflictError:
        existing = _read_existing_lock(path)
        if existing != payload or hashlib.sha256(existing).hexdigest() != expected_sha:
            _fail("an existing dependency lock at the deterministic path has different bytes")
        return {
            "status": "REUSED",
            "path": str(path),
            "sha256": expected_sha,
            "bytes": len(existing),
            "previous_sha256": expected_sha,
        }


def render_compose_up_function(
    allowed_projects: tuple[str, ...] = ("/opt/remnawave", "/opt/remnanode", "/opt/subscription"),
    temp_root: str = "/run",
) -> str:
    """Return a shell function that gates and deploys the exact rendered JSON bytes."""
    if not allowed_projects or any(
        not isinstance(item, str) or not item.startswith("/") or "\n" in item or "|" in item
        for item in allowed_projects
    ):
        _fail("Compose project allowlist is invalid")
    if not isinstance(temp_root, str) or not temp_root.startswith("/") or "\n" in temp_root:
        _fail("Compose temporary directory root is invalid")
    project_patterns = "|".join(shlex.quote(item) for item in allowed_projects)
    temp_literal = shlex.quote(temp_root)
    return f'''server_deployment_compose_up() (
  set -Eeuo pipefail
  if [[ "$#" -lt 1 || "$1" != "up" ]]; then
    echo "DEPENDENCY LOCK GATE BLOCKED: only Compose up is permitted through this wrapper." >&2
    exit 64
  fi
  local project_dir
  project_dir="$(pwd -P)" || exit 1
  case "$project_dir" in
    {project_patterns}) ;;
    *)
      echo "DEPENDENCY LOCK GATE BLOCKED: unapproved eGamesAPI Compose project directory." >&2
      exit 78
      ;;
  esac
  # Pin the upstream-generated manifest. An inherited COMPOSE_FILE or a
  # project .env value must never select an additional/alternate model.
  local compose_file="$project_dir/docker-compose.yml"
  if [[ -L "$compose_file" || ! -f "$compose_file" ]]; then
    echo "DEPENDENCY LOCK GATE BLOCKED: pinned Compose manifest is unavailable or unsafe." >&2
    exit 78
  fi
  unset COMPOSE_FILE
  local lock gate
  lock="${{SERVER_DEPLOYMENT_DEPENDENCY_LOCK:-}}"
  gate="${{SERVER_DEPLOYMENT_COMPOSE_GATE:-}}"
  if [[ -z "$lock" || ! -f "$lock" || -L "$lock" || -z "$gate" || ! -f "$gate" || -L "$gate" ]]; then
    echo "DEPENDENCY LOCK GATE BLOCKED: lock or validator is unavailable." >&2
    exit 78
  fi
  if [[ -L {temp_literal} || ! -d {temp_literal} ]]; then
    echo "DEPENDENCY LOCK GATE BLOCKED: private runtime temporary root is unavailable." >&2
    exit 78
  fi
  local temp_dir rendered="" config_error="" gate_output="" gate_error=""
  temp_dir="$(mktemp -d {temp_literal}/server-deployment-compose.XXXXXX)" || exit 1
  trap 'rm -f -- "$rendered" "$config_error" "$gate_output" "$gate_error"; rmdir -- "$temp_dir" 2>/dev/null || true' EXIT
  chmod 0700 "$temp_dir" || exit 1
  rendered="$temp_dir/compose.json"
  config_error="$temp_dir/config.stderr"
  gate_output="$temp_dir/gate.stdout"
  gate_error="$temp_dir/gate.stderr"
  umask 077
  if ! docker compose --project-directory "$project_dir" --file "$compose_file" config --format json >"$rendered" 2>"$config_error"; then
    echo "DEPENDENCY LOCK GATE BLOCKED: Compose JSON rendering failed; no deployment was attempted." >&2
    exit 2
  fi
  if [[ ! -s "$rendered" ]]; then
    echo "DEPENDENCY LOCK GATE BLOCKED: Compose rendered an empty configuration." >&2
    exit 2
  fi
  if ! python3 "$gate" --lock "$lock" <"$rendered" >"$gate_output" 2>"$gate_error"; then
    echo "DEPENDENCY LOCK GATE BLOCKED: rendered Compose does not match the immutable dependency lock." >&2
    exit 2
  fi
  # The exact JSON file admitted above is passed to Compose; no second render
  # of mutable YAML/.env inputs is performed between admission and deployment.
  docker compose --project-directory "$project_dir" --file "$rendered" "$@"
)
'''


def _atomic_replace(
    root: Path,
    relative: str,
    payload: bytes,
    previous: os.stat_result,
) -> None:
    parent_fd, name = _open_source_parent(root, relative)
    temp_name: str | None = None
    temp_fd = -1
    try:
        temp_name = f".server-deployment-digest.{os.getpid()}.{secrets.token_hex(8)}"
        flags = (
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        )
        temp_fd = os.open(temp_name, flags, stat.S_IMODE(previous.st_mode), dir_fd=parent_fd)
        info = os.fstat(temp_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            _fail(f"temporary patch file has an unexpected identity: {relative}")
        view = memoryview(payload)
        written = 0
        while written < len(view):
            amount = os.write(temp_fd, view[written:])
            if amount <= 0:
                _fail(f"could not write patched source file: {relative}")
            written += amount
        os.fsync(temp_fd)
        current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if _stat_signature(current) != _stat_signature(previous):
            _fail(f"pinned source file changed before atomic replacement: {relative}")
        os.close(temp_fd)
        temp_fd = -1
        os.replace(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
        temp_name = None
        os.fsync(parent_fd)
    except OSError as exc:
        _fail(f"atomic patch of {relative} failed: {type(exc).__name__}")
    finally:
        if temp_fd >= 0:
            os.close(temp_fd)
        if temp_name is not None:
            try:
                current_temp = os.stat(temp_name, dir_fd=parent_fd, follow_symlinks=False)
                if stat.S_ISREG(current_temp.st_mode) and current_temp.st_nlink == 1 and current_temp.st_uid == os.geteuid():
                    os.unlink(temp_name, dir_fd=parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)

def _read_current_source(root: Path, relative: str) -> tuple[bytes, os.stat_result]:
    parent_fd, name = _open_source_parent(root, relative)
    fd = -1
    try:
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_uid != os.geteuid()
            or before.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            _fail(f"source rollback target has an unsafe identity or permissions: {relative}")
        fd = os.open(
            name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            dir_fd=parent_fd,
        )
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            _fail(f"source rollback target changed before read: {relative}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_SOURCE_BYTES - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                _fail(f"source rollback target exceeds the size limit: {relative}")
            chunks.append(chunk)
        after = os.fstat(fd)
        named = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if _stat_signature(opened) != _stat_signature(after) or (named.st_dev, named.st_ino) != (after.st_dev, after.st_ino):
            _fail(f"source rollback target changed while being read: {relative}")
        return b"".join(chunks), after
    except OSError as exc:
        _fail(f"cannot safely inspect source rollback target {relative}: {type(exc).__name__}")
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)


def _rollback_patched_sources(
    root: Path,
    originals: dict[str, tuple[bytes, os.stat_result]],
    staged: dict[str, bytes],
    attempted: list[str],
) -> None:
    failures: list[str] = []
    for relative in reversed(attempted):
        try:
            current, info = _read_current_source(root, relative)
            original = originals[relative][0]
            if current == original:
                continue
            if current != staged[relative]:
                raise DigestAdmissionError(f"source changed to an unknown payload during rollback: {relative}")
            _atomic_replace(root, relative, original, info)
            restored, _ = _read_current_source(root, relative)
            if restored != original:
                raise DigestAdmissionError(f"source rollback read-back mismatch: {relative}")
        except Exception as exc:
            failures.append(f"{relative}:{type(exc).__name__}")
    if failures:
        _fail("source rollback incomplete for " + ", ".join(failures))


def _replace_exact(text: str, old: str, new: str, expected: int, context: str) -> str:
    count = text.count(old)
    if count != expected:
        _fail(f"{context}: expected {expected} exact upstream anchors, found {count}")
    return text.replace(old, new)


def _validate_immutable_image_reference(reference: str, context: str) -> None:
    """Accept only canonical repository@sha256 references with Docker-compatible path syntax."""
    if (
        not isinstance(reference, str)
        or not reference
        or len(reference) > 512
        or not reference.isascii()
        or not reference.isprintable()
        or reference != reference.strip()
        or reference.count("@") != 1
    ):
        _fail(f"{context}: image reference is empty, non-canonical or has an invalid digest separator")
    repository, digest = reference.rsplit("@", 1)
    if re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None:
        _fail(f"{context}: image reference has a malformed or unsupported digest")
    parts = repository.split("/")
    if len(parts) < 2 or any(not part or part in {".", ".."} for part in parts):
        _fail(f"{context}: image repository path is malformed")

    first = parts[0]
    has_registry = "." in first or ":" in first or first == "localhost"
    if has_registry:
        if first.count(":") > 1:
            _fail(f"{context}: registry host/port is malformed")
        host = first
        if ":" in first:
            host, port = first.rsplit(":", 1)
            if (
                not host
                or not port.isascii()
                or not port.isdigit()
                or (len(port) > 1 and port.startswith("0"))
                or not 1 <= int(port) <= 65535
            ):
                _fail(f"{context}: registry port is malformed")
        if (
            not host
            or len(host) > 253
            or host != host.lower()
            or any(
                not label
                or len(label) > 63
                or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) is None
                for label in host.split(".")
            )
        ):
            _fail(f"{context}: registry hostname is malformed")
        path_parts = parts[1:]
    else:
        path_parts = parts

    component_pattern = re.compile(r"[a-z0-9]+(?:(?:[._]|__|[-]+)[a-z0-9]+)*")
    if not path_parts or any(
        len(part) > 255 or component_pattern.fullmatch(part) is None
        for part in path_parts
    ):
        _fail(f"{context}: image repository contains an invalid component, tag or separator")
def _patch_checkout_sources(
    original_files: dict[str, tuple[bytes, os.stat_result]],
    resolved_images: dict[str, str],
    allowed_projects: tuple[str, ...],
    temp_root: str,
) -> dict[str, bytes]:
    patched: dict[str, bytes] = {}
    for relative, image_counts in IMAGE_OCCURRENCES.items():
        raw, _info = original_files[relative]
        try:
            content = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            _fail(f"pinned upstream shell module is not UTF-8: {relative}")
        for reference, expected_count in image_counts.items():
            content = _replace_exact(
                content, reference, resolved_images[reference], expected_count,
                f"{relative} image {reference}",
            )
        image_lines = re.findall(r"(?m)^[ \t]*image:[ \t]*([^ \t\r\n]+)", content)
        if not image_lines or any("@sha256:" not in image for image in image_lines):
            _fail(f"{relative} still contains a non-digest Compose image reference")
        for image in image_lines:
            _validate_immutable_image_reference(image, f"{relative} Compose image")
        patched[relative] = content.encode("utf-8")

    for relative, expected_count in COMPOSE_UP_OCCURRENCES.items():
        content = patched[relative].decode("utf-8")
        content = _replace_exact(
            content, "docker compose up -d", "server_deployment_compose_up up -d",
            expected_count, f"{relative} Compose up",
        )
        if re.search(r"docker[ \t]+compose[ \t]+up\b", content):
            _fail(f"{relative} contains an unguarded Docker Compose up call")
        patched[relative] = content.encode("utf-8")

    main_raw, _ = original_files["install_remnawave.sh"]
    try:
        main_content = main_raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        _fail("pinned eGamesAPI installer is not UTF-8")
    main_content = _replace_exact(
        main_content, "check_root() {",
        render_compose_up_function(allowed_projects, temp_root) + "\ncheck_root() {",
        1, "install_remnawave.sh Compose admission insertion",
    )


    main_content = _replace_exact(
        main_content,
        '    reading "${LANG[INSTALL_PROMPT]}" INSTALL_OPTION || return 0',
        '    if [[ "${SERVER_DEPLOYMENT_MANAGED_INSTALL:-}" == "1" ]]; then\n'
        '        INSTALL_OPTION=1\n'
        '    else\n'
        '        reading "${LANG[INSTALL_PROMPT]}" INSTALL_OPTION || return 0\n'
        '    fi',
        1,
        "install_remnawave.sh managed Panel+Node install choice",
    )
    main_content = _replace_exact(
        main_content,
        'reading "${LANG[PROMPT_ACTION]}" OPTION',
        'if [[ "${SERVER_DEPLOYMENT_MANAGED_INSTALL:-}" == "1" ]]; then\n'
        '    OPTION=1\n'
        'else\n'
        '    reading "${LANG[PROMPT_ACTION]}" OPTION\n'
        'fi',
        1,
        "install_remnawave.sh managed main-menu install dispatch",
    )

    patched["install_remnawave.sh"] = main_content.encode("utf-8")
    return patched


def patch_pinned_checkout(
    checkout: str | os.PathLike[str],
    *,
    lock_dir: str | os.PathLike[str],
    expected_commit: str = UPSTREAM_COMMIT,
    expected_tree: str = UPSTREAM_TREE,
    expected_blobs: dict[str, str] | None = None,
    resolver: Callable[..., dict[str, Any]] = resolve_oci_image,
    platform: dict[str, str] | None = None,
    allowed_projects: tuple[str, ...] = ("/opt/remnawave", "/opt/remnanode", "/opt/subscription"),
    temp_root: str = "/run",
) -> dict[str, Any]:
    root = Path(checkout)
    blob_pins = PINNED_UPSTREAM_BLOBS if expected_blobs is None else expected_blobs
    if set(blob_pins) != set(PINNED_UPSTREAM_BLOBS):
        _fail("pinned upstream file set is incomplete or contains an unexpected path")
    identity = _verify_checkout(root, expected_commit, expected_tree, blob_pins)
    original_files = {
        relative: _read_pinned_file(root, relative, blob)
        for relative, blob in blob_pins.items()
    }

    host = dependency_lock_gate.detect_host_platform() if platform is None else dict(platform)
    if set(host) != {"distribution", "release", "architecture"}:
        _fail("host platform resolver returned an unexpected field set")
    if host["distribution"] not in {"ubuntu", "debian"}:
        _fail("eGamesAPI digest admission supports only Ubuntu or Debian hosts")
    if host["architecture"] not in {"amd64", "arm64"}:
        _fail("eGamesAPI digest admission supports only amd64 or arm64")

    dependency_entries: list[dict[str, Any]] = [{
        "id": "egamesapi/remnawave-reverse-proxy",
        "kind": "git-source",
        "selection": {"policy": "pinned", "requested": UPSTREAM_VERSION},
        "resolved": {
            "repository": UPSTREAM_REPOSITORY,
            "version": UPSTREAM_VERSION,
            "commit": identity["commit"],
            "tree": identity["tree"],
        },
    }]
    resolved_images: dict[str, str] = {}
    for reference, dependency_id, policy in IMAGE_SPECS:
        entry = resolver(reference, dependency_id, policy, host["architecture"])
        if (
            not isinstance(entry, dict)
            or entry.get("id") != dependency_id
            or entry.get("kind") != "oci-image"
        ):
            _fail(f"OCI resolver returned an unexpected dependency record for {reference}")
        resolved = entry.get("resolved")
        selection = entry.get("selection")
        if not isinstance(resolved, dict) or not isinstance(selection, dict):
            _fail(f"OCI resolver returned an incomplete dependency record for {reference}")
        pinned_reference = resolved.get("reference")
        if not isinstance(pinned_reference, str):
            _fail(f"OCI resolver returned no immutable reference for {reference}")
        _validate_immutable_image_reference(pinned_reference, f"resolved image {reference}")
        resolved_repository, resolved_digest = pinned_reference.rsplit("@", 1)
        requested_repository, requested_tag = reference.rsplit(":", 1)
        requested_parts = requested_repository.split("/")
        if len(requested_parts) == 1:
            expected_repository = "docker.io/library/" + requested_repository
        elif "." in requested_parts[0] or ":" in requested_parts[0] or requested_parts[0] == "localhost":
            expected_repository = requested_repository
        else:
            expected_repository = "docker.io/" + requested_repository
        if (
            resolved.get("repository") != expected_repository
            or resolved_repository != expected_repository
            or resolved.get("digest") != resolved_digest
            or re.fullmatch(r"sha256:[0-9a-f]{64}", resolved_digest) is None
            or resolved.get("version") != requested_tag
            or resolved.get("architecture") != host["architecture"]
            or selection.get("policy") != policy
            or selection.get("requested") != requested_tag
        ):
            _fail(f"OCI resolver returned a repository, digest, tag, policy or platform mismatch for {reference}")
        dependency_entries.append(entry)
        resolved_images[reference] = pinned_reference

    expected_refs = {reference for reference, _id, _policy in IMAGE_SPECS}
    if set(resolved_images) != expected_refs:
        _fail("not every supported upstream image was resolved")
    for relative, counts in IMAGE_OCCURRENCES.items():
        if set(counts) - set(resolved_images):
            _fail(f"image pin table references an unregistered image in {relative}")

    staged = _patch_checkout_sources(original_files, resolved_images, allowed_projects, temp_root)
    lock_document = {
        "schema_version": 1,
        "manifest_type": "server-deployment-dependency-lock",
        "created_at": identity["committed_at"],
        "platform": host,
        "dependencies": sorted(dependency_entries, key=lambda item: item["id"]),
    }
    payload = dependency_lock_producer.build_lock_bytes(lock_document)
    lock_sha = hashlib.sha256(payload).hexdigest()
    lock_directory = Path(lock_dir)
    _ensure_private_directory(lock_directory)
    lock_path = lock_directory / f"egamesapi-{identity['commit'][:12]}-{host['architecture']}-{lock_sha}.json"
    # Patch the disposable checkout transactionally. Publish the immutable
    # lock only after every replacement and syntax check succeeds, so a failed
    # patch cannot leave a newly published lock that looks deployable.
    attempted: list[str] = []
    try:
        for relative, payload_bytes in staged.items():
            attempted.append(relative)
            _atomic_replace(root, relative, payload_bytes, original_files[relative][1])

        # Local syntax validation only; the upstream installer is not executed here.
        for relative in (
            "install_remnawave.sh",
            "src/nginx/install_panel_node.sh",
            "src/nginx/install_panel.sh",
            "src/nginx/install_node.sh",
            "src/nginx/install_sub.sh",
            "src/modules/tinyauth.sh",
        ):
            try:
                result = subprocess.run(
                    ["bash", "-n", str(root / relative)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=15,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                _fail(f"patched upstream shell syntax check failed for {relative}: {type(exc).__name__}")
            if result.returncode != 0:
                _fail(f"patched upstream shell syntax check failed for {relative}")

        publication = _publish_idempotent_lock(lock_path, payload)
    except Exception as exc:
        try:
            _rollback_patched_sources(root, original_files, staged, attempted)
        except Exception as rollback_exc:
            raise DigestAdmissionError(
                "eGamesAPI source patch failed and rollback is incomplete; discard the temporary checkout "
                f"and do not execute upstream ({type(rollback_exc).__name__})"
            ) from exc
        raise

    return {
        "status": "READY",
        "source_commit": identity["commit"],
        "source_tree": identity["tree"],
        "lock_path": str(lock_path),
        "lock_sha256": publication["sha256"],
        "lock_status": publication["status"],
        "image_count": len(resolved_images),
        "compose_up_call_count": sum(COMPOSE_UP_OCCURRENCES.values()),
        "compose_file_count": len(COMPOSE_UP_OCCURRENCES),
    }


def _require_cli_checkout_path(path: Path) -> None:
    if path.is_symlink() or path.parent != Path("/tmp") or not path.name.startswith("egamesapi-installer."):
        _fail("CLI checkout must be a direct mktemp child of /tmp created by the eGamesAPI stage")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", help="temporary pinned eGamesAPI checkout created by the installer stage")
    parser.add_argument("commit", help="exact upstream commit")
    parser.add_argument("tree", help="exact upstream Git tree")
    parser.add_argument("--lock-dir", required=True, help="private dependency lock directory")
    args = parser.parse_args(argv)
    try:
        checkout = Path(args.checkout)
        _require_cli_checkout_path(checkout)
        if args.commit != UPSTREAM_COMMIT or args.tree != UPSTREAM_TREE:
            _fail("CLI source pin differs from reviewed eGamesAPI commit/tree constants")
        result = patch_pinned_checkout(
            checkout,
            lock_dir=args.lock_dir,
            expected_commit=args.commit,
            expected_tree=args.tree,
        )
    except (DigestAdmissionError, dependency_lock_gate.DependencyLockGateError,
            dependency_lock_producer.DependencyLockProducerError, DependencyLockError,
            OCIResolutionError, OSError, ValueError) as exc:
        print(f"EGAMESAPI DIGEST ADMISSION BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(result["lock_path"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
