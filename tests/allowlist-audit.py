#!/usr/bin/env python3
"""Local fixtures for the Server Guard ALLOW audit and decision store."""
from __future__ import annotations

import io
import os
from pathlib import Path
import stat
import sys
import tempfile
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import allowlist_decisions
from routing import allowlist_audit
from routing import dns_preflight


def _source(path: Path) -> None:
    suffixes = ("ru", "su", "xn--p1ai", "moscow", "xn--80adxhks", "tatar", "xn--p1acf", "xn--d1acj3b")
    lines = [
        "schema_version: 1",
        "source:",
        "  file: server_bh.py",
        "  sha256: " + "c" * 64,
        "xray_ru_guard:",
        "  ru_domain_rules:",
        "    - geosite:category-ru",
    ]
    lines.extend("    - domain:" + suffix for suffix in suffixes)
    lines.extend([
        "  allow_domains:",
        "    - alpha.example",
        "    - beta.example",
        "  block_ip_tags:",
        "    - geoip:ru",
        "  legacy_runbook_only_rules:",
        "    - geoip:private",
        "    - bittorrent",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run() -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        state_file = root / "state" / "routing" / "allowlist-decisions.json"
        base = ["alpha.example", "beta.example", "gamma.example"]
        digest = "a" * 64

        assert allowlist_decisions.load_removed_domains(state_file, digest, base) == ()
        assert allowlist_decisions.save_removed_domains(
            state_file, digest, base, ["beta.example"]
        ) == ("beta.example",)
        assert allowlist_decisions.load_removed_domains(state_file, digest, base) == ("beta.example",)
        assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(state_file.parent.stat().st_mode) == 0o700

        # Exact set replacement supports restoring a previously excluded domain.
        allowlist_decisions.save_removed_domains(state_file, digest, base, [])
        assert allowlist_decisions.load_removed_domains(state_file, digest, base) == ()

        try:
            allowlist_decisions.load_removed_domains(state_file, "b" * 64, base)
        except allowlist_decisions.AllowlistDecisionError as exc:
            assert "manifest changed" in str(exc)
        else:
            raise AssertionError("stale manifest decisions must fail closed")

        try:
            allowlist_decisions.save_removed_domains(state_file, digest, base, ["unknown.example"])
        except allowlist_decisions.AllowlistDecisionError as exc:
            assert "absent from the source" in str(exc)
        else:
            raise AssertionError("unknown domain decision must be rejected")

        try:
            allowlist_decisions.save_removed_domains(state_file, digest, base, base)
        except allowlist_decisions.AllowlistDecisionError as exc:
            assert "at least one ALLOW domain" in str(exc)
        else:
            raise AssertionError("removing every ALLOW domain must be rejected")

        symlink_target = root / "target.json"
        symlink_target.write_text("{}", encoding="utf-8")
        symlink_path = root / "symlink.json"
        symlink_path.symlink_to(symlink_target)
        try:
            allowlist_decisions.load_removed_domains(symlink_path, digest, base)
        except allowlist_decisions.AllowlistDecisionError as exc:
            assert "without following links" in str(exc) or "symlink" in str(exc)
        else:
            raise AssertionError("symlink state must be rejected")

        os.chmod(state_file, 0o644)
        try:
            allowlist_decisions.load_removed_domains(state_file, digest, base)
        except allowlist_decisions.AllowlistDecisionError as exc:
            assert "0600" in str(exc)
        else:
            raise AssertionError("non-private state must be rejected")

    # Missing AAAA is not a broken domain when A resolves.
    resolved = dns_preflight.DomainReport(
        "alpha.example", dns_preflight.RESOLVED, dns_preflight.NODATA,
        ("192.0.2.10",), (), dns_preflight.RESOLVED, (),
    )
    assert allowlist_audit._classify(resolved) == "OK"
    no_data = dns_preflight.DomainReport(
        "beta.example", dns_preflight.NODATA, dns_preflight.NODATA,
        (), (), dns_preflight.NODATA, (),
    )
    assert allowlist_audit._classify(no_data) == "NO_ADDRESS"
    missing = dns_preflight.DomainReport(
        "gamma.example", dns_preflight.NXDOMAIN, dns_preflight.NXDOMAIN,
        (), (), dns_preflight.NXDOMAIN, (),
    )
    assert allowlist_audit._classify(missing) == "NXDOMAIN"

    # Interactive removal is staged and only persisted after exact REMOVE.
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        source = root / "server-guard.yaml"
        _source(source)
        state_file = root / "state" / "routing" / "allowlist-decisions.json"
        report = dns_preflight.DomainReport(
            "alpha.example", dns_preflight.NXDOMAIN, dns_preflight.NXDOMAIN,
            (), (), dns_preflight.NXDOMAIN, (),
        )
        healthy = dns_preflight.DomainReport(
            "beta.example", dns_preflight.RESOLVED, dns_preflight.NODATA,
            ("192.0.2.20",), (), dns_preflight.RESOLVED, (),
        )
        answers = iter(["2", "REMOVE"])
        output = io.StringIO()
        with patch.object(allowlist_audit.dns_preflight, "lookup_many",
                          return_value={"alpha.example": report, "beta.example": healthy}), patch.object(
            allowlist_audit, "_print_report"
        ), redirect_stdout(output):
            result = allowlist_audit.audit(
                source, state_file, input_fn=lambda _prompt: next(answers)
            )
        rendered = output.getvalue()
        assert "[Проверка 01/01" in rendered and "[Проверка 02/02" not in rendered
        assert "Прогресс" in rendered and "1/1 (100%)" in rendered
        assert "исключено: 1" in rendered and "оставлено: 1" in rendered
        assert "beta.example" not in rendered  # healthy active domain is hidden from the review queue
        assert "Итог по DNS:" in rendered and "Разрешаются: 1" in rendered
        assert result["saved"] is True
        assert result["removed_domains"] == ["alpha.example"]
        manifest_sha = allowlist_audit.load_guard_source(source, include_removed=True).manifest_sha256
        assert allowlist_decisions.load_removed_domains(
            state_file, manifest_sha, ["alpha.example", "beta.example"]
        ) == ("alpha.example",)

        # The Server Guard loader applies only decisions bound to its default
        # source manifest; custom fixture manifests remain independently testable.
        from routing import server_guard
        previous_source = server_guard.DEFAULT_SOURCE_FILE
        previous_state_dir = server_guard.remnawave_api.DEFAULT_STATE_DIR
        try:
            server_guard.DEFAULT_SOURCE_FILE = source
            server_guard.remnawave_api.DEFAULT_STATE_DIR = root / "state"
            effective = server_guard.load_guard_source(source)
            complete = server_guard.load_guard_source(source, include_removed=True)
            assert complete.allow_domains == ("alpha.example", "beta.example")
            assert effective.allow_domains == ("beta.example",)
            legacy_allow = {
                "type": "field",
                "domain": ["alpha.example", "beta.example"],
                "outboundTag": "DIRECT",
            }
            assert server_guard.is_legacy_or_managed_guard_rule(legacy_allow, effective)
        finally:
            server_guard.DEFAULT_SOURCE_FILE = previous_source
            server_guard.remnawave_api.DEFAULT_STATE_DIR = previous_state_dir

    print("ALLOWLIST AUDIT TESTS PASSED")


if __name__ == "__main__":
    run()
