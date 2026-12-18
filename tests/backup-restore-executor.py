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

    print("Journal-driven Restore Apply / Recovery / Rollback fault tests passed.")


if __name__ == "__main__":
    main()
