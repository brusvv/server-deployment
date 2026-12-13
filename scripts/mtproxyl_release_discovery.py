#!/usr/bin/env python3
"""Read-only MTProxyL GitHub Release discovery with a fail-closed allowlist.

This module never downloads or executes release assets. A version is installable
only when its immutable upstream commit, installer blob, and archive digest are
recorded in the local reviewed registry.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from typing import Any

try:
    from mtproxyl_compatibility import CompatibilityRegistryError, load_registry
except ModuleNotFoundError:  # imported as scripts.mtproxyl_release_discovery in tests
    from scripts.mtproxyl_compatibility import CompatibilityRegistryError, load_registry

API_URL = "https://api.github.com/repos/Liafanx/MTProxyL/releases?per_page=100"
SEMVER_RE = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$")

class DiscoveryError(RuntimeError):
    pass


def _version(tag: str) -> tuple[int, int, int] | None:
    match = SEMVER_RE.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else None


def _asset_for(release: dict[str, Any], version: str) -> dict[str, Any] | None:
    wanted = f"mtproxyl-{version}.tar.gz"
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    matches = [
        asset for asset in assets
        if isinstance(asset, dict) and asset.get("name") == wanted
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def _default_fetch(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "server-deployment-mtproxyl-release-check",
        },
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        if response.status != 200:
            raise DiscoveryError(f"GitHub API returned HTTP {response.status}")
        return response.read()


def _pinned_tag_commit(tag_name: str, fetch) -> str | None:
    """Resolve lightweight or annotated Git tags to their immutable commit."""
    try:
        ref = json.loads(fetch(f"https://api.github.com/repos/Liafanx/MTProxyL/git/ref/tags/{tag_name}"))
        obj = ref.get("object", {})
        if obj.get("type") == "commit":
            return obj.get("sha")
        if obj.get("type") != "tag" or not obj.get("sha"):
            return None
        tag = json.loads(fetch(f"https://api.github.com/repos/Liafanx/MTProxyL/git/tags/{obj['sha']}"))
        target = tag.get("object", {})
        return target.get("sha") if target.get("type") == "commit" else None
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, AttributeError):
        return None


def discover(fetch=None) -> list[dict[str, Any]]:
    """Return releases with installability status; fail closed on API errors."""
    fetch = fetch or _default_fetch
    try:
        registry = load_registry()
        verified_pins = {version: entry for version, entry in registry["versions"].items()
                    if entry["status"] == "verified"}
        payload = json.loads(fetch(API_URL))
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise DiscoveryError(f"cannot retrieve GitHub Releases: {exc}") from exc
    except CompatibilityRegistryError as exc:
        raise DiscoveryError(f"invalid local compatibility registry: {exc}") from exc
    if not isinstance(payload, list):
        raise DiscoveryError("GitHub Releases response is not a JSON array")

    results = []
    seen: set[str] = set()
    for release in payload:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = release.get("tag_name", "")
        parsed = _version(tag) if isinstance(tag, str) else None
        if parsed is None:
            continue
        version = ".".join(map(str, parsed))
        if version in seen:
            for previous in results:
                if previous["version"] == version:
                    previous["status"] = "blocked"
                    previous["reason"] = "multiple stable release tags resolve to the same semantic version"
                    previous["pinned_commit"] = None
                    previous["pinned_installer_blob"] = None
                    previous["digest"] = None
                    break
            continue
        seen.add(version)
        asset = _asset_for(release, version)
        digest = asset.get("digest") if asset else None
        digest_match = SHA256_RE.fullmatch(digest or "") if isinstance(digest, str) else None
        pin = verified_pins.get(version)
        tag_commit = _pinned_tag_commit(tag, fetch) if pin and asset and digest_match else None
        asset_size = asset.get("size") if asset else None
        is_verified = bool(
            pin and tag_commit == pin["commit"] and asset and digest_match
            and digest_match.group(1) == pin["archive_sha256"]
            and isinstance(asset_size, int) and not isinstance(asset_size, bool)
            and asset_size > 0
            and asset.get("browser_download_url")
                == f"https://github.com/Liafanx/MTProxyL/releases/download/{tag}/{asset['name']}"
        )
        results.append({
            "version": version,
            "tag": tag,
            "asset": asset.get("name") if asset else None,
            "asset_size": asset.get("size") if asset else None,
            "digest": digest if digest_match else None,
            "status": "verified" if is_verified else "blocked",
            "reason": None if is_verified else (
                "version is not in the reviewed compatibility registry"
                if not pin else
                "release tag does not resolve to the pinned commit, or exact asset/digest is missing or mismatched"
            ),
            "pinned_commit": pin["commit"] if is_verified else None,
            "pinned_installer_blob": pin["installer_blob"] if is_verified else None,
        })
    results.sort(key=lambda item: tuple(map(int, item["version"].split("."))), reverse=True)
    return results



def choose_verified_version(releases: list[dict[str, Any]], choice: str) -> str | None:
    """Map a 1-based menu choice to a verified release; 0 cancels."""
    if choice == "0":
        return None
    if not choice.isdigit():
        raise ValueError("enter a menu number")
    index = int(choice) - 1
    if index < 0 or index >= len(releases):
        raise ValueError("selection is out of range")
    selected = releases[index]
    if selected.get("status") != "verified":
        raise ValueError("this release is blocked by the compatibility registry")
    return str(selected["version"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--installable-only", action="store_true", help="show only verified versions")
    parser.add_argument("--choose", action="store_true", help="interactively select a verified release; print only the selected version")
    args = parser.parse_args(argv)
    try:
        releases = discover()
    except DiscoveryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.choose:
        if not sys.stdin.isatty():
            print("ERROR: interactive version selection requires a TTY", file=sys.stderr)
            return 2
        for index, item in enumerate(releases, 1):
            status = "AVAILABLE" if item["status"] == "verified" else "BLOCKED"
            reason = f" — {item['reason']}" if item.get("reason") else ""
            print(f"  {index}. MTProxyL {item['version']} [{status}]{reason}", file=sys.stderr)
        print("  0. Cancel", file=sys.stderr)
        while True:
            try:
                choice = input("Select MTProxyL version: ").strip()
                selected = choose_verified_version(releases, choice)
                if selected is None:
                    return 10
                print(selected)
                return 0
            except ValueError as exc:
                print(f"Invalid selection: {exc}", file=sys.stderr)
    if args.installable_only:
        releases = [item for item in releases if item["status"] == "verified"]
    if args.json:
        print(json.dumps(releases, indent=2))
    else:
        for item in releases:
            suffix = "INSTALLABLE" if item["status"] == "verified" else "BLOCKED"
            print(f'{item["version"]}: {suffix}' + (f' ({item["reason"]})' if item["reason"] else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
