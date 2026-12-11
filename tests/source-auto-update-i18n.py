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

print("Routing source auto-update localization tests passed.")
