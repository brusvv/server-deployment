#!/usr/bin/env python3
"""Offline tests for the read-only Extended+ runtime evidence collector."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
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
        elif "profile_acceptance.py" in joined:
            stdout = json.dumps({"overall": "NOT_READY", "profile": "remnawave-extended-plus"})
        elif "curl" in joined:
            stdout = "200|320|0.012"
        elif "git" in argv and "rev-parse" in argv:
            stdout = "1" * 40
        elif "git" in argv and "branch" in argv:
            stdout = "feature/mtproxyl-haproxy-nginx-inspector"
        else:
            stdout = "fixture observation"
        return subprocess.CompletedProcess(argv, 0, stdout, "")


class JournalExecutingRunner(FakeRunner):
    """Use the real journal CLI while retaining fixtures for unrelated commands."""

    def __call__(self, argv, **kwargs):
        joined = " ".join(str(item) for item in argv)
        if "extended_plus_journal.py" in joined:
            self.calls.append(list(argv))
            return subprocess.run(
                argv,
                capture_output=kwargs.get("capture_output", True),
                text=kwargs.get("text", True),
                timeout=kwargs.get("timeout", 30),
                check=kwargs.get("check", False),
                env=kwargs.get("env"),
            )
        return super().__call__(argv, **kwargs)


def make_journal_test_project(root: Path) -> Path:
    (root / "config").mkdir(parents=True)
    (root / "config" / "domains.env").write_text(
        "PANEL_DOMAIN=panel.example.com\nSUBSCRIPTION_DOMAIN=sub.example.com\n",
        encoding="utf-8",
    )
    journal_script = (
        Path(collector.__file__).resolve().parents[1]
        / "lib" / "routing" / "extended_plus_journal.py"
    )
    destination = root / "lib" / "routing" / "extended_plus_journal.py"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(journal_script.read_bytes())
    redaction_helper = journal_script.resolve().parents[1] / "journal_redaction.py"
    (root / "lib" / "journal_redaction.py").write_bytes(redaction_helper.read_bytes())
    return root



class FixedProbeRunner:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), dict(kwargs)))
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


class ExtendedPlusEvidenceTests(unittest.TestCase):

    def test_subscription_route_classifier_requires_supported_short_uuid_shape(self):
        short_uuid = "A" * 16
        self.assertEqual(collector.subscription_route_category("/" + short_uuid), "short_uuid")
        self.assertEqual(
            collector.subscription_route_category("/" + short_uuid + "/mihomo"),
            "short_uuid_client_type",
        )
        self.assertEqual(
            collector.subscription_route_category("/sub/" + short_uuid),
            "prefixed_short_uuid",
        )
        self.assertEqual(
            collector.subscription_route_category("/sub/" + short_uuid + "/mihomo"),
            "prefixed_short_uuid_client_type",
        )
        for invalid in (
            None, "", "/", "/health", "/metrics", "//" + short_uuid,
            "/" + short_uuid + "?token=x", "/" + short_uuid + "#fragment",
            "https://sync.example.com/" + short_uuid, "/" + "A" * 15,
            "/" + short_uuid + "/", "/" + short_uuid + "/bad/type",
        ):
            self.assertIsNone(collector.subscription_route_category(invalid))

    def test_subscription_probe_uses_stdin_and_returns_aggregate_evidence_only(self):
        short_uuid = "SENSITIVE-CANARY-ID"
        route = "/" + short_uuid
        runner = FixedProbeRunner(stdout="200|320|0.205")
        result = collector.probe_subscription_route("sync.example.com", route, runner)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["elapsed_seconds"], 0.205)
        self.assertEqual(result["route_category"], "short_uuid")
        argv, kwargs = runner.calls[0]
        self.assertEqual(argv, ["curl", "--config", "-"])
        self.assertIn("https://sync.example.com" + route, kwargs["input"])
        serialized = json.dumps(result)
        self.assertNotIn(short_uuid, serialized)
        self.assertNotIn(route, serialized)
        self.assertNotIn("https://sync.example.com", serialized)
        self.assertNotIn("203.0.113.", serialized)
        self.assertNotIn("body_bytes", serialized)
        self.assertNotIn("curl_exit_code", serialized)

    def test_subscription_probe_does_not_run_without_canary_or_with_invalid_route(self):
        runner = FixedProbeRunner(stdout="200|320|0.1")
        missing = collector.probe_subscription_route("sync.example.com", None, runner)
        invalid = collector.probe_subscription_route("sync.example.com", "/health", runner)
        self.assertEqual(missing["status"], "NOT_RUN")
        self.assertEqual(invalid["status"], "BLOCKED")
        self.assertEqual(runner.calls, [])

    def test_subscription_probe_rejects_wrong_status_and_empty_body(self):
        route = "/" + "A" * 16
        for response, expected_status in (
            ("404|0|0.010", 404),
            ("503|42|0.010", 503),
            ("200|0|0.010", 200),
        ):
            with self.subTest(response=response):
                result = collector.probe_subscription_route(
                    "sync.example.com", route, FixedProbeRunner(stdout=response)
                )
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["http_status"], expected_status)

    def test_subscription_probe_redacts_transport_and_tls_failures(self):
        short_uuid = "SENSITIVE-CANARY-ID"
        route = "/" + short_uuid
        cases = (
            (7, "Failed to connect https://sync.example.com" + route, "TRANSPORT"),
            (60, "SSL certificate failure https://sync.example.com" + route, "TLS"),
            (52, "Empty reply from server for https://sync.example.com" + route, "TRANSPORT"),
        )
        for code, stderr, category in cases:
            with self.subTest(code=code):
                result = collector.probe_subscription_route(
                    "sync.example.com", route,
                    FixedProbeRunner(returncode=code, stderr=stderr),
                )
                self.assertEqual(result["status"], "UNAVAILABLE")
                self.assertEqual(result["failure_category"], category)
                serialized = json.dumps(result)
                self.assertNotIn(short_uuid, serialized)
                self.assertNotIn(route, serialized)
                self.assertNotIn("sync.example.com", serialized)
                self.assertNotIn(stderr, serialized)

    def test_subscription_route_file_requires_private_regular_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            route = "/" + "A" * 16
            route_file = root / "canary.route"
            route_file.write_text(route + "\n", encoding="ascii")
            os.chmod(route_file, 0o600)
            self.assertEqual(collector.read_subscription_route_file(route_file), route)
            os.chmod(route_file, 0o644)
            with self.assertRaises(ValueError):
                collector.read_subscription_route_file(route_file)
            outside = root / "outside.route"
            outside.write_text(route + "\n", encoding="ascii")
            os.chmod(outside, 0o600)
            link = root / "link.route"
            link.symlink_to(outside)
            with self.assertRaises(ValueError):
                collector.read_subscription_route_file(link)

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
            canary_route = "/" + "A" * 16
            evidence = collector.collect_snapshot(
                root, "baseline", runner=runner,
                environ={"SSH_CONNECTION": "198.51.100.10 54321 192.0.2.10 22"},
                panel_api=FakePanelAPI(),
                subscription_route=canary_route,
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
            self.assertEqual(evidence["https_probes"]["SUBSCRIPTION_DOMAIN"]["status"], "PASS")
            self.assertEqual(evidence["https_probes"]["SUBSCRIPTION_DOMAIN"]["route_category"], "short_uuid")
            self.assertNotIn(canary_route, json.dumps(evidence))
            self.assertNotIn("A" * 16, json.dumps(evidence))
            self.assertNotIn("https://sub.example.com" + canary_route, json.dumps(evidence))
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
            profile_calls = [
                call for call in runner.calls
                if any("profile_acceptance.py" in str(arg) for arg in call)
            ]
            self.assertEqual(len(profile_calls), 1)
            self.assertEqual(profile_calls[0][0], sys.executable)
            self.assertFalse(any("profile-acceptance.sh" in " ".join(call) for call in runner.calls))

    def test_collect_snapshot_missing_journal_does_not_create_storage_or_lock(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_journal_test_project(Path(temp))
            journal_path = root / "var" / "lib" / "state" / "routing" / "journal.json"
            runner = JournalExecutingRunner()
            evidence = collector.collect_snapshot(
                root, "baseline", runner=runner,
                environ={"SSH_CONNECTION": ""},
                panel_api=FakePanelAPI(),
                journal_path=journal_path,
            )
            self.assertEqual(evidence["journal_summary"]["status"], "EMPTY")
            self.assertEqual(evidence["checks"]["extended_plus_journal"]["exit_code"], 0)
            self.assertEqual(evidence["https_probes"]["SUBSCRIPTION_DOMAIN"]["status"], "NOT_RUN")
            self.assertFalse(journal_path.parent.exists())
            self.assertFalse(journal_path.exists())
            self.assertFalse(Path(str(journal_path) + ".lock").exists())
            self.assertFalse((root / "lib" / "__pycache__").exists())
            journal_calls = [
                call for call in runner.calls
                if any("extended_plus_journal.py" in str(arg) for arg in call)
            ]
            self.assertEqual(len(journal_calls), 1)
            self.assertEqual(journal_calls[0][-1], "status")
            self.assertFalse(any(
                any(token in call for token in (
                    "begin", "component-start", "component-success",
                    "component-fail", "finish", "resolve-recovery",
                    "prepare-dlc-action", "client-update",
                ))
                for call in runner.calls
            ))

    def test_collect_snapshot_existing_journal_is_read_without_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_journal_test_project(Path(temp))
            journal_parent = root / "state" / "routing"
            journal_parent.mkdir(parents=True, mode=0o700)
            journal_path = journal_parent / "journal.json"
            payload = json.dumps({"schema_version": 1, "runs": []}) + "\n"
            journal_path.write_text(payload, encoding="utf-8")
            os.chmod(journal_path, 0o600)
            before_file = journal_path.stat()
            before_parent = journal_parent.stat()
            runner = JournalExecutingRunner()
            evidence = collector.collect_snapshot(
                root, "baseline", runner=runner,
                environ={"SSH_CONNECTION": ""},
                panel_api=FakePanelAPI(),
                journal_path=journal_path,
            )
            after_file = journal_path.stat()
            after_parent = journal_parent.stat()
            self.assertEqual(evidence["journal_summary"]["status"], "EMPTY")
            self.assertEqual(journal_path.read_text(encoding="utf-8"), payload)
            self.assertEqual(
                (after_file.st_dev, after_file.st_ino, after_file.st_size,
                 after_file.st_mtime_ns, after_file.st_ctime_ns),
                (before_file.st_dev, before_file.st_ino, before_file.st_size,
                 before_file.st_mtime_ns, before_file.st_ctime_ns),
            )
            self.assertEqual(after_parent.st_mtime_ns, before_parent.st_mtime_ns)
            self.assertFalse(Path(str(journal_path) + ".lock").exists())
            self.assertFalse((root / "lib" / "__pycache__").exists())

    def test_collect_snapshot_journal_read_error_is_recorded_without_raw_error_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = make_journal_test_project(Path(temp))
            journal_parent = root / "state" / "routing"
            journal_parent.mkdir(parents=True, mode=0o700)
            journal_path = journal_parent / "journal.json"
            journal_path.write_text(
                json.dumps({"schema_version": 1, "runs": []}), encoding="utf-8"
            )
            os.chmod(journal_path, 0o644)
            runner = JournalExecutingRunner()
            evidence = collector.collect_snapshot(
                root, "baseline", runner=runner,
                environ={"SSH_CONNECTION": ""},
                panel_api=FakePanelAPI(),
                journal_path=journal_path,
            )
            observation = evidence["checks"]["extended_plus_journal"]
            self.assertEqual(observation["capture_status"], "UNAVAILABLE")
            self.assertEqual(observation["exit_code"], 1)
            self.assertEqual(evidence["journal_summary"]["status"], "ERROR")
            self.assertNotIn("stderr", observation)
            self.assertFalse(Path(str(journal_path) + ".lock").exists())

    def test_panel_identity_import_does_not_create_project_bytecode_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            library = root / "lib"
            library.mkdir()
            (library / "remnawave_api.py").write_text(
                "def read_config():\n    return {}\n", encoding="utf-8"
            )
            previous = collector.sys.dont_write_bytecode
            cached = sys.modules.pop("remnawave_api", None)
            collector.sys.dont_write_bytecode = False
            try:
                result = collector.collect_panel_identity(root)
                self.assertEqual(
                    result["config_profiles"]["status"], "TOKEN_STATE_UNAVAILABLE"
                )
                self.assertFalse((library / "__pycache__").exists())
            finally:
                collector.sys.dont_write_bytecode = previous
                sys.modules.pop("remnawave_api", None)
                if cached is not None:
                    sys.modules["remnawave_api"] = cached
                library_entry = str(library)
                if library_entry in sys.path:
                    sys.path.remove(library_entry)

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
                    "subscription_route_serialized": False,
                    "subscription_uuid_serialized": False,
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
                    "subscription_route_serialized": False,
                    "subscription_uuid_serialized": False,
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
                    "subscription_route_serialized": False,
                    "subscription_uuid_serialized": False,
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
