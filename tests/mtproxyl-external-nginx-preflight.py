#!/usr/bin/env python3
"""Fixture tests for dynamic, capability-based External-Nginx preflight."""
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from checks.mtproxyl_external_nginx_preflight import inspect_external_nginx

FRAGMENT = """frontend mtproxyl_public
    bind :443
    mode tcp
    no log
    timeout client 65s
    tcp-request inspect-delay 5s
    tcp-request content accept if { req.ssl_hello_type 1 }
    acl mtproxyl_web_sni req.ssl_sni -m reg -i ^web[.]example[.]test$
    use_backend mtproxyl_web_nginx if mtproxyl_web_sni
    default_backend mtproxyl_mtproto

backend mtproxyl_web_nginx
    mode tcp
    retries 0
    timeout connect 5s
    timeout server 65s
    server mtproxyl_web_nginx_1 127.0.0.1:15444 send-proxy

backend mtproxyl_mtproto
    mode tcp
    retries 0
    timeout connect 5s
    timeout server 300s
    server mtproxyl_mtproto_1 127.0.0.1:15443 send-proxy
"""

SOURCES = {
    "mtproxyl.sh": b'#!/bin/bash\nVERSION="1.9.7"\nhandle_web_command() { :; }\n',
    "lib/front.sh": b"front_switch() { :; }\n",
    "lib/web.sh": b"web_frontend_is_haproxy_nginx() { :; }\nweb_haproxy_config() { :; }\nsend-proxy\n",
    "lib/web_hosts.sh": b"web_haproxy_host_acl() { :; }\n",
    "lib/selfmask.sh": b"listen 127.0.0.1:15444 ssl proxy_protocol;\n",
    "lib/settings.sh": b'WEB_FRONTEND="nginx"\nWEB_TLS_PORT="15444"\nWEB_MTPROXY_PORT="15443"\n',
}
SETTINGS = """WEB_ENABLED="true"
WEB_FRONTEND="haproxy-nginx"
FRONT_SERVER="nginx"
WEB_LAYOUT="shared"
WEB_LISTEN_ADDR="127.0.0.1"
WEB_TLS_PORT="15444"
WEB_MTPROXY_PORT="15443"
PROXY_MODE="mtproto"
"""


class ExternalNginxPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "mtproxyl"
        (self.source / "lib").mkdir(parents=True)
        for rel, data in SOURCES.items():
            (self.source / rel).write_bytes(data)
        self.settings = self.root / "settings.conf"
        self.settings.write_text(SETTINGS)
        self.fragment = self.root / "haproxy.cfg"
        self.fragment.write_text(FRAGMENT)

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self):
        return inspect_external_nginx(
            source_root=self.source, settings_path=self.settings, fragment_path=self.fragment
        )

    def test_accepts_capability_contract_without_registry_entry(self):
        result = self.run_check()
        self.assertEqual(result["status"], "READY_WITH_WARNINGS")
        self.assertEqual(result["version_policy"], "dynamic-semver-capability-check")
        self.assertTrue(any(x["check"] == "External-Nginx source capability contract"
                            and x["status"] == "PASS" for x in result["checks"]))

    def test_accepts_new_semver_without_version_allowlist(self):
        cli = self.source / "mtproxyl.sh"
        cli.write_text(cli.read_text().replace('VERSION="1.9.7"', 'VERSION="2.4.11"'))
        result = self.run_check()
        self.assertEqual(result["status"], "READY_WITH_WARNINGS")
        self.assertEqual(result["version"], "2.4.11")

    def test_rejects_malformed_version_marker(self):
        cli = self.source / "mtproxyl.sh"
        cli.write_text(cli.read_text().replace('VERSION="1.9.7"', 'VERSION="nightly"'))
        result = self.run_check()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(x["check"] == "Installed MTProxyL version" and x["status"] == "BLOCK"
                            for x in result["checks"]))

    def test_blocks_missing_source_capability(self):
        (self.source / "lib/web.sh").write_text("web_haproxy_config() { :; }\n")
        result = self.run_check()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any("web_frontend_is_haproxy_nginx" in x["detail"]
                            for x in result["checks"]))

    def test_blocks_duplicate_settings_key(self):
        self.settings.write_text(SETTINGS + 'WEB_FRONTEND="haproxy"\n')
        result = self.run_check()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("duplicate setting key: WEB_FRONTEND", result["checks"][0]["detail"])

    def test_blocks_wrong_frontend_settings(self):
        self.settings.write_text(SETTINGS.replace("haproxy-nginx", "haproxy"))
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_accepts_configured_private_backend_ports(self):
        self.settings.write_text(SETTINGS.replace("15444", "15544").replace("15443", "15543"))
        self.fragment.write_text(FRAGMENT.replace("15444", "15544").replace("15443", "15543"))
        self.assertEqual(self.run_check()["status"], "READY_WITH_WARNINGS")

    def test_blocks_equal_private_backend_ports(self):
        self.settings.write_text(SETTINGS.replace('WEB_MTPROXY_PORT="15443"', 'WEB_MTPROXY_PORT="15444"'))
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_blocks_invalid_fragment(self):
        self.fragment.write_text(FRAGMENT.replace("send-proxy", ""))
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_rejects_symlinked_source(self):
        path = self.source / "lib/web.sh"
        path.unlink()
        path.symlink_to(self.root / "elsewhere")
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_rejects_symlinked_fragment(self):
        target = self.root / "real.cfg"
        target.write_text(FRAGMENT)
        self.fragment.unlink()
        self.fragment.symlink_to(target)
        self.assertEqual(self.run_check()["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
