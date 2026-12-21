#!/usr/bin/env python3
"""Fixture-only adversarial tests for the Compose dependency-lock gate."""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import dependency_lock_gate as gate
from dependency_lock import canonical_bytes


IMAGE_DIGEST = "sha256:" + "1" * 64
IMAGE_REFERENCE = "docker.io/remnawave/backend@" + IMAGE_DIGEST


def valid_lock() -> dict:
    return {
        "schema_version": 1,
        "manifest_type": "server-deployment-dependency-lock",
        "created_at": "2026-12-21T02:00:00Z",
        "platform": {
            "distribution": "ubuntu",
            "release": "24.04",
            "architecture": "amd64",
        },
        "dependencies": [
            {
                "id": "remnawave/backend",
                "kind": "oci-image",
                "selection": {"policy": "latest", "requested": "3"},
                "resolved": {
                    "repository": "docker.io/remnawave/backend",
                    "version": "3.8.4",
                    "digest": IMAGE_DIGEST,
                    "reference": IMAGE_REFERENCE,
                    "architecture": "amd64",
                },
            }
        ],
    }


def compose_document() -> dict:
    return {
        "services": {
            "backend": {
                "image": IMAGE_REFERENCE,
                "restart": "unless-stopped",
            }
        }
    }


def evaluate(document: dict | None = None, raw: bytes | None = None, **host) -> dict:
    lock = valid_lock() if document is None else document
    lock_bytes = canonical_bytes(lock)
    compose_bytes = raw if raw is not None else json.dumps(
        compose_document(), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    defaults = {
        "host_distribution": "ubuntu",
        "host_release": "24.04",
        "host_architecture": "amd64",
    }
    defaults.update(host)
    return gate.validate_compose_binding(lock, lock_bytes, compose_bytes, **defaults)


class DependencyLockComposeGateTests(unittest.TestCase):
    def test_host_platform_is_detected_from_os_release_and_machine(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "os-release"
            path.write_text(
                'NAME="Ubuntu Server"\nID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                gate.detect_host_platform(path, machine="x86_64"),
                {"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            )
            self.assertEqual(
                gate.detect_host_platform(path, machine="aarch64"),
                {"distribution": "ubuntu", "release": "24.04", "architecture": "arm64"},
            )

    def test_host_platform_rejects_duplicate_or_unsupported_identity(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "os-release"
            path.write_text("ID=ubuntu\nID=debian\nVERSION_ID=24.04\n", encoding="utf-8")
            with self.assertRaisesRegex(gate.DependencyLockGateError, "duplicate ID"):
                gate.detect_host_platform(path, machine="x86_64")
            path.write_text("ID=ubuntu\nVERSION_ID=24.04\n", encoding="utf-8")
            with self.assertRaisesRegex(gate.DependencyLockGateError, "unsupported host machine"):
                gate.detect_host_platform(path, machine="mips64")

    def test_digest_bound_compose_images_match_the_lock(self) -> None:
        result = evaluate()
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["service_count"], 1)
        self.assertEqual(result["services"][0], {
            "service": "backend",
            "image": IMAGE_REFERENCE,
        })

    def test_mutable_tag_is_rejected(self) -> None:
        compose = compose_document()
        compose["services"]["backend"]["image"] = "docker.io/remnawave/backend:3"
        with self.assertRaisesRegex(gate.DependencyLockGateError, "not repository@sha256"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_digest_that_is_not_in_the_lock_is_rejected(self) -> None:
        compose = compose_document()
        compose["services"]["backend"]["image"] = (
            "docker.io/remnawave/backend@sha256:" + "2" * 64
        )
        with self.assertRaisesRegex(gate.DependencyLockGateError, "absent from the dependency lock"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_host_platform_must_match_lock_platform(self) -> None:
        for host in (
            {"host_distribution": "debian"},
            {"host_release": "22.04"},
            {"host_architecture": "arm64"},
        ):
            with self.subTest(host=host):
                with self.assertRaisesRegex(gate.DependencyLockGateError, "do not match"):
                    evaluate(**host)

    def test_explicit_compose_platform_must_match_lock_architecture(self) -> None:
        compose = compose_document()
        compose["services"]["backend"]["platform"] = "linux/arm64"
        with self.assertRaisesRegex(gate.DependencyLockGateError, "platform must equal"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_build_context_is_rejected_even_when_image_is_pinned(self) -> None:
        compose = compose_document()
        compose["services"]["backend"]["build"] = {"context": "."}
        with self.assertRaisesRegex(gate.DependencyLockGateError, "build context"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_service_without_image_is_rejected(self) -> None:
        compose = {"services": {"backend": {"restart": "unless-stopped"}}}
        with self.assertRaisesRegex(gate.DependencyLockGateError, "must declare an image"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_pull_policy_build_is_rejected(self) -> None:
        compose = compose_document()
        compose["services"]["backend"]["pull_policy"] = "build"
        with self.assertRaisesRegex(gate.DependencyLockGateError, "pull_policy=build"):
            evaluate(raw=json.dumps(compose).encode("utf-8"))

    def test_empty_services_and_non_object_root_are_rejected(self) -> None:
        for raw in (b'{"services":{}}', b'[]'):
            with self.subTest(raw=raw):
                with self.assertRaises(gate.DependencyLockGateError):
                    evaluate(raw=raw)

    def test_duplicate_json_keys_are_rejected(self) -> None:
        raw = (
            b'{"services":{"backend":{"image":"' + IMAGE_REFERENCE.encode("ascii")
            + b'"},"backend":{"image":"' + IMAGE_REFERENCE.encode("ascii") + b'"}}}'
        )
        with self.assertRaisesRegex(gate.DependencyLockGateError, "duplicate object key"):
            evaluate(raw=raw)

    def test_noncanonical_lock_bytes_are_rejected(self) -> None:
        lock = valid_lock()
        noncanonical = json.dumps(lock, indent=2).encode("utf-8")
        with self.assertRaisesRegex(gate.DependencyLockGateError, "not the canonical bytes"):
            gate.validate_compose_binding(
                lock,
                noncanonical,
                json.dumps(compose_document()).encode("utf-8"),
                host_distribution="ubuntu",
                host_release="24.04",
                host_architecture="amd64",
            )

    def test_oversized_compose_config_is_rejected(self) -> None:
        with self.assertRaisesRegex(gate.DependencyLockGateError, "at most"):
            evaluate(raw=b" " * (gate.MAX_COMPOSE_BYTES + 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
