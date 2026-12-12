#!/usr/bin/env python3
"""Readiness-contract tests for MTProxyL WEB + Selfmask HAProxy."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHECKER = ROOT / "checks" / "mtproxyl-readiness.py"

CONFIG = """global
    daemon
frontend mtproxyl_http
    bind :80
frontend mtproxyl_public
    bind :443
    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.org }
    default_backend mtproxyl_mtproto
frontend mtproxyl_web
    bind 127.0.0.1:15444 accept-proxy
frontend mtproxyl_selfmask
    bind 127.0.0.1:8444
backend mtproxyl_mtproto
    server mtproto 127.0.0.1:15443 send-proxy
backend mtproxyl_web_tls
    server web_tls 127.0.0.1:15444 send-proxy
backend mtproxyl_site
    server site 127.0.0.1:15481
backend mtproxyl_static
    server static 127.0.0.1:15481
backend mtproxyl_web
    server web 127.0.0.1:15080
"""

SETTINGS = """FRONT_SERVER='haproxy'
NGINX_CUSTOM_ENABLED='true'
SELFMASK_ENABLED='true'
SELFMASK_DOMAIN='mask.example.org'
SELFMASK_NGINX_BACKEND_PORT='8444'
WEB_ENABLED='true'
WEB_LAYOUT='shared'
WEB_DOMAIN='cdn.example.org'
# This line must never be executed by the checker.
UNTRUSTED_VALUE='$(touch SHOULD_NOT_EXIST)'
"""


def run(settings: pathlib.Path, config: pathlib.Path, *overrides: str, extra_env=None):
    args = [
        sys.executable, str(CHECKER),
        "--settings", str(settings),
        "--config", str(config),
        "--web-domain", "cdn.example.org",
        "--selfmask-domain", "mask.example.org",
        "--remnawave-sni-domains",
        "panel.example.org sub.example.org node.example.org",
        "--panel-domain", "panel.example.org",
        "--subscription-domain", "sub.example.org",
        "--selfsteal-domain", "node.example.org",
    ]
    args.extend(overrides)
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(args, text=True, capture_output=True, check=False, env=env)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="mtproxyl-readiness-") as directory:
        root = pathlib.Path(directory)
        settings = root / "settings.conf"
        config = root / "haproxy-custom.cfg"
        settings.write_text(SETTINGS, encoding="utf-8")
        config.write_text(CONFIG, encoding="utf-8")

        valid = run(settings, config)
        assert valid.returncode == 0, valid.stdout + valid.stderr
        assert "readiness: READY" in valid.stdout
        assert "WEB / Selfmask separation" in valid.stdout
        assert not (root / "SHOULD_NOT_EXIST").exists()

        russian = run(settings, config, extra_env={"SD_LANGUAGE": "ru"})
        assert russian.returncode == 0, russian.stdout + russian.stderr
        assert "Проверка готовности MTProxyL WEB + Selfmask HAProxy: ГОТОВО" in russian.stdout
        assert "Разделение WEB и Selfmask" in russian.stdout
        assert "Синтаксис PANEL_DOMAIN" in russian.stdout
        assert "Синтаксис SUBSCRIPTION_DOMAIN" in russian.stdout
        assert "Синтаксис SELFSTEAL_DOMAIN (Node)" in russian.stdout
        assert "mtproxyl_public направляет cdn.example.org" in russian.stdout
        assert "frontend mtproxyl_selfmask должен иметь ровно одну привязку" in russian.stdout
        assert "frontend mtproxyl_selfmask has exactly one bind" not in russian.stdout
        assert "[PASS]" in russian.stdout
        help_env = os.environ.copy()
        help_env["SD_LANGUAGE"] = "ru_RU"
        help_ru = subprocess.run(
            [sys.executable, str(CHECKER), "--help"],
            text=True, capture_output=True, check=False, env=help_env,
        )
        assert help_ru.returncode == 0, help_ru.stderr
        assert "Проверка готовности схемы MTProxyL WEB + Selfmask" in help_ru.stdout
        assert "Путь к settings.conf MTProxyL" in help_ru.stdout

        settings.write_text(SETTINGS.replace("FRONT_SERVER='haproxy'", "FRONT_SERVER='nginx'"), encoding="utf-8")
        bad_setting_ru = run(settings, config, extra_env={"SD_LANGUAGE": "ru"})
        assert bad_setting_ru.returncode == 1
        assert "ожидалось 'haproxy', обнаружено 'nginx'" in bad_setting_ru.stdout
        settings.write_text(SETTINGS, encoding="utf-8")

        # The upstream WEB domain may be derived from the Selfmask domain,
        # but a saved explicit value must agree with domains.env.
        mismatch = settings.read_text(encoding="utf-8").replace(
            "WEB_DOMAIN='cdn.example.org'", "WEB_DOMAIN='wrong.example.org'"
        )
        settings.write_text(mismatch, encoding="utf-8")
        result = run(settings, config)
        assert result.returncode == 1
        assert "WEB domain agreement" in result.stdout

        settings.write_text(SETTINGS, encoding="utf-8")
        # WEB must share the public port with MTProto for this deployment.
        settings.write_text(
            settings.read_text(encoding="utf-8").replace(
                "WEB_LAYOUT='shared'", "WEB_LAYOUT='split'"
            ),
            encoding="utf-8",
        )
        result = run(settings, config)
        assert result.returncode == 1
        assert "WEB_LAYOUT" in result.stdout

        settings.write_text(SETTINGS, encoding="utf-8")
        # The Selfmask hostname must not be sent to the Remnawave backend.
        result = run(settings, config, "--remnawave-sni-domains",
                     "panel.example.org sub.example.org node.example.org mask.example.org")
        assert result.returncode == 1
        assert "Selfmask SNI separation" in result.stdout

        settings.write_text(SETTINGS, encoding="utf-8")
        # Selfmask must remain loopback-only; never expose its internal TLS port.
        config.write_text(
            CONFIG.replace("bind 127.0.0.1:8444", "bind 0.0.0.0:8444"),
            encoding="utf-8",
        )
        result = run(settings, config)
        assert result.returncode == 1
        assert "Selfmask loopback-only bind" in result.stdout
        config.write_text(CONFIG, encoding="utf-8")

        # Project port and MTProxyL Selfmask backend port must be identical.
        settings.write_text(
            SETTINGS.replace("SELFMASK_NGINX_BACKEND_PORT='8444'", "SELFMASK_NGINX_BACKEND_PORT='8445'"),
            encoding="utf-8",
        )
        result = run(settings, config)
        assert result.returncode == 1
        assert "Selfmask port agreement" in result.stdout
        settings.write_text(SETTINGS, encoding="utf-8")

        # WEB's shared TLS listener must accept the PROXY header sent by HAProxy.
        config.write_text(
            CONFIG.replace("127.0.0.1:15444 accept-proxy", "127.0.0.1:15444"),
            encoding="utf-8",
        )
        result = run(settings, config)
        assert result.returncode == 1
        assert "WEB TLS PROXY receiver" in result.stdout
        config.write_text(CONFIG, encoding="utf-8")

        # The Node Selfsteal hostname must be in the Xray SNI route list.
        result = run(settings, config, "--remnawave-sni-domains",
                     "panel.example.org sub.example.org")
        assert result.returncode == 1
        assert "SELFSTEAL_DOMAIN (Node) routed to Xray" in result.stdout

        settings.write_text(SETTINGS, encoding="utf-8")
        config.write_text(CONFIG.replace("frontend mtproxyl_selfmask", "frontend masked"), encoding="utf-8")
        result = run(settings, config)
        assert result.returncode == 1
        assert "MTProxyL HAProxy config structure" in result.stdout

        # Symlinked settings must be refused.
        linked = root / "settings-link.conf"
        linked.symlink_to(settings)
        result = run(linked, config)
        assert result.returncode == 1
        assert "not a regular non-symlink file" in result.stdout
        localized_link_error = run(linked, config, extra_env={"SD_LANGUAGE": "ru"})
        assert localized_link_error.returncode == 1
        assert "ожидался обычный файл без symlink" in localized_link_error.stdout

        # Duplicate SNI entries must produce an operator-facing Russian detail.
        duplicate_sni = run(
            settings, config, "--remnawave-sni-domains",
            "panel.example.org sub.example.org node.example.org panel.example.org",
            extra_env={"SD_LANGUAGE": "ru"},
        )
        assert duplicate_sni.returncode == 1
        assert "домен повторяется: panel.example.org" in duplicate_sni.stdout
        assert "duplicate domain" not in duplicate_sni.stdout

    print("MTProxyL WEB + Selfmask readiness regressions passed.")


if __name__ == "__main__":
    main()
