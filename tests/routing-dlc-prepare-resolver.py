#!/usr/bin/env python3
"""Read-only routing.dlc.prepare resolver regressions."""
from __future__ import annotations

import fcntl
import multiprocessing
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import dlc_prepare
from management.action_contracts import ConfigFileState, ObservedResourceState, action_plan_from_dict


def git(path: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(path), *args], check=True,
                          capture_output=True, text=True).stdout.strip()



def _revalidation_waiter(plan_payload, attempted, finished, outcome):
    plan = action_plan_from_dict(plan_payload)
    attempted.set()
    try:
        with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
            outcome.put("unexpectedly accepted stale observation")
    except dlc_prepare.RoutingDLCPreparePlanError as exc:
        outcome.put(str(exc))
    finally:
        finished.set()


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.local = self.root / "source"
        self.local.mkdir()
        git_init = subprocess.run(["git", "init", "-b", "main", str(self.local)],
                                  check=True, capture_output=True, text=True)
        git(self.local, "config", "user.email", "test@example.invalid")
        git(self.local, "config", "user.name", "Resolver Test")
        (self.local / "tracked.txt").write_text("baseline\n", encoding="utf-8")
        self.local_manifest = self.local / dlc_prepare.generation_source.MANIFEST_RELATIVE
        self.local_manifest.parent.mkdir(parents=True, exist_ok=True)
        self.local_manifest.write_text("manifest fixture\n", encoding="utf-8")
        git(self.local, "add", "tracked.txt", str(self.local_manifest.relative_to(self.local)))
        git(self.local, "commit", "-m", "baseline")
        git(self.local, "remote", "add", "origin", "https://github.com/example/source.git")
        self.commit = git(self.local, "rev-parse", "HEAD")
        self.config = self.root / "generation-source.yaml"
        self.provider = self.root / "provider.yaml"
        self.overrides = self.root / "overrides.yaml"
        self.snapshot = self.root / "snapshot"
        self.dlc_state = self.root / "state"
        self.dlc_target = self.dlc_state / "routing" / "sources" / "domain-list-community"
        self.bare = self.root / "remote.git"
        subprocess.run(["git", "clone", "--bare", str(self.local), str(self.bare)],
                       check=True, capture_output=True, text=True)
        self.manifest = {
            "dlc": {
                "repository": "https://github.com/v2fly/domain-list-community.git",
                "release": "20261214000000",
                "commit": "a" * 40,
                "tags": ["geolocation-!cn"],
            }
        }

    def tearDown(self):
        self.temp.cleanup()

    def build(self, mode="local", repository_url="https://github.com/example/source.git"):
        patches = [
            mock.patch.object(dlc_prepare.generation_source, "read_source_config",
                              return_value={"schema_version": 1, "source": mode}),
            mock.patch.object(dlc_prepare.generation_source, "_source_config_fingerprint",
                              return_value="b" * 64),
            mock.patch.object(dlc_prepare, "load_provider_config", return_value=(None, None)),
            mock.patch.object(dlc_prepare, "load_source_override", return_value=(None, None)),
            mock.patch.object(dlc_prepare, "load_source_manifest", return_value=self.manifest),
            mock.patch.object(dlc_prepare, "checkout_path", return_value=self.dlc_target),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        active_branch = mock.patch.object(dlc_prepare.generation_source, "_active_branch", return_value="main")
        active_branch.start()
        self.addCleanup(active_branch.stop)
        return dlc_prepare.build_routing_dlc_prepare_plan(
            generation_config_path=self.config,
            generation_snapshot_path=self.snapshot,
            dlc_state_dir=self.dlc_state,
            provider_config_path=self.provider,
            overrides_path=self.overrides,
            local_repository_root=self.local,
            repository_url=repository_url,
        )


    def test_local_manifest_change_after_plan_is_rejected(self):
        plan = self.build("local")
        self.local_manifest.write_text("changed manifest after plan\n", encoding="utf-8")
        with self.assertRaisesRegex(
            dlc_prepare.RoutingDLCPreparePlanError,
            "stale configuration observation \\(generation.manifest\\)",
        ):
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:generation"):
                self.fail("stale local manifest was accepted")

    def test_generation_snapshot_apply_checks_out_exact_planned_commit(self):
        with mock.patch.object(
            dlc_prepare, "_github_source",
            return_value=(self.commit, self.manifest),
        ), mock.patch.object(
            dlc_prepare.generation_source, "MANIFEST_RELATIVE", Path("tracked.txt"),
        ):
            plan = self.build("github", self.bare.as_uri())
            outcome = dlc_prepare.apply_generation_snapshot(plan)

        self.assertEqual(outcome.status, "succeeded")
        self.assertTrue(outcome.changed)
        self.assertEqual(git(self.snapshot, "rev-parse", "HEAD"), self.commit)
        self.assertEqual(
            git(self.snapshot, "remote", "get-url", "origin"),
            self.bare.as_uri(),
        )
        self.assertEqual(git(self.snapshot, "status", "--porcelain"), "")

    def test_generation_apply_deepens_existing_shallow_snapshot_before_fast_forward_check(self):
        subprocess.run(
            ["git", "clone", "--quiet", "--depth=1", "--branch", "main",
             self.bare.as_uri(), str(self.snapshot)],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(git(self.snapshot, "rev-parse", "--is-shallow-repository"), "true")
        (self.local / "tracked.txt").write_text("forward generation commit\\n", encoding="utf-8")
        git(self.local, "add", "tracked.txt")
        git(self.local, "commit", "-m", "advance generation snapshot")
        git(self.local, "push", self.bare.as_uri(), "main")
        new_commit = git(self.local, "rev-parse", "HEAD")

        with mock.patch.object(
            dlc_prepare, "_github_source",
            return_value=(new_commit, self.manifest),
        ), mock.patch.object(
            dlc_prepare.generation_source, "MANIFEST_RELATIVE", Path("tracked.txt"),
        ):
            plan = self.build("github", self.bare.as_uri())
            outcome = dlc_prepare.apply_generation_snapshot(plan)

        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(git(self.snapshot, "rev-parse", "HEAD"), new_commit)
        self.assertEqual(git(self.snapshot, "rev-parse", "--is-shallow-repository"), "false")

    def test_generation_apply_rejects_non_fast_forward_snapshot_update(self):
        # Create an existing managed snapshot at the current commit.
        subprocess.run(
            ["git", "clone", "--quiet", self.bare.as_uri(), str(self.snapshot)],
            check=True, capture_output=True, text=True,
        )
        old_head = git(self.snapshot, "rev-parse", "HEAD")

        # Publish an unrelated commit in the same remote object database.
        git(self.local, "checkout", "--orphan", "unrelated")
        (self.local / "tracked.txt").write_text("unrelated history\\n", encoding="utf-8")
        git(self.local, "add", "tracked.txt")
        git(self.local, "commit", "-m", "unrelated generation history")
        unrelated = git(self.local, "rev-parse", "HEAD")
        git(self.local, "push", self.bare.as_uri(), "HEAD:refs/heads/unrelated")

        with mock.patch.object(
            dlc_prepare, "_github_source",
            return_value=(unrelated, self.manifest),
        ), mock.patch.object(
            dlc_prepare.generation_source, "MANIFEST_RELATIVE", Path("tracked.txt"),
        ):
            plan = self.build("github", self.bare.as_uri())
            outcome = dlc_prepare.apply_generation_snapshot(plan)

        self.assertEqual(outcome.status, "failed")
        self.assertFalse(outcome.changed)
        self.assertEqual(git(self.snapshot, "rev-parse", "HEAD"), old_head)
        self.assertEqual(git(self.snapshot, "status", "--porcelain"), "")

    def test_generation_snapshot_lock_is_held_during_clone_mutation(self):
        real_run = subprocess.run
        observed_lock = {"held": False}
        with mock.patch.object(
            dlc_prepare, "_github_source",
            return_value=(self.commit, self.manifest),
        ), mock.patch.object(
            dlc_prepare.generation_source, "MANIFEST_RELATIVE", Path("tracked.txt"),
        ):
            plan = self.build("github", self.bare.as_uri())
            generation_resource = next(
                item for item in plan.resources if item.resource_id == "checkout:generation"
            )
            lock_path = dlc_prepare._resource_lock_path(generation_resource)

            def inspect_lock_then_run(args, *positional, **kwargs):
                if args[:2] == ["git", "clone"]:
                    fd = os.open(lock_path, os.O_RDWR)
                    try:
                        with self.assertRaises(BlockingIOError):
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        observed_lock["held"] = True
                    finally:
                        os.close(fd)
                return real_run(args, *positional, **kwargs)

            with mock.patch.object(dlc_prepare.subprocess, "run", side_effect=inspect_lock_then_run):
                outcome = dlc_prepare.apply_generation_snapshot(plan)

        self.assertTrue(observed_lock["held"])
        self.assertEqual(outcome.status, "succeeded")

    def test_generation_apply_uses_planned_sha_after_branch_moves(self):
        with mock.patch.object(
            dlc_prepare, "_github_source",
            return_value=(self.commit, self.manifest),
        ), mock.patch.object(
            dlc_prepare.generation_source, "MANIFEST_RELATIVE", Path("tracked.txt"),
        ):
            plan = self.build("github", self.bare.as_uri())
            (self.local / "tracked.txt").write_text("new branch tip\\n", encoding="utf-8")
            git(self.local, "add", "tracked.txt")
            git(self.local, "commit", "-m", "advance branch after plan")
            git(self.local, "push", self.bare.as_uri(), "main")
            self.assertNotEqual(git(self.bare, "rev-parse", "refs/heads/main"), self.commit)

            outcome = dlc_prepare.apply_generation_snapshot(plan)

        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual(git(self.snapshot, "rev-parse", "HEAD"), self.commit)

    def test_dlc_checkout_apply_checks_out_exact_planned_commit(self):
        self.manifest["dlc"]["repository"] = self.bare.as_uri()
        self.manifest["dlc"]["commit"] = self.commit
        plan = self.build("local")
        outcome = dlc_prepare.apply_dlc_checkout(plan)

        self.assertEqual(outcome.status, "succeeded")
        self.assertTrue(outcome.changed)
        self.assertEqual(git(self.dlc_target, "rev-parse", "HEAD"), self.commit)
        self.assertEqual(
            git(self.dlc_target, "remote", "get-url", "origin"),
            self.bare.as_uri(),
        )
        self.assertEqual(git(self.dlc_target, "status", "--porcelain"), "")

        refreshed_plan = self.build("local")
        rerun = dlc_prepare.apply_dlc_checkout(refreshed_plan)
        self.assertEqual(rerun.status, "succeeded")
        self.assertFalse(rerun.changed)

    def test_dlc_checkout_lock_is_held_during_clone_mutation(self):
        self.manifest["dlc"]["repository"] = self.bare.as_uri()
        self.manifest["dlc"]["commit"] = self.commit
        plan = self.build("local")
        lock_path = self.dlc_target.parent / ("." + self.dlc_target.name + ".lock")
        real_run = subprocess.run
        observed_lock = {"held": False}

        def inspect_lock_then_run(args, *positional, **kwargs):
            if args[:2] == ["git", "clone"]:
                fd = os.open(lock_path, os.O_RDWR)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    observed_lock["held"] = True
                finally:
                    os.close(fd)
            return real_run(args, *positional, **kwargs)

        with mock.patch.object(dlc_prepare.subprocess, "run", side_effect=inspect_lock_then_run):
            outcome = dlc_prepare.apply_dlc_checkout(plan)

        self.assertEqual(outcome.status, "succeeded")
        self.assertTrue(observed_lock["held"])

    def test_dlc_checkout_apply_rolls_back_existing_checkout_on_failure(self):
        self.manifest["dlc"]["repository"] = self.bare.as_uri()
        subprocess.run(
            ["git", "clone", "--quiet", self.bare.as_uri(), str(self.dlc_target)],
            check=True, capture_output=True, text=True,
        )
        old_commit = git(self.dlc_target, "rev-parse", "HEAD")
        (self.local / "tracked.txt").write_text("advanced tip\\n", encoding="utf-8")
        git(self.local, "add", "tracked.txt")
        git(self.local, "commit", "-m", "advance DLC source")
        git(self.local, "push", self.bare.as_uri(), "main")
        new_commit = git(self.local, "rev-parse", "HEAD")
        self.manifest["dlc"]["commit"] = new_commit
        plan = self.build("local")

        original_git = dlc_prepare._git
        def fail_target_checkout(root, *args, **kwargs):
            if args[:3] == ("checkout", "--quiet", "--detach") and args[3] == new_commit:
                raise dlc_prepare.RoutingDLCPreparePlanError("injected checkout failure")
            return original_git(root, *args, **kwargs)

        with mock.patch.object(dlc_prepare, "_git", side_effect=fail_target_checkout):
            outcome = dlc_prepare.apply_dlc_checkout(plan)

        self.assertEqual(outcome.status, "failed")
        self.assertEqual(git(self.dlc_target, "rev-parse", "HEAD"), old_commit)
        self.assertEqual(git(self.dlc_target, "status", "--porcelain"), "")

    def test_dlc_checkout_apply_reports_recovery_when_rollback_fails(self):
        self.manifest["dlc"]["repository"] = self.bare.as_uri()
        subprocess.run(
            ["git", "clone", "--quiet", self.bare.as_uri(), str(self.dlc_target)],
            check=True, capture_output=True, text=True,
        )
        (self.local / "tracked.txt").write_text("advanced tip\\n", encoding="utf-8")
        git(self.local, "add", "tracked.txt")
        git(self.local, "commit", "-m", "advance DLC source")
        git(self.local, "push", self.bare.as_uri(), "main")
        new_commit = git(self.local, "rev-parse", "HEAD")
        self.manifest["dlc"]["commit"] = new_commit
        plan = self.build("local")

        def fail_all_checkouts(root, *args, **kwargs):
            if args[:3] == ("checkout", "--quiet", "--detach"):
                raise dlc_prepare.RoutingDLCPreparePlanError("injected checkout failure")
            return original_git(root, *args, **kwargs)

        original_git = dlc_prepare._git
        with mock.patch.object(dlc_prepare, "_git", side_effect=fail_all_checkouts):
            outcome = dlc_prepare.apply_dlc_checkout(plan)

        self.assertEqual(outcome.status, "recovery_required")
        self.assertEqual(outcome.recovery_reference, str(self.dlc_target))

    def test_orchestrator_preserves_generation_success_when_dlc_fails(self):
        plan = self.build("local")
        generation = dlc_prepare.ResourceOutcome(
            "checkout:generation", "succeeded", True, "GENERATION_SNAPSHOT_VERIFIED"
        )
        dlc = dlc_prepare.ResourceOutcome(
            "checkout:dlc", "failed", False, "DLC_CHECKOUT_APPLY_FAILED"
        )
        with mock.patch.object(dlc_prepare, "apply_generation_snapshot", return_value=generation), \
             mock.patch.object(dlc_prepare, "apply_dlc_checkout", return_value=dlc):
            result = dlc_prepare.execute_routing_dlc_prepare(plan)

        self.assertEqual(result.status.value, "partial")
        self.assertEqual(result.exit_code, 3)
        self.assertTrue(result.changed)
        self.assertEqual(
            [item.resource_id for item in result.resource_outcomes],
            ["checkout:generation", "checkout:dlc"],
        )
        self.assertEqual(
            [item.status for item in result.resource_outcomes],
            ["succeeded", "failed"],
        )

    def test_orchestrator_stops_after_generation_recovery_required(self):
        plan = self.build("local")
        generation = dlc_prepare.ResourceOutcome(
            "checkout:generation", "recovery_required", True,
            "GENERATION_SNAPSHOT_ROLLBACK_FAILED", str(self.snapshot),
        )
        with mock.patch.object(dlc_prepare, "apply_generation_snapshot", return_value=generation), \
             mock.patch.object(dlc_prepare, "apply_dlc_checkout") as apply_dlc:
            result = dlc_prepare.execute_routing_dlc_prepare(plan)

        self.assertEqual(result.status.value, "recovery_required")
        self.assertEqual(result.exit_code, 2)
        self.assertEqual(result.recovery_reference, str(self.snapshot))
        apply_dlc.assert_not_called()

    def test_config_observation_binds_present_and_absent_files(self):
        import hashlib
        present = self.root / "settings.yaml"
        present.write_text("source: local\n", encoding="utf-8")
        os.chmod(present, 0o600)
        observed = dlc_prepare.observe_config_file(present, "settings")
        self.assertEqual(observed.observed_state, ConfigFileState.PRESENT)
        self.assertEqual(observed.content_sha256, hashlib.sha256(b"source: local\n").hexdigest())
        self.assertEqual(observed.mode, 0o600)
        self.assertEqual(observed.size_bytes, len(b"source: local\n"))
        absent = dlc_prepare.observe_config_file(self.root / "absent.yaml", "absent")
        self.assertEqual(absent.observed_state, ConfigFileState.ABSENT)
        self.assertIsNone(absent.content_sha256)

    def test_config_observation_rejects_symlink_file_and_parent(self):
        real = self.root / "real.yaml"
        real.write_text("safe: true\n", encoding="utf-8")
        link = self.root / "linked.yaml"
        link.symlink_to(real)
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "cannot safely open"):
            dlc_prepare.observe_config_file(link, "linked")
        parent = self.root / "linked-parent"
        parent.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "unsafe configuration path"):
            dlc_prepare.observe_config_file(parent / "real.yaml", "parent-link")

    def test_config_observation_rejects_non_regular_file(self):
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "not regular"):
            dlc_prepare.observe_config_file(self.root, "directory")

    def test_secure_config_reader_returns_the_hashed_bytes(self):
        import hashlib
        target = self.root / "secure.yaml"
        original = b"source: local\\n"
        target.write_bytes(original)
        raw, observation = dlc_prepare.read_config_file_secure(target, "secure")
        target.write_bytes(b"source: github\\n")
        self.assertEqual(raw, original)
        self.assertEqual(
            observation.content_sha256,
            hashlib.sha256(original).hexdigest(),
        )
 
    def test_planner_rejects_config_mutation_during_resolution(self):
        original = dlc_prepare.read_config_file_secure
        calls = 0

        def read_with_mutation(path, config_id):
            nonlocal calls
            result = original(path, config_id)
            calls += 1
            if calls == 2:
                self.provider.write_text("provider changed during planning\\n", encoding="utf-8")
            return result

        with mock.patch.object(dlc_prepare, "read_config_file_secure", side_effect=read_with_mutation):
            with self.assertRaisesRegex(
                dlc_prepare.RoutingDLCPreparePlanError,
                "configuration changed while resolving",
            ):
                self.build("local")

    def test_local_source_is_external_and_read_only(self):
        before = git(self.local, "rev-parse", "HEAD")
        plan = self.build("local")
        self.assertEqual(plan.targets[0].ownership, "external")
        self.assertEqual(plan.targets[1].ownership, "managed")
        self.assertEqual(plan.resources[0].target_path, str(self.local))
        self.assertEqual(plan.resources[0].observed_state, ObservedResourceState.PRESENT)
        self.assertEqual(plan.resources[1].observed_state, ObservedResourceState.ABSENT)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), before)
        self.assertFalse(self.dlc_target.exists())
        self.assertFalse(self.snapshot.exists())
        self.assertTrue(plan.verify_digest())
        self.assertEqual(plan.to_dict()["schema_version"], 3)
        self.assertEqual({item.config_id for item in plan.config_files}, {"generation.selector", "source.provider", "source.overrides", "generation.manifest"})

    def test_local_dirty_source_is_observed_not_modified(self):
        (self.local / "tracked.txt").write_text("operator edit\n", encoding="utf-8")
        plan = self.build("local")
        self.assertFalse(plan.resources[0].worktree_clean)
        self.assertEqual((self.local / "tracked.txt").read_text(encoding="utf-8"), "operator edit\n")


    def test_github_source_resolves_remote_branch_without_touching_targets(self):
        plan = self.build("github", self.bare.as_uri())
        self.assertEqual(plan.targets[0].ownership, "managed")
        self.assertEqual(plan.resources[0].desired_commit, self.commit)
        self.assertEqual(plan.resources[0].observed_state, ObservedResourceState.ABSENT)
        self.assertFalse(self.snapshot.exists())
        self.assertFalse(self.dlc_target.exists())

    def test_github_source_cleanup_failure_fails_closed(self):
        temp_root = self.root / "resolver-temp"
        def make_temp_dir(prefix):
            temp_root.mkdir()
            return str(temp_root)
        with mock.patch.object(dlc_prepare.tempfile, "mkdtemp", side_effect=make_temp_dir), \
             mock.patch.object(dlc_prepare.shutil, "rmtree", side_effect=OSError("injected cleanup failure")):
            with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "temporary source cleanup failed"):
                self.build("github", self.bare.as_uri())
        self.assertTrue(temp_root.exists())

    def test_safe_path_normalizes_parent_components(self):
        candidate = self.root / "nested" / ".." / "normalized-target"
        self.assertEqual(
            dlc_prepare._safe_path(candidate, "test"),
            self.root / "normalized-target",
        )


    def _create_checkout(self, target: Path, origin: str):
        target.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-b", "main", str(target)],
                       check=True, capture_output=True, text=True)
        git(target, "config", "user.email", "test@example.invalid")
        git(target, "config", "user.name", "Resolver Test")
        (target / "tracked.txt").write_text("baseline\n", encoding="utf-8")
        git(target, "add", "tracked.txt")
        git(target, "commit", "-m", "baseline")
        git(target, "remote", "add", "origin", origin)

    def test_dlc_origin_mismatch_fails_closed(self):
        self._create_checkout(
            self.dlc_target,
            "https://github.com/attacker/domain-list-community.git",
        )
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "mismatched origin"):
            self.build("local")

    def test_dirty_dlc_checkout_is_observed_not_modified(self):
        expected_origin = self.manifest["dlc"]["repository"]
        self._create_checkout(self.dlc_target, expected_origin)
        (self.dlc_target / "tracked.txt").write_text("operator edit\n", encoding="utf-8")
        before = git(self.dlc_target, "rev-parse", "HEAD")
        plan = self.build("local")
        self.assertFalse(plan.resources[1].worktree_clean)
        self.assertEqual(plan.resources[1].observed_head, before)
        self.assertEqual(
            (self.dlc_target / "tracked.txt").read_text(encoding="utf-8"),
            "operator edit\n",
        )



    def test_multiprocess_waiter_revalidates_after_lock_release(self):
        plan = self.build("local")
        ctx = multiprocessing.get_context("spawn")
        attempted = ctx.Event()
        finished = ctx.Event()
        outcome = ctx.Queue()

        with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
            process = ctx.Process(
                target=_revalidation_waiter,
                args=(plan.to_dict(), attempted, finished, outcome),
            )
            process.start()
            self.assertTrue(attempted.wait(5), "child process did not start lock attempt")
            self.assertFalse(finished.wait(0.25), "child bypassed the resource lock")
            # Simulate another actor changing the target while the waiter is blocked.
            self._create_checkout(self.dlc_target, self.manifest["dlc"]["repository"])

        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join()
            self.fail("waiting process did not finish after lock release")
        self.assertEqual(process.exitcode, 0)
        self.assertIn("stale resource observation", outcome.get(timeout=2))

    def test_resource_lock_paths_match_existing_writer_lock_names(self):
        snapshot = self.root / "state" / "generation-source-checkout"
        dlc = self.root / "state" / "routing" / "sources" / "domain-list-community"
        self.assertEqual(
            dlc_prepare._resource_lock_path(type("R", (), {"target_path": str(snapshot)})()),
            snapshot.parent / ".generation-source-checkout.lock",
        )
        self.assertEqual(
            dlc_prepare._resource_lock_path(type("R", (), {"target_path": str(dlc)})()),
            dlc.parent / ".domain-list-community.lock",
        )

    def test_generation_and_dlc_resource_locks_are_independent(self):
        plan = self.build("github", self.bare.as_uri())
        generation = next(item for item in plan.resources if item.resource_id == "checkout:generation")
        dlc = next(item for item in plan.resources if item.resource_id == "checkout:dlc")
        generation_lock = dlc_prepare._resource_lock_path(generation)
        dlc_lock = dlc_prepare._resource_lock_path(dlc)
        self.assertNotEqual(generation_lock, dlc_lock)

        with dlc_prepare.locked_resource_revalidation(plan, "checkout:generation") as generation_state:
            self.assertEqual(generation_state.observed_state, ObservedResourceState.ABSENT)
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc") as dlc_state:
                self.assertEqual(dlc_state.observed_state, ObservedResourceState.ABSENT)

        for lock in (generation_lock, dlc_lock):
            self.assertTrue(lock.is_file())
            self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600)

    def test_locked_revalidation_rejects_changed_plan_config(self):
        plan = self.build("local")
        self.provider.write_text("provider changed after plan\\n", encoding="utf-8")
        with self.assertRaisesRegex(
            dlc_prepare.RoutingDLCPreparePlanError,
            "stale configuration observation",
        ):
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
                self.fail("changed config must fail before entering the apply body")

    def test_locked_revalidation_uses_shared_sibling_lock_and_accepts_fresh_state(self):
        plan = self.build("local")
        with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc") as observed:
            self.assertEqual(observed.observed_state, ObservedResourceState.ABSENT)
        lock = self.dlc_target.parent / ".domain-list-community.lock"
        self.assertTrue(lock.is_file())
        self.assertEqual(os.stat(lock).st_mode & 0o777, 0o600)

    def test_locked_revalidation_rejects_stale_dlc_target(self):
        plan = self.build("local")
        self._create_checkout(self.dlc_target, self.manifest["dlc"]["repository"])
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "stale resource observation"):
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
                self.fail("stale plan must not reach apply body")


    def test_locked_revalidation_rejects_preexisting_dirty_managed_checkout(self):
        self._create_checkout(self.dlc_target, self.manifest["dlc"]["repository"])
        (self.dlc_target / "tracked.txt").write_text("dirty\\n", encoding="utf-8")
        plan = self.build("local")
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "managed resource is dirty"):
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
                self.fail("dirty managed checkout must not reach apply body")

    def test_locked_revalidation_rejects_dirty_managed_checkout(self):
        self._create_checkout(self.dlc_target, self.manifest["dlc"]["repository"])
        plan = self.build("local")
        (self.dlc_target / "tracked.txt").write_text("dirty\\n", encoding="utf-8")
        with self.assertRaisesRegex(dlc_prepare.RoutingDLCPreparePlanError, "stale resource observation"):
            with dlc_prepare.locked_resource_revalidation(plan, "checkout:dlc"):
                self.fail("changed observation must fail before apply")

    def test_symlink_target_fails_closed(self):
        link = self.root / "snapshot"
        link.symlink_to(self.local, target_is_directory=True)
        with mock.patch.object(dlc_prepare.generation_source, "read_source_config",
                               return_value={"schema_version": 1, "source": "github"}):
            with self.assertRaises(dlc_prepare.RoutingDLCPreparePlanError):
                dlc_prepare.build_routing_dlc_prepare_plan(
                    generation_config_path=self.config, generation_snapshot_path=link,
                    dlc_state_dir=self.dlc_state, provider_config_path=self.provider,
                    overrides_path=self.overrides, local_repository_root=self.local,
                    repository_url="https://github.com/example/source.git",
                )


if __name__ == "__main__":
    unittest.main()
