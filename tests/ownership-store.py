#!/usr/bin/env python3
"""Filesystem safety and atomicity tests for ownership ledger persistence."""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from ownership.schema import OwnershipError  # noqa: E402
from ownership.store import (  # noqa: E402
    LedgerConflictError,
    LedgerNotFoundError,
    LedgerStoreError,
    MAX_LEDGER_BYTES,
    OwnershipLedgerStore,
)

INSTALLATION_ID = "11111111-1111-4111-8111-111111111111"
OPERATION_ID = "22222222-2222-4222-8222-222222222222"
RESOURCE_ID = "33333333-3333-4333-8333-333333333333"
DIGEST = "a" * 64
TIMESTAMP = "2026-12-13T00:00:00Z"


def document() -> dict:
    return {
        "schema_version": 1,
        "installation_id": INSTALLATION_ID,
        "resources": [
            {
                "resource_id": RESOURCE_ID,
                "resource_type": "systemd_unit",
                "component": "mtproxyl_haproxy",
                "provider": "MTPROXYL_MANAGED",
                "identity": {
                    "unit_name": "mtproxyl-haproxy.service",
                    "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
                    "fragment_sha256": DIGEST,
                    "exec_start_sha256": DIGEST,
                },
                "ownership": {
                    "method": "CREATED",
                    "operation_id": OPERATION_ID,
                    "workflow": "install_ingress",
                    "recorded_at": TIMESTAMP,
                    "attestation_id": None,
                },
                "evidence": [
                    {"kind": "unit_fragment_hash", "value": DIGEST, "observed_at": TIMESTAMP}
                ],
                "lifecycle": "ACTIVE",
            }
        ],
    }


class OwnershipLedgerStoreTests(unittest.TestCase):
    def make_store(self, base: Path) -> tuple[OwnershipLedgerStore, Path]:
        parent = base / "private-parent"
        parent.mkdir(mode=0o700)
        directory = parent / "ownership"
        directory.mkdir(mode=0o700)
        os.chmod(parent, 0o700)
        os.chmod(directory, 0o700)
        return OwnershipLedgerStore(directory, _owner_uid=os.geteuid()), directory

    def test_create_load_and_compare_and_swap_update(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            loaded, loaded_revision = store.load()
            self.assertEqual(loaded, document())
            self.assertEqual(revision, loaded_revision)
            self.assertEqual((directory / "ledger.json").stat().st_mode & 0o777, 0o600)

            updated = copy.deepcopy(loaded)
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            next_revision = store.save(updated, expected_digest=revision)
            self.assertNotEqual(next_revision, revision)
            self.assertEqual(store.load()[0], updated)

    def test_explicit_initialize_creates_empty_ledger_once(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            created, digest = store.initialize()
            self.assertEqual(created["resources"], [])
            self.assertEqual(len(created["installation_id"]), 36)
            loaded, loaded_digest = store.load()
            self.assertEqual(loaded, created)
            self.assertEqual(loaded_digest, digest)
            with self.assertRaises(LedgerConflictError):
                store.initialize()

    def test_create_only_never_overwrites_existing_ledger(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            with self.assertRaises(LedgerConflictError):
                store.save(document(), expected_digest=None)

    def test_stale_revision_is_rejected_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            with self.assertRaises(LedgerConflictError):
                store.save(document(), expected_digest="0" * 64)
            self.assertEqual(store.load()[1], revision)

    def test_missing_ledger_is_not_created_implicitly(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            with self.assertRaises(LedgerNotFoundError):
                store.load()
            self.assertFalse((directory / "ledger.json").exists())

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            (directory / "ledger.json").write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            os.chmod(directory / "ledger.json", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_ledger_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            target = Path(tmp) / "outside.json"
            target.write_text("{}", encoding="utf-8")
            (directory / "ledger.json").symlink_to(target)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_fifo_ledger_is_rejected_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.mkfifo(directory / "ledger.json", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_fifo_lock_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.mkfifo(directory / ".ledger.lock", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.save(document(), expected_digest=None)

    def test_hardlinked_ledger_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            os.link(directory / "ledger.json", Path(tmp) / "outside-link")
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_unsafe_ledger_permissions_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            os.chmod(directory / "ledger.json", 0o644)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_oversized_ledger_is_rejected_before_parse(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            path = directory / "ledger.json"
            path.write_bytes(b" " * (MAX_LEDGER_BYTES + 1))
            os.chmod(path, 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_ledger_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            target = base / "real"
            target.mkdir(mode=0o700)
            link = base / "link"
            link.symlink_to(target, target_is_directory=True)
            store = OwnershipLedgerStore(link, _owner_uid=os.geteuid())
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_parent_component_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            real_parent = base / "real-parent"
            real_parent.mkdir(mode=0o700)
            target = real_parent / "ownership"
            target.mkdir(mode=0o700)
            link = base / "parent-link"
            link.symlink_to(real_parent, target_is_directory=True)
            store = OwnershipLedgerStore(link / "ownership", _owner_uid=os.geteuid())
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_writable_parent_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.chmod(directory.parent, 0o777)
            try:
                with self.assertRaises(LedgerStoreError):
                    store.load()
            finally:
                os.chmod(directory.parent, 0o700)

    def test_lock_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            target = Path(tmp) / "outside-lock"
            target.write_text("", encoding="utf-8")
            (directory / ".ledger.lock").symlink_to(target)
            with self.assertRaises(LedgerStoreError):
                store.save(document(), expected_digest=None)

    def test_failed_replace_preserves_previous_ledger_and_cleans_temp(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.replace", side_effect=OSError("injected replace failure")):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            self.assertEqual(store.load()[1], revision)
            self.assertEqual(list(directory.glob(".ledger.*.tmp")), [])

    def test_temp_file_is_cleaned_when_file_fsync_fails(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.fsync", side_effect=OSError("injected file fsync failure")):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            self.assertEqual(store.load()[1], revision)
            self.assertEqual(list(directory.glob(".ledger.*.tmp")), [])

    def test_directory_fsync_failure_requires_reload_after_replace(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.fsync", side_effect=[None, OSError("injected directory fsync failure")]):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            loaded, new_revision = store.load()
            self.assertEqual(loaded, updated)
            self.assertNotEqual(new_revision, revision)

    def test_relative_ledger_directory_is_rejected(self) -> None:
        with self.assertRaises(LedgerStoreError):
            OwnershipLedgerStore("relative/ownership", _owner_uid=os.geteuid())

    def test_invalid_document_is_rejected_before_filesystem_access(self) -> None:
        store = OwnershipLedgerStore("/definitely/missing/ownership/path")
        with self.assertRaises(OwnershipError):
            store.save({"schema_version": 99}, expected_digest=None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
