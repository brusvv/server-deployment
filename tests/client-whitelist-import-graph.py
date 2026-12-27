#!/usr/bin/env python3
"""Import direction, CLI delegation and fingerprint coverage for dlc."""
import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

from routing import protection_manager as pm  # noqa: E402

DLC = "routing.whitelist.dlc"
MANAGER = "routing.protection_manager"


def is_script_guard(node):
    return isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'"


def library_imports():
    """Every routing import, lazy ones included, outside script-only guards."""
    paths = {
        ".".join(p.relative_to(LIB).with_suffix("").parts).removesuffix(".__init__"): p
        for p in (LIB / "routing").rglob("*.py")
    }
    graph = {}
    for name, path in paths.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        tree.body = [node for node in tree.body if not is_script_guard(node)]
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0 or name in paths, name
                base = node.module or ""
                if node.level:
                    parts = name.split(".")
                    if path.name != "__init__.py":
                        parts = parts[:-1]
                    parts = parts[: len(parts) - node.level + 1]
                    base = ".".join(parts + ([node.module] if node.module else []))
                for alias in node.names:
                    target = f"{base}.{alias.name}"
                    found.add(target if target in paths else base)
        graph[name] = (found & set(paths)) - {name}
    return graph


def reachable(graph, start):
    seen, pending = set(), [start]
    while pending:
        for target in graph[pending.pop()]:
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return seen


class ImportGraphTests(unittest.TestCase):
    def test_dlc_reaches_neither_orchestration_nor_itself(self):
        below = reachable(library_imports(), DLC)
        self.assertNotIn(MANAGER, below)
        self.assertNotIn(DLC, below)

    def test_remaining_cycle_does_not_grow(self):
        graph = library_imports()
        cyclic = {name for name in graph if name in reachable(graph, name)}
        self.assertLessEqual(cyclic, {
            MANAGER,
            "routing.client_protection",
            "routing.client_whitelist_actions",
            "routing.client_whitelist_lifecycle",
            "routing.whitelist.api",
        })

    def test_library_import_does_not_load_orchestration(self):
        code = (
            f"import sys; sys.path.insert(0, {str(LIB)!r}); import {DLC}; "
            f"sys.exit({MANAGER!r} in sys.modules)"
        )
        subprocess.run([sys.executable, "-B", "-c", code], check=True)

    def test_apply_delegates_with_lifecycle_off_required(self):
        from routing.whitelist import dlc_cli

        refusal = pm.ProtectionManagerError("lifecycle is not OFF")
        with mock.patch.object(pm, "build_whitelist_artifact", side_effect=refusal) as build, \
             mock.patch("sys.stderr"):
            code = dlc_cli.main(
                ["--repo-dir", "r", "--output", "o", "--ru-zone", "z", "--apply"]
            )
        self.assertEqual(code, 1)
        self.assertIs(build.call_args.kwargs["require_lifecycle_off"], True)

    def test_cli_is_part_of_the_candidate_fingerprint(self):
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manual = {
                key: {"path": key, "sha256": None}
                for key in ("suffix_domains", "exact_domains", "ipv4_cidrs")
            }
            for item in manual.values():
                (root / item["path"]).write_text("", encoding="utf-8")
            manifest = {
                "_source_manifest_path": root / "m",
                "_source_manifest_sha256": None,
                "_source_provider_config_path": root / "p",
                "_source_repository_root": root,
                "client_whitelist": {"_manual_sources": manual},
            }
            expanded = SimpleNamespace(source_metadata={
                "dlc_tag_files": {"t": {"path": root / "t", "sha256": None}},
            })
            record = lambda _list, resource, path, **_kw: seen.__setitem__(resource, Path(path))
            with mock.patch.object(pm, "_add_client_whitelist_observation", record), \
                 mock.patch.dict(os.environ, {"SD_RU_IPV6_ZONE_FILE": str(root / "v6")}):
                pm._client_whitelist_candidate_observations(
                    manifest, expanded, output=root / "out", ru_zone=root / "v4",
                    whitelist_api_state=root / "api", lifecycle_state_file=root / "life",
                    include_generation_config=False,
                )
        self.assertEqual(seen["implementation.durable_fs"], LIB / "durable_fs.py")
        self.assertEqual(seen["implementation.dlc_cli"], LIB / "routing/whitelist/dlc_cli.py")
        self.assertTrue(seen["implementation.dlc_cli"].is_file())


if __name__ == "__main__":
    unittest.main()
