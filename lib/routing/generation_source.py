#!/usr/bin/env python3
"""Choose the source tree used for Client Whitelist generation.

GitHub mode synchronizes an isolated data checkout. It never updates the
installed server-deployment checkout or its executable code.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import stat
from pathlib import Path
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Any

import yaml

from management.action_contracts import ActionPlan, ActionResult, ActionStatus, PlanTarget

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
CONFIG_FILE = STATE_DIR / "routing" / "generation-source.yaml"
SNAPSHOT_DIR = STATE_DIR / "routing" / "sources" / "generation-source-checkout"
REPOSITORY_URL = "https://github.com/brusvv/server-deployment.git"
MANIFEST_RELATIVE = Path("config/routing/sources/client-whitelist.yaml")


class GenerationSourceError(RuntimeError):
    """Invalid generation-source configuration or unavailable source snapshot."""


def _no_symlinks(path: Path, label: str) -> None:
    for item in (path, *path.parents):
        if item.is_symlink():
            raise GenerationSourceError(f"symlink in {label} path is not allowed: {item}")


def _canonical_remote(value: str) -> str:
    value = value.strip()
    if value.startswith("git@github.com:"):
        value = "https://github.com/" + value.split(":", 1)[1]
    elif value.startswith("ssh://git@github.com/"):
        value = "https://github.com/" + value[len("ssh://git@github.com/"):]
    return value.removesuffix(".git").rstrip("/")


def _run(command: list[str], *, timeout: int = 300) -> str:
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GenerationSourceError(f"Git/source operation failed: {exc}") from exc
    return result.stdout.strip()


def _git(root: Path, *args: str, timeout: int = 300) -> str:
    return _run(["git", "-C", str(root), *args], timeout=timeout)


_READ_FROM_PATH = object()


def read_source_config(
    path: str | Path | None = None, *, raw_content: bytes | None | object = _READ_FROM_PATH
) -> dict[str, Any]:
    target = Path(path or CONFIG_FILE)
    if raw_content is _READ_FROM_PATH:
        _no_symlinks(target, "generation-source config")
        if not target.exists():
            return {"schema_version": 1, "source": "local"}
        try:
            if not target.is_file() or target.stat().st_size > 16 * 1024:
                raise GenerationSourceError("generation-source config must be a regular file up to 16 KiB")
            raw = target.read_bytes()
        except GenerationSourceError:
            raise
        except OSError as exc:
            raise GenerationSourceError(f"cannot read generation-source config: {exc}") from exc
    else:
        raw = raw_content
        if raw is None:
            return {"schema_version": 1, "source": "local"}
        if not isinstance(raw, bytes) or len(raw) > 16 * 1024:
            raise GenerationSourceError("generation-source config must be bytes up to 16 KiB")
    try:
        document = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeError, yaml.YAMLError) as exc:
        raise GenerationSourceError(f"cannot parse generation-source config: {exc}") from exc
    if (not isinstance(document, dict)
            or set(document) - {"schema_version", "source", "updated_at"}
            or document.get("schema_version") != 1
            or document.get("source") not in {"github", "local"}):
        raise GenerationSourceError("invalid generation-source config; expected schema_version: 1 and source: github/local")
    return document


_MISSING_CONFIG_SHA256 = hashlib.sha256(b"server-deployment:generation-source:missing:v1").hexdigest()


class GenerationSourceStalePlan(GenerationSourceError):
    """The selected source config changed after the operator reviewed the plan."""


class GenerationSourceRecoveryRequired(GenerationSourceError):
    """The atomic replacement happened but its final state could not be verified."""


def _source_config_fingerprint(target: Path) -> str:
    """Hash the exact current bytes, or a stable marker when the file is absent."""
    _no_symlinks(target, "generation-source config")
    try:
        fd = os.open(target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return _MISSING_CONFIG_SHA256
    except OSError as exc:
        raise GenerationSourceError(f"cannot safely open generation-source config: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 16 * 1024:
            raise GenerationSourceError("generation-source config must be a regular file up to 16 KiB")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            total += len(chunk)
            if total > 16 * 1024:
                raise GenerationSourceError("generation-source config exceeds 16 KiB")
            chunks.append(chunk)
        return hashlib.sha256(b"".join(chunks)).hexdigest()
    finally:
        os.close(fd)


def source_selection_plan(source: str, path: str | Path | None = None) -> ActionPlan:
    """Build an immutable plan for changing only the generation-source selector."""
    if source not in {"github", "local"}:
        raise GenerationSourceError("generation source must be 'github' or 'local'")
    target = Path(path or CONFIG_FILE).expanduser().absolute()
    _no_symlinks(target, "generation-source config")
    fingerprint = _source_config_fingerprint(target)
    resource_id = "file-sha256:" + hashlib.sha256(str(target).encode("utf-8")).hexdigest()
    return ActionPlan.build(
        "routing.generation.source.select",
        targets=(PlanTarget(resource_id=resource_id, ownership="managed", expected_state_sha256=fingerprint),),
        preconditions=(
            "The configuration path is a regular non-symlink file or does not exist",
            "The configuration still matches the reviewed state fingerprint",
        ),
        expected_effects=(
            "Set the generation source to " + source,
            "Keep GitHub snapshot synchronization as a separate operation",
        ),
        confirmation_required=True,
    )


def apply_source_selection(plan: ActionPlan, path: str | Path | None = None) -> ActionResult:
    """Apply a reviewed source-selection plan with lock, CAS and read-back."""
    if not isinstance(plan, ActionPlan) or plan.action_id != "routing.generation.source.select":
        raise GenerationSourceError("an approved generation-source selection plan is required")
    if len(plan.targets) != 1 or not plan.confirmation_required:
        raise GenerationSourceError("generation-source plan has an invalid target or confirmation policy")
    target = Path(path or CONFIG_FILE).expanduser().absolute()
    resource_id = "file-sha256:" + hashlib.sha256(str(target).encode("utf-8")).hexdigest()
    if plan.targets[0].resource_id != resource_id:
        raise GenerationSourceError("generation-source plan target does not match the requested config path")
    source = next((item.removeprefix("Set the generation source to ") for item in plan.expected_effects
                   if item.startswith("Set the generation source to ")), None)
    if source not in {"github", "local"}:
        raise GenerationSourceError("generation-source plan does not contain a valid target source")
    expected = plan.targets[0].expected_state_sha256
    if not expected:
        raise GenerationSourceError("generation-source plan is missing its expected state fingerprint")

    _no_symlinks(target, "generation-source config")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    lock_path = parent / ("." + target.name + ".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    replaced = False
    try:
        if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
            raise GenerationSourceError("generation-source lock must be a regular file")
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        _no_symlinks(target, "generation-source config")
        if _source_config_fingerprint(target) != expected:
            raise GenerationSourceStalePlan(
                "generation-source config changed after preview; rebuild the plan and confirm again"
            )

        document = {
            "schema_version": 1,
            "source": source,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        raw = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8")
        fd, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            replaced = True
            os.chmod(target, 0o600)
            parent_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

        try:
            observed = read_source_config(target)
            if observed.get("source") != source:
                raise GenerationSourceError("generation-source read-back did not match the requested value")
            final_info = target.stat(follow_symlinks=False)
            if not stat.S_ISREG(final_info.st_mode) or stat.S_IMODE(final_info.st_mode) != 0o600:
                raise GenerationSourceError("generation-source config permissions failed read-back verification")
        except Exception as exc:
            raise GenerationSourceRecoveryRequired(
                f"generation-source file was replaced but final verification failed: {exc}"
            ) from exc
        return ActionResult.build(
            plan, ActionStatus.VERIFIED,
            message_code="GENERATION_SOURCE_VERIFIED",
            message="Generation source was updated and read-back verification passed.",
            changed=True,
            verified_checks=("Config read-back", "Private file permissions", "Atomic replacement directory sync"),
        )
    except (GenerationSourceStalePlan, GenerationSourceRecoveryRequired):
        raise
    except Exception as exc:
        if replaced:
            raise GenerationSourceRecoveryRequired(
                f"generation-source file was replaced but completion is uncertain: {exc}"
            ) from exc
        raise
    finally:
        os.close(lock_fd)


def write_source_selection(
    source: str,
    path: str | Path | None = None,
    *,
    expected_state_sha256: str | None = None,
) -> dict[str, Any]:
    """Compatibility writer; new interactive flows must use plan + apply."""
    if source not in {"github", "local"}:
        raise GenerationSourceError("generation source must be 'github' or 'local'")
    target = Path(path or CONFIG_FILE).expanduser().absolute()
    _no_symlinks(target, "generation-source config")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    lock_path = parent / ("." + target.name + ".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if expected_state_sha256 is not None and _source_config_fingerprint(target) != expected_state_sha256:
            raise GenerationSourceStalePlan("generation-source config changed before write")
        document = {
            "schema_version": 1,
            "source": source,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        raw = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8")
        fd, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
            os.chmod(target, 0o600)
            parent_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        observed = read_source_config(target)
        if observed.get("source") != source:
            raise GenerationSourceRecoveryRequired("generation-source write completed but read-back verification failed")
        return document
    finally:
        os.close(lock_fd)


def generation_source_summary(path: str | Path | None = None) -> dict[str, Any]:
    source = read_source_config(path)["source"]
    return {
        "source": source,
        "label": "GitHub" if source == "github" else "Локальная копия",
        "config_file": str(Path(path or CONFIG_FILE)),
        "sync_before_generation": source == "github",
        "installed_repository_is_updated": False,
    }


def _active_branch(root: Path, repository_url: str) -> str:
    actual = _git(root, "remote", "get-url", "origin")
    if _canonical_remote(actual) != _canonical_remote(repository_url):
        raise GenerationSourceError("installed repository origin does not match the configured GitHub repository")
    branch = os.environ.get("SD_GENERATION_GITHUB_BRANCH", "").strip()
    if not branch:
        branch = _git(root, "branch", "--show-current")
    if not branch:
        raise GenerationSourceError("cannot determine active Git branch; check out a named branch first")
    _git(root, "check-ref-format", "--branch", branch)
    return branch


def _snapshot_lock(snapshot: Path) -> int:
    """Acquire the lock for one snapshot checkout, outside the Git worktree."""
    _no_symlinks(snapshot, "GitHub generation snapshot")
    parent = snapshot.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    lock_path = parent / ("." + snapshot.name + ".lock")
    _no_symlinks(lock_path, "GitHub generation snapshot lock")
    fd = os.open(
        lock_path,
        os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise GenerationSourceError("GitHub snapshot lock must be a regular file")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd
    except Exception:
        os.close(fd)
        raise


def _sync_snapshot(repository_url: str, branch: str, snapshot: Path) -> str:
    """Synchronize one isolated checkout under its resource-scoped lock."""
    lock_fd = _snapshot_lock(snapshot)
    try:
        _no_symlinks(snapshot, "GitHub generation snapshot")
        if snapshot.exists():
            if not snapshot.is_dir() or snapshot.is_symlink():
                raise GenerationSourceError(f"GitHub snapshot path is not a real directory: {snapshot}")
            if _git(snapshot, "status", "--porcelain", "--untracked-files=all"):
                raise GenerationSourceError("GitHub generation snapshot has local changes; refusing to overwrite it")
            actual = _git(snapshot, "remote", "get-url", "origin")
            if _canonical_remote(actual) != _canonical_remote(repository_url):
                raise GenerationSourceError("GitHub snapshot origin does not match the expected repository")
            _git(snapshot, "fetch", "--quiet", "--depth=1", "origin", branch)
            fetched_commit = _git(snapshot, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
            if not re.fullmatch(r"[0-9a-f]{40}", fetched_commit):
                raise GenerationSourceError("GitHub snapshot fetch did not resolve to a full commit SHA")
            _git(snapshot, "checkout", "--quiet", "--detach", fetched_commit, timeout=120)
        else:
            _run([
                "git", "clone", "--quiet", "--depth", "1",
                "--single-branch", "--branch", branch, repository_url, str(snapshot)
            ])
            os.chmod(snapshot, 0o700)
        commit = _git(snapshot, "rev-parse", "--verify", "HEAD")
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise GenerationSourceError("GitHub snapshot did not resolve to a full commit SHA")
        manifest = snapshot / MANIFEST_RELATIVE
        _no_symlinks(manifest, "GitHub source manifest")
        if not manifest.is_file():
            raise GenerationSourceError(f"GitHub snapshot does not contain {MANIFEST_RELATIVE.as_posix()}")
        return commit
    finally:
        os.close(lock_fd)


def prepare_generation_source(
    *,
    config_path: str | Path | None = None,
    state_dir: str | Path | None = None,
    repository_root: str | Path | None = None,
    repository_url: str = REPOSITORY_URL,
) -> dict[str, Any]:
    """Resolve the selected source and pin the GitHub snapshot to one commit."""
    config = read_source_config(config_path)
    root = Path(repository_root or ROOT).expanduser().resolve(strict=True)
    if config["source"] == "local":
        manifest = root / MANIFEST_RELATIVE
        _no_symlinks(manifest, "local source manifest")
        if not manifest.is_file():
            raise GenerationSourceError(f"local source manifest is missing: {manifest}")
        branch = commit = None
        try:
            branch = _git(root, "branch", "--show-current") or None
            commit = _git(root, "rev-parse", "--verify", "HEAD") or None
        except GenerationSourceError:
            pass
        return {
            "source": "local", "label": "Локальная копия",
            "repository_root": str(root), "manifest_path": str(manifest),
            "branch": branch, "commit": commit, "snapshot_path": None,
        }

    branch = _active_branch(root, repository_url)
    state = Path(state_dir or STATE_DIR).expanduser().absolute()
    snapshot = state / "routing" / "sources" / "generation-source-checkout"
    commit = _sync_snapshot(repository_url, branch, snapshot)
    return {
        "source": "github", "label": "GitHub", "repository": repository_url,
        "repository_root": str(snapshot),
        "manifest_path": str(snapshot / MANIFEST_RELATIVE),
        "branch": branch, "commit": commit, "snapshot_path": str(snapshot),
    }
