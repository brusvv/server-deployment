#!/usr/bin/env python3
"""Contract test for the Extended+ shell-to-Python routing CLI boundary."""
from __future__ import annotations

import ast
import re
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

tree = ast.parse(CLI.read_text(encoding="utf-8"), filename=str(CLI))
choices: set[str] = set()
for node in ast.walk(tree):
    if not isinstance(node, ast.Call):
        continue
    if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_argument":
        continue
    if not node.args or not isinstance(node.args[0], ast.Constant) or node.args[0].value != "action":
        continue
    for keyword in node.keywords:
        if keyword.arg == "choices" and isinstance(keyword.value, (ast.Tuple, ast.List)):
            choices = {
                item.value for item in keyword.value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            }
assert choices, "could not extract canonical action choices from protection_manager argparse"
for action in actions:
    assert action in choices, (
        f"Extended+ shell invokes unsupported protection_manager action {action!r}"
    )

assert "prepare-dlc-action" in actions, "DLC preparation must use the canonical CLI action"
assert "prepare-dlc " not in shell, "legacy misspelled prepare-dlc invocation remains"

print("Extended+ shell-to-Python CLI contract passed.")
