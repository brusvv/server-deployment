#!/usr/bin/env python3
"""Adversarial local-fixture tests for the dependency lock contract."""
from __future__ import annotations

import copy
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from dependency_lock import (  # noqa: E402
    MAX_LOCK_BYTES,
    DependencyLockError,
    canonical_bytes,
    load_lock_file,
    validate_lock,
)


def valid_lock() -> dict:
    image_digest = "sha256:" + "1" * 64
    package_digest = "sha256:" + "2" * 64
    archive_digest = "sha256:" + "3" * 64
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
                "id": "egamesapi/remnawave-reverse-proxy",
                "kind": "git-source",
                "selection": {"policy": "pinned", "requested": "3.8.4"},
                "resolved": {
                    "repository": "https://github.com/eGamesAPI/remnawave-reverse-proxy.git",
                    "version": "3.8.4",
                    "commit": "a" * 40,
                    "tree": "b" * 40,
                },
            },
            {
                "id": "mtproxyl/archive",
                "kind": "release-archive",
                "selection": {"policy": "custom", "requested": "operator-reviewed-1.8.24"},
                "resolved": {
                    "repository": "https://github.com/Liafanx/MTProxyL",
                    "version": "1.8.24",
                    "tag": "v1.8.24",
                    "asset": "mtproxyl-1.8.24.tar.gz",
                    "source_commit": "c" * 40,
                    "sha256": archive_digest,
                },
            },
            {
                "id": "remnawave/backend",
                "kind": "oci-image",
                "selection": {"policy": "latest", "requested": "3"},
                "resolved": {
                    "repository": "docker.io/remnawave/backend",
                    "version": "3.8.4",
                    "digest": image_digest,
                    "reference": f"docker.io/remnawave/backend@{image_digest}",
                    "architecture": "amd64",
                },
            },
            {
                "id": "ubuntu/docker.io",
                "kind": "apt-package",
                "selection": {"policy": "pinned", "requested": "5:28.0.4-0ubuntu1"},
                "resolved": {
                    "name": "docker.io",
                    "version": "5:28.0.4-0ubuntu1",
                    "architecture": "amd64",
                    "repository": "https://snapshot.ubuntu.com/ubuntu/20261221T000000Z/",
                    "snapshot_id": "20261221T000000Z",
                    "index_sha256": package_digest,
                },
            },
        ],
    }


class DependencyLockContractTests(unittest.TestCase):
    def test_accepts_all_dependency_kinds_and_all_selection_policies(self) -> None:
        document = valid_lock()
        self.assertIs(validate_lock(document), document)
        self.assertEqual(len(document["dependencies"]), 4)

    def test_latest_must_still_resolve_to_an_immutable_oci_digest(self) -> None:
        document = valid_lock()
        image = document["dependencies"][2]
        image["resolved"]["reference"] = "docker.io/remnawave/backend:latest"
        with self.assertRaisesRegex(DependencyLockError, "repository@digest"):
            validate_lock(document)

    def test_oci_reference_must_match_the_recorded_digest(self) -> None:
        document = valid_lock()
        document["dependencies"][2]["resolved"]["reference"] = (
            "docker.io/remnawave/backend@sha256:" + "4" * 64
        )
        with self.assertRaisesRegex(DependencyLockError, "must be repository@digest"):
            validate_lock(document)

    def test_oci_resolved_architecture_must_match_lock_platform(self) -> None:
        document = valid_lock()
        document["dependencies"][2]["resolved"]["architecture"] = "arm64"
        with self.assertRaisesRegex(DependencyLockError, "must match platform.architecture"):
            validate_lock(document)

    def test_apt_package_architecture_must_match_or_be_all(self) -> None:
        document = valid_lock()
        document["dependencies"][3]["resolved"]["architecture"] = "arm64"
        with self.assertRaisesRegex(DependencyLockError, "must match platform.architecture or be all"):
            validate_lock(document)
        document["dependencies"][3]["resolved"]["architecture"] = "all"
        validate_lock(document)

    def test_oci_repository_cannot_hide_a_mutable_tag(self) -> None:
        document = valid_lock()
        document["dependencies"][2]["resolved"]["repository"] = "docker.io/remnawave/backend:3"
        with self.assertRaisesRegex(DependencyLockError, "repository without a tag"):
            validate_lock(document)

    def test_pinned_policy_must_match_resolved_version(self) -> None:
        document = valid_lock()
        document["dependencies"][3]["selection"]["requested"] = "latest"
        with self.assertRaisesRegex(DependencyLockError, "pinned selection"):
            validate_lock(document)

    def test_digest_formats_are_strict(self) -> None:
        for value in ("", "sha256:" + "A" * 64, "sha1:" + "1" * 40, "sha256:" + "1" * 63):
            with self.subTest(value=value):
                document = valid_lock()
                document["dependencies"][2]["resolved"]["digest"] = value
                document["dependencies"][2]["resolved"]["reference"] = (
                    "docker.io/remnawave/backend@" + value
                )
                with self.assertRaises(DependencyLockError):
                    validate_lock(document)

    def test_pinned_release_archive_accepts_exact_version_or_tag(self) -> None:
        document = valid_lock()
        archive = document["dependencies"][1]
        archive["selection"] = {"policy": "pinned", "requested": "v1.8.24"}
        validate_lock(document)
        archive["selection"]["requested"] = "1.8.23"
        with self.assertRaisesRegex(DependencyLockError, "pinned archive request"):
            validate_lock(document)

    def test_git_source_requires_commit_and_tree(self) -> None:
        document = valid_lock()
        document["dependencies"][0]["resolved"]["commit"] = "main"
        with self.assertRaisesRegex(DependencyLockError, "Git object id"):
            validate_lock(document)

    def test_repository_urls_reject_credentials_and_non_https(self) -> None:
        for url in (
            "http://github.com/example/project.git",
            "https://user:password@github.com/example/project.git",
        ):
            with self.subTest(url=url):
                document = valid_lock()
                document["dependencies"][0]["resolved"]["repository"] = url
                with self.assertRaises(DependencyLockError):
                    validate_lock(document)

    def test_archive_asset_cannot_traverse_directories(self) -> None:
        document = valid_lock()
        document["dependencies"][1]["resolved"]["asset"] = "../payload.tar.gz"
        with self.assertRaisesRegex(DependencyLockError, "safe filename"):
            validate_lock(document)

    def test_apt_entry_requires_repository_snapshot_and_index_digest(self) -> None:
        document = valid_lock()
        del document["dependencies"][3]["resolved"]["index_sha256"]
        with self.assertRaisesRegex(DependencyLockError, "missing keys"):
            validate_lock(document)

    def test_duplicate_dependency_ids_are_rejected(self) -> None:
        document = valid_lock()
        document["dependencies"][1]["id"] = document["dependencies"][0]["id"]
        with self.assertRaisesRegex(DependencyLockError, "duplicate dependency id"):
            validate_lock(document)

    def test_dependency_order_is_deterministic(self) -> None:
        document = valid_lock()
        document["dependencies"].reverse()
        with self.assertRaisesRegex(DependencyLockError, "sorted by id"):
            validate_lock(document)

    def test_unknown_fields_fail_closed(self) -> None:
        document = valid_lock()
        document["dependencies"][2]["resolved"]["mutable_tag"] = "latest"
        with self.assertRaisesRegex(DependencyLockError, "unsupported keys"):
            validate_lock(document)

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "duplicate.json"
            path.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            with self.assertRaisesRegex(DependencyLockError, "duplicate JSON object key"):
                load_lock_file(path)

    def test_canonical_bytes_are_stable(self) -> None:
        document = valid_lock()
        first = canonical_bytes(document)
        second = canonical_bytes(copy.deepcopy(document))
        self.assertEqual(first, second)
        self.assertNotIn(b": ", first)
        self.assertNotIn(b", ", first)

    def test_symlink_input_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            target = pathlib.Path(temp) / "target.json"
            link = pathlib.Path(temp) / "link.json"
            target.write_text(json.dumps(valid_lock()), encoding="utf-8")
            link.symlink_to(target)
            with self.assertRaises(DependencyLockError):
                load_lock_file(link)

    def test_fifo_input_is_rejected_without_blocking(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO is not supported on this platform")
        with tempfile.TemporaryDirectory() as temp:
            fifo = pathlib.Path(temp) / "lock.fifo"
            os.mkfifo(fifo)
            with self.assertRaisesRegex(DependencyLockError, "regular file"):
                load_lock_file(fifo)

    def test_oversized_input_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "oversized.json"
            path.write_bytes(b" " * (MAX_LOCK_BYTES + 1))
            with self.assertRaisesRegex(DependencyLockError, "exceeds"):
                load_lock_file(path)


    def test_simple_relative_and_dot_relative_lock_paths_are_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "lock.json"
            path.write_bytes(canonical_bytes(valid_lock()))
            os.chmod(path, 0o600)
            previous = os.getcwd()
            try:
                os.chdir(temp)
                self.assertEqual(load_lock_file("lock.json"), valid_lock())
                self.assertEqual(load_lock_file("./lock.json"), valid_lock())
            finally:
                os.chdir(previous)

    def test_parent_symlink_hardlink_and_writable_lock_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            target = root / "lock.json"
            target.write_bytes(canonical_bytes(valid_lock()))
            os.chmod(target, 0o600)

            alias = root / "alias"
            alias.symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(DependencyLockError, "without symlinks"):
                load_lock_file(alias / "lock.json")
            with self.assertRaisesRegex(DependencyLockError, "parent-traversal"):
                load_lock_file(alias / ".." / "lock.json")

            linked = root / "linked.json"
            os.link(target, linked)
            with self.assertRaisesRegex(DependencyLockError, "exactly one hard link"):
                load_lock_file(linked)

            linked.unlink()
            os.chmod(target, 0o660)
            with self.assertRaisesRegex(DependencyLockError, "group/world writable"):
                load_lock_file(target)

    def test_directory_entry_identity_is_verified_after_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            path = root / "lock.json"
            path.write_bytes(canonical_bytes(valid_lock()))
            os.chmod(path, 0o600)
            real_stat = os.stat

            def report_different_named_inode(target, *args, **kwargs):
                result = real_stat(target, *args, **kwargs)
                if target == "lock.json" and kwargs.get("dir_fd") is not None:
                    values = list(result)
                    values[1] += 1
                    return os.stat_result(values)
                return result

            with mock.patch.object(os, "stat", side_effect=report_different_named_inode):
                with self.assertRaisesRegex(DependencyLockError, "directory entry changed"):
                    load_lock_file(path)

    def test_directory_entry_replacement_during_read_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            path = root / "lock.json"
            replacement = root / "replacement.json"
            payload = canonical_bytes(valid_lock())
            path.write_bytes(payload)
            replacement.write_bytes(payload)
            os.chmod(path, 0o600)
            os.chmod(replacement, 0o600)

            real_read = os.read
            swapped = False

            def replace_name_after_read(fd: int, size: int) -> bytes:
                nonlocal swapped
                data = real_read(fd, size)
                if data and not swapped:
                    os.replace(replacement, path)
                    swapped = True
                return data

            with mock.patch.object(os, "read", side_effect=replace_name_after_read):
                with self.assertRaisesRegex(DependencyLockError, "changed while being read|directory entry changed"):
                    load_lock_file(path)
            self.assertTrue(swapped)
            self.assertEqual(load_lock_file(path), valid_lock())



if __name__ == "__main__":
    unittest.main(verbosity=2)
