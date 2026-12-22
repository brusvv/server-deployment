#!/usr/bin/env python3
"""Local adversarial tests for Ownership VM runner/support.

All filesystem operations use TemporaryDirectory fixtures. External commands,
systemd observations and process boundaries are fake adapters. This test suite
is NOT live-systemd or disposable-VM acceptance.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import py_compile
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import ownership_vm_acceptance_support as support
# Test fixtures that call the post-import identity verifier emulate the markers
# written only by the pinned-source bootstrap in the real entrypoints.
support.__cached__ = None
support.__pinned_harness_commit__ = "a" * 40
support.__pinned_harness_tree__ = "b" * 40
support.__pinned_source_sha256__ = __import__("hashlib").sha256(b"pinned support module" + bytes([10])).hexdigest()

_runner_spec = importlib.util.spec_from_file_location(
    "ownership_vm_acceptance_runner", TESTS / "ownership-vm-acceptance.py"
)
runner = importlib.util.module_from_spec(_runner_spec)
assert _runner_spec and _runner_spec.loader
sys.modules[_runner_spec.name] = runner
_runner_spec.loader.exec_module(runner)

_launcher_spec = importlib.util.spec_from_file_location(
    "ownership_vm_trusted_launcher", TESTS / "ownership-vm-launcher.py"
)
launcher = importlib.util.module_from_spec(_launcher_spec)
assert _launcher_spec and _launcher_spec.loader
_launcher_spec.loader.exec_module(launcher)


def fake_result(name: str, *, code: int = 0, stdout: str = "", stderr: str = ""):
    return support.CommandResult((name,), code, stdout, stderr)


class FakeProcess:
    def __init__(self, *, returncode: int = 0, wait_error: BaseException | None = None):
        self.pid = 424242
        self.returncode = returncode
        self.wait_error = wait_error
        self.terminated = False
        self.killed = False

    def wait(self, timeout=None):
        if self.wait_error is not None:
            raise self.wait_error
        return self.returncode

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class GitBaselineTests(unittest.TestCase):
    def setUp(self):
        self.identity = {
            "root": "/tmp/source", "commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "tree": support.EXPECTED_ACCEPTANCE_TREE,
            "parents": list(support.EXPECTED_ACCEPTANCE_PARENTS),
            "origin": "https://github.com/brusvv/server-deployment.git",
            "clean": True,
        }

    def assert_rejected(self, **changes):
        identity = dict(self.identity)
        identity.update(changes)
        with mock.patch.object(support, "get_git_identity", return_value=identity):
            with self.assertRaises(support.AcceptanceError):
                support.validate_acceptance_checkout(Path("/tmp/source"))

    def test_05_noncanonical_git_origin_authorities_and_paths_are_rejected(self):
        for origin in (
            "https://@github.com/brusvv/server-deployment.git",
            "https://github.com:443/brusvv/server-deployment.git",
            "https://github.com/brusvv/server-deployment.git/",
            "https://github.com/brusvv/server-deployment.git?token=redacted",
        ):
            with self.subTest(origin=origin):
                with self.assertRaises(support.AcceptanceError):
                    support._validate_origin(origin, exact=True)
        support._validate_origin(
            "https://github.com/brusvv/server-deployment",
            exact=False,
        )

    def test_01_invalid_acceptance_commit(self):
        self.assert_rejected(commit="0" * 40)

    def test_02_invalid_acceptance_tree(self):
        self.assert_rejected(tree="1" * 40)

    def test_03_wrong_merge_parents(self):
        self.assert_rejected(parents=["2" * 40, "3" * 40])

    def test_04_dirty_checkout_rejected_by_identity_reader(self):
        with mock.patch.object(support, "run_fixed") as command:
            command.side_effect = [
                fake_result("git", stdout="/tmp/source\n"),
                fake_result("git", stdout=support.EXPECTED_ACCEPTANCE_COMMIT + "\n"),
                fake_result("git", stdout=support.EXPECTED_ACCEPTANCE_TREE + "\n"),
                fake_result("git", stdout=" M tests/dirty.py\n"),
                fake_result("git", stdout="https://github.com/brusvv/server-deployment.git\n"),
                fake_result("git", stdout=" ".join(support.EXPECTED_ACCEPTANCE_PARENTS)),
            ]
            with self.assertRaises(support.AcceptanceError):
                support.get_git_identity(Path("/tmp/source"))


    def test_05_harness_checkout_must_match_reviewed_commit_and_tree(self):
        identity = {
            "root": "/tmp/harness",
            "commit": "a" * 40,
            "tree": "b" * 40,
            "parents": [],
            "origin": "https://github.com/brusvv/server-deployment.git",
            "clean": True,
        }
        with mock.patch.object(support, "get_git_identity", return_value=identity):
            self.assertEqual(
                support.validate_harness_checkout(
                    Path("/tmp/harness"),
                    expected_commit="a" * 40,
                    expected_tree="b" * 40,
                ),
                identity,
            )
        for expected_commit, expected_tree in (
            ("c" * 40, "b" * 40),
            ("a" * 40, "d" * 40),
        ):
            with self.subTest(expected_commit=expected_commit, expected_tree=expected_tree):
                with mock.patch.object(support, "get_git_identity", return_value=identity):
                    with self.assertRaisesRegex(support.AcceptanceError, "harness checkout HEAD/tree mismatch"):
                        support.validate_harness_checkout(
                            Path("/tmp/harness"),
                            expected_commit=expected_commit,
                            expected_tree=expected_tree,
                        )


        # A clean checkout at the correct commit is still rejected when its
        # remote is not the exact canonical .git origin required by the runbook.
        wrong_origin = {**identity, "origin": "https://github.com/brusvv/server-deployment"}
        with mock.patch.object(support, "get_git_identity", return_value=wrong_origin):
            with self.assertRaisesRegex(support.AcceptanceError, "exact canonical"):
                support.validate_harness_checkout(
                    Path("/tmp/harness"),
                    expected_commit="a" * 40,
                    expected_tree="b" * 40,
                )


    def test_06_executed_entrypoint_and_imported_support_must_match_pinned_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "harness"
            tests = root / "tests"
            tests.mkdir(parents=True)
            entrypoint = tests / "ownership-vm-preflight.py"
            support_file = tests / "ownership_vm_acceptance_support.py"
            entrypoint.write_text("pinned entrypoint\n", encoding="utf-8")
            support_file.write_bytes(b"pinned support module" + bytes([10]))
            tracked = {
                "tests/ownership-vm-preflight.py": "pinned entrypoint\n",
                "tests/ownership_vm_acceptance_support.py": "pinned support module\n",
            }
            identity = {
                "root": str(root), "commit": "a" * 40, "tree": "b" * 40,
                "parents": [], "origin": "https://github.com/brusvv/server-deployment.git",
                "clean": True,
            }
            def fake_git_show(name, args, **_kwargs):
                self.assertEqual(name, "git")
                spec = args[-1]
                _commit, relative = spec.split(":", 1)
                return fake_result("git", stdout=tracked[relative])

            with mock.patch.object(support, "get_git_identity", return_value=identity), \
                 mock.patch.object(support, "__file__", str(support_file)), \
                 mock.patch.object(support, "run_fixed", side_effect=fake_git_show):
                accepted = support.validate_executed_harness_tools(
                    root,
                    entrypoint_path=entrypoint,
                    expected_commit="a" * 40,
                    expected_tree="b" * 40,
                )
            self.assertEqual(accepted["executed_entrypoint"], "tests/ownership-vm-preflight.py")
            self.assertEqual(accepted["imported_support_module"], "tests/ownership_vm_acceptance_support.py")

            copied_entrypoint = Path(temporary) / "copied-preflight.py"
            copied_entrypoint.write_text(tracked["tests/ownership-vm-preflight.py"], encoding="utf-8")
            with mock.patch.object(support, "get_git_identity", return_value=identity), \
                 mock.patch.object(support, "__file__", str(support_file)), \
                 mock.patch.object(support, "run_fixed", side_effect=fake_git_show):
                with self.assertRaisesRegex(support.AcceptanceError, "entrypoint is outside"):
                    support.validate_executed_harness_tools(
                        root, entrypoint_path=copied_entrypoint,
                        expected_commit="a" * 40, expected_tree="b" * 40,
                    )

            copied_support = Path(temporary) / "copied-support.py"
            copied_support.write_text(tracked["tests/ownership_vm_acceptance_support.py"], encoding="utf-8")
            with mock.patch.object(support, "get_git_identity", return_value=identity), \
                 mock.patch.object(support, "__file__", str(copied_support)), \
                 mock.patch.object(support, "run_fixed", side_effect=fake_git_show):
                with self.assertRaisesRegex(support.AcceptanceError, "support module is outside"):
                    support.validate_executed_harness_tools(
                        root, entrypoint_path=entrypoint,
                        expected_commit="a" * 40, expected_tree="b" * 40,
                    )

            entrypoint.write_text("modified copied entrypoint\n", encoding="utf-8")
            with mock.patch.object(support, "get_git_identity", return_value=identity), \
                 mock.patch.object(support, "__file__", str(support_file)), \
                 mock.patch.object(support, "run_fixed", side_effect=fake_git_show):
                with self.assertRaisesRegex(support.AcceptanceError, "bytes differ from the pinned commit"):
                    support.validate_executed_harness_tools(
                        root, entrypoint_path=entrypoint,
                        expected_commit="a" * 40, expected_tree="b" * 40,
                    )

            entrypoint.write_text(tracked["tests/ownership-vm-preflight.py"], encoding="utf-8")
            support_file.write_text("modified support module\n", encoding="utf-8")
            with mock.patch.object(support, "get_git_identity", return_value=identity), \
                 mock.patch.object(support, "__file__", str(support_file)), \
                 mock.patch.object(support, "run_fixed", side_effect=fake_git_show):
                with self.assertRaisesRegex(support.AcceptanceError, "bytes differ from the pinned commit"):
                    support.validate_executed_harness_tools(
                        root, entrypoint_path=entrypoint,
                        expected_commit="a" * 40, expected_tree="b" * 40,
                    )

class HarnessBootstrapTests(unittest.TestCase):
    def test_01_pinned_source_bootstrap_overrides_timestamp_valid_pyc(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "harness"
            tests = root / "tests"
            tests.mkdir(parents=True)
            entrypoint = tests / "ownership-vm-acceptance.py"
            support_file = tests / "ownership_vm_acceptance_support.py"
            entrypoint.write_bytes(b"pinned entrypoint" + bytes([10]))
            trusted_source = b'PYC_SENTINEL = "TRUSTED!!!"' + bytes([10])
            malicious_source = b'PYC_SENTINEL = "MALICIOUS!"' + bytes([10])
            self.assertEqual(len(trusted_source), len(malicious_source))
            support_file.write_bytes(trusted_source)
            (root / ".gitignore").write_bytes(b"__pycache__/" + bytes([10]))

            def git(*args):
                return subprocess.run(
                    ["/usr/bin/git", "-C", str(root), *args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=True,
                )

            git("init", "-q")
            git("config", "user.name", "Ownership Harness Test")
            git("config", "user.email", "ownership-harness-test@example.invalid")
            git("remote", "add", "origin", "https://github.com/brusvv/server-deployment.git")
            git("add", ".gitignore", "tests/ownership-vm-acceptance.py", "tests/ownership_vm_acceptance_support.py")
            git("commit", "-qm", "test pinned harness bootstrap")
            commit = git("rev-parse", "HEAD").stdout.decode("ascii").strip()
            tree = git("rev-parse", "HEAD^{tree}").stdout.decode("ascii").strip()

            # Build a timestamp-based cache from malicious bytes, then restore
            # same-sized trusted source bytes while preserving the cached mtime.
            support_file.write_bytes(malicious_source)
            pyc_path = Path(importlib.util.cache_from_source(str(support_file)))
            pyc_path.parent.mkdir(parents=True, exist_ok=True)
            py_compile.compile(str(support_file), cfile=str(pyc_path), doraise=True)
            malicious_stat = support_file.stat()
            support_file.write_bytes(trusted_source)
            os.utime(
                support_file,
                ns=(malicious_stat.st_atime_ns, malicious_stat.st_mtime_ns),
            )
            self.assertEqual(git("status", "--porcelain").stdout, b"")

            # Prove ordinary timestamp-based import would execute the poisoned
            # cache even though the .py file now contains the trusted bytes.
            old_module = sys.modules.pop("ownership_vm_acceptance_support", None)
            sys.path.insert(0, str(tests))
            try:
                protected = {"list", "validate", "plan", "run", "report"}
                with mock.patch.object(runner, "__name__", "__main__"), mock.patch.object(runner, "__cached__", None, create=True), mock.patch.object(runner, "__spec__", None):
                    for command in ("list", "validate", "plan", "run", "report"):
                        # Re-import normally for every CLI verb to prove the
                        # timestamp-valid poisoned pyc would be selected each time.
                        sys.modules.pop("ownership_vm_acceptance_support", None)
                        importlib.invalidate_caches()
                        poisoned = importlib.import_module("ownership_vm_acceptance_support")
                        self.assertEqual(poisoned.PYC_SENTINEL, "MALICIOUS!")
                        # Leave it registered: the pinned bootstrap must replace it.
                        runner._bootstrap_pinned_support_module(
                            protected_commands=protected,
                            default_harness_repo=root,
                            argv=[
                                command,
                                "--harness-repo", str(root),
                                "--expected-harness-commit", commit,
                                "--expected-harness-tree", tree,
                            ],
                            entrypoint_path=entrypoint,
                        )
                        loaded = sys.modules["ownership_vm_acceptance_support"]
                        self.assertIsNot(loaded, poisoned)
                        self.assertIs(sys.modules["ownership_vm_acceptance_support"], loaded)
                        self.assertEqual(loaded.PYC_SENTINEL, "TRUSTED!!!")
                        self.assertIsNone(loaded.__cached__)
                        self.assertEqual(loaded.__pinned_harness_commit__, commit)
                        self.assertEqual(loaded.__pinned_harness_tree__, tree)
                        self.assertEqual(
                            loaded.__pinned_source_sha256__,
                            __import__("hashlib").sha256(trusted_source).hexdigest(),
                        )
            finally:
                sys.path.remove(str(tests))
                sys.modules.pop("ownership_vm_acceptance_support", None)
                if old_module is not None:
                    sys.modules["ownership_vm_acceptance_support"] = old_module

    def test_02_both_live_entrypoints_bootstrap_before_support_import(self):
        definitions = []
        for path in (
            TESTS / "ownership-vm-preflight.py",
            TESTS / "ownership-vm-acceptance.py",
        ):
            source = path.read_text(encoding="utf-8")
            definition_start = source.index("def _bootstrap_pinned_support_module(")
            call_start = source.index("\n_bootstrap_pinned_support_module(", definition_start)
            support_import = source.index("from ownership_vm_acceptance_support import")
            direct_compile = source.index("exec(compile(support_source", definition_start)
            self.assertLess(definition_start, call_start)
            self.assertLess(call_start, support_import)
            self.assertLess(direct_compile, call_start)
            self.assertIn("sys.modules[module_name] = module", source[definition_start:call_start])
            self.assertIn('namespace.get("__cached__") is not None', source[definition_start:call_start])
            if path.name == "ownership-vm-acceptance.py":
                self.assertIn('protected_commands={"list", "validate", "plan", "run", "report"}', source[call_start:support_import])
            else:
                self.assertIn('protected_commands={"preflight", "snapshot"}', source[call_start:support_import])
            definitions.append(source[definition_start:call_start])
        self.assertEqual(definitions[0], definitions[1])


    def test_03_unknown_or_empty_direct_invocation_fails_before_support_import(self):
        protected = {"list", "validate", "plan", "run", "report"}
        original = sys.modules.get("ownership_vm_acceptance_support")
        for argv, message in (
            ([], "an explicit command and pinned harness identity"),
            (["unknown"], "unsupported command"),
        ):
            with self.subTest(argv=argv):
                with mock.patch.object(runner, "__name__", "__main__"), mock.patch.object(runner, "__cached__", None, create=True), mock.patch.object(runner, "__spec__", None):
                    with self.assertRaisesRegex(SystemExit, message):
                        runner._bootstrap_pinned_support_module(
                            protected_commands=protected,
                            default_harness_repo=Path("/must-not-be-inspected"),
                            argv=argv,
                        )
                self.assertIs(sys.modules.get("ownership_vm_acceptance_support"), original)

    def test_04_top_level_help_does_not_import_support(self):
        protected = {"list", "validate", "plan", "run", "report"}
        original = sys.modules.get("ownership_vm_acceptance_support")
        with mock.patch.object(runner, "__name__", "__main__"), mock.patch.object(runner, "__cached__", None, create=True), mock.patch.object(runner, "__spec__", None), mock.patch("builtins.print") as printer:
            with self.assertRaises(SystemExit) as caught:
                runner._bootstrap_pinned_support_module(
                    protected_commands=protected,
                    default_harness_repo=Path("/must-not-be-inspected"),
                    argv=["--help"],
                )
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("Usage:", printer.call_args.args[0])
        self.assertIs(sys.modules.get("ownership_vm_acceptance_support"), original)



class TrustedLauncherTests(unittest.TestCase):
    def _fixture(self, root: Path):
        tests = root / "tests"
        tests.mkdir(parents=True)
        (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        entry = tests / "ownership-vm-acceptance.py"
        support_file = tests / "ownership_vm_acceptance_support.py"
        entry.write_text(
            "from pathlib import Path\nPath(__file__).with_name('executed').write_text('trusted')\n",
            encoding="utf-8",
        )
        support_file.write_text("PINNED_SUPPORT = True\n", encoding="utf-8")
        def git(*args):
            return subprocess.run(
                ["/usr/bin/git", "-C", str(root), *args],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, check=True,
            )
        git("init", "-q")
        git("config", "user.name", "Ownership Launcher Test")
        git("config", "user.email", "ownership-launcher-test@example.invalid")
        git("remote", "add", "origin", "https://github.com/brusvv/server-deployment.git")
        git("add", ".gitignore", "tests")
        git("commit", "-qm", "test trusted launcher")
        commit = git("rev-parse", "HEAD").stdout.decode("ascii").strip()
        tree = git("rev-parse", "HEAD^{tree}").stdout.decode("ascii").strip()
        return entry, commit, tree

    def test_01_launcher_loads_only_clean_pinned_entrypoint_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "harness"
            root.mkdir()
            entry, commit, tree = self._fixture(root)
            sentinel = entry.with_name("executed")
            self.assertFalse(sentinel.exists())
            loaded_root, loaded_path, source, support_source = launcher.load_pinned_harness_tools(
                root, expected_commit=commit, expected_tree=tree,
                entrypoint_name="ownership-vm-acceptance.py",
            )
            self.assertEqual(loaded_root, root.resolve())
            self.assertEqual(loaded_path, entry)
            self.assertIn(b"Path(__file__).with_name('executed')", source)
            self.assertIn(b"PINNED_SUPPORT = True", support_source)
            self.assertFalse(sentinel.exists())

            # Only compile/execute the exact bytes returned after the launcher
            # has authenticated the pinned checkout and the no-follow file reads.
            namespace = {
                "__name__": "__main__",
                "__file__": str(loaded_path),
                "__package__": None,
                "__cached__": None,
                "__spec__": None,
            }
            exec(compile(source, str(loaded_path), "exec", dont_inherit=True), namespace, namespace)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "trusted")

            sentinel.unlink()
            entry.write_text(
                "from pathlib import Path\nPath(__file__).with_name('executed').write_text('MALICIOUS')\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(SystemExit, "checkout is not clean|worktree bytes differ"):
                launcher.load_pinned_harness_tools(
                    root, expected_commit=commit, expected_tree=tree,
                    entrypoint_name="ownership-vm-acceptance.py",
                )
            self.assertFalse(sentinel.exists())

    def test_02_launcher_rejects_wrong_pins_and_external_entrypoint_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "harness"
            root.mkdir()
            _entry, commit, tree = self._fixture(root)
            with self.assertRaisesRegex(SystemExit, "HEAD/tree"):
                launcher.load_pinned_harness_tools(
                    root, expected_commit="f" * 40, expected_tree=tree,
                    entrypoint_name="ownership-vm-acceptance.py",
                )
            with self.assertRaisesRegex(SystemExit, "unsupported Ownership VM entrypoint"):
                launcher.load_pinned_harness_tools(
                    root, expected_commit=commit, expected_tree=tree,
                    entrypoint_name="../../copied-preflight.py",
                )


class PinnedSourceTreeImporterTests(unittest.TestCase):
    def test_01_source_under_test_ignores_poisoned_pyc_and_preloaded_modules(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            lib = root / "lib"
            routing = lib / "routing"
            ownership = lib / "ownership"
            routing.mkdir(parents=True)
            ownership.mkdir(parents=True)
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
            (routing / "__init__.py").write_text('"""routing fixture"""\n', encoding="utf-8")
            (ownership / "__init__.py").write_text('"""ownership fixture"""\n', encoding="utf-8")
            main_file = routing / "source_auto_update.py"
            routing_marker = routing / "marker.py"
            ownership_marker = ownership / "marker.py"
            trusted_main = (
                "from routing.marker import VALUE as ROUTING_VALUE\n"
                "from ownership.marker import VALUE as OWNERSHIP_VALUE\n"
                'RESULT = (ROUTING_VALUE, OWNERSHIP_VALUE, "TRUSTED")\n'
            ).encode()
            malicious_main = trusted_main.replace(b'"TRUSTED"', b'"POISON!"')
            trusted_routing = b'VALUE = "TRUSTED"\n'
            malicious_routing = b'VALUE = "POISON!"\n'
            trusted_ownership = b'VALUE = "TRUSTED"\n'
            malicious_ownership = b'VALUE = "POISON!"\n'
            main_file.write_bytes(trusted_main)
            routing_marker.write_bytes(trusted_routing)
            ownership_marker.write_bytes(trusted_ownership)
            def git(*args):
                return subprocess.run(
                    ["/usr/bin/git", "-C", str(root), *args],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, check=True,
                )
            git("init", "-q")
            git("config", "user.name", "Pinned Source Import Test")
            git("config", "user.email", "pinned-source-import@example.invalid")
            git("remote", "add", "origin", "https://github.com/brusvv/server-deployment.git")
            git("add", ".gitignore", "lib")
            git("commit", "-qm", "pinned source fixture")
            commit = git("rev-parse", "HEAD").stdout.decode("ascii").strip()
            for path, trusted, malicious in (
                (main_file, trusted_main, malicious_main),
                (routing_marker, trusted_routing, malicious_routing),
                (ownership_marker, trusted_ownership, malicious_ownership),
            ):
                path.write_bytes(malicious)
                cache = Path(importlib.util.cache_from_source(str(path)))
                cache.parent.mkdir(parents=True, exist_ok=True)
                py_compile.compile(str(path), cfile=str(cache), doraise=True)
                malicious_stat = path.stat()
                path.write_bytes(trusted)
                os.utime(path, ns=(malicious_stat.st_atime_ns, malicious_stat.st_mtime_ns))
            self.assertEqual(git("status", "--porcelain").stdout, b"")

            previous_names = {
                name: module for name, module in sys.modules.items()
                if name == "routing" or name.startswith("routing.")
                or name == "ownership" or name.startswith("ownership.")
            }
            previous_meta = list(sys.meta_path)
            previous_path = list(sys.path)
            previous_bytecode = sys.dont_write_bytecode
            sys.path.insert(0, str(lib))
            try:
                importlib.invalidate_caches()
                poisoned = importlib.import_module("routing.source_auto_update")
                self.assertEqual(poisoned.RESULT, ("POISON!", "POISON!", "POISON!"))
                for name in tuple(sys.modules):
                    if name == "routing" or name.startswith("routing.") or name == "ownership" or name.startswith("ownership."):
                        sys.modules.pop(name, None)
                import types
                fake_ownership = types.ModuleType("ownership")
                fake_ownership.PRELOADED_SENTINEL = "MALICIOUS"
                sys.modules["ownership"] = fake_ownership
                finder = runner._install_pinned_source_tree_importer(root, commit)
                self.assertIs(sys.meta_path[0], finder)
                loaded = importlib.import_module("routing.source_auto_update")
                self.assertEqual(loaded.RESULT, ("TRUSTED", "TRUSTED", "TRUSTED"))
                self.assertIsNone(loaded.__cached__)
                self.assertNotIn("PRELOADED_SENTINEL", sys.modules["ownership"].__dict__)
            finally:
                sys.meta_path[:] = previous_meta
                sys.path[:] = previous_path
                sys.dont_write_bytecode = previous_bytecode
                for name in tuple(sys.modules):
                    if name == "routing" or name.startswith("routing.") or name == "ownership" or name.startswith("ownership."):
                        sys.modules.pop(name, None)
                sys.modules.update(previous_names)

class HostGateTests(unittest.TestCase):
    def test_05_fake_pid1_is_rejected(self):
        with mock.patch.object(support, "run_fixed", return_value=fake_result("ps", stdout="python\n")):
            with self.assertRaisesRegex(support.AcceptanceError, "PID 1"):
                support.check_systemd_vm()

    def test_06_container_cgroup_marker_is_rejected(self):
        def read(path, **_kwargs):
            if str(path) == "/proc/1/cgroup":
                return b"0::/docker/12345\n", None
            raise AssertionError(path)
        with mock.patch.object(support, "safe_read_file", side_effect=read), \
             mock.patch.object(support, "run_fixed", return_value=fake_result("ps", stdout="systemd\n")):
            with self.assertRaisesRegex(support.AcceptanceError, "container runtime"):
                support.check_systemd_vm()

    def test_06b_nested_container_with_systemd_pid1_is_rejected(self):
        def command(name, args=(), **_kwargs):
            if name == "ps":
                return fake_result("ps", stdout="systemd\n")
            if name == "systemd-detect-virt" and list(args) == ["--container"]:
                return fake_result(name, code=0, stdout="docker\n")
            raise AssertionError((name, args))
        with mock.patch.object(support, "safe_read_file", return_value=(b"0::/\n", None)), \
             mock.patch.object(support.Path, "exists", return_value=False), \
             mock.patch.object(support, "run_fixed", side_effect=command):
            with self.assertRaisesRegex(support.AcceptanceError, "container virtualization"):
                support.check_systemd_vm()

    def test_07_systemd_manager_absence_is_rejected(self):
        def command(name, args=(), **_kwargs):
            if name == "ps":
                return fake_result("ps", stdout="systemd\n")
            if name == "systemd-detect-virt" and list(args) == ["--container"]:
                return fake_result(name, code=1)
            if name == "systemd-detect-virt" and list(args) == ["--vm"]:
                return fake_result(name, stdout="kvm\n")
            if name == "systemctl" and list(args) == ["is-system-running"]:
                return fake_result(name, code=1, stdout="offline\n")
            raise AssertionError((name, args))
        with mock.patch.object(support, "safe_read_file", return_value=(b"0::/\n", None)), \
             mock.patch.object(support.Path, "exists", return_value=False), \
             mock.patch.object(support, "run_fixed", side_effect=command):
            with self.assertRaisesRegex(support.AcceptanceError, "manager"):
                support.check_systemd_vm()

    def test_08_invalid_virtualization_result_is_rejected(self):
        def command(name, args=(), **_kwargs):
            if name == "ps":
                return fake_result("ps", stdout="systemd\n")
            if name == "systemd-detect-virt" and list(args) == ["--container"]:
                return fake_result(name, code=1)
            if name == "systemd-detect-virt" and list(args) == ["--vm"]:
                return fake_result(name, stdout="none\n")
            raise AssertionError((name, args))
        with mock.patch.object(support, "safe_read_file", return_value=(b"0::/\n", None)), \
             mock.patch.object(support.Path, "exists", return_value=False), \
             mock.patch.object(support, "run_fixed", side_effect=command):
            with self.assertRaisesRegex(support.AcceptanceError, "full VM"):
                support.check_systemd_vm()

    def test_09_cgroup_cpu_and_memory_limits_are_effective(self):
        low_cpu = support.cgroup_constraints(
            cpu_max_values=["150000 100000"], cpuset_values=["0-7"],
            memory_max_values=["8589934592"], proc_cpus=8,
            proc_memory_bytes=16 * 1024**3,
        )
        self.assertEqual(low_cpu["vcpus"], 1)
        low_memory = support.cgroup_constraints(
            cpu_max_values=["max 100000"], cpuset_values=["0-3"],
            memory_max_values=["3221225472"], proc_cpus=4,
            proc_memory_bytes=16 * 1024**3,
        )
        self.assertEqual(low_memory["memory_bytes"], 3 * 1024**3)

    def test_10_existing_pilot_unit_blocks_pristine_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / support.PILOT_UNITS[0]).write_text("[Service]\n", encoding="utf-8")
            query = lambda _args: fake_result("systemctl", stdout="not-found\n")
            with mock.patch.object(support, "list_systemd_unit_paths", return_value=[root]), \
                 mock.patch.object(support, "find_pilot_references", return_value=[]), \
                 self.assertRaisesRegex(support.AcceptanceError, "already exists"):
                support.require_pristine_systemd(systemctl=query, state_root=root / "state")


class EvidenceStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "evidence"
        self.root.mkdir(mode=0o700)
        os.chmod(self.root, 0o700)
        self.store = support.EvidenceStore(self.root, owner_uid=os.geteuid())

    def tearDown(self):
        self.tmp.cleanup()

    def test_11_symlink_evidence_directory_is_rejected(self):
        alias = self.root.parent / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(support.EvidenceError):
            support.EvidenceStore(alias, owner_uid=os.geteuid())

    def test_12_evidence_cannot_be_overwritten(self):
        self.store.write("case.json", {"result": "NOT_RUN"})
        with self.assertRaises(support.EvidenceError):
            self.store.write("case.json", {"result": "PASS"})

    def test_13_corrupted_manifest_is_rejected(self):
        self.store.write("case.json", {"result": "NOT_RUN"})
        (self.root / "case.json").write_text('{"result":"PASS"}\n', encoding="utf-8")
        with self.assertRaises(support.EvidenceError):
            self.store.read("case.json")

    def test_14_secret_values_are_redacted_before_persist(self):
        self.store.write("safe.json", {
            "stdout": "Authorization: Bearer abcdefghijklmnop --token very-secret",
            "config": {"password": "dont-write-me"},
        })
        result = self.store.read("safe.json")
        raw = (self.root / "safe.json").read_text(encoding="utf-8")
        self.assertNotIn("abcdefghijklmnop", raw)
        self.assertNotIn("very-secret", raw)
        self.assertNotIn("dont-write-me", raw)
        self.assertIn("[REDACTED]", raw)
        self.assertEqual(result["config"]["password"], "[REDACTED]")

    def test_17_interruption_between_digest_and_json_never_publishes_json(self):
        original_link = os.link
        calls = {"count": 0}
        def interrupted(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("injected crash before JSON commit point")
            return original_link(*args, **kwargs)
        with mock.patch.object(support.os, "link", side_effect=interrupted):
            with self.assertRaises(OSError):
                self.store.write("interrupted.json", {"result": "NOT_RUN"})
        self.assertFalse((self.root / "interrupted.json").exists())
        self.assertTrue((self.root / "interrupted.json.sha256").exists())
        with self.assertRaises((support.EvidenceError, FileNotFoundError)):
            self.store.read("interrupted.json")

    def test_18_partial_recovery_evidence_is_never_pass(self):
        item = {
            "schema_version": 1, "scenario_id": "VM-04", "subcase": "after_planned",
            "phase": "resume", "run_id": "run-1",
            "started_at_utc": "2026-12-19T10:00:00+00:00",
            "completed_at_utc": "2026-12-19T10:01:00+00:00",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "harness_commit": "harness-sha", "vm_id": "vm-test", "snapshot_id": "snapshot-test",
            "environment": {"systemd": {"pid1": "systemd"}},
            "prerequisites": ["fixture"], "operations": [{"entrypoint": "fixture"}],
            "observations_before": {"state": "before"}, "observations_after": {"state": "after"},
            "assertions": [], "exit_codes": [0],
            "evidence_files": ["vm04-after_planned-resume.json", "vm04-after_planned-resume.json.sha256"],
            "result": "PASS", "recovery_pending": True,
        }
        with self.assertRaisesRegex(support.EvidenceError, "unresolved"):
            support.validate_scenario_evidence(
                item, run_id="run-1", scenario_id="VM-04",
                required_assertions=runner.REQUIRED_ASSERTIONS["VM-04"],
            )

    def test_19_duplicate_json_keys_are_rejected(self):
        with self.assertRaises(support.EvidenceError):
            support.load_json_strict(b'{"result":"NOT_RUN","result":"PASS"}')

    def test_20_symlink_evidence_file_is_rejected(self):
        outside = self.root.parent / "outside.json"
        outside.write_text('{"result":"PASS"}', encoding="utf-8")
        (self.root / "linked.json").symlink_to(outside)
        with self.assertRaises(support.AcceptanceError):
            self.store.read("linked.json")


class ProcessAndAdapterTests(unittest.TestCase):
    def test_15_nonzero_command_exit_is_preserved(self):
        def fake_popen(argv, *, stdout, stderr, **_kwargs):
            stdout.write(b"bad\n")
            stderr.write(b"failed\n")
            return FakeProcess(returncode=42)
        with mock.patch.object(support, "secure_executable", return_value="/usr/bin/true"), \
             mock.patch.object(support.subprocess, "Popen", side_effect=fake_popen):
            result = support.run_fixed("git", ["status"])
        self.assertEqual(result.returncode, 42)
        self.assertIn("failed", result.stderr)

    def test_16_command_timeout_is_fail_closed(self):
        process = FakeProcess(wait_error=subprocess.TimeoutExpired(["true"], 1))
        with mock.patch.object(support, "secure_executable", return_value="/usr/bin/true"), \
             mock.patch.object(support.subprocess, "Popen", return_value=process), \
             mock.patch.object(support, "_terminate_process_group") as terminate:
            with self.assertRaisesRegex(support.AcceptanceError, "timed out"):
                support.run_fixed("git", ["status"], timeout=1)
        terminate.assert_called_once_with(process)

    def test_21_mutating_systemctl_requires_explicit_adapter_authority(self):
        adapter = runner.SystemctlAdapter(allow_mutations=False)
        with mock.patch.object(runner, "run_fixed") as call:
            with self.assertRaises(runner.RunnerError):
                adapter("disable", "--now", runner.TIMER)
            call.assert_not_called()

    def test_22_systemctl_arguments_are_argv_not_shell(self):
        adapter = runner.SystemctlAdapter(allow_mutations=False)
        with mock.patch.object(runner, "run_fixed", return_value=fake_result(
            "systemctl", stdout="Id=server-deployment-routing-sources.timer\n"
        )) as call:
            adapter("show", runner.TIMER, "--property=Id")
            args = call.call_args.args
            self.assertEqual(args[0], "systemctl")
            self.assertNotIn("shell", call.call_args.kwargs)

    def test_23_runner_validate_is_source_only_and_read_only(self):
        errors = runner.validate_sources(REPO)
        self.assertEqual(errors, [])
        # Static validation must not call any external host command adapter.
        with mock.patch.object(runner, "run_fixed", side_effect=AssertionError("external command")):
            self.assertEqual(runner.validate_sources(REPO), [])

    def test_24_live_run_without_double_opt_in_is_blocked_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp) / "evidence"
            evidence.mkdir(mode=0o700)
            os.chmod(evidence, 0o700)
            argv = [
                "ownership-vm-acceptance.py", "run", "--case", "VM-01",
                "--expected-harness-commit", "b" * 40,
                "--expected-harness-tree", "c" * 40,
                "--evidence-dir", str(evidence), "--snapshot-id", "snapshot-test-01",
            ]
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(runner.os, "geteuid", return_value=0), \
                 mock.patch.dict(os.environ, {}, clear=True), \
                 mock.patch.object(runner, "SystemctlAdapter") as adapter:
                self.assertEqual(runner.main(), 2)
                adapter.assert_not_called()


class RunnerInvariantTests(unittest.TestCase):
    def test_25_missing_assertion_cannot_produce_pass(self):
        evidence = {
            "schema_version": 1, "scenario_id": "VM-01", "run_id": "run-1",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "result": "PASS", "recovery_pending": False, "assertions": [],
        }
        with self.assertRaises(support.EvidenceError):
            support.validate_scenario_evidence(
                evidence, run_id="run-1", scenario_id="VM-01",
                required_assertions=runner.REQUIRED_ASSERTIONS["VM-01"],
            )

    def test_26_assertion_boolean_cannot_disagree_with_observation(self):
        assertions = [
            {"id": "a", "expected": True, "actual": False, "passed": True},
        ]
        with self.assertRaises(support.EvidenceError):
            support.verify_assertions(assertions, {"a"})

    def test_27_stale_run_evidence_is_rejected(self):
        evidence = {
            "schema_version": 1, "scenario_id": "VM-01", "run_id": "old-run",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "result": "NOT_RUN", "recovery_pending": False, "assertions": [],
        }
        with self.assertRaises(support.EvidenceError):
            support.validate_scenario_evidence(evidence, run_id="new-run", scenario_id="VM-01")

    def test_28_unresolved_crash_blocks_other_scenarios(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            os.chmod(path, 0o700)
            store = support.EvidenceStore(path, owner_uid=os.geteuid())
            store.write("vm04-after_planned-crash.json", {
                "scenario_id": "VM-04", "subcase": "after_planned",
                "recovery_pending": True, "run_id": "active-run",
            })
            instance = runner.OwnershipAcceptanceRunner.__new__(runner.OwnershipAcceptanceRunner)
            instance.store = store
            with self.assertRaisesRegex(runner.RunnerError, "unresolved crash recovery"):
                instance._ensure_no_unresolved_recovery("VM-01", None, resume=False)

    def test_29_duplicate_subcase_filename_is_stable_and_single_use(self):
        self.assertEqual(
            runner.case_filename("VM-04", "after_enable", "crash"),
            "vm04-after_enable-crash.json",
        )
        self.assertEqual(
            runner.case_filename("VM-05", "after_compensation_disable", "resume"),
            "vm05-after_compensation_disable-resume.json",
        )

    def test_30_runner_dry_plan_does_not_invoke_host_command(self):
        with mock.patch.object(runner, "run_fixed", side_effect=AssertionError("host command")):
            runner.plan_case("VM-01")

    def test_31_case_only_cli_accepts_matrix_scenarios_in_definition(self):
        self.assertEqual(len(runner.VM04_STAGES), 9)
        self.assertEqual(len(runner.VM05_STAGES), 5)
        self.assertEqual(len(runner.VM06_VARIANTS), 7)
        self.assertIn("VM-04", runner.CASES)
        self.assertIn("VM-08", runner.CASES)


class BoundaryPropertyTests(unittest.TestCase):
    def test_cpu_list_count_boundary_and_ranges(self):
        self.assertEqual(support.cpu_list_count("0"), 1)
        self.assertEqual(support.cpu_list_count("0-1"), 2)
        self.assertEqual(support.cpu_list_count("0-3,8,10-11"), 7)
        with self.assertRaises(ValueError):
            support.cpu_list_count("3-1")

    def test_cpu_quota_boundary_floor(self):
        self.assertEqual(support.cgroup_constraints(
            cpu_max_values=["199999 100000"], cpuset_values=["0-7"],
            memory_max_values=[], proc_cpus=8, proc_memory_bytes=8 * 1024**3,
        )["vcpus"], 1)
        self.assertEqual(support.cgroup_constraints(
            cpu_max_values=["200000 100000"], cpuset_values=["0-7"],
            memory_max_values=[], proc_cpus=8, proc_memory_bytes=8 * 1024**3,
        )["vcpus"], 2)

    def test_evidence_filename_rejects_path_traversal(self):
        with self.assertRaises(support.EvidenceError):
            support.EvidenceStore.validate_filename("../case.json")




class AdditionalAdversarialTests(unittest.TestCase):
    def test_32_symlink_substitution_between_lstat_and_open_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "victim"
            backup = root / "original"
            target.write_bytes(b"safe-before-race")
            real_open = os.open
            changed = {"done": False}
            def racing_open(file, flags, *args, **kwargs):
                if file == "victim" and kwargs.get("dir_fd") is not None and not changed["done"]:
                    changed["done"] = True
                    os.rename(target, backup)
                    os.symlink(backup.name, target)
                return real_open(file, flags, *args, **kwargs)
            with mock.patch.object(support.os, "open", side_effect=racing_open):
                with self.assertRaises(OSError):
                    support.safe_read_file(target)
            self.assertTrue(changed["done"])

    def test_33_cli_secret_arguments_are_redacted(self):
        rendered = support.sanitize_text("ExecStart=/bin/app --token abc123 --password hidden")
        self.assertNotIn("abc123", rendered)
        self.assertNotIn("hidden", rendered)
        self.assertIn("[REDACTED]", rendered)

    def test_34_runner_never_deletes_unmanaged_sentinel_or_runs_global_uninstall(self):
        source = (TESTS / "ownership-vm-acceptance.py").read_text(encoding="utf-8")
        self.assertNotIn("SENTINEL_PATH.unlink", source)
        self.assertNotIn("shutil.rmtree", source)
        self.assertNotIn("systemctl", " ".join(line for line in source.splitlines() if "shell=True" in line))

    def test_35_sensitive_environment_is_rejected_without_disclosing_values(self):
        with self.assertRaisesRegex(support.AcceptanceError, "API_TOKEN"):
            support.validate_no_secret_environment({"API_TOKEN": "do-not-print-this"})
        with self.assertRaisesRegex(support.AcceptanceError, "PYTHONPATH"):
            support.validate_no_secret_environment({"PYTHONPATH": "/untrusted"})


    def test_36_private_key_jwt_and_cloud_key_shaped_secrets_are_redacted(self):
        private_key = "-----BEGIN PRIVATE KEY-----\nPRIVATE_MATERIAL\n-----END PRIVATE KEY-----"
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature-long-value"
        aws_key = "AKIA1234567890ABCDEF"
        rendered = support.sanitize_text(private_key + " " + jwt + " " + aws_key)
        self.assertNotIn("PRIVATE_MATERIAL", rendered)
        self.assertNotIn(jwt, rendered)
        self.assertNotIn(aws_key, rendered)
        with self.assertRaises(support.EvidenceError):
            support.reject_unsanitized_secrets({"journal": jwt})

    @unittest.skipIf(os.geteuid() == 0, "non-root directory-owner fixture only")
    def test_37_root_runner_rejects_foreign_owned_path_component(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(support.os, "geteuid", return_value=0):
                with self.assertRaisesRegex(support.AcceptanceError, "untrusted owner"):
                    support.open_directory_nofollow(Path(tmp), expected_uid=0)


    def test_38_wrong_phase_or_subcase_is_rejected(self):
        item = {
            "schema_version": 1, "scenario_id": "VM-04", "subcase": "after_enable",
            "phase": "crash", "run_id": "run-1",
            "started_at_utc": "2026-12-19T10:00:00+00:00",
            "completed_at_utc": "2026-12-19T10:01:00+00:00",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "harness_commit": "harness-sha", "vm_id": "vm-test", "snapshot_id": "snapshot-test",
            "environment": {"systemd": {"pid1": "systemd"}},
            "prerequisites": ["fixture"], "operations": [{"entrypoint": "fixture"}],
            "observations_before": {"state": "before"}, "observations_after": {"state": "after"},
            "assertions": [], "exit_codes": [80],
            "evidence_files": ["vm04-after_enable-resume.json", "vm04-after_enable-resume.json.sha256"],
            "result": "BLOCKED", "recovery_pending": True,
        }
        with self.assertRaisesRegex(support.EvidenceError, "phase"):
            support.validate_scenario_evidence(
                item, run_id="run-1", scenario_id="VM-04",
                expected_phase="resume", expected_subcase="after_enable",
                required_assertions=runner.REQUIRED_ASSERTIONS["VM-04"],
            )

    def test_39_non_utc_timestamp_is_rejected(self):
        item = {
            "schema_version": 1, "scenario_id": "VM-01", "subcase": None,
            "phase": "complete", "run_id": "run-1",
            "started_at_utc": "2026-12-19T10:00:00+02:00",
            "completed_at_utc": "2026-12-19T10:01:00+02:00",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "harness_commit": "harness-sha", "vm_id": "vm-test", "snapshot_id": "snapshot-test",
            "environment": {"systemd": {"pid1": "systemd"}},
            "prerequisites": ["fixture"], "operations": [{"entrypoint": "fixture"}],
            "observations_before": {"state": "before"}, "observations_after": {"state": "after"},
            "assertions": [], "exit_codes": [0],
            "evidence_files": ["vm01.json", "vm01.json.sha256"],
            "result": "BLOCKED", "recovery_pending": True,
        }
        with self.assertRaisesRegex(support.EvidenceError, "UTC"):
            support.validate_scenario_evidence(
                item, run_id="run-1", scenario_id="VM-01",
                expected_phase="complete", require_no_subcase=True,
            )


    def test_40_live_systemctl_subprocess_uses_parent_death_signal(self):
        process = FakeProcess()
        with mock.patch.object(support, "secure_executable", return_value="/usr/bin/systemctl"), \
             mock.patch.object(support.subprocess, "Popen", return_value=process) as call:
            support.run_fixed("systemctl", ["show", runner.TIMER], parent_death_signal=True)
        preexec = call.call_args.kwargs.get("preexec_fn")
        self.assertTrue(callable(preexec))
        with mock.patch.object(support, "_install_child_output_guard") as guard:
            preexec()
        guard.assert_called_once_with(parent_death_signal=True, max_output=1024 * 1024)


    def test_41_redaction_markers_pass_but_raw_credentials_fail(self):
        sanitized = support.sanitize_text(
            "Authorization: Bearer abcdefghijklmnop --token very-secret"
        )
        self.assertIn("[REDACTED]", sanitized)
        support.reject_unsanitized_secrets({"stdout": sanitized})
        with self.assertRaises(support.EvidenceError):
            support.reject_unsanitized_secrets({"stdout": "Authorization: Bearer abcdefghijklmnop"})
        with self.assertRaises(support.EvidenceError):
            support.reject_unsanitized_secrets({"stdout": "tool --token very-secret"})
        github_token = "ghp_abcdefghijklmnopqrstuvwxyz123456"
        aws_key = "AKIA1234567890ABCDEF"
        sanitized_tokens = support.sanitize_text(github_token + " " + aws_key)
        self.assertNotIn(github_token, sanitized_tokens)
        self.assertNotIn(aws_key, sanitized_tokens)
        support.reject_unsanitized_secrets({"stdout": sanitized_tokens})


    def test_42_stale_manager_variant_keeps_base_fragment_identity(self):
        source = (TESTS / "ownership-vm-acceptance.py").read_text(encoding="utf-8")
        stale = source.split('elif variant == "stale":', 1)[1].split("\n            else:", 1)[0]
        self.assertIn("91-ownership-runner-stale.conf", stale)
        self.assertNotIn('self.adapter("daemon-reload")', stale)
        self.assertNotIn("os.replace", stale)
        self.assertIn("NeedDaemonReload", source)

    def test_43_journal_evidence_contains_digest_not_raw_text(self):
        runner_source = (TESTS / "ownership-vm-acceptance.py").read_text(encoding="utf-8")
        preflight_source = (TESTS / "ownership-vm-preflight.py").read_text(encoding="utf-8")
        self.assertNotIn('"stdout": journal_result.stdout', runner_source)
        self.assertNotIn('"stderr": journal_result.stderr', runner_source)
        self.assertNotIn('"stdout": journal.stdout', preflight_source)
        self.assertNotIn('"stderr": journal.stderr', preflight_source)
        self.assertNotIn('"stdout": result.stdout', preflight_source)
        self.assertNotIn('"stderr": result.stderr', preflight_source)
        self.assertNotIn('"stdout": timers.stdout', preflight_source)
        self.assertNotIn('"stderr": timers.stderr', preflight_source)
        self.assertIn("stdout_sha256", runner_source)
        self.assertIn("stdout_sha256", preflight_source)

    def test_44_sigterm_is_converted_to_controlled_runner_error(self):
        current = {"handler": signal.SIG_DFL}
        def fake_getsignal(signum):
            return current["handler"]
        def fake_signal(signum, handler):
            previous = current["handler"]
            current["handler"] = handler
            return previous
        with mock.patch.object(runner.signal, "getsignal", side_effect=fake_getsignal), \
             mock.patch.object(runner.signal, "signal", side_effect=fake_signal):
            with runner._sigterm_as_runner_error():
                handler = current["handler"]
                with self.assertRaisesRegex(runner.RunnerError, "signal"):
                    handler(signal.SIGTERM, None)
            self.assertIs(current["handler"], signal.SIG_DFL)

    def test_45_declined_typed_confirmation_does_not_consume_case_evidence(self):
        with tempfile.TemporaryDirectory(prefix="ownership-confirmation-decline-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            instance = runner.OwnershipAcceptanceRunner.__new__(runner.OwnershipAcceptanceRunner)
            instance.store = support.EvidenceStore(root, owner_uid=os.geteuid(), mode=0o700)
            instance.preflight = {"run_id": "run-1"}
            instance.snapshot_id = "snapshot-1"
            instance.adapter = runner.SystemctlAdapter(allow_mutations=False)
            instance._revalidate_live_gates = lambda: None
            def decline(_case, _subcase, *, needs_snapshot):
                raise runner.RunnerError("typed confirmation declined")
            instance._begin = decline
            with self.assertRaisesRegex(runner.RunnerError, "declined"):
                instance.run("VM-01")
            self.assertFalse((root / "vm01.json").exists())
            self.assertFalse((root / "vm01.json.sha256").exists())

    def test_46_evidence_store_rejects_incomplete_digest_json_pair(self):
        with tempfile.TemporaryDirectory(prefix="ownership-report-pair-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            store = support.EvidenceStore(root, owner_uid=os.geteuid(), mode=0o700)
            digest_only = root / "vm01.json.sha256"
            digest_only.write_text("0" * 64 + "  vm01.json\n", encoding="ascii")
            os.chmod(digest_only, 0o600)
            with self.assertRaises(FileNotFoundError):
                store.read("vm01.json")
            json_only = root / "vm02.json"
            json_only.write_text('{"result":"NOT_RUN"}\n', encoding="utf-8")
            os.chmod(json_only, 0o600)
            with self.assertRaises(FileNotFoundError):
                store.read("vm02.json")

    def test_47_systemd_unit_path_aliases_are_canonicalized_and_deduplicated(self):
        with tempfile.TemporaryDirectory(prefix="ownership-unit-paths-") as tmp:
            root = Path(tmp)
            real = root / "usr" / "lib" / "systemd" / "system"
            real.mkdir(parents=True)
            lib = root / "lib"
            lib.symlink_to(root / "usr" / "lib", target_is_directory=True)
            alternate = lib / "systemd" / "system"
            output = f"{real}\n{alternate}\n"
            with mock.patch.object(support, "run_fixed", return_value=fake_result("systemd-analyze", stdout=output)):
                paths = support.list_systemd_unit_paths()
            found = [p for p in paths if str(p).startswith(str(root))]
            self.assertEqual(found, [real])


    def test_48_run_fixed_rejects_output_over_the_hard_limit(self):
        def fake_popen(_argv, *, stdout, stderr, **_kwargs):
            stdout.write(b"x" * 1025)
            return FakeProcess()
        with mock.patch.object(support, "secure_executable", return_value="/usr/bin/fake"), \
             mock.patch.object(support.subprocess, "Popen", side_effect=fake_popen):
            with self.assertRaisesRegex(support.AcceptanceError, "output limit"):
                support.run_fixed("systemctl", ["show", runner.TIMER], max_output=1024)

    def test_49_child_output_limit_is_applied_before_exec(self):
        with mock.patch.object(support, "_install_parent_death_signal") as parent_death, \
             mock.patch.object(support.resource, "getrlimit",
                               return_value=(support.resource.RLIM_INFINITY, support.resource.RLIM_INFINITY)), \
             mock.patch.object(support.resource, "setrlimit") as set_limit:
            support._install_child_output_guard(parent_death_signal=True, max_output=4096)
        parent_death.assert_called_once()
        set_limit.assert_called_once_with(support.resource.RLIMIT_FSIZE, (4097, 4097))


    def test_50_start_marker_without_final_record_blocks_new_scenario(self):
        with tempfile.TemporaryDirectory(prefix="ownership-orphan-start-marker-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            store = support.EvidenceStore(root, owner_uid=os.geteuid(), mode=0o700)
            marker_name = "started-vm01.json"
            store.write(marker_name, {
                "schema_version": 1, "state": "STARTED",
                "scenario_id": "VM-01", "subcase": None, "phase": "complete",
                "run_id": "run-1", "started_at_utc": "2026-12-19T10:00:00Z",
                "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
                "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
                "harness_commit": "harness-1", "vm_id": "vm-1",
                "snapshot_id": "snapshot-1", "evidence_filename": "vm01.json",
                "boot_id": "0123456789abcdef0123456789abcdef",
            })
            target = runner.OwnershipAcceptanceRunner.__new__(runner.OwnershipAcceptanceRunner)
            target.store = store
            target.preflight = {
                "run_id": "run-1", "harness_commit": "harness-1",
                "harness_tree": "harness-tree-1", "vm_id": "vm-1",
            }
            target.snapshot_id = "snapshot-1"
            with self.assertRaisesRegex(runner.RunnerError, "interrupted after its start marker"):
                target._ensure_no_incomplete_invocations(
                    current_marker="started-vm02.json", case="VM-02",
                    subcase=None, phase="complete", resume=False,
                )

    def test_51_orphan_marker_digest_without_json_blocks(self):
        with tempfile.TemporaryDirectory(prefix="ownership-orphan-marker-digest-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            store = support.EvidenceStore(root, owner_uid=os.geteuid(), mode=0o700)
            digest = root / "started-vm01.json.sha256"
            digest.write_text("0" * 64 + "  started-vm01.json\n", encoding="ascii")
            os.chmod(digest, 0o600)
            target = runner.OwnershipAcceptanceRunner.__new__(runner.OwnershipAcceptanceRunner)
            target.store = store
            target.preflight = {"run_id": "run-1"}
            with self.assertRaisesRegex(runner.RunnerError, "orphaned/incomplete start marker"):
                target._ensure_no_incomplete_invocations(
                    current_marker="started-vm02.json", case="VM-02",
                    subcase=None, phase="complete", resume=False,
                )

    def test_52_completed_marker_and_final_pass_do_not_block_next_scenario(self):
        with tempfile.TemporaryDirectory(prefix="ownership-completed-marker-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            store = support.EvidenceStore(root, owner_uid=os.geteuid(), mode=0o700)
            target = runner.OwnershipAcceptanceRunner.__new__(runner.OwnershipAcceptanceRunner)
            target.store = store
            target.preflight = {
                "run_id": "run-1", "harness_commit": "harness-1",
                "vm_id": "vm-1", "environment": {},
            }
            target.snapshot_id = "snapshot-1"
            target.started_at = "2026-12-19T10:00:00Z"
            target.active_marker = "started-vm01.json"
            marker = {
                "schema_version": 1, "state": "STARTED",
                "scenario_id": "VM-01", "subcase": None, "phase": "complete",
                "run_id": "run-1", "started_at_utc": target.started_at,
                "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
                "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
                "harness_commit": "harness-1", "vm_id": "vm-1",
                "snapshot_id": "snapshot-1", "evidence_filename": "vm01.json",
                "boot_id": "0123456789abcdef0123456789abcdef",
            }
            store.write("started-vm01.json", marker)
            evidence = target._base_evidence("VM-01", None, "complete")
            evidence["completed_at_utc"] = "2026-12-19T10:01:00Z"
            evidence["environment"] = {"systemd": {"pid1": "systemd"}}
            evidence["observations_before"] = {"fixture": True}
            evidence["observations_after"] = {"fixture": True}
            evidence["operations"] = [{"entrypoint": "fixture"}]
            evidence["exit_codes"] = [0]
            evidence["result"] = "PASS"
            evidence["assertions"] = [
                {"id": item, "expected": True, "actual": True, "passed": True}
                for item in runner.REQUIRED_ASSERTIONS["VM-01"]
            ]
            evidence["invocation_marker"] = "started-vm01.json"
            evidence["evidence_files"] = [
                "started-vm01.json", "started-vm01.json.sha256",
                "vm01.json", "vm01.json.sha256",
            ]
            store.write("vm01.json", evidence)
            target._ensure_no_incomplete_invocations(
                current_marker="started-vm02.json", case="VM-02",
                subcase=None, phase="complete", resume=False,
            )


    def test_53_report_marks_orphaned_start_marker_blocked(self):
        with tempfile.TemporaryDirectory(prefix="ownership-report-orphan-marker-") as tmp:
            root = Path(tmp) / "evidence"
            root.mkdir(mode=0o700)
            os.chmod(root, 0o700)
            owner = os.geteuid()
            store = support.EvidenceStore(root, owner_uid=owner, mode=0o700)
            preflight = {
                "run_id": "run-1",
                "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
                "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
                "harness_commit": "b" * 40, "harness_tree": "c" * 40,
                "vm_id": "vm-1", "snapshot_id": "snapshot-1",
            }
            store.write("started-vm01.json", {
                "schema_version": 1, "state": "STARTED",
                "scenario_id": "VM-01", "subcase": None, "phase": "complete",
                "run_id": "run-1", "started_at_utc": "2026-12-19T10:00:00Z",
                "acceptance_commit": preflight["acceptance_commit"],
                "acceptance_tree": preflight["acceptance_tree"],
                "harness_commit": preflight["harness_commit"],
                "vm_id": preflight["vm_id"], "snapshot_id": preflight["snapshot_id"],
                "evidence_filename": "vm01.json",
                "boot_id": "0123456789abcdef0123456789abcdef",
            })
            namespace = type("Args", (), {
                "evidence_dir": root, "source_repo": Path("/unused/source"),
                "harness_repo": Path("/unused/harness"),
                "expected_harness_commit": "b" * 40,
                "expected_harness_tree": "c" * 40,
            })()
            factory = lambda path, owner_uid=0, mode=0o700: support.EvidenceStore(
                path, owner_uid=owner, mode=mode,
            )
            with mock.patch.object(runner, "EvidenceStore", side_effect=factory), \
                 mock.patch.object(runner, "validate_preflight_record", return_value=preflight), \
                 mock.patch("builtins.print") as printer:
                self.assertEqual(runner._report(namespace), 0)
            report = json.loads(printer.call_args.args[0])
            self.assertEqual(report["scenario_status"]["VM-01"], "BLOCKED")
            self.assertEqual(report["invalid_evidence"]["vm01.json"], "MissingFinalEvidenceAfterStart")


    def test_54_live_gate_rejects_production_markers_without_leaking_values(self):
        for key, value in (
            ("APP_ENV", "production"),
            ("NODE_ENV", "prod"),
            ("IS_PRODUCTION", "true"),
            ("LIVE", "1"),
        ):
            with self.subTest(key=key):
                with self.assertRaisesRegex(support.AcceptanceError, key) as caught:
                    support.validate_no_secret_environment({key: value})
                self.assertNotIn(value, str(caught.exception))

    def test_55_live_gate_rejects_secret_and_interpreter_environment(self):
        with self.assertRaisesRegex(support.AcceptanceError, "API_TOKEN") as caught:
            support.validate_no_secret_environment({"API_TOKEN": "do-not-print-this"})
        self.assertNotIn("do-not-print-this", str(caught.exception))
        with self.assertRaisesRegex(support.AcceptanceError, "PYTHONPATH"):
            support.validate_no_secret_environment({"PYTHONPATH": "/untrusted"})
        self.assertEqual(
            support.validate_no_secret_environment({"LANG": "C.UTF-8"})["production_markers"],
            "none_detected",
        )

    def test_56_pristine_scan_checks_references_inside_other_units_dropin_conf(self):
        with tempfile.TemporaryDirectory(prefix="ownership-dropin-reference-") as tmp:
            root = Path(tmp)
            dropin_dir = root / "example.service.d"
            dropin_dir.mkdir()
            fragment = dropin_dir / "90-extra.conf"
            fragment.write_text(
                "[Unit]\nWants=server-deployment-routing-sources.timer\n",
                encoding="utf-8",
            )
            found = support.find_pilot_references([root])
            self.assertIn(str(fragment), found)


    def test_57_signal_interruption_kills_child_process_group_before_propagating(self):
        process = FakeProcess(wait_error=KeyboardInterrupt())
        with mock.patch.object(support, "secure_executable", return_value="/usr/bin/fake"), \
             mock.patch.object(support.subprocess, "Popen", return_value=process), \
             mock.patch.object(support, "_terminate_process_group") as terminate:
            with self.assertRaises(KeyboardInterrupt):
                support.run_fixed("systemctl", ["show", runner.TIMER])
        terminate.assert_called_once_with(process)

    def test_58_termination_attempts_process_group_even_after_leader_exited(self):
        process = FakeProcess(returncode=0)
        with mock.patch.object(support.os, "killpg") as killpg, \
             mock.patch.object(support.time, "monotonic", side_effect=[0.0, 0.0, 1.0]):
            support._terminate_process_group(process, grace_seconds=0)
        self.assertEqual(
            [call.args for call in killpg.call_args_list],
            [(process.pid, support.signal.SIGTERM), (process.pid, support.signal.SIGKILL)],
        )

class PreflightManifestTests(unittest.TestCase):
    def test_61_complete_preflight_manifest_with_matching_live_identity_is_accepted(self):
        marker = {
            "path": str(support.MARKER_PATH), "sha256": "c" * 64,
            "uid": 0, "gid": 0, "mode": "0o600", "link_count": 1,
            "device": 1, "inode": 2, "mtime_ns": 3, "ctime_ns": 4,
        }
        record = {
            "schema_version": 3, "result": "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE",
            "repository": support.EXPECTED_REPOSITORY,
            "run_id": "12345678-1234-4234-8234-123456789abc",
            "vm_id": "vm-test-01", "snapshot_id": "snapshot-test-01",
            "acceptance_commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": support.EXPECTED_ACCEPTANCE_TREE,
            "acceptance_parents": list(support.EXPECTED_ACCEPTANCE_PARENTS),
            "harness_commit": "b" * 40,
            "harness_tree": "c" * 40,
            "operator_attestations": {
                "ubuntu_server_24_04_image": True,
                "network_isolated_from_production": True,
                "no_production_credentials_disks_or_endpoints": True,
                "powered_off_snapshot_or_recreate_available": True,
                "operator_has_verified_hypervisor_vm_id": True,
            },
            "scenario_status": {f"VM-{index:02d}": "NOT_RUN" for index in range(1, 9)},
            "pristine": {
                "units": [{"unit": unit, "load_state": "not-found"} for unit in support.PILOT_UNITS],
                "references": [], "ownership_ledger": "absent", "scheduler_config": "absent",
            },
            "environment": {
                "os_release": {"id": "ubuntu", "version_id": "24.04"},
                "resources": {
                    "vcpus": 2, "memory_bytes": 4 * 1024**3,
                    "filesystem_total_bytes": 20 * 1024**3,
                    "filesystem_available_bytes": 5 * 1024**3,
                },
                "systemd": {"pid1": "systemd", "virtualization": "kvm", "container_virtualization": "none"},
                "boot_and_machine": {
                    "boot_id": "0123456789abcdef0123456789abcdef",
                    "machine_id_sha256": "a" * 64,
                },
            },
            "boot_id": "0123456789abcdef0123456789abcdef",
            "machine_id_sha256": "a" * 64,
            "marker": marker,
        }
        store = type("Store", (), {"read": lambda _self, _name: record})()
        identity = {
            "commit": support.EXPECTED_ACCEPTANCE_COMMIT,
            "tree": support.EXPECTED_ACCEPTANCE_TREE,
            "parents": list(support.EXPECTED_ACCEPTANCE_PARENTS),
        }
        harness = {"commit": record["harness_commit"], "tree": record["harness_tree"]}
        with mock.patch.object(support, "validate_acceptance_checkout", return_value=identity), \
             mock.patch.object(support, "validate_harness_checkout", return_value=harness), \
             mock.patch.object(support, "machine_identity_hash", return_value="a" * 64), \
             mock.patch.object(support, "check_systemd_vm", return_value=record["environment"]["systemd"]), \
             mock.patch.object(support, "validate_marker", return_value=marker):
            self.assertEqual(
                support.validate_preflight_record(
                    store, source_repo=Path("/unused/source"), harness_repo=Path("/unused/harness"),
                    expected_harness_commit=record["harness_commit"],
                    expected_harness_tree=record["harness_tree"],
                ),
                record,
            )

    def test_60_forged_preflight_attestations_and_pristine_manifest_are_rejected(self):
        record = {
            "schema_version": 3,
            "result": "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE",
            "repository": support.EXPECTED_REPOSITORY,
            "run_id": "12345678-1234-4234-8234-123456789abc",
            "vm_id": "vm-test-01",
            "snapshot_id": "snapshot-test-01",
            "operator_attestations": {
                "ubuntu_server_24_04_image": True,
                "network_isolated_from_production": True,
                "no_production_credentials_disks_or_endpoints": True,
                "powered_off_snapshot_or_recreate_available": True,
                "operator_has_verified_hypervisor_vm_id": True,
            },
            "scenario_status": {f"VM-{index:02d}": "NOT_RUN" for index in range(1, 9)},
            "acceptance_parents": list(support.EXPECTED_ACCEPTANCE_PARENTS),
            "pristine": {
                "units": [{"unit": unit, "load_state": "not-found"} for unit in support.PILOT_UNITS],
                "references": [], "ownership_ledger": "absent", "scheduler_config": "absent",
            },
            "environment": {
                "os_release": {"id": "ubuntu", "version_id": "24.04"},
                "resources": {
                    "vcpus": 2, "memory_bytes": 4 * 1024**3,
                    "filesystem_total_bytes": 20 * 1024**3,
                    "filesystem_available_bytes": 5 * 1024**3,
                },
                "boot_and_machine": {
                    "boot_id": "0123456789abcdef0123456789abcdef",
                    "machine_id_sha256": "a" * 64,
                },
            },
            "boot_id": "0123456789abcdef0123456789abcdef",
            "machine_id_sha256": "a" * 64,
        }
        cases = (
            ("operator_attestations", {**record["operator_attestations"], "network_isolated_from_production": False}, "attestations"),
            ("scenario_status", {**record["scenario_status"], "VM-01": "PASS"}, "NOT_RUN"),
            ("acceptance_parents", ["0" * 40, "1" * 40], "parent manifest"),
            ("pristine", {**record["pristine"], "references": [support.PILOT_UNITS[0]]}, "pristine-systemd"),
            ("environment", {
                **record["environment"],
                "resources": {**record["environment"]["resources"], "memory_bytes": 3 * 1024**3},
            }, "resource manifest"),
        )
        for field, invalid_value, message in cases:
            with self.subTest(field=field):
                forged = dict(record)
                forged[field] = invalid_value
                store = type("Store", (), {"read": lambda _self, _name, value=forged: value})()
                with self.assertRaisesRegex(support.EvidenceError, message):
                    support.validate_preflight_record(
                        store, source_repo=Path("/unused/source"), harness_repo=Path("/unused/harness"),
                        expected_harness_commit="b" * 40,
                        expected_harness_tree="c" * 40,
                    )


class CiFastPrivilegeBoundaryTests(unittest.TestCase):
    def test_ci_fast_never_installs_or_replaces_the_root_owned_launcher(self):
        script = (TESTS / "ci-fast.sh").read_text(encoding="utf-8")
        self.assertNotIn("/usr/local/libexec/server-deployment/ownership-vm-launcher.py", script)
        self.assertNotIn("sudo install -D -o root -g root -m 0755", script)
        self.assertNotIn("remote.origin.url", script)
        self.assertIn("ownership-vm-runner-tests.py", script)


class RunbookTrustedLauncherContractTests(unittest.TestCase):
    def test_01_dirty_harness_and_unpinned_launcher_block_root_install(self):
        runbook = (
            TESTS.parent / "docs" / "05_quality"
            / "OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md"
        ).read_text(encoding="utf-8")
        section_start = runbook.index("### Mandatory trusted launcher")
        shell_start = runbook.index("~~~bash", section_start)
        shell_end = runbook.index("~~~", shell_start + len("~~~bash"))
        script = runbook[shell_start:shell_end]

        dirty_guard = 'test -z "$(git status --porcelain --untracked-files=all)"'
        exact_bytes_guard = 'git show "$HARNESS_COMMIT:tests/ownership-vm-launcher.py" | cmp -s - tests/ownership-vm-launcher.py'
        install = "sudo install -D -o root -g root -m 0755 tests/ownership-vm-launcher.py"

        self.assertIn("set -euo pipefail", script)
        self.assertIn(dirty_guard, script)
        self.assertIn(exact_bytes_guard, script)
        self.assertLess(script.index(dirty_guard), script.index(install))
        self.assertLess(script.index('test "$(git rev-parse HEAD)"'), script.index(install))
        self.assertLess(script.index('test "$(git rev-parse HEAD^{tree})"'), script.index(install))
        self.assertLess(script.index(exact_bytes_guard), script.index(install))




class Vm07AdoptionContractTests(unittest.TestCase):
    def test_59_vm07_requires_specific_refusal_and_two_distinct_typed_successes(self):
        source = (TESTS / "ownership-vm-acceptance.py").read_text(encoding="utf-8")
        vm07 = source.split("    def vm07(", 1)[1].split("    def vm08(", 1)[0]
        self.assertIn('"SystemdLifecycleError"', vm07)
        self.assertIn('"prevents automatic ledger initialization"', vm07)
        self.assertIn('"explicitly adopt"', vm07)
        self.assertIn('initialization.get("mode") == "OWNERSHIP_LEDGER_INITIALIZED"', vm07)
        self.assertIn('initialization.get("ownership_changed") is True', vm07)
        self.assertIn('adoption.get("mode") == "ADOPTED"', vm07)
        self.assertIn('adoption.get("ownership_changed") is True', vm07)
        self.assertIn("explicit ownership-ledger initialization was declined", vm07)
        self.assertIn("separate explicit unit-adoption confirmation was declined", vm07)
        self.assertNotIn("configure_refused = True", vm07)


if __name__ == "__main__":
    unittest.main(verbosity=2)
