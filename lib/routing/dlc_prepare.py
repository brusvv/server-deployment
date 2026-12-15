"""Read-only planner for routing.dlc.prepare."""
from __future__ import annotations

import fcntl
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from typing import Any, Iterator

from management.action_contracts import (ActionPlanV2, ActionPlanV3, ActionResult, ActionStatus,
                                         ConfigFileObservation, ConfigFileState, ObservedResourceState,
                                         ResourceObservation, ResourceOutcome)
from routing import generation_source
from routing.domain_sources import DEFAULT_OVERRIDE_FILE, load_source_override
from routing.source_provider import DEFAULT_PROVIDER_FILE, load_provider_config, checkout_path
from routing.whitelist.dlc import load_source_manifest


class RoutingDLCPreparePlanError(RuntimeError):
    """The read-only DLC prepare plan could not be resolved safely."""


_MISSING = hashlib.sha256(b"routing.dlc.prepare:missing:v1").hexdigest()
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _git(root: Path, *args: str, timeout: int = 60) -> str:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], check=True,
                                capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RoutingDLCPreparePlanError(f"Git observation failed for {root}: {exc}") from exc
    return result.stdout.strip()


def _safe_path(value: str | Path, label: str) -> Path:
    path = Path(os.path.abspath(Path(value).expanduser()))
    for part in (path, *path.parents):
        if part.is_symlink():
            raise RoutingDLCPreparePlanError(f"symlink in {label} path: {part}")
    return path


def _canonical_remote(value: str) -> str:
    value = value.strip()
    if value.startswith("git@github.com:"):
        value = "https://github.com/" + value.split(":", 1)[1]
    elif value.startswith("ssh://git@github.com/"):
        value = "https://github.com/" + value[len("ssh://git@github.com/"):]
    return value.removesuffix(".git").rstrip("/")


def _inspect(*, resource_id: str, kind: str, target: Path, repository: str,
             requested_ref: str, desired_commit: str) -> ResourceObservation:
    if not target.exists():
        return ResourceObservation(resource_id, kind, str(target), repository, requested_ref,
                                   desired_commit, ObservedResourceState.ABSENT)
    if not target.is_dir() or target.is_symlink():
        raise RoutingDLCPreparePlanError(f"{kind} target is not a real directory: {target}")
    head = _git(target, "rev-parse", "--verify", "HEAD^{commit}")
    origin = _git(target, "remote", "get-url", "origin")
    if not _SHA_RE.fullmatch(head) or not origin or _canonical_remote(origin) != _canonical_remote(repository):
        raise RoutingDLCPreparePlanError(f"{kind} checkout has an invalid HEAD or mismatched origin")
    clean = not bool(_git(target, "status", "--porcelain", "--untracked-files=all"))
    return ResourceObservation(resource_id, kind, str(target), repository, requested_ref,
                               desired_commit, ObservedResourceState.PRESENT, head, origin, clean)


def _github_source(repository: str, branch: str, provider_path: Path,
                   overrides_path: Path, provider_raw: bytes | None,
                   overrides_raw: bytes | None) -> tuple[str, dict[str, Any]]:
    temp_root = Path(tempfile.mkdtemp(prefix="sd-dlc-plan-"))
    source = temp_root / "source"
    primary: Exception | None = None
    try:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", "--no-checkout",
                        "--branch", branch, repository, str(source)],
                       check=True, capture_output=True, text=True, timeout=180)
        # Resolve the selected remote-tracking ref to an immutable object ID.
        # FETCH_HEAD is not a reliable checkout target after every clone transport
        # (notably local bare/file remotes); the branch ref created by --branch is.
        commit = _git(
            source, "rev-parse", "--verify",
            f"refs/remotes/origin/{branch}^{{commit}}",
        )
        if not _SHA_RE.fullmatch(commit):
            raise RoutingDLCPreparePlanError("remote generation source did not resolve to a full commit SHA")
        _git(source, "checkout", "--quiet", "--detach", commit)
        manifest = load_source_manifest(
            source / generation_source.MANIFEST_RELATIVE,
            overrides_path=overrides_path, provider_config_path=provider_path,
            repository_root=source, provider_config_raw=provider_raw,
            overrides_raw=overrides_raw,
        )
        return commit, manifest
    except Exception as exc:
        primary = exc
        if isinstance(exc, RoutingDLCPreparePlanError):
            raise
        raise RoutingDLCPreparePlanError(f"could not resolve GitHub generation source: {exc}") from exc
    finally:
        try:
            shutil.rmtree(temp_root)
        except OSError as cleanup:
            message = f"temporary source cleanup failed at {temp_root}: {cleanup}"
            if primary:
                message = f"{primary}; {message}"
            raise RoutingDLCPreparePlanError(message) from cleanup




def read_config_file_secure(path: str | Path, config_id: str) -> tuple[bytes | None, ConfigFileObservation]:
    """Read config bytes and fingerprint them from the same no-follow file descriptor."""
    candidate = Path(path)
    if not candidate.is_absolute() or candidate != Path(os.path.normpath(str(candidate))):
        raise RoutingDLCPreparePlanError("configuration path must be absolute and normalized")
    parts = candidate.parts
    if not parts or parts[0] != "/":
        raise RoutingDLCPreparePlanError("configuration path must be absolute")
    dir_fd = os.open("/", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    file_fd: int | None = None
    try:
        for component in parts[1:-1]:
            try:
                next_fd = os.open(component, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) |
                                  getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
            except FileNotFoundError:
                return None, ConfigFileObservation(config_id, str(candidate), ConfigFileState.ABSENT)
            except OSError as exc:
                raise RoutingDLCPreparePlanError(
                    f"unsafe configuration path component for {config_id}: {component}"
                ) from exc
            os.close(dir_fd)
            dir_fd = next_fd
        try:
            file_fd = os.open(parts[-1], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                              getattr(os, "O_CLOEXEC", 0), dir_fd=dir_fd)
        except FileNotFoundError:
            return None, ConfigFileObservation(config_id, str(candidate), ConfigFileState.ABSENT)
        except OSError as exc:
            raise RoutingDLCPreparePlanError(f"cannot safely open configuration file {config_id}") from exc
        before = os.fstat(file_fd)
        if not stat.S_ISREG(before.st_mode):
            raise RoutingDLCPreparePlanError(f"configuration file is not regular: {config_id}")
        if before.st_size > 4 * 1024 * 1024:
            raise RoutingDLCPreparePlanError(f"configuration file exceeds size limit: {config_id}")
        digest, size, chunks = hashlib.sha256(), 0, []
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            size += len(chunk)
            if size > 4 * 1024 * 1024:
                raise RoutingDLCPreparePlanError(f"configuration file exceeds size limit: {config_id}")
            digest.update(chunk)
            chunks.append(chunk)
        after = os.fstat(file_fd)
        before_identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
                           before.st_ctime_ns, before.st_mode)
        after_identity = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
                          after.st_ctime_ns, after.st_mode)
        if before_identity != after_identity or size != after.st_size:
            raise RoutingDLCPreparePlanError(f"configuration file changed while being observed: {config_id}")
        observation = ConfigFileObservation(
            config_id=config_id, path=str(candidate), observed_state=ConfigFileState.PRESENT,
            content_sha256=digest.hexdigest(), mode=stat.S_IMODE(after.st_mode), size_bytes=size,
        )
        return b"".join(chunks), observation
    finally:
        if file_fd is not None:
            os.close(file_fd)
        os.close(dir_fd)


def observe_config_file(path: str | Path, config_id: str) -> ConfigFileObservation:
    """Compatibility fingerprint API; planner uses secure bytes directly."""
    return read_config_file_secure(path, config_id)[1]


def revalidate_plan_config_files(plan: ActionPlanV3) -> None:
    """Reject a plan when any selector/provider/override input changed after resolution."""
    if not isinstance(plan, ActionPlanV3) or not plan.verify_digest():
        raise RoutingDLCPreparePlanError("invalid or tampered routing DLC prepare plan")
    current = tuple(
        read_config_file_secure(item.path, item.config_id)[1]
        for item in plan.config_files
    )
    if current != plan.config_files:
        changed = [
            expected.config_id
            for expected, observed in zip(plan.config_files, current)
            if expected != observed
        ]
        names = ", ".join(changed) or "configuration"
        raise RoutingDLCPreparePlanError(
            f"stale configuration observation ({names}); rebuild the plan before applying"
        )


def _resource_lock_path(resource: ResourceObservation) -> Path:
    target = Path(resource.target_path)
    return target.parent / ("." + target.name + ".lock")


@contextmanager
def locked_resource_revalidation(
    plan: ActionPlanV2 | ActionPlanV3,
    resource_id: str,
) -> Iterator[ResourceObservation]:
    """Hold the writer's existing resource lock and reject a stale observation.

    External resources are read-only inputs and are re-observed without acquiring
    a managed-checkout lock. Managed resources use the exact sibling lock path
    shared by generation_source and protection_manager.
    """
    if not isinstance(plan, (ActionPlanV2, ActionPlanV3)) or not plan.verify_digest():
        raise RoutingDLCPreparePlanError("invalid or tampered routing DLC prepare plan")
    expected = next((item for item in plan.resources if item.resource_id == resource_id), None)
    if expected is None:
        raise RoutingDLCPreparePlanError(f"resource is not part of this plan: {resource_id}")
    target = Path(expected.target_path)
    owner = next((item.ownership for item in plan.targets if item.resource_id == resource_id), None)
    if owner not in {"managed", "external"}:
        raise RoutingDLCPreparePlanError(f"resource has unsupported ownership: {resource_id}")

    lock_fd: int | None = None
    if owner == "managed":
        _safe_path(target.parent, f"{resource_id} lock parent")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = _resource_lock_path(expected)
        _safe_path(lock_path, f"{resource_id} lock")
        try:
            lock_fd = os.open(
                lock_path,
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
                raise RoutingDLCPreparePlanError(f"resource lock is not a regular file: {lock_path}")
            os.fchmod(lock_fd, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        except Exception:
            if lock_fd is not None:
                os.close(lock_fd)
            raise

    try:
        if isinstance(plan, ActionPlanV3):
            revalidate_plan_config_files(plan)
        observed = _inspect(
            resource_id=expected.resource_id,
            kind=expected.resource_kind,
            target=target,
            repository=expected.repository,
            requested_ref=expected.requested_ref,
            desired_commit=expected.desired_commit,
        )
        if observed != expected:
            raise RoutingDLCPreparePlanError(
                f"stale resource observation for {resource_id}; rebuild the plan before applying"
            )
        if owner == "managed" and observed.observed_state == ObservedResourceState.PRESENT:
            if observed.worktree_clean is not True:
                raise RoutingDLCPreparePlanError(
                    f"managed resource is dirty and cannot be applied: {resource_id}"
                )
        yield observed
    finally:
        if lock_fd is not None:
            os.close(lock_fd)



def apply_generation_snapshot(plan: ActionPlanV3) -> ResourceOutcome:
    """Apply only the generation resource from a reviewed plan, under its lock.

    The operation is deliberately resource-scoped: it never touches the DLC
    checkout and never follows a mutable ref after the plan has resolved a SHA.
    """
    if not isinstance(plan, ActionPlanV3) or plan.action_id != "routing.dlc.prepare" or not plan.verify_digest():
        raise RoutingDLCPreparePlanError("invalid or tampered routing.dlc.prepare plan")
    resource_id = "checkout:generation"
    expected = next((item for item in plan.resources if item.resource_id == resource_id), None)
    if expected is None:
        raise RoutingDLCPreparePlanError("generation snapshot is not part of this plan")
    owner = next((item.ownership for item in plan.targets if item.resource_id == resource_id), None)
    if owner == "external":
        with locked_resource_revalidation(plan, resource_id):
            return ResourceOutcome(resource_id, "succeeded", False, "GENERATION_SOURCE_ALREADY_SELECTED")
    if owner != "managed" or expected.resource_kind != "generation_snapshot":
        raise RoutingDLCPreparePlanError("generation resource is not an applicable managed snapshot")

    target = Path(expected.target_path)
    previous_head = expected.observed_head
    created = False
    mutation_started = False
    try:
        with locked_resource_revalidation(plan, resource_id):
            _safe_path(target.parent, "generation snapshot parent")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if expected.observed_state == ObservedResourceState.ABSENT:
                # Mark the target as owned before invoking clone: Git may leave
                # a partial directory when transport or checkout setup fails.
                created = True
                subprocess.run(
                    ["git", "clone", "--quiet", "--no-checkout",
                     "--single-branch", "--branch", expected.requested_ref,
                     expected.repository, str(target)],
                    check=True, capture_output=True, text=True, timeout=180,
                )
                os.chmod(target, 0o700)
            current_origin = _git(target, "remote", "get-url", "origin")
            if _canonical_remote(current_origin) != _canonical_remote(expected.repository):
                raise RoutingDLCPreparePlanError("generation snapshot origin changed during apply")
            _git(target, "fetch", "--quiet", "origin", expected.desired_commit,
                 timeout=180)
            fetched_commit = _git(target, "rev-parse", "--verify", expected.desired_commit + "^{commit}")
            if fetched_commit != expected.desired_commit:
                raise RoutingDLCPreparePlanError("fetched generation object does not match the planned commit")
            # A newly cloned --no-checkout repository has no usable HEAD yet.
            # Only inspect the current HEAD for a checkout that existed at plan time.
            current_head = (
                _git(target, "rev-parse", "--verify", "HEAD^{commit}")
                if previous_head else None
            )
            if previous_head and _git(target, "rev-parse", "--is-shallow-repository") == "true":
                # A shallow snapshot cannot prove ancestry. Deepen it before
                # evaluating the fast-forward guard; do not guess from refs.
                _git(target, "fetch", "--unshallow", "--quiet", "origin", timeout=180)
            if previous_head and previous_head != expected.desired_commit:
                ancestor = subprocess.run(
                    ["git", "-C", str(target), "merge-base", "--is-ancestor",
                     previous_head, expected.desired_commit],
                    capture_output=True, text=True, timeout=60,
                )
                if ancestor.returncode != 0:
                    raise RoutingDLCPreparePlanError(
                        "planned generation commit is not a fast-forward from the existing snapshot"
                    )
            if current_head != expected.desired_commit:
                mutation_started = True
                _git(target, "checkout", "--quiet", "--detach", expected.desired_commit, timeout=120)

            final_head = _git(target, "rev-parse", "--verify", "HEAD^{commit}")
            final_origin = _git(target, "remote", "get-url", "origin")
            manifest = _safe_path(target / generation_source.MANIFEST_RELATIVE,
                                  "generation source manifest")
            if (final_head != expected.desired_commit
                    or _canonical_remote(final_origin) != _canonical_remote(expected.repository)
                    or _git(target, "status", "--porcelain", "--untracked-files=all")
                    or not manifest.is_file()):
                raise RoutingDLCPreparePlanError("generation snapshot final-state verification failed")
            return ResourceOutcome(
                resource_id, "succeeded",
                created or previous_head != expected.desired_commit,
                "GENERATION_SNAPSHOT_VERIFIED",
            )
    except Exception as exc:
        if created:
            try:
                if target.exists():
                    shutil.rmtree(target)
            except OSError as cleanup_error:
                return ResourceOutcome(
                    resource_id, "recovery_required", True,
                    "GENERATION_SNAPSHOT_CLEANUP_FAILED", str(target),
                )
        elif previous_head and mutation_started:
            try:
                _git(target, "checkout", "--quiet", "--detach", previous_head, timeout=120)
                restored = _git(target, "rev-parse", "--verify", "HEAD^{commit}")
                clean = not bool(_git(target, "status", "--porcelain", "--untracked-files=all"))
                if restored != previous_head or not clean:
                    raise RoutingDLCPreparePlanError("generation snapshot rollback verification failed")
            except Exception:
                return ResourceOutcome(
                    resource_id, "recovery_required", True,
                    "GENERATION_SNAPSHOT_ROLLBACK_FAILED", str(target),
                )
        return ResourceOutcome(
            resource_id, "failed", False, "GENERATION_SNAPSHOT_APPLY_FAILED",
        )


def apply_dlc_checkout(plan: ActionPlanV3) -> ResourceOutcome:
    """Apply only the pinned DLC checkout from a reviewed plan, under its lock."""
    if not isinstance(plan, ActionPlanV3) or plan.action_id != "routing.dlc.prepare" or not plan.verify_digest():
        raise RoutingDLCPreparePlanError("invalid or tampered routing.dlc.prepare plan")
    resource_id = "checkout:dlc"
    expected = next((item for item in plan.resources if item.resource_id == resource_id), None)
    if expected is None:
        raise RoutingDLCPreparePlanError("DLC checkout is not part of this plan")
    owner = next((item.ownership for item in plan.targets if item.resource_id == resource_id), None)
    if owner != "managed" or expected.resource_kind != "pinned_dlc":
        raise RoutingDLCPreparePlanError("DLC resource is not an applicable managed checkout")
    if not _SHA_RE.fullmatch(expected.desired_commit):
        raise RoutingDLCPreparePlanError("DLC plan does not contain a full immutable commit SHA")

    target = Path(expected.target_path)
    previous_head = expected.observed_head
    created = False
    mutation_started = False
    try:
        with locked_resource_revalidation(plan, resource_id):
            _safe_path(target.parent, "DLC checkout parent")
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if expected.observed_state == ObservedResourceState.ABSENT:
                # A failed clone may leave a partial directory; claim cleanup
                # responsibility before invoking Git.
                created = True
                subprocess.run(
                    ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                     "--no-tags", expected.repository, str(target)],
                    check=True, capture_output=True, text=True, timeout=300,
                )
                os.chmod(target, 0o700)
            origin = _git(target, "remote", "get-url", "origin")
            if _canonical_remote(origin) != _canonical_remote(expected.repository):
                raise RoutingDLCPreparePlanError("DLC checkout origin changed during apply")

            _git(target, "fetch", "--quiet", "origin", expected.desired_commit, timeout=300)
            fetched = _git(target, "rev-parse", "--verify", expected.desired_commit + "^{commit}")
            if fetched != expected.desired_commit:
                raise RoutingDLCPreparePlanError("fetched DLC object does not match the planned commit")

            if previous_head and previous_head != expected.desired_commit:
                ancestor = subprocess.run(
                    ["git", "-C", str(target), "merge-base", "--is-ancestor",
                     previous_head, expected.desired_commit],
                    capture_output=True, text=True, timeout=60,
                )
                if ancestor.returncode != 0:
                    raise RoutingDLCPreparePlanError(
                        "planned DLC commit is not a fast-forward from the existing checkout"
                    )

            current_head = _git(target, "rev-parse", "--verify", "HEAD^{commit}") if previous_head else None
            if current_head != expected.desired_commit:
                mutation_started = True
                _git(target, "checkout", "--quiet", "--detach", expected.desired_commit, timeout=120)

            final_head = _git(target, "rev-parse", "--verify", "HEAD^{commit}")
            final_origin = _git(target, "remote", "get-url", "origin")
            clean = not bool(_git(target, "status", "--porcelain", "--untracked-files=all"))
            if (final_head != expected.desired_commit
                    or _canonical_remote(final_origin) != _canonical_remote(expected.repository)
                    or not clean):
                raise RoutingDLCPreparePlanError("DLC checkout final-state verification failed")

            return ResourceOutcome(
                resource_id, "succeeded",
                created or previous_head != expected.desired_commit,
                "DLC_CHECKOUT_VERIFIED",
            )
    except Exception:
        if created:
            try:
                if target.exists() and not target.is_symlink():
                    shutil.rmtree(target)
            except OSError:
                return ResourceOutcome(
                    resource_id, "recovery_required", True,
                    "DLC_CHECKOUT_CLEANUP_FAILED", str(target),
                )
        elif previous_head and mutation_started:
            try:
                _git(target, "checkout", "--quiet", "--detach", previous_head, timeout=120)
                restored = _git(target, "rev-parse", "--verify", "HEAD^{commit}")
                clean = not bool(_git(target, "status", "--porcelain", "--untracked-files=all"))
                if restored != previous_head or not clean:
                    raise RoutingDLCPreparePlanError("DLC checkout rollback verification failed")
            except Exception:
                return ResourceOutcome(
                    resource_id, "recovery_required", True,
                    "DLC_CHECKOUT_ROLLBACK_FAILED", str(target),
                )
        return ResourceOutcome(
            resource_id, "failed", False, "DLC_CHECKOUT_APPLY_FAILED",
        )



def execute_routing_dlc_prepare(plan: ActionPlanV3) -> ActionResult:
    """Apply the two independently locked resources and preserve partial outcomes."""
    if not isinstance(plan, ActionPlanV3) or plan.action_id != "routing.dlc.prepare" or not plan.verify_digest():
        raise RoutingDLCPreparePlanError("invalid or tampered routing.dlc.prepare plan")

    generation = apply_generation_snapshot(plan)
    outcomes = [generation]
    if generation.status == "recovery_required":
        return ActionResult.build(
            plan, ActionStatus.RECOVERY_REQUIRED,
            message_code="GENERATION_RECOVERY_REQUIRED",
            message="The generation snapshot needs manual recovery before retrying.",
            changed=generation.changed,
            recovery_reference=generation.recovery_reference,
            resource_outcomes=outcomes,
        )
    if generation.status != "succeeded":
        return ActionResult.build(
            plan, ActionStatus.FAILED,
            message_code="GENERATION_APPLY_FAILED",
            message="The generation snapshot could not be prepared; the DLC checkout was not changed.",
            changed=generation.changed,
            resource_outcomes=outcomes,
        )

    dlc = apply_dlc_checkout(plan)
    outcomes.append(dlc)
    changed = any(item.changed for item in outcomes)
    if dlc.status == "recovery_required":
        return ActionResult.build(
            plan, ActionStatus.RECOVERY_REQUIRED,
            message_code="DLC_RECOVERY_REQUIRED",
            message="The DLC checkout needs manual recovery; the generation result is preserved.",
            changed=changed,
            recovery_reference=dlc.recovery_reference,
            resource_outcomes=outcomes,
        )
    if dlc.status != "succeeded":
        return ActionResult.build(
            plan, ActionStatus.PARTIAL,
            message_code="DLC_APPLY_PARTIAL",
            message="The generation snapshot was prepared, but the DLC checkout failed.",
            changed=changed,
            resource_outcomes=outcomes,
        )
    return ActionResult.build(
        plan, ActionStatus.VERIFIED,
        message_code="ROUTING_DLC_PREPARE_VERIFIED",
        message="The generation snapshot and pinned DLC checkout were verified.",
        changed=changed,
        verified_checks=("generation_snapshot", "pinned_dlc_checkout"),
        resource_outcomes=outcomes,
    )


def build_routing_dlc_prepare_plan(
    *, generation_config_path: str | Path | None = None,
    generation_snapshot_path: str | Path | None = None,
    dlc_state_dir: str | Path | None = None,
    provider_config_path: str | Path | None = None,
    overrides_path: str | Path | None = None,
    local_repository_root: str | Path | None = None,
    repository_url: str | None = None,
) -> ActionPlanV3:
    """Resolve immutable commits and no-follow config observations without target mutation."""
    config_path = _safe_path(generation_config_path or generation_source.CONFIG_FILE, "generation config")
    snapshot = _safe_path(generation_snapshot_path or generation_source.SNAPSHOT_DIR, "generation snapshot")
    provider_path = _safe_path(provider_config_path or DEFAULT_PROVIDER_FILE, "provider config")
    override_path = _safe_path(overrides_path or DEFAULT_OVERRIDE_FILE, "source overrides")
    local_root = _safe_path(local_repository_root or generation_source.ROOT, "local generation source")
    state_dir = Path(dlc_state_dir or os.environ.get("STATE_DIR", "/var/lib/server-deployment")).expanduser().absolute()
    config_ids = ("generation.selector", "source.provider", "source.overrides")
    config_paths = (config_path, provider_path, override_path)
    config_reads = tuple(
        read_config_file_secure(path, config_id)
        for path, config_id in zip(config_paths, config_ids)
    )
    config_raw = tuple(item[0] for item in config_reads)
    config_before = tuple(item[1] for item in config_reads)
    generation_raw, provider_raw, overrides_raw = config_raw
    mode = generation_source.read_source_config(config_path, raw_content=generation_raw)["source"]
    repo = repository_url or generation_source.REPOSITORY_URL

    try:
        load_provider_config(provider_path, raw_content=provider_raw)
        load_source_override(override_path, raw_content=overrides_raw)
    except Exception as exc:
        raise RoutingDLCPreparePlanError(f"provider/override configuration is invalid: {exc}") from exc

    if mode == "github":
        branch = generation_source._active_branch(local_root, repo)
        generation_commit, manifest = _github_source(
            repo, branch, provider_path, override_path, provider_raw, overrides_raw
        )
        generation_target, generation_repo = snapshot, repo
        generation_ref, generation_owner = branch, "managed"
        generation_kind = "generation_snapshot"
    elif mode == "local":
        generation_commit = _git(local_root, "rev-parse", "--verify", "HEAD^{commit}")
        generation_repo = _git(local_root, "remote", "get-url", "origin")
        if not _SHA_RE.fullmatch(generation_commit) or not generation_repo:
            raise RoutingDLCPreparePlanError("local generation source has no valid HEAD/origin")
        manifest_path = local_root / generation_source.MANIFEST_RELATIVE
        manifest_raw, manifest_observation = read_config_file_secure(
            manifest_path, "generation.manifest"
        )
        if manifest_raw is None:
            raise RoutingDLCPreparePlanError("local generation source manifest is absent")
        manifest = load_source_manifest(
            manifest_path,
            overrides_path=override_path, provider_config_path=provider_path,
            repository_root=local_root, manifest_raw=manifest_raw,
            provider_config_raw=provider_raw, overrides_raw=overrides_raw,
        )
        generation_target, generation_ref, generation_owner = local_root, "local-working-tree", "external"
        generation_kind = "local_generation_source"
    else:
        raise RoutingDLCPreparePlanError(f"unsupported generation source mode: {mode}")

    provider_id = manifest.get("_source_provider_id", "v2fly")
    dlc_repo, dlc_ref, dlc_commit = (
        manifest["dlc"]["repository"], manifest["dlc"]["release"], manifest["dlc"]["commit"]
    )
    dlc_target = _safe_path(checkout_path(provider_id, dlc_commit, state_dir=state_dir), "DLC checkout")

    observations = (
        _inspect(resource_id="checkout:generation", kind=generation_kind,
                 target=generation_target, repository=generation_repo,
                 requested_ref=generation_ref, desired_commit=generation_commit),
        _inspect(resource_id="checkout:dlc", kind="pinned_dlc", target=dlc_target,
                 repository=dlc_repo, requested_ref=dlc_ref, desired_commit=dlc_commit),
    )
    config_after = tuple(
        read_config_file_secure(path, config_id)[1]
        for path, config_id in zip(config_paths, config_ids)
    )
    if config_after != config_before:
        raise RoutingDLCPreparePlanError(
            "configuration changed while resolving the plan; retry after the files are stable"
        )
    config_files = config_after
    if mode == "local":
        current_manifest_observation = read_config_file_secure(
            local_root / generation_source.MANIFEST_RELATIVE, "generation.manifest"
        )[1]
        if current_manifest_observation != manifest_observation:
            raise RoutingDLCPreparePlanError(
                "local generation manifest changed while resolving the plan"
            )
        config_files += (current_manifest_observation,)
    return ActionPlanV3.build(
        "routing.dlc.prepare", resources=observations,
        ownership_by_resource={"checkout:generation": generation_owner, "checkout:dlc": "managed"},
        config_files=config_files,
        preconditions=(
            "Targets must be revalidated under their resource locks before apply",
            "Planning performs no target fetch, checkout, creation, or local source mutation",
        ),
        expected_effects=(
            "Synchronize the generation snapshot to the resolved immutable generation commit",
            "Prepare the pinned DLC checkout at the resolved immutable DLC commit",
        ),
        confirmation_required=True,
    )
