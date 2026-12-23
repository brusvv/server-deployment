#!/usr/bin/env python3
"""Behavioral tests for post-install Docker RepoDigest lock read-back."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "checks"))

from dependency_lock import canonical_bytes
SPEC = importlib.util.spec_from_file_location(
    "remnawave_dependency_lock_readback",
    ROOT / "checks" / "remnawave-dependency-lock-readback.py",
)
assert SPEC is not None and SPEC.loader is not None
readback = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = readback
SPEC.loader.exec_module(readback)
RuntimeReadbackError = readback.RuntimeReadbackError
verify_runtime_image_readback = readback.verify_runtime_image_readback

PLATFORM = {"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"}
DEPENDENCIES = [
    ("oci/postgres", "postgres", "postgres:18.6"),
    ("oci/valkey", "valkey", "valkey/valkey:9.1.2-alpine"),
    ("oci/remnawave-backend", "remnawave/backend", "remnawave/backend:3"),
    ("oci/nginx", "nginx", "nginx:1.30"),
    ("oci/remnawave-subscription-page", "remnawave/subscription-page", "remnawave/subscription-page:latest"),
    ("oci/remnawave-node", "remnawave/node", "remnawave/node:latest"),
    ("oci/remnawave-tinyauth", "maposia/remnawave-tinyauth", "ghcr.io/maposia/remnawave-tinyauth:v5"),
]
CONTAINERS = {
    "remnawave-db": "oci/postgres",
    "remnawave-redis": "oci/valkey",
    "remnawave": "oci/remnawave-backend",
    "remnawave-nginx": "oci/nginx",
    "remnawave-subscription-page": "oci/remnawave-subscription-page",
    "remnanode": "oci/remnawave-node",
}


def _reference(dependency_id: str) -> str:
    _dependency, repository, _tag = next(x for x in DEPENDENCIES if x[0] == dependency_id)
    if repository == "postgres":
        repository = "docker.io/library/postgres"
    elif repository == "valkey/valkey":
        repository = "docker.io/valkey/valkey"
    elif repository == "nginx":
        repository = "docker.io/library/nginx"
    else:
        repository = "docker.io/" + repository
    if dependency_id == "oci/remnawave-tinyauth":
        repository = "ghcr.io/maposia/remnawave-tinyauth"
    digest = "sha256:" + hashlib.sha256(dependency_id.encode("ascii")).hexdigest()
    return f"{repository}@{digest}"


def _make_lock(path: pathlib.Path) -> dict[str, str]:
    entries = []
    refs = {}
    for dep_id, _repository, version in sorted(DEPENDENCIES):
        reference = _reference(dep_id)
        repository, digest = reference.rsplit("@", 1)
        refs[dep_id] = reference
        entries.append({
            "id": dep_id,
            "kind": "oci-image",
            "selection": {"policy": "pinned", "requested": version.split(":", 1)[-1]},
            "resolved": {
                "repository": repository,
                "version": version.split(":", 1)[-1],
                "digest": digest,
                "reference": reference,
                "architecture": "amd64",
            },
        })
    # Keep the id list sorted, as required by the canonical lock contract.
    entries.sort(key=lambda item: item["id"])
    doc = {
        "schema_version": 1,
        "manifest_type": "server-deployment-dependency-lock",
        "created_at": "2026-12-23T00:00:00Z",
        "platform": PLATFORM,
        "dependencies": entries,
    }
    path.write_bytes(canonical_bytes(doc))
    os.chmod(path, 0o600)
    return refs


def _docker_fixture(root: pathlib.Path, state: dict) -> pathlib.Path:
    path = root / "docker"
    path.write_text("""#!/usr/bin/env python3
import json, os, sys
state = json.loads(open(os.environ["FAKE_DOCKER_STATE"], encoding="utf-8").read())
args = sys.argv[1:]
if args[:1] == ["ps"]:
    names = state.get("tinyauth_names", [])
    if "--all" not in args:
        names = [name for name in names if state.get("containers", {}).get(name, {}).get("State", {}).get("Running") is True]
    sys.stdout.write("".join(name + "\\n" for name in names))
    raise SystemExit(0)
if args[:1] == ["inspect"]:
    name = args[-1]
    item = state.get("containers", {}).get(name)
    if item is None:
        raise SystemExit(1)
    sys.stdout.write(json.dumps(item))
    raise SystemExit(0)
if args[:2] == ["image", "inspect"]:
    image_id = args[-1]
    metadata = state.get("images", {}).get(image_id)
    if metadata is None:
        raise SystemExit(1)
    sys.stdout.write(json.dumps(metadata))
    raise SystemExit(0)
raise SystemExit(97)
""", encoding="utf-8")
    os.chmod(path, 0o700)
    return path


def _state(refs: dict[str, str], *, include_tinyauth: bool = False) -> dict:
    containers = {}
    images = {}
    for container, dep_id in CONTAINERS.items():
        ref = refs[dep_id]
        image_id = "sha256:" + hashlib.sha256(container.encode("ascii")).hexdigest()
        service = container
        containers[container] = {
            "Name": "/" + container,
            "State": {"Running": True},
            "Config": {
                "Image": ref,
                "Labels": {"com.docker.compose.service": service},
            },
            "Image": image_id,
        }
        images[image_id] = {"RepoDigests": [ref], "Os": "linux", "Architecture": "amd64"}
    tiny_names = []
    if include_tinyauth:
        container = "remnawave-tinyauth-1"
        dep_id = "oci/remnawave-tinyauth"
        ref = refs[dep_id]
        image_id = "sha256:" + hashlib.sha256(container.encode("ascii")).hexdigest()
        containers[container] = {
            "Name": "/" + container,
            "State": {"Running": True},
            "Config": {
                "Image": ref,
                "Labels": {"com.docker.compose.service": "tinyauth"},
            },
            "Image": image_id,
        }
        images[image_id] = {"RepoDigests": [ref], "Os": "linux", "Architecture": "amd64"}
        tiny_names = [container]
    return {"containers": containers, "images": images, "tinyauth_names": tiny_names}


def _run_case(state: dict, *, expected_ok: bool, include_tinyauth: bool = False):
    with tempfile.TemporaryDirectory(prefix="runtime-repo-digest-") as temp:
        root = pathlib.Path(temp)
        lock_dir = root / "locks"
        lock_dir.mkdir(mode=0o700)
        lock_path = lock_dir / "dependency-lock.json"
        refs = _make_lock(lock_path)
        state_path = root / "docker-state.json"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        docker = _docker_fixture(root, state)
        evidence_dir = lock_dir / "runtime-readback"
        try:
            with patch.dict(os.environ, {"FAKE_DOCKER_STATE": str(state_path)}):
                result = verify_runtime_image_readback(
                    lock_path,
                    evidence_dir,
                    docker=str(docker),
                    host_platform=PLATFORM,
                )
        except RuntimeReadbackError:
            if expected_ok:
                raise
            assert not evidence_dir.exists() or not list(evidence_dir.iterdir())
            return
        assert expected_ok, "runtime read-back should have failed closed"
        assert result["status"] == "VERIFIED"
        expected_count = 7 if include_tinyauth else 6
        assert result["container_count"] == expected_count
        evidence = pathlib.Path(result["evidence_path"])
        assert evidence.is_file()
        assert evidence.stat().st_mode & 0o777 == 0o600
        assert evidence.parent.stat().st_mode & 0o777 == 0o700
        doc = json.loads(evidence.read_text(encoding="utf-8"))
        assert doc["status"] == "VERIFIED"
        assert doc["lock_sha256"] == hashlib.sha256(lock_path.read_bytes()).hexdigest()
        assert len(doc["containers"]) == result["container_count"]
        assert all(item["status"] == "VERIFIED" for item in doc["containers"])


def test_all_required_containers_match_locked_repo_digest():
    _run_case(_state({dep: _reference(dep) for dep, *_ in DEPENDENCIES}), expected_ok=True)


def test_optional_tinyauth_container_is_verified_when_running():
    _run_case(
        _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES}, include_tinyauth=True),
        expected_ok=True,
        include_tinyauth=True,
    )


def test_mutable_config_image_is_rejected():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES})
    state["containers"]["remnawave"]["Config"]["Image"] = "remnawave/backend:3"
    _run_case(state, expected_ok=False)


def test_missing_repo_digest_is_rejected():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES})
    image_id = state["containers"]["remnawave"]["Image"]
    state["images"][image_id]["RepoDigests"] = []
    _run_case(state, expected_ok=False)


def test_wrong_repo_digest_is_rejected():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES})
    image_id = state["containers"]["remnawave-db"]["Image"]
    state["images"][image_id]["RepoDigests"] = ["docker.io/library/postgres@sha256:" + "f" * 64]
    _run_case(state, expected_ok=False)


def test_runtime_image_architecture_mismatch_is_rejected():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES})
    image_id = state["containers"]["remnawave"]["Image"]
    state["images"][image_id]["Architecture"] = "arm64"
    _run_case(state, expected_ok=False)


def test_runtime_image_os_mismatch_is_rejected():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES})
    image_id = state["containers"]["remnawave"]["Image"]
    state["images"][image_id]["Os"] = "windows"
    _run_case(state, expected_ok=False)


def test_stopped_optional_tinyauth_container_is_not_ignored():
    state = _state({dep: _reference(dep) for dep, *_ in DEPENDENCIES}, include_tinyauth=True)
    state["containers"]["remnawave-tinyauth-1"]["State"]["Running"] = False
    _run_case(state, expected_ok=False, include_tinyauth=True)


def test_malformed_runtime_image_references_are_rejected():
    digest = "sha256:" + "a" * 64
    invalid = (
        "docker.io/library/postgres:18.6@" + digest,
        "docker.io//postgres@" + digest,
        "registry.example:abc/team/postgres@" + digest,
        "registry.example:65536/team/postgres@" + digest,
        "docker.io/library/постгрес@" + digest,
        "docker.io/library/postgres@@sha256:" + "b" * 64,
        "docker.io/library/postgres@sha512:" + "a" * 128,
    )
    for reference in invalid:
        with __import__("unittest").TestCase().subTest(reference=reference):
            with __import__("unittest").TestCase().assertRaises(RuntimeReadbackError):
                readback._normalize_digest_reference(reference)


def test_docker_failure_does_not_echo_stderr_secrets():
    from types import SimpleNamespace
    secret = "registry-password-should-not-leak"
    result = SimpleNamespace(returncode=1, stdout=b"", stderr=("authorization: " + secret).encode())
    with patch("remnawave_dependency_lock_readback.subprocess.run", return_value=result):
        try:
            readback._run_docker("docker", "ps")
        except RuntimeReadbackError as exc:
            assert secret not in str(exc)
            assert "exit code 1" in str(exc)
        else:
            raise AssertionError("Docker failure must be fail-closed")


def test_evidence_directory_fsync_failure_is_not_reported_as_success():
    from types import SimpleNamespace
    import stat

    with tempfile.TemporaryDirectory(prefix="runtime-evidence-fsync-") as temp:
        root = pathlib.Path(temp)
        lock_dir = root / "locks"
        lock_dir.mkdir(mode=0o700)
        lock_path = lock_dir / "dependency-lock.json"
        refs = _make_lock(lock_path)
        state = _state(refs)
        state_path = root / "docker-state.json"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        docker = _docker_fixture(root, state)
        evidence_dir = lock_dir / "runtime-readback"
        real_fsync = os.fsync
        directory_fsyncs = 0

        def fail_after_evidence_link(fd):
            nonlocal directory_fsyncs
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                directory_fsyncs += 1
                if directory_fsyncs == 2:
                    raise OSError(5, "injected evidence directory fsync failure")
            return real_fsync(fd)

        with patch.dict(os.environ, {"FAKE_DOCKER_STATE": str(state_path)}):
            with patch("remnawave_dependency_lock_readback.os.fsync", side_effect=fail_after_evidence_link):
                try:
                    verify_runtime_image_readback(
                        lock_path,
                        evidence_dir,
                        docker=str(docker),
                        host_platform=PLATFORM,
                    )
                except RuntimeReadbackError as exc:
                    assert "runtime evidence publication failed" in str(exc)
                else:
                    raise AssertionError("uncertain evidence publication must not return VERIFIED")

        assert directory_fsyncs == 2
        candidates = list(evidence_dir.glob("container-readback-*.json"))
        assert len(candidates) == 1
        candidate = candidates[0]
        assert candidate.stat().st_mode & 0o777 == 0o600
        document = json.loads(candidate.read_text(encoding="utf-8"))
        assert document["status"] == "VERIFIED"
        assert document["lock_sha256"] == hashlib.sha256(lock_path.read_bytes()).hexdigest()
        assert not list(evidence_dir.glob(".readback.tmp.*"))


def test_platform_mismatch_is_rejected():
    with tempfile.TemporaryDirectory(prefix="runtime-repo-digest-") as temp:
        root = pathlib.Path(temp)
        lock_dir = root / "locks"
        lock_dir.mkdir(mode=0o700)
        lock_path = lock_dir / "dependency-lock.json"
        refs = _make_lock(lock_path)
        state = _state(refs)
        docker = _docker_fixture(root, state)
        with __import__("unittest").TestCase().assertRaisesRegex(RuntimeReadbackError, "host distribution/release/architecture"):
            verify_runtime_image_readback(lock_path, lock_dir / "runtime-readback", docker=str(docker), host_platform={"distribution": "debian", "release": "12", "architecture": "amd64"})


if __name__ == "__main__":
    tests = [
        test_all_required_containers_match_locked_repo_digest,
        test_optional_tinyauth_container_is_verified_when_running,
        test_mutable_config_image_is_rejected,
        test_missing_repo_digest_is_rejected,
        test_wrong_repo_digest_is_rejected,
        test_platform_mismatch_is_rejected,
        test_runtime_image_architecture_mismatch_is_rejected,
        test_runtime_image_os_mismatch_is_rejected,
        test_stopped_optional_tinyauth_container_is_not_ignored,
        test_malformed_runtime_image_references_are_rejected,
        test_docker_failure_does_not_echo_stderr_secrets,
        test_evidence_directory_fsync_failure_is_not_reported_as_success,
    ]
    for test in tests:
        test()
    print("runtime dependency lock read-back behavioral tests passed (12 cases).")
