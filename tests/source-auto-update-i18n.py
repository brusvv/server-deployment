#!/usr/bin/env python3
"""Localization contract tests for the source auto-update CLI."""
from __future__ import annotations

import os
import sys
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
print("Routing source auto-update localization tests passed.")
