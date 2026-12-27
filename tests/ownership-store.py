#!/usr/bin/env python3
"""Filesystem safety and atomicity tests for ownership ledger persistence."""
from __future__ import annotations

import copy
import os
import sys
import tempfile
import subprocess
import uuid
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from ownership.schema import OwnershipError  # noqa: E402
from ownership.systemd_lifecycle import (  # noqa: E402
    SystemdLifecycleError,
    SystemdUnitLifecycle,
)
from ownership.store import (  # noqa: E402
    LedgerConflictError,
    LedgerNotFoundError,
    LedgerStoreError,
    MAX_LEDGER_BYTES,
    OwnershipLedgerStore,
)

INSTALLATION_ID = "11111111-1111-4111-8111-111111111111"
OPERATION_ID = "22222222-2222-4222-8222-222222222222"
RESOURCE_ID = "33333333-3333-4333-8333-333333333333"
DIGEST = "a" * 64
TIMESTAMP = "2026-12-13T00:00:00Z"


def document() -> dict:
    return {
        "schema_version": 1,
        "installation_id": INSTALLATION_ID,
        "resources": [
            {
                "resource_id": RESOURCE_ID,
                "resource_type": "systemd_unit",
                "component": "mtproxyl_haproxy",
                "provider": "MTPROXYL_MANAGED",
                "identity": {
                    "unit_name": "mtproxyl-haproxy.service",
                    "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
                    "fragment_sha256": DIGEST,
                    "directive_name": "ExecStart",
                    "directive_sha256": DIGEST,
                },
                "ownership": {
                    "method": "CREATED",
                    "operation_id": OPERATION_ID,
                    "workflow": "install_ingress",
                    "recorded_at": TIMESTAMP,
                    "attestation_id": None,
                },
                "evidence": [
                    {"kind": "unit_fragment_hash", "value": DIGEST, "observed_at": TIMESTAMP}
                ],
                "lifecycle": "ACTIVE",
            }
        ],
    }


class OwnershipLedgerStoreTests(unittest.TestCase):
    def make_store(self, base: Path) -> tuple[OwnershipLedgerStore, Path]:
        parent = base / "private-parent"
        parent.mkdir(mode=0o700)
        directory = parent / "ownership"
        directory.mkdir(mode=0o700)
        os.chmod(parent, 0o700)
        os.chmod(directory, 0o700)
        return OwnershipLedgerStore(directory, _owner_uid=os.geteuid()), directory

    def test_create_load_and_compare_and_swap_update(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            loaded, loaded_revision = store.load()
            self.assertEqual(loaded, document())
            self.assertEqual(revision, loaded_revision)
            self.assertEqual((directory / "ledger.json").stat().st_mode & 0o777, 0o600)

            updated = copy.deepcopy(loaded)
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            next_revision = store.save(updated, expected_digest=revision)
            self.assertNotEqual(next_revision, revision)
            self.assertEqual(store.load()[0], updated)

    def test_explicit_initialize_creates_empty_ledger_once(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            created, digest = store.initialize()
            self.assertEqual(created["resources"], [])
            self.assertEqual(len(created["installation_id"]), 36)
            loaded, loaded_digest = store.load()
            self.assertEqual(loaded, created)
            self.assertEqual(loaded_digest, digest)
            with self.assertRaises(LedgerConflictError):
                store.initialize()

    def test_create_only_never_overwrites_existing_ledger(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            with self.assertRaises(LedgerConflictError):
                store.save(document(), expected_digest=None)

    def test_stale_revision_is_rejected_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            with self.assertRaises(LedgerConflictError):
                store.save(document(), expected_digest="0" * 64)
            self.assertEqual(store.load()[1], revision)

    def test_missing_ledger_is_not_created_implicitly(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            with self.assertRaises(LedgerNotFoundError):
                store.load()
            self.assertFalse((directory / "ledger.json").exists())

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            (directory / "ledger.json").write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
            os.chmod(directory / "ledger.json", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_ledger_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            target = Path(tmp) / "outside.json"
            target.write_text("{}", encoding="utf-8")
            (directory / "ledger.json").symlink_to(target)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_fifo_ledger_is_rejected_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.mkfifo(directory / "ledger.json", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_fifo_lock_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.mkfifo(directory / ".ledger.lock", 0o600)
            with self.assertRaises(LedgerStoreError):
                store.save(document(), expected_digest=None)

    def test_hardlinked_ledger_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            os.link(directory / "ledger.json", Path(tmp) / "outside-link")
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_unsafe_ledger_permissions_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            store.save(document(), expected_digest=None)
            os.chmod(directory / "ledger.json", 0o644)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_oversized_ledger_is_rejected_before_parse(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            path = directory / "ledger.json"
            path.write_bytes(b" " * (MAX_LEDGER_BYTES + 1))
            os.chmod(path, 0o600)
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_ledger_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            target = base / "real"
            target.mkdir(mode=0o700)
            link = base / "link"
            link.symlink_to(target, target_is_directory=True)
            store = OwnershipLedgerStore(link, _owner_uid=os.geteuid())
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_symlink_parent_component_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            real_parent = base / "real-parent"
            real_parent.mkdir(mode=0o700)
            target = real_parent / "ownership"
            target.mkdir(mode=0o700)
            link = base / "parent-link"
            link.symlink_to(real_parent, target_is_directory=True)
            store = OwnershipLedgerStore(link / "ownership", _owner_uid=os.geteuid())
            with self.assertRaises(LedgerStoreError):
                store.load()

    def test_writable_parent_directory_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            os.chmod(directory.parent, 0o777)
            try:
                with self.assertRaises(LedgerStoreError):
                    store.load()
            finally:
                os.chmod(directory.parent, 0o700)

    def test_lock_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            target = Path(tmp) / "outside-lock"
            target.write_text("", encoding="utf-8")
            (directory / ".ledger.lock").symlink_to(target)
            with self.assertRaises(LedgerStoreError):
                store.save(document(), expected_digest=None)

    def test_failed_replace_preserves_previous_ledger_and_cleans_temp(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.replace", side_effect=OSError("injected replace failure")):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            self.assertEqual(store.load()[1], revision)
            self.assertEqual(list(directory.glob(".ledger.*.tmp")), [])

    def test_temp_file_is_cleaned_when_file_fsync_fails(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, directory = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.fsync", side_effect=OSError("injected file fsync failure")):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            self.assertEqual(store.load()[1], revision)
            self.assertEqual(list(directory.glob(".ledger.*.tmp")), [])

    def test_directory_fsync_failure_requires_reload_after_replace(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store, _ = self.make_store(Path(tmp))
            revision = store.save(document(), expected_digest=None)
            updated = copy.deepcopy(document())
            updated["resources"][0]["lifecycle"] = "DECOMMISSIONING"
            with mock.patch("ownership.store.os.fsync", side_effect=[None, OSError("injected directory fsync failure")]):
                with self.assertRaises(LedgerStoreError):
                    store.save(updated, expected_digest=revision)
            loaded, new_revision = store.load()
            self.assertEqual(loaded, updated)
            self.assertNotEqual(new_revision, revision)

    def test_relative_ledger_directory_is_rejected(self) -> None:
        with self.assertRaises(LedgerStoreError):
            OwnershipLedgerStore("relative/ownership", _owner_uid=os.geteuid())

    def test_invalid_document_is_rejected_before_filesystem_access(self) -> None:
        store = OwnershipLedgerStore("/definitely/missing/ownership/path")
        with self.assertRaises(OwnershipError):
            store.save({"schema_version": 99}, expected_digest=None)



class SystemdOwnershipLifecycleTests(unittest.TestCase):
    SERVICE = "server-deployment-routing-sources.service"
    TIMER = "server-deployment-routing-sources.timer"
    EXEC = "/usr/bin/python3 /opt/server-deployment/lib/routing/source_auto_update.py scheduled-run"
    CALENDAR = "Mon *-*-* 04:23:00 UTC"

    def make_specs(self) -> list[dict]:
        service = (
            "[Unit]\nDescription=Routing source test\n"
            "[Service]\nType=oneshot\nUser=root\n"
            f"ExecStart={self.EXEC}\n"
        )
        timer = (
            "[Unit]\nDescription=Routing source timer test\n"
            "[Timer]\n"
            f"OnCalendar={self.CALENDAR}\n"
            f"Unit={self.SERVICE}\n"
        )
        return [
            {"name": self.SERVICE, "content": service, "directive_name": "ExecStart", "directive_value": self.EXEC},
            {"name": self.TIMER, "content": timer, "directive_name": "OnCalendar", "directive_value": self.CALENDAR},
        ]

    def make_lifecycle(self, base: Path, *, fault_hook=None, state=None):
        store, _ledger_dir = OwnershipLedgerStoreTests().make_store(base)
        store.initialize()
        systemd_dir = base / "systemd"
        systemd_dir.mkdir(mode=0o700)
        state = state if state is not None else {"loaded": False, "active": False, "commands": [], "config_enabled": False}

        def systemctl(*args):
            state["commands"].append(args)
            command = args[0]
            if command == "daemon-reload":
                state["loaded"] = True
                return subprocess.CompletedProcess(args, 0, "", "")
            if command == "enable":
                state["active"] = True
                return subprocess.CompletedProcess(args, 0, "", "")
            if command == "disable":
                state["active"] = False
                return subprocess.CompletedProcess(args, 0, "", "")
            if command == "show":
                unit = args[-1]
                path = systemd_dir / unit
                if not state["loaded"]:
                    return subprocess.CompletedProcess(args, 0, f"Id={unit}\nLoadState=not-found\nFragmentPath=\n", "")
                if not path.is_file():
                    return subprocess.CompletedProcess(args, 0, f"Id={unit}\nLoadState=not-found\nFragmentPath=\n", "")
                content = path.read_text(encoding="utf-8")
                common = (
                    f"Id={unit}\nLoadState=loaded\nFragmentPath={path}\n"
                    f"NeedDaemonReload={state.get('need_daemon_reload', 'no')}\n"
                    f"DropInPaths={state.get('dropins', '')}\n"
                )
                if unit.endswith(".timer"):
                    calendar_property = state.get(
                        "calendar",
                        "{ OnCalendar=" + self.CALENDAR + " ; next_elapse=not-available }",
                    )
                    return subprocess.CompletedProcess(
                        args, 0,
                        common
                        + f"ActiveState={'active' if state['active'] else 'inactive'}\n"
                        + f"UnitFileState={state.get('unit_file_state', 'enabled' if state['active'] else 'disabled')}\n"
                        + f"TimersCalendar={calendar_property}\nUnit={self.SERVICE}\n",
                        "",
                    )
                return subprocess.CompletedProcess(
                    args, 0,
                    common
                    + "ActiveState=inactive\nUnitFileState=static\n"
                    + f"ExecStart={{ path=/usr/bin/python3 ; argv[]={state.get('exec_start', self.EXEC)} ; ignore_errors=no ; }}\n",
                    "",
                )
            return subprocess.CompletedProcess(args, 0, "", "")

        lifecycle = SystemdUnitLifecycle(
            store,
            systemd_dir=systemd_dir,
            systemctl=systemctl,
            owner_uid=os.geteuid(),
            effective_uid=lambda: os.geteuid(),
            fault_hook=fault_hook,
        )
        return lifecycle, store, systemd_dir, state

    def test_create_readback_then_active_and_idempotent_retry(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, state = self.make_lifecycle(base)
            specs = self.make_specs()
            first = lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertEqual(first["status"], "ACTIVE")
            self.assertTrue(state["active"])
            ledger, _ = store.load()
            self.assertEqual(len(ledger["resources"]), 2)
            self.assertTrue(all(item["lifecycle"] == "ACTIVE" for item in ledger["resources"]))
            for spec in specs:
                path = systemd_dir / spec["name"]
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
                self.assertEqual(path.stat().st_nlink, 1)
            second = lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertEqual(second["operation_id"], first["operation_id"])
            self.assertEqual(len(store.load()[0]["resources"]), 2)

    def test_scheduled_execution_requires_live_active_ownership(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, _store, systemd_dir, _state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.verify_active(specs)
            lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertEqual(lifecycle.verify_active(specs)["status"], "VERIFIED_ACTIVE")
            timer_path = systemd_dir / self.TIMER
            timer_path.write_text(timer_path.read_text(encoding="utf-8") + "# drift\n", encoding="utf-8")
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.verify_active(specs)
            self.assertEqual(
                {r["lifecycle"] for r in _store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )

    def test_systemd_dropins_and_extra_calendar_entries_are_rejected(self):
        cases = (
            ("need_daemon_reload", "yes"),
            ("dropins", "/etc/systemd/system/server-deployment-routing-sources.timer.d/override.conf"),
            (
                "calendar",
                "{ OnCalendar=" + self.CALENDAR + " ; next_elapse=one }, "
                "{ OnCalendar=Tue *-*-* 04:23:00 UTC ; next_elapse=two }",
            ),
        )
        for field, value in cases:
            with self.subTest(field=field), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
                specs = self.make_specs()
                lifecycle.activate(specs, persist_enabled=lambda: None)
                state[field] = value
                with self.assertRaises(SystemdLifecycleError):
                    lifecycle.verify_active(specs)
                self.assertEqual(
                    {r["lifecycle"] for r in store.load()[0]["resources"]},
                    {"RECOVERY_REQUIRED"},
                )

    def test_same_content_inode_replacement_is_identity_drift(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(base)
            specs = self.make_specs()
            lifecycle.activate(specs, persist_enabled=lambda: None)
            unit_path = systemd_dir / self.SERVICE
            original_inode = unit_path.stat().st_ino
            replacement = base / "replacement.service"
            replacement.write_text(specs[0]["content"], encoding="utf-8")
            os.chmod(replacement, 0o644)
            os.replace(replacement, unit_path)
            self.assertNotEqual(unit_path.stat().st_ino, original_inode)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.verify_active(specs)
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )

    def test_partial_create_is_recovery_required_and_resumes_only_explicitly(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            def fail(stage):
                if stage == "after_unit_create_0":
                    raise RuntimeError("simulated interruption")
            lifecycle, store, systemd_dir, state = self.make_lifecycle(base, fault_hook=fail)
            specs = self.make_specs()
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertTrue((systemd_dir / self.SERVICE).is_file())
            self.assertFalse((systemd_dir / self.TIMER).exists())
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(specs, persist_enabled=lambda: None)
            lifecycle.fault_hook = lambda _stage: None
            recovered = lifecycle.recover(
                specs, persist_enabled=lambda: None,
                confirmation="RECOVER server-deployment-routing-sources.timer ENABLE",
            )
            self.assertEqual(recovered["status"], "ACTIVE")
            self.assertTrue(state["active"])

    def test_every_transaction_transition_failure_is_recovery_required(self):
        stages = (
            "after_planned", "after_unit_create_0", "after_unit_create_1",
            "after_daemon_reload", "after_pre_enable_readback", "after_enable",
            "after_config_persisted", "after_readback", "after_active_commit",
        )
        for stage in stages:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                base = Path(tmp)
                def fail(current, expected=stage):
                    if current == expected:
                        raise RuntimeError("injected crash boundary")
                lifecycle, store, _systemd_dir, _state = self.make_lifecycle(base, fault_hook=fail)
                with self.assertRaises(SystemdLifecycleError):
                    lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
                self.assertEqual(
                    {r["lifecycle"] for r in store.load()[0]["resources"]},
                    {"RECOVERY_REQUIRED"},
                )

    def test_process_crash_at_every_transaction_transition_is_recoverable(self):
        if not hasattr(os, "fork"):
            self.skipTest("process crash injection requires POSIX fork")
        stages = (
            "after_planned", "after_unit_create_0", "after_unit_create_1",
            "after_daemon_reload", "after_pre_enable_readback", "after_enable",
            "after_config_persisted", "after_readback", "after_active_commit",
        )
        for stage in stages:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                lifecycle, store, _systemd_dir, _state = self.make_lifecycle(Path(tmp))
                specs = self.make_specs()
                pid = os.fork()
                if pid == 0:
                    def crash(current, expected=stage):
                        if current == expected:
                            os._exit(73)
                    lifecycle.fault_hook = crash
                    lifecycle.activate(specs, persist_enabled=lambda: None)
                    os._exit(0)
                waited_pid, status = os.waitpid(pid, 0)
                self.assertEqual(waited_pid, pid)
                self.assertTrue(os.WIFEXITED(status))
                self.assertEqual(os.WEXITSTATUS(status), 73)

                lifecycle_states = {r["lifecycle"] for r in store.load()[0]["resources"]}
                if stage == "after_active_commit":
                    self.assertEqual(lifecycle_states, {"ACTIVE"})
                    self.assertEqual(
                        lifecycle.activate(specs, persist_enabled=lambda: None)["status"],
                        "ACTIVE",
                    )
                else:
                    self.assertEqual(lifecycle_states, {"PLANNED"})
                    with self.assertRaises(SystemdLifecycleError):
                        lifecycle.activate(specs, persist_enabled=lambda: None)
                    self.assertEqual(
                        {r["lifecycle"] for r in store.load()[0]["resources"]},
                        {"RECOVERY_REQUIRED"},
                    )
                    recovered = lifecycle.recover(
                        specs,
                        persist_enabled=lambda: None,
                        confirmation="RECOVER server-deployment-routing-sources.timer ENABLE",
                    )
                    self.assertEqual(recovered["status"], "ACTIVE")


    def test_activation_failure_compensates_config_timer_and_fragments(self):
        for failure_stage in ("after_config_persisted", "after_readback", "after_active_commit"):
            with self.subTest(stage=failure_stage), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                base = Path(tmp)
                def fail(stage, expected=failure_stage):
                    if stage == expected:
                        raise RuntimeError("primary activation failure")
                lifecycle, store, systemd_dir, state = self.make_lifecycle(base, fault_hook=fail)
                specs = self.make_specs()
                def persist_enabled():
                    state["config_enabled"] = True
                def persist_disabled():
                    state["config_enabled"] = False
                with self.assertRaisesRegex(SystemdLifecycleError, "primary activation failure"):
                    lifecycle.activate(
                        specs, persist_enabled=persist_enabled,
                        persist_disabled=persist_disabled,
                        verify_disabled=lambda: state["config_enabled"] is False,
                    )
                self.assertFalse(state["active"])
                self.assertFalse(state["config_enabled"])
                self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})
                for spec in specs:
                    path = systemd_dir / spec["name"]
                    self.assertTrue(path.is_file())
                    self.assertEqual(path.read_text(encoding="utf-8"), spec["content"])

    def test_post_enable_systemd_readback_failure_is_compensated(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            original = lifecycle._readback
            calls = {"count": 0}
            def fail_second_readback(current_specs, *, timer_active):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise RuntimeError("post-enable read-back failed")
                return original(current_specs, timer_active=timer_active)
            lifecycle._readback = fail_second_readback
            with self.assertRaisesRegex(SystemdLifecycleError, "post-enable read-back failed"):
                lifecycle.activate(
                    specs, persist_enabled=lambda: state.update(config_enabled=True),
                    persist_disabled=lambda: state.update(config_enabled=False),
                    verify_disabled=lambda: state["config_enabled"] is False,
                )
            self.assertFalse(state["active"])
            self.assertFalse(state["config_enabled"])
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_active_ledger_commit_failure_is_compensated(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            original_save = store.save
            def fail_active_commit(doc, *, expected_digest):
                if doc["resources"] and all(item["lifecycle"] == "ACTIVE" for item in doc["resources"]):
                    raise OSError("ACTIVE ledger write failed")
                return original_save(doc, expected_digest=expected_digest)
            store.save = fail_active_commit
            with self.assertRaisesRegex(SystemdLifecycleError, "ACTIVE ledger write failed"):
                lifecycle.activate(
                    specs, persist_enabled=lambda: state.update(config_enabled=True),
                    persist_disabled=lambda: state.update(config_enabled=False),
                    verify_disabled=lambda: state["config_enabled"] is False,
                )
            self.assertFalse(state["active"])
            self.assertFalse(state["config_enabled"])
            self.assertEqual({r["lifecycle"] for r in original_save.__self__.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_compensation_does_not_trust_successful_disable_exit_code(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            original = lifecycle._systemctl
            def dishonest_systemctl(*args):
                if args[0] == "disable":
                    return subprocess.CompletedProcess(args, 0, "", "")
                return original(*args)
            lifecycle._systemctl = dishonest_systemctl
            def fail(stage):
                if stage == "after_config_persisted":
                    raise RuntimeError("primary publication failure")
            lifecycle.fault_hook = fail
            config_checks = []
            def verify_disabled():
                config_checks.append(True)
                return state["config_enabled"] is False
            with self.assertRaisesRegex(SystemdLifecycleError, "compensation is incomplete"):
                lifecycle.activate(
                    specs, persist_enabled=lambda: state.update(config_enabled=True),
                    persist_disabled=lambda: state.update(config_enabled=False),
                    verify_disabled=verify_disabled,
                )
            self.assertTrue(config_checks)
            self.assertTrue(state["active"])
            self.assertFalse(state["config_enabled"])
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_compensation_error_does_not_hide_primary_activation_error(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            def fail(stage):
                if stage == "after_config_persisted":
                    raise RuntimeError("primary failure")
                if stage == "after_compensation_config_persisted":
                    raise RuntimeError("secondary failure")
            lifecycle.fault_hook = fail
            with self.assertRaises(SystemdLifecycleError) as caught:
                lifecycle.activate(
                    specs, persist_enabled=lambda: state.update(config_enabled=True),
                    persist_disabled=lambda: state.update(config_enabled=False),
                    verify_disabled=lambda: state["config_enabled"] is False,
                )
            self.assertIn("primary failure", str(caught.exception))
            self.assertIn("secondary failure", str(caught.exception))
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_activation_compensation_process_crash_windows_require_explicit_disable_recovery(self):
        if not hasattr(os, "fork"):
            self.skipTest("process crash injection requires POSIX fork")
        stages = (
            "after_config_persisted", "after_compensation_disable",
            "after_compensation_config_persisted", "after_compensation_config_readback",
            "after_compensation_readback", "after_compensation_recovery_commit",
        )
        for stage in stages:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                base = Path(tmp)
                config_path = base / "enabled-state"
                lifecycle, store, _systemd_dir, fake_state = self.make_lifecycle(base)
                specs = self.make_specs()
                pid = os.fork()
                if pid == 0:
                    def persist_enabled():
                        config_path.write_text("enabled=true", encoding="utf-8")
                    def persist_disabled():
                        config_path.write_text("enabled=false", encoding="utf-8")
                    def verify_disabled():
                        return config_path.read_text(encoding="utf-8") == "enabled=false"
                    def crash(current, expected=stage):
                        if current == "after_config_persisted" and expected != "after_config_persisted":
                            raise RuntimeError("force compensating path")
                        if current == expected:
                            os._exit(79)
                    lifecycle.fault_hook = crash
                    lifecycle.activate(
                        specs, persist_enabled=persist_enabled,
                        persist_disabled=persist_disabled, verify_disabled=verify_disabled,
                    )
                    os._exit(0)
                waited, status = os.waitpid(pid, 0)
                self.assertEqual(waited, pid)
                self.assertTrue(os.WIFEXITED(status))
                self.assertEqual(os.WEXITSTATUS(status), 79)
                ledger_state = {r["lifecycle"] for r in store.load()[0]["resources"]}
                self.assertIn(ledger_state, ({"PLANNED"}, {"RECOVERY_REQUIRED"}))
                if config_path.exists():
                    config = config_path.read_text(encoding="utf-8")
                    if stage in {
                        "after_compensation_config_persisted", "after_compensation_config_readback",
                        "after_compensation_readback", "after_compensation_recovery_commit",
                    }:
                        self.assertEqual(config, "enabled=false")
                    else:
                        self.assertEqual(config, "enabled=true")
                document, revision = store.load()
                for record in document["resources"]:
                    record["lifecycle"] = "RECOVERY_REQUIRED"
                store.save(document, expected_digest=revision)
                fake_state["loaded"] = True
                fake_state["active"] = True
                lifecycle.fault_hook = lambda _stage: None
                lifecycle.recover_disable(
                    specs, persist_disabled=lambda: config_path.write_text("enabled=false", encoding="utf-8"),
                    confirmation="RECOVER server-deployment-routing-sources.timer DISABLE",
                )
                self.assertEqual(config_path.read_text(encoding="utf-8"), "enabled=false")
                self.assertFalse(fake_state["active"])

    def test_stale_compare_and_swap_prevents_first_side_effect(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, state = self.make_lifecycle(base)
            with mock.patch.object(store, "save", side_effect=LedgerConflictError("stale CAS")):
                with self.assertRaises(LedgerConflictError):
                    lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
            self.assertEqual(list(systemd_dir.iterdir()), [])
            self.assertFalse(state["active"])

    def test_symlink_fragment_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(base)
            outside = base / "outside.service"
            outside.write_text(self.make_specs()[0]["content"], encoding="utf-8")
            (systemd_dir / self.SERVICE).symlink_to(outside)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
            self.assertTrue((systemd_dir / self.SERVICE).is_symlink())

    def test_hardlink_fragment_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, _store, systemd_dir, _state = self.make_lifecycle(base)
            outside = base / "outside.service"
            outside.write_text(self.make_specs()[0]["content"], encoding="utf-8")
            os.chmod(outside, 0o644)
            os.link(outside, systemd_dir / self.SERVICE)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
            self.assertEqual((systemd_dir / self.SERVICE).stat().st_nlink, 2)

    def test_parent_path_symlink_substitution_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            outside = base / "outside"
            outside.mkdir(mode=0o700)
            moved = base / "systemd-original"
            def substitute(stage):
                if stage == "after_planned":
                    os.rename(systemd_dir, moved)
                    systemd_dir.symlink_to(outside, target_is_directory=True)
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(base, fault_hook=substitute)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
            self.assertEqual(list(outside.iterdir()), [])
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_mode_and_owner_are_revalidated(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, _store, systemd_dir, _state = self.make_lifecycle(base)
            spec = self.make_specs()[0]
            path = systemd_dir / spec["name"]
            path.write_text(spec["content"], encoding="utf-8")
            os.chmod(path, 0o640)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
        if os.geteuid() == 0:
            with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                base = Path(tmp)
                lifecycle, _store, systemd_dir, _state = self.make_lifecycle(base)
                spec = self.make_specs()[0]
                path = systemd_dir / spec["name"]
                path.write_text(spec["content"], encoding="utf-8")
                os.chmod(path, 0o644)
                os.chown(path, 65534, -1)
                with self.assertRaises(SystemdLifecycleError):
                    lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)

    def test_drift_after_creation_blocks_reactivation_and_marks_recovery(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(base)
            specs = self.make_specs()
            lifecycle.activate(specs, persist_enabled=lambda: None)
            timer_path = systemd_dir / self.TIMER
            timer_path.write_text(timer_path.read_text(encoding="utf-8") + "# drift\n", encoding="utf-8")
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertEqual({r["lifecycle"] for r in store.load()[0]["resources"]}, {"RECOVERY_REQUIRED"})

    def test_explicit_adoption_requires_typed_confirmation_and_records_attestation(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            lifecycle, store, systemd_dir, state = self.make_lifecycle(base)
            specs = self.make_specs()
            for spec in specs:
                path = systemd_dir / spec["name"]
                path.write_text(spec["content"], encoding="utf-8")
                os.chmod(path, 0o644)
            state["loaded"] = True
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.adopt(specs, attestation_id=str(uuid.uuid4()), confirmation="yes")
            adopted = lifecycle.adopt(
                specs,
                attestation_id=str(uuid.uuid4()),
                confirmation="ADOPT server-deployment-routing-sources.timer",
            )
            self.assertEqual(adopted["status"], "ADOPTED")
            records = store.load()[0]["resources"]
            self.assertEqual({r["ownership"]["method"] for r in records}, {"ADOPTED"})
            self.assertTrue(all(r["ownership"]["attestation_id"] for r in records))

    def test_operation_lock_rejects_a_concurrent_creator(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, _store, systemd_dir, _state = self.make_lifecycle(Path(tmp))
            with lifecycle._operation_lock():
                with self.assertRaises(SystemdLifecycleError):
                    lifecycle.activate(self.make_specs(), persist_enabled=lambda: None)
            self.assertEqual(list(systemd_dir.iterdir()), [])

    def test_stale_planned_record_requires_explicit_recovery(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            operation_id = str(uuid.uuid4())
            ledger, revision = store.load()
            ledger["resources"].extend([
                lifecycle._new_record(spec, operation_id, "CREATED", None)
                for spec in specs
            ])
            store.save(ledger, expected_digest=revision)
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(specs, persist_enabled=lambda: None)
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )
            self.assertEqual(list(systemd_dir.iterdir()), [])

    def test_disable_requires_both_inactive_and_disabled_systemd_readback(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            lifecycle.activate(specs, persist_enabled=lambda: None)
            state["unit_file_state"] = "enabled"
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.disable(specs, persist_disabled=lambda: None)
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.recover_disable(
                    specs,
                    persist_disabled=lambda: None,
                    confirmation="RECOVER server-deployment-routing-sources.timer DISABLE",
                )
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )
            state["unit_file_state"] = "disabled"
            result = lifecycle.recover_disable(
                specs,
                persist_disabled=lambda: None,
                confirmation="RECOVER server-deployment-routing-sources.timer DISABLE",
            )
            self.assertEqual(result["status"], "DISABLED")

    def test_uncertain_disable_has_a_separate_explicit_recovery_target(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            lifecycle, store, _systemd_dir, state = self.make_lifecycle(Path(tmp))
            specs = self.make_specs()
            lifecycle.activate(specs, persist_enabled=lambda: None)
            original_systemctl = lifecycle._systemctl
            fail = {"enabled": True}
            def flaky_systemctl(*args):
                if args[0] == "disable" and fail["enabled"]:
                    return subprocess.CompletedProcess(args, 1, "", "injected disable failure")
                return original_systemctl(*args)
            lifecycle._systemctl = flaky_systemctl
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.disable(specs, persist_disabled=lambda: None)
            self.assertTrue(state["active"])
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )
            fail["enabled"] = False
            recovered = lifecycle.recover_disable(
                specs,
                persist_disabled=lambda: None,
                confirmation="RECOVER server-deployment-routing-sources.timer DISABLE",
            )
            self.assertEqual(recovered["status"], "DISABLED")
            self.assertFalse(state["active"])
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"ACTIVE"},
            )

    def test_recovery_never_recreates_a_previously_read_back_missing_unit(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            def fail(stage):
                if stage == "after_pre_enable_readback":
                    raise RuntimeError("interrupted after read-back")
            lifecycle, store, systemd_dir, _state = self.make_lifecycle(base, fault_hook=fail)
            specs = self.make_specs()
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.activate(specs, persist_enabled=lambda: None)
            timer_path = systemd_dir / self.TIMER
            self.assertTrue(timer_path.exists())
            timer_path.unlink()
            with self.assertRaises(SystemdLifecycleError):
                lifecycle.recover(
                    specs,
                    persist_enabled=lambda: None,
                    confirmation="RECOVER server-deployment-routing-sources.timer ENABLE",
                )
            self.assertFalse(timer_path.exists())
            self.assertEqual(
                {r["lifecycle"] for r in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )

    def test_uncertain_enable_result_is_compensated_before_config_persist(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            config_path = base / "enabled-state"
            config_path.write_text("enabled=false", encoding="utf-8")
            def fail(stage):
                if stage == "after_enable":
                    raise RuntimeError("lost response after enable")
            lifecycle, store, systemd_dir, state = self.make_lifecycle(base, fault_hook=fail)
            specs = self.make_specs()
            persist_enabled_calls = []
            persist_disabled_calls = []

            def persist_enabled():
                persist_enabled_calls.append(True)
                config_path.write_text("enabled=true", encoding="utf-8")

            def persist_disabled():
                persist_disabled_calls.append(True)
                config_path.write_text("enabled=false", encoding="utf-8")

            def verify_disabled():
                return config_path.read_text(encoding="utf-8") == "enabled=false"

            with self.assertRaisesRegex(SystemdLifecycleError, "lost response after enable"):
                lifecycle.activate(
                    specs,
                    persist_enabled=persist_enabled,
                    persist_disabled=persist_disabled,
                    verify_disabled=verify_disabled,
                )

            self.assertEqual(persist_enabled_calls, [])
            self.assertEqual(len(persist_disabled_calls), 1)
            self.assertEqual(config_path.read_text(encoding="utf-8"), "enabled=false")
            self.assertFalse(state["active"])
            timer = next(spec for spec in specs if spec["name"].endswith(".timer"))
            timer_state = lifecycle._show(timer)
            self.assertEqual(timer_state["ActiveState"], "inactive")
            self.assertEqual(timer_state["UnitFileState"], "disabled")
            self.assertIn(("disable", "--now", timer["name"]), state["commands"])

            for spec in specs:
                fragment = systemd_dir / spec["name"]
                self.assertTrue(fragment.is_file())
                self.assertEqual(fragment.read_text(encoding="utf-8"), spec["content"])

            self.assertEqual(
                {record["lifecycle"] for record in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )


    def test_disable_intent_survives_sigkill_after_config_persist(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)
            config_path = base / "routing-config.json"

            def kill_after_config_persist(stage):
                if stage == "after_disable_config_persisted":
                    os.kill(os.getpid(), 9)

            lifecycle, store, _systemd_dir, state = self.make_lifecycle(
                base, fault_hook=kill_after_config_persist
            )
            specs = self.make_specs()
            lifecycle.activate(
                specs,
                persist_enabled=lambda: config_path.write_text("enabled=true", encoding="utf-8"),
            )
            self.assertTrue(state["active"])

            pid = os.fork()
            if pid == 0:
                lifecycle.disable(
                    specs,
                    persist_disabled=lambda: config_path.write_text("enabled=false", encoding="utf-8"),
                )
                os._exit(0)
            _pid, status = os.waitpid(pid, 0)
            self.assertTrue(os.WIFSIGNALED(status))
            self.assertEqual(os.WTERMSIG(status), 9)
            self.assertEqual(config_path.read_text(encoding="utf-8"), "enabled=false")
            self.assertTrue(state["active"])
            self.assertEqual(
                {record["lifecycle"] for record in store.load()[0]["resources"]},
                {"RECOVERY_REQUIRED"},
            )

            lifecycle.fault_hook = lambda _stage: None
            result = lifecycle.recover_disable(
                specs,
                persist_disabled=lambda: config_path.write_text("enabled=false", encoding="utf-8"),
                confirmation="RECOVER server-deployment-routing-sources.timer DISABLE",
            )
            self.assertEqual(result["status"], "DISABLED")
            self.assertFalse(state["active"])
            self.assertEqual(config_path.read_text(encoding="utf-8"), "enabled=false")
            self.assertEqual(
                {record["lifecycle"] for record in store.load()[0]["resources"]},
                {"ACTIVE"},
            )

    def test_recovery_reconciles_exact_orphaned_systemd_unit_hardlinks(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            base = Path(tmp)

            def kill_after_link(stage):
                if stage == "after_unit_link_before_temp_unlink":
                    os.kill(os.getpid(), 9)

            lifecycle, store, systemd_dir, state = self.make_lifecycle(
                base, fault_hook=kill_after_link
            )
            specs = self.make_specs()
            pid = os.fork()
            if pid == 0:
                lifecycle.activate(specs, persist_enabled=lambda: None)
                os._exit(0)
            _pid, status = os.waitpid(pid, 0)
            self.assertTrue(os.WIFSIGNALED(status))
            self.assertEqual(os.WTERMSIG(status), 9)

            service_path = systemd_dir / specs[0]["name"]
            timer_path = systemd_dir / specs[1]["name"]
            self.assertTrue(service_path.is_file())
            self.assertEqual(service_path.stat().st_nlink, 2)
            self.assertFalse(timer_path.exists())

            lifecycle.fault_hook = lambda _stage: None
            lifecycle._publish_create_only(specs[1])
            timer_orphan = f".{timer_path.name}.{uuid.uuid4().hex[:24]}.tmp"
            os.link(timer_path, systemd_dir / timer_orphan)
            self.assertEqual(service_path.stat().st_nlink, 2)
            self.assertEqual(timer_path.stat().st_nlink, 2)

            result = lifecycle.recover(
                specs,
                persist_enabled=lambda: None,
                confirmation="RECOVER server-deployment-routing-sources.timer ENABLE",
            )
            self.assertEqual(result["status"], "ACTIVE")
            self.assertTrue(state["active"])
            for spec in specs:
                unit_path = systemd_dir / spec["name"]
                self.assertEqual(unit_path.stat().st_nlink, 1)
                self.assertEqual(unit_path.read_text(encoding="utf-8"), spec["content"])
                self.assertFalse(list(systemd_dir.glob(f".{unit_path.name}.*.tmp")))
            self.assertEqual(
                {record["lifecycle"] for record in store.load()[0]["resources"]},
                {"ACTIVE"},
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
