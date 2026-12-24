#!/usr/bin/env python3
"""Offline deterministic tests for official Telemt release discovery."""
from __future__ import annotations

import io
import json
import urllib.error
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from scripts import telemt_release_discovery as td


ASSET = "telemt-x86_64-linux-gnu.tar.gz"
DIGEST = "0570762ddcd79530d666b09e955b955bb52c9e134cc8b8ed1a0f50ad28d58a0e"
COMMIT = "66708d2866f3f3a4541c4fa67984d408e71a8af4"
TAG_OBJECT = "881210fd4c320735fad3978a291b565afae4b61e"


def release(tag="3.5.17", *, prerelease=False, draft=False, assets=True):
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "html_url": "https://github.com/telemt/telemt/releases/tag/" + tag,
        "assets": [{
            "name": ASSET,
            "size": 7_390_936,
            "digest": "sha256:" + DIGEST,
            "browser_download_url": (
                "https://github.com/telemt/telemt/releases/download/" + tag + "/" + ASSET
            ),
        }] if assets else [],
    }


class FakeGit:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return type("Result", (), {
            "stdout": self.stdout, "stderr": self.stderr, "returncode": self.returncode
        })()


class FakeFetch:
    def __init__(self, values):
        self.values = values
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        value = self.values.get(url)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise OSError("fixture has no response for " + url)
        if isinstance(value, (dict, list)):
            return json.dumps(value).encode()
        if isinstance(value, str):
            return value.encode()
        return value


def api_fixture(*, tag="3.5.17", annotated=False, release_payload=None):
    ref_url = td.API_ROOT + "/git/ref/tags/" + tag
    values = {
        td.LATEST_URL: release_payload if release_payload is not None else release(tag),
        td.API_ROOT + "/releases/tags/" + tag: release_payload if release_payload is not None else release(tag),
    }
    if annotated:
        values[ref_url] = {"ref": "refs/tags/" + tag,
                           "object": {"sha": TAG_OBJECT, "type": "tag"}}
        values[td.API_ROOT + "/git/tags/" + TAG_OBJECT] = {
            "tag": tag, "object": {"sha": COMMIT, "type": "commit"}
        }
    else:
        values[ref_url] = {"ref": "refs/tags/" + tag,
                           "object": {"sha": COMMIT, "type": "commit"}}
    return values


class TelemtReleaseDiscoveryTests(unittest.TestCase):
    def test_api_latest_lightweight_tag_and_official_asset_digest(self):
        fetch = FakeFetch(api_fixture())
        pin = td.resolve_release(asset=ASSET, fetch=fetch)
        self.assertEqual(pin["tag"], "3.5.17")
        self.assertEqual(pin["version"], "3.5.17")
        self.assertEqual(pin["commit"], COMMIT)
        self.assertEqual(pin["sha256"], DIGEST)
        self.assertEqual(pin["source"], "github_releases_api")

    def test_annotated_tag_is_peeled_to_exact_commit(self):
        fetch = FakeFetch(api_fixture(tag="v3.5.17", annotated=True))
        pin = td.resolve_release("3.5.17", ASSET, fetch)
        self.assertEqual(pin["tag"], "v3.5.17")
        self.assertEqual(pin["commit"], COMMIT)
        self.assertIn(td.API_ROOT + "/git/tags/" + TAG_OBJECT, fetch.calls)

    def test_annotated_tag_name_mismatch_is_rejected(self):
        values = api_fixture(tag="3.5.17", annotated=True)
        values[td.API_ROOT + "/git/tags/" + TAG_OBJECT] = {
            "tag": "3.5.18", "object": {"sha": COMMIT, "type": "commit"}
        }
        fetch = FakeFetch(values)
        git = FakeGit(stdout=COMMIT + " refs/tags/3.5.17\n")
        with self.assertRaisesRegex(td.TagIntegrityError, "tag name does not match"):
            td.resolve_release(asset=ASSET, fetch=fetch, run_git=git)
        self.assertEqual(git.calls, [])

    def test_lightweight_tag_ref_must_match_exact_name(self):
        values = api_fixture()
        values[td.API_ROOT + "/git/ref/tags/3.5.17"] = {
            "ref": "refs/tags/3.5.18", "object": {"sha": COMMIT, "type": "commit"}
        }
        git = FakeGit(stdout=COMMIT + " refs/tags/3.5.17\n")
        with self.assertRaisesRegex(td.TagIntegrityError, "does not exactly match"):
            td.resolve_release(asset=ASSET, fetch=FakeFetch(values), run_git=git)
        self.assertEqual(git.calls, [])

    def test_prerelease_and_draft_are_excluded(self):
        for candidate in (release(prerelease=True), release(draft=True),
                          release("3.5.18-rc.1")):
            values = {
                td.LATEST_URL: candidate,
                td.RELEASES_URL: [candidate],
                td.ATOM_URL: '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
            }
            git = FakeGit(returncode=1, stderr="no tags")
            with self.subTest(candidate=candidate["tag_name"]):
                with self.assertRaises(td.DiscoveryError):
                    td.resolve_release(fetch=FakeFetch(values), run_git=git)

    def test_no_latest_endpoint_uses_sorted_stable_release_collection(self):
        values = {
            td.LATEST_URL: urllib.error.HTTPError(td.LATEST_URL, 404, "not found", {}, None),
            td.RELEASES_URL: [
                release("3.5.9"),
                release("3.5.17"),
                release("3.5.18-rc.1", prerelease=True),
            ],
            td.API_ROOT + "/git/ref/tags/3.5.17": {
                "ref": "refs/tags/3.5.17", "object": {"sha": COMMIT, "type": "commit"}
            },
        }
        pin = td.resolve_release(fetch=FakeFetch(values))
        self.assertEqual(pin["tag"], "3.5.17")
        self.assertEqual(pin["source"], "github_releases_api")

    def test_primary_timeout_atom_and_api_tag_fallback_succeed(self):
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/telemt/telemt/releases/tag/3.5.17"/></entry>'
            '</feed>'
        )
        values = {
            td.LATEST_URL: TimeoutError("primary timeout"),
            td.RELEASES_URL: TimeoutError("release collection timeout"),
            td.ATOM_URL: feed,
            td.API_ROOT + "/git/ref/tags/3.5.17": {
                "ref": "refs/tags/3.5.17", "object": {"sha": COMMIT, "type": "commit"}
            },
        }
        pin = td.resolve_release(fetch=FakeFetch(values))
        self.assertEqual(pin["tag"], "3.5.17")
        self.assertEqual(pin["source"], "github_atom+github_api_tag")

    def test_rate_limit_atom_and_git_fallback_succeed_with_sidecar_pin(self):
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/telemt/telemt/releases/tag/3.5.17"/></entry>'
            '</feed>'
        )
        values = {
            td.LATEST_URL: urllib.error.HTTPError(td.LATEST_URL, 403, "rate limit", {}, None),
            td.RELEASES_URL: urllib.error.HTTPError(td.RELEASES_URL, 403, "rate limit", {}, None),
            td.ATOM_URL: feed,
            "https://github.com/telemt/telemt/releases/download/3.5.17/" + ASSET + ".sha256":
                DIGEST + "  " + ASSET + "\n",
        }
        git = FakeGit(
            stdout=COMMIT + " refs/tags/3.5.17\n"
        )
        pin = td.resolve_release(asset=ASSET, fetch=FakeFetch(values), run_git=git)
        self.assertEqual(pin["source"], "github_atom+git_smart_http")
        self.assertEqual(pin["commit"], COMMIT)
        self.assertEqual(pin["sha256"], DIGEST)

    def test_atom_malformed_xml_falls_back_to_git_smart_http(self):
        values = {
            td.LATEST_URL: OSError("API unavailable"),
            td.RELEASES_URL: OSError("API unavailable"),
            td.ATOM_URL: b"<feed><broken>",
        }
        git = FakeGit(stdout=(
            "a" * 40 + " refs/tags/3.5.9\n"
            + COMMIT + " refs/tags/3.5.17\n"
            + "b" * 40 + " refs/tags/3.5.17^{}\n"
        ))
        pin = td.resolve_release(fetch=FakeFetch(values), run_git=git)
        self.assertEqual(pin["tag"], "3.5.17")
        self.assertEqual(pin["commit"], "b" * 40)
        self.assertEqual(pin["source"], "git_smart_http")

    def test_empty_atom_and_unresolvable_git_report_both_sources(self):
        values = {
            td.LATEST_URL: OSError("API offline"),
            td.RELEASES_URL: OSError("API offline"),
            td.ATOM_URL: '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
        }
        git = FakeGit(returncode=1, stderr="temporary DNS failure")
        with self.assertRaisesRegex(td.DiscoveryError, "Atom feed.*Git smart HTTP"):
            td.resolve_release(fetch=FakeFetch(values), run_git=git)

    def test_malformed_json_is_diagnostic_and_does_not_produce_a_tag(self):
        values = {
            td.LATEST_URL: b"{not-json",
            td.RELEASES_URL: b"{also-not-json",
            td.ATOM_URL: b"<feed><bad>",
        }
        stderr, stdout = io.StringIO(), io.StringIO()
        with patch.object(td.sys, "stderr", stderr), redirect_stdout(stdout):
            result = td.main(["--latest"], fetch=FakeFetch(values),
                             run_git=FakeGit(returncode=1, stderr="git offline"))
        self.assertEqual(result, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("malformed JSON", stderr.getvalue())
        self.assertIn("git offline", stderr.getvalue())

    def test_atom_empty_and_no_stable_git_tag_does_not_select_any_version(self):
        values = {
            td.LATEST_URL: TimeoutError("timeout"),
            td.RELEASES_URL: TimeoutError("timeout"),
            td.ATOM_URL: '<feed xmlns="http://www.w3.org/2005/Atom"></feed>',
        }
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            result = td.main(["--latest"], fetch=FakeFetch(values),
                             run_git=FakeGit(returncode=0, stdout=""))
        self.assertEqual(result, 2)
        self.assertIn("no stable semantic-version tags", stderr.getvalue())

    def test_requested_stable_version_is_found_in_fallback_instead_of_latest_substitution(self):
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/telemt/telemt/releases/tag/3.5.17"/></entry>'
            '<entry><link href="https://github.com/telemt/telemt/releases/tag/3.5.9"/></entry>'
            '</feed>'
        )
        values = {
            td.API_ROOT + "/releases/tags/3.5.9":
                urllib.error.HTTPError(td.API_ROOT + "/releases/tags/3.5.9", 404, "not found", {}, None),
            td.ATOM_URL: feed,
            td.API_ROOT + "/git/ref/tags/3.5.9": {
                "ref": "refs/tags/3.5.9", "object": {"sha": "a" * 40, "type": "commit"}
            },
        }
        pin = td.resolve_release("3.5.9", fetch=FakeFetch(values))
        self.assertEqual(pin["tag"], "3.5.9")
        self.assertEqual(pin["commit"], "a" * 40)

    def test_requested_prerelease_and_malformed_version_are_rejected(self):
        for bad in ("3.5.17-rc.1", "latest", "main", "3.5.17;touch /tmp/x", "https://evil.invalid"):
            with self.subTest(version=bad), self.assertRaises(td.DiscoveryError):
                td.resolve_release(bad, fetch=FakeFetch({}))

    def test_asset_name_and_checksum_sidecar_are_strict(self):
        with self.assertRaisesRegex(td.DiscoveryError, "unsupported Telemt release asset"):
            td.resolve_release(asset="../../evil.tar.gz", fetch=FakeFetch({}))

        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link href="https://github.com/telemt/telemt/releases/tag/3.5.17"/></entry>'
            '</feed>'
        )
        values = {
            td.LATEST_URL: urllib.error.HTTPError(td.LATEST_URL, 403, "rate limit", {}, None),
            td.RELEASES_URL: urllib.error.HTTPError(td.RELEASES_URL, 403, "rate limit", {}, None),
            td.ATOM_URL: feed,
            "https://github.com/telemt/telemt/releases/download/3.5.17/" + ASSET + ".sha256":
                "0" * 64 + "  different-asset.tar.gz\n",
        }
        with self.assertRaisesRegex(td.DiscoveryError, "names a different asset"):
            td.resolve_release(asset=ASSET, fetch=FakeFetch(values),
                               run_git=FakeGit(stdout=COMMIT + " refs/tags/3.5.17\n"))

    def test_retry_is_bounded_and_deterministic(self):
        calls = []
        def flaky(url):
            calls.append(url)
            if len(calls) == 1:
                raise TimeoutError("first request timed out")
            return b"ok"
        sleeps = []
        self.assertEqual(td._get("https://api.github.com/test", flaky, sleeper=sleeps.append), b"ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [0.25])

    def test_latest_redirect_must_remain_on_official_https_host(self):
        class Response:
            status = 200
            def __init__(self, final_url):
                self.final_url = final_url
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def geturl(self):
                return self.final_url
            def read(self):
                return b"ok"
        with patch.object(td.urllib.request, "urlopen",
                          return_value=Response("https://attacker.invalid/redirect")):
            with self.assertRaisesRegex(td.DiscoveryError, "official GitHub download hosts"):
                td._default_fetch(td.ATOM_URL)

    def test_api_redirect_and_non_https_are_not_trusted(self):
        with self.assertRaisesRegex(td.DiscoveryError, "non-official or non-HTTPS"):
            td._default_fetch("http://api.github.com/repos/telemt/telemt/releases/latest")


if __name__ == "__main__":
    unittest.main()
