#!/usr/bin/env python3
"""Read-only post-install OCI RepoDigest verification against an immutable lock."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "lib"))

import dependency_lock_gate
import dependency_lock_producer
from dependency_lock import DependencyLockError, load_lock_file_with_bytes

MAX_DOCKER_OUTPUT = 2 * 1024 * 1024
DOCKER_TIMEOUT_SECONDS = 20
CONTAINER_IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
REQUIRED_CONTAINERS = {
    "remnawave-db": ("remnawave-db", "oci/postgres"),
    "remnawave-redis": ("remnawave-redis", "oci/valkey"),
    "remnawave": ("remnawave", "oci/remnawave-backend"),
    "remnawave-nginx": ("remnawave-nginx", "oci/nginx"),
    "remnawave-subscription-page": ("remnawave-subscription-page", "oci/remnawave-subscription-page"),
    "remnanode": ("remnanode", "oci/remnawave-node"),
}
OPTIONAL_COMPOSE_SERVICES = {
    "tinyauth": "oci/remnawave-tinyauth",
}


class RuntimeReadbackError(RuntimeError):
    """Runtime image state does not match the immutable dependency lock."""


def _fail(message: str) -> None:
    raise RuntimeReadbackError(message)


def _normalize_repository(repository: str) -> str:
    if (
        not isinstance(repository, str)
        or not repository
        or len(repository) > 512
        or not repository.isascii()
        or not repository.isprintable()
        or repository != repository.strip()
        or "@" in repository
    ):
        _fail("container image repository is empty or non-canonical")
    parts = repository.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        _fail("container image repository contains an invalid path segment")

    first = parts[0]
    if first in {"index.docker.io", "registry-1.docker.io"}:
        parts[0] = "docker.io"
        first = "docker.io"

    has_registry = first == "localhost" or "." in first or ":" in first
    if has_registry:
        if first.count(":") > 1:
            _fail("container image registry host/port is malformed")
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
                _fail("container image registry port is malformed")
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
            _fail("container image registry hostname is malformed")
        path_parts = parts[1:]
    else:
        path_parts = parts

    component_pattern = re.compile(r"[a-z0-9]+(?:(?:[._]|__|[-]+)[a-z0-9]+)*")
    if not path_parts or any(
        len(part) > 255 or component_pattern.fullmatch(part) is None
        for part in path_parts
    ):
        _fail("container image repository contains an invalid component or separator")

    if first == "docker.io":
        if len(path_parts) == 1:
            path_parts.insert(0, "library")
        return "docker.io/" + "/".join(path_parts)
    if not has_registry:
        if len(path_parts) == 1:
            return "docker.io/library/" + path_parts[0]
        return "docker.io/" + "/".join(path_parts)
    return "/".join(parts)


def _normalize_digest_reference(reference: Any) -> str:
    if not isinstance(reference, str) or reference.count("@") != 1:
        _fail("container image reference is not an immutable repository@digest")
    repository, digest = reference.rsplit("@", 1)
    if DIGEST_RE.fullmatch(digest) is None:
        _fail("container image reference has a malformed SHA-256 digest")
    return _normalize_repository(repository) + "@" + digest


def _run_docker(docker: str, *args: str) -> bytes:
    try:
        result = subprocess.run(
            [docker, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=DOCKER_TIMEOUT_SECONDS,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _fail(f"Docker read-only inspection failed ({type(exc).__name__})")
    if result.returncode != 0:
        operation = args[0] if args else "unknown"
        target = args[-1] if args else "unknown"
        # Docker stderr is untrusted and may contain registry credentials or
        # environment-derived secrets. Never echo it into installer logs.
        _fail(
            f"Docker read-only inspection returned non-zero for {operation} {target} "
            f"(exit code {result.returncode})"
        )
    if len(result.stdout) > MAX_DOCKER_OUTPUT:
        _fail("Docker inspection output exceeds the configured size limit")
    return result.stdout


def _decode_json(raw: bytes, context: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        _fail(f"{context} is not valid UTF-8 JSON")


def _container_inspect(docker: str, container: str) -> dict[str, Any]:
    raw = _run_docker(docker, "inspect", "--type", "container", "--format", "{{json .}}", container)
    value = _decode_json(raw, f"container inspect for {container}")
    if not isinstance(value, dict):
        _fail(f"container inspect for {container} did not return an object")
    return value


def _image_metadata(docker: str, image_id: str) -> dict[str, Any]:
    raw = _run_docker(docker, "image", "inspect", "--format", "{{json .}}", image_id)
    value = _decode_json(raw, f"image metadata for {image_id}")
    if not isinstance(value, dict):
        _fail(f"image {image_id} returned malformed metadata")
    digests = value.get("RepoDigests")
    if not isinstance(digests, list) or not digests or any(not isinstance(item, str) for item in digests):
        _fail(f"image {image_id} has missing or malformed RepoDigests")
    os_name, architecture = value.get("Os"), value.get("Architecture")
    if not isinstance(os_name, str) or not isinstance(architecture, str):
        _fail(f"image {image_id} is missing runtime OS/architecture metadata")
    return {"repo_digests": sorted(set(digests)), "os": os_name, "architecture": architecture}


def _required_lock_references(lock: dict[str, Any]) -> dict[str, str]:
    dependencies = {
        item["id"]: item["resolved"]["reference"]
        for item in lock["dependencies"]
        if item["kind"] == "oci-image"
    }
    missing = sorted({item[1] for item in REQUIRED_CONTAINERS.values()} - set(dependencies))
    missing.extend(sorted(set(OPTIONAL_COMPOSE_SERVICES.values()) - set(dependencies)))
    if missing:
        _fail("dependency lock is missing required OCI entries: " + ", ".join(missing))
    return dependencies


def _optional_tinyauth_containers(docker: str) -> list[str]:
    raw = _run_docker(
        docker,
        "ps",
        "--all",
        "--filter",
        "label=com.docker.compose.service=tinyauth",
        "--format",
        "{{.Names}}",
    )
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        _fail("Docker returned non-UTF-8 TinyAuth container inventory")
    names = [line.strip() for line in text.splitlines() if line.strip()]
    if len(names) != len(set(names)):
        _fail("Docker returned duplicate TinyAuth container names")
    if any(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name) is None for name in names):
        _fail("Docker returned an invalid TinyAuth container name")
    return sorted(names)


def _verify_one(
    docker: str,
    container: str,
    dependency_id: str,
    expected_reference: str,
    *,
    expected_service: str,
    expected_architecture: str,
) -> dict[str, Any]:
    expected = _normalize_digest_reference(expected_reference)
    inspect = _container_inspect(docker, container)
    name = inspect.get("Name")
    if not isinstance(name, str) or name.lstrip("/") != container:
        _fail(f"container identity mismatch for {container}")
    state = inspect.get("State")
    if not isinstance(state, dict) or state.get("Running") is not True:
        _fail(f"required container is not running: {container}")
    config = inspect.get("Config")
    if not isinstance(config, dict):
        _fail(f"container configuration is unavailable: {container}")
    config_image = config.get("Image")
    if not isinstance(config_image, str):
        _fail(f"container image reference is unavailable: {container}")
    if _normalize_digest_reference(config_image) != expected:
        _fail(f"container Config.Image does not match dependency lock: {container}")
    labels = config.get("Labels")
    if isinstance(labels, dict):
        actual_service = labels.get("com.docker.compose.service")
        if actual_service is not None and actual_service != expected_service:
            _fail(f"container Compose service label does not match expected service: {container}")
        if expected_service == "tinyauth" and actual_service != "tinyauth":
            _fail(f"TinyAuth container is missing its expected Compose service label: {container}")
    elif expected_service == "tinyauth":
        _fail(f"TinyAuth container is missing Compose labels: {container}")

    image_id = inspect.get("Image")
    if not isinstance(image_id, str) or CONTAINER_IMAGE_ID_RE.fullmatch(image_id) is None:
        _fail(f"container image ID is malformed: {container}")
    image_metadata = _image_metadata(docker, image_id)
    if image_metadata["os"] != "linux" or image_metadata["architecture"] != expected_architecture:
        _fail(
            f"runtime image platform does not match the immutable dependency lock: {container} "
            f"(observed {image_metadata['os']}/{image_metadata['architecture']}, "
            f"expected linux/{expected_architecture})"
        )
    observed_repo_digests = image_metadata["repo_digests"]
    normalized_digests = sorted({_normalize_digest_reference(item) for item in observed_repo_digests})
    if expected not in normalized_digests:
        _fail(f"container RepoDigests do not contain the locked immutable reference: {container}")
    matched = expected
    return {
        "container": container,
        "compose_service": expected_service,
        "dependency_id": dependency_id,
        "config_image": config_image,
        "normalized_config_image": _normalize_digest_reference(config_image),
        "image_id": image_id,
        "runtime_platform": {"os": image_metadata["os"], "architecture": image_metadata["architecture"]},
        "repo_digests": observed_repo_digests,
        "matched_repo_digest": matched,
        "status": "VERIFIED",
    }


def _open_evidence_directory(evidence_dir: str | os.PathLike[str]) -> int:
    path = Path(evidence_dir)
    if not path.is_absolute() or path.name in {"", ".", ".."}:
        _fail("runtime evidence directory must be an absolute canonical child path")
    parent_fd, name = dependency_lock_producer._open_parent_directory(path)
    try:
        parent_info = os.fstat(parent_fd)
        if (
            not stat.S_ISDIR(parent_info.st_mode)
            or parent_info.st_uid != os.geteuid()
            or stat.S_IMODE(parent_info.st_mode) != 0o700
        ):
            _fail("runtime evidence parent must be owned by the installer user with mode 0700")
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except FileExistsError:
            pass
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        child_fd = os.open(name, flags, dir_fd=parent_fd)
        child_info = os.fstat(child_fd)
        if (
            not stat.S_ISDIR(child_info.st_mode)
            or child_info.st_uid != os.geteuid()
            or stat.S_IMODE(child_info.st_mode) != 0o700
        ):
            os.close(child_fd)
            _fail("runtime evidence directory must be owned by the installer user with mode 0700")
        os.close(parent_fd)
        return child_fd
    except Exception:
        os.close(parent_fd)
        raise


def _publish_evidence(evidence_dir: str | os.PathLike[str], document: dict[str, Any]) -> tuple[str, str]:
    raw = (json.dumps(document, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
    sha256 = hashlib.sha256(raw).hexdigest()
    directory_fd = _open_evidence_directory(evidence_dir)
    temp_name = ".readback.tmp." + secrets.token_hex(12)
    filename = "container-readback-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + sha256[:12] + "-" + secrets.token_hex(4) + ".json"
    temp_fd = -1
    published = False
    published_identity: tuple[int, int] | None = None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        temp_fd = os.open(temp_name, flags, 0o600, dir_fd=directory_fd)
        info = os.fstat(temp_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            _fail("runtime evidence temporary file has unexpected identity or permissions")
        view = memoryview(raw)
        written = 0
        while written < len(view):
            amount = os.write(temp_fd, view[written:])
            if amount <= 0:
                _fail("runtime evidence write made no forward progress")
            written += amount
        os.fsync(temp_fd)
        os.close(temp_fd)
        temp_fd = -1

        # link() is create-only: an existing evidence name can never be replaced.
        os.link(temp_name, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
        published = True
        published_info = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(published_info.st_mode)
            or published_info.st_uid != os.geteuid()
            or stat.S_IMODE(published_info.st_mode) != 0o600
            or published_info.st_nlink != 2
        ):
            _fail("runtime evidence candidate identity or permissions are invalid")
        published_identity = (published_info.st_dev, published_info.st_ino)

        os.unlink(temp_name, dir_fd=directory_fd)
        os.fsync(directory_fd)

        final_fd = os.open(filename, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory_fd)
        try:
            final_info = os.fstat(final_fd)
            named_info = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
            if (
                not stat.S_ISREG(final_info.st_mode)
                or final_info.st_nlink != 1
                or final_info.st_uid != os.geteuid()
                or stat.S_IMODE(final_info.st_mode) != 0o600
                or final_info.st_size != len(raw)
                or (named_info.st_dev, named_info.st_ino) != (final_info.st_dev, final_info.st_ino)
                or (published_identity is not None and published_identity != (final_info.st_dev, final_info.st_ino))
            ):
                _fail("runtime evidence read-back identity or permissions are invalid")
            readback = os.read(final_fd, len(raw) + 1)
            if readback != raw:
                _fail("runtime evidence read-back bytes differ from the published document")
        finally:
            os.close(final_fd)
        return str(Path(evidence_dir) / filename), sha256
    except Exception as exc:
        cleanup_error = ""
        if published:
            try:
                named = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
                if (
                    not stat.S_ISREG(named.st_mode)
                    or named.st_uid != os.geteuid()
                    or stat.S_IMODE(named.st_mode) != 0o600
                    or named.st_nlink not in {1, 2}
                    or (published_identity is not None and published_identity != (named.st_dev, named.st_ino))
                ):
                    raise RuntimeReadbackError("unconfirmed runtime evidence candidate changed identity; manual reconciliation required")
                os.unlink(filename, dir_fd=directory_fd)
                os.fsync(directory_fd)
            except FileNotFoundError:
                pass
            except Exception as cleanup_exc:
                cleanup_error = (
                    f"; evidence candidate cleanup/directory durability is uncertain "
                    f"({type(cleanup_exc).__name__}); do not treat any surviving artifact as VERIFIED"
                )
        message = f"runtime evidence publication failed ({type(exc).__name__})"
        if cleanup_error:
            message += cleanup_error
        elif published:
            message += "; unconfirmed evidence candidate was removed and directory fsync completed"
        raise RuntimeReadbackError(message) from exc
    finally:
        if temp_fd >= 0:
            os.close(temp_fd)
        try:
            temp_info = os.stat(temp_name, dir_fd=directory_fd, follow_symlinks=False)
            if (
                stat.S_ISREG(temp_info.st_mode)
                and temp_info.st_uid == os.geteuid()
                and stat.S_IMODE(temp_info.st_mode) == 0o600
                and temp_info.st_nlink in {1, 2}
            ):
                os.unlink(temp_name, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)


def verify_runtime_image_readback(
    lock_path: str | os.PathLike[str],
    evidence_dir: str | os.PathLike[str],
    *,
    docker: str = "docker",
    host_platform: dict[str, str] | None = None,
) -> dict[str, Any]:
    lock, lock_raw = load_lock_file_with_bytes(lock_path)
    expected_platform = dependency_lock_gate.detect_host_platform() if host_platform is None else dict(host_platform)
    if expected_platform != lock["platform"]:
        _fail("runtime host distribution/release/architecture differ from the immutable dependency lock")
    references = _required_lock_references(lock)

    records = [
        _verify_one(
            docker,
            container,
            dependency_id,
            references[dependency_id],
            expected_service=service,
            expected_architecture=lock["platform"]["architecture"],
        )
        for container, (service, dependency_id) in REQUIRED_CONTAINERS.items()
    ]
    for container in _optional_tinyauth_containers(docker):
        records.append(
            _verify_one(
                docker,
                container,
                OPTIONAL_COMPOSE_SERVICES["tinyauth"],
                references[OPTIONAL_COMPOSE_SERVICES["tinyauth"]],
                expected_service="tinyauth",
                expected_architecture=lock["platform"]["architecture"],
            )
        )

    lock_sha = hashlib.sha256(lock_raw).hexdigest()
    observed_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    document = {
        "schema_version": 1,
        "manifest_type": "server-deployment-runtime-image-readback",
        "status": "VERIFIED",
        "observed_at": observed_at,
        "lock_path": str(Path(lock_path)),
        "lock_sha256": lock_sha,
        "platform": lock["platform"],
        "container_count": len(records),
        "containers": sorted(records, key=lambda item: (item["compose_service"], item["container"])),
    }
    evidence_path, evidence_sha = _publish_evidence(evidence_dir, document)
    return {
        "status": "VERIFIED",
        "lock_sha256": lock_sha,
        "evidence_path": evidence_path,
        "evidence_sha256": evidence_sha,
        "container_count": len(records),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", required=True, help="immutable dependency lock produced before install")
    parser.add_argument("--evidence-dir", required=True, help="private directory under the dependency lock store")
    parser.add_argument("--docker", default="docker", help="Docker CLI path (default: docker)")
    args = parser.parse_args(argv)
    try:
        result = verify_runtime_image_readback(args.lock, args.evidence_dir, docker=args.docker)
    except (RuntimeReadbackError, DependencyLockError, dependency_lock_gate.DependencyLockGateError,
            dependency_lock_producer.DependencyLockProducerError, OSError, ValueError) as exc:
        print(f"RUNTIME DEPENDENCY READ-BACK BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
