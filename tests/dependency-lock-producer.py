#!/usr/bin/env python3
"""Adversarial fixtures for the common dependency lock producer."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import dependency_lock_producer as producer


def bundle() -> dict:
    image = "sha256:" + "1" * 64
    package = "sha256:" + "2" * 64
    archive = "sha256:" + "3" * 64
    return {
        "created_at": "2026-12-21T02:00:00Z",
        "platform": {"distribution": "ubuntu", "release": "24.04", "architecture": "amd64"},
        "dependencies": [
            {
                "id": "egamesapi/remnawave-reverse-proxy",
                "kind": "git-source",
                "selection": {"policy": "pinned", "requested": "3.8.4"},
                "resolved": {
                    "repository": "https://github.com/eGamesAPI/remnawave-reverse-proxy.git",
                    "version": "3.8.4", "commit": "a" * 40, "tree": "b" * 40,
                },
            },
            {
                "id": "mtproxyl/archive",
                "kind": "release-archive",
                "selection": {"policy": "custom", "requested": "operator-reviewed-1.8.24"},
                "resolved": {
                    "repository": "https://github.com/Liafanx/MTProxyL",
                    "version": "1.8.24", "tag": "v1.8.24",
                    "asset": "mtproxyl-1.8.24.tar.gz",
                    "source_commit": "c" * 40, "sha256": archive,
                },
            },
            {
                "id": "remnawave/backend",
                "kind": "oci-image",
                "selection": {"policy": "latest", "requested": "3"},
                "resolved": {
                    "repository": "docker.io/remnawave/backend",
                    "version": "3.8.4", "digest": image,
                    "reference": f"docker.io/remnawave/backend@{image}",
                    "architecture": "amd64",
                },
            },
            {
                "id": "ubuntu/docker.io",
                "kind": "apt-package",
                "selection": {"policy": "pinned", "requested": "5:28.0.4-0ubuntu1"},
                "resolved": {
                    "name": "docker.io", "version": "5:28.0.4-0ubuntu1",
                    "architecture": "amd64",
                    "repository": "https://snapshot.ubuntu.com/ubuntu/20261221T000000Z/",
                    "snapshot_id": "20261221T000000Z", "index_sha256": package,
                },
            },
        ],
    }


class DependencyLockProducerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        os.chmod(self.root, 0o700)
        self.bundle_path = self.root / "bundle.json"
        self.output = self.root / "dependency-lock.json"
        self.write_bundle(bundle())

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_bundle(self, value: dict) -> None:
        self.bundle_path.write_text(json.dumps(value), encoding="utf-8")
        os.chmod(self.bundle_path, 0o600)

    def test_builds_canonical_lock_for_all_four_dependency_kinds(self):
        document = producer.load_resolution_bundle(self.bundle_path)
        self.assertEqual(
            [x["kind"] for x in document["dependencies"]],
            ["git-source", "release-archive", "oci-image", "apt-package"],
        )
        payload = producer.build_lock_bytes(document)
        result = producer.publish_lock(payload, self.output)
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual(result["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(self.output.read_bytes(), payload)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.root / ".dependency-lock.json.lock").stat().st_mode), 0o600)

    def test_bundle_rejects_duplicate_json_keys(self):
        self.bundle_path.write_bytes(
            b'{"created_at":"2026-12-21T02:00:00Z","created_at":"x","platform":{},"dependencies":[{}]}'
        )
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "duplicate object key"):
            producer.load_resolution_bundle(self.bundle_path)

    def test_bundle_rejects_duplicate_dependency_ids(self):
        value = bundle()
        value["dependencies"][1]["id"] = value["dependencies"][0]["id"]
        self.write_bundle(value)
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "duplicate dependency id"):
            producer.load_resolution_bundle(self.bundle_path)

    def test_bundle_rejects_unknown_top_level_keys(self):
        value = bundle()
        value["unreviewed"] = True
        self.write_bundle(value)
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "exactly created_at"):
            producer.load_resolution_bundle(self.bundle_path)

    def test_input_symlink_and_symlinked_parent_are_rejected(self):
        external = self.root / "external.json"
        external.write_text(json.dumps(bundle()), encoding="utf-8")
        os.chmod(external, 0o600)
        link = self.root / "bundle-link.json"
        link.symlink_to(external)
        with self.assertRaises(producer.DependencyLockProducerError):
            producer.load_resolution_bundle(link)
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(producer.DependencyLockProducerError):
            producer.load_resolution_bundle(alias / "bundle.json")
        self.assertEqual(external.read_text(encoding="utf-8"), json.dumps(bundle()))

    def test_world_writable_input_is_rejected(self):
        os.chmod(self.bundle_path, 0o666)
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "group/world-writable"):
            producer.load_resolution_bundle(self.bundle_path)

    def test_create_only_and_compare_and_swap_semantics(self):
        first = producer.produce_lock(self.bundle_path, self.output)
        original = self.output.read_bytes()
        with self.assertRaises(producer.PublicationConflictError):
            producer.produce_lock(self.bundle_path, self.output)
        self.assertEqual(self.output.read_bytes(), original)
        value = bundle()
        value["created_at"] = "2026-12-21T03:00:00Z"
        self.write_bundle(value)
        second = producer.produce_lock(
            self.bundle_path, self.output, expected_current_sha256=first["sha256"]
        )
        self.assertNotEqual(first["sha256"], second["sha256"])
        new_bytes = self.output.read_bytes()
        with self.assertRaises(producer.PublicationConflictError):
            producer.produce_lock(
                self.bundle_path, self.output, expected_current_sha256=first["sha256"]
            )
        self.assertEqual(self.output.read_bytes(), new_bytes)

    def test_expected_hash_cannot_update_absent_destination(self):
        with self.assertRaises(producer.PublicationConflictError):
            producer.produce_lock(
                self.bundle_path, self.output, expected_current_sha256="a" * 64
            )
        self.assertFalse(self.output.exists())

    def test_symlink_and_hardlink_destinations_are_rejected(self):
        external = self.root / "external.txt"
        external.write_text("preserve", encoding="utf-8")
        os.chmod(external, 0o600)
        self.output.symlink_to(external)
        with self.assertRaises(producer.DependencyLockProducerError):
            producer.produce_lock(self.bundle_path, self.output)
        self.assertTrue(self.output.is_symlink())
        self.assertEqual(external.read_text(encoding="utf-8"), "preserve")
        self.output.unlink()
        os.link(external, self.output)
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "single-link"):
            producer.produce_lock(self.bundle_path, self.output)
        self.assertEqual(external.read_text(encoding="utf-8"), "preserve")
        self.assertEqual(external.stat().st_nlink, 2)

    def test_wrong_mode_existing_destination_is_rejected(self):
        self.output.write_text("existing", encoding="utf-8")
        os.chmod(self.output, 0o644)
        with self.assertRaises(producer.DependencyLockProducerError):
            producer.produce_lock(self.bundle_path, self.output)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "existing")

    def test_invalid_relative_output_path_is_rejected(self):
        payload = producer.build_lock_bytes(producer.load_resolution_bundle(self.bundle_path))
        with self.assertRaisesRegex(producer.DependencyLockProducerError, "absolute"):
            producer.publish_lock(payload, pathlib.Path("relative/lock.json"))

    def test_failed_replace_preserves_absence_and_removes_only_its_temp_file(self):
        payload = producer.build_lock_bytes(producer.load_resolution_bundle(self.bundle_path))
        with mock.patch.object(producer.os, "replace", side_effect=OSError("injected replace failure")):
            with self.assertRaises(producer.DependencyLockProducerError):
                producer.publish_lock(payload, self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob(".dependency-lock.json.tmp.*")))

    def test_partial_write_failure_preserves_previous_lock_and_cleans_candidate(self):
        original_payload = producer.build_lock_bytes(producer.load_resolution_bundle(self.bundle_path))
        producer.publish_lock(original_payload, self.output)
        original_sha = hashlib.sha256(original_payload).hexdigest()

        updated = bundle()
        updated["created_at"] = "2026-12-21T05:00:00Z"
        self.write_bundle(updated)
        candidate_payload = producer.build_lock_bytes(producer.load_resolution_bundle(self.bundle_path))
        real_write = os.write
        calls = 0

        def partial_then_enospc(fd: int, data: bytes) -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                return real_write(fd, data[: max(1, len(data) // 2)])
            raise OSError(28, "injected no space left on device")

        with mock.patch.object(producer.os, "write", side_effect=partial_then_enospc):
            with self.assertRaises(producer.DependencyLockProducerError):
                producer.publish_lock(
                    candidate_payload,
                    self.output,
                    expected_current_sha256=original_sha,
                )

        self.assertEqual(self.output.read_bytes(), original_payload)
        self.assertFalse(list(self.root.glob(".dependency-lock.json.tmp.*")))


    def test_directory_fsync_failure_reports_uncertain_and_preserves_published_bytes(self):
        payload = producer.build_lock_bytes(producer.load_resolution_bundle(self.bundle_path))
        real_fsync = os.fsync
        calls = 0

        def fail_second_fsync(fd: int) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected parent directory fsync failure")
            real_fsync(fd)

        with mock.patch.object(producer.os, "fsync", side_effect=fail_second_fsync):
            with self.assertRaises(producer.PublicationUncertainError):
                producer.publish_lock(payload, self.output)
        self.assertEqual(self.output.read_bytes(), payload)

    def test_concurrent_create_only_publishers_serialize_and_only_one_wins(self):
        second_path = self.root / "bundle-second.json"
        other = bundle()
        other["created_at"] = "2026-12-21T04:00:00Z"
        second_path.write_text(json.dumps(other), encoding="utf-8")
        os.chmod(second_path, 0o600)
        barrier = threading.Barrier(2)
        results: list[str] = []

        def worker(path: pathlib.Path) -> None:
            barrier.wait(timeout=5)
            try:
                producer.produce_lock(path, self.output)
                results.append("published")
            except producer.PublicationConflictError:
                results.append("conflict")

        threads = [
            threading.Thread(target=worker, args=(self.bundle_path,)),
            threading.Thread(target=worker, args=(second_path,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertCountEqual(results, ["published", "conflict"])
        producer._validate_existing_lock(self.output.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
