#!/usr/bin/env python3
"""Mocked registry tests for the read-only Docker Hub OCI resolver."""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import unittest
from urllib.parse import urlsplit, parse_qs

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from dependency_lock import validate_lock  # noqa: E402
from oci_image_resolver import (  # noqa: E402
    OCI_INDEX,
    OCI_MANIFEST,
    OCIResolutionError,
    resolve_oci_image,
)

TOKEN_URL_HOST = "auth.docker.io"
ARCH = "amd64"


def digest(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


def config_body(architecture: str = "amd64", os_name: str = "linux") -> bytes:
    return json.dumps({"architecture": architecture, "os": os_name}).encode()


def image_manifest(config: bytes) -> bytes:
    config_digest = digest(config)
    return json.dumps({
        "schemaVersion": 2,
        "mediaType": OCI_MANIFEST,
        "config": {
            "mediaType": "application/vnd.oci.image.config.v1+json",
            "digest": config_digest,
            "size": len(config),
        },
        "layers": [],
    }).encode()


def image_index(platforms: list[tuple[str, str, bytes]]) -> tuple[bytes, dict[str, bytes]]:
    manifests = []
    children = {}
    for os_name, architecture, config in platforms:
        child = image_manifest(config)
        child_digest = digest(child)
        manifests.append({
            "mediaType": OCI_MANIFEST,
            "digest": child_digest,
            "size": len(child),
            "platform": {"os": os_name, "architecture": architecture},
        })
        children[child_digest] = child
    index = json.dumps({
        "schemaVersion": 2,
        "mediaType": OCI_INDEX,
        "manifests": manifests,
    }).encode()
    return index, children


class FakeRegistry:
    def __init__(
        self,
        *,
        index: bytes | None = None,
        single_manifest: bytes | None = None,
        children: dict[str, bytes] | None = None,
        configs: dict[str, bytes] | None = None,
        token_status: int = 200,
        manifest_status: int = 200,
        wrong_manifest_header: bool = False,
        blob_redirect: bool = False,
        redirect_host: str = "production.cloudfront.docker.com",
    ):
        self.index = index
        self.single_manifest = single_manifest
        self.children = children or {}
        self.configs = configs or {}
        self.token_status = token_status
        self.manifest_status = manifest_status
        self.wrong_manifest_header = wrong_manifest_header
        self.blob_redirect = blob_redirect
        self.redirect_host = redirect_host
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]):
        self.calls.append((url, dict(headers)))
        parsed = urlsplit(url)
        if parsed.netloc == TOKEN_URL_HOST:
            if self.token_status != 200:
                return self.token_status, {}, b"{}"
            query = parse_qs(parsed.query)
            assert query["service"] == ["registry.docker.io"]
            scope = query["scope"][0]
            assert scope.startswith("repository:") and scope.endswith(":pull")
            return 200, {"Content-Type": "application/json"}, b'{"token":"fixture-token"}'

        if parsed.netloc in {"production.cloudflare.docker.com", "production.cloudfront.docker.com", "cdn.docker.io"} or parsed.netloc == self.redirect_host:
            assert "Authorization" not in headers, "registry bearer token must not be forwarded to the CDN"
            requested = parsed.path.split("/")
            blob_digest = next((part for part in requested if part.startswith("sha256:")), "")
            body = self.configs.get(blob_digest)
            if body is None:
                return 404, {}, b""
            return 200, {
                "Content-Type": "application/octet-stream",
                "Docker-Content-Digest": digest(body),
            }, body

        assert url.startswith("https://registry-1.docker.io/v2/")
        assert headers.get("Authorization") == "Bearer fixture-token"
        if "/manifests/" in parsed.path:
            requested = parsed.path.rsplit("/", 1)[1]
            if requested in {"3", "18.6"}:
                if self.manifest_status != 200:
                    return self.manifest_status, {}, b""
                if self.index is not None:
                    body = self.index
                    media_type = OCI_INDEX
                else:
                    body = self.single_manifest or b""
                    media_type = OCI_MANIFEST
                response_digest = digest(body)
                if self.wrong_manifest_header:
                    response_digest = "sha256:" + "0" * 64
                return 200, {
                    "Content-Type": media_type,
                    "Docker-Content-Digest": response_digest,
                }, body
            body = self.children.get(requested)
            if body is None:
                return 404, {}, b""
            return 200, {
                "Content-Type": OCI_MANIFEST,
                "Docker-Content-Digest": digest(body),
            }, body

        if "/blobs/" in parsed.path:
            requested = parsed.path.rsplit("/", 1)[1]
            body = self.configs.get(requested)
            if body is None:
                return 404, {}, b""
            if self.blob_redirect:
                location = f"https://{self.redirect_host}/registry-v2/blobs/{requested}/data?signature=fixture"
                return 307, {"Location": location}, b""
            return 200, {
                "Content-Type": "application/octet-stream",
                "Docker-Content-Digest": digest(body),
            }, body
        return 404, {}, b""


def validate_entry(entry: dict) -> None:
    validate_lock({
        "schema_version": 1,
        "manifest_type": "server-deployment-dependency-lock",
        "created_at": "2026-12-21T00:00:00Z",
        "platform": {"distribution": "ubuntu", "release": "24.04", "architecture": ARCH},
        "dependencies": [entry],
    })


class OCIImageResolverTests(unittest.TestCase):
    def test_resolves_index_tag_to_immutable_lock_entry(self) -> None:
        amd_config = config_body("amd64")
        arm_config = config_body("arm64")
        index, children = image_index([
            ("linux", "amd64", amd_config),
            ("linux", "arm64", arm_config),
        ])
        config_map = {digest(amd_config): amd_config, digest(arm_config): arm_config}
        fake = FakeRegistry(index=index, children=children, configs=config_map)
        entry = resolve_oci_image(
            "remnawave/backend:3",
            "remnawave/backend",
            "latest",
            "amd64",
            fetcher=fake,
        )
        validate_entry(entry)
        self.assertEqual(entry["resolved"]["repository"], "docker.io/remnawave/backend")
        self.assertEqual(entry["resolved"]["version"], "3")
        self.assertEqual(entry["resolved"]["architecture"], "amd64")
        self.assertEqual(entry["resolved"]["reference"], (
            "docker.io/remnawave/backend@" + entry["resolved"]["digest"]
        ))
        self.assertRegex(entry["resolved"]["digest"], r"^sha256:[0-9a-f]{64}$")
        self.assertTrue(any("auth.docker.io" in call[0] for call in fake.calls))
        self.assertTrue(any("Authorization" in call[1] for call in fake.calls))

    def test_manifest_rejects_duplicate_json_object_keys(self) -> None:
        duplicate_payloads = (
            b'{"schemaVersion":2,"schemaVersion":2}',
            b'{"schemaVersion":2,"config":{"digest":"first","digest":"second"}}',
        )
        for payload in duplicate_payloads:
            with self.subTest(payload=payload):
                fake = FakeRegistry(single_manifest=payload, configs={})
                with self.assertRaisesRegex(OCIResolutionError, "duplicate JSON object key"):
                    resolve_oci_image(
                        "remnawave/backend:3",
                        "remnawave/backend",
                        "latest",
                        "amd64",
                        fetcher=fake,
                    )
                self.assertEqual(len(fake.calls), 2)

    def test_short_official_image_name_is_normalized_to_library_namespace(self) -> None:
        config = config_body()
        child = image_manifest(config)
        fake = FakeRegistry(single_manifest=child, configs={digest(config): config})
        entry = resolve_oci_image(
            "postgres:18.6",
            "postgres",
            "pinned",
            "amd64",
            fetcher=fake,
        )
        validate_entry(entry)
        self.assertEqual(entry["resolved"]["repository"], "docker.io/library/postgres")

    def test_explicit_docker_io_prefix_is_accepted(self) -> None:
        config = config_body()
        child = image_manifest(config)
        fake = FakeRegistry(single_manifest=child, configs={digest(config): config})
        entry = resolve_oci_image(
            "docker.io/remnawave/backend:3",
            "remnawave/backend",
            "pinned",
            "amd64",
            fetcher=fake,
        )
        validate_entry(entry)

    def test_index_must_contain_exactly_one_target_platform(self) -> None:
        index, children = image_index([("linux", "arm64", config_body("arm64"))])
        fake = FakeRegistry(index=index, children=children, configs={})
        with self.assertRaisesRegex(OCIResolutionError, "exactly one linux/amd64"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_duplicate_platform_descriptors_are_rejected_as_ambiguous(self) -> None:
        index, children = image_index([
            ("linux", "amd64", config_body()),
            ("linux", "amd64", config_body()),
        ])
        fake = FakeRegistry(index=index, children=children, configs={digest(config_body()): config_body()})
        with self.assertRaisesRegex(OCIResolutionError, "exactly one linux/amd64"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_single_manifest_config_must_match_target_platform(self) -> None:
        config = config_body("arm64")
        child = image_manifest(config)
        fake = FakeRegistry(single_manifest=child, configs={digest(config): config})
        with self.assertRaisesRegex(OCIResolutionError, "does not match linux/amd64"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_config_blob_follows_approved_docker_cdn_redirect_without_bearer_token(self) -> None:
        for redirect_host in (
            "production.cloudfront.docker.com",
            "production.cloudflare.docker.com",
            "cdn.docker.io",
        ):
            with self.subTest(redirect_host=redirect_host):
                config = config_body()
                child = image_manifest(config)
                fake = FakeRegistry(
                    single_manifest=child,
                    configs={digest(config): config},
                    blob_redirect=True,
                    redirect_host=redirect_host,
                )
                entry = resolve_oci_image(
                    "remnawave/backend:3",
                    "remnawave/backend",
                    "latest",
                    "amd64",
                    fetcher=fake,
                )
                validate_entry(entry)
                cdn_calls = [
                    headers for url, headers in fake.calls
                    if urlsplit(url).netloc == redirect_host
                ]
                self.assertEqual(len(cdn_calls), 1)
                self.assertNotIn("Authorization", cdn_calls[0])

    def test_config_blob_rejects_untrusted_cdn_redirect_host(self) -> None:
        config = config_body()
        child = image_manifest(config)
        fake = FakeRegistry(
            single_manifest=child,
            configs={digest(config): config},
            blob_redirect=True,
            redirect_host="attacker.example.invalid",
        )
        with self.assertRaisesRegex(OCIResolutionError, "outside the approved Docker Hub CDN allowlist"):
            resolve_oci_image(
                "remnawave/backend:3",
                "remnawave/backend",
                "latest",
                "amd64",
                fetcher=fake,
            )
        self.assertEqual(len(fake.calls), 3)
        self.assertTrue(all(urlsplit(url).netloc != "attacker.example.invalid" for url, _ in fake.calls))

    def test_wrong_registry_digest_header_is_rejected(self) -> None:
        config = config_body()
        child = image_manifest(config)
        fake = FakeRegistry(single_manifest=child, configs={digest(config): config}, wrong_manifest_header=True)
        with self.assertRaisesRegex(OCIResolutionError, "Docker-Content-Digest does not match"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_unsupported_registry_host_is_rejected_before_network(self) -> None:
        fake = FakeRegistry(single_manifest=b"{}", configs={})
        with self.assertRaisesRegex(OCIResolutionError, "only Docker Hub"):
            resolve_oci_image("registry.example.invalid/org/image:1.0", "org/image", "pinned", "amd64", fetcher=fake)
        self.assertEqual(fake.calls, [])

    def test_implicit_latest_is_rejected(self) -> None:
        fake = FakeRegistry(single_manifest=b"{}", configs={})
        with self.assertRaisesRegex(OCIResolutionError, "explicit tag"):
            resolve_oci_image("remnawave/backend", "remnawave/backend", "latest", "amd64", fetcher=fake)
        self.assertEqual(fake.calls, [])

    def test_pinned_policy_must_match_requested_tag(self) -> None:
        fake = FakeRegistry(single_manifest=b"{}", configs={})
        with self.assertRaisesRegex(OCIResolutionError, "pinned selection"):
            resolve_oci_image(
                "remnawave/backend:3",
                "remnawave/backend",
                "pinned",
                "amd64",
                requested="latest",
                fetcher=fake,
            )
        self.assertEqual(fake.calls, [])

    def test_registry_auth_failure_is_fail_closed(self) -> None:
        fake = FakeRegistry(single_manifest=b"{}", token_status=401)
        with self.assertRaisesRegex(OCIResolutionError, "token request.*status 401"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_manifest_http_failure_is_not_an_empty_lock_entry(self) -> None:
        fake = FakeRegistry(single_manifest=b"{}", manifest_status=404)
        with self.assertRaisesRegex(OCIResolutionError, "manifest request.*status 404"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=fake)

    def test_non_success_registry_responses_never_create_lock_entries(self) -> None:
        calls = []
        def redirecting_fetch(url, headers):
            calls.append(url)
            if "auth.docker.io" in url:
                return 200, {"Content-Type": "application/json"}, b'{"token":"fixture-token"}'
            return 302, {"Location": "https://untrusted.example.invalid/redirect"}, b""
        with self.assertRaisesRegex(OCIResolutionError, "status 302"):
            resolve_oci_image("remnawave/backend:3", "remnawave/backend", "latest", "amd64", fetcher=redirecting_fetch)
        self.assertEqual(len(calls), 2)

    def test_requested_policy_value_is_preserved_in_lock_entry(self) -> None:
        config = config_body()
        child = image_manifest(config)
        fake = FakeRegistry(single_manifest=child, configs={digest(config): config})
        entry = resolve_oci_image(
            "remnawave/backend:3",
            "remnawave/backend",
            "custom",
            "amd64",
            requested="operator-reviewed-backend-channel-3",
            fetcher=fake,
        )
        validate_entry(entry)
        self.assertEqual(entry["selection"]["requested"], "operator-reviewed-backend-channel-3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
