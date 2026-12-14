#!/usr/bin/env python3
"""Localization contract tests for the source auto-update CLI."""
from __future__ import annotations

import io
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import source_auto_update as updater  # noqa: E402

_original_language = os.environ.get("SD_LANGUAGE")
try:
    os.environ["SD_LANGUAGE"] = "ru"
    assert updater._operator_text("Candidate commit: abc", "Кандидат commit: abc") == "Кандидат commit: abc"
    assert updater._operator_text("Type PROMOTE to accept: ", "Введи PROMOTE, чтобы принять обновление: ") == "Введи PROMOTE, чтобы принять обновление: "
    assert updater._operator_text("Type ROLLBACK to restore this backup: ", "Введи ROLLBACK, чтобы восстановить эту резервную копию: ") == "Введи ROLLBACK, чтобы восстановить эту резервную копию: "
    os.environ["SD_LANGUAGE"] = "en"
    assert updater._operator_text("Candidate commit: abc", "Кандидат commit: abc") == "Candidate commit: abc"
    assert updater._operator_text("Type PROMOTE to accept: ", "Введи PROMOTE, чтобы принять обновление: ") == "Type PROMOTE to accept: "
finally:
    if _original_language is None:
        os.environ.pop("SD_LANGUAGE", None)
    else:
        os.environ["SD_LANGUAGE"] = _original_language

report_fixture = {
    "mode": "PREPARED",
    "checked_at": "2026-12-11T00:00:00Z",
    "provider_id": "roscomvpn-geosite",
    "repository": "https://example.invalid/routing",
    "previous_commit": "a" * 40,
    "candidate_commit": "b" * 40,
    "previous_ru_zone_sha256": "c" * 64,
    "candidate_ru_zone_sha256": "d" * 64,
    "previous_ru6_zone_sha256": "e" * 64,
    "candidate_ru6_zone_sha256": "f" * 64,
    "ru6_zone": {"source": "ipverse"},
    "diff": {
        "added_domains_count": 2,
        "removed_domains_count": 1,
        "added_cidrs_count": 1,
        "removed_cidrs_count": 0,
        "added_domains": ["one.example", "two.example"],
        "removed_domains": ["old.example"],
        "added_cidrs": ["203.0.113.0/24"],
        "removed_cidrs": [],
        "review_required": True,
    },
}
os.environ["SD_LANGUAGE"] = "ru"
ru_report = updater.make_report(report_fixture)
assert "Отчёт автообновления источников маршрутизации" in ru_report
assert "Сводка изменений" in ru_report
assert "Требуется ручная проверка" in ru_report
assert "one.example" in ru_report and "b" * 40 in ru_report
os.environ["SD_LANGUAGE"] = "en"
en_report = updater.make_report(report_fixture)
assert "Routing source auto-update report" in en_report
assert "Change summary" in en_report
assert "Manual review required" in en_report
assert "one.example" in en_report and "b" * 40 in en_report
# The report command is strictly read-only, including missing and unsafe files.
def run_report(report_path: Path):
    stdout, stderr, persisted = io.StringIO(), io.StringIO(), []
    with patch.object(updater, "REPORT", report_path), \
         patch.object(updater, "persist", lambda result: persisted.append(result)), \
         patch.object(sys, "argv", ["source_auto_update.py", "report"]), \
         redirect_stdout(stdout), redirect_stderr(stderr):
        code = updater.main()
    return code, stdout.getvalue(), stderr.getvalue(), persisted


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    missing = root / "missing-report.md"
    code, output, error, persisted = run_report(missing)
    assert code == 0 and '"mode": "NO_REPORT"' in output and not error
    assert not persisted

    report_file = root / "report.md"
    report_file.write_text("# Last update\\n", encoding="utf-8")
    code, output, error, persisted = run_report(report_file)
    assert code == 0 and output == "# Last update\\n" and not error
    assert not persisted

    target = root / "target.md"
    target.write_text("external\\n", encoding="utf-8")
    link = root / "report-link.md"
    link.symlink_to(target)
    code, output, error, persisted = run_report(link)
    assert code == 1 and not output and "symlink" in error.lower()
    assert not persisted

print("Routing source auto-update localization tests passed.")
