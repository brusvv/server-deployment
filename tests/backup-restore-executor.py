#!/usr/bin/env python3
"""Fault-injected transaction-level Restore Apply / Recovery / Rollback tests."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

import backup_restore_executor as executor
import backup_restore_publication as publication
from backup_journal_repair import (
    JournalTailRepairError,
    PRESERVE_CONFIRMATION,
    REPAIR_CONFIRMATION,
    diagnose_journal_tail,
    preserve_journal_forensics,
    repair_torn_journal_tail,
)
from backup_operation_journal import inspect_restore_operations


def load_recovery_fixture_module():
    path = ROOT / "tests" / "backup-restore-recovery.py"
    spec = importlib.util.spec_from_file_location("restore_recovery_fixture_module", path)
    if spec is None or spec.loader is None:
        raise AssertionError("cannot load Restore recovery fixture helpers")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fixture_module = load_recovery_fixture_module()


class InjectedCrash(BaseException):
    """Simulate process termination: executor must not append a success/failure result."""


def crash_on(point: str, resource_index: int | None = None):
    def hook(actual_point: str, actual_index: int | None) -> None:
        if actual_point == point and (
            resource_index is None or actual_index == resource_index
        ):
            raise InjectedCrash(f"injected crash at {point}:{actual_index}")
    return hook


def expect_crash(callable_obj) -> None:
    try:
        callable_obj()
    except InjectedCrash:
        return
    raise AssertionError("fault injection did not interrupt the transaction")


def file_indexes(plan: dict) -> list[int]:
    return [
        index for index, resource in enumerate(plan["resources"])
        if resource["type"] == "file"
    ]


def journal_state(item: dict) -> dict:
    return inspect_restore_operations(item["state"])[item["operation_id"]]


def close(item: dict) -> None:
    fixture_module.close_fixture(item)


def assert_before_state(item: dict) -> None:
    assert item["settings"].read_bytes() == b"current-application-settings\n"
    assert item["proxy"].read_bytes() == b"frontend current\n"


def assert_after_state(item: dict) -> None:
    assert item["settings"].read_bytes() == b"restored-application-settings\n"
    assert item["proxy"].read_bytes() == b"frontend restored\n"


def main() -> None:
    # Privileged execution is rejected before touching the transaction state.
    with mock.patch.object(executor.os, "geteuid", return_value=0):
        for call in (
            lambda: executor.run_restore_apply("/not-opened", "1" * 32, confirmed=True),
            lambda: executor.recover_restore_operation("/not-opened", "1" * 32, confirmed=True),
        ):
            try:
                call()
            except executor.RestoreExecutionError as exc:
                assert "root" in str(exc)
            else:
                raise AssertionError("Restore accepted a root effective UID")

    # A non-root identity with any effective/permitted/ambient capability is
    # also rejected. Capability-free unprivileged execution passes this guard.
    clear_caps = (
        "CapPrm:\t0000000000000000\n"
        "CapEff:\t0000000000000000\n"
        "CapAmb:\t0000000000000000\n"
    )
    with mock.patch.object(executor.os, "geteuid", return_value=1001):
        with mock.patch.object(executor.Path, "read_text", return_value=clear_caps):
            executor._require_unprivileged_restore_principal()
    privileged_caps = clear_caps.replace(
        "CapPrm:\t0000000000000000",
        "CapPrm:\t0000000000000002",
    ).replace(
        "CapEff:\t0000000000000000",
        "CapEff:\t0000000000000002",
    )
    with mock.patch.object(executor.os, "geteuid", return_value=1001):
        with mock.patch.object(executor.Path, "read_text", return_value=privileged_caps):
            try:
                executor.run_restore_apply("/not-opened", "1" * 32, confirmed=True)
            except executor.RestoreExecutionError as exc:
                assert "capabilities" in str(exc)
            else:
                raise AssertionError("Restore accepted a process with CAP_DAC_OVERRIDE")

    with tempfile.TemporaryDirectory(prefix="sd-restore-executor-") as raw:
        base = Path(raw)

        # Explicit confirmation is a hard API gate and does not change PREPARED.
        confirmation = fixture_module.fixture(base / "confirmation", "1" * 32)
        try:
            try:
                executor.run_restore_apply(
                    confirmation["state"], confirmation["operation_id"], confirmed=False
                )
            except executor.RestoreExecutionError as exc:
                assert "confirmation" in str(exc)
            else:
                raise AssertionError("Apply proceeded without explicit confirmation")
            assert journal_state(confirmation)["phase"] == "PREPARED"
            assert_before_state(confirmation)
        finally:
            close(confirmation)

        # Normal multi-resource Apply writes intent -> ready -> applied for
        # each file, then commits only after an independent final sweep.
        happy = fixture_module.fixture(base / "happy", "2" * 32)
        try:
            result = executor.run_restore_apply(
                happy["state"], happy["operation_id"], confirmed=True
            )
            assert result["phase"] == "COMMITTED", result
            assert_after_state(happy)
            state = journal_state(happy)
            assert state["phase"] == "COMMITTED"
            for index in file_indexes(happy["plan"]):
                assert state["resource_steps"][index] == "applied"
                steps = [
                    event["step"]
                    for event in state["events"]
                    if event.get("event") == "restore_resource"
                    and event.get("resource_index") == index
                    and event["step"] != "recovery_observed"
                ]
                assert steps == ["apply_intent", "apply_ready", "applied"], steps
        finally:
            close(happy)

        # Crash before the first per-resource intent: no target mutation and
        # no intent record may be inferred after restart.
        before_intent = fixture_module.fixture(base / "before-intent", "c" * 32)
        try:
            first = file_indexes(before_intent["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                before_intent["state"], before_intent["operation_id"],
                confirmed=True, fault_hook=crash_on("before_apply_intent", first),
            ))
            state = journal_state(before_intent)
            assert state["phase"] == "APPLYING"
            assert not any(
                event.get("event") == "restore_resource"
                and event.get("resource_index") == first
                for event in state["events"]
            )
            recovered = executor.recover_restore_operation(
                before_intent["state"], before_intent["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(before_intent)
        finally:
            close(before_intent)

        # Crash after durable intent but before any destination mutation:
        # restart recovery observes not_applied and can terminally roll back.
        intent_crash = fixture_module.fixture(base / "intent-crash", "3" * 32)
        try:
            first = file_indexes(intent_crash["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                intent_crash["state"], intent_crash["operation_id"],
                confirmed=True, fault_hook=crash_on("after_apply_intent", first),
            ))
            assert journal_state(intent_crash)["phase"] == "APPLYING"
            assert_before_state(intent_crash)
            recovered = executor.recover_restore_operation(
                intent_crash["state"], intent_crash["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(intent_crash)
            assert journal_state(intent_crash)["resource_observations"][first][-1]["classification"] == "not_applied"
        finally:
            close(intent_crash)

        # Crash after a fully verified swap but before apply_ready append.
        # Rediscovery independently hashes the deterministic swap, writes
        # apply_ready, and leaves the target at its original state.
        ready_gap = fixture_module.fixture(base / "ready-gap", "4" * 32)
        try:
            first = file_indexes(ready_gap["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                ready_gap["state"], ready_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_swap_created_before_ready", first),
            ))
            before_temp = ready_gap["settings"].parent / publication.resource_temp_name(
                ready_gap["operation_id"], first
            )
            assert before_temp.is_file()
            assert_before_state(ready_gap)
            recovered = executor.recover_restore_operation(
                ready_gap["state"], ready_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(ready_gap)
            assert before_temp.is_file(), "known swap evidence must be retained"
            state = journal_state(ready_gap)
            assert state["resource_steps"][first] == "rolled_back"
        finally:
            close(ready_gap)

        # A partial/corrupt destination-local swap after intent is unknown.
        # Recovery must not delete it, replace it, or report SUCCESS.
        partial_swap = fixture_module.fixture(base / "partial-swap", "5" * 32)
        try:
            first = file_indexes(partial_swap["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                partial_swap["state"], partial_swap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_swap_created_before_ready", first),
            ))
            swap = partial_swap["settings"].parent / publication.resource_temp_name(
                partial_swap["operation_id"], first
            )
            payload = swap.read_bytes()
            swap.write_bytes(payload[:-3])
            partial_before = swap.read_bytes()
            result = executor.recover_restore_operation(
                partial_swap["state"], partial_swap["operation_id"], confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert swap.read_bytes() == partial_before
            assert_before_state(partial_swap)
            repeated = executor.recover_restore_operation(
                partial_swap["state"], partial_swap["operation_id"], confirmed=True
            )
            assert repeated["phase"] == "RECOVERY_REQUIRED", repeated
            assert swap.read_bytes() == partial_before
        finally:
            close(partial_swap)

        # Crash after apply_ready but before rename exchange: recovery performs
        # an idempotent no-op rollback and retains the known staged swap.
        apply_ready_crash = fixture_module.fixture(base / "apply-ready-crash", "6" * 32)
        try:
            first = file_indexes(apply_ready_crash["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                apply_ready_crash["state"], apply_ready_crash["operation_id"],
                confirmed=True, fault_hook=crash_on("after_apply_ready", first),
            ))
            result = executor.recover_restore_operation(
                apply_ready_crash["state"], apply_ready_crash["operation_id"], confirmed=True
            )
            assert result["phase"] == "ROLLED_BACK", result
            assert_before_state(apply_ready_crash)
        finally:
            close(apply_ready_crash)

        # Crash after the atomic exchange but before the publication function
        # returns/read-back. The journal still says apply_ready; current target
        # and swap pair prove APPLIED, so Recovery rolls it back.
        exchange_crash = fixture_module.fixture(base / "exchange-crash", "7" * 32)
        try:
            real_exchange = publication._rename_exchange

            def exchange_then_crash(fd: int, first_name: str, second_name: str) -> None:
                real_exchange(fd, first_name, second_name)
                raise InjectedCrash("after renameat2 before read-back")

            with mock.patch.object(publication, "_rename_exchange", side_effect=exchange_then_crash):
                expect_crash(lambda: executor.run_restore_apply(
                    exchange_crash["state"], exchange_crash["operation_id"], confirmed=True
                ))
            assert journal_state(exchange_crash)["phase"] == "APPLYING"
            assert exchange_crash["settings"].read_bytes() == b"restored-application-settings\n"
            result = executor.recover_restore_operation(
                exchange_crash["state"], exchange_crash["operation_id"], confirmed=True
            )
            assert result["phase"] == "ROLLED_BACK", result
            assert_before_state(exchange_crash)
        finally:
            close(exchange_crash)

        # Crash after the publication helper's read-back but before the
        # separate applied result record. Recovery must discover APPLIED from
        # the target/swap pair rather than trust the missing result event.
        readback_gap = fixture_module.fixture(base / "readback-gap", "d" * 32)
        try:
            first = file_indexes(readback_gap["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                readback_gap["state"], readback_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_publication_readback", first),
            ))
            state = journal_state(readback_gap)
            assert state["resource_steps"][first] == "apply_ready"
            assert readback_gap["settings"].read_bytes() == b"restored-application-settings\n"
            recovered = executor.recover_restore_operation(
                readback_gap["state"], readback_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(readback_gap)
        finally:
            close(readback_gap)

        # If the original before-state inode is restored and the swap
        # counterpart is absent, recovery records an explicit pre-state result.
        before_inode_restored = fixture_module.fixture(base / "before-inode-restored", "c" * 32)
        try:
            first = file_indexes(before_inode_restored["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                before_inode_restored["state"], before_inode_restored["operation_id"],
                confirmed=True, fault_hook=crash_on("after_applied", first),
            ))
            swap = before_inode_restored["settings"].parent / publication.resource_temp_name(
                before_inode_restored["operation_id"], first
            )
            os.replace(swap, before_inode_restored["settings"])
            assert not swap.exists()
            recovered = executor.recover_restore_operation(
                before_inode_restored["state"], before_inode_restored["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(before_inode_restored)
            assert journal_state(before_inode_restored)["resource_steps"][first] == "before_state_verified"
        finally:
            close(before_inode_restored)

        # Multi-resource partial Apply followed by a process restart. Both
        # files are published; the original archive FD is closed and pathname
        # removed. Recovery rediscovers the durable bundle and rolls back in
        # strict reverse manifest order. A second recovery is idempotent.
        multi = fixture_module.fixture(base / "multi-resource", "8" * 32)
        try:
            expected_indexes = file_indexes(multi["plan"])
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("after second resource result")

            expect_crash(lambda: executor.run_restore_apply(
                multi["state"], multi["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            assert_after_state(multi)
            multi_state = journal_state(multi)
            assert multi_state["phase"] == "APPLYING"
            close(multi)
            multi["archive"].unlink()
            child_code = (
                "import json,sys;"
                "from backup_restore_executor import rollback_restore_operation;"
                "result=rollback_restore_operation(sys.argv[1],sys.argv[2],confirmed=True);"
                "print(json.dumps(result,sort_keys=True))"
            )
            child_env = os.environ.copy()
            child_env["PYTHONPATH"] = str(ROOT / "lib") + os.pathsep + child_env.get("PYTHONPATH", "")
            child = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    child_code,
                    str(multi["state"]),
                    multi["operation_id"],
                ],
                cwd=ROOT,
                env=child_env,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            assert child.returncode == 0, (
                f"restart recovery subprocess failed\\nstdout: {child.stdout}\\nstderr: {child.stderr}"
            )
            rolled = json.loads(child.stdout.strip())
            assert rolled["phase"] == "ROLLED_BACK", rolled
            assert_before_state(multi)
            after_state = journal_state(multi)
            rollback_order = [
                event["resource_index"]
                for event in after_state["events"]
                if event.get("event") == "restore_resource" and event.get("step") == "rollback_intent"
            ]
            assert rollback_order == list(reversed(expected_indexes)), rollback_order
            before_repeat = (
                multi["settings"].read_bytes(),
                multi["proxy"].read_bytes(),
            )
            repeated = executor.recover_restore_operation(
                multi["state"], multi["operation_id"], confirmed=True
            )
            assert repeated["already_terminal"] is True
            assert repeated["already_rolled_back"] is True
            assert before_repeat == (
                multi["settings"].read_bytes(),
                multi["proxy"].read_bytes(),
            )
        finally:
            close(multi)

        # Crash during rollback after the exchange syscall but before the
        # rollback result is journaled. A fresh recovery recognizes the
        # before-state target + retained after-state swap and completes.
        rollback_crash = fixture_module.fixture(base / "rollback-crash", "9" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave two resources applied")

            expect_crash(lambda: executor.run_restore_apply(
                rollback_crash["state"], rollback_crash["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            real_exchange = publication._rename_exchange

            def rollback_exchange_then_crash(fd: int, first_name: str, second_name: str) -> None:
                real_exchange(fd, first_name, second_name)
                raise InjectedCrash("crash after rollback exchange syscall")

            with mock.patch.object(publication, "_rename_exchange", side_effect=rollback_exchange_then_crash):
                expect_crash(lambda: executor.recover_restore_operation(
                    rollback_crash["state"], rollback_crash["operation_id"], confirmed=True
                ))
            state = journal_state(rollback_crash)
            assert state["phase"] == "RECOVERY_REQUIRED"
            assert state["resource_steps"][file_indexes(rollback_crash["plan"])[-1]] == "rollback_intent"
            recovered = executor.recover_restore_operation(
                rollback_crash["state"], rollback_crash["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(rollback_crash)
        finally:
            close(rollback_crash)

        # Crash after rollback read-back but before the rolled_back result
        # append. A subsequent process must use target/swap evidence to finish
        # the journal transition without exchanging a second time.
        rollback_readback_gap = fixture_module.fixture(base / "rollback-readback-gap", "e" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave two resources applied")

            expect_crash(lambda: executor.run_restore_apply(
                rollback_readback_gap["state"], rollback_readback_gap["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            first_reverse = file_indexes(rollback_readback_gap["plan"])[-1]
            expect_crash(lambda: executor.recover_restore_operation(
                rollback_readback_gap["state"], rollback_readback_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_rollback_readback", first_reverse),
            ))
            state = journal_state(rollback_readback_gap)
            assert state["phase"] == "RECOVERY_REQUIRED"
            assert state["resource_steps"][first_reverse] == "rollback_intent"
            recovered = executor.recover_restore_operation(
                rollback_readback_gap["state"], rollback_readback_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(rollback_readback_gap)
        finally:
            close(rollback_readback_gap)

        # Crash after rollback_intent but before the exchange syscall.
        rollback_intent_gap = fixture_module.fixture(base / "rollback-intent-gap", "c" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both files applied")

            expect_crash(lambda: executor.run_restore_apply(
                rollback_intent_gap["state"], rollback_intent_gap["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            reverse_first = file_indexes(rollback_intent_gap["plan"])[-1]
            expect_crash(lambda: executor.recover_restore_operation(
                rollback_intent_gap["state"], rollback_intent_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_rollback_intent", reverse_first),
            ))
            state = journal_state(rollback_intent_gap)
            assert state["phase"] == "RECOVERY_REQUIRED"
            assert state["resource_steps"][reverse_first] == "rollback_intent"
            assert rollback_intent_gap["proxy"].read_bytes() == b"frontend restored\n"
            recovered = executor.recover_restore_operation(
                rollback_intent_gap["state"], rollback_intent_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(rollback_intent_gap)
        finally:
            close(rollback_intent_gap)

        # Crash after a durable rolled_back result but before the transaction
        # terminal record. Re-entry must skip that resource and finish others.
        rolled_back_gap = fixture_module.fixture(base / "rolled-back-gap", "d" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both files applied")

            expect_crash(lambda: executor.run_restore_apply(
                rolled_back_gap["state"], rolled_back_gap["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            reverse_first = file_indexes(rolled_back_gap["plan"])[-1]
            expect_crash(lambda: executor.recover_restore_operation(
                rolled_back_gap["state"], rolled_back_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("after_rolled_back", reverse_first),
            ))
            state = journal_state(rolled_back_gap)
            assert state["resource_steps"][reverse_first] == "rolled_back"
            recovered = executor.recover_restore_operation(
                rolled_back_gap["state"], rolled_back_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(rolled_back_gap)
        finally:
            close(rolled_back_gap)

        # Crash after all resource results but before the transaction terminal
        # record. The next process re-verifies all targets before finalizing.
        terminal_gap = fixture_module.fixture(base / "terminal-gap", "e" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both files applied")

            expect_crash(lambda: executor.run_restore_apply(
                terminal_gap["state"], terminal_gap["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            expect_crash(lambda: executor.recover_restore_operation(
                terminal_gap["state"], terminal_gap["operation_id"],
                confirmed=True, fault_hook=crash_on("before_rollback_terminal", None),
            ))
            assert journal_state(terminal_gap)["phase"] == "APPLYING"
            recovered = executor.recover_restore_operation(
                terminal_gap["state"], terminal_gap["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(terminal_gap)
        finally:
            close(terminal_gap)

        # One externally changed resource must remain untouched while a later
        # independent resource is safely rolled back in reverse order.
        mixed_conflict = fixture_module.fixture(base / "mixed-conflict", "f" * 32)
        try:
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both files applied")

            expect_crash(lambda: executor.run_restore_apply(
                mixed_conflict["state"], mixed_conflict["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            # Alter metadata of the first resource, leaving the other resource
            # provably rollbackable.
            os.chmod(mixed_conflict["settings"], 0o640)
            settings_mode = mixed_conflict["settings"].stat().st_mode & 0o777
            result = executor.recover_restore_operation(
                mixed_conflict["state"], mixed_conflict["operation_id"], confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert mixed_conflict["settings"].read_bytes() == b"restored-application-settings\n"
            assert (mixed_conflict["settings"].stat().st_mode & 0o777) == settings_mode == 0o640
            assert mixed_conflict["proxy"].read_bytes() == b"frontend current\n"
            assert result["blockers"]
        finally:
            close(mixed_conflict)

        # Staging corruption after a partial Apply must not block rollback.
        # Recovery uses only durable archive/plan + verified before snapshot +
        # an independently classified destination/swap pair; it never opens
        # or trusts the damaged staging file.
        stage_tamper = fixture_module.fixture(base / "stage-tamper", "7" * 32)
        try:
            first = file_indexes(stage_tamper["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                stage_tamper["state"], stage_tamper["operation_id"],
                confirmed=True, fault_hook=crash_on("after_applied", first),
            ))
            staged = (
                stage_tamper["staging_parent"] / (".sd-restore-" + stage_tamper["operation_id"])
                / "opt" / "app" / "settings.yml"
            )
            staged.write_bytes(b"tampered-stage\n")
            recovered = executor.recover_restore_operation(
                stage_tamper["state"], stage_tamper["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert recovered["staging_verified"] is False
            assert recovered["staging_used_for_rollback"] is False
            assert_before_state(stage_tamper)
            assert staged.read_bytes() == b"tampered-stage\n"
        finally:
            close(stage_tamper)

        # Damaged staging before Apply still blocks the operation and leaves
        # PREPARED plus every target unchanged.
        stage_corrupt_before = fixture_module.fixture(base / "stage-corrupt-before", "6" * 32)
        try:
            staged = (
                stage_corrupt_before["staging_parent"] / (".sd-restore-" + stage_corrupt_before["operation_id"])
                / "opt" / "app" / "settings.yml"
            )
            staged.write_bytes(b"corrupted-before-apply\n")
            try:
                executor.run_restore_apply(
                    stage_corrupt_before["state"],
                    stage_corrupt_before["operation_id"], confirmed=True
                )
            except executor.RestoreExecutionError as exc:
                assert "staging" in str(exc) or "evidence" in str(exc)
            else:
                raise AssertionError("Apply accepted corrupted staging")
            assert journal_state(stage_corrupt_before)["phase"] == "PREPARED"
            assert_before_state(stage_corrupt_before)
        finally:
            close(stage_corrupt_before)

        # Multi-resource rollback with one externally changed resource and
        # damaged staging: only the independently proven resource is reverted.
        stage_corrupt_mixed = fixture_module.fixture(base / "stage-corrupt-mixed", "7" * 32)
        try:
            indexes = file_indexes(stage_corrupt_mixed["plan"])
            applied_count = 0

            def crash_after_second_result(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave multiple resources applied")

            expect_crash(lambda: executor.run_restore_apply(
                stage_corrupt_mixed["state"], stage_corrupt_mixed["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result,
            ))
            staged = (
                stage_corrupt_mixed["staging_parent"] / (".sd-restore-" + stage_corrupt_mixed["operation_id"])
                / "opt" / "app" / "settings.yml"
            )
            staged.write_bytes(b"corrupted multi-resource stage\n")
            external_payload = b"operator-owned external change\n"
            stage_corrupt_mixed["settings"].write_bytes(external_payload)
            result = executor.recover_restore_operation(
                stage_corrupt_mixed["state"], stage_corrupt_mixed["operation_id"], confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert stage_corrupt_mixed["settings"].read_bytes() == external_payload
            assert stage_corrupt_mixed["proxy"].read_bytes() == b"frontend current\n"
            assert staged.read_bytes() == b"corrupted multi-resource stage\n"
            assert result["blockers"]
        finally:
            close(stage_corrupt_mixed)

        # All files in a partially applied multi-resource transaction can be
        # rolled back without touching a damaged stage when snapshot and each
        # exchange pair remain independently provable.
        stage_corrupt_full = fixture_module.fixture(base / "stage-corrupt-full", "8" * 32)
        try:
            indexes = file_indexes(stage_corrupt_full["plan"])
            applied_count = 0

            def crash_after_second_result_full(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both resources applied")

            expect_crash(lambda: executor.run_restore_apply(
                stage_corrupt_full["state"], stage_corrupt_full["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result_full,
            ))
            staged = (
                stage_corrupt_full["staging_parent"] / (".sd-restore-" + stage_corrupt_full["operation_id"])
                / "opt" / "app" / "settings.yml"
            )
            staged.write_bytes(b"untrusted staged bytes\n")
            result = executor.recover_restore_operation(
                stage_corrupt_full["state"], stage_corrupt_full["operation_id"], confirmed=True
            )
            assert result["phase"] == "ROLLED_BACK", result
            assert_before_state(stage_corrupt_full)
            assert staged.read_bytes() == b"untrusted staged bytes\n"
        finally:
            close(stage_corrupt_full)

        # Staging is corrupted during an interrupted multi-resource rollback:
        # the first reverse-order resource is already rolled back, then the
        # process dies. A fresh Recovery must not reopen staging and must finish
        # the remaining proven resource.
        stage_corrupt_during_rollback = fixture_module.fixture(
            base / "stage-corrupt-during-rollback", "c" * 32
        )
        try:
            indexes = file_indexes(stage_corrupt_during_rollback["plan"])
            applied_count = 0

            def crash_after_second_result_during(point: str, index: int | None) -> None:
                nonlocal applied_count
                if point == "after_applied":
                    applied_count += 1
                    if applied_count == 2:
                        raise InjectedCrash("leave both files applied before rollback")

            expect_crash(lambda: executor.run_restore_apply(
                stage_corrupt_during_rollback["state"],
                stage_corrupt_during_rollback["operation_id"],
                confirmed=True, fault_hook=crash_after_second_result_during,
            ))
            staged = (
                stage_corrupt_during_rollback["staging_parent"]
                / (".sd-restore-" + stage_corrupt_during_rollback["operation_id"])
                / "opt" / "app" / "settings.yml"
            )
            damaged_stage = b"stage damaged during reverse rollback\n"

            def damage_stage_after_first_rollback(point: str, index: int | None) -> None:
                if point == "after_rolled_back":
                    staged.write_bytes(damaged_stage)
                    raise InjectedCrash("interrupt after first reverse-order rollback result")

            expect_crash(lambda: executor.recover_restore_operation(
                stage_corrupt_during_rollback["state"],
                stage_corrupt_during_rollback["operation_id"],
                confirmed=True,
                fault_hook=damage_stage_after_first_rollback,
            ))
            intermediate = journal_state(stage_corrupt_during_rollback)
            assert intermediate["resource_steps"][indexes[-1]] == "rolled_back"
            assert intermediate["resource_steps"][indexes[0]] == "applied"
            assert staged.read_bytes() == damaged_stage
            recovered = executor.recover_restore_operation(
                stage_corrupt_during_rollback["state"],
                stage_corrupt_during_rollback["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(stage_corrupt_during_rollback)
            assert staged.read_bytes() == damaged_stage
        finally:
            close(stage_corrupt_during_rollback)

        # A real subprocess exit after a deterministic partial chunk write
        # preserves the before target and unknown partial swap; Recovery fails closed.
        abrupt_copy = fixture_module.fixture(base / "abrupt-copy", "9" * 32)
        try:
            first = file_indexes(abrupt_copy["plan"])[0]
            state_path = str(abrupt_copy["state"])
            operation_id = abrupt_copy["operation_id"]
            close(abrupt_copy)
            code = (
                "import os,sys; import backup_restore_publication as p; "
                "import backup_restore_executor as e; p.CHUNK_SIZE=8; "
                "def_hook = None\n"
                "def hook(point,index):\n"
                "    if point == 'publication_after_copy_chunk': os._exit(73)\n"
                "e.run_restore_apply(sys.argv[1],sys.argv[2],confirmed=True,fault_hook=hook)"
            )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT / "lib") + os.pathsep + env.get("PYTHONPATH", "")
            child = subprocess.run(
                [sys.executable, "-c", code, state_path, operation_id],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=60,
            )
            assert child.returncode == 73, (child.returncode, child.stdout, child.stderr)
            swap = abrupt_copy["settings"].parent / publication.resource_temp_name(operation_id, first)
            assert swap.exists() and swap.stat().st_size == 8
            partial_bytes = swap.read_bytes()
            assert abrupt_copy["settings"].read_bytes() == b"current-application-settings\n"
            result = executor.recover_restore_operation(
                abrupt_copy["state"], operation_id, confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert swap.read_bytes() == partial_bytes
            assert abrupt_copy["settings"].read_bytes() == b"current-application-settings\n"
        finally:
            close(abrupt_copy)

        # A real subprocess exit after complete swap durability but before
        # apply_ready proves the intent->swap->ready crash window.
        abrupt_ready = fixture_module.fixture(base / "abrupt-ready", "a" * 32)
        try:
            first = file_indexes(abrupt_ready["plan"])[0]
            state_path = str(abrupt_ready["state"])
            operation_id = abrupt_ready["operation_id"]
            close(abrupt_ready)
            code = (
                "import os,sys; import backup_restore_executor as e\n"
                "def hook(point,index):\n"
                "    if point == 'after_swap_created_before_ready': os._exit(74)\n"
                "e.run_restore_apply(sys.argv[1],sys.argv[2],confirmed=True,fault_hook=hook)"
            )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT / "lib") + os.pathsep + env.get("PYTHONPATH", "")
            child = subprocess.run(
                [sys.executable, "-c", code, state_path, operation_id],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=60,
            )
            assert child.returncode == 74, (child.returncode, child.stdout, child.stderr)
            swap = abrupt_ready["settings"].parent / publication.resource_temp_name(operation_id, first)
            assert swap.exists()
            assert swap.read_bytes() == b"restored-application-settings\n"
            result = executor.recover_restore_operation(
                abrupt_ready["state"], operation_id, confirmed=True
            )
            assert result["phase"] == "ROLLED_BACK", result
            assert_before_state(abrupt_ready)
            assert swap.exists(), "verified after-state swap evidence must remain retained"
        finally:
            close(abrupt_ready)

        # An operation-specific swap-name collision is never overwritten by
        # Apply, even when the file contains the exact marker bytes of an actor.
        swap_collision = fixture_module.fixture(base / "swap-collision", "8" * 32)
        try:
            first = file_indexes(swap_collision["plan"])[0]
            swap = swap_collision["settings"].parent / publication.resource_temp_name(
                swap_collision["operation_id"], first
            )
            marker = b"operator-owned swap collision\n"
            swap.write_bytes(marker)
            try:
                executor.run_restore_apply(
                    swap_collision["state"], swap_collision["operation_id"], confirmed=True
                )
            except executor.RestoreExecutionError:
                pass
            else:
                raise AssertionError("Apply overwrote an operator-owned swap collision")
            assert swap.read_bytes() == marker
            assert_before_state(swap_collision)
            assert journal_state(swap_collision)["phase"] == "PREPARED"
        finally:
            close(swap_collision)

        # A FIFO substituted for an applied destination is an ambiguous
        # external object. Recovery must not open it blocking or replace it.
        fifo_target = fixture_module.fixture(base / "fifo-target", "9" * 32)
        try:
            first = file_indexes(fifo_target["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                fifo_target["state"], fifo_target["operation_id"],
                confirmed=True, fault_hook=crash_on("after_applied", first),
            ))
            fifo_target["settings"].unlink()
            os.mkfifo(fifo_target["settings"], 0o600)
            result = executor.recover_restore_operation(
                fifo_target["state"], fifo_target["operation_id"], confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert fifo_target["settings"].is_fifo()
            assert result["blockers"]
        finally:
            close(fifo_target)

        # A destination changed by an external actor is a conflict, not a
        # rollback target. Recovery preserves the external bytes and evidence.
        external = fixture_module.fixture(base / "external-change", "a" * 32)
        try:
            first = file_indexes(external["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                external["state"], external["operation_id"],
                confirmed=True, fault_hook=crash_on("after_applied", first),
            ))
            external_payload = b"operator-owned external change\n"
            external["settings"].write_bytes(external_payload)
            result = executor.recover_restore_operation(
                external["state"], external["operation_id"], confirmed=True
            )
            assert result["phase"] == "RECOVERY_REQUIRED", result
            assert external["settings"].read_bytes() == external_payload
            assert result["blockers"]
        finally:
            close(external)

        # Structurally valid journal edits that rebind a resource path away
        # from the durable plan must be rejected before destination mutation.
        journal_tamper = fixture_module.fixture(base / "journal-tamper", "d" * 32)
        try:
            first = file_indexes(journal_tamper["plan"])[0]
            expect_crash(lambda: executor.run_restore_apply(
                journal_tamper["state"], journal_tamper["operation_id"],
                confirmed=True, fault_hook=crash_on("after_applied", first),
            ))
            journal_path = journal_tamper["state"] / "backup-operations.jsonl"
            original_journal = journal_path.read_bytes()
            records = [json.loads(line) for line in original_journal.splitlines()]
            changed_records = 0
            for record in records:
                if (
                    record.get("event") == "restore_resource"
                    and record.get("resource_index") == first
                ):
                    record["resource_path"] = "opt/app/attacker-selected.yml"
                    changed_records += 1
            assert changed_records >= 3
            journal_path.write_bytes(b"".join(
                json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8") + b"\n"
                for record in records
            ))
            os.chmod(journal_path, 0o600)
            target_after_apply = journal_tamper["settings"].read_bytes()
            try:
                executor.recover_restore_operation(
                    journal_tamper["state"], journal_tamper["operation_id"], confirmed=True
                )
            except executor.RestoreExecutionError as exc:
                assert "immutable plan" in str(exc) or "resource" in str(exc)
            else:
                raise AssertionError("Recovery accepted journal resource binding tampering")
            assert journal_tamper["settings"].read_bytes() == target_after_apply
            journal_path.write_bytes(original_journal)
            os.chmod(journal_path, 0o600)
            recovered = executor.recover_restore_operation(
                journal_tamper["state"], journal_tamper["operation_id"], confirmed=True
            )
            assert recovered["phase"] == "ROLLED_BACK", recovered
            assert_before_state(journal_tamper)
        finally:
            close(journal_tamper)

        # An absent-before/now-missing target is still blocked before APPLYING.
        absent = fixture_module.fixture(base / "absent-target", "b" * 32)
        try:
            absent["settings"].unlink()
            try:
                executor.run_restore_apply(
                    absent["state"], absent["operation_id"], confirmed=True
                )
            except executor.RestoreExecutionError:
                pass
            else:
                raise AssertionError("Apply accepted an absent target")
            assert journal_state(absent)["phase"] == "PREPARED"
            assert not absent["settings"].exists()
        finally:
            close(absent)

        # Complete but semantically invalid JSON cannot be certified as a
        # valid journal prefix.
        semantic_state_dir = base / "journal-semantic-state"
        semantic_state_dir.mkdir(mode=0o700)
        os.chmod(semantic_state_dir, 0o700)
        semantic_journal = semantic_state_dir / "backup-operations.jsonl"
        semantically_bad = (
            json.dumps({
                "schema": 1,
                "operation_id": "f" * 32,
                "event": "not-a-supported-event",
                "plan_digest": "0" * 64,
            }, sort_keys=True) + "\n"
        ).encode()
        fd = os.open(semantic_journal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, semantically_bad)
            os.fsync(fd)
        finally:
            os.close(fd)
        semantic_diagnosis = diagnose_journal_tail(semantic_state_dir)
        assert semantic_diagnosis["tail_status"] == "malformed_complete_record"
        assert semantic_diagnosis["valid_prefix_bytes"] == 0
        assert semantic_diagnosis["semantic_validation_passed"] is True
        assert semantic_diagnosis["journal_semantically_valid"] is False
        assert semantic_diagnosis["json_complete_prefix_bytes"] == 0

        # Torn JSONL diagnosis is read-only and records an exact valid-prefix
        # boundary. Forensic preservation copies exact bytes without truncation.
        journal_state_dir = base / "journal-tail-state"
        evidence_dir = base / "journal-tail-evidence"
        journal_state_dir.mkdir(mode=0o700)
        evidence_dir.mkdir(mode=0o700)
        os.chmod(journal_state_dir, 0o700)
        os.chmod(evidence_dir, 0o700)
        journal_path = journal_state_dir / "backup-operations.jsonl"
        complete_prefix = (
            json.dumps({
                "schema": 1,
                "operation_id": "f" * 32,
                "event": "started",
                "plan_digest": "0" * 64,
            }, sort_keys=True) + "\n"
        ).encode()
        torn_tail = b'{"event":"restore_resource","step":"applied","resource_index":'
        original_bytes = complete_prefix + torn_tail
        fd = os.open(journal_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, original_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)
        diagnosis = diagnose_journal_tail(journal_state_dir)
        assert diagnosis["tail_status"] == "unterminated_trailing_record", diagnosis
        assert diagnosis["valid_prefix_bytes"] == len(complete_prefix)
        assert diagnosis["valid_prefix_sha256"] == __import__("hashlib").sha256(complete_prefix).hexdigest()
        assert diagnosis["safe_to_truncate"] is False
        assert journal_path.read_bytes() == original_bytes

        try:
            preserve_journal_forensics(
                journal_state_dir, evidence_dir, confirmation="WRONG"
            )
        except JournalTailRepairError:
            pass
        else:
            raise AssertionError("forensic copy proceeded without typed confirmation")
        preserved = preserve_journal_forensics(
            journal_state_dir, evidence_dir, confirmation=PRESERVE_CONFIRMATION
        )
        forensic_path = evidence_dir / preserved["forensic_name"]
        assert forensic_path.read_bytes() == original_bytes
        assert preserved["source_sha256"] == preserved["forensic_sha256"]
        assert preserved["repair_performed"] is False
        assert journal_path.read_bytes() == original_bytes
        evidence_manifest_path = evidence_dir / preserved["evidence_manifest_name"]
        evidence_manifest = json.loads(evidence_manifest_path.read_text(encoding="utf-8"))
        assert evidence_manifest["source_journal_sha256"] == preserved["source_sha256"]
        assert evidence_manifest["valid_prefix_bytes"] == len(complete_prefix)
        assert evidence_manifest["valid_prefix_sha256"] == diagnosis["valid_prefix_sha256"]
        assert evidence_manifest["tail_sha256"] == diagnosis["tail_sha256"]
        assert evidence_manifest["repair_performed"] is False

        try:
            repair_torn_journal_tail(
                journal_state_dir,
                confirmation=REPAIR_CONFIRMATION,
                forensic_sha256=preserved["forensic_sha256"],
            )
        except JournalTailRepairError as exc:
            assert "authenticated external append checkpoint" in str(exc)
        else:
            raise AssertionError("journal tail repair truncated bytes without an authenticated checkpoint")
        assert journal_path.read_bytes() == original_bytes
        assert forensic_path.read_bytes() == original_bytes

    print("Journal-driven Restore Apply / Recovery / Rollback fault tests passed.")


if __name__ == "__main__":
    main()
