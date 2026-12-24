#!/usr/bin/env python3
"""Offline tests for the read-only Extended+ runtime evidence collector."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

from scripts import extended_plus_runtime_evidence as collector


class FakePanelAPI:
    def read_config(self):
        return {"tokenSource": "server-deployment"}

    def _assert_token_consumers(self, state, consumers):
        assert state["tokenSource"] == "server-deployment"
        assert consumers in (("config-profiles",), ("route-inspector",))

    def validate_panel_token(self, state, *, consumers):
        if consumers == ("config-profiles",):
            return {"configProfiles": [{
                "name": "local-node",
                "uuid": "11111111-2222-4333-8444-555555555555",
            }]}
        if consumers == ("route-inspector",):
            return {"nodes": [{
                "uuid": "22222222-3333-4444-8555-666666666666",
                "name": "local-node",
                "isConnected": True,
                "isDisabled": False,
                "configProfile": {
                    "activeConfigProfileUuid": "11111111-2222-4333-8444-555555555555"
                },
            }]}
        raise AssertionError("unexpected consumer")

class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        if "protection_manager.py" in joined:
            stdout = json.dumps({
                "ru_zone": {"status": "PASS", "sha256": "a" * 64,
                            "raw_record_count": 11482, "unique_network_count": 11482},
                "client_whitelist": {
                    "generation_source": {"source": "local"},
                    "manifest": "PASS",
                    "dlc_checkout": "NOT_PREPARED",
                    "generated_artifact": {"status": "NOT_READY", "message": "missing"},
                    "api_credentials": "NOT_CONFIGURED",
                    "source_provider": {"provider_id": "v2fly", "repository": "https://github.com/v2fly/domain-list-community.git",
                                        "ref": "manifest-pinned", "commit": "b" * 40},
                    "domain_sources": {"dlc_tags": 36, "extra_domains": 99, "extra_cidrs": 18},
                },
                "server_xray_guard": {"source": "PASS", "panel_api_token": "NOT_CONFIGURED"},
                "nftables_guard": {"status": "PASS", "table_exists": False, "table_owned": False,
                                   "rules_file_exists": False, "hook_file_exists": False,
                                   "ipv6_policy": "not managed"},
                "extended_plus_journal": {"status": "NOT_RECORDED"},
            })
        elif "extended_plus_journal.py" in joined:
            stdout = json.dumps({
                "schema_version": 1,
                "runs": [{
                    "run_id": "safe-journal-id",
                    "profile": "local-node",
                    "status": "RECOVERY_REQUIRED",
                    "recovery_reason": "RAW-JOURNAL-RECOVERY-SECRET",
                    "components": {
                        "Client Whitelist": {
                            "status": "APPLIED",
                            "backup_path": "/secret/backup/path",
                            "error": "RAW-JOURNAL-ERROR-SECRET",
                        }
                    },
                }],
            })
        elif "validate_panel_token" in joined:
            stdout = json.dumps({
                "status": "AVAILABLE",
                "nodes": [{
                    "uuid": "22222222-3333-4444-8555-666666666666",
                    "name": "local-node",
                    "isConnected": True,
                    "isDisabled": False,
                    "activeConfigProfileUuid": "11111111-2222-4333-8444-555555555555",
                }],
            })
        elif "list_config_profiles" in joined:
            stdout = json.dumps([{"name": "local-node", "uuid": "11111111-2222-4333-8444-555555555555"}])
        elif "docker network ls" in joined:
            stdout = "network-id|bridge|bridge|local"
        elif "docker inspect" in joined and "image inspect" not in joined:
            stdout = "/remnawave|running|healthy|0|sha256:" + "c" * 64 + "|remnawave/backend:tag|{}"
        elif "docker image inspect" in joined:
            stdout = "sha256:" + "c" * 64 + "|[\"remnawave/backend@sha256:" + "d" * 64 + "\"]"
        elif "profile-acceptance.sh" in joined:
            stdout = json.dumps({"overall": "NOT_READY", "profile": "remnawave-extended-plus"})
        elif "curl" in joined:
            stdout = "200|203.0.113.8|0.012"
        elif "git" in argv and "rev-parse" in argv:
            stdout = "1" * 40
        elif "git" in argv and "branch" in argv:
            stdout = "feature/mtproxyl-haproxy-nginx-inspector"
        else:
            stdout = "fixture observation"
        return subprocess.CompletedProcess(argv, 0, stdout, "")


class ExtendedPlusEvidenceTests(unittest.TestCase):
    def test_redacts_bearer_and_jwt_values(self):
        value = "Authorization: Bearer abc.def.ghi token=plain-secret"
        redacted = collector.redact_text(value)
        self.assertNotIn("abc.def.ghi", redacted)
        self.assertNotIn("plain-secret", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_domain_parser_never_executes_shell_content(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "domains.env"
            marker = Path(temp) / "SHOULD_NOT_EXIST"
            path.write_text(
                "PANEL_DOMAIN=panel.example.com\n"
                "SUBSCRIPTION_DOMAIN='sub.example.com'\n"
                "SELFSTEAL_DOMAIN=$(touch " + str(marker) + ")\n"
                "TOKEN=do-not-read\n",
                encoding="utf-8",
            )
            result = collector.parse_domains_env(path)
            self.assertEqual(result, {
                "PANEL_DOMAIN": "panel.example.com",
                "SUBSCRIPTION_DOMAIN": "sub.example.com",
            })
            self.assertFalse(marker.exists())

    def test_domains_env_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "outside.env"
            link = root / "domains.env"
            target.write_text("PANEL_DOMAIN=outside.example.com\\n", encoding="utf-8")
            link.symlink_to(target)
            self.assertEqual(collector.parse_domains_env(link), {})
            self.assertEqual(collector._file_metadata(link)["status"], "BLOCKED")

    def test_protection_projection_excludes_credentials_and_raw_payloads(self):
        raw = {
            "ru_zone": {"status": "PASS", "sha256": "a" * 64},
            "client_whitelist": {
                "generation_source": {"source": "local"},
                "manifest": "PASS",
                "dlc_checkout": "PASS",
                "generated_artifact": {"status": "PASS", "message": "ready"},
                "api_credentials": {"status": "PRESENT", "token": "SECRET-WHITELIST-TOKEN"},
                "source_provider": {"provider_id": "v2fly", "commit": "b" * 40},
                "domain_sources": {"dlc_tags": 36, "extra_domains": 99, "extra_cidrs": 18},
                "raw_secrets": "MUST_NOT_BE_INCLUDED",
            },
            "server_xray_guard": {"source": "PASS", "panel_api_token": "SECRET-PANEL-TOKEN"},
            "nftables_guard": {"status": "PASS", "table_exists": True, "table_owned": True},
            "extended_plus_journal": {"status": "APPLIED", "latest_run": {"run_id": "safe-id"}},
        }
        summary = collector.summarize_protection(raw)
        serialized = json.dumps(summary)
        self.assertNotIn("SECRET-WHITELIST-TOKEN", serialized)
        self.assertNotIn("SECRET-PANEL-TOKEN", serialized)
        self.assertNotIn("MUST_NOT_BE_INCLUDED", serialized)
        self.assertEqual(summary["client_whitelist"]["api_credentials"], "PRESENT")
        self.assertEqual(summary["server_xray_guard"]["api_credentials"], "PRESENT")

    def test_panel_identity_uses_read_config_and_get_only_consumers(self):
        result = collector.collect_panel_identity(Path("/tmp/fixture"), api_module=FakePanelAPI())
        self.assertEqual(result["config_profiles"]["status"], "AVAILABLE")
        self.assertEqual(result["config_profiles"]["items"][0]["uuid"],
                         "11111111-2222-4333-8444-555555555555")
        self.assertTrue(result["nodes"]["items"][0]["isConnected"])

    def test_panel_identity_never_migrates_or_deletes_legacy_state(self):
        class ReadOnlyAPI:
            def read_config(self):
                return {"tokenSource": "manual"}
        result = collector.collect_panel_identity(Path("/tmp/fixture"), api_module=ReadOnlyAPI())
        self.assertEqual(result["config_profiles"]["status"], "TOKEN_STATE_UNAVAILABLE")
        self.assertEqual(result["nodes"]["status"], "TOKEN_STATE_UNAVAILABLE")

    def test_credential_projection_never_echoes_raw_string_tokens(self):
        raw = {
            "ru_zone": {"status": "PASS"},
            "client_whitelist": {
                "api_credentials": "RAW-WHITELIST-TOKEN",
            },
            "server_xray_guard": {
                "panel_api_token": "RAW-PANEL-TOKEN",
            },
            "nftables_guard": {},
            "extended_plus_journal": {},
        }
        summary = collector.summarize_protection(raw)
        serialized = json.dumps(summary)
        self.assertNotIn("RAW-WHITELIST-TOKEN", serialized)
        self.assertNotIn("RAW-PANEL-TOKEN", serialized)
        self.assertEqual(summary["client_whitelist"]["api_credentials"], "PRESENT")
        self.assertEqual(summary["server_xray_guard"]["api_credentials"], "PRESENT")

    def test_journal_projection_drops_recovery_free_text_and_backup_paths(self):
        raw = {
            "runs": [{
                "run_id": "safe-id",
                "profile": "local-node",
                "status": "RECOVERY_REQUIRED",
                "recovery_note": "SECRET-OR-OPERATOR-INPUT",
                "components": {
                    "Client Whitelist": {
                        "status": "APPLIED",
                        "backup_path": "/secret/path",
                        "error": "potentially sensitive failure text",
                    }
                },
            }]
        }
        summary = collector.summarize_journal(raw)
        serialized = json.dumps(summary)
        self.assertIn("RECOVERY_REQUIRED", serialized)
        self.assertIn("APPLIED", serialized)
        self.assertNotIn("SECRET-OR-OPERATOR-INPUT", serialized)
        self.assertNotIn("/secret/path", serialized)
        self.assertNotIn("potentially sensitive", serialized)

    def test_collect_snapshot_records_observations_without_claiming_runtime_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "config").mkdir()
            (root / "config" / "domains.env").write_text(
                "PANEL_DOMAIN=panel.example.com\nSUBSCRIPTION_DOMAIN=sub.example.com\n",
                encoding="utf-8",
            )
            runner = FakeRunner()
            evidence = collector.collect_snapshot(
                root, "baseline", runner=runner,
                environ={"SSH_CONNECTION": "198.51.100.10 54321 192.0.2.10 22"},
                panel_api=FakePanelAPI(),
            )
            self.assertEqual(evidence["mode"], "READ_ONLY_CAPTURE")
            self.assertEqual(evidence["ssh_session"]["local_port"], "22")
            self.assertEqual(evidence["configured_domains"]["PANEL_DOMAIN"], "panel.example.com")
            self.assertIn("remnawave", evidence["checks"]["container_inspect"])
            self.assertIn("remnawave", evidence["checks"]["container_image_repo_digests"])
            self.assertIn("network_routes_ipv6", evidence["checks"])
            self.assertIn("network_rules_ipv6", evidence["checks"])
            self.assertIn("network-id", evidence["checks"]["docker_network_details"])
            self.assertIn("disk_usage", evidence["checks"])
            self.assertIn("network_routes_ipv4", evidence["checks"])
            self.assertIn("network_routes_ipv6", evidence["checks"])
            self.assertIn("network_rules_ipv4", evidence["checks"])
            self.assertIn("network_rules_ipv6", evidence["checks"])
            self.assertIn("docker_networks", evidence["checks"])
            self.assertIn("network-id", evidence["checks"]["docker_network_details"])
            self.assertEqual(evidence["protection_summary"]["client_whitelist"]["generation_source"], "local")
            self.assertEqual(evidence["protection_summary"]["ru_zone"]["status"], "PASS")
            serialized = json.dumps(evidence)
            self.assertNotIn("RAW-JOURNAL-RECOVERY-SECRET", serialized)
            self.assertNotIn("RAW-JOURNAL-ERROR-SECRET", serialized)
            self.assertNotIn("/secret/backup/path", serialized)
            self.assertEqual(evidence["journal_summary"]["status"], "RECOVERY_REQUIRED")
            self.assertNotIn("stdout", evidence["checks"]["extended_plus_journal"])
            self.assertNotIn("stdout", evidence["checks"]["protection_status"])
            node_api = evidence["node_api_status"]
            self.assertEqual(node_api["status"], "AVAILABLE")
            self.assertTrue(node_api["items"][0]["isConnected"])
            self.assertFalse(node_api["items"][0]["isDisabled"])
            self.assertTrue(all(
                value["status"] == "NOT_RUN"
                for value in evidence["runtime_assertions"].values()
            ))
            inspect_calls = [call for call in runner.calls if "docker" in call and "inspect" in call]
            self.assertTrue(inspect_calls)
            self.assertFalse(any(".Config.Env" in " ".join(call) for call in inspect_calls))
            self.assertFalse(any("config/domains.env" in " ".join(call) for call in runner.calls))

    def test_write_bundle_permissions_checksums_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            output = base / "evidence"
            evidence = {
                "schema_version": "1.0",
                "collector": "test fixture",
                "mode": "READ_ONLY_CAPTURE",
                "phase": "baseline",
                "captured_at_utc": "2026-12-24T00:00:00+00:00",
                "project": {},
                "checks": {},
                "runtime_assertions": {"client_traffic": {"status": "NOT_RUN"}},
                "privacy": {
                    "secret_values_serialized": False,
                    "docker_environment_serialized": False,
                    "compose_env_contents_serialized": False,
                    "private_key_contents_serialized": False,
                    "token_values_serialized": False,
                },
            }
            collector.write_bundle(evidence, output)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o700)
            for name in ("evidence.json", "README.txt", "SHA256SUMS"):
                self.assertEqual(stat.S_IMODE((output / name).stat().st_mode), 0o600)
            sums = (output / "SHA256SUMS").read_text(encoding="utf-8")
            expected = hashlib.sha256((output / "evidence.json").read_bytes()).hexdigest()
            self.assertIn(expected + "  evidence.json", sums)
            with self.assertRaises(FileExistsError):
                collector.write_bundle(evidence, output)


    def test_evidence_parser_rejects_invalid_status_and_privacy_claim(self):
        valid = {
            "schema_version": "1.0",
            "collector": "test",
            "mode": "READ_ONLY_CAPTURE",
            "phase": "baseline",
            "captured_at_utc": "2026-12-24T00:00:00+00:00",
            "project": {},
            "checks": {},
            "runtime_assertions": {"client_traffic": {"status": "NOT_RUN"}},
            "privacy": {
                "secret_values_serialized": False,
                "docker_environment_serialized": False,
                "compose_env_contents_serialized": False,
                "private_key_contents_serialized": False,
                "token_values_serialized": False,
            },
        }
        self.assertEqual(collector.validate_evidence_document(valid), [])
        bad = json.loads(json.dumps(valid))
        bad["runtime_assertions"]["client_traffic"]["status"] = "PASS_BY_ASSUMPTION"
        bad["privacy"]["token_values_serialized"] = True
        errors = collector.validate_evidence_document(bad)
        self.assertTrue(any("invalid acceptance status" in item for item in errors))
        self.assertTrue(any("token_values_serialized" in item for item in errors))

    def test_evidence_file_parser_loads_valid_json_and_rejects_invalid_json(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.json"
            payload = {
                "schema_version": "1.0",
                "collector": "test",
                "mode": "READ_ONLY_CAPTURE",
                "phase": "baseline",
                "captured_at_utc": "2026-12-24T00:00:00+00:00",
                "project": {},
                "checks": {},
                "runtime_assertions": {"client_traffic": {"status": "NOT_RUN"}},
                "privacy": {
                    "secret_values_serialized": False,
                    "docker_environment_serialized": False,
                    "compose_env_contents_serialized": False,
                    "private_key_contents_serialized": False,
                    "token_values_serialized": False,
                },
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(collector.load_evidence_file(path)["mode"], "READ_ONLY_CAPTURE")
            path.write_text('{"schema_version":1}', encoding="utf-8")
            with self.assertRaises(collector.EvidenceValidationError):
                collector.load_evidence_file(path)

    def test_phase_vocabulary_is_explicit(self):
        self.assertIn("baseline", collector.PHASES)
        self.assertIn("post-client-apply", collector.PHASES)
        self.assertIn("post-nftables-apply", collector.PHASES)
        self.assertIn("post-reboot", collector.PHASES)
        self.assertEqual(set(collector.ACCEPTANCE_STATUSES), {
            "PASS", "FAIL", "BLOCKED", "NOT_READY", "SKIPPED", "NOT_RUN"
        })


if __name__ == "__main__":
    unittest.main()
