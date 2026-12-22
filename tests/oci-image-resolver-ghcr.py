#!/usr/bin/env python3
"""Behavioral tests for GHCR anonymous token and blob redirect handling."""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from dependency_lock import validate_lock  # noqa: E402
from oci_image_resolver import OCI_MANIFEST, OCIResolutionError, resolve_oci_image  # noqa: E402


def sha(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def config(architecture: str = "amd64") -> bytes:
    return json.dumps({"architecture": architecture, "os": "linux"}).encode("utf-8")


def manifest(config_raw: bytes) -> bytes:
    return json.dumps({
        "schemaVersion": 2,
        "mediaType": OCI_MANIFEST,
        "config": {
            "mediaType": "application/vnd.oci.image.config.v1+json",
            "digest": sha(config_raw),
            "size": len(config_raw),
        },
        "layers": [],
    }).encode("utf-8")


class FakeGHCR:
    def __init__(self, *, architecture: str = "amd64", redirect_host: str = "pkg-containers.githubusercontent.com"):
        self.config_raw = config(architecture)
        self.manifest_raw = manifest(self.config_raw)
        self.redirect_host = redirect_host
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]):
        self.calls.append((url, dict(headers)))
        parsed = urlsplit(url)
        if parsed.netloc == "ghcr.io" and parsed.path == "/token":
            query = parse_qs(parsed.query)
            assert query.get("service") == ["ghcr.io"]
            assert query.get("scope") == ["repository:maposia/remnawave-tinyauth:pull"]
            assert "Authorization" not in headers
            return 200, {"Content-Type": "application/json"}, b'{"token":"ghcr-fixture-token"}'

        if parsed.netloc == "ghcr.io" and parsed.path.endswith("/manifests/v5"):
            assert headers.get("Authorization") == "Bearer ghcr-fixture-token"
            return 200, {
                "Content-Type": OCI_MANIFEST,
                "Docker-Content-Digest": sha(self.manifest_raw),
            }, self.manifest_raw

        if parsed.netloc == "ghcr.io" and "/blobs/" in parsed.path:
            assert headers.get("Authorization") == "Bearer ghcr-fixture-token"
            blob_digest = parsed.path.rsplit("/", 1)[-1]
            assert blob_digest == sha(self.config_raw)
            return 307, {
                "Location": f"https://{self.redirect_host}/objects/{blob_digest}?sig=fixture",
            }, b""

        if parsed.netloc == "pkg-containers.githubusercontent.com":
            assert "Authorization" not in headers, "GHCR bearer token must not be forwarded to the blob CDN"
            return 200, {
                "Content-Type": "application/octet-stream",
                "Docker-Content-Digest": sha(self.config_raw),
            }, self.config_raw

        raise AssertionError(f"unexpected registry URL: {url}")


class GHCRResolverTests(unittest.TestCase):
    def test_resolves_public_ghcr_image_and_validates_blob_redirect(self) -> None:
        fake = FakeGHCR()
        entry = resolve_oci_image(
            "ghcr.io/maposia/remnawave-tinyauth:v5",
            "remnawave/tinyauth",
            "pinned",
            "amd64",
            fetcher=fake,
        )
        validate_lock({
            "schema_version": 1,
            "manifest_type": "server-deployment-dependency-lock",
            "created_at": "2026-12-23T00:00:00Z",
            "platform": {"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
            "dependencies": [entry],
        })
        digest = entry["resolved"]["digest"]
        self.assertEqual(entry["resolved"]["repository"], "ghcr.io/maposia/remnawave-tinyauth")
        self.assertEqual(entry["resolved"]["version"], "v5")
        self.assertEqual(entry["resolved"]["reference"], f"ghcr.io/maposia/remnawave-tinyauth@{digest}")
        self.assertTrue(any(urlsplit(url).path == "/token" for url, _ in fake.calls))
        self.assertTrue(any(urlsplit(url).netloc == "pkg-containers.githubusercontent.com" for url, _ in fake.calls))
        self.assertTrue(all(
            "Authorization" not in headers
            for url, headers in fake.calls
            if urlsplit(url).netloc == "pkg-containers.githubusercontent.com"
        ))

    def test_rejects_untrusted_ghcr_blob_redirect_before_following(self) -> None:
        fake = FakeGHCR(redirect_host="attacker.invalid")
        with self.assertRaisesRegex(OCIResolutionError, "outside the approved container registry CDN allowlist"):
            resolve_oci_image(
                "ghcr.io/maposia/remnawave-tinyauth:v5",
                "remnawave/tinyauth",
                "pinned",
                "amd64",
                fetcher=fake,
            )
        self.assertFalse(any(urlsplit(url).netloc == "attacker.invalid" for url, _ in fake.calls))

    def test_rejects_wrong_config_architecture(self) -> None:
        fake = FakeGHCR(architecture="arm64")
        with self.assertRaisesRegex(OCIResolutionError, "does not match linux/amd64"):
            resolve_oci_image(
                "ghcr.io/maposia/remnawave-tinyauth:v5",
                "remnawave/tinyauth",
                "pinned",
                "amd64",
                fetcher=fake,
            )

    def test_rejects_unapproved_registry_and_registry_port_without_network(self) -> None:
        calls = []
        def no_network(url, headers):
            calls.append(url)
            raise AssertionError("network must not be used for rejected references")
        for reference in ("registry.example.invalid/acme/app:1", "ghcr.io:5443/acme/app:1"):
            with self.subTest(reference=reference):
                with self.assertRaises(OCIResolutionError):
                    resolve_oci_image(reference, "acme/app", "pinned", "amd64", fetcher=no_network)
        self.assertEqual(calls, [])

    def test_rejects_unqualified_ghcr_repository_without_namespace(self) -> None:
        fake = FakeGHCR()
        with self.assertRaisesRegex(OCIResolutionError, "must include an owner namespace"):
            resolve_oci_image("ghcr.io/image:v5", "image", "pinned", "amd64", fetcher=fake)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
