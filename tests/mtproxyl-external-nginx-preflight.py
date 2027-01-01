#!/usr/bin/env python3
"""Fixture tests for the read-only External-Nginx preflight."""
import json
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from checks.mtproxyl_external_nginx_preflight import inspect_external_nginx, git_blob_sha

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
    "mtproxyl.sh": b'#!/bin/bash\nVERSION="1.9.7"\n',
    "lib/front.sh": b"front",
    "lib/web.sh": b"web",
    "lib/web_hosts.sh": b"hosts",
    "lib/selfmask.sh": b"selfmask",
    "lib/settings.sh": b"settings",
}
SETTINGS = """WEB_ENABLED="true"
WEB_FRONTEND="haproxy-nginx"
FRONT_SERVER="nginx"
WEB_LAYOUT="shared"
WEB_LISTEN_ADDR="127.0.0.1"
WEB_TLS_PORT="15444"
WEB_MTPROXY_PORT="15443"
"""


class ExternalNginxPreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "mtproxyl"
        (self.source / "lib").mkdir(parents=True)
        for rel, data in SOURCES.items():
            path = self.source / rel
            path.write_bytes(data)
        (self.source / ".branch").write_text("a" * 40)
        self.settings = self.root / "settings.conf"
        self.settings.write_text(SETTINGS)
        self.fragment = self.root / "haproxy.cfg"
        self.fragment.write_text(FRAGMENT)
        self.registry = self.root / "registry.json"
        self.registry.write_text(json.dumps({
            "schema_version": 1,
            "upstream": "Liafanx/MTProxyL",
            "versions": {"1.9.7": {
                "status": "verified", "commit": "a" * 40,
                "web_source_blobs": {rel: git_blob_sha(data) for rel, data in SOURCES.items()},
            }}
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self):
        return inspect_external_nginx(source_root=self.source, settings_path=self.settings,
                                      fragment_path=self.fragment, registry_path=self.registry)

    def test_accepts_verified_source_settings_and_fragment(self):
        result = self.run_check()
        self.assertEqual(result["status"], "READY_WITH_WARNINGS")
        self.assertTrue(any(x["check"] == "Source blob integrity" and x["status"] == "PASS"
                            for x in result["checks"]))

    def test_blocks_duplicate_settings_key(self):
        self.settings.write_text(SETTINGS + 'WEB_FRONTEND="haproxy"\\n')
        result = self.run_check()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("duplicate setting key: WEB_FRONTEND",
                      result["checks"][0]["detail"])

    def test_blocks_registry_status_blocked(self):
        data = json.loads(self.registry.read_text())
        data["versions"]["1.9.7"]["status"] = "blocked"
        self.registry.write_text(json.dumps(data))
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_blocks_source_blob_drift(self):
        (self.source / "lib/web.sh").write_text("tampered")
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_blocks_commit_marker_mismatch(self):
        (self.source / ".branch").write_text("b" * 40)
        self.assertEqual(self.run_check()["status"], "BLOCKED")

    def test_blocks_wrong_frontend_settings(self):
        self.settings.write_text(SETTINGS.replace("haproxy-nginx", "haproxy"))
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
