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


def main() -> None:
    test_help_localization()
    test_haproxy_config_error()
    test_bootstrap_config_error()
    print("HAProxy helper RU/EN CLI localization tests passed.")


if __name__ == "__main__":
    main()
