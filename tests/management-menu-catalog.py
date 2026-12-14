#!/usr/bin/env python3
"""Ensure every management TUI action has an explicit safety/catalog entry."""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
CATALOG = ROOT / "config" / "management-menu-actions.json"
MENU = ROOT / "installer" / "manage.sh"
REGISTRY = ROOT / "config" / "management-actions.json"


def main() -> None:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    menu_files = [MENU, *sorted((ROOT / "installer" / "management" / "menus").glob("*.sh"))]
    menu_source = "\n".join(path.read_text(encoding="utf-8") for path in menu_files)
    registry = json.loads(REGISTRY.read_text(encoding="utf-8"))

    assert catalog.get("schema_version") == 1
    actions = catalog.get("actions")
    assert isinstance(actions, list) and actions

    entries: dict[str, dict] = {}
    action_contracts: dict[str, tuple] = {}
    for entry in actions:
        key = entry.get("menu_key")
        assert isinstance(key, str) and re.fullmatch(r"manage_[a-z0-9_]+", key), key
        assert key not in entries, f"duplicate menu key: {key}"
        entries[key] = entry

        action_id = entry.get("action_id")
        assert isinstance(action_id, str) and re.fullmatch(r"[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+", action_id), action_id
        safety = entry.get("safety_class")
        assert safety in {"read_only", "mutating", "destructive"}, (key, safety)
        implementation = entry.get("implementation")
        assert implementation in {"shared_dispatcher", "legacy_direct"}, (key, implementation)
        expected_cli_exposure = "exposed" if implementation == "shared_dispatcher" and safety == "read_only" else "not_exposed"
        assert entry.get("cli_exposure") == expected_cli_exposure, key
        assert entry.get("plan_required") is (safety != "read_only"), key
        assert entry.get("confirmation_required") is (safety != "read_only"), key
        assert isinstance(entry.get("ownership_gate"), str) and entry["ownership_gate"], key

        contract = (entry.get("domain"), safety, implementation)
        previous = action_contracts.setdefault(action_id, contract)
        assert previous == contract, f"inconsistent metadata for action ID {action_id}"

    actual = set(re.findall(r'manage_run\s+"\$\(_menu_t\s+([a-zA-Z0-9_]+)\)"', menu_source))
    expected = set(entries)
    missing = actual - expected
    stale = expected - actual
    assert not missing, f"management TUI actions missing from catalog: {sorted(missing)}"
    assert not stale, f"catalog entries no longer used by TUI: {sorted(stale)}"

    dispatched = {a["id"] for a in registry["actions"]}
    for entry in actions:
        if entry["implementation"] == "shared_dispatcher":
            assert entry["action_id"] in dispatched, entry["menu_key"]
        else:
            assert entry["action_id"] not in dispatched, (
                f"{entry['menu_key']} marked legacy but shares dispatcher ID"
            )

    print(f"Management menu action catalog passed: {len(actions)} callsite labels, {len(action_contracts)} stable action IDs.")


if __name__ == "__main__":
    main()
