#!/usr/bin/env python3
"""Repository-wide dependency rules for lib/, checked statically.

Importing ``a.b.c`` also executes packages ``a`` and ``a.b``; the graph
includes those edges, so an eager ``__init__`` cannot hide a dependency.
Dynamic imports (importlib, spec_from_file_location) are not visible here.
"""
import ast
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"

# Ratchet: the only modules still allowed to form a cycle through deferred
# (function-level) imports. Shrink this set; never add to it.
DEFERRED_CYCLE = {
    "routing.client_protection",
    "routing.client_whitelist_actions",
    "routing.client_whitelist_lifecycle",
    "routing.protection_manager",
    "routing.whitelist.api",
}


def module_paths():
    return {
        ".".join(p.relative_to(LIB).with_suffix("").parts).removesuffix(".__init__"): p
        for p in LIB.rglob("*.py")
    }


def parents(name):
    parts = name.split(".")
    return {".".join(parts[:i]) for i in range(1, len(parts))}


def import_nodes(tree, deferred):
    pending = [n for n in tree.body if not (
        isinstance(n, ast.If) and ast.unparse(n.test) == "__name__ == '__main__'")]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
        if deferred or not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            pending.extend(ast.iter_child_nodes(node))


def build_graph(deferred):
    paths = module_paths()
    graph = {}
    for name, path in paths.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        found = set()
        for node in import_nodes(ast.parse(path.read_text(encoding="utf-8")), deferred):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
                continue
            base = node.module or ""
            if node.level:
                prefix = package.split(".")[: len(package.split(".")) - node.level + 1]
                base = ".".join(prefix + ([base] if base else []))
            for alias in node.names:
                target = f"{base}.{alias.name}"
                found.add(target if target in paths else base)
        found &= set(paths)
        found |= {p for target in found for p in parents(target)
                  if p in paths and p not in parents(name)}
        graph[name] = found - {name}
    return graph


def cyclic(graph):
    def reaches_itself(start):
        seen, pending = set(), [start]
        while pending:
            for target in graph[pending.pop()]:
                if target == start:
                    return True
                if target not in seen:
                    seen.add(target)
                    pending.append(target)
        return False
    return {name for name in graph if reaches_itself(name)}


class DependencyRules(unittest.TestCase):
    def test_no_load_time_cycles(self):
        self.assertEqual(cyclic(build_graph(deferred=False)), set())

    def test_deferred_cycles_only_shrink(self):
        self.assertEqual(cyclic(build_graph(deferred=True)), DEFERRED_CYCLE)

    def test_libraries_do_not_import_command_line_modules(self):
        offenders = {
            (name, target)
            for name, targets in build_graph(deferred=True).items()
            for target in targets
            if target.rpartition(".")[2].endswith("cli")
        }
        self.assertEqual(offenders, set())


if __name__ == "__main__":
    unittest.main()
