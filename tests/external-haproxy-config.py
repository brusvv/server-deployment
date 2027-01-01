#!/usr/bin/env python3
"""Fixture tests for the pinned MTProxyL external-nginx HAProxy contract."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.external_haproxy_config import render_external_nginx_config, validate_external_nginx_fragment


VALID = """frontend mtproxyl_public
    bind :443
    mode tcp
    tcp-request inspect-delay 5s
    tcp-request content accept if { req.ssl_hello_type 1 }
    acl mtproxyl_web_sni req.ssl_sni -m reg -i ^web[.]example[.]test$ ^www[.]example[.]test$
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


class ExternalHaproxyConfigTests(unittest.TestCase):
    def test_accepts_expected_shared_external_nginx_fragment(self):
        result = validate_external_nginx_fragment(VALID)
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["tls_termination"], "MTPROXYL_NGINX")
        self.assertEqual(result["backends"]["mtproxyl_web_nginx"]["port"], 15444)

    def test_rejects_non_loopback_backend(self):
        result = validate_external_nginx_fragment(
            VALID.replace("127.0.0.1:15444", "0.0.0.0:15444"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("loopback-only" in item for item in result["errors"]))

    def test_rejects_missing_proxy_protocol(self):
        result = validate_external_nginx_fragment(
            VALID.replace("127.0.0.1:15444 send-proxy", "127.0.0.1:15444"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("PROXY protocol" in item for item in result["errors"]))

    def test_rejects_external_tls_termination(self):
        result = validate_external_nginx_fragment(VALID.replace("bind :443", "bind :443 ssl crt /etc/ssl/site.pem"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("pass TLS through" in item for item in result["errors"]))

    def test_rejects_wrong_public_port(self):
        result = validate_external_nginx_fragment(VALID.replace("bind :443", "bind :8443"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("TCP port 443" in item for item in result["errors"]))

    def test_rejects_public_backend_address(self):
        result = validate_external_nginx_fragment(
            VALID.replace("127.0.0.1:15443", "192.0.2.10:15443"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("loopback-only" in item for item in result["errors"]))

    def test_rejects_unexpected_listener_or_section(self):
        result = validate_external_nginx_fragment(VALID + "\nfrontend admin\n    bind :8404\n")
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("unexpected HAProxy sections" in item for item in result["errors"]))

    def test_rejects_duplicate_bind(self):
        result = validate_external_nginx_fragment(VALID.replace("    mode tcp", "    bind 127.0.0.1:8443\n    mode tcp"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("exactly one public bind" in item for item in result["errors"]))

    def test_rejects_empty_or_non_text_input(self):
        self.assertEqual(validate_external_nginx_fragment("")["status"], "INVALID")
        self.assertEqual(validate_external_nginx_fragment(None)["status"], "INVALID")

    def test_rejects_invalid_port_arguments(self):
        self.assertEqual(validate_external_nginx_fragment(VALID, public_port=True)["status"], "INVALID")


    def test_accepts_explicit_backend_ports(self):
        fragment = VALID.replace("127.0.0.1:15444", "127.0.0.1:15544")
        fragment = fragment.replace("127.0.0.1:15443", "127.0.0.1:15543")
        result = validate_external_nginx_fragment(
            fragment, web_backend_port=15544, mtproto_backend_port=15543)
        self.assertEqual(result["status"], "READY")

    def test_rejects_duplicate_backend_sections(self):
        result = validate_external_nginx_fragment(
            VALID + "\nbackend mtproxyl_web_nginx\n    mode tcp\n")
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("duplicate backend" in item for item in result["errors"]))

    def test_rejects_bind_in_backend(self):
        result = validate_external_nginx_fragment(
            VALID.replace("backend mtproxyl_web_nginx", "backend mtproxyl_web_nginx\n    bind :8080"))
        self.assertEqual(result["status"], "INVALID")
        self.assertTrue(any("bind directive is not allowed" in item for item in result["errors"]))

    def test_rejects_invalid_unicode(self):
        self.assertEqual(validate_external_nginx_fragment("\ud800")["status"], "INVALID")


    def test_renders_remnawave_route_before_web_and_preserves_mtproto_fallback(self):
        rendered = render_external_nginx_config(VALID, "api.example.test sync.example.test")
        lines = rendered.splitlines()
        end = next(i for i, line in enumerate(lines) if line.strip() == "backend mtproxyl_web_nginx")
        frontend = [line.strip() for line in lines[:end]]
        self.assertLess(frontend.index("use_backend remnawave_xray if remnawave_sni"),
                        frontend.index("use_backend mtproxyl_web_nginx if mtproxyl_web_sni"))
        self.assertIn("default_backend mtproxyl_mtproto", frontend)
        self.assertIn("server remnawave 127.0.0.1:1443", rendered)

    def test_renderer_adds_proxy_protocol_only_when_explicitly_enabled(self):
        rendered = render_external_nginx_config(VALID, ["api.example.test"], xray_send_proxy=True)
        self.assertIn("server remnawave 127.0.0.1:1443 send-proxy", rendered)

    def test_renderer_rejects_web_domain_overlap(self):
        with self.assertRaisesRegex(ValueError, "must not overlap"):
            render_external_nginx_config(VALID, "web.example.test")

    def test_renderer_rejects_domain_matching_upstream_wildcard_regex(self):
        wildcard = VALID.replace(
            "^web[.]example[.]test$ ^www[.]example[.]test$",
            "^.+[.]example[.]test$")
        with self.assertRaisesRegex(ValueError, "must not overlap"):
            render_external_nginx_config(wildcard, "api.example.test")

    def test_renderer_allows_unrelated_domain_with_multiple_upstream_patterns(self):
        rendered = render_external_nginx_config(VALID, "api.other.example.test")
        self.assertIn("acl remnawave_sni req.ssl_sni -i api.other.example.test", rendered)

    def test_renderer_rejects_non_loopback_xray(self):
        with self.assertRaisesRegex(ValueError, "127.0.0.1"):
            render_external_nginx_config(VALID, "api.example.test", xray_host="0.0.0.0")

    def test_renderer_rejects_duplicate_or_existing_managed_route(self):
        with self.assertRaisesRegex(ValueError, "duplicate Remnawave"):
            render_external_nginx_config(VALID, "api.example.test api.example.test")
        already = render_external_nginx_config(VALID, "api.example.test")
        with self.assertRaisesRegex(ValueError, "already exists"):
            render_external_nginx_config(already, "api.example.test")


if __name__ == "__main__":
    unittest.main()
