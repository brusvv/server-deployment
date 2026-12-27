#!/usr/bin/env python3
"""Repository-wide dependency and publication rules for lib/.

Each allowlist is a ratchet: it records what exists today. Remove entries when
the code is fixed; adding one needs a reason in review.
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"

# Cycle edges hidden in function bodies (Client Whitelist, protected subsystem).
LAZY_UPWARD_EDGES = {
    ("routing.client_whitelist_actions", "routing.client_protection"),
    ("routing.client_whitelist_actions", "routing.client_whitelist_lifecycle"),
    ("routing.client_whitelist_actions", "routing.protection_manager"),
    ("routing.client_whitelist_actions", "routing.whitelist.api"),
    ("routing.client_whitelist_lifecycle", "routing.client_protection"),
    ("routing.whitelist.api", "routing.client_whitelist_actions"),
    ("routing.whitelist.api", "routing.client_whitelist_lifecycle"),
}

# Modules that may open network connections through urllib.
NETWORK_MODULES = {
    "remnawave_api",          # the only Panel transport
    "oci_image_resolver",     # container registries
    "routing.geoip_provider", # GeoIP release downloads
    "warp_masque",            # Cloudflare registration; Panel calls delegate
}

# Publishers that rename or link without syncing a directory in the same function.
UNSYNCED_PUBLISHERS = {
    # geoip_fs exposes fsync_directory separately; the cache transaction calls it.
    ("routing.geoip_fs", "replace"),
    # Known debt: the pending-candidate directory rename is not fsynced.
    ("routing.source_auto_update", "run_update"),
}


def module_name(path: Path) -> str:
    return ".".join(path.relative_to(LIB).with_suffix("").parts).removesuffix(".__init__")


PATHS = {module_name(p): p for p in LIB.rglob("*.py")}
TREES = {name: ast.parse(path.read_text(encoding="utf-8")) for name, path in PATHS.items()}


def imports(name: str):
    """Yield (imported name, inside a function) outside script-only guards."""
    def walk(node, lazy):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and ast.unparse(child.test) == "__name__ == '__main__'":
                continue
            if isinstance(child, ast.Import):
                for alias in child.names:
                    yield alias.name, lazy
            elif isinstance(child, ast.ImportFrom):
                base = child.module or ""
                if child.level:
                    parts = name.split(".")
                    if PATHS[name].name != "__init__.py":
                        parts = parts[:-1]
                    parts = parts[: len(parts) - child.level + 1]
                    base = ".".join(parts + ([base] if base else []))
                for alias in child.names:
                    target = f"{base}.{alias.name}"
                    yield (target if target in PATHS else base), lazy
            yield from walk(child, lazy or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)))
    yield from walk(TREES[name], False)


def graph(include_lazy: bool) -> dict[str, set[str]]:
    return {
        name: {t for t, lazy in imports(name)
               if t in PATHS and t != name and (include_lazy or not lazy)}
        for name in PATHS
    }


def reaches(edges, start, goal) -> bool:
    seen, pending = set(), [start]
    while pending:
        for target in edges[pending.pop()]:
            if target == goal:
                return True
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return False


class ArchitectureRules(unittest.TestCase):
    def test_module_level_imports_are_acyclic(self):
        edges = graph(include_lazy=False)
        self.assertEqual([n for n in edges if reaches(edges, n, n)], [])

    def test_no_new_lazy_cycle_edges(self):
        edges = graph(include_lazy=True)
        eager = graph(include_lazy=False)
        hidden = {
            (source, target)
            for source in edges for target in edges[source] - eager[source]
            if reaches(edges, target, source)
        }
        self.assertEqual(hidden - LAZY_UPWARD_EDGES, set(), "new hidden cycle")
        self.assertEqual(LAZY_UPWARD_EDGES - hidden, set(), "remove fixed edges from the list")

    def test_durable_fs_is_a_leaf(self):
        roots = {t.split(".")[0] for t, _lazy in imports("durable_fs")}
        self.assertLessEqual(roots, set(sys.stdlib_module_names) | {"__future__"})

    def test_network_access_stays_in_adapters(self):
        def opens_network(tree):
            names = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names += [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names += [f"{node.module}.{alias.name}" for alias in node.names]
            return any(
                n.split(".")[0] in {"http", "requests"} or n.startswith("urllib.request")
                for n in names
            )

        users = {name for name, tree in TREES.items() if opens_network(tree)}
        self.assertEqual(users - NETWORK_MODULES, set(), "use an existing adapter")
        self.assertEqual(NETWORK_MODULES - users, set(), "remove stale entries")

    def test_publishers_sync_their_directory(self):
        unsynced = set()
        for name, tree in TREES.items():
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                calls = [c for c in ast.walk(node) if isinstance(c, ast.Call)]
                names = [ast.unparse(c.func) for c in calls]
                if not {"os.replace", "os.rename", "os.link"} & set(names):
                    continue
                synced = any(
                    "fsync_dir" in n or "fsync_parent" in n or n.endswith("sync_directory")
                    for n in names
                ) or any(
                    n == "os.fsync" and c.args and isinstance(c.args[0], ast.Name)
                    and c.args[0].id in {"directory_fd", "parent_fd", "dir_fd"}
                    for n, c in zip(names, calls)
                )
                if not synced:
                    unsynced.add((name, node.name))
        self.assertEqual(unsynced - UNSYNCED_PUBLISHERS, set(), "use durable_fs")
        self.assertEqual(UNSYNCED_PUBLISHERS - unsynced, set(), "remove fixed entries")


if __name__ == "__main__":
    unittest.main()
