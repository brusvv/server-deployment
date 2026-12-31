#!/usr/bin/env python3
"""Recovery state must survive power loss: fsync file, publish, fsync directory."""
from __future__ import annotations

import base64
import errno
import importlib.util
import io
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from pathlib import Path
from unittest import mock

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import durable_fs  # noqa: E402
import remnawave_api  # noqa: E402
from routing import haproxy_xray_inbound, source_provider, subscription_settings  # noqa: E402


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), LIB / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def recorded_syscalls():
    events: list[str] = []
    real = {name: getattr(os, name) for name in ("fsync", "replace", "link")}

    def fsync(fd):
        events.append("dirsync" if stat.S_ISDIR(os.fstat(fd).st_mode) else "filesync")
        real["fsync"](fd)

    def publisher(name):
        def call(*args, **kwargs):
            real[name](*args, **kwargs)
            events.append("publish")
        return call

    with mock.patch.object(os, "fsync", fsync), \
         mock.patch.object(os, "replace", publisher("replace")), \
         mock.patch.object(os, "link", publisher("link")):
        yield events


@contextmanager
def recorded_publication(fail_on=None):
    """Log syncs and renames with their paths; optionally fail one of them."""
    events: list[tuple[str, str]] = []
    real = (durable_fs.sync_file, durable_fs.sync_directory, os.rename)

    def step(kind, path, call):
        if fail_on == (kind, str(path)):
            raise OSError("disk")
        call()
        events.append((kind, str(path)))

    with mock.patch.object(durable_fs, "sync_file",
                           lambda p: step("file", p, lambda: real[0](p))), \
         mock.patch.object(durable_fs, "sync_directory",
                           lambda p: step("dir", p, lambda: real[1](p))), \
         mock.patch.object(os, "rename",
                           lambda a, b: step("rename", b, lambda: real[2](a, b))):
        yield events


class PublicationDurabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        os.chmod(self.root, 0o700)

    def assert_durable(self, events):
        published = events.index("publish")
        self.assertIn("filesync", events[:published], events)
        self.assertIn("dirsync", events[published:], events)

    def test_subscription_settings_backup(self):
        with recorded_syscalls() as events:
            subscription_settings._atomic_private_json(self.root / "backup.json", {"a": 1})
        self.assert_durable(events)

    def test_inbound_state_and_backup(self):
        with recorded_syscalls() as events:
            haproxy_xray_inbound._atomic_json(self.root / "state.json", {"a": 1})
        self.assert_durable(events)
        with recorded_syscalls() as events:
            haproxy_xray_inbound.write_backup(
                self.root, operation="apply", profile_uuid="u", profile_name="n",
                before_config={}, after_config={})
        self.assert_durable(events)

    def test_panel_api_state(self):
        with recorded_syscalls() as events:
            remnawave_api.save_config({"a": 1}, self.root / "api.json")
        self.assert_durable(events)

    def test_staged_provider_config(self):
        with mock.patch.object(source_provider, "validate_provider_document", lambda d: d), \
             recorded_syscalls() as events:
            source_provider.write_provider_config({"a": 1}, path=self.root / "provider.yaml")
        self.assert_durable(events)

    def test_services_env_and_its_backup(self):
        manager = load_script("haproxy_bootstrap_manager")
        env = self.root / "services.env"
        env.write_text("A=1\n", encoding="utf-8")
        os.chmod(env, 0o640)
        with recorded_syscalls() as events:
            backup = manager.make_backup(env)
        self.assertEqual(events, ["filesync", "dirsync"])
        self.assertEqual(backup.read_text(encoding="utf-8"), "A=1\n")
        with recorded_syscalls() as events:
            manager.atomic_write(env, "A=2\n", reference=env)
        self.assert_durable(events)
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o640)

    def test_failed_directory_sync_does_not_leave_new_guard_flags(self):
        manager = load_script("haproxy_bootstrap_manager")
        env = self.root / "services.env"
        original = "".join(f'{key}="0"\n' for key in manager.FLAG_KEYS)
        env.write_text(original, encoding="utf-8")
        real = manager.durable_fs.sync_directory
        calls = []

        def fail_after_publish(path):
            calls.append(path)
            if len(calls) == 2:  # 1: backup, 2: the replaced services.env
                raise OSError("disk")
            real(path)

        with mock.patch.object(manager.durable_fs, "sync_directory", fail_after_publish), \
             self.assertRaises(OSError):
            manager.update_flags(env, True)
        self.assertEqual(env.read_text(encoding="utf-8"), original)

    def guard_env(self, value):
        manager = load_script("haproxy_bootstrap_manager")
        env = self.root / "services.env"
        env.write_text("".join(f'{key}="{value}"\n' for key in manager.FLAG_KEYS), encoding="utf-8")
        os.chmod(env, 0o640)
        return manager, env

    def test_restore_keeps_the_live_file_mode(self):
        manager, env = self.guard_env("0")
        backup = manager.update_flags(env, True)
        manager.restore_backup(env, backup)
        self.assertIn('="0"', env.read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o640)

    def test_flags_that_could_not_be_restored_are_reported(self):
        manager, env = self.guard_env("0")
        real = manager.durable_fs.replace_bytes
        calls = []

        def publish_once_then_fail(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                real(*args, **kwargs)
            raise OSError("disk")

        with mock.patch.object(manager.durable_fs, "replace_bytes", publish_once_then_fail), \
             self.assertRaisesRegex(OSError, "before-haproxy-bootstrap"):
            manager.update_flags(env, True)
        self.assertIn('="1"', env.read_text(encoding="utf-8"))

    def test_failed_disable_does_not_turn_the_guard_flags_back_on(self):
        manager, env = self.guard_env("1")
        real = manager.durable_fs.replace_bytes

        def publish_then_fail(*args, **kwargs):
            real(*args, **kwargs)
            raise OSError("disk")

        with mock.patch.object(manager.durable_fs, "replace_bytes", publish_then_fail), \
             self.assertRaises(OSError):
            manager.update_flags(env, False)
        self.assertNotIn('="1"', env.read_text(encoding="utf-8"))

    def test_compose_secret_and_its_backup(self):
        module = load_script("remnanode-secret")
        compose = self.root / "docker-compose.yml"
        compose.write_text(f"  - SECRET_KEY={module.PLACEHOLDER}\n", encoding="utf-8")
        secret = base64.b64encode(b"x").decode()
        with mock.patch.object(module, "validate_secret_key", lambda _v: None), \
             mock.patch.object(sys, "argv", ["x", str(compose)]), \
             mock.patch.object(sys, "stdin", io.StringIO(secret)), \
             redirect_stdout(io.StringIO()), recorded_syscalls() as events:
            self.assertEqual(module.main(), 0)
        # The backup is durable before the original is replaced.
        self.assertEqual(events, ["filesync", "dirsync", "filesync", "publish", "dirsync"])
        self.assertIn(secret, compose.read_text(encoding="utf-8"))

    def test_failure_before_publication_keeps_the_old_file(self):
        target = self.root / "state"
        target.write_bytes(b"old")
        with mock.patch.object(os, "fsync", side_effect=OSError("disk")), \
             self.assertRaises(OSError):
            durable_fs.replace_bytes(target, b"new")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(os.listdir(self.root), ["state"])

    def test_new_directories_are_synced_into_their_parents(self):
        leaf = self.root / "a" / "b"
        with recorded_publication() as events:
            durable_fs.ensure_directory(leaf, 0o700)
        # The existing anchor first, then each new entry, top-down.
        self.assertEqual(events, [("dir", str(self.root.parent)), ("dir", str(self.root)),
                                  ("dir", str(self.root / "a"))])
        self.assertEqual(stat.S_IMODE(leaf.stat().st_mode), 0o700)
        with recorded_publication() as events:
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual(events, [("dir", str(self.root / "a"))])

    def create_and_die_before_sync(self, path):
        code = (
            "import os, signal, sys\n"
            f"sys.path.insert(0, {str(Path(durable_fs.__file__).parent)!r})\n"
            "import durable_fs\n"
            "real = durable_fs.sync_directory\n"
            "def die_on_new_entry(parent):\n"
            f"    if os.path.isdir({str(path)!r}):\n"
            "        os.kill(os.getpid(), signal.SIGKILL)\n"
            "    real(parent)\n"
            "durable_fs.sync_directory = die_on_new_entry\n"
            f"durable_fs.ensure_directory({str(path)!r}, 0o700)\n"
        )
        result = subprocess.run([sys.executable, "-B", "-c", code])
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.assertTrue(path.is_dir())

    def test_retry_after_sigkill_syncs_the_left_over_entry(self):
        leaf = self.root / "a"
        self.create_and_die_before_sync(leaf)
        with recorded_publication() as events:
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertIn(("dir", str(self.root)), events)

    def test_retry_deeper_than_the_left_over_entry_still_syncs_it(self):
        self.create_and_die_before_sync(self.root / "a")
        with recorded_publication() as events:
            durable_fs.ensure_directory(self.root / "a" / "b", 0o700)
        self.assertEqual(events, [("dir", str(self.root)), ("dir", str(self.root / "a"))])

    def test_second_caller_does_not_rely_on_a_concurrent_creator(self):
        leaf = self.root / "a"
        leaf.mkdir()  # another process created it and has not synced it yet
        with recorded_publication() as events:
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual(events, [("dir", str(self.root))])

    def test_unsyncable_existing_directory_is_reported_and_kept(self):
        leaf = self.root / "a"
        leaf.mkdir()
        (leaf / "data").write_text("keep")
        with recorded_publication(fail_on=("dir", str(self.root))), \
             self.assertRaises(OSError):
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual((leaf / "data").read_text(), "keep")

    @unittest.skipIf(os.geteuid() == 0, "root may open any directory")
    def test_unreadable_parent_is_an_error_not_a_silent_success(self):
        gate = self.root / "gate"
        leaf = gate / "state"
        leaf.mkdir(parents=True)
        (leaf / "data").write_text("keep")
        os.chmod(gate, 0o300)  # search and write, but it cannot be opened
        self.addCleanup(os.chmod, gate, 0o700)
        for target in (leaf, gate / "new"):
            with self.subTest(target=target.name), self.assertRaises(PermissionError):
                durable_fs.ensure_directory(target, 0o700)
        self.assertFalse((gate / "new").exists())
        self.assertEqual((leaf / "data").read_text(), "keep")
        os.chmod(gate, 0o700)
        durable_fs.ensure_directory(leaf, 0o700)

    @contextmanager
    def failing_directory_call(self, call, code, directory):
        """Make ``os.open`` or ``os.fsync`` fail for exactly one directory."""
        real_open, real_fsync = os.open, os.fsync
        inode = os.stat(directory).st_ino

        def fail_open(path, *args, **kwargs):
            if os.fspath(path) == str(directory):
                raise OSError(code, "injected", str(path))
            return real_open(path, *args, **kwargs)

        def fail_fsync(descriptor):
            if os.fstat(descriptor).st_ino == inode:
                raise OSError(code, "injected")
            real_fsync(descriptor)

        replacement = fail_open if call == "open" else fail_fsync
        with mock.patch.object(os, call, replacement):
            yield

    def test_every_sync_error_propagates_and_a_retry_succeeds(self):
        for call in ("open", "fsync"):
            for code in (errno.EACCES, errno.EPERM, errno.EIO):
                with self.subTest(call=call, code=errno.errorcode[code]):
                    base = self.root / f"{call}-{code}"
                    (base / "old").mkdir(parents=True)
                    (base / "old" / "data").write_text("keep")
                    for target in (base / "old", base / "new"):
                        with self.failing_directory_call(call, code, base), \
                             self.assertRaises(OSError) as caught:
                            durable_fs.ensure_directory(target, 0o700)
                        self.assertEqual(caught.exception.errno, code)
                    self.assertFalse((base / "new").exists())
                    self.assertEqual((base / "old" / "data").read_text(), "keep")
                    durable_fs.ensure_directory(base / "new", 0o700)
                    self.assertTrue((base / "new").is_dir())

    def test_partial_tree_is_completed_by_a_retry(self):
        (self.root / "a").mkdir()
        leaf = self.root / "a" / "b" / "c"
        with self.failing_directory_call("fsync", errno.EIO, self.root / "a"), \
             self.assertRaises(OSError):
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual(os.listdir(self.root / "a"), [])
        with recorded_publication() as events:
            durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual(events, [("dir", str(self.root / part))
                                  for part in ("", "a", "a/b")])

    def test_caller_reports_the_failure_and_writes_nothing(self):
        directory = self.root / "backups"
        directory.mkdir(mode=0o700)
        with self.failing_directory_call("fsync", errno.EPERM, self.root), \
             self.assertRaises(subscription_settings.SubscriptionSettingsError):
            subscription_settings._atomic_private_json(directory / "b.json", {"a": 1})
        self.assertEqual(os.listdir(directory), [])
        state = self.root / "api" / "api.json"
        remnawave_api.save_config({"v": 1}, state)
        before = state.read_bytes()
        with self.failing_directory_call("fsync", errno.EACCES, self.root), \
             self.assertRaises(PermissionError):
            remnawave_api.save_config({"v": 2}, state)
        self.assertEqual(state.read_bytes(), before)

    def test_existing_mode_is_left_to_the_caller(self):
        leaf = self.root / "a"
        leaf.mkdir()
        os.chmod(leaf, 0o755)
        durable_fs.ensure_directory(leaf, 0o700)
        self.assertEqual(stat.S_IMODE(leaf.stat().st_mode), 0o755)

    def test_publish_never_destroys_what_is_already_there(self):
        source, target = self.build_tree()
        target.mkdir()
        (target / "previous").write_text("old")
        (self.root / "file").write_text("old")
        os.symlink(target, self.root / "link")
        for occupied in (target, self.root / "file", self.root / "link"):
            with self.assertRaises(OSError):
                durable_fs.publish_directory(source, occupied)
        self.assertEqual((target / "previous").read_text(), "old")
        self.assertEqual((self.root / "file").read_text(), "old")
        self.assertTrue((source / "report.json").is_file())

    def test_unsynced_new_directory_is_removed_for_the_retry(self):
        with recorded_publication(fail_on=("dir", str(self.root))), \
             self.assertRaises(OSError):
            durable_fs.ensure_directory(self.root / "a", 0o700)
        self.assertFalse((self.root / "a").exists())

    def test_concurrently_created_directory_is_never_removed(self):
        leaf = self.root / "a"
        real_mkdir = Path.mkdir

        def lose_the_race(path, *args, **kwargs):
            real_mkdir(path, *args, **kwargs)  # the other process wins
            raise FileExistsError(errno.EEXIST, "exists", str(path))

        with mock.patch.object(Path, "mkdir", lose_the_race), \
             mock.patch.object(Path, "rmdir", autospec=True) as rmdir, \
             recorded_publication(fail_on=("dir", str(self.root))), \
             self.assertRaises(OSError):
            durable_fs.ensure_directory(leaf, 0o700)
        rmdir.assert_not_called()
        self.assertTrue(leaf.is_dir())

    def test_concurrently_created_directory_is_still_synced(self):
        real_mkdir = Path.mkdir

        def lose_the_race(path, *args, **kwargs):
            real_mkdir(path, *args, **kwargs)
            raise FileExistsError(errno.EEXIST, "exists", str(path))

        with mock.patch.object(Path, "mkdir", lose_the_race), \
             recorded_publication() as events:
            durable_fs.ensure_directory(self.root / "a", 0o700)
        self.assertEqual(events, [("dir", str(self.root.parent)), ("dir", str(self.root))])

    def test_ensure_directory_refuses_a_file_in_the_way(self):
        (self.root / "a").write_bytes(b"")
        with self.assertRaises(OSError):
            durable_fs.ensure_directory(self.root / "a", 0o700)

    def build_tree(self):
        source = self.root / "work" / "candidate"
        (source / "checkout" / "data").mkdir(parents=True)
        (source / "report.json").write_text("{}", encoding="utf-8")
        (source / "checkout" / "data" / "list").write_text("x", encoding="utf-8")
        os.symlink("data/list", source / "checkout" / "link")
        (self.root / "pending").mkdir()
        return source, self.root / "pending" / "source-update"

    def test_directory_contents_are_durable_before_the_rename(self):
        source, target = self.build_tree()
        with recorded_publication() as events:
            durable_fs.publish_directory(source, target)
        published = events.index(("rename", str(target)))
        self.assertCountEqual(events[:published], [
            ("file", str(source / "report.json")),
            ("file", str(source / "checkout" / "data" / "list")),
            ("dir", str(source / "checkout" / "data")),
            ("dir", str(source / "checkout")),
            ("dir", str(source)),
        ])
        self.assertEqual(events[published - 1], ("dir", str(source)))
        self.assertEqual(events[published + 1:],
                         [("dir", str(target.parent)), ("dir", str(source.parent))])

    def test_unsynced_content_is_never_published(self):
        source, target = self.build_tree()
        failing = ("file", str(source / "checkout" / "data" / "list"))
        with recorded_publication(fail_on=failing), self.assertRaises(OSError):
            durable_fs.publish_directory(source, target)
        self.assertFalse(target.exists())

    def test_failed_parent_sync_is_reported_and_the_tree_is_complete(self):
        source, target = self.build_tree()
        with recorded_publication(fail_on=("dir", str(target.parent))), \
             self.assertRaises(OSError):
            durable_fs.publish_directory(source, target)
        self.assertEqual((target / "checkout" / "data" / "list").read_text(), "x")

    def publish_with_failing_syncs(self, source, target, failing):
        """Publish while the parent syncs named in ``failing`` raise."""
        attempts = []
        real = durable_fs.sync_directory
        parents = {str(source.parent), str(target.parent)}

        def sync(path):
            if str(path) in parents and target.exists():
                attempts.append(str(path))
                if str(path) in failing:
                    raise OSError(errno.EIO, "injected", str(path))
            real(path)

        with mock.patch.object(durable_fs, "sync_directory", sync), \
             self.assertRaises(OSError) as caught:
            durable_fs.publish_directory(source, target)
        # The rename stands: nothing is rolled back.
        self.assertTrue((target / "report.json").is_file())
        self.assertFalse(source.exists())
        return attempts, caught.exception

    def test_source_parent_is_synced_when_target_parent_sync_fails(self):
        source, target = self.build_tree()
        attempts, error = self.publish_with_failing_syncs(source, target, {str(target.parent)})
        self.assertEqual(attempts, [str(target.parent), str(source.parent)])
        self.assertEqual(error.filename, str(target.parent))

    def test_source_parent_sync_failure_is_reported(self):
        source, target = self.build_tree()
        attempts, error = self.publish_with_failing_syncs(source, target, {str(source.parent)})
        self.assertEqual(attempts, [str(target.parent), str(source.parent)])
        self.assertEqual(error.filename, str(source.parent))

    def test_both_parent_sync_failures_are_reported(self):
        source, target = self.build_tree()
        failing = {str(source.parent), str(target.parent)}
        attempts, error = self.publish_with_failing_syncs(source, target, failing)
        self.assertEqual(attempts, [str(target.parent), str(source.parent)])
        self.assertEqual(error.errno, errno.EIO)
        self.assertIn(str(source.parent), str(error))
        self.assertIn(str(target.parent), str(error))
        self.assertEqual(error.__cause__.filename, str(target.parent))

    def test_shared_parent_is_synced_once(self):
        source, _ = self.build_tree()
        target = source.parent / "published"
        with recorded_publication() as events:
            durable_fs.publish_directory(source, target)
        after = events[events.index(("rename", str(target))) + 1:]
        self.assertEqual(after, [("dir", str(source.parent))])

    def run_source_update(self, *, fail_sync_of=None):
        """Drive run_update up to the review checkpoint with fake collaborators."""
        from routing import source_auto_update as updater

        state = self.root / "state"
        state.mkdir(exist_ok=True)
        pending = state / "routing" / "pending" / "source-update"
        commit = "a" * 40
        zone = {"sha256": "1" * 64}

        def clone(_repository, _commit, repo):
            (repo / "data").mkdir(parents=True)
            (repo / "data" / "list").write_text("x", encoding="utf-8")

        def fetch(path, *_args):
            path.write_text("z", encoding="utf-8")
            return zone

        def expand(output, _expanded, **_kwargs):
            output.write_text("a", encoding="utf-8")
            Path(str(output) + ".manifest.json").write_text("{}", encoding="utf-8")
            return "2" * 64

        base = {"dlc": {"repository": "r", "commit": "b" * 40, "tags": []},
                "validation": {"minimum_ru_zone_records": 1}}
        provider = {"provider_id": "p", "repository": "r", "ref": "main", "tags": []}
        bundle = {"bundle_sha256": "3" * 64, "panel_binding": {}, "files": {
            "client-whitelist.txt": "4" * 64, "client-whitelist.txt.manifest.json": "5" * 64}}
        fakes = {
            "state_lock": lambda: nullcontext(), "read_config": lambda: {"enabled": True},
            "_capture_active_source_inputs": lambda: ({}, {}),
            "recover_incomplete_promotions": lambda: None,
            "_load_active_source_snapshot": lambda _s: (provider, base),
            "_assert_active_source_inputs_match": lambda _b: None,
            "resolve_remote_commit": lambda *_a: commit, "clone": clone,
            "download_zone": fetch, "download_ipv6_zone": fetch,
            "write_provider_config": lambda _d, path: path.write_text("p", encoding="utf-8"),
            "_load_candidate_source_manifest": lambda *_a: {},
            "expand_verified_source": lambda *_a: object(), "write_expansion": expand,
            "compare": lambda _e: {"review_required": True, "baseline_available": False},
            "copy_private": shutil.copyfile,
            "_preview_source_candidate_panel": lambda _c: {},
            "_seal_candidate_bundle": lambda _c, **_k: bundle,
            "atomic": lambda path, data: path.write_bytes(data),
            "persist": lambda _r: None,
        }
        fail_on = ("dir", str(fail_sync_of(pending))) if fail_sync_of else None
        with mock.patch.multiple(updater, STATE=state, PENDING=pending, **fakes), \
             mock.patch.object(updater.os, "geteuid", return_value=0), \
             recorded_publication(fail_on) as events:
            result = updater.run_update()
        return result, events, pending

    def test_source_update_publishes_a_durable_pending_candidate(self):
        result, events, pending = self.run_source_update()
        self.assertEqual(result["mode"], "REVIEW_REQUIRED")
        published = events.index(("rename", str(pending)))
        before = {Path(path).name for kind, path in events[:published] if kind == "file"}
        self.assertLessEqual({"report.json", "client-whitelist.txt", "list"}, before)
        self.assertIn(("dir", str(pending.parent)), events[published:])
        self.assertEqual((pending / "checkout" / "data" / "list").read_text(), "x")

    def test_source_update_does_not_report_an_unsynced_candidate(self):
        with self.assertRaises(OSError):
            self.run_source_update(fail_sync_of=lambda pending: pending.parent)

    def test_create_drops_the_staging_name_before_the_directory_sync(self):
        seen = []
        real = durable_fs.sync_directory
        with mock.patch.object(durable_fs, "sync_directory",
                               lambda p: (seen.append(os.listdir(p)), real(p))):
            durable_fs.create_bytes(self.root / "backup", b"x")
        self.assertEqual(seen, [["backup"]])

    def test_create_refuses_to_overwrite(self):
        target = self.root / "backup"
        durable_fs.create_bytes(target, b"first")
        with self.assertRaises(FileExistsError):
            durable_fs.create_bytes(target, b"second")
        self.assertEqual(target.read_bytes(), b"first")
        self.assertEqual(os.listdir(self.root), ["backup"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)



class PrimitiveGuaranteeTests(unittest.TestCase):
    """Guarantees that ordering logs alone do not observe."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def observe_syncs(self, publish):
        """Record what is on disk each time a file or directory is fsynced."""
        real, seen = os.fsync, []

        def observe(descriptor):
            info = os.fstat(descriptor)
            if stat.S_ISDIR(info.st_mode):
                seen.append(("dir", info.st_ino, sorted(os.listdir(descriptor))))
            else:
                seen.append(("file", info.st_ino, info.st_size))
            real(descriptor)

        with mock.patch.object(os, "fsync", observe):
            publish()
        return seen

    def test_the_whole_content_is_in_the_file_when_it_is_synced(self):
        data = b"x" * 100  # smaller than the stream buffer: needs a flush
        for name, publish in (("r", durable_fs.replace_bytes), ("c", durable_fs.create_bytes)):
            with self.subTest(publish=name):
                seen = self.observe_syncs(lambda: publish(self.root / name, data))
                self.assertEqual(seen[0], ("file", (self.root / name).stat().st_ino, len(data)))

    def test_the_target_directory_is_synced_in_its_final_state(self):
        for name, publish in (("r", durable_fs.replace_bytes), ("c", durable_fs.create_bytes)):
            with self.subTest(publish=name):
                directory = self.root / name
                directory.mkdir()
                seen = self.observe_syncs(lambda: publish(directory / "f", b"x"))
                # The right inode, and no temporary name left to be persisted.
                self.assertEqual(seen[-1], ("dir", directory.stat().st_ino, ["f"]))

    def test_requested_owner_is_applied_to_the_published_file(self):
        applied = []
        with mock.patch.object(os, "fchown",
                               lambda fd, uid, gid: applied.append((os.fstat(fd).st_ino, uid, gid))):
            durable_fs.replace_bytes(self.root / "f", b"x", owner=(123, 456))
        self.assertEqual(applied, [((self.root / "f").stat().st_ino, 123, 456)])

    def test_sync_directory_refuses_a_regular_file_and_closes_descriptors(self):
        (self.root / "f").write_bytes(b"x")
        before = len(os.listdir("/proc/self/fd"))
        with self.assertRaises(NotADirectoryError):
            durable_fs.sync_directory(self.root / "f")
        for _ in range(5):
            durable_fs.sync_directory(self.root)
            durable_fs.sync_file(self.root / "f")
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)


if __name__ == "__main__":
    unittest.main()
