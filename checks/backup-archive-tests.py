#!/usr/bin/env python3
"""Compatibility entry point; canonical tests live in tests/backup-archive-validation.py."""
from pathlib import Path
import runpy

suite = Path(__file__).resolve().parents[1] / "tests" / "backup-archive-validation.py"
runpy.run_path(str(suite), run_name="__main__")
