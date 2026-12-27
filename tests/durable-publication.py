#!/usr/bin/env python3
"""Recovery state must survive power loss: fsync file, publish, fsync directory."""
from __future__ import annotations

import base64
import importlib.util
import io
import os
import stat
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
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

    def test_create_refuses_to_overwrite(self):
        target = self.root / "backup"
        durable_fs.create_bytes(target, b"first")
        with self.assertRaises(FileExistsError):
            durable_fs.create_bytes(target, b"second")
        self.assertEqual(target.read_bytes(), b"first")
        self.assertEqual(os.listdir(self.root), ["backup"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
