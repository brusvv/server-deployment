#!/usr/bin/env python3
"""Read-only Docker Hub and GHCR tag resolver for immutable OCI lock entries.

Only public Docker Hub/GHCR repositories are supported in this resolver.
The command performs GET requests only. It never pulls, installs, writes or
changes Docker Compose. Registry metadata and the selected platform are
validated before returning repository@sha256:<manifest digest>.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

DOCKER_REGISTRY_HOST = "registry-1.docker.io"
DOCKER_AUTH_URL = "https://auth.docker.io/token"
DOCKER_REGISTRY_BASE = f"https://{DOCKER_REGISTRY_HOST}"
GHCR_REGISTRY_HOST = "ghcr.io"
GHCR_AUTH_URL = "https://ghcr.io/token"
GHCR_REGISTRY_BASE = "https://ghcr.io"
USER_AGENT = "server-deployment-oci-lock-resolver/2"
MAX_HTTP_BODY = 4 * 1024 * 1024
MAX_CONFIG_BODY = 2 * 1024 * 1024
TOKEN_MAX_LENGTH = 16 * 1024
TOKEN_RE = re.compile(r"^[A-Za-z0-9._~+/-]+={0,2}$")

POLICIES = {"latest", "pinned", "custom"}
ARCHITECTURES = {"amd64", "arm64"}
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
REPOSITORY_RE = re.compile(
    r"^[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*$"
)
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

OCI_INDEX = "application/vnd.oci.image.index.v1+json"
DOCKER_INDEX = "application/vnd.docker.distribution.manifest.list.v2+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
ACCEPT_MANIFESTS = ", ".join((OCI_INDEX, DOCKER_INDEX, OCI_MANIFEST, DOCKER_MANIFEST))


class OCIResolutionError(ValueError):
    """Raised when an OCI image reference or registry response is unsafe."""


Fetcher = Callable[[str, Mapping[str, str]], tuple[int, Mapping[str, str], bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow registry redirects to an unreviewed host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def _default_fetch(url: str, headers: Mapping[str, str]) -> tuple[int, Mapping[str, str], bytes]:
    request = urllib.request.Request(
        url,
        headers={
            **dict(headers),
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with _OPENER.open(request, timeout=20) as response:
            return response.status, dict(response.headers.items()), response.read(MAX_HTTP_BODY + 1)
    except urllib.error.HTTPError as exc:
        # Return the status to the caller; do not follow redirects or expose
        # response bodies/tokens in diagnostics.
        return exc.code, dict(exc.headers.items()), exc.read(MAX_HTTP_BODY + 1)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        raise OCIResolutionError(
            f"HTTPS request failed for {urllib.parse.urlsplit(url).netloc}: {type(exc).__name__}"
        ) from exc


def _header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == target and isinstance(value, str):
            return value
    return None


def _fail(message: str) -> None:
    raise OCIResolutionError(message)


DOCKER_CDN_HOSTS = {
    "cdn.docker.io",
    "production.cloudflare.docker.com",  # legacy Docker Hub CDN
    "production.cloudfront.docker.com",  # current Docker Hub CloudFront CDN
}
GHCR_CDN_HOSTS = {"pkg-containers.githubusercontent.com"}


def _call_fetcher(
    fetcher: Fetcher,
    url: str,
    headers: Mapping[str, str],
    context: str,
) -> tuple[int, Mapping[str, str], bytes]:
    try:
        result = fetcher(url, headers)
    except OCIResolutionError:
        raise
    except Exception as exc:  # injected fetchers and test doubles must fail closed
        raise OCIResolutionError(f"{context}: request failed: {type(exc).__name__}") from exc
    if not isinstance(result, tuple) or len(result) != 3:
        _fail(f"{context}: fetcher returned an invalid response")
    return result


def _request(
    fetcher: Fetcher,
    url: str,
    headers: Mapping[str, str],
    *,
    context: str,
    max_bytes: int = MAX_HTTP_BODY,
    allowed_redirect_hosts: set[str] | None = None,
) -> tuple[Mapping[str, str], bytes]:
    status, response_headers, body = _call_fetcher(fetcher, url, headers, context)
    if type(status) is int and status in {301, 302, 303, 307, 308}:
        if not allowed_redirect_hosts or status not in {302, 307, 308}:
            _fail(f"{context}: HTTPS endpoint {urllib.parse.urlsplit(url).netloc} returned status {status}")
        location = _header(response_headers, "Location") if isinstance(response_headers, Mapping) else None
        if not isinstance(location, str) or not location or len(location) > 4096:
            _fail(f"{context}: blob redirect has no valid Location")
        try:
            target = urllib.parse.urlsplit(location)
            target_port = target.port
        except ValueError:
            _fail(f"{context}: blob redirect Location is malformed")
        if (
            target.scheme != "https"
            or target.hostname not in allowed_redirect_hosts
            or target.username is not None
            or target.password is not None
            or target.fragment
            or target_port not in {None, 443}
            or not target.path.startswith("/")
        ):
            registry_label = "Docker Hub" if allowed_redirect_hosts == DOCKER_CDN_HOSTS else "GHCR"
            _fail(f"{context}: blob redirect target is outside the approved {registry_label} CDN allowlist")
        # Never forward the registry bearer token or any caller-supplied headers
        # to the CDN. The content is trusted only after its descriptor digest is
        # recomputed below.
        status, response_headers, body = _call_fetcher(
            fetcher,
            location,
            {"Accept": "application/octet-stream"},
            context=f"{context} CDN redirect",
        )

    if type(status) is not int or status != 200:
        host = urllib.parse.urlsplit(url).netloc
        _fail(f"{context}: HTTPS endpoint {host} returned status {status}")
    if not isinstance(body, bytes):
        _fail(f"{context}: endpoint returned a non-byte response body")
    if len(body) > max_bytes:
        _fail(f"{context}: response exceeds the {max_bytes}-byte limit")
    if not isinstance(response_headers, Mapping):
        _fail(f"{context}: endpoint returned invalid response headers")
    return response_headers, body


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject ambiguous JSON objects returned by an OCI registry."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"response JSON contains duplicate JSON object key: {key}")
        result[key] = value
    return result


def _json_object(body: bytes, context: str) -> dict[str, Any]:
    try:
        value = json.loads(
            body.decode("utf-8", errors="strict"),
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError):
        _fail(f"{context}: response is not valid UTF-8 JSON")
    if not isinstance(value, dict):
        _fail(f"{context}: response JSON must be an object")
    return value


def _digest(body: bytes) -> str:
    return "sha256:" + hashlib.sha256(body).hexdigest()


def _verify_digest(body: bytes, expected: str | None, headers: Mapping[str, str], context: str) -> str:
    actual = _digest(body)
    if expected is not None and expected != actual:
        _fail(f"{context}: content does not match the descriptor SHA-256")
    advertised = _header(headers, "Docker-Content-Digest")
    if advertised is not None and advertised != actual:
        _fail(f"{context}: Docker-Content-Digest does not match the response bytes")
    return actual


def _media_type(headers: Mapping[str, str], payload: Mapping[str, Any]) -> str:
    header = _header(headers, "Content-Type") or ""
    result = header.split(";", 1)[0].strip().lower()
    declared = payload.get("mediaType")
    if result and declared is not None and (
        not isinstance(declared, str) or declared.lower() != result
    ):
        _fail("manifest mediaType does not match the HTTP Content-Type")
    if not result and isinstance(declared, str):
        result = declared.lower()
    return result


def _descriptor_digest(value: Any, context: str) -> str:
    if not isinstance(value, str) or DIGEST_RE.fullmatch(value) is None:
        _fail(f"{context}: descriptor digest must be lowercase SHA-256")
    return value


def _registry_settings(registry: str) -> tuple[str, str, str, set[str]]:
    if registry == "docker.io":
        return DOCKER_REGISTRY_BASE, DOCKER_AUTH_URL, "registry.docker.io", DOCKER_CDN_HOSTS
    if registry == "ghcr.io":
        return GHCR_REGISTRY_BASE, GHCR_AUTH_URL, "ghcr.io", GHCR_CDN_HOSTS
    _fail(f"unsupported OCI registry: {registry}")
    raise AssertionError("unreachable")


def _parse_reference(reference: str) -> tuple[str, str, str]:
    if not isinstance(reference, str) or not reference or len(reference) > 512:
        _fail("image reference must be a non-empty string of at most 512 characters")
    if reference != reference.strip() or not reference.isprintable():
        _fail("image reference contains whitespace padding or non-printable characters")
    if "@" in reference or reference.count(":") > 1:
        _fail("only explicit tag references for Docker Hub or GHCR are supported; digest and port forms are not accepted here")

    parts = reference.split("/")
    registry = "docker.io"
    if parts[0] in {"docker.io", "ghcr.io"}:
        registry = parts.pop(0)
    elif len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        _fail("only Docker Hub and ghcr.io image references are supported")

    if not parts or not parts[-1]:
        _fail("image reference has no repository/tag component")
    final = parts[-1]
    if ":" not in final:
        _fail("image references must include an explicit tag; implicit latest is forbidden")
    image_name, tag = final.rsplit(":", 1)
    if not image_name or TAG_RE.fullmatch(tag) is None:
        _fail("image tag is malformed")
    parts[-1] = image_name
    repository = "/".join(parts)
    if registry == "docker.io" and "/" not in repository:
        repository = "library/" + repository
    if registry == "ghcr.io" and "/" not in repository:
        _fail("GHCR image references must include an owner namespace")
    if REPOSITORY_RE.fullmatch(repository) is None:
        _fail(f"{registry} repository path must use canonical lower-case segments")
    return registry, repository, tag


def _token(fetcher: Fetcher, registry: str, repository: str) -> str:
    _registry_base, auth_url, service, _redirects = _registry_settings(registry)
    query_values = {
        "service": service,
        "scope": f"repository:{repository}:pull",
    }
    query = urllib.parse.urlencode(query_values)
    _, body = _request(
        fetcher,
        auth_url + "?" + query,
        {"Accept": "application/json"},
        context=f"{registry} token request",
        max_bytes=64 * 1024,
    )
    payload = _json_object(body, f"{registry} token response")
    token = payload.get("token") or payload.get("access_token")
    if not isinstance(token, str) or not token or len(token) > TOKEN_MAX_LENGTH:
        _fail(f"{registry} token response contains no valid pull token")
    if TOKEN_RE.fullmatch(token) is None:
        _fail(f"{registry} token contains characters outside the accepted bearer-token alphabet")
    return token


def _validate_config(
    fetcher: Fetcher,
    token: str,
    repository: str,
    manifest: Mapping[str, Any],
    architecture: str,
    context: str,
    registry_base: str,
    redirect_hosts: set[str],
) -> None:
    config = manifest.get("config")
    if not isinstance(config, dict):
        _fail(f"{context}: image manifest has no config descriptor")
    expected = _descriptor_digest(config.get("digest"), f"{context}.config")
    if config.get("mediaType") not in {
        "application/vnd.oci.image.config.v1+json",
        "application/vnd.docker.container.image.v1+json",
    }:
        _fail(f"{context}: image config media type is unsupported")
    size = config.get("size")
    if type(size) is not int or size <= 0 or size > MAX_CONFIG_BODY:
        _fail(f"{context}: image config descriptor size is invalid")

    url = f"{registry_base}/v2/{repository}/blobs/{expected}"
    headers, body = _request(
        fetcher,
        url,
        {"Authorization": f"Bearer {token}", "Accept": "application/octet-stream"},
        context=f"{context} config blob",
        max_bytes=MAX_CONFIG_BODY,
        allowed_redirect_hosts=redirect_hosts,
    )
    if len(body) != size:
        _fail(f"{context}: image config size differs from its descriptor")
    _verify_digest(body, expected, headers, f"{context} config blob")
    payload = _json_object(body, f"{context} config blob")
    if payload.get("os") != "linux" or payload.get("architecture") != architecture:
        _fail(f"{context}: image config does not match linux/{architecture}")


def _validate_image_manifest(
    fetcher: Fetcher,
    token: str,
    repository: str,
    body: bytes,
    headers: Mapping[str, str],
    expected_digest: str,
    architecture: str,
    context: str,
    registry_base: str,
    redirect_hosts: set[str],
) -> None:
    _verify_digest(body, expected_digest, headers, context)
    manifest = _json_object(body, context)
    if manifest.get("schemaVersion") != 2:
        _fail(f"{context}: unsupported image manifest schema version")
    media_type = _media_type(headers, manifest)
    if media_type not in {OCI_MANIFEST, DOCKER_MANIFEST}:
        _fail(f"{context}: descriptor is not an OCI/Docker image manifest")
    _validate_config(fetcher, token, repository, manifest, architecture, context, registry_base, redirect_hosts)


def resolve_oci_image(
    reference: str,
    dependency_id: str,
    policy: str,
    architecture: str,
    *,
    requested: str | None = None,
    fetcher: Fetcher | None = None,
) -> dict[str, Any]:
    """Resolve a tagged Docker Hub or GHCR image to a verified immutable lock entry."""
    if policy not in POLICIES:
        _fail("selection policy must be latest, pinned or custom")
    if architecture not in ARCHITECTURES:
        _fail("supported OCI architectures are linux/amd64 and linux/arm64")
    if (
        not isinstance(dependency_id, str)
        or re.fullmatch(r"[a-z0-9][a-z0-9._/-]{0,127}", dependency_id) is None
        or ".." in dependency_id
        or "//" in dependency_id
    ):
        _fail("dependency id must be a canonical lower-case identifier")

    registry, repository, tag = _parse_reference(reference)
    registry_base, _auth_url, _service, redirect_hosts = _registry_settings(registry)
    requested_value = requested if requested is not None else tag
    if (
        not isinstance(requested_value, str)
        or not requested_value
        or len(requested_value) > 256
        or not requested_value.isprintable()
        or requested_value != requested_value.strip()
    ):
        _fail("selection requested value is invalid")
    if policy == "pinned" and requested_value != tag:
        _fail("pinned selection must equal the requested image tag")

    fetch = fetcher or _default_fetch
    token = _token(fetch, registry, repository)
    image_url = f"{registry_base}/v2/{repository}/manifests/{urllib.parse.quote(tag, safe='._-')}"
    accept_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": ACCEPT_MANIFESTS,
    }
    headers, body = _request(fetch, image_url, accept_headers, context=f"{registry} manifest request")
    root_digest = _verify_digest(body, None, headers, f"{registry} manifest")
    payload = _json_object(body, f"{registry} manifest")
    if payload.get("schemaVersion") != 2:
        _fail(f"{registry} manifest has an unsupported schema version")
    media_type = _media_type(headers, payload)

    if media_type in {OCI_INDEX, DOCKER_INDEX}:
        descriptors = payload.get("manifests")
        if not isinstance(descriptors, list) or not descriptors:
            _fail("image index has no platform manifests")
        matches = []
        for descriptor in descriptors:
            if not isinstance(descriptor, dict):
                continue
            platform = descriptor.get("platform")
            if (
                isinstance(platform, dict)
                and platform.get("os") == "linux"
                and platform.get("architecture") == architecture
            ):
                matches.append(descriptor)
        if len(matches) != 1:
            _fail(f"image index must contain exactly one linux/{architecture} manifest; found {len(matches)}")
        selected = matches[0]
        if selected.get("mediaType") not in {OCI_MANIFEST, DOCKER_MANIFEST}:
            _fail("image index target platform has an unsupported manifest media type")
        if architecture == "arm64" and selected.get("platform", {}).get("variant") not in {None, "", "v8"}:
            _fail("image index arm64 target has an unsupported platform variant")
        child_digest = _descriptor_digest(selected.get("digest"), "image index platform")
        child_size = selected.get("size")
        if type(child_size) is not int or child_size <= 0 or child_size > MAX_HTTP_BODY:
            _fail("image index platform manifest size is invalid")
        child_url = f"{registry_base}/v2/{repository}/manifests/{child_digest}"
        child_headers, child_body = _request(
            fetch,
            child_url,
            accept_headers,
            context=f"{registry} platform manifest",
        )
        if len(child_body) != child_size:
            _fail("platform manifest size differs from its image-index descriptor")
        _validate_image_manifest(
            fetch,
            token,
            repository,
            child_body,
            child_headers,
            child_digest,
            architecture,
            f"{registry} platform manifest",
            registry_base,
            redirect_hosts,
        )
    elif media_type in {OCI_MANIFEST, DOCKER_MANIFEST}:
        _validate_image_manifest(
            fetch,
            token,
            repository,
            body,
            headers,
            root_digest,
            architecture,
            f"{registry} image manifest",
            registry_base,
            redirect_hosts,
        )
    else:
        _fail(f"unsupported {registry} manifest media type: {media_type or 'missing'}")

    canonical_repository = registry + "/" + repository
    return {
        "id": dependency_id,
        "kind": "oci-image",
        "selection": {
            "policy": policy,
            "requested": requested_value,
        },
        "resolved": {
            "repository": canonical_repository,
            "version": tag,
            "digest": root_digest,
            "reference": f"{canonical_repository}@{root_digest}",
            "architecture": architecture,
        },
    }



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True, help="canonical dependency id")
    parser.add_argument("--reference", required=True, help="Docker Hub or GHCR image:tag (tag is mandatory)")
    parser.add_argument("--policy", choices=sorted(POLICIES), required=True)
    parser.add_argument("--requested", help="operator-facing selection value; defaults to the image tag")
    parser.add_argument("--architecture", choices=sorted(ARCHITECTURES), required=True)
    args = parser.parse_args(argv)
    try:
        entry = resolve_oci_image(
            args.reference,
            args.id,
            args.policy,
            args.architecture,
            requested=args.requested,
        )
    except OCIResolutionError as exc:
        print(f"OCI IMAGE RESOLUTION ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(entry, ensure_ascii=True, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
