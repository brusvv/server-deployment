#!/usr/bin/env python3
"""Static contract test for the Extended+ shell-to-Python CLI boundary."""
from __future__ import annotations

import ast
import re
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "modules" / "12-routing-protection.sh"
CLI = ROOT / "lib" / "routing" / "protection_manager.py"

shell = SHELL.read_text(encoding="utf-8")
assert shell.splitlines()[1].strip() == "set -Eeuo pipefail", "routing stage must fail closed"
assert "python3 \"$PROTECTION_MANAGER\" prepare-dlc " not in shell, \
    "legacy prepare-dlc action remains"
invocation_lines = [
    line.strip() for line in shell.splitlines()
    if 'python3 "$PROTECTION_MANAGER" ' in line
]
assert invocation_lines, "no protection_manager CLI actions found in Extended+ shell stage"

tree = ast.parse(CLI.read_text(encoding="utf-8"), filename=str(CLI))
choices: set[str] = set()
options: set[str] = set()
for node in ast.walk(tree):
    if not isinstance(node, ast.Call):
        continue
    if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_argument":
        continue
    names = [
        item.value for item in node.args
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    ]
    if not names:
        continue
    if names[0] == "action":
        for keyword in node.keywords:
            if keyword.arg == "choices" and isinstance(keyword.value, (ast.Tuple, ast.List)):
                choices = {
                    item.value for item in keyword.value.elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                }
    options.update(name for name in names if name.startswith("--"))

assert choices, "could not extract canonical action choices from protection_manager argparse"
assert options, "could not extract protection_manager argparse options"

invocations: list[tuple[str, set[str], str]] = []
for line in invocation_lines:
    command = shlex.split(line)
    assert len(command) >= 3, f"malformed shell invocation: {line}"
    action = command[2]
    used_options = {token for token in command[3:] if token.startswith("--")}
    assert action in choices, f"unsupported action {action!r} in: {line}"
    unknown = used_options - options
    assert not unknown, f"unsupported CLI options {sorted(unknown)} in: {line}"
    assert "--ru-zone" in used_options, f"{action} must receive --ru-zone: {line}"
    assert "|| true" not in line, f"{action} failure must not be suppressed: {line}"
    invocations.append((action, used_options, line))

actions = [item[0] for item in invocations]
assert "status" in actions
assert "prepare-dlc-action" in actions
assert "client-source-preview" in actions
assert "client-build" in actions
assert actions.index("prepare-dlc-action") < actions.index("client-source-preview") < actions.index("client-build"), \
    "DLC preparation must complete before source preview and artifact build"

build = next(item for item in invocations if item[0] == "client-build")
assert "--output" in build[1], "client-build must receive the explicit generated artifact path"

for marker, expected in (
    ('python3 "$SERVER_GUARD" preview ', ("--profile-name", "--ru-zone")),
    ('python3 "$NFT_GUARD" preview ', ("--ru-zone",)),
):
    line = next((item.strip() for item in shell.splitlines() if item.strip().startswith(marker)), None)
    assert line is not None, f"missing read-only Preview invocation: {marker}"
    for option in expected:
        assert option in shlex.split(line), f"Preview invocation missing {option}: {line}"

assert "raise SystemExit(main())" in CLI.read_text(encoding="utf-8"), "CLI process must propagate main() exit status"

print("Extended+ shell-to-Python CLI action/argument/order contract passed.")
