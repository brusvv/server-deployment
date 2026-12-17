#!/usr/bin/env python3
"""Unit tests for the ownership ledger schema (no host access or mutation)."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from ownership.schema import OwnershipError, validate_ledger  # noqa: E402


INSTALLATION_ID = "11111111-1111-4111-8111-111111111111"
OPERATION_ID = "22222222-2222-4222-8222-222222222222"
RESOURCE_ID = "33333333-3333-4333-8333-333333333333"
ATTESTATION_ID = "44444444-4444-4444-8444-444444444444"
DIGEST = "a" * 64
TIMESTAMP = "2026-12-13T00:00:00Z"


def record() -> dict:
    return {
        "resource_id": RESOURCE_ID,
        "resource_type": "systemd_unit",
        "component": "mtproxyl_haproxy",
        "provider": "MTPROXYL_MANAGED",
        "identity": {
            "unit_name": "mtproxyl-haproxy.service",
            "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
            "fragment_sha256": DIGEST,
            "directive_name": "ExecStart",
            "directive_sha256": DIGEST,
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


def ledger() -> dict:
    return {
        "schema_version": 1,
        "installation_id": INSTALLATION_ID,
        "resources": [record()],
    }


class OwnershipSchemaTests(unittest.TestCase):
    def test_accepts_valid_created_resource(self) -> None:
        self.assertEqual(validate_ledger(ledger()), ledger())

    def test_accepts_explicitly_adopted_resource_with_attestation(self) -> None:
        value = ledger()
        value["resources"][0]["ownership"]["method"] = "ADOPTED"
        value["resources"][0]["ownership"]["attestation_id"] = ATTESTATION_ID
        self.assertEqual(validate_ledger(value), value)

    def test_rejects_adoption_without_attestation(self) -> None:
        value = ledger()
        value["resources"][0]["ownership"]["method"] = "ADOPTED"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_duplicate_resource_ids(self) -> None:
        value = ledger()
        value["resources"].append(copy.deepcopy(value["resources"][0]))
        value["resources"][1]["identity"]["unit_name"] = "telemt.service"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_duplicate_resource_identity(self) -> None:
        value = ledger()
        duplicate = copy.deepcopy(value["resources"][0])
        duplicate["resource_id"] = "55555555-5555-4555-8555-555555555555"
        value["resources"].append(duplicate)
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_unmanaged_resource_type(self) -> None:
        value = ledger()
        value["resources"][0]["resource_type"] = "systemd_pattern"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_identity_drift_fields_and_unknown_keys(self) -> None:
        value = ledger()
        value["resources"][0]["identity"]["unit_name"] = "mtproxyl*.service"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)
        value = ledger()
        value["resources"][0]["unexpected"] = True
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_secret_material(self) -> None:
        value = ledger()
        value["resources"][0]["identity"]["api_token"] = "must-not-be-stored"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_non_utc_timestamp(self) -> None:
        value = ledger()
        value["resources"][0]["ownership"]["recorded_at"] = "2026-12-13T00:00:00+03:00"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_planned_resource_may_have_no_live_evidence(self) -> None:
        value = ledger()
        value["resources"][0]["lifecycle"] = "PLANNED"
        value["resources"][0]["evidence"] = []
        self.assertEqual(validate_ledger(value), value)

    def test_recovery_required_resource_may_have_no_readback_evidence(self) -> None:
        value = ledger()
        value["resources"][0]["lifecycle"] = "RECOVERY_REQUIRED"
        self.assertEqual(validate_ledger(value), value)

    def test_rejects_active_resource_without_evidence(self) -> None:
        value = ledger()
        value["resources"][0]["evidence"] = []
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_accepts_legacy_schema_v1_service_identity(self) -> None:
        value = ledger()
        value["resources"][0]["identity"] = {
            "unit_name": "mtproxyl-haproxy.service",
            "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
            "fragment_sha256": DIGEST,
            "exec_start_sha256": DIGEST,
        }
        self.assertEqual(validate_ledger(value), value)

    def test_accepts_timer_identity_with_oncalendar_directive(self) -> None:
        value = ledger()
        value["resources"][0]["identity"] = {
            "unit_name": "server-deployment-routing-sources.timer",
            "fragment_path": "/etc/systemd/system/server-deployment-routing-sources.timer",
            "fragment_sha256": DIGEST,
            "directive_name": "OnCalendar",
            "directive_sha256": DIGEST,
        }
        self.assertEqual(validate_ledger(value), value)

    def test_rejects_unit_directive_mismatch(self) -> None:
        value = ledger()
        value["resources"][0]["identity"]["unit_name"] = "server-deployment-routing-sources.timer"
        value["resources"][0]["identity"]["fragment_path"] = "/etc/systemd/system/server-deployment-routing-sources.timer"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_accepts_filesystem_identity(self) -> None:
        value = ledger()
        value["resources"][0]["resource_type"] = "filesystem_path"
        value["resources"][0]["identity"] = {
            "path": "/opt/mtproxyl",
            "device": 2049,
            "inode": 12345,
            "marker_sha256": DIGEST,
        }
        self.assertEqual(validate_ledger(value), value)

    def test_accepts_compose_identity_bound_to_installation(self) -> None:
        value = ledger()
        value["resources"][0]["resource_type"] = "compose_project"
        value["resources"][0]["identity"] = {
            "project_name": "remnawave",
            "project_dir": "/opt/remnawave",
            "compose_files": [{"path": "docker-compose.yml", "sha256": DIGEST}],
            "installation_label_value": INSTALLATION_ID,
        }
        self.assertEqual(validate_ledger(value), value)

    def test_accepts_remote_api_object_identity(self) -> None:
        value = ledger()
        value["resources"][0]["resource_type"] = "remote_api_object"
        value["resources"][0]["identity"] = {
            "object_type": "config_profile",
            "object_id": "provider-object-123",
        }
        self.assertEqual(validate_ledger(value), value)

    def test_rejects_non_string_object_keys(self) -> None:
        value = ledger()
        value[7] = "unexpected"
        with self.assertRaises(OwnershipError):
            validate_ledger(value)

    def test_rejects_filesystem_path_traversal(self) -> None:
        value = ledger()
        item = value["resources"][0]
        item["resource_type"] = "filesystem_path"
        item["identity"] = {
            "path": "/opt/../etc",
            "device": 1,
            "inode": 2,
            "marker_sha256": DIGEST,
        }
        with self.assertRaises(OwnershipError):
            validate_ledger(value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
