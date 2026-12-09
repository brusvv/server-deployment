#!/usr/bin/env python3
"""Ensure app domains remain independent and empty extra Xray SNI is valid."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
HAPROXY = ROOT / "lib" / "haproxy_config.py"
FIXTURE = ROOT / "tests" / "fixtures" / "haproxy.cfg"


def config_args(
    source: pathlib.Path,
    target: pathlib.Path,
    domains: str,
    xray_send_proxy: str = "0",
) -> list[str]:
    return [
        sys.executable, str(HAPROXY), str(source), str(target),
        "--domains", domains,
        "--web-domain", "cdn.example.com",
        "--redirect-domains", "",
        "--acme-host", "127.0.0.1", "--acme-port", "18080",
        "--http-port", "80", "--https-port", "443",
        "--xray-host", "127.0.0.1", "--xray-port", "1443",
        "--xray-send-proxy", xray_send_proxy,
        "--mtproto-host", "127.0.0.1", "--mtproto-port", "15443",
        "--web-tls-host", "127.0.0.1", "--web-tls-port", "15444",
        "--web-http-host", "127.0.0.1", "--web-http-port", "15080",
        "--static-host", "127.0.0.1", "--static-port", "15481",
        "--selfsteal-backend-host", "127.0.0.1",
        "--selfsteal-backend-port", "15481",
        "--selfsteal-port", "8444",
    ]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="optional-xray-sni-") as tmp:
        root = pathlib.Path(tmp)
        # The test runs against an isolated project root; provide the shared
        # shell libraries there instead of accidentally sourcing missing files.
        shutil.copytree(ROOT / "lib", root / "lib")
        config_dir = root / "config"
        config_dir.mkdir()
        for filename in ("ports.env", "services.env"):
            (config_dir / filename).write_text("", encoding="utf-8")
        (config_dir / "domains.env").write_text(
            'PANEL_DOMAIN="panel.example.com"\n'
            'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\n'
            'WEB_DOMAIN="cdn.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS=""\n',
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["SD_ROOT"] = str(root)
        check = subprocess.run(
            ["bash", "-c",
             'source "$SD_ROOT/lib/common.sh"; source "$SD_ROOT/lib/config.sh"; '
             'load_config; [[ -z "$REMNAWAVE_SNI_DOMAINS" ]]; '
             '[[ "$PANEL_DOMAIN" == panel.example.com ]]; '
             '[[ "$SUBSCRIPTION_DOMAIN" == sub.example.com ]]; '
             '[[ "$SELFSTEAL_DOMAIN" == node.example.com ]]; '
             'require_domains'],
            env=env, text=True, capture_output=True, check=False,
        )
        assert check.returncode == 0, check.stderr

        source = root / "source.cfg"
        target = root / "target.cfg"
        source.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, ""), text=True, capture_output=True, check=False
        )
        assert result.returncode == 0, result.stderr
        patched = target.read_text(encoding="utf-8")
        public = patched.split("frontend mtproxyl_public", 1)[1].split("\nbackend ", 1)[0]
        assert "acl remnawave_sni" not in public
        assert "server remnawave 127.0.0.1:1443" in patched
        assert "server remnawave 127.0.0.1:1443 send-proxy" not in patched
        assert "use_backend remnawave_xray if remnawave_sni" not in public
        assert "req.ssl_sni -i cdn.example.com" in public

        source.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, "extra.example.com"),
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        patched = target.read_text(encoding="utf-8")
        assert "acl remnawave_sni req.ssl_sni -i extra.example.com" in patched
        assert "use_backend remnawave_xray if remnawave_sni" in patched
        public = patched.split("frontend mtproxyl_public", 1)[1].split("\\nbackend ", 1)[0]
        assert public.index("acl remnawave_sni") < public.index("use_backend remnawave_xray")
        assert public.index("use_backend remnawave_xray") < public.index("use_backend mtproxyl_web_tls")
        for app_domain in ("panel.example.com", "sub.example.com", "node.example.com"):
            assert app_domain not in patched

        # Rebase the public bind on both IPv4 and IPv6 lines; neither address
        # may be left on the old port when the candidate is generated.
        dual_stack = FIXTURE.read_text(encoding="utf-8").replace(
            "    bind :443\\n",
            "    bind *:9443\\n    bind :::9443 v6only\\n",
            1,
        )
        source.write_text(dual_stack, encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, "extra.example.com", "1"),
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        dual_stack_patched = target.read_text(encoding="utf-8")
        dual_public = dual_stack_patched.split("frontend mtproxyl_public", 1)[1].split("\\nbackend ", 1)[0]
        assert "bind *:443" in dual_public
        assert "bind :::443 v6only" in dual_public
        assert ":9443" not in dual_public

        # The PROXY option is opt-in and is scoped to the Remnawave backend.
        source.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, "extra.example.com", "1"),
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        proxy_enabled = target.read_text(encoding="utf-8")
        assert "server remnawave 127.0.0.1:1443 send-proxy" in proxy_enabled
        assert "server mtproto 127.0.0.1:15443 send-proxy" in proxy_enabled
        assert "server web_tls 127.0.0.1:15444 send-proxy" in proxy_enabled

        # Reapplying the same option is idempotent.
        source.write_text(proxy_enabled, encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, "extra.example.com", "1"),
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert target.read_text(encoding="utf-8") == proxy_enabled

        # Turning the managed option off removes PROXY v1/v2 tokens only
        # from the Remnawave backend, without touching MTProxyL backends.
        source.write_text(proxy_enabled.replace(
            "server remnawave 127.0.0.1:1443 send-proxy",
            "server remnawave 127.0.0.1:1443 send-proxy-v2",
        ), encoding="utf-8")
        result = subprocess.run(
            config_args(source, target, "extra.example.com", "0"),
            text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        proxy_disabled = target.read_text(encoding="utf-8")
        assert "server remnawave 127.0.0.1:1443 send-proxy" not in proxy_disabled
        assert "server remnawave 127.0.0.1:1443 send-proxy-v2" not in proxy_disabled
        assert "server mtproto 127.0.0.1:15443 send-proxy" in proxy_disabled
        assert "server web_tls 127.0.0.1:15444 send-proxy" in proxy_disabled

    print("Optional Xray SNI and PROXY protocol regressions passed.")


if __name__ == "__main__":
    main()
