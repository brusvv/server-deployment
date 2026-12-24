#!/usr/bin/env python3
"""Contract test for the Extended+ shell-to-Python routing CLI boundary."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "modules" / "12-routing-protection.sh"
CLI = ROOT / "lib" / "routing" / "protection_manager.py"

shell = SHELL.read_text(encoding="utf-8")
assert shell.splitlines()[1].strip() == "set -Eeuo pipefail", "routing stage must fail closed"
actions = re.findall(
    r'python3 "\$PROTECTION_MANAGER" ([a-z][a-z0-9-]*)',
    shell,
)
assert actions, "no protection_manager CLI actions found in Extended+ shell stage"

help_result = subprocess.run(
    [sys.executable, str(CLI), "--help"],
    cwd=ROOT,
    text=True,
    capture_output=True,
    check=False,
)
assert help_result.returncode == 0, help_result.stderr
for action in actions:
    assert action in help_result.stdout, (
        f"Extended+ shell invokes unsupported protection_manager action {action!r}"
    )

assert "prepare-dlc-action" in actions, "DLC preparation must use the canonical CLI action"
assert "prepare-dlc " not in shell, "legacy misspelled prepare-dlc invocation remains"

print("Extended+ shell-to-Python CLI contract passed.")
