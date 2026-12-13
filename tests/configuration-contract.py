#!/usr/bin/env python3
"""Unit tests for strict settings schema, secure I/O and safe Bash export."""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib.configuration.cli import EXPORTS, export_env
from lib.configuration.loader import load_settings
from lib.configuration.schema import ConfigurationError, validate_settings
from lib.configuration.writer import save_settings


def expect_error(callback, fragment: str) -> None:
    try:
        callback()
    except ConfigurationError as exc:
        assert fragment in str(exc), (fragment, str(exc))
    else:
        raise AssertionError(f"expected ConfigurationError containing {fragment!r}")


def write_secure(path: Path, payload: str) -> None:
    path.write_text(payload, encoding="utf-8")
    path.chmod(0o600)


def main() -> None:
    defaults = validate_settings({"schema_version": 1})
    assert defaults["ingress"]["provider"] == "MTPROXYL_MANAGED"
    assert defaults["services"]["xray_listener_required"] is True
    assert defaults["backup"]["source_directory"] == defaults["backup"]["directory"]
    assert defaults["cascade"]["shadowsocks_bridge"] == {"enabled": False, "port": 9999}
    assert defaults["domains"]["http_redirect"] == {"mode": "disabled", "domains": []}

    # Native JSON types are strict: booleans are not accepted as integers.
    expect_error(lambda: validate_settings({"schema_version": 1, "network": {"public_http_port": "80"}}), "must be an integer")
    expect_error(lambda: validate_settings({"schema_version": 1, "network": {"public_http_port": True}}), "must be an integer")
    expect_error(lambda: validate_settings({"schema_version": 1, "cascade": {"shadowsocks_bridge": {"port": 2222}}}), "must not be 2222")
    expect_error(lambda: validate_settings({"schema_version": 1, "legacy": {}}), "unknown key")
    expect_error(lambda: validate_settings({"schema_version": 1, "services": {"api_token": "do-not-store"}}), "secret-like")
    expect_error(lambda: validate_settings({"schema_version": 1, "domains": {"panel": "Panel.Example.com"}}), "lowercase ASCII")
    expect_error(lambda: validate_settings({"schema_version": 1, "services": {"remnawave_dir": "/opt/../etc"}}), "parent traversal")
    expect_error(lambda: validate_settings({"schema_version": 1, "warp_masque": {"panel_api_url": "https://panel.example.com:99999"}}), "malformed")
    expect_error(lambda: validate_settings({"schema_version": 1, "services": {"xray_proxy_protocol": {"send_proxy": True}}}), "receiver acceptance")
    expect_error(lambda: validate_settings({"schema_version": 1, "domains": {"http_redirect": {"mode": "allowlist"}}}), "requires at least one domain")
    expect_error(lambda: validate_settings({"schema_version": 1, "domains": {"http_redirect": {"mode": "all", "domains": ["example.com"]}}}), "only valid in allowlist")
    expect_error(lambda: validate_settings({"schema_version": 1, "ingress": {"provider": "AUTO"}}), "MTPROXYL_MANAGED or EXTERNAL_HAPROXY")

    external = validate_settings({
        "schema_version": 1,
        "ingress": {"provider": "EXTERNAL_HAPROXY"},
        "services": {"xray_proxy_protocol": {"send_proxy": True, "receiver_confirmed": True}},
        "domains": {
            "panel": "panel.example.com",
            "remnawave_sni": ["panel.example.com", "sub.example.com"],
            "http_redirect": {"mode": "allowlist", "domains": ["panel.example.com"]},
        },
    })
    assert external["ingress"]["provider"] == "EXTERNAL_HAPROXY"
    assert external["services"]["xray_proxy_protocol"]["send_proxy"] is True

    with tempfile.TemporaryDirectory(prefix="settings-contract-") as tmp:
        folder = Path(tmp)
        settings_path = folder / "settings.json"

        save_settings(settings_path, {"schema_version": 1})
        assert stat.S_IMODE(settings_path.stat().st_mode) == 0o600
        loaded = load_settings(settings_path)
        assert loaded == defaults

        # Writer is atomic and refuses to replace a symlink.
        link_target = folder / "outside.json"
        write_secure(link_target, json.dumps({"schema_version": 1}))
        link = folder / "linked-settings.json"
        link.symlink_to(link_target)
        expect_error(lambda: save_settings(link, {"schema_version": 1}), "regular, non-symlink")
        expect_error(lambda: load_settings(link), "regular, non-symlink")

        duplicate = folder / "duplicate.json"
        write_secure(duplicate, '{"schema_version":1,"schema_version":1}')
        expect_error(lambda: load_settings(duplicate), "duplicate JSON key")

        invalid = folder / "invalid.json"
        write_secure(invalid, '{"schema_version":1,"unknown":true}')
        expect_error(lambda: load_settings(invalid), "unknown key")

        exposed = folder / "exposed.json"
        write_secure(exposed, '{"schema_version":1}')
        exposed.chmod(0o644)
        expect_error(lambda: load_settings(exposed), "permissions")

        # Parent-directory symlinks and writable directories are rejected.
        real_dir = folder / "real-config-dir"
        real_dir.mkdir(mode=0o700)
        linked_dir = folder / "linked-config-dir"
        linked_dir.symlink_to(real_dir, target_is_directory=True)
        expect_error(lambda: load_settings(linked_dir / "settings.json"), "symlink components")
        expect_error(lambda: save_settings(linked_dir / "settings.json", {"schema_version": 1}), "symlink components")

        unsafe_dir = folder / "unsafe-config-dir"
        unsafe_dir.mkdir(mode=0o700)
        unsafe_file = unsafe_dir / "settings.json"
        write_secure(unsafe_file, '{"schema_version":1}')
        unsafe_dir.chmod(0o777)
        expect_error(lambda: load_settings(unsafe_file), "group/world writable")
        expect_error(lambda: save_settings(unsafe_file, {"schema_version": 1}), "group/world writable")

        malformed = folder / "malformed.json"
        write_secure(malformed, '{"schema_version": NaN}')
        expect_error(lambda: load_settings(malformed), "non-standard JSON constant")

        # A custom backup directory becomes the default source directory.
        custom_backup = folder / "custom-backups"
        custom = save_settings(settings_path, {
            "schema_version": 1,
            "backup": {"directory": str(custom_backup)},
        })
        assert custom["backup"]["source_directory"] == str(custom_backup)
        assert load_settings(settings_path)["backup"]["source_directory"] == str(custom_backup)

    with tempfile.TemporaryDirectory(prefix="settings-adapter-") as tmp:
        fake_root = Path(tmp)
        (fake_root / "config").mkdir(mode=0o755)
        (fake_root / "lib").mkdir(mode=0o755)
        shutil.copytree(ROOT / "lib" / "configuration", fake_root / "lib" / "configuration")
        shutil.copy2(ROOT / "lib" / "configuration.sh", fake_root / "lib" / "configuration.sh")
        adapter_config = fake_root / "config" / "settings.json"
        save_settings(adapter_config, {
            "schema_version": 1,
            "cascade": {"shadowsocks_bridge": {"enabled": True, "port": 10001}},
            "domains": {
                "http_redirect": {"mode": "allowlist", "domains": ["panel.example.com", "sub.example.com"]},
            },
        })
        env = os.environ.copy()
        env["SD_ROOT"] = str(fake_root)
        adapter = fake_root / "lib" / "configuration.sh"
        command = (
            'set -e; source "$1"; sd_configuration_load; '
            'printf "%s|%s|%s|%s|%s" "$PUBLIC_HTTP_PORT" "$SS_BRIDGE_ENABLED" '
            '"$INGRESS_PROVIDER" "$HTTP_REDIRECT_DOMAINS" "$MTProxyL_DIR"'
        )
        result = subprocess.run(
            ["bash", "-c", command, "configuration-adapter-test", str(adapter)],
            text=True, capture_output=True, check=False, env=env,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout == "80|1|MTPROXYL_MANAGED|panel.example.com,sub.example.com|/opt/mtproxyl", result.stdout

        write_secure(adapter_config, '{"schema_version":1,"bad":true}')
        failed = subprocess.run(
            ["bash", "-c", command, "configuration-adapter-test", str(adapter)],
            text=True, capture_output=True, check=False, env=env,
        )
        assert failed.returncode != 0
        assert failed.stdout == "", failed.stdout
        assert "canonical settings could not be loaded" in failed.stderr

    # Every active legacy env key has exactly one safe export mapping.
    legacy_keys = set()
    for relative in (
        "config/ports.env",
        "config/services.env",
        "config/domains.env.example",
        "config/warp-masque.env.example",
    ):
        for line in (ROOT / relative).read_text(encoding="utf-8").splitlines():
            match = re.match(r"^([A-Za-z][A-Za-z0-9_]*)=", line)
            if match:
                legacy_keys.add(match.group(1))
    orphaned = {"SELFSTEAL_HOST", "SS_BRIDGE_BIND", "SS_BRIDGE_NETWORK", "SS_BRIDGE_METHOD"}
    new_fields = {
        "INGRESS_PROVIDER",
        "EXTERNAL_HAPROXY_PACKAGE",
        "EXTERNAL_HAPROXY_BIN",
        "EXTERNAL_HAPROXY_CONFIG",
        "EXTERNAL_HAPROXY_SERVICE",
        "WARP_MASQUE_ENABLED",
    }
    exported_keys = set(EXPORTS) | {"HTTP_REDIRECT_DOMAINS"}
    assert len(legacy_keys) == 61, len(legacy_keys)
    assert legacy_keys - orphaned == exported_keys - new_fields
    assert exported_keys - (legacy_keys - orphaned) == new_fields

    records = {}
    for line in export_env(defaults).splitlines():
        key, encoded = line.split("\t", 1)
        records[key] = base64.b64decode(encoded).decode("utf-8")
    assert records["PUBLIC_HTTP_PORT"] == "80"
    assert records["MTProxyL_DIR"] == "/opt/mtproxyl"
    assert records["XRAY_LISTENER_REQUIRED"] == "1"
    assert records["SS_BRIDGE_ENABLED"] == "0"
    assert records["HTTP_REDIRECT_DOMAINS"] == ""
    assert records["INGRESS_PROVIDER"] == "MTPROXYL_MANAGED"
    assert records["EXTERNAL_HAPROXY_SERVICE"] == "haproxy.service"
    assert "SELFSTEAL_HOST" not in records
    assert "SS_BRIDGE_BIND" not in records
    assert "SS_BRIDGE_NETWORK" not in records
    assert "SS_BRIDGE_METHOD" not in records
    assert "SD_REMNAWAVE_API_STATE_FILE" not in records

    print("Configuration contract tests passed.")


if __name__ == "__main__":
    main()
