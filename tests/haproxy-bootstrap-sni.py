#!/usr/bin/env python3
"""Unit regressions for the staged MTProxyL SNI bootstrap config builder."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
BUILDER = ROOT / "lib" / "haproxy_bootstrap_config.py"

DOMAINS = "panel.example.com sub.example.com node.example.com"


def command(source: pathlib.Path, target: pathlib.Path, settings: pathlib.Path, **overrides):
    options = {
        "port": "24444",
        "xray_host": "127.0.0.1",
        "xray_port": "1443",
        "telemt_host": "127.0.0.1",
        "telemt_port": "24443",
        "domains": DOMAINS,
        "panel_domain": "panel.example.com",
        "subscription_domain": "sub.example.com",
        "selfsteal_domain": "node.example.com",
        "xray_send_proxy": "1",
    }
    options.update(overrides)
    args = [
        sys.executable, str(BUILDER), str(source), str(target),
        "--settings", str(settings),
    ]
    for key, value in options.items():
        args.extend([f"--{key.replace('_', '-')}", str(value)])
    return args


def run(args):
    return subprocess.run(args, text=True, capture_output=True, check=False)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="haproxy-bootstrap-sni-") as tmp:
        root = pathlib.Path(tmp)
        settings = root / "settings.conf"
        source = root / "haproxy.cfg"
        target = root / "candidate.cfg"
        settings.write_text(
            "FRONT_SERVER='haproxy'\n"
            "NGINX_CUSTOM_ENABLED='true'\n"
            "SELFMASK_ENABLED='true'\n"
            "SELFMASK_DOMAIN='mask.example.com'\n"
            "SELFMASK_NGINX_BACKEND_PORT='8444'\n"
            "WEB_ENABLED='false'\n"
            "WEB_DOMAIN='cdn.example.com'\n"
            "PROXY_PORT='24443'\n"
            "PROXY_BIND_IP=''\n"
            "PROXY_PROTOCOL='false'\n",
            encoding="utf-8",
        )
        baseline = (
            "global\n"
            "    daemon\n"
            "defaults\n"
            "    mode tcp\n"
            "frontend mtproxyl_http\n"
            "    bind *:80\n"
            "    default_backend mtproxyl_static\n"
            "frontend mtproxyl_selfmask\n"
            "    bind 127.0.0.1:8444\n"
            "    default_backend mtproxyl_site\n"
            "backend mtproxyl_site\n"
            "    server site 127.0.0.1:15481\n"
            "backend mtproxyl_static\n"
            "    server static 127.0.0.1:15481\n"
        )
        source.write_text(baseline, encoding="utf-8")

        result = run(command(source, target, settings))
        assert result.returncode == 0, result.stdout + result.stderr
        generated = target.read_text(encoding="utf-8")
        assert source.read_text(encoding="utf-8") == baseline, "builder modified its source"
        assert "frontend sd_bootstrap_sni" in generated
        assert "bind *:24444" in generated
        assert "tcp-request inspect-delay 5s" in generated
        assert "tcp-request content accept if { req.ssl_hello_type 1 }" in generated
        assert f"acl sd_remnawave_sni req.ssl_sni -i {DOMAINS}" in generated
        assert "use_backend sd_bootstrap_xray if sd_remnawave_sni" in generated
        assert "default_backend sd_bootstrap_telemt" in generated
        assert "server xray 127.0.0.1:1443 send-proxy" in generated
        assert "server telemt 127.0.0.1:24443" in generated
        assert "server telemt 127.0.0.1:24443 send-proxy" not in generated
        for section in ("mtproxyl_http", "mtproxyl_selfmask", "mtproxyl_site", "mtproxyl_static"):
            assert f"{section}" in generated
        assert "bind 127.0.0.1:8444" in generated

        # Reapplying is idempotent and replaces only the managed block.
        second = root / "candidate-second.cfg"
        result = run(command(target, second, settings))
        assert result.returncode == 0, result.stdout + result.stderr
        assert second.read_bytes() == target.read_bytes(), "bootstrap patch is not idempotent"

        # Explicitly block unsafe layouts and ambiguous routing.
        cases = [
            ({"domains": "panel.example.com mask.example.com"}, "Selfmask domain"),
            ({"domains": "panel.example.com panel.example.com"}, "duplicate"),
            ({"domains": "panel.example.com sub.example.com"}, "SELFSTEAL_DOMAIN"),
            ({"xray_send_proxy": "0"}, "acceptProxyProtocol=true"),
            ({"port": "443"}, "distinct from public"),
            ({"port": "24443"}, "distinct from public"),
            ({"telemt_port": "25000"}, "does not match"),
        ]
        for overrides, expected in cases:
            rejected = root / "rejected.cfg"
            result = run(command(source, rejected, settings, **overrides))
            assert result.returncode != 0, f"unsafe case accepted: {overrides}"
            assert expected.lower() in (result.stdout + result.stderr).lower(), (
                overrides, result.stdout, result.stderr
            )
            assert not rejected.exists(), f"rejected case wrote a candidate: {overrides}"

        original_settings = settings.read_text(encoding="utf-8")
        settings.write_text(original_settings.replace("WEB_ENABLED='false'", "WEB_ENABLED='true'"))
        result = run(command(source, root / "web-enabled.cfg", settings))
        assert result.returncode != 0 and "WEB_ENABLED" in (result.stdout + result.stderr)
        settings.write_text(original_settings.replace("PROXY_PROTOCOL='false'", "PROXY_PROTOCOL='true'"))
        result = run(command(source, root / "proxy-protocol.cfg", settings))
        assert result.returncode != 0 and "PROXY_PROTOCOL" in (result.stdout + result.stderr)
        settings.write_text(original_settings)

        occupied = root / "occupied.cfg"
        occupied.write_text(baseline.replace("bind *:80", "bind *:24444"), encoding="utf-8")
        result = run(command(occupied, root / "occupied-target.cfg", settings))
        assert result.returncode != 0 and "already used" in (result.stdout + result.stderr)

    print("HAProxy staged SNI bootstrap config tests passed.")


if __name__ == "__main__":
    main()
