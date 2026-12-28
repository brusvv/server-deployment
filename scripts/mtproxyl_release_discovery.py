#!/usr/bin/env python3
"""Read-only MTProxyL release discovery without a fixed release-version allowlist.

A stable release is selectable when its tag resolves to an immutable commit and
its exact archive asset and SHA-256 metadata are valid; otherwise it is BLOCKED.
VERIFIED additionally means the release's root install.sh matches the reviewed
bootstrap implementation. UNVERIFIED releases remain installable: the status is
information, not permission. No release asset is downloaded or executed here.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import hashlib
from typing import Any


API_URL = "https://api.github.com/repos/Liafanx/MTProxyL/releases?per_page=100"
FEED_URL = "https://github.com/Liafanx/MTProxyL/releases.atom"
REPO_URL = "https://github.com/Liafanx/MTProxyL.git"
RAW_URL = "https://raw.githubusercontent.com/Liafanx/MTProxyL"
SEMVER_RE = re.compile(r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
BOOTSTRAP_INSTALLER_BLOB = "c91373ffcebefdc5938233bd2fe7e0fb6ce926f1"
INSTALLABLE = frozenset({"verified", "unverified"})
MENU_SIZE = 5

COMPATIBILITY_PATH = pathlib.Path(__file__).resolve().parents[1] / "config" / "mtproxyl-compatibility.json"


def _compatibility_status(version: str, commit: str | None, digest: str | None,
                          installer_blob: str | None) -> str:
    """Compatibility is a separate topology policy; it never upgrades release trust."""
    try:
        payload = json.loads(COMPATIBILITY_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "REGISTRY_UNAVAILABLE"
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        return "REGISTRY_INVALID"
    entry = payload.get("versions", {}).get(version)
    if not isinstance(entry, dict):
        return "UNREVIEWED"
    if entry.get("status") == "incompatible":
        return "INCOMPATIBLE"
    if (
        entry.get("status") == "verified"
        and entry.get("commit") == commit
        and entry.get("archive_sha256") == (digest or "").removeprefix("sha256:")
        and entry.get("installer_blob") == installer_blob
    ):
        return "REVIEWED_FOR_RECORDED_TOPOLOGY"
    return "UNREVIEWED"

class DiscoveryError(RuntimeError):
    pass


def _rate_limited(exc: BaseException) -> bool:
    return isinstance(exc, urllib.error.HTTPError) and exc.code in {403, 429}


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
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "api.github.com", "github.com", "raw.githubusercontent.com"
    }:
        raise DiscoveryError("refusing non-HTTPS or non-official MTProxyL URL")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "*/*",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "server-deployment-mtproxyl-release-check",
        },
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        final = urllib.parse.urlsplit(response.geturl())
        if final.scheme != "https":
            raise DiscoveryError("MTProxyL upstream redirect did not remain HTTPS")
        allowed_redirects = {
            "api.github.com": {"api.github.com"},
            "raw.githubusercontent.com": {"raw.githubusercontent.com"},
            "github.com": {"github.com", "release-assets.githubusercontent.com"},
        }
        if final.hostname not in allowed_redirects[parsed.hostname]:
            raise DiscoveryError("MTProxyL upstream redirect left the official GitHub hosts")
        if response.status != 200:
            raise DiscoveryError(f"GitHub returned HTTP {response.status}")
        body = response.read(20 * 1024 * 1024 + 1)
        if len(body) > 20 * 1024 * 1024:
            raise DiscoveryError("MTProxyL metadata response exceeds 20 MiB")
        return body


def _pinned_tag_commit(tag_name: str, fetch) -> str | None:
    """Resolve an exact lightweight or annotated release tag to an immutable commit."""
    if _version(tag_name) is None:
        return None
    try:
        ref = json.loads(fetch(
            f"https://api.github.com/repos/Liafanx/MTProxyL/git/ref/tags/{urllib.parse.quote(tag_name, safe='')}"
        ))
        if not isinstance(ref, dict) or ref.get("ref") != f"refs/tags/{tag_name}":
            return None
        obj = ref.get("object", {})
        if not isinstance(obj, dict):
            return None
        if obj.get("type") == "commit":
            sha = obj.get("sha")
            return sha if isinstance(sha, str) and SHA1_RE.fullmatch(sha) else None
        if obj.get("type") != "tag" or not isinstance(obj.get("sha"), str):
            return None
        tag = json.loads(fetch(
            f"https://api.github.com/repos/Liafanx/MTProxyL/git/tags/{obj['sha']}"
        ))
        if not isinstance(tag, dict) or tag.get("tag") != tag_name:
            return None
        target = tag.get("object", {})
        if not isinstance(target, dict) or target.get("type") != "commit":
            return None
        sha = target.get("sha")
        return sha if isinstance(sha, str) and SHA1_RE.fullmatch(sha) else None
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, AttributeError, TypeError) as exc:
        if _rate_limited(exc):
            raise
        return None


def _installer_blob_sha(commit: str, fetch) -> str | None:
    """Read the root install.sh Git blob SHA at an immutable release commit."""
    try:
        payload = json.loads(fetch(
            f"https://api.github.com/repos/Liafanx/MTProxyL/contents/install.sh?ref={commit}"
        ))
        return payload.get("sha") if isinstance(payload, dict) else None
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, AttributeError) as exc:
        if _rate_limited(exc):
            raise
        return None


def _raw_installer_blob(commit: str, fetch) -> str | None:
    """Same blob identity without consuming GitHub REST API quota."""
    try:
        return _git_blob_sha(fetch(f"{RAW_URL}/{commit}/install.sh"))
    except (OSError, urllib.error.URLError, TimeoutError):
        return None


def _git_tag_commits(tags: list[str]) -> dict[str, str]:
    """Resolve release tags without consuming GitHub REST API quota."""
    if not tags:
        return {}
    result = subprocess.run(
        ["git", "ls-remote", REPO_URL, *[f"refs/tags/{tag}" for tag in tags],
         *[f"refs/tags/{tag}^{{}}" for tag in tags]],
        check=False, capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        raise DiscoveryError("cannot resolve release tags through Git smart HTTP")
    refs: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        sha, ref = parts
        if ref.endswith("^{}"):
            refs[ref[:-3]] = sha
        else:
            refs.setdefault(ref, sha)
    return {tag: refs.get(f"refs/tags/{tag}") for tag in tags if refs.get(f"refs/tags/{tag}")}


def _git_blob_sha(content: bytes) -> str:
    header = f"blob {len(content)}\0".encode()
    return hashlib.sha1(header + content).hexdigest()


def _discover_from_feed(fetch) -> list[dict[str, Any]]:
    """Fallback discovery using Releases Atom, Git smart HTTP and release checksum sidecars."""
    try:
        root = ET.fromstring(fetch(FEED_URL))
    except (OSError, urllib.error.URLError, TimeoutError, ET.ParseError) as exc:
        raise DiscoveryError(f"cannot retrieve GitHub Releases Atom feed: {exc}") from exc
    tags: list[str] = []
    for entry in root.findall("{http://www.w3.org/2005/Atom}entry"):
        link = entry.find("{http://www.w3.org/2005/Atom}link")
        href = link.get("href", "") if link is not None else ""
        parsed_href = urllib.parse.urlsplit(href)
        marker = "/Liafanx/MTProxyL/releases/tag/"
        if (
            parsed_href.scheme != "https"
            or parsed_href.hostname != "github.com"
            or not parsed_href.path.startswith(marker)
            or parsed_href.query
            or parsed_href.fragment
        ):
            continue
        tag = urllib.parse.unquote(parsed_href.path[len(marker):].strip("/"))
        if _version(tag) is not None and tag not in tags:
            tags.append(tag)
    if not tags:
        raise DiscoveryError("GitHub Releases Atom feed contains no stable semantic-version tags")
    commits = _git_tag_commits(tags)
    results = []
    for tag in tags:
        parsed = _version(tag)
        if parsed is None:
            continue
        version = ".".join(map(str, parsed))
        commit = commits.get(tag)
        digest = None
        installer_blob = None
        asset_name = f"mtproxyl-{version}.tar.gz"
        asset_url = f"https://github.com/Liafanx/MTProxyL/releases/download/{tag}/{asset_name}"
        if commit:
            try:
                checksum = fetch(asset_url + ".sha256").decode("utf-8", errors="strict")
                match = re.fullmatch(
                    r"\s*([0-9a-f]{64})(?:\s+\*?([A-Za-z0-9_.-]+))?\s*",
                    checksum,
                )
                if match and (match.group(2) is None or match.group(2) == asset_name):
                    digest = "sha256:" + match.group(1)
                installer = fetch(f"{RAW_URL}/{commit}/install.sh")
                installer_blob = _git_blob_sha(installer)
            except (OSError, urllib.error.URLError, TimeoutError, UnicodeError):
                pass
        metadata_pinned = bool(
            commit and SHA1_RE.fullmatch(commit)
            and digest and SHA256_RE.fullmatch(digest)
        )
        verified = bool(metadata_pinned and installer_blob == BOOTSTRAP_INSTALLER_BLOB)
        release_status = "VERIFIED" if verified else (
            "UNVERIFIED" if metadata_pinned else "BLOCKED"
        )
        results.append({
            "version": version, "tag": tag, "asset": asset_name if digest else None,
            "asset_size": None, "digest": digest,
            "status": release_status.lower(),
            "release_status": release_status,
            "install_allowed": metadata_pinned,
            "compatibility_status": _compatibility_status(
                version, commit, digest, installer_blob
            ),
            "discovery_source": "github_atom_git_fallback",
            "reason": None if verified else (
                "bootstrap installer этого релиза не проверен"
                if metadata_pinned else
                "release tag, commit, archive checksum or official release asset could not be verified"
            ),
            "release_commit": commit if metadata_pinned else None,
            "installer_blob": installer_blob if metadata_pinned else None,
        })
    results.sort(key=lambda item: tuple(map(int, item["version"].split("."))), reverse=True)
    return results


def discover(fetch=None) -> list[dict[str, Any]]:
    """Return releases with installability status; fail closed on API errors."""
    fetch = fetch or _default_fetch
    try:
        payload = json.loads(fetch(API_URL))
    except urllib.error.HTTPError as exc:
        if exc.code not in {403, 429, 500, 502, 503, 504}:
            raise DiscoveryError(f"cannot retrieve GitHub Releases: {exc}") from exc
        return _discover_from_feed(fetch)
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise DiscoveryError(f"cannot retrieve GitHub Releases: {exc}") from exc
    if not isinstance(payload, list):
        raise DiscoveryError("GitHub Releases response is not a JSON array")

    results = []
    seen: set[str] = set()
    all_tags = [item.get("tag_name") for item in payload if isinstance(item, dict)
                and isinstance(item.get("tag_name"), str) and _version(item["tag_name"]) is not None]
    # Against the real upstream, resolve per-release metadata over Git and raw
    # content so that one discovery costs one REST request, not two per release.
    git_commits: dict[str, str] | None = (
        _git_tag_commits(all_tags) if fetch is _default_fetch else None
    )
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
                    previous["release_status"] = "BLOCKED"
                    previous["install_allowed"] = False
                    previous["reason"] = "multiple stable release tags resolve to the same semantic version"
                    previous["digest"] = None
                    break
            continue
        seen.add(version)
        asset = _asset_for(release, version)
        digest = asset.get("digest") if asset else None
        digest_match = SHA256_RE.fullmatch(digest or "") if isinstance(digest, str) else None
        tag_commit = installer_blob = None
        if asset and digest_match:
            if git_commits is None:
                try:
                    tag_commit = _pinned_tag_commit(tag, fetch)
                    installer_blob = _installer_blob_sha(tag_commit, fetch) if tag_commit else None
                except urllib.error.HTTPError:
                    # REST quota exhausted: an incomplete lookup must not turn
                    # releases into BLOCKED. Continue over Git and raw content.
                    git_commits = _git_tag_commits(all_tags)
            if git_commits is not None:
                tag_commit = git_commits.get(tag)
                installer_blob = _raw_installer_blob(tag_commit, fetch) if tag_commit else None
        asset_size = asset.get("size") if asset else None
        metadata_pinned = bool(
            isinstance(tag_commit, str) and SHA1_RE.fullmatch(tag_commit)
            and asset and digest_match
            and isinstance(asset_size, int) and not isinstance(asset_size, bool)
            and asset_size > 0
            and asset.get("browser_download_url")
                == f"https://github.com/Liafanx/MTProxyL/releases/download/{tag}/{asset['name']}"
        )
        is_verified = bool(metadata_pinned and installer_blob == BOOTSTRAP_INSTALLER_BLOB)
        release_status = "VERIFIED" if is_verified else (
            "UNVERIFIED" if metadata_pinned else "BLOCKED"
        )
        results.append({
            "version": version,
            "tag": tag,
            "asset": asset.get("name") if asset else None,
            "asset_size": asset.get("size") if asset else None,
            "digest": digest if digest_match else None,
            "status": release_status.lower(),
            "release_status": release_status,
            "install_allowed": metadata_pinned,
            "compatibility_status": _compatibility_status(
                version, tag_commit, digest if digest_match else None, installer_blob
            ),
            "discovery_source": "github_releases_api",
            "reason": None if is_verified else (
                "bootstrap installer этого релиза не проверен"
                if metadata_pinned else
                "release tag, exact archive asset, immutable commit, SHA-256 digest, or asset URL could not be verified"
            ),
            "release_commit": tag_commit if metadata_pinned else None,
            "installer_blob": installer_blob if metadata_pinned else None,
        })
    results.sort(key=lambda item: tuple(map(int, item["version"].split("."))), reverse=True)
    return results



def find_installable_version(releases: list[dict[str, Any]], version: str) -> str:
    """Resolve an exact version from the discovered releases; never substitute another."""
    parsed = _version(version)
    if parsed is None:
        raise ValueError("введите номер пункта или версию в формате X.Y.Z")
    normalized = ".".join(map(str, parsed))
    matches = [item for item in releases if item["version"] == normalized]
    if len(matches) != 1:
        raise ValueError(f"версии {normalized} нет в списке официальных стабильных релизов")
    if matches[0].get("status") not in INSTALLABLE:
        raise ValueError(f"релиз {normalized} не прошёл проверки целостности (tag, commit, asset или SHA-256)")
    return normalized


def select_version(shown: list[dict[str, Any]], releases: list[dict[str, Any]],
                   choice: str) -> str | None:
    """Accept a menu number or an exact version; 0 cancels."""
    if choice == "0":
        return None
    if re.fullmatch(r"[0-9]+", choice):
        index = int(choice) - 1
        if index < 0 or index >= len(shown):
            raise ValueError("нет пункта с таким номером")
        choice = shown[index]["version"]
    return find_installable_version(releases, choice)


def _menu_releases(releases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest installable releases, plus the newest VERIFIED one if it is older."""
    installable = [item for item in releases if item.get("status") in INSTALLABLE]
    shown = installable[:MENU_SIZE]
    if not any(item["status"] == "verified" for item in shown):
        shown += [item for item in installable if item["status"] == "verified"][:1]
    return shown


def _paint(value: str, style: str, enabled: bool) -> str:
    return f"\033[{style}m{value}\033[0m" if enabled else value


def _render_version_menu(releases: list[dict[str, Any]]) -> None:
    color = sys.stderr.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
    print("\n" + _paint("MTProxyL — официальные стабильные релизы", "1;36", color) + "\n", file=sys.stderr)
    width = max(len(item["version"]) for item in releases)
    for index, item in enumerate(releases, 1):
        label = item["status"].upper()
        style = "1;32" if label == "VERIFIED" else "1;33"
        print(f"  [{index}] {item['version']:<{width}}  {_paint(label, style, color)}",
              file=sys.stderr)
    print("\n  Можно ввести номер пункта или точную версию.", file=sys.stderr)
    if any(item["status"] == "unverified" for item in releases):
        print("  UNVERIFIED: проверка релиза не завершена; установка доступна.", file=sys.stderr)
    if any(item.get("discovery_source") == "github_atom_git_fallback" for item in releases):
        print("  GitHub API недоступен (возможен лимит запросов): список неполный,\n"
              "  старые релизы можно будет выбрать позже.", file=sys.stderr)
    print("  [0] Отмена\n", file=sys.stderr)


def _resolve_discovered_version(version: str, fetch=None) -> dict[str, Any]:
    """Resolve any dynamically discovered stable release with verified metadata.

    The compatibility registry remains a separate topology/WEB policy input;
    it is not an installation-version allowlist.
    """
    releases = discover(fetch)
    normalized = find_installable_version(releases, version)
    matches = [item for item in releases if item.get("version") == normalized]
    if len(matches) != 1:
        raise ValueError(f"MTProxyL {normalized} did not resolve to exactly one release")
    selected = matches[0]
    commit = selected.get("release_commit")
    digest = selected.get("digest")
    if not isinstance(commit, str) or not SHA1_RE.fullmatch(commit):
        raise ValueError(f"MTProxyL {normalized} has no verified immutable commit")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        raise ValueError(f"MTProxyL {normalized} has no verified archive digest")
    return {
        "version": normalized,
        "release_commit": commit,
        "digest": digest,
    }


def main(argv: list[str] | None = None, fetch=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--installable-only", action="store_true", help="show only selectable versions")
    parser.add_argument("--choose", action="store_true", help="interactively select a release")
    parser.add_argument("--resolve-version", metavar="VERSION", help="print the selected release commit and archive SHA-256")
    args = parser.parse_args(argv)

    if args.resolve_version:
        try:
            selected = _resolve_discovered_version(args.resolve_version, fetch)
        except (ValueError, DiscoveryError):
            print(f"ERROR: MTProxyL {args.resolve_version} is not a verifiable discovered stable release", file=sys.stderr)
            return 2
        print(f'{selected["release_commit"]} {selected["digest"].removeprefix("sha256:")}')
        return 0

    if args.choose:
        if not sys.stdin.isatty():
            print("ERROR: interactive version selection requires a TTY", file=sys.stderr)
            return 2
        try:
            releases = discover(fetch)
        except DiscoveryError as exc:
            print(f"ERROR: cannot discover MTProxyL stable releases: {exc}", file=sys.stderr)
            return 2
        shown = _menu_releases(releases)
        if not shown:
            print("ERROR: no installable official stable MTProxyL releases were discovered", file=sys.stderr)
            return 2
        _render_version_menu(shown)
        while True:
            try:
                print("Выберите версию:", end=" ", file=sys.stderr, flush=True)
                selected = select_version(shown, releases, input().strip())
            except EOFError:
                print("", file=sys.stderr)
                return 10
            except ValueError as exc:
                print(f"Некорректный выбор: {exc}", file=sys.stderr)
                continue
            if selected is None:
                return 10
            if any(item["version"] == selected and item["status"] == "unverified" for item in releases):
                print(f"Внимание: MTProxyL {selected} — UNVERIFIED (bootstrap installer этого релиза "
                      "не проверен). Commit и SHA-256 архива закреплены.", file=sys.stderr)
            print(selected)
            return 0

    try:
        releases = discover(fetch)
    except DiscoveryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.installable_only:
        releases = [item for item in releases if item["status"] in INSTALLABLE]
    if args.json:
        print(json.dumps(releases, indent=2))
    else:
        for item in releases:
            suffix = item.get("release_status", "BLOCKED")
            decision = "install_allowed" if item.get("install_allowed") else "install_denied"
            print(f'{item["version"]}: {suffix} ({decision})' + (f' — {item["reason"]}' if item["reason"] else ""))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
