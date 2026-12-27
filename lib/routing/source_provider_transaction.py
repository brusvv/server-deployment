#!/usr/bin/env python3
"""Crash-recoverable two-file transaction for Client Whitelist provider selection."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from typing import Any

from management.action_contracts import ActionPlan, ActionResult, ActionStatus, PlanTarget
from routing.domain_sources import validate_domain_source_document
from routing.whitelist.dlc import DEFAULT_MANIFEST, load_source_manifest


_ABSENT_SHA256 = hashlib.sha256(b"server-deployment:absent:v1").hexdigest()
_ACTION_ID = "routing.sources.provider.select"
_JOURNAL_NAME = ".domain-provider-selection.transaction.json"
_OVERRIDE_LOCK_NAME = ".client-whitelist-overrides.lock"
_MAX_FILE_SIZE = 256 * 1024


class ProviderTransactionError(RuntimeError):
    """Provider-selection plan or transaction could not be completed."""


class ProviderTransactionRecoveryRequired(ProviderTransactionError):
    """A pending two-file transaction could not be safely reconciled."""


def _digest(raw: bytes | None) -> str:
    return _ABSENT_SHA256 if raw is None else hashlib.sha256(raw).hexdigest()


def _path_digest(path: Path) -> str:
    return hashlib.sha256(str(path.expanduser().absolute()).encode("utf-8")).hexdigest()


def _check_path(path: Path, label: str) -> None:
    if not path.is_absolute():
        raise ProviderTransactionError(f"{label} path must be absolute")
    for component in (path, *path.parents):
        try:
            if component.is_symlink():
                raise ProviderTransactionError(f"symlink in {label} path: {component}")
        except OSError as exc:
            raise ProviderTransactionError(f"cannot inspect {label} path: {exc}") from exc


def _read_private(path: Path, label: str) -> bytes | None:
    _check_path(path, label)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ProviderTransactionError(f"cannot open {label}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise ProviderTransactionError(f"{label} must be a regular file with mode 0600")
        if info.st_size <= 0 or info.st_size > _MAX_FILE_SIZE:
            raise ProviderTransactionError(f"{label} is empty or exceeds the size limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, min(65536, _MAX_FILE_SIZE + 1 - total))
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > _MAX_FILE_SIZE:
                raise ProviderTransactionError(f"{label} exceeds the size limit")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _read_manifest(path: Path) -> bytes:
    """Read the reviewed repository manifest once without following symlinks."""
    _check_path(path, "source manifest")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ProviderTransactionError(f"cannot open source manifest: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > _MAX_FILE_SIZE:
            raise ProviderTransactionError("source manifest is not a regular file or exceeds the size limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, min(65536, _MAX_FILE_SIZE + 1 - total))
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > _MAX_FILE_SIZE:
                raise ProviderTransactionError("source manifest exceeds the size limit")
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_provider_selection_manifest(path: str | Path = DEFAULT_MANIFEST) -> bytes:
    return _read_manifest(Path(path).expanduser().absolute())


def _ensure_parent(parent: Path, *, create: bool = True) -> None:
    _check_path(parent, "provider transaction directory")
    if create:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        info = parent.stat()
    except FileNotFoundError:
        if create:
            raise
        return
    if not stat.S_ISDIR(info.st_mode):
        raise ProviderTransactionError("provider transaction parent is not a directory")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise ProviderTransactionError("provider transaction directory must have mode 0700")


def _fsync_parent(parent: Path) -> None:
    fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_bytes(path: Path, raw: bytes, *, mode: int = 0o600) -> None:
    _check_path(path, "transaction output")
    _ensure_parent(path.parent)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".stage.", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, mode)
        _fsync_parent(path.parent)
        final = _read_private(path, "transaction output")
        if final != raw:
            raise ProviderTransactionError(f"final read-back mismatch: {path}")
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _lock_files(provider_path: Path, override_path: Path) -> list[int]:
    parent = provider_path.parent
    if override_path.parent != parent:
        raise ProviderTransactionError("provider config and override must share one state directory")
    _ensure_parent(parent)
    parent_info = parent.stat()
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_uid != os.geteuid()
        or stat.S_IMODE(parent_info.st_mode) != 0o700
    ):
        raise ProviderTransactionError(
            "provider transaction lock directory must be owned by the current operator with mode 0700"
        )
    lock_paths = sorted({
        parent / ("." + provider_path.name + ".lock"),
        parent / _OVERRIDE_LOCK_NAME,
    }, key=lambda item: str(item))
    fds: list[int] = []
    try:
        for path in lock_paths:
            _check_path(path, "provider transaction lock")
            fd = os.open(
                path,
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0),
                0o600,
            )
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600
                ):
                    raise ProviderTransactionError(
                        f"provider transaction lock must be an operator-owned, private, single-link regular file: {path}"
                    )
                fcntl.flock(fd, fcntl.LOCK_EX)
                fds.append(fd)
            except Exception:
                os.close(fd)
                raise
        return fds
    except Exception:
        for fd in reversed(fds):
            os.close(fd)
        raise


def _close_locks(fds: list[int]) -> None:
    for fd in reversed(fds):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _journal_path(parent: Path) -> Path:
    return parent / _JOURNAL_NAME


def _write_journal(path: Path, document: dict[str, Any]) -> None:
    raw = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    _atomic_bytes(path, raw)


def _read_journal(path: Path, provider_path: Path, override_path: Path) -> dict[str, Any] | None:
    try:
        raw = _read_private(path, "provider transaction journal")
    except Exception as exc:
        raise ProviderTransactionRecoveryRequired(
            f"provider transaction journal cannot be safely inspected: {path}"
        ) from exc
    if raw is None:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ProviderTransactionRecoveryRequired(f"provider transaction journal is unreadable: {path}") from exc
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        raise ProviderTransactionRecoveryRequired(f"provider transaction journal has an unsupported schema: {path}")
    if doc.get("provider_path") != str(provider_path) or doc.get("override_path") != str(override_path):
        raise ProviderTransactionRecoveryRequired(f"provider transaction journal targets unexpected paths: {path}")
    if doc.get("phase") not in {"PREPARED", "APPLYING", "COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}:
        raise ProviderTransactionRecoveryRequired(f"provider transaction journal has an invalid phase: {path}")
    operation_id = doc.get("operation_id")
    if not isinstance(operation_id, str) or len(operation_id) != 32 or any(ch not in "0123456789abcdef" for ch in operation_id):
        raise ProviderTransactionRecoveryRequired(f"provider transaction journal has an invalid operation ID: {path}")
    for key, target in (("provider", provider_path), ("override", override_path)):
        entry = doc.get(key)
        if not isinstance(entry, dict):
            raise ProviderTransactionRecoveryRequired(f"provider transaction journal is missing {key} state")
        for field in ("before_sha256", "after_sha256"):
            value = entry.get(field)
            if not isinstance(value, str) or len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
                raise ProviderTransactionRecoveryRequired(f"provider transaction journal has an invalid {field}")
        for field, suffix in (("backup_name", "backup"), ("stage_name", "stage")):
            value = entry.get(field)
            if value is not None and value != f".{target.name}.{operation_id}.{suffix}":
                raise ProviderTransactionRecoveryRequired(f"provider transaction journal has an unsafe {field}")
    return doc


def _entry_path(parent: Path, name: str | None) -> Path | None:
    return parent / name if name else None


def _current_matches(path: Path, expected_sha: str) -> bool:
    return _digest(_read_private(path, "provider transaction target")) == expected_sha


def _restore_entry(parent: Path, target: Path, entry: dict[str, Any]) -> None:
    """Restore one resource only while its live bytes still match this transaction.

    A before-image means this resource is already rolled back. An after-image
    means this transaction published it and may compensate it. Any third
    fingerprint is foreign drift and must never be overwritten automatically.
    """
    backup = _entry_path(parent, entry.get("backup_name"))
    before_sha = entry["before_sha256"]
    after_sha = entry["after_sha256"]

    current_sha = _digest(_read_private(target, "provider transaction target"))
    if current_sha == before_sha:
        return
    if current_sha != after_sha:
        raise ProviderTransactionRecoveryRequired(
            f"refusing to overwrite drifted provider transaction target: {target}"
        )

    # Re-observe immediately before publication/unlink. The ordered locks
    # serialize cooperating writers; this second check also narrows the window
    # for an uncoordinated path replacement.
    current_sha = _digest(_read_private(target, "provider transaction target"))
    if current_sha == before_sha:
        return
    if current_sha != after_sha:
        raise ProviderTransactionRecoveryRequired(
            f"provider transaction target drifted during rollback: {target}"
        )

    if before_sha == _ABSENT_SHA256:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        _fsync_parent(parent)
    else:
        if backup is None:
            raise ProviderTransactionRecoveryRequired(f"missing rollback backup for {target}")
        raw = _read_private(backup, "provider transaction backup")
        if raw is None or _digest(raw) != before_sha:
            raise ProviderTransactionRecoveryRequired(f"rollback backup verification failed for {target}")
        _atomic_bytes(target, raw)
    if not _current_matches(target, before_sha):
        raise ProviderTransactionRecoveryRequired(f"rollback read-back failed for {target}")

def _cleanup_journal(parent: Path, journal_path: Path, doc: dict[str, Any]) -> None:
    for key in ("provider", "override"):
        entry = doc[key]
        for field in ("backup_name", "stage_name"):
            candidate = _entry_path(parent, entry.get(field))
            if candidate is not None:
                try:
                    candidate.unlink()
                except FileNotFoundError:
                    pass
    try:
        journal_path.unlink()
    except FileNotFoundError:
        pass
    _fsync_parent(parent)


def _recover_locked(provider_path: Path, override_path: Path) -> None:
    parent = provider_path.parent
    journal = _journal_path(parent)
    doc: dict[str, Any] | None = None
    try:
        doc = _read_journal(journal, provider_path, override_path)
        if doc is None:
            return

        phase = doc["phase"]
        provider_before = doc["provider"]["before_sha256"]
        override_before = doc["override"]["before_sha256"]
        provider_after = doc["provider"]["after_sha256"]
        override_after = doc["override"]["after_sha256"]

        if phase == "COMMITTED":
            if (
                _current_matches(provider_path, provider_after)
                and _current_matches(override_path, override_after)
            ):
                try:
                    _cleanup_journal(parent, journal, doc)
                except Exception as exc:
                    raise ProviderTransactionRecoveryRequired(
                        f"committed provider transaction cleanup is pending; inspect {journal}"
                    ) from exc
                return
            # COMMITTED is a terminal state. If either live resource no longer
            # matches its after-image, do not reinterpret that drift as a
            # request to roll back the committed transaction.
            raise ProviderTransactionRecoveryRequired(
                f"committed provider transaction drifted; preserving live files and inspecting {journal}"
            )

        if phase == "ROLLED_BACK":
            if (
                _current_matches(provider_path, provider_before)
                and _current_matches(override_path, override_before)
            ):
                try:
                    _cleanup_journal(parent, journal, doc)
                except Exception as exc:
                    raise ProviderTransactionRecoveryRequired(
                        f"rolled-back provider transaction cleanup is pending; inspect {journal}"
                    ) from exc
                return
            # ROLLED_BACK is terminal too. Never overwrite an edit made after
            # the transaction had already restored its before-image.
            raise ProviderTransactionRecoveryRequired(
                f"rolled-back provider transaction drifted; preserving live files and inspecting {journal}"
            )

        if phase not in {"PREPARED", "APPLYING", "RECOVERY_REQUIRED"}:
            raise ProviderTransactionRecoveryRequired(
                f"provider transaction has an unsupported recovery phase: {phase}"
            )

        if phase == "PREPARED" and (
            not _current_matches(provider_path, provider_before)
            or not _current_matches(override_path, override_before)
        ):
            raise ProviderTransactionRecoveryRequired(
                f"prepared provider transaction has unexpected live state; preserving files and inspecting {journal}"
            )

        _restore_entry(parent, provider_path, doc["provider"])
        _restore_entry(parent, override_path, doc["override"])
        doc["phase"] = "ROLLED_BACK"
        doc.pop("recovery_error", None)
        _write_journal(journal, doc)
        _cleanup_journal(parent, journal, doc)
    except ProviderTransactionRecoveryRequired as exc:
        # Keep terminal COMMITTED/ROLLED_BACK phases intact so a later retry can
        # only re-check their terminal image and clean the journal, never roll
        # them back. Interrupted APPLYING/PREPARED work records a recovery gate.
        if doc is not None and doc.get("phase") not in {"COMMITTED", "ROLLED_BACK"}:
            try:
                doc["phase"] = "RECOVERY_REQUIRED"
                doc["recovery_error"] = str(exc)
                _write_journal(journal, doc)
            except Exception:
                pass
        raise
    except Exception as exc:
        if doc is not None and doc.get("phase") not in {"COMMITTED", "ROLLED_BACK"}:
            try:
                doc["phase"] = "RECOVERY_REQUIRED"
                doc["recovery_error"] = str(exc)
                _write_journal(journal, doc)
            except Exception:
                pass
        raise ProviderTransactionRecoveryRequired(
            f"provider selection transaction needs manual recovery; inspect {journal}, {provider_path}, and {override_path}"
        ) from exc

def read_provider_selection_state(
    provider_path: str | Path,
    override_path: str | Path,
) -> tuple[bytes | None, bytes | None]:
    """Read both current private files once for parsing and plan construction."""
    provider = Path(provider_path).expanduser().absolute()
    override = Path(override_path).expanduser().absolute()
    if provider.parent != override.parent:
        raise ProviderTransactionError("provider config and override must share one state directory")
    _ensure_parent(provider.parent, create=False)
    return (
        _read_private(provider, "provider config"),
        _read_private(override, "domain source override"),
    )


def build_provider_selection_plan(
    *,
    provider_path: str | Path,
    override_path: str | Path,
    provider_candidate: bytes | None,
    override_candidate: bytes,
    manifest_path: str | Path = DEFAULT_MANIFEST,
    expected_provider_raw: bytes | None | object = ...,
    expected_override_raw: bytes | None | object = ...,
    expected_manifest_raw: bytes | object = ...,
) -> ActionPlan:
    """Validate candidate bytes and bind both original file observations."""
    provider = Path(provider_path).expanduser().absolute()
    override = Path(override_path).expanduser().absolute()
    manifest_target = Path(manifest_path).expanduser().absolute()
    if provider.parent != override.parent:
        raise ProviderTransactionError("provider config and override must share one state directory")
    _ensure_parent(provider.parent, create=False)
    old_provider = _read_private(provider, "provider config")
    old_override = _read_private(override, "domain source override")
    manifest_raw = _read_manifest(manifest_target)
    if expected_manifest_raw is not ... and manifest_raw != expected_manifest_raw:
        raise ProviderTransactionError("source manifest changed while the selection inputs were being prepared")
    if expected_provider_raw is not ... and old_provider != expected_provider_raw:
        raise ProviderTransactionError("provider config changed while the selection inputs were being prepared")
    if expected_override_raw is not ... and old_override != expected_override_raw:
        raise ProviderTransactionError("domain source overrides changed while the selection inputs were being prepared")
    if provider_candidate is not None:
        from routing.source_provider import load_provider_config
        provider_doc, _ = load_provider_config(provider, raw_content=provider_candidate)
        if provider_doc is None:
            raise ProviderTransactionError("provider candidate unexpectedly resolved to absent")
    from routing.domain_sources import parse_domain_source_document_text
    validate_domain_source_document(parse_domain_source_document_text(override_candidate))
    # Validate the combined effective manifest without publishing either candidate.
    load_source_manifest(
        manifest_target,
        overrides_path=override,
        provider_config_path=provider,
        manifest_raw=manifest_raw,
        provider_config_raw=provider_candidate,
        overrides_raw=override_candidate,
    )
    provider_sha = _digest(provider_candidate)
    override_sha = _digest(override_candidate)
    return ActionPlan.build(
        _ACTION_ID,
        targets=(
            PlanTarget("routing.sources.provider_config", "managed", _digest(old_provider)),
            PlanTarget("routing.sources.override", "managed", _digest(old_override)),
        ),
        preconditions=(
            "Both private source files match their reviewed SHA-256 observations",
            "provider_candidate_sha256:" + provider_sha,
            "override_candidate_sha256:" + override_sha,
            "provider_candidate_absent:" + ("true" if provider_candidate is None else "false"),
            "manifest_sha256:" + hashlib.sha256(manifest_raw).hexdigest(),
            "provider_path_sha256:" + _path_digest(provider),
            "override_path_sha256:" + _path_digest(override),
            "manifest_path_sha256:" + _path_digest(manifest_target),
        ),
        expected_effects=(
            "Publish the selected provider configuration or restore the reviewed v2fly default",
            "Publish the selected DLC tags while preserving extra domains and CIDRs",
            "Do not rebuild generated Client Whitelist artifacts; a separate rebuild is required after a provider change",
            "Do not modify Panel templates, Config Profiles, firewall rules or live traffic",
        ),
        confirmation_required=True,
    )


def apply_provider_selection_plan(
    plan: ActionPlan,
    *,
    provider_path: str | Path,
    override_path: str | Path,
    provider_candidate: bytes | None,
    override_candidate: bytes,
    manifest_path: str | Path = DEFAULT_MANIFEST,
) -> ActionResult:
    """Apply both files under deterministic locks with journaled rollback/recovery."""
    if (
        not isinstance(plan, ActionPlan)
        or plan.action_id != _ACTION_ID
        or not plan.verify_digest()
        or plan.confirmation_required is not True
    ):
        raise ProviderTransactionError("invalid or unauthorized provider-selection plan")
    provider = Path(provider_path).expanduser().absolute()
    override = Path(override_path).expanduser().absolute()
    manifest_target = Path(manifest_path).expanduser().absolute()
    path_preconditions = set(plan.preconditions)
    if (
        "provider_path_sha256:" + _path_digest(provider) not in path_preconditions
        or "override_path_sha256:" + _path_digest(override) not in path_preconditions
        or "manifest_path_sha256:" + _path_digest(manifest_target) not in path_preconditions
    ):
        raise ProviderTransactionError("provider-selection plan is bound to different file paths")
    if any(target.ownership != "managed" for target in plan.targets):
        raise ProviderTransactionError("provider-selection plan must target only managed files")
    if provider.parent != override.parent:
        raise ProviderTransactionError("provider config and override must share one state directory")
    provider_sha = _digest(provider_candidate)
    override_sha = _digest(override_candidate)
    preconditions = set(plan.preconditions)
    if (
        "provider_candidate_sha256:" + provider_sha not in preconditions
        or "override_candidate_sha256:" + override_sha not in preconditions
        or "provider_candidate_absent:" + ("true" if provider_candidate is None else "false") not in preconditions
    ):
        raise ProviderTransactionError("candidate bytes do not match the confirmed provider-selection plan")

    locks = _lock_files(provider, override)
    parent = provider.parent
    journal = _journal_path(parent)
    try:
        _recover_locked(provider, override)
        manifest_raw = _read_manifest(manifest_target)
        expected_manifest = next(
            (item.split(":", 1)[1] for item in plan.preconditions if item.startswith("manifest_sha256:")),
            None,
        )
        if expected_manifest is None or hashlib.sha256(manifest_raw).hexdigest() != expected_manifest:
            return ActionResult.build(
                plan, ActionStatus.FAILED,
                message_code="PROVIDER_MANIFEST_STALE",
                message="The reviewed source manifest changed after preview; reopen the selector and review the current state.",
            )
        target_map = {item.resource_id: item for item in plan.targets}
        if set(target_map) != {"routing.sources.provider_config", "routing.sources.override"}:
            raise ProviderTransactionError("provider-selection plan targets do not match the two managed files")
        old_provider = _read_private(provider, "provider config")
        old_override = _read_private(override, "domain source override")
        if (
            _digest(old_provider) != target_map["routing.sources.provider_config"].expected_state_sha256
            or _digest(old_override) != target_map["routing.sources.override"].expected_state_sha256
        ):
            return ActionResult.build(
                plan, ActionStatus.FAILED,
                message_code="PROVIDER_PLAN_STALE",
                message="Provider settings changed after preview; reopen the selector and review the current state.",
            )
        if old_provider == provider_candidate and old_override == override_candidate:
            return ActionResult.build(
                plan, ActionStatus.SUCCEEDED,
                message_code="PROVIDER_SELECTION_NO_CHANGE",
                message="The selected provider and source overrides already match the requested configuration.",
                changed=False,
            )

        operation_id = plan.operation_id
        entries: dict[str, dict[str, Any]] = {}
        for key, target, old, candidate in (
            ("provider", provider, old_provider, provider_candidate),
            ("override", override, old_override, override_candidate),
        ):
            backup_name = None
            if old is not None:
                backup_name = f".{target.name}.{operation_id}.backup"
                _atomic_bytes(parent / backup_name, old)
            stage_name = None
            if candidate is not None:
                stage_name = f".{target.name}.{operation_id}.stage"
                _atomic_bytes(parent / stage_name, candidate)
            entries[key] = {
                "before_sha256": _digest(old),
                "after_sha256": _digest(candidate),
                "backup_name": backup_name,
                "stage_name": stage_name,
            }
        doc = {
            "schema_version": 1,
            "operation_id": operation_id,
            "phase": "PREPARED",
            "provider_path": str(provider),
            "override_path": str(override),
            "provider": entries["provider"],
            "override": entries["override"],
        }
        _write_journal(journal, doc)
        doc["phase"] = "APPLYING"
        _write_journal(journal, doc)
        try:
            for key, target in (("provider", provider), ("override", override)):
                stage = _entry_path(parent, doc[key]["stage_name"])
                if stage is None:
                    try:
                        target.unlink()
                    except FileNotFoundError:
                        pass
                    _fsync_parent(parent)
                else:
                    os.replace(stage, target)
                    os.chmod(target, 0o600)
                    _fsync_parent(parent)
                doc[key]["stage_name"] = None
                _write_journal(journal, doc)

            if not _current_matches(provider, provider_sha) or not _current_matches(override, override_sha):
                raise ProviderTransactionError("provider selection final file read-back did not match staged candidates")
            effective = load_source_manifest(
                manifest_target,
                overrides_path=override,
                provider_config_path=provider,
                manifest_raw=manifest_raw,
                provider_config_raw=provider_candidate,
                overrides_raw=override_candidate,
            )
            if (
                effective["dlc"]["commit"] == ""
                or effective["dlc"]["repository"] == ""
                or not effective["dlc"]["tags"]
            ):
                raise ProviderTransactionError("effective domain source manifest is incomplete")
            doc["phase"] = "COMMITTED"
            _write_journal(journal, doc)
            try:
                _cleanup_journal(parent, journal, doc)
                journal_check = "transaction_journal_committed_and_cleaned"
            except Exception:
                if journal.exists():
                    return ActionResult.build(
                        plan, ActionStatus.RECOVERY_REQUIRED,
                        message_code="PROVIDER_SELECTION_CLEANUP_PENDING",
                        message="Both source files were committed and verified, but transaction cleanup remains pending.",
                        changed=(old_provider != provider_candidate or old_override != override_candidate),
                        recovery_reference=str(journal),
                    )
                # The commit record was durable before journal unlink. A failed
                # directory fsync after unlink cannot invalidate the verified file state.
                journal_check = "transaction_commit_verified_cleanup_fsync_unconfirmed"
            return ActionResult.build(
                plan, ActionStatus.VERIFIED,
                message_code="PROVIDER_SELECTION_VERIFIED",
                message="Provider configuration and domain source overrides were published and verified.",
                changed=(old_provider != provider_candidate or old_override != override_candidate),
                verified_checks=(
                    "provider_config_sha256_read_back",
                    "override_sha256_read_back",
                    "effective_manifest_loaded_from_candidate_bytes",
                    "both_resource_locks_held_through_publication",
                    journal_check,
                ),
            )
        except Exception as exc:
            try:
                _restore_entry(parent, provider, doc["provider"])
                _restore_entry(parent, override, doc["override"])
                doc["phase"] = "ROLLED_BACK"
                _write_journal(journal, doc)
                _cleanup_journal(parent, journal, doc)
            except Exception as recovery_exc:
                doc["phase"] = "RECOVERY_REQUIRED"
                try:
                    _write_journal(journal, doc)
                except Exception:
                    pass
                return ActionResult.build(
                    plan, ActionStatus.RECOVERY_REQUIRED,
                    message_code="PROVIDER_SELECTION_RECOVERY_REQUIRED",
                    message="Provider selection could not be fully restored; inspect the transaction journal and both source files.",
                    changed=True,
                    recovery_reference=str(journal),
                )
            return ActionResult.build(
                plan, ActionStatus.FAILED,
                message_code="PROVIDER_SELECTION_ROLLED_BACK",
                message="Provider selection failed; both source files were restored to their reviewed state.",
                changed=False,
            )
    except ProviderTransactionRecoveryRequired:
        return ActionResult.build(
            plan, ActionStatus.RECOVERY_REQUIRED,
            message_code="PROVIDER_SELECTION_RECOVERY_REQUIRED",
            message="A previous provider selection transaction needs manual recovery; inspect the journal and both source files.",
            changed=True,
            recovery_reference=str(journal),
        )
    finally:
        _close_locks(locks)


__all__ = [
    "ProviderTransactionError",
    "ProviderTransactionRecoveryRequired",
    "apply_provider_selection_plan",
    "build_provider_selection_plan",
    "read_provider_selection_manifest",
    "read_provider_selection_state",
]
