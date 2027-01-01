#!/usr/bin/env python3
import io
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
import urllib.error

import scripts.mtproxyl_release_discovery as release_discovery

from scripts.mtproxyl_compatibility import CompatibilityRegistryError, load_registry, verified_version

from scripts.mtproxyl_release_discovery import (
    API_URL, discover, DiscoveryError, find_installable_version, select_version,
)


def _reader(typed):
    lines = iter(typed.splitlines())

    def read(*_args):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError
    return read


def release(tag, assets, **extra):
    return {"tag_name": tag, "draft": False, "prerelease": False, "assets": assets, **extra}


class _TTYInput(io.StringIO):
    def isatty(self):
        return True


def asset(name, digest, size=100, tag=None):
    version = name.removeprefix("mtproxyl-").removesuffix(".tar.gz")
    release_tag = tag or f"v{version}"
    return {"name": name, "digest": digest, "size": size,
            "browser_download_url": (
                f"https://github.com/Liafanx/MTProxyL/releases/download/{release_tag}/{name}"
            )}


class VariantBCompatibilityPinTests(unittest.TestCase):
    def test_mtproxyl_19_variant_b_pins_are_recorded_but_not_verified(self):
        registry = load_registry()
        expected = {
            "1.9.7": {
                "commit": "a21b81cfcf6168a920176ffab197b8d7d2effb15",
                "installer_blob": "30bf2f9e1e2e40dfd6aa41ba17608192c56e33df",
                "archive_sha256": "f0eba287f4fcba13e9917f0eebb8fcf589dee9bd2a11808c5e91ef7f2935c934",
            },
            "1.9.9": {
                "commit": "9d608686ff41e51d4a076afd05fad992b4ecbeb2",
                "installer_blob": "7e6e1ae57b246b414977ea50043c7f8197b5ec60",
                "archive_sha256": "3ce918c722fc30d6d166fc668684a501e6af64670a3a879ca9ce893a635d6223",
            },
        }
        for version, pins in expected.items():
            with self.subTest(version=version):
                entry = registry["versions"][version]
                self.assertEqual(entry["status"], "blocked")
                for key, value in pins.items():
                    self.assertEqual(entry[key], value)
                self.assertEqual(set(entry["web_source_blobs"]), {
                    "mtproxyl.sh", "lib/front.sh", "lib/web.sh",
                    "lib/web_hosts.sh", "lib/selfmask.sh", "lib/settings.sh",
                })
                with self.assertRaises(CompatibilityRegistryError):
                    verified_version(version, registry)


class ReleaseDiscoveryTests(unittest.TestCase):
    def test_resolve_version_uses_dynamic_release_metadata_not_registry(self):
        commit = "a" * 40
        record = {
            "version": "1.8.25",
            "status": "verified",
            "release_commit": commit,
            "digest": "sha256:" + "b" * 64,
        }
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[record]), \
             redirect_stdout(stdout):
            result = release_discovery.main(["--resolve-version", "1.8.25"])
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue().strip(), commit + " " + "b" * 64)

    def test_resolve_version_rejects_versions_absent_from_discovery(self):
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[]), \
             redirect_stdout(stdout):
            result = release_discovery.main(["--resolve-version", "9.9.9"])
        self.assertEqual(result, 2)

    def test_api_rate_limit_falls_back_to_atom_git_and_checksum_sidecar(self):
        commit = "0a236e5ad68688972b5c752cd8ba736ffd065dfd"
        tag = "v1.8.24"
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/Liafanx/MTProxyL/releases/tag/v1.8.24"/>'
            '</entry></feed>'
        ).encode()

        def fetch(url):
            if url == API_URL:
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
            if url == release_discovery.FEED_URL:
                return feed
            if url.endswith("/mtproxyl-1.8.24.tar.gz.sha256"):
                return (("a" * 64) + "  mtproxyl-1.8.24.tar.gz\n").encode()
            if url.endswith(f"/{commit}/install.sh"):
                return b"reviewed installer"
            raise OSError("unexpected URL: " + url)

        with patch.object(release_discovery, "_git_tag_commits", return_value={tag: commit}), \
             patch.object(release_discovery, "_git_blob_sha", return_value=release_discovery.BOOTSTRAP_INSTALLER_BLOB):
            result = discover(fetch)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["version"], "1.8.24")
        self.assertEqual(result[0]["status"], "verified")
        self.assertEqual(result[0]["release_commit"], commit)
        self.assertEqual(result[0]["digest"], "sha256:" + "a" * 64)

    def fetch_payload(self, payload):
        seen = []
        tag_name = ["v1.8.21"]
        def fetch(url):
            seen.append(url)
            if url == API_URL:
                response = payload
            elif url.endswith("/git/ref/tags/v1.8.24"):
                raise OSError("fixture: release tag is deliberately unresolvable")
            elif "/git/ref/tags/" in url:
                tag_name[0] = url.rsplit("/", 1)[1]
                response = {"ref": "refs/tags/" + tag_name[0],
                            "object": {"sha": "fe4365674bb23bb9555724dc278ea20d6985c98d", "type": "tag"}}
            elif url.endswith("/git/tags/fe4365674bb23bb9555724dc278ea20d6985c98d"):
                response = {"tag": tag_name[0],
                            "object": {"sha": "10b789b29a079be295a3bf850660832716a8bb83", "type": "commit"}}
            elif url.endswith("/contents/install.sh?ref=10b789b29a079be295a3bf850660832716a8bb83"):
                response = {"sha": "c91373ffcebefdc5938233bd2fe7e0fb6ce926f1"}
            else:
                raise OSError("unexpected URL: " + url)
            return json.dumps(response).encode()
        return fetch, seen

    def test_only_exact_asset_name_is_selected_and_verified_pin_passes(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        item = release("v1.8.21", [
            asset("mtproxyl-1.8.22.tar.gz", digest),
            asset("mtproxyl-1.8.21.tar.gz", digest),
        ])
        fetch, seen = self.fetch_payload([item])
        result = discover(fetch)
        self.assertEqual(seen, [API_URL,
            "https://api.github.com/repos/Liafanx/MTProxyL/git/ref/tags/v1.8.21",
            "https://api.github.com/repos/Liafanx/MTProxyL/git/tags/fe4365674bb23bb9555724dc278ea20d6985c98d",
            "https://api.github.com/repos/Liafanx/MTProxyL/contents/install.sh?ref=10b789b29a079be295a3bf850660832716a8bb83"])
        self.assertEqual(result[0]["asset"], "mtproxyl-1.8.21.tar.gz")
        self.assertEqual(result[0]["status"], "verified")

    def test_exact_asset_name_with_wrong_release_url_is_blocked(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        wrong_url = asset("mtproxyl-1.8.21.tar.gz", digest)
        wrong_url["browser_download_url"] = (
            "https://github.com/Liafanx/MTProxyL/releases/download/v1.8.22/"
            "mtproxyl-1.8.21.tar.gz"
        )
        fetch, _ = self.fetch_payload([release("v1.8.21", [wrong_url])])
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "blocked")

    def test_release_with_neighbor_version_asset_is_blocked(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        fetch, _ = self.fetch_payload([release("v1.8.21", [asset("mtproxyl-1.8.22.tar.gz", digest)])])
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "blocked")
        self.assertIsNone(result[0]["asset"])

    def test_release_with_unresolvable_tag_is_blocked(self):
        digest = "sha256:" + "a" * 64
        fetch, _ = self.fetch_payload([release("v1.8.24", [asset("mtproxyl-1.8.24.tar.gz", digest)])])
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "blocked")
        self.assertIsNone(result[0]["release_commit"])

    def test_new_stable_release_is_available_without_registry_entry(self):
        digest = "sha256:" + "a" * 64
        commit = "0a236e5ad68688972b5c752cd8ba736ffd065dfd"
        payload = [release("v1.8.24", [asset("mtproxyl-1.8.24.tar.gz", digest)])]
        def fetch(url):
            if url == API_URL:
                response = payload
            elif url.endswith("/git/ref/tags/v1.8.24"):
                response = {"ref": "refs/tags/v1.8.24", "object": {"sha": commit, "type": "commit"}}
            elif url.endswith("/contents/install.sh?ref=" + commit):
                response = {"sha": "c91373ffcebefdc5938233bd2fe7e0fb6ce926f1"}
            else:
                raise OSError("unexpected URL: " + url)
            return json.dumps(response).encode()
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "verified")
        self.assertEqual(result[0]["release_status"], "VERIFIED")
        self.assertTrue(result[0]["install_allowed"])
        self.assertEqual(result[0]["compatibility_status"], "UNREVIEWED")
        self.assertEqual(result[0]["release_commit"], commit)
        self.assertEqual(result[0]["digest"], digest)

    def test_release_with_changed_bootstrap_installer_blob_stays_unverified_and_installable(self):
        digest = "sha256:" + "b" * 64
        commit = "0a236e5ad68688972b5c752cd8ba736ffd065dfd"
        payload = [release("v1.8.24", [asset("mtproxyl-1.8.24.tar.gz", digest)])]
        def fetch(url):
            if url == API_URL:
                response = payload
            elif url.endswith("/git/ref/tags/v1.8.24"):
                response = {"ref": "refs/tags/v1.8.24", "object": {"sha": commit, "type": "commit"}}
            elif url.endswith("/contents/install.sh?ref=" + commit):
                response = {"sha": "0" * 40}
            else:
                raise OSError("unexpected URL: " + url)
            return json.dumps(response).encode()
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "unverified")
        self.assertEqual(result[0]["release_status"], "UNVERIFIED")
        self.assertTrue(result[0]["install_allowed"])
        self.assertEqual(result[0]["release_commit"], commit)

    def test_unprefixed_release_tag_is_resolved_as_itself(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        fetch, seen = self.fetch_payload([release("1.8.21", [
            asset("mtproxyl-1.8.21.tar.gz", digest, tag="1.8.21")
        ])])
        result = discover(fetch)
        self.assertIn("https://api.github.com/repos/Liafanx/MTProxyL/git/ref/tags/1.8.21", seen)
        self.assertNotIn("https://api.github.com/repos/Liafanx/MTProxyL/git/ref/tags/v1.8.21", seen)
        self.assertEqual(result[0]["status"], "verified")

    def test_malformed_assets_are_blocked_not_crashed(self):
        fetch, _ = self.fetch_payload([release("v1.8.21", None)])
        result = discover(fetch)
        self.assertEqual(result[0]["status"], "blocked")
        self.assertIsNone(result[0]["asset"])

    def test_malformed_asset_sizes_are_blocked_not_crashed(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        for invalid_size in ("100", None, True, 0, -1):
            with self.subTest(size=invalid_size):
                malformed = asset("mtproxyl-1.8.21.tar.gz", digest)
                malformed["size"] = invalid_size
                fetch, _ = self.fetch_payload([release("v1.8.21", [malformed])])
                result = discover(fetch)
                self.assertEqual(result[0]["status"], "blocked")

    def test_tag_commit_mismatch_blocks_known_version(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        fetch, _ = self.fetch_payload([release("v1.8.21", [
            asset("mtproxyl-1.8.21.tar.gz", digest)
        ])])
        original = fetch
        def wrong_tag(url):
            if url.endswith("/git/tags/fe4365674bb23bb9555724dc278ea20d6985c98d"):
                return json.dumps({"object": {"sha": "0" * 40, "type": "commit"}}).encode()
            return original(url)
        self.assertEqual(discover(wrong_tag)[0]["status"], "blocked")

    def test_duplicate_semver_release_tags_are_blocked(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        payload = [
            release("v1.8.21", [asset("mtproxyl-1.8.21.tar.gz", digest)]),
            release("1.8.21", [asset("mtproxyl-1.8.21.tar.gz", digest)]),
        ]
        fetch, _ = self.fetch_payload(payload)
        result = discover(fetch)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["status"], "blocked")
        self.assertIn("multiple stable release tags", result[0]["reason"])

    def test_release_digest_metadata_becomes_install_time_download_anchor(self):
        fetch, _ = self.fetch_payload([release("v1.8.21", [
            asset("mtproxyl-1.8.21.tar.gz", "sha256:" + "0" * 64)
        ])])
        result = discover(fetch)[0]
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["digest"], "sha256:" + "0" * 64)

    def test_duplicate_exact_assets_block_version(self):
        digest = "sha256:9414971f513234702b6db204d90f997a0626951fa8be8e971b9c683e863407c3"
        fetch, _ = self.fetch_payload([release("v1.8.21", [
            asset("mtproxyl-1.8.21.tar.gz", digest),
            asset("mtproxyl-1.8.21.tar.gz", digest),
        ])])
        self.assertEqual(discover(fetch)[0]["status"], "blocked")

    def test_draft_prerelease_and_non_semver_are_ignored(self):
        payload = [
            release("v9.0.0", [], draft=True),
            release("v9.0.1", [], prerelease=True),
            release("nightly", []),
        ]
        fetch, _ = self.fetch_payload(payload)
        self.assertEqual(discover(fetch), [])

    def test_shared_registry_keeps_only_18x_baseline_verified(self):
        registry = load_registry()
        verified = [version for version, entry in registry["versions"].items()
                    if entry["status"] == "verified"]
        self.assertEqual(verified, ["1.8.21", "1.8.22", "1.8.23", "1.8.24"])
        self.assertEqual(registry["versions"]["1.9.7"]["status"], "blocked")
        self.assertEqual(registry["versions"]["1.9.9"]["status"], "blocked")
        self.assertEqual(verified_version("1.8.21", registry)["commit"],
                         "10b789b29a079be295a3bf850660832716a8bb83")
        self.assertEqual(verified_version("1.8.24", registry)["commit"],
                         "0a236e5ad68688972b5c752cd8ba736ffd065dfd")
        with self.assertRaises(CompatibilityRegistryError):
            verified_version("1.8.25", registry)

    def test_malformed_registry_schema_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "registry.json"
            path.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
            with self.assertRaises(CompatibilityRegistryError):
                load_registry(path)

    def test_verified_entry_requires_complete_source_pin_set(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "registry.json"
            payload = load_registry()
            del payload["versions"]["1.8.21"]["web_source_blobs"]["lib/front.sh"]
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(CompatibilityRegistryError):
                load_registry(path)

    MIXED = [
        {"version": "1.9.6", "status": "unverified", "release_status": "UNVERIFIED"},
        {"version": "1.9.5", "status": "blocked", "release_status": "BLOCKED"},
        {"version": "1.8.24", "status": "verified", "release_status": "VERIFIED"},
    ]

    def test_both_statuses_select_by_number_version_and_v_prefix(self):
        shown = release_discovery._menu_releases(self.MIXED)
        self.assertEqual([item["version"] for item in shown], ["1.9.6", "1.8.24"])
        for choice, expected in (("1", "1.9.6"), ("2", "1.8.24"), ("1.9.6", "1.9.6"),
                                 ("v1.9.6", "1.9.6"), ("1.8.24", "1.8.24"), ("v1.8.24", "1.8.24")):
            with self.subTest(choice=choice):
                self.assertEqual(select_version(shown, self.MIXED, choice), expected)
        self.assertIsNone(select_version(shown, self.MIXED, "0"))

    def test_invalid_number_unknown_and_blocked_versions_are_rejected(self):
        shown = release_discovery._menu_releases(self.MIXED)
        for choice in ("3", "99", "9.9.9", "1.9.5", "v1.9.5", "latest", "", "-1", "²"):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                select_version(shown, self.MIXED, choice)

    def test_menu_keeps_an_older_verified_release_visible(self):
        records = [{"version": f"1.9.{n}", "status": "unverified"} for n in range(9, 0, -1)]
        records.append({"version": "1.8.24", "status": "verified"})
        shown = release_discovery._menu_releases(records)
        self.assertEqual([item["version"] for item in shown],
                         ["1.9.9", "1.9.8", "1.9.7", "1.9.6", "1.9.5", "1.8.24"])
        self.assertEqual(select_version(shown, records, "1.9.1"), "1.9.1")

    def test_choose_output_statuses_cancel_and_eof(self):
        for typed, code, printed in (("1\n", 0, "1.9.6"), ("1.9.6\n", 0, "1.9.6"), ("2\n", 0, "1.8.24"),
                                     ("9.9.9\n1\n", 0, "1.9.6"), ("0\n", 10, ""), ("", 10, "")):
            stdout, stderr = io.StringIO(), io.StringIO()
            with self.subTest(typed=typed), \
                 patch.object(release_discovery, "discover", return_value=self.MIXED), \
                 patch.object(release_discovery.sys, "stdin", _TTYInput(typed)), \
                 patch("builtins.input", side_effect=_reader(typed)), \
                 redirect_stdout(stdout), patch.object(release_discovery.sys, "stderr", stderr):
                self.assertEqual(release_discovery.main(["--choose"]), code)
            self.assertEqual(stdout.getvalue().strip(), printed)
            self.assertIn("UNVERIFIED", stderr.getvalue())
            self.assertNotIn("AVAILABLE_UNVERIFIED", stderr.getvalue())
            self.assertNotIn("запрещена", stderr.getvalue())
            if printed == "1.9.6":
                self.assertIn("MTProxyL 1.9.6 — UNVERIFIED", stderr.getvalue())

    def test_resolve_version_accepts_new_discovered_release_outside_registry(self):
        commit = "a" * 40
        record = {
            "version": "1.8.25",
            "status": "verified",
            "release_commit": commit,
            "digest": "sha256:" + "b" * 64,
        }
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[record]), \
             redirect_stdout(stdout):
            result = release_discovery.main(["--resolve-version", "1.8.25"])
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue().strip(), commit + " " + "b" * 64)

    def test_choose_uses_dynamic_discovery_for_new_stable_releases(self):
        record = {
            "version": "1.8.25",
            "status": "verified",
            "release_commit": "a" * 40,
            "digest": "sha256:" + "b" * 64,
        }
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[record]), \
             patch.object(release_discovery.sys, "stdin", _TTYInput("1\n")), \
             patch("builtins.input", return_value="1"), \
             redirect_stdout(stdout):
            result = release_discovery.main(["--choose"])
        self.assertEqual(result, 0)
        self.assertEqual(stdout.getvalue().strip(), "1.8.25")

    def test_v190_is_available_but_unreviewed_bootstrap_is_installable(self):
        digest = "sha256:b63bfbdeac2d96dfd02da89dc688cd54dea477e6d93ed42071c0e1b026c41802"
        commit = "e8bb2863f7799ea7cd33df4b2b2439ccbca4f858"
        payload = [release("v1.9.0", [asset("mtproxyl-1.9.0.tar.gz", digest, tag="v1.9.0")])]
        def fetch(url):
            if url == API_URL:
                response = payload
            elif url.endswith("/git/ref/tags/v1.9.0"):
                response = {"ref": "refs/tags/v1.9.0",
                            "object": {"sha": "ecbd2d60594ddc5f95f022002719643352086516", "type": "tag"}}
            elif url.endswith("/git/tags/ecbd2d60594ddc5f95f022002719643352086516"):
                response = {"tag": "v1.9.0", "object": {"sha": commit, "type": "commit"}}
            elif url.endswith("/contents/install.sh?ref=" + commit):
                response = {"sha": "30bf2f9e1e2e40dfd6aa41ba17608192c56e33df"}
            else:
                raise OSError("unexpected URL: " + url)
            return json.dumps(response).encode()
        record = discover(fetch)[0]
        self.assertEqual(record["release_status"], "UNVERIFIED")
        self.assertEqual(record["status"], "unverified")
        self.assertTrue(record["install_allowed"])
        self.assertEqual(record["release_commit"], commit)
        self.assertEqual(record["digest"], digest)
        self.assertEqual(find_installable_version([record], "1.9.0"), "1.9.0")
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[record]), redirect_stdout(stdout):
            self.assertEqual(release_discovery.main(["--resolve-version", "1.9.0"]), 0)
        self.assertEqual(stdout.getvalue().strip(), commit + " " + digest.removeprefix("sha256:"))
        self.assertEqual(record["release_status"], "UNVERIFIED")

    def test_malformed_digest_is_blocked(self):
        fetch, _ = self.fetch_payload([release("v1.8.21", [
            asset("mtproxyl-1.8.21.tar.gz", "sha256:not-a-valid-digest")
        ])])
        record = discover(fetch)[0]
        self.assertEqual(record["release_status"], "BLOCKED")
        self.assertFalse(record["install_allowed"])
        self.assertIsNone(record["digest"])

    def test_annotated_tag_name_mismatch_is_blocked(self):
        digest = "sha256:" + "a" * 64
        payload = [release("v1.8.21", [asset("mtproxyl-1.8.21.tar.gz", digest)])]
        fetch, _ = self.fetch_payload(payload)
        original = fetch
        def wrong_annotated_tag(url):
            if url.endswith("/git/tags/fe4365674bb23bb9555724dc278ea20d6985c98d"):
                return json.dumps({
                    "tag": "v1.8.22",
                    "object": {"sha": "10b789b29a079be295a3bf850660832716a8bb83", "type": "commit"},
                }).encode()
            return original(url)
        self.assertEqual(discover(wrong_annotated_tag)[0]["release_status"], "BLOCKED")

    def test_install_resolution_rechecks_discovery_after_manual_selection(self):
        verified = {
            "version": "1.9.0", "status": "verified", "release_status": "VERIFIED",
            "install_allowed": True, "release_commit": "a" * 40,
            "digest": "sha256:" + "b" * 64,
        }
        changed = {
            "version": "1.9.0", "status": "blocked",
            "release_status": "BLOCKED", "install_allowed": False,
            "release_commit": None, "digest": None,
        }
        stdout = io.StringIO()
        with patch.object(release_discovery, "discover", side_effect=[[verified], [changed]]), redirect_stdout(stdout):
            first = release_discovery.main(["--resolve-version", "1.9.0"])
            second = release_discovery.main(["--resolve-version", "1.9.0"])
        self.assertEqual(first, 0)
        self.assertEqual(second, 2)
        self.assertEqual(stdout.getvalue().strip(), "a" * 40 + " " + "b" * 64)

    def test_version_input_cannot_inject_shell_arguments(self):
        record = {"version": "1.9.0", "status": "unverified"}
        for injected in ("1.9.0;touch /tmp/pwned", "1.9.0$(id)", "https://evil.invalid/x", "main", "a" * 40, "1.9.0 --force"):
            with self.subTest(value=injected), self.assertRaises(ValueError):
                find_installable_version([record], injected)

    def test_default_fetch_rejects_untrusted_redirect_host(self):
        class Response:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def geturl(self):
                return "https://evil.githubusercontent.com/redirect"
            def read(self, _limit=-1):
                return b"{}"
        with patch.object(release_discovery.urllib.request, "urlopen", return_value=Response()):
            with self.assertRaisesRegex(DiscoveryError, "left the official GitHub hosts"):
                release_discovery._default_fetch(API_URL)

    def test_default_fetch_rejects_non_https_or_unapproved_initial_host(self):
        for url in ("http://api.github.com/repos/Liafanx/MTProxyL/releases", "https://evil.invalid/releases"):
            with self.subTest(url=url), self.assertRaises(DiscoveryError):
                release_discovery._default_fetch(url)

    def test_fallback_checksum_sidecar_must_name_exact_release_asset(self):
        tag = "v1.8.25"
        commit = "a" * 40
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/Liafanx/MTProxyL/releases/tag/v1.8.25"/></entry>'
            '</feed>'
        )
        asset_name = "mtproxyl-1.8.25.tar.gz"
        sidecar_url = (
            "https://github.com/Liafanx/MTProxyL/releases/download/"
            + tag + "/" + asset_name + ".sha256"
        )
        values = {
            release_discovery.FEED_URL: feed,
            sidecar_url: "a" * 64 + "  different-asset.tar.gz\n",
            f"{release_discovery.RAW_URL}/{commit}/install.sh": "reviewed installer",
        }
        def fetch(url):
            value = values.get(url)
            if value is None:
                raise OSError("unexpected fallback URL: " + url)
            return value.encode()
        with patch.object(release_discovery, "_git_tag_commits", return_value={tag: commit}), \
             patch.object(release_discovery, "_git_blob_sha", return_value=release_discovery.BOOTSTRAP_INSTALLER_BLOB):
            result = release_discovery._discover_from_feed(fetch)[0]
        self.assertEqual(result["release_status"], "BLOCKED")
        self.assertFalse(result["install_allowed"])

    def test_rest_quota_exhaustion_does_not_block_releases(self):
        digest = "sha256:" + "a" * 64
        payload = [release(f"v1.9.{n}", [asset(f"mtproxyl-1.9.{n}.tar.gz", digest)]) for n in (2, 1)]
        calls = []

        def fetch(url):
            calls.append(url)
            if url == API_URL:
                return json.dumps(payload).encode()
            if url.startswith("https://api.github.com/"):
                raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)
            return b"#!/bin/bash\n"
        commits = {"v1.9.2": "b" * 40, "v1.9.1": "c" * 40}
        with patch.object(release_discovery, "_git_tag_commits", return_value=commits) as git:
            records = discover(fetch)
        self.assertEqual([item["release_status"] for item in records], ["UNVERIFIED"] * 2)
        self.assertEqual([item["release_commit"] for item in records], ["b" * 40, "c" * 40])
        git.assert_called_once()
        self.assertEqual(sum(url.startswith("https://api.github.com/") for url in calls), 2)

    def test_real_upstream_discovery_uses_one_rest_request(self):
        digest = "sha256:" + "a" * 64
        payload = [release("v1.9.1", [asset("mtproxyl-1.9.1.tar.gz", digest)])]
        calls = []

        def fetch(url):
            calls.append(url)
            return json.dumps(payload).encode() if url == API_URL else b"#!/bin/bash\n"
        with patch.object(release_discovery, "_default_fetch", fetch), \
             patch.object(release_discovery, "_git_tag_commits", return_value={"v1.9.1": "b" * 40}):
            records = discover()
        self.assertEqual(records[0]["release_status"], "UNVERIFIED")
        self.assertEqual(sum(url.startswith("https://api.github.com/") for url in calls), 1)

    def test_menu_never_offers_a_blocked_release(self):
        blocked = {"version": "1.9.1", "status": "blocked", "release_status": "BLOCKED",
                   "reason": "archive SHA-256 metadata is invalid"}
        self.assertEqual(release_discovery._menu_releases([blocked]), [])
        stderr = io.StringIO()
        with patch.object(release_discovery, "discover", return_value=[blocked]), \
             patch.object(release_discovery.sys, "stdin", _TTYInput("1\n")), \
             patch.object(release_discovery.sys, "stderr", stderr):
            self.assertEqual(release_discovery.main(["--choose"]), 2)

    def test_tampered_asset_digest_or_tag_stays_blocked_at_resolution(self):
        good = "sha256:" + "a" * 64
        bad_url = asset("mtproxyl-1.8.21.tar.gz", good)
        bad_url["browser_download_url"] = "https://evil.invalid/mtproxyl-1.8.21.tar.gz"
        for label, assets in (("digest", [asset("mtproxyl-1.8.21.tar.gz", "sha256:nope")]),
                              ("asset", [asset("other.tar.gz", good)]),
                              ("url", [bad_url])):
            with self.subTest(label=label):
                fetch, _ = self.fetch_payload([release("v1.8.21", assets)])
                records = discover(fetch)
                self.assertEqual(records[0]["release_status"], "BLOCKED")
                with self.assertRaises(ValueError):
                    find_installable_version(records, "1.8.21")


    def test_api_failure_is_not_an_empty_release_list(self):
        def fail(_url):
            raise OSError("offline")
        with self.assertRaises(DiscoveryError):
            discover(fail)

    def test_non_array_response_is_rejected(self):
        fetch, _ = self.fetch_payload({"message": "rate limited"})
        with self.assertRaises(DiscoveryError):
            discover(fetch)



class PinnedInstallerPatchTests(unittest.TestCase):
    def test_patch_adds_registry_digest_check_and_remains_valid_bash(self):
        import subprocess
        from scripts.mtproxyl_pinned_installer import patch_installer
        source = """#!/bin/bash
    got=$(sha256sum "${tmp}/a.tar.gz" | awk '{print $1}')
"""
        digest = "a" * 64
        patched = patch_installer(source, digest)
        self.assertIn('MTPROXYL_EXPECTED_ARCHIVE_SHA256', patched)
        self.assertIn('archive does not match the reviewed MTProxyL SHA-256 pin', patched)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "installer.sh"
            path.write_text(patched, encoding="utf-8")
            checked = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_patched_installer_rejects_archive_digest_mismatch_at_runtime(self):
        import hashlib
        import os
        import subprocess
        from scripts.mtproxyl_pinned_installer import ANCHOR, patch_installer
        source = """#!/usr/bin/env bash
install_from_archive() {
    local tmp="$1" sum="$2" got
""" + ANCHOR + """
    [ "$got" = "$sum" ] || { echo sidecar-mismatch >&2; return 2; }
    echo ARCHIVE_ACCEPTED
}
install_from_archive "$TEST_TMP" "$TEST_SUM"
"""
        with tempfile.TemporaryDirectory() as directory:
            archive_dir = pathlib.Path(directory) / "archive"
            archive_dir.mkdir()
            archive = archive_dir / "a.tar.gz"
            archive.write_bytes(b"test archive bytes")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            script = pathlib.Path(directory) / "installer.sh"
            script.write_text(patch_installer(source, digest), encoding="utf-8")
            env = os.environ.copy()
            env["TEST_TMP"] = str(archive_dir)
            env["TEST_SUM"] = digest
            env["MTPROXYL_EXPECTED_ARCHIVE_SHA256"] = "0" * 64
            rejected = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 2, rejected.stdout + rejected.stderr)
            self.assertNotIn("ARCHIVE_ACCEPTED", rejected.stdout)
            self.assertIn("archive does not match the reviewed MTProxyL SHA-256 pin", rejected.stderr)

            accepted_dir = pathlib.Path(directory) / "archive-accepted"
            accepted_dir.mkdir()
            (accepted_dir / "a.tar.gz").write_bytes(b"test archive bytes")
            env["TEST_TMP"] = str(accepted_dir)
            env["MTPROXYL_EXPECTED_ARCHIVE_SHA256"] = digest
            accepted = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertIn("ARCHIVE_ACCEPTED", accepted.stdout)

    def test_patch_rejects_missing_or_ambiguous_anchor(self):
        from scripts.mtproxyl_pinned_installer import InstallerPatchError, patch_installer, ANCHOR
        with self.assertRaises(InstallerPatchError):
            patch_installer("#!/bin/bash", "a" * 64)
        with self.assertRaises(InstallerPatchError):
            patch_installer(ANCHOR + "\n" + ANCHOR, "a" * 64)

    def test_patch_rejects_malformed_digest(self):
        from scripts.mtproxyl_pinned_installer import InstallerPatchError, patch_installer, ANCHOR
        with self.assertRaises(InstallerPatchError):
            patch_installer(ANCHOR, "not-a-sha256")

if __name__ == "__main__":
    unittest.main()


class TelemtLatestResolverPatchTests(unittest.TestCase):
    def test_latest_resolver_uses_official_api_helper_not_silent_atom_pipeline(self):
        import subprocess
        from scripts.mtproxyl_pinned_installer import patch_binengine
        source = """binengine_latest_version() {
    local _tag
    _tag=$(curl -fsS --max-time 15 "https://api.github.com/repos/${TELEMT_GITHUB}/releases/latest" 2>/dev/null)
    [ -n "$_tag" ] && { echo "$_tag"; return 0; }
    curl -fsS --max-time 15 "https://api.github.com/repos/${TELEMT_GITHUB}/releases?per_page=1"
}

_binengine_fetch_into() {
    local _dir="$1" _ver="$2" _asset="$3"
    curl -fsSL "https://github.com/telemt/telemt/releases/download/${_ver}/${_asset}" -o "$_dir/a.tar.gz"
    tar xzf "$_dir/a.tar.gz" -C "$_dir"
}
binengine_installed() { :; }
"""
        resolver = "/opt/test path/server-deployment/scripts/telemt_release_discovery.py"
        patched = patch_binengine(source, resolver, require_download_contract=True)
        self.assertIn("telemt_release_discovery.py", patched)
        self.assertIn("--latest --format tag", patched)
        self.assertIn('--resolve-version "$_ver" --asset "$_asset" --format pin', patched)
        self.assertIn("Telemt archive SHA-256 mismatch", patched)
        self.assertIn("SHA-256 sidecar is unavailable", patched)
        self.assertIn("TELEMT_GITHUB", patched)
        self.assertNotIn("releases.atom", patched)
        self.assertNotIn("ls-remote --tags", patched)
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "patched-binengine.sh"
            path.write_text(patched, encoding="utf-8")
            checked = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_binary_download_patch_requires_exact_function(self):
        from scripts.mtproxyl_pinned_installer import InstallerPatchError, patch_binengine
        with self.assertRaises(InstallerPatchError):
            patch_binengine("binengine_latest_version() { :; }", require_download_contract=True)

    def test_latest_resolver_patch_rejects_missing_or_ambiguous_function(self):
        from scripts.mtproxyl_pinned_installer import InstallerPatchError, patch_binengine
        with self.assertRaises(InstallerPatchError):
            patch_binengine("binengine_installed() { :; }")
        duplicate = "binengine_latest_version() { :; }\\n" * 2
        with self.assertRaises(InstallerPatchError):
            patch_binengine(duplicate)

    def test_bootstrap_patch_injects_runtime_hook_once(self):
        from scripts.mtproxyl_pinned_installer import (
            ENGINE_HOOK_ANCHOR, InstallerPatchError, patch_bootstrap_installer
        )
        from scripts.mtproxyl_pinned_installer import ANCHOR
        source = ANCHOR + "\\n" + ENGINE_HOOK_ANCHOR + "_files"
        result = patch_bootstrap_installer(source, "a" * 64)
        self.assertIn("MTPROXYL_BINENGINE_PATCHER", result)
        with self.assertRaises(InstallerPatchError):
            patch_bootstrap_installer(source + ENGINE_HOOK_ANCHOR, "a" * 64)
