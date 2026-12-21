#!/usr/bin/env python3
"""RU/EN CLI checks for the HAProxy candidate and SNI bootstrap helpers."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
HAPROXY_CONFIG = ROOT / "lib" / "haproxy_config.py"
BOOTSTRAP_CONFIG = ROOT / "lib" / "haproxy_bootstrap_config.py"


def run(script: pathlib.Path, args: list[str], language: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["SD_LANGUAGE"] = language
    return subprocess.run(
        [sys.executable, str(script), *args],
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


def test_help_localization() -> None:
    for script, expected_ru, expected_en in (
        (
            HAPROXY_CONFIG,
            "Подготовка кандидатной конфигурации HAProxy",
            "Build a candidate HAProxy configuration",
        ),
        (
            BOOTSTRAP_CONFIG,
            "Подготовить или удалить временный блок SNI bootstrap",
            "Prepare or remove the temporary SNI bootstrap block",
        ),
    ):
        ru = run(script, ["--help"], "ru_RU")
        assert ru.returncode == 0, ru.stderr
        assert expected_ru in ru.stdout, ru.stdout
        en = run(script, ["--help"], "en")
        assert en.returncode == 0, en.stderr
        assert expected_en in en.stdout, en.stdout


def test_haproxy_config_error() -> None:
    with tempfile.TemporaryDirectory(prefix="haproxy-config-i18n-") as raw:
        root = pathlib.Path(raw)
        source = root / "source.cfg"
        target = root / "candidate.cfg"
        source.write_text("", encoding="utf-8")
        args = [
            str(source), str(target),
            "--domains", "invalid_domain",
            "--web-domain", "cdn.example.com",
            "--http-port", "80",
            "--https-port", "443",
            "--xray-port", "1443",
            "--mtproto-port", "15443",
            "--web-tls-port", "15444",
            "--web-http-port", "15080",
            "--static-port", "15081",
            "--selfsteal-backend-port", "18444",
            "--selfsteal-port", "8444",
            "--xray-host", "127.0.0.1",
            "--mtproto-host", "127.0.0.1",
            "--web-tls-host", "127.0.0.1",
            "--web-http-host", "127.0.0.1",
            "--static-host", "127.0.0.1",
            "--selfsteal-backend-host", "127.0.0.1",
        ]
        ru = run(HAPROXY_CONFIG, args, "ru_RU")
        assert ru.returncode == 1, ru.stdout + ru.stderr
        assert "ОШИБКА: некорректный домен SNI Remnawave: invalid_domain" in ru.stderr
        assert "invalid Remnawave SNI domain" not in ru.stderr
        assert not target.exists(), "failed validation must not publish the candidate"

        en = run(HAPROXY_CONFIG, args, "en")
        assert en.returncode == 1, en.stdout + en.stderr
        assert "ERROR: invalid Remnawave SNI domain: invalid_domain" in en.stderr

        # An unknown OS/filesystem error retains its useful cause but receives
        # a localized operator-facing context in Russian.
        missing_source = root / "missing.cfg"
        args_missing = [str(missing_source), str(target), *args[2:]]
        args_missing[args_missing.index("--domains") + 1] = "panel.example.com"
        fallback_ru = run(HAPROXY_CONFIG, args_missing, "ru_RU")
        assert fallback_ru.returncode == 1, fallback_ru.stdout + fallback_ru.stderr
        assert "ОШИБКА: ошибка подготовки кандидатной конфигурации HAProxy:" in fallback_ru.stderr
        assert "No such file or directory" in fallback_ru.stderr
        assert not target.exists()




def test_missing_mtproto_default_route_is_controlled() -> None:
    with tempfile.TemporaryDirectory(prefix="haproxy-config-missing-default-") as raw:
        root = pathlib.Path(raw)
        source = root / "source.cfg"
        target = root / "candidate.cfg"
        source.write_text(
            "\n".join([
                "frontend mtproxyl_http",
                "    bind 127.0.0.1:80",
                "    default_backend mtproxyl_web_backend",
                "frontend mtproxyl_public",
                "    bind 0.0.0.0:443",
                "    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.com }",
                "frontend mtproxyl_selfmask",
                "    bind 127.0.0.1:8444",
                "frontend mtproxyl_web",
                "    bind 127.0.0.1:15444",
                "    default_backend mtproxyl_web_backend",
                "backend mtproxyl_mtproto",
                "    server mtproto 127.0.0.1:15443",
                "backend mtproxyl_web_tls",
                "    server web_tls 127.0.0.1:15444",
                "backend mtproxyl_site",
                "    server site 127.0.0.1:18444",
                "backend mtproxyl_static",
                "    server static 127.0.0.1:15081",
                "backend mtproxyl_web_backend",
                "    server web 127.0.0.1:15080",
                "",
            ]),
            encoding="utf-8",
        )
        args = [
            str(source), str(target),
            "--domains", "panel.example.com",
            "--web-domain", "cdn.example.com",
            "--http-port", "80",
            "--https-port", "443",
            "--xray-port", "1443",
            "--mtproto-port", "15443",
            "--web-tls-port", "15444",
            "--web-http-port", "15080",
            "--static-port", "15081",
            "--selfsteal-backend-port", "18444",
            "--selfsteal-port", "8444",
            "--xray-host", "127.0.0.1",
            "--mtproto-host", "127.0.0.1",
            "--web-tls-host", "127.0.0.1",
            "--web-http-host", "127.0.0.1",
            "--static-host", "127.0.0.1",
            "--selfsteal-backend-host", "127.0.0.1",
        ]
        result = run(HAPROXY_CONFIG, args, "en")
        assert result.returncode == 1, result.stdout + result.stderr
        assert "ERROR: expected exactly one MTProto default route in frontend mtproxyl_public" in result.stderr
        assert "Traceback" not in result.stderr
        assert "IndexError" not in result.stderr
        assert not target.exists(), "invalid source config must not publish the candidate"


def test_bootstrap_config_error() -> None:
    with tempfile.TemporaryDirectory(prefix="haproxy-bootstrap-config-i18n-") as raw:
        root = pathlib.Path(raw)
        missing = root / "missing-active.cfg"
        target = root / "candidate.cfg"
        ru = run(BOOTSTRAP_CONFIG, [str(missing), str(target), "--remove-bootstrap"], "ru_RU")
        assert ru.returncode == 1, ru.stdout + ru.stderr
        assert "ОШИБКА: активная конфигурация HAProxy должна быть обычным файлом без symlink" in ru.stderr
        assert "active HAProxy config is not a regular non-symlink file" not in ru.stderr
        assert "Traceback" not in ru.stderr
        assert not target.exists()

        en = run(BOOTSTRAP_CONFIG, [str(missing), str(target), "--remove-bootstrap"], "en")
        assert en.returncode == 1, en.stdout + en.stderr
        assert "ERROR: active HAProxy config is not a regular non-symlink file" in en.stderr

        # Decode failures keep the Python codec detail behind localized context.
        invalid_settings = root / "invalid-settings.conf"
        invalid_settings.write_bytes(b"FRONT_SERVER='haproxy'\n\xff")
        fallback_args = [
            str(missing), str(target), "--settings", str(invalid_settings),
            "--port", "24444", "--telemt-port", "24443", "--domains", "panel.example.com",
            "--xray-send-proxy", "1",
        ]
        fallback_ru = run(BOOTSTRAP_CONFIG, fallback_args, "ru_RU")
        assert fallback_ru.returncode == 1, fallback_ru.stdout + fallback_ru.stderr
        assert "ОШИБКА: ошибка подготовки SNI bootstrap:" in fallback_ru.stderr
        assert "codec can't decode byte" in fallback_ru.stderr
        assert not target.exists()




def test_http_redirect_toggle_is_idempotent() -> None:
    sys.path.insert(0, str(ROOT / "lib"))
    from haproxy_config import (  # noqa: PLC0415
        ensure_acme_backend,
        patch_http_frontend,
        remove_managed_acme_backend,
    )

    lines = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    http-request set-header X-Operator keep-me\n",
        "    acl operator_non_acme src 192.0.2.0/24\n",
        "    http-request redirect location https://operator.example/ if operator_non_acme\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
    ]

    patch_http_frontend(lines, ["panel.example.com"], "127.0.0.1", "18080")
    ensure_acme_backend(lines, "127.0.0.1", "18080")
    enabled = "".join(lines)
    assert "acl sd_http_redirect_hosts hdr(host),field(1,:) -i panel.example.com" in enabled
    assert "http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme" in enabled
    assert "use_backend mtproxyl_acme if acme" in enabled
    assert enabled.count("acl acme path_beg /.well-known/acme-challenge/") == 1
    assert enabled.splitlines().count("backend mtproxyl_acme") == 1
    assert "    # managed-by server-deployment: mtproxyl_acme\n    server acme 127.0.0.1:18080\n" in enabled
    assert "http-request set-header X-Operator keep-me" in enabled

    patch_http_frontend(lines, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(lines, "127.0.0.1", "18080") is True
    disabled = "".join(lines)
    for stale in (
        "acl acme path_beg /.well-known/acme-challenge/",
        "acl sd_http_redirect_hosts",
        "http-request deny deny_status 404 unless sd_http_redirect_hosts",
        "http-request redirect scheme https code 301",
        "use_backend mtproxyl_acme if acme",
        "backend mtproxyl_acme",
    ):
        assert stale not in disabled, (stale, disabled)
    assert "http-request set-header X-Operator keep-me" in disabled
    assert "http-request redirect location https://operator.example/ if operator_non_acme" in disabled
    assert "default_backend mtproxyl_web_backend" in disabled

    # Re-enabling after a clean disable must produce exactly one copy of each
    # managed rule/backend. Re-running enable is itself idempotent.
    patch_http_frontend(lines, ["panel.example.com"], "127.0.0.1", "18080")
    ensure_acme_backend(lines, "127.0.0.1", "18080")
    patch_http_frontend(lines, ["panel.example.com"], "127.0.0.1", "18080")
    ensure_acme_backend(lines, "127.0.0.1", "18080")
    reenabled = "".join(lines)
    assert reenabled.count("acl sd_http_redirect_hosts") == 1
    assert reenabled.count("http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme") == 1
    assert reenabled.count("use_backend mtproxyl_acme if acme") == 1
    assert reenabled.splitlines().count("backend mtproxyl_acme") == 1

    # A user-expanded ACME backend is not deleted when disable is requested.
    custom = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    option httpchk GET /health\n",
        "    server acme 127.0.0.1:18080 check\n",
    ]
    patch_http_frontend(custom, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(custom, "127.0.0.1", "18080") is False
    assert "option httpchk GET /health" in "".join(custom)
    assert "server acme 127.0.0.1:18080 check" in "".join(custom)

    # A minimal-looking backend with a different endpoint is not ours to delete.
    foreign_backend = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    server acme 127.0.0.1:19090\n",
    ]
    patch_http_frontend(foreign_backend, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(foreign_backend, "127.0.0.1", "18080") is False
    assert "server acme 127.0.0.1:19090" in "".join(foreign_backend)

    # A legacy/unmarked minimal backend is ambiguous: matching endpoint bytes
    # are not sufficient proof that this helper owns the section.
    unmarked_minimal = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    server acme 127.0.0.1:18080\n",
    ]
    patch_http_frontend(unmarked_minimal, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(unmarked_minimal, "127.0.0.1", "18080") is False
    assert "backend mtproxyl_acme" in "".join(unmarked_minimal)

    # Enabling must not silently rewrite an existing unmarked/user backend.
    unmarked_before_enable = "".join(unmarked_minimal)
    try:
        ensure_acme_backend(unmarked_minimal, "127.0.0.1", "18081")
    except ValueError as exc:
        assert "without an exact Server Deployment ownership marker" in str(exc)
    else:
        raise AssertionError("unmarked ACME backend was unexpectedly modified")
    assert "".join(unmarked_minimal) == unmarked_before_enable

    # IPv6 formatting must round-trip through create -> disable -> remove.
    ipv6 = [
        "frontend mtproxyl_http\n",
        "    bind [::]:80\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web [::1]:15080\n",
    ]
    patch_http_frontend(ipv6, ["panel.example.com"], "::1", "18080")
    ensure_acme_backend(ipv6, "::1", "18080")
    assert "server acme [::1]:18080" in "".join(ipv6)
    patch_http_frontend(ipv6, [], "::1", "18080")
    assert remove_managed_acme_backend(ipv6, "::1", "18080") is True
    assert "backend mtproxyl_acme" not in "".join(ipv6)

    # The all-host mode uses a different redirect form and must also cleanly
    # disable without leaving an orphaned ACME dispatch/backend.
    all_hosts = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
    ]
    patch_http_frontend(all_hosts, ["all"], "127.0.0.1", "18080")
    ensure_acme_backend(all_hosts, "127.0.0.1", "18080")
    assert "http-request redirect scheme https code 301 if !acme" in "".join(all_hosts)
    patch_http_frontend(all_hosts, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(all_hosts, "127.0.0.1", "18080") is True
    assert "http-request redirect scheme https code 301 if !acme" not in "".join(all_hosts)
    assert "use_backend mtproxyl_acme if acme" not in "".join(all_hosts)


def test_http_redirect_cleanup_preserves_foreign_frontend_ownership() -> None:
    sys.path.insert(0, str(ROOT / "lib"))
    from haproxy_config import patch_http_frontend, remove_managed_acme_backend  # noqa: PLC0415

    foreign_acl = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl sd_http_redirect_hosts src 192.0.2.0/24\n",
        "    http-request set-header X-Operator-Source preserved if sd_http_redirect_hosts\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
    ]
    before_acl = "".join(foreign_acl)
    patch_http_frontend(foreign_acl, [], "127.0.0.1", "18080")
    assert "".join(foreign_acl) == before_acl, "same ACL name is not proof of helper ownership"

    foreign_acme = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl acme path_beg /operator-acme/\n",
        "    use_backend mtproxyl_acme if acme\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    option httpchk GET /health\n",
        "    server acme 127.0.0.1:18080 check\n",
    ]
    before_acme = "".join(foreign_acme)
    patch_http_frontend(foreign_acme, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(foreign_acme, "127.0.0.1", "18080") is False
    after_acme = "".join(foreign_acme)
    assert "acl acme path_beg /operator-acme/" in after_acme
    assert "use_backend mtproxyl_acme if acme" in after_acme
    assert "option httpchk GET /health" in after_acme
    assert "server acme 127.0.0.1:18080 check" in after_acme
    assert after_acme == before_acme, "foreign ACME frontend dispatch must remain byte-identical"

    legacy_managed = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl acme path_beg /.well-known/acme-challenge/\n",
        "    acl sd_http_redirect_hosts hdr(host),field(1,:) -i panel.example.com\n",
        "    http-request deny deny_status 404 unless sd_http_redirect_hosts\n",
        "    http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme\n",
        "    use_backend mtproxyl_acme if acme\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    # managed-by server-deployment: mtproxyl_acme\n",
        "    server acme 127.0.0.1:18080\n",
    ]
    patch_http_frontend(legacy_managed, [], "127.0.0.1", "18080")
    assert remove_managed_acme_backend(legacy_managed, "127.0.0.1", "18080") is True
    legacy_disabled = "".join(legacy_managed)
    for stale in (
        "acl acme path_beg /.well-known/acme-challenge/",
        "acl sd_http_redirect_hosts",
        "http-request deny deny_status 404 unless sd_http_redirect_hosts",
        "http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme",
        "use_backend mtproxyl_acme if acme",
        "backend mtproxyl_acme",
    ):
        assert stale not in legacy_disabled, (stale, legacy_disabled)


    partial_legacy = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl sd_http_redirect_hosts src 192.0.2.0/24\n",
        "    http-request deny deny_status 404 unless sd_http_redirect_hosts\n",
        "    default_backend mtproxyl_web_backend\n",
    ]
    partial_before = "".join(partial_legacy)
    try:
        patch_http_frontend(partial_legacy, [], "127.0.0.1", "18080")
    except ValueError as exc:
        assert "unexpected or missing definition" in str(exc)
    else:
        raise AssertionError("ambiguous legacy ACL was silently treated as helper-owned")
    assert "".join(partial_legacy) == partial_before


    foreign_legacy = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl acme path_beg /.well-known/acme-challenge/\n",
        "    acl sd_http_redirect_hosts hdr(host),field(1,:) -i panel.example.com\n",
        "    http-request deny deny_status 404 unless sd_http_redirect_hosts\n",
        "    http-request redirect scheme https code 301 if sd_http_redirect_hosts !acme\n",
        "    use_backend mtproxyl_acme if acme\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
        "\n",
        "backend mtproxyl_acme\n",
        "    option httpchk GET /health\n",
        "    server acme 127.0.0.1:18080 check\n",
    ]
    foreign_legacy_before = "".join(foreign_legacy)
    try:
        patch_http_frontend(foreign_legacy, [], "127.0.0.1", "18080")
    except ValueError as exc:
        assert "no exactly owned ACME backend" in str(exc)
    else:
        raise AssertionError("legacy redirect rules with a foreign backend were silently rewritten")
    assert "".join(foreign_legacy) == foreign_legacy_before


    legacy_known_http = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl acme path_beg /.well-known/acme-challenge/\n",
        "    acl known_http_host hdr(host),field(1,:) -i panel.example.com\n",
        "    http-request deny deny_status 404 unless known_http_host\n",
        "    http-request redirect scheme https code 301 if known_http_host !acme\n",
        "    use_backend mtproxyl_acme if acme\n",
        "    default_backend mtproxyl_web_backend\n",
        "\n",
        "backend mtproxyl_web_backend\n",
        "    server web 127.0.0.1:15080\n",
    ]
    patch_http_frontend(legacy_known_http, ["panel.example.com"], "127.0.0.1", "18080")
    legacy_replaced = "".join(legacy_known_http)
    assert "known_http_host" not in legacy_replaced
    assert legacy_replaced.count("acl sd_http_redirect_hosts") == 1
    assert legacy_replaced.count("use_backend mtproxyl_acme if acme") == 1
    assert "# BEGIN SERVER-DEPLOYMENT HTTP REDIRECT RULES" in legacy_replaced
    assert "# END SERVER-DEPLOYMENT HTTP REDIRECT RULES" in legacy_replaced

    conflicting_new_acl = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    acl sd_http_redirect_hosts src 192.0.2.0/24\n",
        "    default_backend mtproxyl_web_backend\n",
    ]
    conflicting_before = "".join(conflicting_new_acl)
    try:
        patch_http_frontend(conflicting_new_acl, ["panel.example.com"], "127.0.0.1", "18080")
    except ValueError as exc:
        assert "already defines sd_http_redirect_hosts" in str(exc)
    else:
        raise AssertionError("new helper ACL shadowed a user-owned ACL")
    assert "".join(conflicting_new_acl) == conflicting_before

    malformed_marker = [
        "frontend mtproxyl_http\n",
        "    bind 0.0.0.0:80\n",
        "    # BEGIN SERVER-DEPLOYMENT HTTP REDIRECT RULES\n",
        "    http-request set-header X-Operator must-survive\n",
        "    # END SERVER-DEPLOYMENT HTTP REDIRECT RULES\n",
        "    default_backend mtproxyl_web_backend\n",
    ]
    malformed_before = "".join(malformed_marker)
    try:
        patch_http_frontend(malformed_marker, [], "127.0.0.1", "18080")
    except ValueError as exc:
        assert "unexpected rule" in str(exc)
    else:
        raise AssertionError("operator-expanded managed block was silently removed")
    assert "".join(malformed_marker) == malformed_before



def main() -> None:
    test_help_localization()
    test_http_redirect_toggle_is_idempotent()
    test_http_redirect_cleanup_preserves_foreign_frontend_ownership()
    test_haproxy_config_error()
    test_missing_mtproto_default_route_is_controlled()
    test_bootstrap_config_error()
    print("HAProxy helper RU/EN CLI localization tests passed.")


if __name__ == "__main__":
    main()
