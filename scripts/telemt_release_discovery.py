#!/usr/bin/env python3
"""Resolve stable Telemt releases from the official upstream without hiding failures.

The resolver is used by the reviewed MTProxyL bootstrap wrapper. It never
downloads or executes a Telemt binary. It returns an immutable tag/commit and
the official archive SHA-256 pin; the patched MTProxyL downloader must verify
both the published sidecar and downloaded bytes before extraction.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

REPOSITORY = "telemt/telemt"
API_ROOT = "https://api.github.com/repos/" + REPOSITORY
LATEST_URL = API_ROOT + "/releases/latest"
RELEASES_URL = API_ROOT + "/releases?per_page=100"
ATOM_URL = "https://github.com/" + REPOSITORY + "/releases.atom"
GIT_URL = "https://github.com/" + REPOSITORY + ".git"
SEMVER = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA1 = re.compile(r"^[0-9a-f]{40}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
ASSET = re.compile(r"^telemt-(?:x86_64(?:-v3)?|aarch64)-linux-(?:gnu|musl)\.tar\.gz$")


class DiscoveryError(RuntimeError):
    """Stable-release discovery failed closed."""


class TagIntegrityError(DiscoveryError):
    """An explicit mismatch in official release/tag identity; fallback is forbidden."""


def parse_version(tag: str) -> tuple[int, int, int] | None:
    match = SEMVER.fullmatch(tag) if isinstance(tag, str) else None
    return tuple(map(int, match.groups())) if match else None


def normalize_version(tag: str) -> str:
    parsed = parse_version(tag)
    if parsed is None:
        raise DiscoveryError("upstream returned a tag that is not stable X.Y.Z SemVer")
    return ".".join(str(part) for part in parsed)


def _default_fetch(url: str, timeout: float = 10.0) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"api.github.com", "github.com"}:
        raise DiscoveryError("refusing a non-official or non-HTTPS upstream URL")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json" if parsed.hostname == "api.github.com" else "*/*",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "server-deployment-telemt-release-check",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        final = urllib.parse.urlsplit(response.geturl())
        if final.scheme != "https":
            raise DiscoveryError("upstream redirect did not remain HTTPS")
        if parsed.hostname == "api.github.com":
            allowed = final.hostname == "api.github.com"
        else:
            allowed = final.hostname in {"github.com", "release-assets.githubusercontent.com"} or (
                isinstance(final.hostname, str) and final.hostname.endswith(".githubusercontent.com")
            )
        if not allowed:
            raise DiscoveryError("upstream redirect left the official GitHub download hosts")
        if response.status != 200:
            raise DiscoveryError("GitHub returned HTTP " + str(response.status))
        return response.read()


def _get(url: str, fetch: Callable[[str], bytes], attempts: int = 2,
         sleeper: Callable[[float], None] = time.sleep) -> bytes:
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            body = fetch(url)
            if not isinstance(body, (bytes, bytearray)) or not body:
                raise DiscoveryError("upstream returned an empty or non-byte response")
            return bytes(body)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in {403, 429, 500, 502, 503, 504}:
                break
        except (urllib.error.URLError, TimeoutError, OSError, DiscoveryError) as exc:
            last = exc
        if attempt + 1 < attempts:
            sleeper(0.25 * (attempt + 1))
    raise DiscoveryError(str(last or "upstream request failed"))


def _json(url: str, fetch: Callable[[str], bytes]) -> Any:
    try:
        value = json.loads(_get(url, fetch).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DiscoveryError("GitHub returned malformed JSON: " + str(exc)) from exc
    return value


def _stable_release(payload: Any, requested_version: str | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise DiscoveryError("GitHub release response is not a JSON object")
    tag = payload.get("tag_name")
    if parse_version(tag) is None:
        raise DiscoveryError("release tag is missing or is not stable X.Y.Z SemVer")
    if payload.get("draft") is True or payload.get("prerelease") is True:
        raise DiscoveryError("upstream release is draft or prerelease")
    if requested_version is not None and normalize_version(tag) != requested_version:
        raise TagIntegrityError("GitHub release tag does not match the requested stable version")
    expected_url = "https://github.com/" + REPOSITORY + "/releases/tag/" + tag
    html_url = payload.get("html_url")
    if html_url is not None and html_url != expected_url:
        raise TagIntegrityError("release metadata contains an unexpected official release URL")
    return payload


def _api_release(tag: str | None, fetch: Callable[[str], bytes]) -> dict[str, Any]:
    if tag is not None:
        candidates = [tag]
        if not tag.startswith("v"):
            candidates.append("v" + tag)
        errors = []
        for candidate in candidates:
            try:
                quoted = urllib.parse.quote(candidate, safe="")
                payload = _json(API_ROOT + "/releases/tags/" + quoted, fetch)
                return _stable_release(payload, tag)
            except TagIntegrityError:
                raise
            except DiscoveryError as exc:
                errors.append(candidate + ": " + str(exc))
        raise DiscoveryError("could not resolve requested stable release through GitHub Releases API: "
                             + "; ".join(errors))
    try:
        return _stable_release(_json(LATEST_URL, fetch))
    except TagIntegrityError:
        raise
    except DiscoveryError as primary:
        # A repository can have no "latest" release while still having older
        # stable releases. Query the official releases collection before using
        # the Atom/Git fallbacks.
        try:
            records = _json(RELEASES_URL, fetch)
            if not isinstance(records, list):
                raise DiscoveryError("GitHub releases collection is not a JSON array")
            stable = []
            for item in records:
                try:
                    stable.append(_stable_release(item))
                except DiscoveryError:
                    continue
            if not stable:
                raise DiscoveryError("GitHub releases collection contains no stable release")
            stable.sort(key=lambda item: parse_version(item["tag_name"]), reverse=True)
            return stable[0]
        except DiscoveryError as secondary:
            raise DiscoveryError("latest endpoint: " + str(primary) + "; releases collection: " + str(secondary)) from secondary


def _resolve_tag_api(tag: str, fetch: Callable[[str], bytes]) -> str:
    quoted = urllib.parse.quote(tag, safe="")
    ref = _json(API_ROOT + "/git/ref/tags/" + quoted, fetch)
    if not isinstance(ref, dict) or ref.get("ref") != "refs/tags/" + tag:
        raise TagIntegrityError("GitHub tag ref does not exactly match the requested tag")
    obj = ref.get("object")
    if not isinstance(obj, dict):
        raise TagIntegrityError("GitHub tag ref has no object")
    if obj.get("type") == "commit":
        sha = obj.get("sha")
        if isinstance(sha, str) and SHA1.fullmatch(sha):
            return sha
        raise TagIntegrityError("lightweight tag does not contain a valid commit SHA")
    if obj.get("type") != "tag" or not isinstance(obj.get("sha"), str) or not SHA1.fullmatch(obj["sha"]):
        raise TagIntegrityError("GitHub tag ref is neither a commit nor a valid annotated tag")
    tag_object = _json(API_ROOT + "/git/tags/" + obj["sha"], fetch)
    if not isinstance(tag_object, dict) or tag_object.get("tag") != tag:
        raise TagIntegrityError("annotated Git tag name does not match the release tag")
    target = tag_object.get("object")
    if not isinstance(target, dict) or target.get("type") != "commit":
        raise TagIntegrityError("annotated Git tag does not point directly to a commit")
    sha = target.get("sha")
    if not isinstance(sha, str) or not SHA1.fullmatch(sha):
        raise TagIntegrityError("annotated Git tag target is not a valid immutable commit")
    return sha


def _git_tags(run_git: Callable[..., Any]) -> dict[str, str]:
    result = run_git(
        ["git", "ls-remote", "--tags", GIT_URL],
        check=False, capture_output=True, text=True, timeout=20,
    )
    if result.returncode != 0:
        raise DiscoveryError("Git smart HTTP tag query failed: " + (result.stderr or "non-zero exit"))
    direct: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in (result.stdout or "").splitlines():
        fields = line.split()
        if len(fields) != 2:
            continue
        sha, ref = fields
        if not SHA1.fullmatch(sha) or not ref.startswith("refs/tags/"):
            continue
        ref_name = ref[len("refs/tags/"):]
        if ref_name.endswith("^{}"):
            peeled[ref_name[:-3]] = sha
        else:
            direct[ref_name] = sha
    tags: dict[str, str] = {}
    for tag, sha in direct.items():
        resolved = peeled.get(tag, sha)
        if parse_version(tag) is not None and SHA1.fullmatch(resolved):
            tags[tag] = resolved
    return tags


def _atom_tags(fetch: Callable[[str], bytes]) -> list[str]:
    body = _get(ATOM_URL, fetch)
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise DiscoveryError("GitHub Releases Atom feed is malformed XML: " + str(exc)) from exc
    namespace = "{http://www.w3.org/2005/Atom}"
    found: set[str] = set()
    for entry in root.findall(namespace + "entry"):
        for link in entry.findall(namespace + "link"):
            href = link.get("href", "")
            parsed = urllib.parse.urlsplit(href)
            prefix = "/".join(("", REPOSITORY, "releases", "tag", ""))
            if parsed.scheme != "https" or parsed.hostname != "github.com" or not parsed.path.startswith(prefix):
                continue
            tag = urllib.parse.unquote(parsed.path[len(prefix):])
            if parse_version(tag) is not None:
                found.add(tag)
    if not found:
        raise DiscoveryError("GitHub Releases Atom feed contains no stable semantic-version tags")
    return sorted(found, key=parse_version, reverse=True)


def _sidecar_digest(tag: str, asset: str, fetch: Callable[[str], bytes]) -> str:
    url = "https://github.com/" + REPOSITORY + "/releases/download/" + tag + "/" + asset + ".sha256"
    try:
        text = _get(url, fetch).decode("utf-8")
    except UnicodeError as exc:
        raise DiscoveryError("release checksum sidecar is not UTF-8") from exc
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise DiscoveryError("release checksum sidecar must contain exactly one non-empty line")
    match = re.fullmatch(r"([0-9a-f]{64})(?:\s+\*?([A-Za-z0-9_.-]+))?", lines[0])
    if not match:
        raise DiscoveryError("release checksum sidecar has an invalid SHA-256 format")
    named_asset = match.group(2)
    if named_asset is not None and named_asset != asset:
        raise DiscoveryError("release checksum sidecar names a different asset")
    return match.group(1)


def _release_asset_digest(release: dict[str, Any], tag: str, asset_name: str,
                          fetch: Callable[[str], bytes]) -> str:
    assets = release.get("assets", [])
    if not isinstance(assets, list):
        raise DiscoveryError("release assets field is not an array")
    matches = [
        item for item in assets
        if isinstance(item, dict) and item.get("name") == asset_name
    ]
    if len(matches) != 1:
        raise DiscoveryError("stable release does not contain exactly one requested Telemt asset")
    asset = matches[0]
    expected_url = "https://github.com/" + REPOSITORY + "/releases/download/" + tag + "/" + asset_name
    if asset.get("browser_download_url") != expected_url:
        raise DiscoveryError("Telemt asset URL is not the exact official release endpoint")
    size = asset.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise DiscoveryError("Telemt release asset has an invalid size")
    digest = asset.get("digest")
    if isinstance(digest, str) and digest.startswith("sha256:"):
        value = digest.removeprefix("sha256:")
        if SHA256.fullmatch(value):
            return value
    return _sidecar_digest(tag, asset_name, fetch)


def _find_tag_from_fallback(fetch: Callable[[str], bytes],
                            run_git: Callable[..., Any],
                            requested_version: str | None = None) -> tuple[str, str, str]:
    errors: list[str] = []
    try:
        atom_tags = _atom_tags(fetch)
        if requested_version is not None:
            atom_tags = [tag for tag in atom_tags if normalize_version(tag) == requested_version]
            if not atom_tags:
                errors.append("Atom feed does not contain the requested stable release tag")
        for tag in atom_tags:
            try:
                commit = _resolve_tag_api(tag, fetch)
                return tag, commit, "github_atom+github_api_tag"
            except TagIntegrityError:
                raise
            except DiscoveryError as exc:
                try:
                    commit = _git_tags(run_git).get(tag)
                except DiscoveryError as git_exc:
                    errors.append("Atom tag " + tag + ": " + str(exc) + "; Git tags: " + str(git_exc))
                    continue
                if commit:
                    return tag, commit, "github_atom+git_smart_http"
                errors.append("Atom tag " + tag + " has no matching immutable Git commit")
    except DiscoveryError as exc:
        errors.append("Atom feed: " + str(exc))
    try:
        tags = _git_tags(run_git)
        if requested_version is not None:
            tags = {tag: commit for tag, commit in tags.items()
                    if normalize_version(tag) == requested_version}
        if tags:
            tag = sorted(tags, key=parse_version, reverse=True)[0]
            return tag, tags[tag], "git_smart_http"
        errors.append("Git smart HTTP: no stable semantic-version tags found")
    except DiscoveryError as exc:
        errors.append("Git smart HTTP: " + str(exc))
    raise DiscoveryError("; ".join(errors) or "all Telemt fallback sources failed")


def resolve_release(version: str | None = None, asset: str | None = None,
                    fetch: Callable[[str], bytes] | None = None,
                    run_git: Callable[..., Any] = subprocess.run) -> dict[str, str]:
    fetch = fetch or _default_fetch
    requested = normalize_version(version) if version is not None else None
    if asset is not None and not ASSET.fullmatch(asset):
        raise DiscoveryError("unsupported Telemt release asset name")
    diagnostics: list[str] = []
    release: dict[str, Any] | None = None
    source = "github_releases_api"
    try:
        release = _api_release(requested if version is not None else None, fetch)
        tag = release["tag_name"]
    except DiscoveryError as exc:
        diagnostics.append("GitHub Releases API: " + str(exc))
        if version is not None:
            # Fallback must prove the exact stable tag appears in the official
            # feed or official repository tags; it may not substitute another version.
            try:
                tag, commit, source = _find_tag_from_fallback(fetch, run_git, requested_version=requested)
            except DiscoveryError as fallback:
                raise DiscoveryError("; ".join(diagnostics + ["fallback: " + str(fallback)])) from fallback
        else:
            try:
                tag, commit, source = _find_tag_from_fallback(fetch, run_git)
            except DiscoveryError as fallback:
                raise DiscoveryError(
                    "; ".join(diagnostics + ["fallback: " + str(fallback)])
                ) from fallback
    if release is not None:
        try:
            commit = _resolve_tag_api(tag, fetch)
        except TagIntegrityError:
            raise
        except DiscoveryError as api_tag_error:
            try:
                git_commit = _git_tags(run_git).get(tag)
            except DiscoveryError as git_error:
                raise DiscoveryError("release metadata found, but tag commit resolution failed; API: "
                                     + str(api_tag_error) + "; Git: " + str(git_error)) from git_error
            if not git_commit:
                raise DiscoveryError("release metadata found, but no matching immutable commit exists; API: "
                                     + str(api_tag_error))
            commit = git_commit
            source = "github_releases_api+git_smart_http"
        digest = _release_asset_digest(release, tag, asset, fetch) if asset else ""
    else:
        if asset is None:
            digest = ""
        else:
            digest = _sidecar_digest(tag, asset, fetch)
    if parse_version(tag) is None or not SHA1.fullmatch(commit):
        raise DiscoveryError("resolved Telemt tag or immutable commit is malformed")
    return {
        "tag": tag,
        "version": normalize_version(tag),
        "commit": commit,
        "asset": asset or "",
        "sha256": digest,
        "source": source,
    }


def main(argv: list[str] | None = None, fetch=None, run_git=subprocess.run) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--latest", action="store_true")
    mode.add_argument("--resolve-version", metavar="VERSION")
    parser.add_argument("--asset")
    parser.add_argument("--format", choices=("tag", "pin", "json"), default="tag")
    args = parser.parse_args(argv)
    try:
        pin = resolve_release(args.resolve_version, args.asset, fetch=fetch, run_git=run_git)
    except DiscoveryError as exc:
        print("ERROR: Telemt release discovery failed: " + str(exc), file=sys.stderr)
        return 2
    if args.format == "tag":
        print(pin["tag"])
    elif args.format == "pin":
        print("\t".join((pin["tag"], pin["commit"], pin["sha256"], pin["source"])))
    else:
        print(json.dumps(pin, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
