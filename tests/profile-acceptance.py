#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("profile_acceptance", ROOT / "checks/profile_acceptance.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(MODULE)


def proxy_fixture(root: Path) -> tuple[Path, Path, Path]:
    config_dir = root / "config"
    lib_dir = root / "lib"
    proxy_dir = root / "opt" / "mtproxyl"
    haproxy_dir = root / "opt" / "haproxy"
    config_dir.mkdir(parents=True)
    lib_dir.mkdir(parents=True)
    proxy_dir.mkdir(parents=True)
    haproxy_dir.mkdir(parents=True)

    cli = proxy_dir / "mtproxyl.sh"
    cli.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    cli.chmod(0o700)
    settings = proxy_dir / "settings.conf"
    settings.write_text("PROXY_PORT='24443'\n", encoding="utf-8")
    config = proxy_dir / "haproxy-custom.cfg"
    config.write_text("# fixture\n", encoding="utf-8")
    binary = haproxy_dir / "haproxy"
    binary.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    binary.chmod(0o700)
    manager = lib_dir / "haproxy_bootstrap_manager.py"
    manager.write_text("# fixture manager\n", encoding="utf-8")
    services = config_dir / "services.env"
    services.write_text(
        f'MTProxyL_DIR="{proxy_dir}"\n'
        f'MTPROXYL_SETTINGS="{settings}"\n'
        f'HAPROXY_CONFIG="{config}"\n'
        f'HAPROXY_BIN="{binary}"\n'
        'HAPROXY_SERVICE="haproxy-fixture.service"\n'
        'XRAY_LOOPBACK_HOST="127.0.0.1"\n'
        'XRAY_LOOPBACK_PORT="1443"\n'
        'XRAY_LISTENER_PROCESS_HINT="rw-core"\n'
        'XRAY_SEND_PROXY="1"\n'
        'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"\n',
        encoding="utf-8",
    )
    return services, config, proxy_dir



def absent_proxy_runner(args):
    if args[0] == "systemctl":
        return SimpleNamespace(
            returncode=0,
            stdout="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n",
            stderr="",
        )
    if args[0] == "pgrep":
        return SimpleNamespace(returncode=1, stdout="", stderr="")
    if args[0] == "ss":
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    raise AssertionError(f"unexpected absence probe: {args!r}")


class ProfileAcceptanceTests(unittest.TestCase):
    def test_standard_profile_does_not_require_adapter_or_protection(self):
        with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
             patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}}):
            report = MODULE.evaluate("remnawave-standard", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertNotIn("network_adapter", report["checks"])
        self.assertNotIn("routing_protection", report["checks"])

    def test_extended_skips_uninstalled_optional_proxy_stack(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-no-proxy-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n', encoding="utf-8"
            )
            with patch.object(MODULE, "ROOT", root), \
                 patch.object(MODULE, "run", side_effect=absent_proxy_runner), \
                 patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
                 patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}}):
                report = MODULE.evaluate("remnawave-extended", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertEqual(report["checks"]["network_adapter"]["status"], "SKIPPED")



    def test_absent_proxy_with_active_systemd_unit_is_not_skipped(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-active-unit-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n'
                'XRAY_SEND_PROXY="0"\n'
                'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="0"\n',
                encoding="utf-8",
            )
            def active_unit_runner(args):
                if args[0] == "systemctl":
                    return SimpleNamespace(
                        returncode=0,
                        stdout="LoadState=loaded\nActiveState=active\nUnitFileState=disabled\n",
                        stderr="",
                    )
                raise AssertionError(f"unit check should stop before {args!r}")
            check = MODULE.check_network_adapter(root, active_unit_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("systemd unit is active", check["detail"])

    def test_absent_proxy_with_installed_disabled_unit_is_not_skipped(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-installed-unit-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n', encoding="utf-8"
            )
            def installed_unit_runner(args):
                if args[0] == "systemctl":
                    return SimpleNamespace(
                        returncode=0,
                        stdout="LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n",
                        stderr="",
                    )
                raise AssertionError(f"unit check should stop before {args!r}")
            check = MODULE.check_network_adapter(root, installed_unit_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("unit still exists", check["detail"])

    def test_absent_proxy_with_running_haproxy_process_is_not_skipped(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-active-process-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n', encoding="utf-8"
            )
            def process_runner(args):
                if args[0] == "systemctl":
                    return SimpleNamespace(returncode=0, stdout="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n", stderr="")
                if args[:2] == ["pgrep", "-x"] and args[2] == "haproxy":
                    return SimpleNamespace(returncode=0, stdout="1234\n", stderr="")
                raise AssertionError(f"unexpected command after active process: {args!r}")
            check = MODULE.check_network_adapter(root, process_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("proxy process haproxy is present", check["detail"])

    def test_absent_proxy_with_open_listener_is_not_skipped(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-active-listener-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n', encoding="utf-8"
            )
            def listener_runner(args):
                if args[0] == "systemctl":
                    return SimpleNamespace(returncode=0, stdout="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n", stderr="")
                if args[0] == "pgrep":
                    return SimpleNamespace(returncode=1, stdout="", stderr="")
                if args[0] == "ss" and ":24443" in args[-1]:
                    return SimpleNamespace(returncode=0, stdout="LISTEN 0 128 0.0.0.0:24443 0.0.0.0:*\n", stderr="")
                raise AssertionError(f"unexpected command: {args!r}")
            check = MODULE.check_network_adapter(root, listener_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("listener is present on port 24443", check["detail"])

    def test_absent_proxy_probe_errors_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-unknown-absence-") as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config" / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n', encoding="utf-8"
            )
            def unavailable_runner(args):
                return SimpleNamespace(returncode=127, stdout="", stderr="command unavailable")
            check = MODULE.check_network_adapter(root, unavailable_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("systemd unit state could not be verified", check["detail"])

    def test_absent_proxy_with_orphaned_proxy_flags_is_not_skipped(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-orphan-proxy-flags-") as directory:
            root = Path(directory)
            config_dir = root / "config"
            config_dir.mkdir()
            (config_dir / "services.env").write_text(
                'MTProxyL_DIR="/missing/mtproxyl"\n'
                'XRAY_SEND_PROXY="1"\n'
                'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"\n',
                encoding="utf-8",
            )
            check = MODULE.check_network_adapter(root)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("guard flags", check["detail"])


    def test_partial_proxy_stack_is_not_ready(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-partial-proxy-") as directory:
            root = Path(directory)
            services, _config, proxy_dir = proxy_fixture(root)
            (proxy_dir / "mtproxyl.sh").unlink()
            check = MODULE.check_network_adapter(root)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("partial", check["detail"])

    def test_installed_proxy_stack_requires_active_sni_and_xray_listener(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-active-proxy-") as directory:
            root = Path(directory)
            proxy_fixture(root)

            active_status = {
                "state": "ACTIVE",
                "managed_block": True,
                "marker_valid": True,
                "service_active": True,
                "unit_identity_verified": True,
                "listener_unit_verified": True,
                "xray_send_proxy": "1",
                "xray_accept_proxy_protocol_confirmed": "1",
            }

            def inactive_runner(args):
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({**active_status, "state": "OFF"}),
                    stderr="",
                )

            inactive = MODULE.check_network_adapter(root, inactive_runner)
            self.assertEqual(inactive["status"], "NOT_READY")
            self.assertIn("OFF", inactive["detail"])

            def missing_listener_runner(args):
                if "status" in args:
                    return SimpleNamespace(returncode=0, stdout=json.dumps(active_status), stderr="")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            missing = MODULE.check_network_adapter(root, missing_listener_runner)
            self.assertEqual(missing["status"], "NOT_READY")
            self.assertIn("live Xray listener", missing["detail"])

            def wrong_process_runner(args):
                if "status" in args:
                    return SimpleNamespace(returncode=0, stdout=json.dumps(active_status), stderr="")
                return SimpleNamespace(
                    returncode=0,
                    stdout='LISTEN 0 4096 127.0.0.1:1443 users:(("rw-core-helper",pid=1234,fd=5))\n',
                    stderr="",
                )

            wrong_process = MODULE.check_network_adapter(root, wrong_process_runner)
            self.assertEqual(wrong_process["status"], "NOT_READY")
            self.assertIn("live Xray listener", wrong_process["detail"])

            def active_runner(args):
                if "status" in args:
                    return SimpleNamespace(returncode=0, stdout=json.dumps(active_status), stderr="")
                return SimpleNamespace(
                    returncode=0,
                    stdout='LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=1234,fd=5))\n',
                    stderr="",
                )

            passed = MODULE.check_network_adapter(root, active_runner)
        self.assertEqual(passed["status"], "PASS")
        self.assertIn("live Xray loopback listener verified", passed["detail"])

    def test_active_sni_with_public_bind_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="profile-acceptance-public-xray-") as directory:
            root = Path(directory)
            services, _config, _proxy = proxy_fixture(root)
            services.write_text(
                services.read_text(encoding="utf-8").replace(
                    'XRAY_LOOPBACK_HOST="127.0.0.1"', 'XRAY_LOOPBACK_HOST="0.0.0.0"'
                ),
                encoding="utf-8",
            )
            def active_runner(args):
                return SimpleNamespace(returncode=0, stdout=json.dumps({
                    "state": "ACTIVE",
                    "managed_block": True,
                    "marker_valid": True,
                    "service_active": True,
                    "unit_identity_verified": True,
                    "listener_unit_verified": True,
                    "xray_send_proxy": "1",
                    "xray_accept_proxy_protocol_confirmed": "1",
                }), stderr="")
            check = MODULE.check_network_adapter(root, active_runner)
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("expected loopback endpoint", check["detail"])

    def test_extended_plus_requires_all_protection_checks(self):
        required_protection = {
            "ru_zone": {"status": "PASS"},
            "client_manifest": {"status": "PASS"},
            "client_dlc_checkout": {"status": "PASS"},
            "client_artifact": {"status": "PASS"},
            "client_api_token": {"status": "PASS", "detail": "PRESENT"},
            "server_guard_source": {"status": "PASS"},
            "server_guard_api_token": {"status": "PASS", "detail": "PRESENT"},
            "nftables_guard": {"status": "PASS"},
            "extended_plus_journal": {"status": "PASS", "detail": "APPLIED"},
        }
        with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
             patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}, "SUBSCRIPTION_DOMAIN": {"status": "PASS"}, "SELFSTEAL_DOMAIN": {"status": "PASS"}}), \
             patch.object(MODULE, "check_network_adapter", return_value={"status": "SKIPPED", "detail": "not installed"}), \
             patch.object(MODULE, "check_protection", return_value=required_protection):
            report = MODULE.evaluate("remnawave-extended-plus", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertEqual(report["checks"]["routing_protection"], required_protection)
        self.assertEqual(report["checks"]["network_adapter"]["status"], "SKIPPED")

    def test_extended_plus_fails_when_any_protection_check_is_not_ready(self):
        required_protection = {
            "ru_zone": {"status": "PASS"},
            "client_manifest": {"status": "PASS"},
            "client_dlc_checkout": {"status": "PASS"},
            "client_artifact": {"status": "PASS"},
            "client_api_token": {"status": "PASS", "detail": "PRESENT"},
            "server_guard_source": {"status": "PASS"},
            "server_guard_api_token": {"status": "PASS", "detail": "PRESENT"},
            "nftables_guard": {"status": "PASS"},
            "extended_plus_journal": {"status": "PASS", "detail": "APPLIED"},
        }
        for failed_key in required_protection:
            with self.subTest(failed_key=failed_key):
                protection = dict(required_protection)
                protection[failed_key] = {"status": "NOT_READY", "detail": "fixture"}
                with patch.object(MODULE, "check_docker", return_value={"remnawave": {"status": "PASS"}}), \
                     patch.object(MODULE, "check_domains", return_value={"PANEL_DOMAIN": {"status": "PASS"}, "SUBSCRIPTION_DOMAIN": {"status": "PASS"}, "SELFSTEAL_DOMAIN": {"status": "PASS"}}), \
                     patch.object(MODULE, "check_network_adapter", return_value={"status": "SKIPPED", "detail": "not installed"}), \
                     patch.object(MODULE, "check_protection", return_value=protection):
                    report = MODULE.evaluate("remnawave-extended-plus", {})
                self.assertEqual(report["overall"], "NOT_READY")
                self.assertEqual(report["checks"]["routing_protection"][failed_key]["status"], "NOT_READY")


    def test_status_normalizer_handles_sentinel_and_object_contracts(self):
        for raw, expected in (
            ("NOT_CONFIGURED", ("NOT_CONFIGURED", False)),
            ({"status": "PRESENT"}, ("PRESENT", True)),
            ({"status": "BLOCKED"}, ("BLOCKED", False)),
            ({"status": "FAILED"}, ("FAILED", False)),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(MODULE._status_value(raw), expected[0])
                self.assertEqual(MODULE._is_status(raw, "PRESENT"), expected[1])

    def test_check_protection_accepts_real_status_report_shapes(self):
        # This fixture mirrors protection_manager.status_report(): scalar
        # sentinel fields coexist with object-valued artifact/token fields.
        payload = {
            "mode": "READ_ONLY_STATUS",
            "ru_zone": {"path": "/fixture/ru.zone", "status": "PASS", "records": 123},
            "client_whitelist": {
                "generation_source": {"status": "ACTIVE"},
                "manifest": "PASS",
                "dlc_checkout": "PASS",
                "generated_artifact": {
                    "status": "PASS",
                    "suffix_domains": 10,
                    "exact_domains": 2,
                    "ipv4_cidrs": 3,
                },
                "api_credentials": {
                    "status": "PRESENT",
                    "scopes": [
                        "subscription-template:list",
                        "subscription-template:get",
                        "subscription-template:update",
                    ],
                    "token_value": "not displayed",
                },
            },
            "server_xray_guard": {
                "source": "PASS",
                "panel_api_token": {
                    "status": "PRESENT",
                    "consumers": ["config-profiles"],
                    "scopes": ["config-profiles:list", "config-profiles:get", "config-profiles:update"],
                    "token_value": "not displayed",
                },
            },
            "nftables_guard": {
                "nft_binary": "/usr/sbin/nft",
                "status": "PASS",
                "table_exists": True,
                "table_owned": True,
                "rules_file_exists": True,
                "hook_file_exists": True,
                "ipv6_policy": "not managed",
            },
            "extended_plus_journal": {
                "status": "APPLIED",
                "path": "/fixture/extended-plus-journal.json",
                "unresolved_runs": [],
                "latest_run": {
                    "profile": "Production",
                    "components": {
                        "Client Whitelist": {"status": "APPLIED"},
                        "Xray Server Guard": {"status": "APPLIED"},
                        "nftables Guard": {"status": "APPLIED"},
                    },
                },
                "retained_runs": 1,
            },
        }
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            checks = MODULE.check_protection()
        self.assertEqual({key: value["status"] for key, value in checks.items()}, {
            "ru_zone": "PASS",
            "client_manifest": "PASS",
            "client_dlc_checkout": "PASS",
            "client_artifact": "PASS",
            "client_api_token": "PASS",
            "server_guard_source": "PASS",
            "server_guard_api_token": "PASS",
            "nftables_guard": "PASS",
            "extended_plus_journal": "PASS",
        })

    def test_check_protection_handles_string_sentinels_without_traceback(self):
        payload = {
            "ru_zone": {"status": "PASS"},
            "client_whitelist": {
                "manifest": "PASS",
                "dlc_checkout": "PASS",
                "generated_artifact": "NOT_BUILT",
                "api_credentials": "NOT_CONFIGURED",
            },
            "server_xray_guard": {
                "source": "PASS",
                "panel_api_token": "NOT_CONFIGURED",
            },
            "nftables_guard": {
                "status": "PASS",
                "table_owned": True,
                "table_exists": True,
            },
            "extended_plus_journal": {"status": "NOT_RECORDED"},
        }
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            checks = MODULE.check_protection()
        # Missing prerequisites must not be hidden by otherwise healthy flags.
        self.assertEqual(checks["client_artifact"]["status"], "NOT_READY")
        self.assertEqual(checks["client_api_token"]["status"], "NOT_READY")
        self.assertEqual(checks["server_guard_api_token"]["status"], "NOT_READY")
        self.assertEqual(checks["extended_plus_journal"]["status"], "NOT_READY")
        self.assertEqual(checks["client_artifact"]["detail"], "NOT_BUILT")
        self.assertEqual(checks["client_api_token"]["detail"], "NOT_CONFIGURED")
        self.assertEqual(checks["server_guard_api_token"]["detail"], "NOT_CONFIGURED")
        self.assertTrue(all(item["status"] == "PASS" for key, item in checks.items()
                            if key in {"ru_zone", "client_manifest", "client_dlc_checkout",
                                       "server_guard_source", "nftables_guard"}))

    def test_check_protection_handles_object_sentinels_blocked_and_failed(self):
        payload = {
            "ru_zone": {"status": "PASS"},
            "client_whitelist": {
                "manifest": "PASS",
                "dlc_checkout": "PASS",
                "generated_artifact": {"status": "FAILED"},
                "api_credentials": {"status": "BLOCKED"},
            },
            "server_xray_guard": {
                "source": "PASS",
                "panel_api_token": {"status": "FAILED"},
            },
            "nftables_guard": {"status": "PASS", "table_owned": True, "table_exists": True},
            "extended_plus_journal": {"status": "NOT_RECORDED"},
        }
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            checks = MODULE.check_protection()
        self.assertEqual(checks["client_artifact"]["detail"], "FAILED")
        self.assertEqual(checks["client_api_token"]["detail"], "BLOCKED")
        self.assertEqual(checks["server_guard_api_token"]["detail"], "FAILED")
        for key in ("client_artifact", "client_api_token", "server_guard_api_token"):
            self.assertEqual(checks[key]["status"], "NOT_READY")

    def test_check_protection_rejects_non_object_root(self):
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout=json.dumps(["not", "an", "object"]), stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            check = MODULE.check_protection()
        self.assertEqual(check["status"], "NOT_READY")
        self.assertIn("root is not an object", check["detail"])

    def test_check_protection_rejects_malformed_json(self):
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout="{not-json", stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            check = MODULE.check_protection()
        self.assertEqual(check["status"], "NOT_READY")
        self.assertEqual(check["detail"], "Routing & Protection returned invalid JSON")

    def test_check_protection_rejects_malformed_nested_sections(self):
        payload = {
            "ru_zone": {"status": "NOT_READY"},
            "client_whitelist": "NOT_CONFIGURED",
            "server_xray_guard": ["invalid"],
            "nftables_guard": None,
            "extended_plus_journal": "APPLIED",
        }
        runner = lambda _args: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload), stderr=""
        )
        with patch.object(MODULE, "ROOT", Path("/fixture")), \
             patch.object(MODULE, "run", side_effect=runner):
            checks = MODULE.check_protection()
        self.assertTrue(all(item["status"] == "NOT_READY" for item in checks.values()), checks)

    def test_entry_profile_checks_host_tools_only(self):
        with patch.object(MODULE.shutil, "which", return_value="/usr/bin/fake"):
            report = MODULE.evaluate("remnawave-cascade-entry", {})
        self.assertEqual(report["overall"], "PASS")
        self.assertNotIn("remnawave_containers", report["checks"])

    def test_unknown_profile_rejected(self):
        with self.assertRaises(ValueError):
            MODULE.evaluate("unknown", {})


if __name__ == "__main__":
    unittest.main()
