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


def config_args(source: pathlib.Path, target: pathlib.Path, domains: str) -> list[str]:
    return [
        sys.executable, str(HAPROXY), str(source), str(target),
        "--domains", domains,
        "--web-domain", "cdn.example.com",
        "--redirect-domains", "",
        "--acme-host", "127.0.0.1", "--acme-port", "18080",
        "--http-port", "80", "--https-port", "443",
        "--xray-host", "127.0.0.1", "--xray-port", "1443",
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
        for app_domain in ("panel.example.com", "sub.example.com", "node.example.com"):
            assert app_domain not in patched

    print("Optional Xray SNI and independent app-domain regression passed.")


if __name__ == "__main__":
    main()
