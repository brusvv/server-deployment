#!/usr/bin/env python3
"""Reversible lifecycle manager for Remnawave Client Whitelist templates."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import base64
import functools
import inspect
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Callable

import yaml

import remnawave_api
from routing import subscription_settings
from routing.client_whitelist_candidate import CandidateError, observe_file, ordered_directory_lease
from routing.whitelist import api as whitelist_api
from routing.whitelist import renderers as whitelist_renderers

DEFAULT_STATE_FILE = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "client-whitelist-lifecycle.json"
)
STATE_SCHEMA = 1
STATE_KIND = "server-deployment-client-whitelist-lifecycle"


class ClientWhitelistLifecycleError(RuntimeError):
    """Client Whitelist lifecycle operation cannot proceed safely."""


def _canonical_lifecycle_path(value: str | Path) -> Path:
    expanded = Path(value).expanduser()
    return Path(os.path.abspath(os.path.normpath(os.fspath(expanded))))


def _sidecar_resource_anchor(sidecar_path: Path) -> Path:
    """Find and pin the nearest existing private ancestor of a Sidecar path.

    The returned ancestor participates in the directory lease. The stable
    resource key itself remains the normalized absolute Sidecar pathname, so
    creating a previously absent Sidecar parent cannot change the lock identity.
    """
    whitelist_api._reject_symlink_components(sidecar_path)
    anchor_path = sidecar_path.parent
    while True:
        try:
            named = anchor_path.stat(follow_symlinks=False)
        except FileNotFoundError:
            parent = anchor_path.parent
            if parent == anchor_path:
                raise ClientWhitelistLifecycleError(
                    "cannot find an existing ancestor for the Sidecar resource path"
                )
            anchor_path = parent
            continue
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect Sidecar resource path ancestor {anchor_path}: {exc}"
            ) from exc
        break

    if (
        not stat.S_ISDIR(named.st_mode)
        or named.st_uid != os.geteuid()
        or stat.S_IMODE(named.st_mode) != 0o700
    ):
        raise ClientWhitelistLifecycleError(
            "nearest existing Sidecar resource ancestor must be a service-owned private directory (0700)"
        )

    flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        descriptor = os.open(anchor_path, flags)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot pin Sidecar resource ancestor without following symlinks: {exc}"
        ) from exc
    try:
        pinned = os.fstat(descriptor)
        try:
            current = anchor_path.stat(follow_symlinks=False)
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                "Sidecar resource ancestor disappeared during identity acquisition"
            ) from exc
        if (
            not stat.S_ISDIR(pinned.st_mode)
            or pinned.st_uid != os.geteuid()
            or stat.S_IMODE(pinned.st_mode) != 0o700
            or (pinned.st_dev, pinned.st_ino) != (named.st_dev, named.st_ino)
            or (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino)
        ):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource ancestor pathname identity changed during acquisition"
            )
    finally:
        os.close(descriptor)
    return anchor_path


def _resource_lock_root() -> Path:
    override = os.environ.get("SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT")
    if override:
        lock_root = _canonical_lifecycle_path(override)
    else:
        lock_root = (
            remnawave_api.DEFAULT_STATE_DIR.expanduser().absolute()
            / ".client-whitelist-resource-locks"
        )
    whitelist_api._reject_symlink_components(lock_root)
    try:
        lock_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        root_info = lock_root.stat(follow_symlinks=False)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot prepare the private resource-lock root: {exc}"
        ) from exc
    if (
        not stat.S_ISDIR(root_info.st_mode)
        or root_info.st_uid != os.geteuid()
        or stat.S_IMODE(root_info.st_mode) != 0o700
    ):
        raise ClientWhitelistLifecycleError(
            "resource-lock root must be a service-owned directory with exact mode 0700"
        )
    return lock_root


def _ensure_resource_lock_directory(lock_directory: Path, label: str) -> None:
    whitelist_api._reject_symlink_components(lock_directory)
    try:
        lock_directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot create {label} directory: {exc}"
        ) from exc
    try:
        lock_info = lock_directory.stat(follow_symlinks=False)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot inspect {label} directory: {exc}"
        ) from exc
    if (
        not stat.S_ISDIR(lock_info.st_mode)
        or lock_info.st_uid != os.geteuid()
        or stat.S_IMODE(lock_info.st_mode) != 0o700
    ):
        raise ClientWhitelistLifecycleError(
            f"{label} directory must be service-owned and mode 0700"
        )


def _sidecar_resource_lock_directory(
    sidecar_path: Path,
) -> tuple[Path, str, Path]:
    """Return a path-stable Sidecar lock identity and its nearest private ancestor."""
    anchor_path = _sidecar_resource_anchor(sidecar_path)
    lock_root = _resource_lock_root()
    resource_sha256 = hashlib.sha256(os.fsencode(str(sidecar_path))).hexdigest()
    lock_directory = lock_root / ("resource-" + resource_sha256)
    _ensure_resource_lock_directory(lock_directory, "Sidecar resource-lock")
    return lock_directory, resource_sha256, anchor_path


def _state_resource_lock_directory(state_path: Path) -> tuple[Path, str]:
    """Return the stable reverse-identity lock for one lifecycle state path."""
    lock_root = _resource_lock_root()
    state_sha256 = hashlib.sha256(os.fsencode(str(state_path))).hexdigest()
    lock_directory = lock_root / ("state-" + state_sha256)
    _ensure_resource_lock_directory(lock_directory, "lifecycle state resource-lock")
    return lock_directory, state_sha256
def _read_sidecar_resource_identity(path: Path) -> dict[str, Any]:
    """Read the small registry through a no-follow descriptor and revalidate its name."""
    whitelist_api._reject_symlink_components(path)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot open Sidecar resource identity without following links: {exc}"
        ) from exc
    try:
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink != 1
            or before.st_size > 8192
        ):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource identity must be a private single-link regular file"
            )
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(8193 - total, 4096))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > 8192:
                break
        raw = b"".join(chunks)
        after = os.fstat(descriptor)
        try:
            named = path.stat(follow_symlinks=False)
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                "Sidecar resource identity pathname disappeared during read"
            ) from exc
        identity = (before.st_dev, before.st_ino)
        if (
            (after.st_dev, after.st_ino) != identity
            or (named.st_dev, named.st_ino) != identity
            or len(raw) != before.st_size
            or after.st_size != before.st_size
            or len(raw) > 8192
        ):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource identity changed while being read"
            )
    finally:
        os.close(descriptor)

    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=whitelist_api._json_pairs,
        )
    except (UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
        raise ClientWhitelistLifecycleError(
            "Sidecar resource identity is corrupt or has duplicate JSON keys"
        ) from exc
    if not isinstance(document, dict):
        raise ClientWhitelistLifecycleError("Sidecar resource identity is not a JSON object")
    return document


def _publish_identity_registry(path: Path, expected: dict[str, Any], label: str) -> dict[str, Any]:
    whitelist_api._reject_symlink_components(path)
    encoded = (
        json.dumps(expected, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
    ).encode("utf-8")
    if not path.exists():
        try:
            whitelist_api._atomic_private_bytes(
                path,
                encoded,
                expected_current_exists=False,
                expected_current_sha256=None,
            )
        except whitelist_api.WhitelistAPIError:
            # A concurrent publisher may have won the create-only rename.
            if not path.exists():
                raise
    actual = _read_sidecar_resource_identity(path)
    if set(actual) != set(expected) or actual != expected:
        raise ClientWhitelistLifecycleError(
            f"{label} registry is corrupt or conflicts with the canonical resource identity"
        )
    return actual


def _find_existing_sidecar_binding_for_state(
    lock_root: Path,
    state_path: Path,
    requested_sidecar_path: Path,
) -> bool:
    """Inspect Agent 11 one-way registries before bootstrapping the reverse binding."""
    found = False
    try:
        entries = sorted(lock_root.iterdir(), key=lambda item: item.name)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot enumerate private Sidecar resource registries: {exc}"
        ) from exc
    for directory in entries:
        if not directory.name.startswith("resource-"):
            continue
        suffix = directory.name.removeprefix("resource-")
        if not re.fullmatch(r"[0-9a-f]{64}", suffix):
            raise ClientWhitelistLifecycleError(
                "private Sidecar resource-lock directory has an invalid identity name"
            )
        try:
            info = directory.stat(follow_symlinks=False)
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect Sidecar resource-lock directory {directory}: {exc}"
            ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource-lock directory failed owner/mode validation"
            )
        registry_path = directory / "resource-identity.json"
        try:
            registry_info = registry_path.stat(follow_symlinks=False)
        except FileNotFoundError:
            # A directory created before registry publication is not a binding.
            continue
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect Sidecar resource registry {registry_path}: {exc}"
            ) from exc
        if not stat.S_ISREG(registry_info.st_mode):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource registry is not a regular file"
            )
        actual = _read_sidecar_resource_identity(registry_path)
        expected_keys = {
            "schema_version", "kind", "resource_sha256", "sidecar_path", "state_file"
        }
        stored_sidecar = actual.get("sidecar_path")
        stored_state = actual.get("state_file")
        if (
            set(actual) != expected_keys
            or actual.get("schema_version") != 1
            or actual.get("kind") != "server-deployment-client-whitelist-sidecar-resource"
            or actual.get("resource_sha256") != suffix
            or not isinstance(stored_sidecar, str)
            or not Path(stored_sidecar).is_absolute()
            or str(_canonical_lifecycle_path(stored_sidecar)) != stored_sidecar
            or hashlib.sha256(os.fsencode(stored_sidecar)).hexdigest() != suffix
            or not isinstance(stored_state, str)
            or not Path(stored_state).is_absolute()
            or str(_canonical_lifecycle_path(stored_state)) != stored_state
        ):
            raise ClientWhitelistLifecycleError(
                "Sidecar resource registry identity does not match its directory name"
            )
        if actual.get("state_file") == str(state_path):
            if stored_sidecar != str(requested_sidecar_path):
                raise ClientWhitelistLifecycleError(
                    "lifecycle state_file is already bound to a different canonical Sidecar path; "
                    "refusing Panel and Sidecar mutations"
                )
            found = True
    return found


def _bind_sidecar_state_identity(
    lock_directory: Path,
    state_lock_directory: Path,
    sidecar_path: Path,
    state_path: Path,
    resource_sha256: str,
    state_sha256: str,
) -> None:
    """Bind canonical Sidecar/state paths in both directions under both resource leases."""
    sidecar_registry = lock_directory / "resource-identity.json"
    state_registry = state_lock_directory / "state-identity.json"
    sidecar_expected = {
        "schema_version": 1,
        "kind": "server-deployment-client-whitelist-sidecar-resource",
        "resource_sha256": resource_sha256,
        "sidecar_path": str(sidecar_path),
        "state_file": str(state_path),
    }
    state_expected = {
        "schema_version": 1,
        "kind": "server-deployment-client-whitelist-state-resource",
        "state_sha256": state_sha256,
        "state_file": str(state_path),
        "sidecar_path": str(sidecar_path),
        "resource_sha256": resource_sha256,
    }

    state_registry_exists = state_registry.exists()
    sidecar_registry_exists = sidecar_registry.exists()
    if state_registry_exists:
        actual_state = _read_sidecar_resource_identity(state_registry)
        if set(actual_state) != set(state_expected) or actual_state != state_expected:
            raise ClientWhitelistLifecycleError(
                "lifecycle state_file is already bound to a different canonical Sidecar path"
            )
        if not sidecar_registry_exists:
            raise ClientWhitelistLifecycleError(
                "Sidecar resource registry is missing while the reverse lifecycle binding exists"
            )
        _publish_identity_registry(sidecar_registry, sidecar_expected, "Sidecar resource")
        return

    # Upgrade legacy Agent 11 installations which have only Sidecar -> state
    # registries. This scan occurs under the state-resource lock, so another
    # new lifecycle process cannot claim the same state_file for a second Sidecar.
    previously_bound = _find_existing_sidecar_binding_for_state(
        lock_directory.parent,
        state_path,
        sidecar_path,
    )

    current_state = _load_state(state_path)
    journal = current_state.get("transaction_journal") if isinstance(current_state, dict) else None
    if (
        isinstance(current_state, dict)
        and current_state.get("status") in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED"}
        and isinstance(journal, dict)
        and journal.get("schema_version") == 2
        and not previously_bound
    ):
        raise ClientWhitelistLifecycleError(
            "legacy interrupted lifecycle journal has no prior canonical Sidecar binding; "
            "refusing ambiguous Recovery"
        )
    if isinstance(journal, dict) and journal.get("schema_version") == 3:
        if journal.get("sidecar_path") != str(sidecar_path):
            raise ClientWhitelistLifecycleError(
                "requested Sidecar path does not match the transaction journal"
            )

    _publish_identity_registry(sidecar_registry, sidecar_expected, "Sidecar resource")
    _publish_identity_registry(state_registry, state_expected, "lifecycle state resource")


def _ensure_private_state_parent(parent: Path) -> None:
    """Create missing path components privately; never change existing permissions."""
    whitelist_api._reject_symlink_components(parent)
    missing: list[Path] = []
    cursor = parent
    while True:
        try:
            cursor.stat(follow_symlinks=False)
            break
        except FileNotFoundError:
            missing.append(cursor)
            next_parent = cursor.parent
            if next_parent == cursor:
                raise ClientWhitelistLifecycleError(
                    f"cannot locate an existing ancestor for lifecycle state directory: {parent}"
                )
            cursor = next_parent
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect lifecycle state directory {cursor}: {exc}"
            ) from exc

    for directory in reversed(missing):
        created = False
        try:
            directory.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot create private lifecycle state directory {directory}: {exc}"
            ) from exc
        try:
            info = directory.stat(follow_symlinks=False)
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect lifecycle state directory {directory}: {exc}"
            ) from exc
        if created and stat.S_IMODE(info.st_mode) != 0o700:
            try:
                os.chmod(directory, 0o700, follow_symlinks=False)
                info = directory.stat(follow_symlinks=False)
            except OSError as exc:
                raise ClientWhitelistLifecycleError(
                    f"cannot set private mode on newly created lifecycle directory {directory}: {exc}"
                ) from exc
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ClientWhitelistLifecycleError(
                f"existing lifecycle state directory must already be service-owned and mode 0700: {directory}"
            )
    final_info = parent.stat(follow_symlinks=False)
    if (
        not stat.S_ISDIR(final_info.st_mode)
        or final_info.st_uid != os.geteuid()
        or stat.S_IMODE(final_info.st_mode) != 0o700
    ):
        raise ClientWhitelistLifecycleError(
            f"lifecycle state directory must already be service-owned and mode 0700: {parent}"
        )

def _serialized_lifecycle(function):
    """Serialize a Sidecar resource and its canonical lifecycle state.

    A private resource directory, keyed by the normalized absolute Sidecar
    pathname, exists independently of the Sidecar parent. Its durable registry
    binds that Sidecar to one state_file before the wrapped lifecycle body can
    perform any Panel mutation. The directory-inode lease also includes the
    state directory and, when present, the Sidecar parent. Directory descriptors
    are ordered by (st_dev, st_ino) and held through terminal journal/state fsync.

    The wrapper binds the original function signature before path resolution,
    so positional and keyword state_file/sidecar_file arguments share the same
    resource identity enforcement. The resource registry and lock directories
    are persistent coordination metadata: do not unlink or recreate them during
    service operation. Root, DAC-bypass privileges and same-service-UID code
    deliberately bypassing this protocol remain trusted principals.
    """
    signature = inspect.signature(function)

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        # Resolve the original declared signature first. Reading kwargs alone
        # would miss positional state_file/sidecar_file arguments and could bind
        # the persistent Sidecar registry to a default path different from the
        # path the wrapped function actually mutates.
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        state_value = bound.arguments.get("state_file", DEFAULT_STATE_FILE)
        sidecar_value = bound.arguments.get("sidecar_file") or whitelist_api.DEFAULT_SIDECAR_FILE
        state_path = _canonical_lifecycle_path(state_value)
        sidecar_path = _canonical_lifecycle_path(sidecar_value)
        parent = state_path.parent
        sidecar_parent = sidecar_path.parent
        whitelist_api._reject_symlink_components(parent)
        whitelist_api._reject_symlink_components(sidecar_path)

        # Preview/read-only operations never mutate existing permissions.
        # Only missing directories created by this application receive mode 0700.
        _ensure_private_state_parent(parent)
        try:
            sidecar_info = sidecar_parent.stat(follow_symlinks=False)
        except FileNotFoundError:
            sidecar_info = None
        except OSError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot inspect Sidecar directory: {exc}"
            ) from exc
        if sidecar_info is not None and (
            not stat.S_ISDIR(sidecar_info.st_mode)
            or sidecar_info.st_uid != os.geteuid()
            or stat.S_IMODE(sidecar_info.st_mode) != 0o700
        ):
            raise ClientWhitelistLifecycleError(
                f"Sidecar directory must be a service-owned private directory (0700): {sidecar_parent}"
            )

        lock_directory, resource_sha256, resource_anchor = _sidecar_resource_lock_directory(sidecar_path)
        state_lock_directory, state_sha256 = _state_resource_lock_directory(state_path)
        directories = [parent, lock_directory, state_lock_directory, resource_anchor]
        if sidecar_info is not None:
            directories.append(sidecar_parent)

        try:
            with ordered_directory_lease(directories):
                # Registry validation is inside the stable Sidecar lease and
                # precedes the wrapped function (including all Panel calls).
                _bind_sidecar_state_identity(
                    lock_directory,
                    state_lock_directory,
                    sidecar_path,
                    state_path,
                    resource_sha256,
                    state_sha256,
                )
                bound.arguments["state_file"] = state_path
                bound.arguments["sidecar_file"] = sidecar_path
                return function(*bound.args, **bound.kwargs)
        except CandidateError as exc:
            raise ClientWhitelistLifecycleError(
                f"cannot acquire stable lifecycle/Sidecar resource lease: {exc}"
            ) from exc
    return wrapper

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _artifact_sha256(path: str | Path) -> str:
    target = Path(path)
    try:
        if target.is_symlink() or not target.is_file():
            raise ClientWhitelistLifecycleError(
                f"generated Client Whitelist artifact is not a regular file: {target}"
            )
        return hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot read generated Client Whitelist artifact {target}: {exc}"
        ) from exc


def _load_state(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any] | None:
    target = Path(path)
    if not target.exists():
        whitelist_api._reject_symlink_components(target)
        return None
    document = whitelist_api._read_private_json(target, "Client Whitelist lifecycle state")
    checksum = document.get("state_sha256")
    unsigned = {key: value for key, value in document.items() if key != "state_sha256"}
    if (
        document.get("schema_version") != STATE_SCHEMA
        or document.get("kind") != STATE_KIND
        or not isinstance(checksum, str)
        or checksum != whitelist_api._sha256(unsigned)
    ):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist lifecycle state has an unsupported schema or checksum mismatch"
        )
    status = document.get("status")
    if status not in {"OFF", "APPLYING", "ACTIVE", "DISABLING", "RECOVERY_REQUIRED"}:
        raise ClientWhitelistLifecycleError("Client Whitelist lifecycle state has an invalid status")
    return document


def _write_state(path: str | Path, state: dict[str, Any]) -> None:
    unsigned = {key: value for key, value in state.items() if key != "state_sha256"}
    document = deepcopy(unsigned)
    document["state_sha256"] = whitelist_api._sha256(unsigned)
    whitelist_api._atomic_private_json(Path(path), document)




def _archive_transaction_journal(
    state_file: str | Path,
    journal: dict[str, Any],
    terminal_phase: str,
) -> dict[str, str]:
    """Durably retain a terminal journal outside the compact lifecycle checkpoint."""
    if terminal_phase not in {"COMMITTED", "ROLLED_BACK"}:
        raise ClientWhitelistLifecycleError("invalid terminal transaction journal phase")
    transaction_id = journal.get("transaction_id")
    if not isinstance(transaction_id, str) or not re.fullmatch(r"[0-9a-f]{32}", transaction_id):
        raise ClientWhitelistLifecycleError("cannot archive a journal with an invalid transaction identity")

    state_path = Path(state_file).expanduser().absolute()
    archive_dir = state_path.parent / (state_path.name + ".transactions")
    whitelist_api._reject_symlink_components(archive_dir)
    created = not archive_dir.exists()
    try:
        archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = archive_dir.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise ClientWhitelistLifecycleError(
                "transaction archive directory must be operator-owned and mode 0700"
            )
        if created:
            parent_fd = os.open(
                archive_dir.parent,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
    except OSError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot prepare private transaction archive directory: {exc}"
        ) from exc

    archive_path = archive_dir / (transaction_id + ".json")
    whitelist_api._reject_symlink_components(archive_path)
    archived = deepcopy(journal)
    archived["phase"] = terminal_phase
    archived["completed_at"] = _now()
    archived["archive_schema_version"] = 1
    try:
        whitelist_api._create_private_json_exclusive(archive_path, archived)
    except FileExistsError:
        # A concurrent terminal writer may have won the create-only race.
        # Accept only an archive with the same transaction identity and an
        # immutable recovery-evidence prefix; never overwrite it.
        existing = whitelist_api._read_private_json(
            archive_path, "Client Whitelist terminal transaction journal"
        )
        expected = deepcopy(journal)
        expected["phase"] = terminal_phase
        existing_core = {
            key: value for key, value in existing.items()
            if key not in {"completed_at", "archive_schema_version", "recovery_evidence"}
        }
        expected_core = {
            key: value for key, value in expected.items()
            if key not in {"completed_at", "archive_schema_version", "recovery_evidence"}
        }
        archived_evidence = existing.get("recovery_evidence")
        current_evidence = expected.get("recovery_evidence")
        evidence_is_immutable_prefix = (
            isinstance(archived_evidence, list)
            and isinstance(current_evidence, list)
            and len(archived_evidence) <= len(current_evidence)
            and current_evidence[:len(archived_evidence)] == archived_evidence
        )
        if (
            existing.get("transaction_id") != transaction_id
            or existing.get("phase") != terminal_phase
            or existing.get("archive_schema_version") != 1
            or existing_core != expected_core
            or not evidence_is_immutable_prefix
        ):
            raise ClientWhitelistLifecycleError(
                "terminal transaction archive already exists with conflicting content or identity"
            )

    raw = archive_path.read_bytes()
    return {
        "journal_file": str(archive_path),
        "journal_sha256": hashlib.sha256(raw).hexdigest(),
    }


def _remove_state(path: str | Path) -> None:
    target = Path(path)
    try:
        whitelist_api._unlink_private_file(target)
    except whitelist_api.WhitelistAPIError as exc:
        raise ClientWhitelistLifecycleError(
            f"cannot durably remove Client Whitelist lifecycle state: {exc}"
        ) from exc


def status(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any]:
    state = _load_state(path)
    if state is None:
        return {
            "mode": "CLIENT_WHITELIST_LIFECYCLE_STATUS",
            "status": "OFF",
            "state_file": str(path),
            "managed_template_count": 0,
        }
    templates = state.get("templates", [])
    return {
        "mode": "CLIENT_WHITELIST_LIFECYCLE_STATUS",
        "status": state["status"],
        "state_file": str(path),
        "managed_template_count": len(templates) if isinstance(templates, list) else 0,
        "formats": state.get("formats", []),
        "scope_mode": state.get("scope_mode"),
        "artifact_sha256": state.get("artifact_sha256"),
        "delivery_fingerprint": state.get("delivery_fingerprint"),
        "updated_at": state.get("updated_at"),
        "recovery_required": state["status"] in {
            "APPLYING", "DISABLING", "RECOVERY_REQUIRED"
        },
        "last_reconciliation": state.get("last_reconciliation"),
        "panel_changed": False,
    }



def _journal_resource(record, before_payload, after_payload):
    return {
        "format": record["format"],
        "template_type": record["template_type"],
        "name": record["name"],
        "uuid": record["uuid"],
        "field": record["field"],
        "before_payload": deepcopy(before_payload),
        "before_sha256": whitelist_api._sha256(before_payload),
        "after_payload": deepcopy(after_payload),
        "after_sha256": whitelist_api._sha256(after_payload),
    }


def _journal_sidecar(payload, existed, raw_bytes=None):
    if type(existed) is not bool:
        raise ClientWhitelistLifecycleError("sidecar journal existence must be a boolean")
    if existed:
        # Never synthesize an existing sidecar before-image from parsed
        # JSON: that would silently discard original whitespace/key order.
        # Callers must provide the exact bytes they actually observed.
        exact_bytes = raw_bytes
        if not isinstance(exact_bytes, bytes):
            raise ClientWhitelistLifecycleError("sidecar raw before/after image is not bytes")
        try:
            parsed = json.loads(
                exact_bytes.decode("utf-8"),
                object_pairs_hook=whitelist_api._json_pairs,
            )
        except (UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
            raise ClientWhitelistLifecycleError("sidecar raw before/after image is not valid unambiguous JSON") from exc
        if parsed != payload:
            raise ClientWhitelistLifecycleError("sidecar raw bytes do not represent the journaled payload")
        raw_digest = whitelist_api._raw_sha256(exact_bytes)
        raw_b64 = base64.b64encode(exact_bytes).decode("ascii")
    else:
        if raw_bytes not in (None, b""):
            raise ClientWhitelistLifecycleError("absent sidecar image cannot contain raw bytes")
        raw_digest = None
        raw_b64 = None
    return {
        "existed": existed,
        "payload": deepcopy(payload),
        "sha256": whitelist_api._sha256(payload),
        "raw_sha256": raw_digest,
        "raw_bytes_b64": raw_b64,
    }


def _sidecar_raw_bytes(image):
    if not isinstance(image, dict) or type(image.get("existed")) is not bool:
        raise ClientWhitelistLifecycleError("sidecar raw image is malformed")
    if not image["existed"]:
        if image.get("raw_sha256") is not None or image.get("raw_bytes_b64") is not None:
            raise ClientWhitelistLifecycleError("absent sidecar image contains raw-byte data")
        return None
    encoded = image.get("raw_bytes_b64")
    digest = image.get("raw_sha256")
    if not isinstance(encoded, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ClientWhitelistLifecycleError("existing sidecar image is missing raw-byte provenance")
    try:
        raw = base64.b64decode(encoded, validate=True)
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=whitelist_api._json_pairs)
    except (ValueError, UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
        raise ClientWhitelistLifecycleError("journaled sidecar raw-byte image is corrupt") from exc
    if whitelist_api._raw_sha256(raw) != digest or parsed != image.get("payload"):
        raise ClientWhitelistLifecycleError("journaled sidecar raw-byte fingerprint does not match its payload")
    return raw


def _state_sidecar_raw(state, prefix):
    existed = state.get(prefix + "_existed")
    encoded = state.get(prefix + "_raw_bytes_b64")
    digest = state.get(prefix + "_raw_sha256")
    if existed is False:
        if encoded is not None or digest is not None:
            raise ClientWhitelistLifecycleError(f"{prefix} absent raw-byte checkpoint is malformed")
        return None
    if existed is not True:
        raise ClientWhitelistLifecycleError(f"{prefix} existence checkpoint is missing")
    if not isinstance(encoded, str) or not isinstance(digest, str):
        raise ClientWhitelistLifecycleError(
            f"{prefix} raw-byte provenance is missing; refusing a byte-inexact sidecar restore"
        )
    try:
        raw = base64.b64decode(encoded, validate=True)
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=whitelist_api._json_pairs)
    except (ValueError, UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
        raise ClientWhitelistLifecycleError(f"{prefix} raw-byte checkpoint is corrupt") from exc
    if whitelist_api._raw_sha256(raw) != digest or parsed != state.get(prefix):
        raise ClientWhitelistLifecycleError(f"{prefix} raw-byte checkpoint does not match the saved payload")
    return raw


def _build_transaction_journal(
    operation,
    previous_state,
    resources,
    sidecar_before,
    sidecar_after,
    sidecar_after_existed,
    backup=None,
    sidecar_after_raw_bytes=None,
    sidecar_file: str | Path | None = None,
):
    import uuid
    backup_path = Path(backup) if backup else None
    backup_sha256 = None
    if backup_path is not None:
        whitelist_api._require_private_file(
            backup_path, "Client Whitelist transaction backup"
        )
        backup_sha256 = whitelist_api._raw_sha256(backup_path.read_bytes())
    if sidecar_file is None:
        raise ClientWhitelistLifecycleError(
            "new lifecycle transactions require an explicit canonical Sidecar path"
        )
    canonical_sidecar_path = _canonical_lifecycle_path(sidecar_file)
    return {
        "schema_version": 3,
        "sidecar_path": str(canonical_sidecar_path),
        "transaction_id": uuid.uuid4().hex,
        "operation": operation,
        "phase": "PREPARED",
        "started_at": _now(),
        "previous_lifecycle_state": deepcopy(previous_state),
        "resources": deepcopy(resources),
        "sidecar_before": deepcopy(sidecar_before),
        "sidecar_after": _journal_sidecar(sidecar_after, sidecar_after_existed, sidecar_after_raw_bytes),
        "backup": str(backup_path) if backup_path else None,
        "backup_sha256": backup_sha256,
        "recovery_evidence": [],
    }


def _validate_transaction_journal(journal, state_status):
    legacy_keys = {
        "schema_version", "transaction_id", "operation", "phase", "started_at",
        "previous_lifecycle_state", "resources", "sidecar_before", "sidecar_after",
        "backup", "backup_sha256", "recovery_evidence",
    }
    current_keys = legacy_keys | {"sidecar_path"}
    if not isinstance(journal, dict):
        raise ClientWhitelistLifecycleError("Client Whitelist transaction journal is malformed")
    journal_schema = journal.get("schema_version")
    if (
        (journal_schema == 2 and set(journal) != legacy_keys)
        or (journal_schema == 3 and set(journal) != current_keys)
        or journal_schema not in {2, 3}
    ):
        raise ClientWhitelistLifecycleError("Client Whitelist transaction journal is malformed")
    if not isinstance(journal.get("transaction_id"), str):
        raise ClientWhitelistLifecycleError("Client Whitelist transaction journal identity is invalid")
    if len(journal["transaction_id"]) != 32 or any(c not in "0123456789abcdef" for c in journal["transaction_id"]):
        raise ClientWhitelistLifecycleError("Client Whitelist transaction ID is invalid")
    if journal_schema == 3:
        recorded_sidecar = journal.get("sidecar_path")
        if (
            not isinstance(recorded_sidecar, str)
            or not Path(recorded_sidecar).is_absolute()
            or str(_canonical_lifecycle_path(recorded_sidecar)) != recorded_sidecar
        ):
            raise ClientWhitelistLifecycleError(
                "Client Whitelist transaction journal Sidecar path is not canonical"
            )
    if (
        journal.get("backup") is None and journal.get("backup_sha256") is not None
    ) or (
        journal.get("backup") is not None
        and (
            not isinstance(journal.get("backup"), str)
            or not isinstance(journal.get("backup_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", journal["backup_sha256"])
        )
    ):
        raise ClientWhitelistLifecycleError("Client Whitelist transaction backup identity is invalid")
    operation = journal.get("operation")
    if (state_status == "APPLYING" and operation != "APPLY") or (
        state_status == "DISABLING" and operation != "DISABLE"
    ) or operation not in {"APPLY", "DISABLE"}:
        raise ClientWhitelistLifecycleError("Client Whitelist transaction journal operation does not match lifecycle state")
    resources = journal.get("resources")
    if not isinstance(resources, list) or not resources:
        raise ClientWhitelistLifecycleError("Client Whitelist transaction has no resource records")
    seen = set()
    for item in resources:
        if not isinstance(item, dict) or set(item) != {
            "format", "template_type", "name", "uuid", "field",
            "before_payload", "before_sha256", "after_payload", "after_sha256",
        }:
            raise ClientWhitelistLifecycleError("Client Whitelist transaction resource is malformed")
        key = item.get("uuid")
        if not isinstance(key, str) or key in seen:
            raise ClientWhitelistLifecycleError("Client Whitelist transaction has duplicate or invalid template identity")
        seen.add(key)
        if item.get("format") not in whitelist_api.FORMATS or item.get("template_type") != whitelist_api.TEMPLATE_TYPES[item["format"]] or item.get("field") != whitelist_api.TEMPLATE_FIELDS[item["format"]]:
            raise ClientWhitelistLifecycleError("Client Whitelist transaction target contract is invalid")
        for side in ("before", "after"):
            payload = item.get(side + "_payload")
            digest = item.get(side + "_sha256")
            if not isinstance(payload, dict) or digest != whitelist_api._sha256(payload):
                raise ClientWhitelistLifecycleError("Client Whitelist transaction payload fingerprint is invalid")
    for key in ("sidecar_before", "sidecar_after"):
        item = journal.get(key)
        if (
            not isinstance(item, dict)
            or set(item) != {"existed", "payload", "sha256", "raw_sha256", "raw_bytes_b64"}
            or type(item.get("existed")) is not bool
            or not isinstance(item.get("payload"), dict)
            or item.get("sha256") != whitelist_api._sha256(item["payload"])
        ):
            raise ClientWhitelistLifecycleError("Client Whitelist transaction sidecar fingerprint is invalid")
        _sidecar_raw_bytes(item)
    evidence = journal.get("recovery_evidence")
    if not isinstance(evidence, list):
        raise ClientWhitelistLifecycleError("Client Whitelist recovery evidence is malformed")
    return journal


def _verify_disable_backup(journal):
    if journal.get("operation") != "DISABLE":
        return
    backup_value = journal.get("backup")
    backup_digest = journal.get("backup_sha256")
    if not isinstance(backup_value, str) or not isinstance(backup_digest, str):
        raise ClientWhitelistLifecycleError("DISABLE recovery journal has no verified backup reference")
    backup_path = Path(backup_value)
    whitelist_api._require_private_file(
        backup_path, "Client Whitelist DISABLE recovery backup"
    )
    raw_backup = backup_path.read_bytes()
    if whitelist_api._raw_sha256(raw_backup) != backup_digest:
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup raw SHA-256 mismatch")
    try:
        backup = json.loads(
            raw_backup.decode("utf-8"),
            object_pairs_hook=whitelist_api._json_pairs,
        )
    except (UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup is not valid unambiguous JSON") from exc
    if not isinstance(backup, dict):
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup root is malformed")
    if backup.get("schema_version") != 2 or backup.get("kind") != "server-deployment-client-whitelist-disable":
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup schema is invalid")

    before = journal["sidecar_before"]
    after = journal["sidecar_after"]
    if (
        backup.get("managed_sidecar") != before["payload"]
        or backup.get("managed_sidecar_existed") != before["existed"]
        or backup.get("managed_sidecar_raw_sha256") != before["raw_sha256"]
        or backup.get("managed_sidecar_raw_bytes_b64") != before["raw_bytes_b64"]
        or backup.get("baseline_sidecar") != after["payload"]
        or backup.get("baseline_sidecar_existed") != after["existed"]
        or backup.get("baseline_sidecar_raw_sha256") != after["raw_sha256"]
        or backup.get("baseline_sidecar_raw_bytes_b64") != after["raw_bytes_b64"]
    ):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist DISABLE backup sidecar raw-byte images do not match the journal"
        )
    backup_templates = backup.get("templates")
    if not isinstance(backup_templates, list):
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup template inventory is malformed")
    backup_by_uuid = {
        item.get("uuid"): item for item in backup_templates
        if isinstance(item, dict) and isinstance(item.get("uuid"), str)
    }
    if len(backup_by_uuid) != len(backup_templates) or set(backup_by_uuid) != {
        item["uuid"] for item in journal["resources"]
    }:
        raise ClientWhitelistLifecycleError("Client Whitelist DISABLE backup target set does not match the journal")
    for item in journal["resources"]:
        saved = backup_by_uuid[item["uuid"]]
        if (
            saved.get("format") != item["format"]
            or saved.get("template_type") != item["template_type"]
            or saved.get("name") != item["name"]
            or saved.get("current_managed_payload") != item["before_payload"]
            or saved.get("restore_payload") != item["after_payload"]
        ):
            raise ClientWhitelistLifecycleError(
                "Client Whitelist DISABLE backup template images do not match the journal"
            )


def _classify_resource(current, before, after):
    digest = whitelist_api._sha256(current)
    matches_before = digest == before["sha256"] and current == before["payload"]
    matches_after = digest == after["sha256"] and current == after["payload"]
    if matches_before and matches_after:
        return "BOTH"
    if matches_before:
        return "BEFORE"
    if matches_after:
        return "AFTER"
    return "THIRD"


def _verify_apply_backup(journal):
    if journal.get("operation") != "APPLY":
        return
    before = journal["sidecar_before"]
    after = journal["sidecar_after"]
    changed_resources = [
        item for item in journal["resources"]
        if item["before_payload"] != item["after_payload"]
    ]
    sidecar_changed = (
        before["existed"] != after["existed"]
        or before["raw_sha256"] != after["raw_sha256"]
        or before["payload"] != after["payload"]
    )
    backup_value = journal.get("backup")
    backup_digest = journal.get("backup_sha256")
    if backup_value is None:
        if changed_resources or sidecar_changed:
            raise ClientWhitelistLifecycleError(
                "APPLY recovery journal has mutations but no bound raw-byte backup"
            )
        return
    if not isinstance(backup_value, str) or not isinstance(backup_digest, str):
        raise ClientWhitelistLifecycleError("APPLY recovery backup reference is malformed")
    backup_path = Path(backup_value)
    whitelist_api._require_private_file(
        backup_path, "Client Whitelist APPLY recovery backup"
    )
    raw_backup = backup_path.read_bytes()
    if whitelist_api._raw_sha256(raw_backup) != backup_digest:
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup raw SHA-256 mismatch")
    try:
        backup = json.loads(
            raw_backup.decode("utf-8"),
            object_pairs_hook=whitelist_api._json_pairs,
        )
    except (UnicodeError, json.JSONDecodeError, whitelist_api.WhitelistAPIError) as exc:
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup is not valid unambiguous JSON") from exc
    if (
        not isinstance(backup, dict)
        or backup.get("schema_version") != 2
        or backup.get("kind") != "server-deployment-client-whitelist"
    ):
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup schema is invalid")

    if (
        backup.get("singbox_sidecar") != before["payload"]
        or backup.get("singbox_sidecar_existed") != before["existed"]
        or backup.get("singbox_sidecar_raw_sha256") != before["raw_sha256"]
        or backup.get("singbox_sidecar_raw_bytes_b64") != before["raw_bytes_b64"]
    ):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist APPLY backup sidecar before-image does not match the journal"
        )
    saved_templates = backup.get("templates")
    if not isinstance(saved_templates, list):
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup template inventory is malformed")
    saved_by_uuid = {
        item.get("uuid"): item for item in saved_templates
        if isinstance(item, dict) and isinstance(item.get("uuid"), str)
    }
    if len(saved_by_uuid) != len(saved_templates):
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup has duplicate/invalid template identities")
    resource_by_uuid = {item["uuid"]: item for item in journal["resources"]}
    if not set(resource_by_uuid).issuperset(saved_by_uuid):
        raise ClientWhitelistLifecycleError("Client Whitelist APPLY backup contains unknown template targets")
    for item in changed_resources:
        if item["uuid"] not in saved_by_uuid:
            raise ClientWhitelistLifecycleError(
                "Client Whitelist APPLY backup is missing a changed template before-image"
            )
    for template_uuid, saved in saved_by_uuid.items():
        resource = resource_by_uuid[template_uuid]
        if (
            saved.get("format") != resource["format"]
            or saved.get("template_type") != resource["template_type"]
            or saved.get("name") != resource["name"]
            or saved.get("payload") != resource["before_payload"]
            or saved.get("sha256") != resource["before_sha256"]
        ):
            raise ClientWhitelistLifecycleError(
                "Client Whitelist APPLY backup template before-image does not match the journal"
            )


def _classify_sidecar(path, before, after):
    try:
        snapshot = whitelist_api._read_sidecar_snapshot(path)
    except Exception as exc:
        return "UNKNOWN", f"sidecar snapshot failed: {type(exc).__name__}", None
    exists = snapshot["exists"]
    current = snapshot["payload"]
    digest = snapshot["semantic_sha256"]
    raw_digest = snapshot["raw_sha256"]
    matches_before = (exists == before["existed"] and current == before["payload"] and digest == before["sha256"] and raw_digest == before["raw_sha256"])
    matches_after = (exists == after["existed"] and current == after["payload"] and digest == after["sha256"] and raw_digest == after["raw_sha256"])
    if matches_before and matches_after:
        return "BOTH", None, raw_digest
    if matches_before:
        return "BEFORE", None, raw_digest
    if matches_after:
        return "AFTER", None, raw_digest
    return "THIRD", "Sidecar snapshot raw-byte or payload fingerprint matches neither transaction image", raw_digest

def _recovery_resolution_path(state_file, transaction_id: str, resource_id: str) -> Path:
    state_path = _canonical_lifecycle_path(state_file)
    resource_digest = hashlib.sha256(resource_id.encode("utf-8")).hexdigest()
    directory = Path(str(state_path) + ".recovery-resolutions")
    return directory / f"{transaction_id}.{resource_digest}.json"


def _read_recovery_resolution(state_file, transaction_id: str, resource_id: str):
    path = _recovery_resolution_path(state_file, transaction_id, resource_id)
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    document = whitelist_api._read_private_json(
        path, "Client Whitelist operator recovery resolution"
    )
    if (
        not isinstance(document, dict)
        or document.get("schema_version") != 1
        or document.get("kind") != "client-whitelist-recovery-operator-resolution"
        or document.get("transaction_id") != transaction_id
        or document.get("state_file") != str(_canonical_lifecycle_path(state_file))
        or not isinstance(document.get("state_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", document["state_sha256"])
        or document.get("resource_id") != resource_id
        or document.get("action") != "PRESERVE_THIRD"
        or document.get("classification") != "THIRD"
        or document.get("digest_kind") != (
            "RAW_BYTES" if resource_id == "singbox-sidecar" else "CANONICAL_PAYLOAD"
        )
        or not isinstance(document.get("observed_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", document["observed_sha256"])
        or not isinstance(document.get("reason"), str)
        or not document["reason"].strip()
        or len(document["reason"]) > 512
        or not isinstance(document.get("created_at"), str)
    ):
        raise ClientWhitelistLifecycleError(
            f"operator recovery resolution is malformed or has a different identity: {path}"
        )
    return document


def _recovery_inventory(state, panel, sidecar_file, api_call_fn):
    journal = _validate_transaction_journal(state.get("transaction_journal"), state["status"])
    if journal.get("schema_version") == 3:
        if journal.get("sidecar_path") != str(_canonical_lifecycle_path(sidecar_file)):
            raise ClientWhitelistLifecycleError(
                "Recovery Sidecar path does not match the canonical path recorded in the transaction journal"
            )
    _verify_apply_backup(journal)
    _verify_disable_backup(journal)
    if journal.get("phase") not in {"PREPARED", "APPLYING", "COMPENSATING", "COMMIT_INTENT"}:
        raise ClientWhitelistLifecycleError("Client Whitelist transaction journal phase is invalid")
    previous = journal.get("previous_lifecycle_state")
    if previous is not None:
        if (
            not isinstance(previous, dict)
            or previous.get("status") != "ACTIVE"
            or previous.get("schema_version") != STATE_SCHEMA
            or previous.get("kind") != STATE_KIND
            or previous.get("state_sha256") != whitelist_api._sha256(
                {key: value for key, value in previous.items() if key != "state_sha256"}
            )
        ):
            raise ClientWhitelistLifecycleError("previous ACTIVE lifecycle checkpoint is invalid")
    elif journal["operation"] != "APPLY":
        raise ClientWhitelistLifecycleError("DISABLE transaction has no prior ACTIVE checkpoint")


    before_image = journal["sidecar_before"]
    if (
        (
            previous.get("managed_sidecar") if previous is not None
            else state.get("baseline_sidecar")
        ) != before_image["payload"]
        or (
            previous.get("managed_sidecar_existed") if previous is not None
            else state.get("baseline_sidecar_existed")
        ) != before_image["existed"]
        or (
            previous.get("managed_sidecar_raw_sha256") if previous is not None
            else state.get("baseline_sidecar_raw_sha256")
        ) != before_image["raw_sha256"]
        or (
            previous.get("managed_sidecar_raw_bytes_b64") if previous is not None
            else state.get("baseline_sidecar_raw_bytes_b64")
        ) != before_image["raw_bytes_b64"]
    ):
        raise ClientWhitelistLifecycleError(
            "journal raw-byte sidecar BEFORE image does not match the prior lifecycle checkpoint"
        )

    state_sidecar_image = (
        journal["sidecar_after"] if journal["operation"] == "APPLY"
        else journal["sidecar_before"]
    )
    if (
        state.get("managed_sidecar") != state_sidecar_image["payload"]
        or state.get("managed_sidecar_existed") != state_sidecar_image["existed"]
        or state.get("managed_sidecar_raw_sha256") != state_sidecar_image["raw_sha256"]
        or state.get("managed_sidecar_raw_bytes_b64") != state_sidecar_image["raw_bytes_b64"]
    ):
        raise ClientWhitelistLifecycleError(
            "journal raw-byte sidecar managed image does not match the lifecycle checkpoint"
        )

    state_records = state.get("templates")
    if not isinstance(state_records, list) or not state_records:
        raise ClientWhitelistLifecycleError("interrupted lifecycle has no managed template records")
    state_by_uuid = {
        record.get("uuid"): record for record in state_records
        if isinstance(record, dict) and isinstance(record.get("uuid"), str)
    }
    if len(state_by_uuid) != len(state_records):
        raise ClientWhitelistLifecycleError("interrupted lifecycle template records are ambiguous")
    if set(state_by_uuid) != {item["uuid"] for item in journal["resources"]}:
        raise ClientWhitelistLifecycleError("journal targets do not exactly match the lifecycle template set")
    for item in journal["resources"]:
        state_record = state_by_uuid[item["uuid"]]
        if (
            state_record.get("format") != item["format"]
            or state_record.get("template_type") != item["template_type"]
            or state_record.get("name") != item["name"]
            or state_record.get("field") != item["field"]
        ):
            raise ClientWhitelistLifecycleError("journal template identity differs from lifecycle state")

    # The lifecycle status may have been changed to RECOVERY_REQUIRED by an
    # earlier blocked recovery. The journal operation remains authoritative.
    observations = []
    for resource in journal["resources"]:
        record = {key: resource[key] for key in ("format", "template_type", "name", "uuid", "field")}
        try:
            current = _read_payload(panel, record, api_call_fn=api_call_fn)
            classification = _classify_resource(
                current,
                {"payload": resource["before_payload"], "sha256": resource["before_sha256"]},
                {"payload": resource["after_payload"], "sha256": resource["after_sha256"]},
            )
            observations.append({
                "resource": resource["format"] + "/" + resource["uuid"],
                "classification": classification,
                "current_sha256": whitelist_api._sha256(current),
                "error": None,
            })
        except Exception as exc:
            observations.append({
                "resource": resource["format"] + "/" + resource["uuid"],
                "classification": "UNKNOWN",
                "current_sha256": None,
                "error": type(exc).__name__,
            })
    sidecar_class, sidecar_error, sidecar_current_sha256 = _classify_sidecar(
        sidecar_file, journal["sidecar_before"], journal["sidecar_after"]
    )
    observations.append({
        "resource": "singbox-sidecar",
        "classification": sidecar_class,
        "current_sha256": sidecar_current_sha256,
        "error": sidecar_error,
    })
    return journal, observations


@_serialized_lifecycle
def preview_recovery(
    *,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    state = _load_state(state_file)
    if state is None or state.get("status") not in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED"}:
        return {"mode": "READ_ONLY_CLIENT_WHITELIST_RECOVERY_PREVIEW", "status": "NOT_REQUIRED", "can_recover": False, "resources": [], "panel_changed": False}
    try:
        pending_journal = state.get("transaction_journal")
        if (
            isinstance(pending_journal, dict)
            and pending_journal.get("schema_version") == 3
            and pending_journal.get("sidecar_path") != str(_canonical_lifecycle_path(sidecar_file))
        ):
            raise ClientWhitelistLifecycleError(
                "Recovery Sidecar path does not match the canonical path recorded in the transaction journal"
            )
        panel = whitelist_api._load_panel_credentials(
            client_whitelist_state_file, api_call_fn=template_api_call_fn
        )
        journal, observations = _recovery_inventory(
            state, panel, sidecar_file, template_api_call_fn
        )
        for item in observations:
            resolution = _read_recovery_resolution(
                state_file, journal["transaction_id"], item["resource"]
            )
            if resolution is not None:
                item["operator_resolution"] = {
                    "action": resolution["action"],
                    "reason": resolution["reason"],
                    "created_at": resolution["created_at"],
                    "observed_sha256": resolution["observed_sha256"],
                }
                item["operator_resolution_status"] = (
                    "CURRENT"
                    if item["classification"] == "THIRD"
                    and item.get("current_sha256") == resolution["observed_sha256"]
                    else "STALE"
                )
    except Exception as exc:
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_RECOVERY_PREVIEW",
            "status": "RECOVERY_REQUIRED",
            "can_recover": False,
            "transaction_id": (state.get("transaction_journal") or {}).get("transaction_id"),
            "conflicts": [type(exc).__name__],
            "diagnostic": str(exc),
            "resources": [],
            "state_sha256": state["state_sha256"],
            "panel_changed": False,
        }
    safe = all(
        item["classification"] in {"BEFORE", "AFTER", "BOTH"}
        and item.get("operator_resolution_status") != "INVALID"
        for item in observations
    )
    if journal["phase"] == "COMMIT_INTENT" and (
        any(item["classification"] not in {"AFTER", "BOTH"} for item in observations)
    ):
        safe = False
    return {
        "mode": "READ_ONLY_CLIENT_WHITELIST_RECOVERY_PREVIEW",
        "status": "READY" if safe else "RECOVERY_REQUIRED",
        "can_recover": safe,
        "operation": journal["operation"],
        "transaction_id": journal["transaction_id"],
        "resources": observations,
        "state_sha256": state["state_sha256"],
        "panel_changed": False,
    }


@_serialized_lifecycle
def recover_interrupted_lifecycle(
    *,
    confirmed: bool = False,
    expected_state_sha256: str | None = None,
    expected_transaction_id: str | None = None,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("Client Whitelist recovery requires explicit confirmation")
    state = _load_state(state_file)
    if state is None or state.get("status") not in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED"}:
        raise ClientWhitelistLifecycleError("no interrupted Client Whitelist transaction requires recovery")
    if expected_state_sha256 != state.get("state_sha256"):
        raise ClientWhitelistLifecycleError("Client Whitelist lifecycle state changed after recovery preview")
    try:
        pending_journal = state.get("transaction_journal")
        if (
            isinstance(pending_journal, dict)
            and pending_journal.get("schema_version") == 3
            and pending_journal.get("sidecar_path") != str(_canonical_lifecycle_path(sidecar_file))
        ):
            raise ClientWhitelistLifecycleError(
                "Recovery Sidecar path does not match the canonical path recorded in the transaction journal"
            )
        panel = whitelist_api._load_panel_credentials(client_whitelist_state_file, api_call_fn=template_api_call_fn)
        journal, observations = _recovery_inventory(state, panel, sidecar_file, template_api_call_fn)
    except Exception as exc:
        # Preserve corrupt journal/state bytes. Only add an adjacent evidence
        # record when no valid journal structure is available to extend.
        evidence_path = Path(str(state_file) + ".recovery-evidence.json")
        evidence_doc = {
            "schema_version": 1,
            "kind": "client-whitelist-recovery-diagnostic",
            "recorded_at": _now(),
            "transaction_id": expected_transaction_id,
            "state_sha256": state.get("state_sha256"),
            "classification": "UNKNOWN",
            "error_type": type(exc).__name__,
            "panel_changed": False,
        }
        try:
            if not evidence_path.exists():
                whitelist_api._atomic_private_json(evidence_path, evidence_doc)
        except Exception as evidence_exc:
            # Do not silently downgrade an evidence-write failure. No remote
            # mutation has occurred, and the original lifecycle/journal bytes
            # remain untouched; make the persistence failure explicit.
            raise ClientWhitelistLifecycleError(
                "Client Whitelist recovery preflight failed and diagnostic evidence "
                f"could not be persisted ({type(evidence_exc).__name__}); "
                "the original lifecycle state was left unchanged"
            ) from evidence_exc
        # A failed inventory/journal validation is not authority to rewrite the
        # lifecycle record. Preserve its exact bytes and keep the diagnostic in
        # the adjacent create-only evidence file.
        return {
            "mode": "CLIENT_WHITELIST_RECOVERY",
            "status": "RECOVERY_REQUIRED",
            "transaction_id": expected_transaction_id,
            "conflicts": [{"classification": "UNKNOWN", "error": type(exc).__name__}],
            "evidence_file": str(evidence_path),
            "state_file": str(state_file),
            "panel_changed": False,
        }
    if expected_transaction_id != journal["transaction_id"]:
        raise ClientWhitelistLifecycleError("Client Whitelist transaction identity changed after recovery preview")
    conflicts = [item for item in observations if item["classification"] not in {"BEFORE", "AFTER", "BOTH"}]
    if conflicts:
        state["status"] = "RECOVERY_REQUIRED"
        state["recovery_details"] = [
            {
                "resource": item["resource"],
                "classification": item["classification"],
                "error": item.get("error"),
                "operator_resolution": item.get("operator_resolution"),
                "operator_resolution_status": item.get("operator_resolution_status"),
            }
            for item in conflicts
        ]
        journal["recovery_evidence"].append({"at": _now(), "phase": "PREFLIGHT_BLOCKED", "resources": observations})
        state["transaction_journal"] = journal
        state["updated_at"] = _now()
        _write_state(state_file, state)
        return {
            "mode": "CLIENT_WHITELIST_RECOVERY",
            "status": "RECOVERY_REQUIRED",
            "transaction_id": journal["transaction_id"],
            "conflicts": state["recovery_details"],
            "state_file": str(state_file),
            "panel_changed": False,
        }

    # COMMIT_INTENT is written only after a complete final read-back. Recovery
    # finalizes the intended terminal state only while every resource still
    # matches its exact AFTER image; an identical BEFORE/AFTER sidecar image
    # is also valid because BOTH proves that the complete after-image is present.
    # It never infers success from PATCH status.
    if journal["phase"] == "COMMIT_INTENT":
        # The original inventory/preview is not terminal authority. Re-read all
        # Panel participants and take a fresh raw-byte Sidecar snapshot before
        # archiving the terminal journal or publishing ACTIVE/OFF.
        fresh_observations = []
        for resource in journal["resources"]:
            record = {key: resource[key] for key in ("format", "template_type", "name", "uuid", "field")}
            try:
                current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
                classification = _classify_resource(current, {"payload": resource["before_payload"], "sha256": resource["before_sha256"]}, {"payload": resource["after_payload"], "sha256": resource["after_sha256"]})
                fresh_observations.append({"resource": resource["format"] + "/" + resource["uuid"], "classification": classification, "current_sha256": whitelist_api._sha256(current), "error": None})
            except Exception as exc:
                fresh_observations.append({"resource": resource["format"] + "/" + resource["uuid"], "classification": "UNKNOWN", "current_sha256": None, "error": type(exc).__name__})
        fresh_sidecar_class, fresh_sidecar_error, fresh_sidecar_sha256 = _classify_sidecar(sidecar_file, journal["sidecar_before"], journal["sidecar_after"])
        fresh_observations.append({"resource": "singbox-sidecar", "classification": fresh_sidecar_class, "current_sha256": fresh_sidecar_sha256, "error": fresh_sidecar_error})
        observations = fresh_observations
        if any(item["classification"] not in {"AFTER", "BOTH"} for item in observations):
            state["status"] = "RECOVERY_REQUIRED"
            state["recovery_details"] = [
                {"resource": item["resource"], "classification": item["classification"]}
                for item in observations
            ]
            journal["recovery_evidence"].append({
                "at": _now(), "phase": "COMMIT_INTENT_DRIFT",
                "resources": observations,
            })
            _write_state(state_file, state)
            return {
                "mode": "CLIENT_WHITELIST_RECOVERY",
                "status": "RECOVERY_REQUIRED",
                "transaction_id": journal["transaction_id"],
                "conflicts": state["recovery_details"],
                "state_file": str(state_file),
                "panel_changed": False,
            }

        if journal["operation"] == "APPLY":
            archived = _archive_transaction_journal(state_file, journal, "COMMITTED")
            active = deepcopy(state)
            active.pop("transaction_journal", None)
            active["status"] = "ACTIVE"
            active["updated_at"] = _now()
            active["last_transaction"] = {
                "transaction_id": journal["transaction_id"],
                "operation": "APPLY",
                "completed_at": _now(),
                "result": "COMMITTED",
                **archived,
            }
            active.pop("recovery_details", None)
            _write_state(state_file, active)
            return {
                "mode": "CLIENT_WHITELIST_RECOVERED", "status": "ACTIVE",
                "transaction_id": journal["transaction_id"],
                "recovery": {
                    "transaction_id": journal["transaction_id"],
                    "operation": "APPLY",
                    "result": "COMMITTED_AND_VERIFIED",
                    "resources": observations,
                    **archived,
                },
                "state_file": str(state_file), "panel_changed": False,
            }

        if journal["operation"] != "DISABLE":
            raise ClientWhitelistLifecycleError("commit intent has an unsupported transaction operation")
        previous = journal["previous_lifecycle_state"]
        if not isinstance(previous, dict):
            raise ClientWhitelistLifecycleError("Disable commit intent has no previous ACTIVE checkpoint")
        archived = _archive_transaction_journal(state_file, journal, "COMMITTED")
        receipt = {
            "transaction_id": journal["transaction_id"],
            "operation": "DISABLE",
            "completed_at": _now(),
            "result": "DISABLED_AND_VERIFIED",
            "resources": observations,
            **archived,
        }
        off = {
            "schema_version": STATE_SCHEMA, "kind": STATE_KIND, "status": "OFF",
            "created_at": previous["created_at"], "updated_at": _now(),
            "last_disabled_at": _now(), "last_formats": list(previous["formats"]),
            "last_backup": journal.get("backup"),
            "formats": [], "templates": [], "artifact_sha256": None,
            "delivery_fingerprint": None, "scope_mode": None,
            "baseline_sidecar": {}, "baseline_sidecar_existed": False,
            "managed_sidecar": {}, "managed_sidecar_existed": False,
            "last_transaction": {
                "transaction_id": journal["transaction_id"], "operation": "DISABLE",
                "completed_at": _now(), "result": "COMMITTED",
                "backup": journal.get("backup"),
                **archived,
            },
            "last_recovery": receipt,
        }
        _write_state(state_file, off)
        return {
            "mode": "CLIENT_WHITELIST_RECOVERED", "status": "OFF",
            "transaction_id": journal["transaction_id"], "recovery": receipt,
            "state_file": str(state_file), "panel_changed": False,
        }

    # Compensate only exact AFTER images. Every resource was classified before
    # the first write, so a known third value never causes partial rollback.
    for resource in reversed(journal["resources"]):
        observation = next(item for item in observations if item["resource"] == resource["format"] + "/" + resource["uuid"])
        if observation["classification"] in {"BEFORE", "BOTH"}:
            continue
        record = {key: resource[key] for key in ("format", "template_type", "name", "uuid", "field")}
        journal["phase"] = "COMPENSATING"
        journal["recovery_evidence"].append({
            "at": _now(), "phase": "TEMPLATE_COMPENSATION_INTENT",
            "resource": resource["format"] + "/" + resource["uuid"],
            "expected_after_sha256": resource["after_sha256"],
            "target_before_sha256": resource["before_sha256"],
        })
        state["transaction_journal"] = journal
        state["updated_at"] = _now()
        _write_state(state_file, state)
        current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
        if _classify_resource(current, {"payload":resource["before_payload"],"sha256":resource["before_sha256"]}, {"payload":resource["after_payload"],"sha256":resource["after_sha256"]}) != "AFTER":
            raise ClientWhitelistLifecycleError("Panel template changed after recovery preview; refusing compensation")
        whitelist_api._api_call(
            panel, "PATCH", whitelist_api.TEMPLATE_LIST_PATH,
            {"uuid": resource["uuid"], **resource["before_payload"]},
            api_call_fn=template_api_call_fn,
        )
        verified = _read_payload(panel, record, api_call_fn=template_api_call_fn)
        if verified != resource["before_payload"]:
            raise ClientWhitelistLifecycleError("Panel recovery compensation read-back mismatch")
        journal["phase"] = "COMPENSATING"
        journal["recovery_evidence"].append({
            "at": _now(), "phase": "TEMPLATE_RESTORED",
            "resource": resource["format"] + "/" + resource["uuid"],
            "sha256": resource["before_sha256"],
        })
        state["transaction_journal"] = journal
        state["updated_at"] = _now()
        _write_state(state_file, state)

    sidecar_class, sidecar_error, _sidecar_current_sha256 = _classify_sidecar(
        sidecar_file, journal["sidecar_before"], journal["sidecar_after"]
    )
    sidecar_path = Path(sidecar_file)
    sidecar_before_raw = _sidecar_raw_bytes(journal["sidecar_before"])
    sidecar_after_raw = _sidecar_raw_bytes(journal["sidecar_after"])
    if sidecar_class == "AFTER":
        current_exists, current_raw = whitelist_api._read_sidecar_raw(sidecar_path)
        if (
            current_exists != journal["sidecar_after"]["existed"]
            or current_raw != sidecar_after_raw
            or whitelist_api.load_singbox_sidecar(sidecar_path) != journal["sidecar_after"]["payload"]
        ):
            raise ClientWhitelistLifecycleError(
                "sidecar raw bytes changed after recovery preview; refusing compensation"
            )
        journal["phase"] = "COMPENSATING"
        journal["recovery_evidence"].append({
            "at": _now(),
            "phase": "SIDECAR_COMPENSATION_INTENT",
            "resource": "singbox-sidecar",
            "before_raw_sha256": journal["sidecar_after"]["raw_sha256"],
            "after_raw_sha256": journal["sidecar_before"]["raw_sha256"],
        })
        state["transaction_journal"] = journal
        state["updated_at"] = _now()
        # The intent is durable before the atomic filesystem exchange. If the
        # process is SIGKILLed after rename but before fsync/read-back, a fresh
        # process reclassifies exact raw bytes and resumes idempotently.
        _write_state(state_file, state)
        whitelist_api._restore_sidecar_bytes(
            sidecar_path,
            sidecar_before_raw,
            existed_before=journal["sidecar_before"]["existed"],
            expected_current_exists=current_exists,
            expected_current_sha256=journal["sidecar_after"]["raw_sha256"],
        )
    elif sidecar_class not in {"BEFORE", "BOTH"}:
        raise ClientWhitelistLifecycleError("sidecar cannot be classified during recovery; refusing compensation")
    restored_exists, restored_raw = whitelist_api._read_sidecar_raw(sidecar_path)
    if (
        restored_exists != journal["sidecar_before"]["existed"]
        or restored_raw != sidecar_before_raw
        or whitelist_api.load_singbox_sidecar(sidecar_path) != journal["sidecar_before"]["payload"]
    ):
        raise ClientWhitelistLifecycleError("sidecar raw-byte recovery read-back mismatch")
    sidecar_events = [
        item for item in journal["recovery_evidence"]
        if isinstance(item, dict) and item.get("resource") == "singbox-sidecar"
        and item.get("phase") in {
            "SIDECAR_COMPENSATION_INTENT",
            "SIDECAR_COMPENSATION_VERIFIED",
            "SIDECAR_BEFORE_VERIFIED",
        }
    ]
    last_sidecar_event = sidecar_events[-1] if sidecar_events else None
    verification_phase = (
        "SIDECAR_COMPENSATION_VERIFIED"
        if sidecar_class == "AFTER"
        or (
            last_sidecar_event is not None
            and last_sidecar_event.get("phase") == "SIDECAR_COMPENSATION_INTENT"
        )
        else "SIDECAR_BEFORE_VERIFIED"
    )
    journal["recovery_evidence"].append({
        "at": _now(),
        "phase": verification_phase,
        "resource": "singbox-sidecar",
        "after_raw_sha256": journal["sidecar_before"]["raw_sha256"],
    })
    state["transaction_journal"] = journal
    state["updated_at"] = _now()
    _write_state(state_file, state)

    # Final complete read-back gates the prior lifecycle checkpoint.
    final_observations = []
    for resource in journal["resources"]:
        record = {key: resource[key] for key in ("format", "template_type", "name", "uuid", "field")}
        current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
        final_observations.append(current == resource["before_payload"])
    if not all(final_observations):
        raise ClientWhitelistLifecycleError("not all Panel templates returned to their before-images")
    previous = journal.get("previous_lifecycle_state")
    receipt = {
        "transaction_id": journal["transaction_id"],
        "operation": journal["operation"],
        "completed_at": _now(),
        "result": "COMPENSATED_TO_BEFORE",
        "resources": observations,
    }
    archived = _archive_transaction_journal(state_file, journal, "ROLLED_BACK")
    receipt.update(archived)
    if previous is None:
        restored = {
            "schema_version": STATE_SCHEMA, "kind": STATE_KIND, "status": "OFF",
            "created_at": journal["started_at"], "updated_at": _now(),
            "formats": [], "templates": [], "baseline_sidecar": {},
            "baseline_sidecar_existed": False, "managed_sidecar": {},
            "managed_sidecar_existed": False, "last_recovery": receipt,
            "last_transaction": {
                "transaction_id": journal["transaction_id"],
                "operation": journal["operation"],
                "result": "ROLLED_BACK",
                **archived,
            },
        }
    else:
        restored = deepcopy(previous)
        restored.pop("state_sha256", None)
        restored["last_recovery"] = receipt
        restored["last_transaction"] = {
            "transaction_id": journal["transaction_id"],
            "operation": journal["operation"],
            "result": "ROLLED_BACK",
            **archived,
        }
        restored["updated_at"] = _now()
    _write_state(state_file, restored)
    return {
        "mode": "CLIENT_WHITELIST_RECOVERED",
        "status": restored["status"],
        "transaction_id": journal["transaction_id"],
        "recovery": receipt,
        "state_file": str(state_file),
        "panel_changed": any(item["classification"] == "AFTER" for item in observations),
    }


@_serialized_lifecycle
def resolve_recovery_drift(
    *,
    confirmed: bool = False,
    expected_state_sha256: str | None = None,
    expected_transaction_id: str | None = None,
    resource_id: str,
    expected_current_sha256: str,
    action: str = "PRESERVE_THIRD",
    reason: str,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Record an explicit, immutable operator decision to preserve one THIRD image."""
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("operator recovery resolution requires explicit confirmation")
    if action != "PRESERVE_THIRD":
        raise ClientWhitelistLifecycleError(
            "unsupported operator recovery action; only PRESERVE_THIRD is currently permitted"
        )
    if not isinstance(resource_id, str) or not resource_id or len(resource_id) > 512:
        raise ClientWhitelistLifecycleError("operator recovery resource identity is invalid")
    if not isinstance(expected_current_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_current_sha256):
        raise ClientWhitelistLifecycleError("operator recovery requires the exact observed SHA-256")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 512:
        raise ClientWhitelistLifecycleError("operator recovery reason must contain 1-512 characters")

    state = _load_state(state_file)
    if state is None or state.get("status") not in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED"}:
        raise ClientWhitelistLifecycleError("no interrupted Client Whitelist transaction requires resolution")
    if expected_state_sha256 != state.get("state_sha256"):
        raise ClientWhitelistLifecycleError("Client Whitelist lifecycle state changed after recovery preview")
    pending_journal = state.get("transaction_journal")
    if (
        not isinstance(pending_journal, dict)
        or pending_journal.get("schema_version") not in {2, 3}
        or pending_journal.get("transaction_id") != expected_transaction_id
    ):
        raise ClientWhitelistLifecycleError("operator recovery transaction identity does not match the journal")
    if pending_journal.get("schema_version") == 3 and pending_journal.get("sidecar_path") != str(_canonical_lifecycle_path(sidecar_file)):
        raise ClientWhitelistLifecycleError("operator recovery Sidecar path differs from the transaction journal")

    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file, api_call_fn=template_api_call_fn
    )
    journal, observations = _recovery_inventory(state, panel, sidecar_file, template_api_call_fn)
    if journal["transaction_id"] != expected_transaction_id:
        raise ClientWhitelistLifecycleError("operator recovery transaction changed during inventory")
    observation = next((item for item in observations if item["resource"] == resource_id), None)
    if observation is None:
        raise ClientWhitelistLifecycleError("operator recovery resource identity is not in this transaction")
    if observation["classification"] != "THIRD":
        raise ClientWhitelistLifecycleError(
            f"operator preservation is valid only for a THIRD image, not {observation['classification']}"
        )
    if observation.get("current_sha256") != expected_current_sha256:
        raise ClientWhitelistLifecycleError("operator recovery digest differs from the current preview")

    def observe_again() -> tuple[str, str | None]:
        if resource_id == "singbox-sidecar":
            classification, error, digest = _classify_sidecar(
                sidecar_file, journal["sidecar_before"], journal["sidecar_after"]
            )
            if classification == "UNKNOWN":
                raise ClientWhitelistLifecycleError(
                    error or "Sidecar recovery inventory is unavailable"
                )
            return classification, digest
        if "/" not in resource_id:
            raise ClientWhitelistLifecycleError("Panel resource identity must be FORMAT/UUID")
        format_name, template_uuid = resource_id.split("/", 1)
        resource = next(
            (item for item in journal["resources"] if item["format"] == format_name and item["uuid"] == template_uuid),
            None,
        )
        if resource is None:
            raise ClientWhitelistLifecycleError("Panel resource identity is not in the transaction journal")
        record = {key: resource[key] for key in ("format", "template_type", "name", "uuid", "field")}
        current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
        classification = _classify_resource(
            current,
            {"payload": resource["before_payload"], "sha256": resource["before_sha256"]},
            {"payload": resource["after_payload"], "sha256": resource["after_sha256"]},
        )
        return classification, whitelist_api._sha256(current)

    classification, current_digest = observe_again()
    if classification != "THIRD" or current_digest != expected_current_sha256:
        raise ClientWhitelistLifecycleError("operator recovery resource changed after preview; obtain a fresh preview and digest")

    state_path = _canonical_lifecycle_path(state_file)
    resolution_path = _recovery_resolution_path(state_path, journal["transaction_id"], resource_id)
    _ensure_private_state_parent(resolution_path.parent)
    resolution = {
        "schema_version": 1,
        "kind": "client-whitelist-recovery-operator-resolution",
        "transaction_id": journal["transaction_id"],
        "state_file": str(state_path),
        "state_sha256": state["state_sha256"],
        "resource_id": resource_id,
        "classification": "THIRD",
        "digest_kind": "RAW_BYTES" if resource_id == "singbox-sidecar" else "CANONICAL_PAYLOAD",
        "observed_sha256": expected_current_sha256,
        "action": action,
        "reason": reason.strip(),
        "created_at": _now(),
    }
    try:
        whitelist_api._create_private_json_exclusive(resolution_path, resolution)
    except FileExistsError:
        existing = _read_recovery_resolution(state_path, journal["transaction_id"], resource_id)
        stable_fields = (
            "kind", "transaction_id", "state_file", "resource_id",
            "classification", "digest_kind", "observed_sha256", "action", "reason",
        )
        if any(existing.get(key) != resolution.get(key) for key in stable_fields):
            raise ClientWhitelistLifecycleError("a conflicting immutable operator resolution already exists for this resource")

    final_classification, final_digest = observe_again()
    resolution_status = (
        "PRESERVED"
        if final_classification == "THIRD" and final_digest == expected_current_sha256
        else "STALE_AFTER_RECORD"
    )
    resolution_evidence = {
        "resource": resource_id,
        "classification": "THIRD",
        "current_sha256": expected_current_sha256,
        "operator_resolution": "PRESERVE_THIRD",
        "reason": reason.strip(),
        "resolution_file": str(resolution_path),
        "resolution_status": resolution_status,
    }
    details = state.setdefault("recovery_details", [])
    state_changed = False
    if state.get("status") != "RECOVERY_REQUIRED":
        state["status"] = "RECOVERY_REQUIRED"
        state_changed = True
    if resolution_evidence not in details:
        details.append(resolution_evidence)
        state_changed = True
    if state_changed:
        state["updated_at"] = _now()
        _write_state(state_file, state)
    return {
        "mode": "CLIENT_WHITELIST_OPERATOR_RECOVERY_RESOLUTION",
        "status": resolution_status,
        "lifecycle_status": "RECOVERY_REQUIRED",
        "can_recover": False,
        "transaction_id": journal["transaction_id"],
        "resource_id": resource_id,
        "classification": final_classification,
        "observed_sha256": final_digest,
        "action": action,
        "reason": reason.strip(),
        "resolution_file": str(resolution_path),
        "panel_changed": False,
    }


__all__ = [
    "ClientWhitelistLifecycleError",
    "DEFAULT_STATE_FILE",
    "status",
    "preview_managed_state_reconcile",
    "reconcile_managed_state",
    "enable_or_update",
    "enable_all_formats",
    "preview_disable",
    "disable",
    "preview_recovery",
    "recover_interrupted_lifecycle",
    "resolve_recovery_drift",
]


def _panel_and_plan(
    expanded_list_path: str | Path,
    formats: list[str],
    *,
    client_whitelist_state_file: str | Path,
    host_inspector_state_file: str | Path,
    selectors_file: str | Path,
    sidecar_file: str | Path,
    template_api_call_fn: Callable | None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    enforce_current_sources: bool = True,
    overrides_path: str | Path = whitelist_api.DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = whitelist_api.DEFAULT_PROVIDER_FILE,
) -> tuple[dict[str, Any], whitelist_api.WhitelistPlan]:
    data = whitelist_api.load_generated_expansion(
        expanded_list_path,
        overrides_path=overrides_path,
        provider_config_path=provider_config_path,
        expected_artifact_sha256=expected_candidate_artifact_sha256,
        expected_sidecar_sha256=expected_candidate_sidecar_sha256,
        enforce_current_sources=enforce_current_sources,
    )
    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    selectors = whitelist_api.load_template_selectors(selectors_file)
    discovered = whitelist_api.discover_templates(
        panel,
        selectors=selectors,
        formats=formats,
        api_call_fn=template_api_call_fn,
    )
    plan = whitelist_api.build_plan(
        panel,
        data,
        discovered,
        formats=formats,
        sidecar_file=sidecar_file,
        host_state_file=host_inspector_state_file,
        xray_proxy_tag=whitelist_api.load_xray_proxy_tag(selectors_file),
        api_call_fn=template_api_call_fn,
    )
    return panel, plan


def _target(record: dict[str, Any]) -> whitelist_api.DiscoveredTemplate:
    return whitelist_api.DiscoveredTemplate(
        format=record["format"],
        uuid=record["uuid"],
        name=record["name"],
        template_type=record["template_type"],
    )


def _read_payload(
    panel: dict[str, Any],
    record: dict[str, Any],
    *,
    api_call_fn: Callable | None,
) -> dict[str, Any]:
    template = whitelist_api._get_template(
        panel, _target(record), api_call_fn=api_call_fn
    )
    field = record["field"]
    if field not in template:
        raise ClientWhitelistLifecycleError(
            f"{record['format']} template {record['uuid']} no longer contains {field}"
        )
    return {field: deepcopy(template[field])}


def _verify_records(
    panel: dict[str, Any],
    records: list[dict[str, Any]],
    *,
    sidecar_file: str | Path,
    managed_sidecar: dict[str, Any],
    managed_sidecar_existed: bool,
    api_call_fn: Callable | None,
) -> list[str]:
    conflicts: list[str] = []
    for record in records:
        try:
            current = _read_payload(panel, record, api_call_fn=api_call_fn)
            if current != record.get("managed_payload"):
                conflicts.append(
                    f"{record.get('format')}/{record.get('name')}: template content changed outside Client Whitelist"
                )
        except Exception as exc:
            conflicts.append(f"{record.get('format')}/{record.get('name')}: {exc}")
    sidecar_path = Path(sidecar_file)
    try:
        current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
        current_exists = sidecar_path.exists()
        if current_sidecar != managed_sidecar or current_exists != managed_sidecar_existed:
            conflicts.append("Sing-box ownership sidecar changed outside Client Whitelist")
    except Exception as exc:
        conflicts.append(f"Sing-box ownership sidecar cannot be verified: {exc}")
    return conflicts


def _new_record(
    operation: whitelist_api.TemplateOperation,
    original_payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "format": operation.target.format,
        "template_type": operation.target.template_type,
        "name": operation.target.name,
        "uuid": operation.target.uuid,
        "field": operation.field,
        "original_payload": deepcopy(original_payload),
        "original_sha256": whitelist_api._sha256(original_payload),
        "managed_payload": deepcopy(operation.after_payload),
        "managed_sha256": whitelist_api._sha256(operation.after_payload),
    }



def _without_sidecar_templates(
    sidecar: dict[str, Any],
    excluded_uuids: set[str],
) -> dict[str, Any]:
    if not isinstance(sidecar, dict) or not isinstance(sidecar.get("templates"), dict):
        raise ClientWhitelistLifecycleError("Sing-box sidecar has an invalid structure")
    result = deepcopy(sidecar)
    for template_uuid in excluded_uuids:
        result["templates"].pop(template_uuid, None)
    return result


def _unmanaged_template_view(
    record: dict[str, Any],
    payload: dict[str, Any],
    sidecar: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Remove only provably Whitelist-owned rules, retaining all other settings."""
    fmt = record.get("format")
    field = record.get("field")
    template = payload.get(field)
    if not isinstance(template, dict) and fmt in {"xray", "singbox"}:
        raise ClientWhitelistLifecycleError(f"{fmt} template payload is not an object")
    if fmt == "xray":
        result = deepcopy(template)
        routing = result.get("routing")
        if not isinstance(routing, dict) or not isinstance(routing.get("rules"), list):
            raise ClientWhitelistLifecycleError("Xray routing.rules is missing or invalid")
        rules = routing["rules"]
        owned = [
            rule for rule in rules
            if isinstance(rule, dict)
            and isinstance(rule.get("ruleTag"), str)
            and rule["ruleTag"].startswith("server-deployment:client-whitelist:v1:")
        ]
        if not owned:
            raise ClientWhitelistLifecycleError("Xray has no identifiable Client Whitelist rules")
        routing["rules"] = [
            rule for rule in rules
            if not (
                isinstance(rule, dict)
                and isinstance(rule.get("ruleTag"), str)
                and rule["ruleTag"].startswith("server-deployment:client-whitelist:v1:")
            )
        ]
        return result, {"managed_rules": len(owned)}

    if fmt == "singbox":
        result = deepcopy(template)
        route = result.get("route")
        if not isinstance(route, dict) or not isinstance(route.get("rules"), list):
            raise ClientWhitelistLifecycleError("sing-box route.rules is missing or invalid")
        templates = sidecar.get("templates")
        owned = templates.get(record.get("uuid")) if isinstance(templates, dict) else None
        if not isinstance(owned, list) or not owned:
            raise ClientWhitelistLifecycleError(
                "Sing-box sidecar has no owned rules for the managed template"
            )
        if any(not isinstance(rule, dict) for rule in owned):
            raise ClientWhitelistLifecycleError("Sing-box sidecar contains an invalid owned rule")
        ownership = Counter(whitelist_api._canonical_json(rule) for rule in owned)
        kept: list[dict[str, Any]] = []
        for index, rule in enumerate(route["rules"]):
            if not isinstance(rule, dict):
                raise ClientWhitelistLifecycleError(
                    f"sing-box route.rules[{index}] is not an object"
                )
            if rule.get("rw-whitelist") is True:
                continue
            signature = whitelist_api._canonical_json(rule)
            if ownership[signature] > 0:
                ownership[signature] -= 1
            else:
                kept.append(deepcopy(rule))
        missing = sum(ownership.values())
        if missing:
            raise ClientWhitelistLifecycleError(
                f"Sing-box sidecar references {missing} rules missing from its template"
            )
        route["rules"] = kept
        return result, {"managed_rules": len(owned)}

    if fmt not in {"mihomo", "stash", "clash"}:
        raise ClientWhitelistLifecycleError(f"unsupported managed template format: {fmt!r}")
    if not isinstance(template, str) or not template:
        raise ClientWhitelistLifecycleError(f"{fmt} encoded YAML payload is empty")
    try:
        raw = base64.b64decode(template, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ClientWhitelistLifecycleError(
            f"{fmt} encoded YAML payload is not valid base64 UTF-8"
        ) from exc

    lines = raw.splitlines()
    rules_indices = [
        index for index, line in enumerate(lines)
        if re.match(r"^rules\s*:\s*(?:#.*)?$", line)
    ]
    if len(rules_indices) != 1:
        raise ClientWhitelistLifecycleError(
            f"{fmt} template must contain exactly one top-level block-style rules key"
        )
    rules_start = rules_indices[0]
    rules_end = len(lines)
    for index in range(rules_start + 1, len(lines)):
        line = lines[index]
        if (
            line
            and not line[0].isspace()
            and not line.lstrip().startswith("#")
            and re.match(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:", line)
        ):
            rules_end = index
            break

    for start_marker, end_marker in whitelist_renderers._YAML_MARKERS.items():
        starts = [i for i, line in enumerate(lines) if line.strip() == start_marker]
        ends = [i for i, line in enumerate(lines) if line.strip() == end_marker]
        if len(starts) != len(ends) or len(starts) > 1:
            raise ClientWhitelistLifecycleError(
                f"{fmt} template contains unbalanced or duplicate reserved renderer markers"
            )
        if starts and not (rules_start < starts[0] < ends[0] < rules_end):
            raise ClientWhitelistLifecycleError(
                f"{fmt} reserved renderer marker block is outside the top-level rules array"
            )
    whitelist_starts = [
        i for i, line in enumerate(lines)
        if line.strip() == "# rw-whitelist-start"
    ]
    whitelist_ends = [
        i for i, line in enumerate(lines)
        if line.strip() == "# rw-whitelist-end"
    ]
    if len(whitelist_starts) != 1 or len(whitelist_ends) != 1:
        raise ClientWhitelistLifecycleError(
            f"{fmt} template must contain exactly one Client Whitelist marker block"
        )

    # Match the renderer's ownership contract: remove the Client Whitelist
    # block and the reserved legacy rw-ru-direct cleanup block, but retain all
    # ordinary user rules outside those explicit marker ranges.
    unowned_rules = whitelist_renderers._strip_managed_yaml_blocks(
        lines[rules_start + 1:rules_end]
    )
    unowned_lines = lines[:rules_start] + ["rules:"] + unowned_rules + lines[rules_end:]
    unowned_yaml = "\n".join(unowned_lines) + "\n"
    try:
        document = whitelist_renderers._load_yaml_mapping(unowned_yaml, fmt)
    except Exception as exc:
        raise ClientWhitelistLifecycleError(
            f"{fmt} template is invalid after removing the Client Whitelist block: {exc}"
        ) from exc
    return document, {"managed_rules": whitelist_ends[0] - whitelist_starts[0] - 1}


def _reconcile_snapshot(
    *,
    client_whitelist_state_file: str | Path,
    sidecar_file: str | Path,
    state_file: str | Path,
    template_api_call_fn: Callable | None,
) -> dict[str, Any]:
    state = _load_state(state_file)
    if state is None or state.get("status") != "ACTIVE":
        raise ClientWhitelistLifecycleError(
            "managed-state reconciliation requires an ACTIVE Client Whitelist lifecycle"
        )

    records = state.get("templates")
    formats = state.get("formats")
    if (
        not isinstance(records, list)
        or not records
        or not isinstance(formats, list)
        or len(formats) != len(records)
        or len(set(formats)) != len(formats)
        or set(formats) != {item.get("format") for item in records if isinstance(item, dict)}
    ):
        raise ClientWhitelistLifecycleError(
            "Lifecycle template records do not match its managed format scope"
        )
    if any(
        not isinstance(record, dict)
        or record.get("format") not in whitelist_api.FORMATS
        or record.get("template_type") != whitelist_api.TEMPLATE_TYPES[record["format"]]
        or record.get("field") != whitelist_api.TEMPLATE_FIELDS[record["format"]]
        or not isinstance(record.get("uuid"), str)
        for record in records
    ):
        raise ClientWhitelistLifecycleError("Lifecycle contains an invalid managed template record")
    if len({record["uuid"] for record in records}) != len(records):
        raise ClientWhitelistLifecycleError("Lifecycle contains duplicate template UUIDs")

    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file, api_call_fn=template_api_call_fn
    )
    old_sidecar = state.get("managed_sidecar")
    if not isinstance(old_sidecar, dict):
        raise ClientWhitelistLifecycleError("Lifecycle Sing-box managed sidecar is invalid")
    current_sidecar_path = Path(sidecar_file)
    current_sidecar = whitelist_api.load_singbox_sidecar(current_sidecar_path)
    current_sidecar_existed = current_sidecar_path.exists()
    singbox_records = [item for item in records if item["format"] == "singbox"]
    singbox_uuids = {item["uuid"] for item in singbox_records}

    conflicts: list[str] = []
    sidecar_other_match = False
    try:
        old_other_sidecar = _without_sidecar_templates(old_sidecar, singbox_uuids)
        current_other_sidecar = _without_sidecar_templates(current_sidecar, singbox_uuids)
        sidecar_other_match = old_other_sidecar == current_other_sidecar
        if not sidecar_other_match:
            conflicts.append("Sing-box sidecar entries outside the managed template changed")
    except Exception as exc:
        conflicts.append(f"Sing-box sidecar cannot be safely reconciled: {exc}")
    if not singbox_records and (
        current_sidecar != old_sidecar
        or current_sidecar_existed != state.get("managed_sidecar_existed")
    ):
        conflicts.append("Sing-box sidecar changed although Sing-box is not in the managed format scope")

    current_payloads: dict[str, dict[str, Any]] = {}
    template_report: list[dict[str, Any]] = []
    for record in records:
        try:
            current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            current_payloads[record["uuid"]] = current
            managed = record.get("managed_payload")
            if not isinstance(managed, dict):
                raise ClientWhitelistLifecycleError("Lifecycle managed payload is invalid")

            old_view, old_stats = _unmanaged_template_view(record, managed, old_sidecar)
            current_view, current_stats = _unmanaged_template_view(
                record, current, current_sidecar
            )
            unmanaged_match = current_view == old_view
            if not unmanaged_match:
                conflicts.append(
                    f"{record['format']}/{record['name']}: non-Whitelist template settings changed"
                )
            template_report.append({
                "format": record["format"],
                "name": record["name"],
                "uuid": record["uuid"],
                "unmanaged_match": unmanaged_match,
                "current_payload_sha256": whitelist_api._sha256(current),
                "previous_managed_payload_sha256": whitelist_api._sha256(managed),
                "current_owned_rule_count": current_stats["managed_rules"],
                "previous_owned_rule_count": old_stats["managed_rules"],
            })
        except Exception as exc:
            conflicts.append(f"{record.get('format')}/{record.get('name')}: {exc}")

    state_sidecar_existed = state.get("managed_sidecar_existed")
    sidecar_changed = (
        current_sidecar != old_sidecar
        or current_sidecar_existed != state_sidecar_existed
    )
    templates_changed = any(
        item.get("current_payload_sha256") != item.get("previous_managed_payload_sha256")
        for item in template_report
    )
    changed = templates_changed or sidecar_changed

    reconcile_fingerprint = whitelist_api._sha256({
        "state_sha256": state["state_sha256"],
        "templates": [
            {
                "uuid": item["uuid"],
                "current_payload_sha256": item["current_payload_sha256"],
            }
            for item in template_report
        ],
        "sidecar_sha256": whitelist_api._sha256(current_sidecar),
        "sidecar_existed": current_sidecar_existed,
    })
    return {
        "state": state,
        "panel": panel,
        "current_payloads": current_payloads,
        "current_sidecar": current_sidecar,
        "current_sidecar_existed": current_sidecar_existed,
        "report": {
            "mode": "READ_ONLY_CLIENT_WHITELIST_RECONCILE_PREVIEW",
            "status": "CONFLICT" if conflicts else "READY" if changed else "NO_CHANGE",
            "can_reconcile": not conflicts and changed,
            "state_sha256": state["state_sha256"],
            "reconcile_sha256": reconcile_fingerprint,
            "templates": template_report,
            "sidecar": {
                "changed": sidecar_changed,
                "current_sha256": whitelist_api._sha256(current_sidecar),
                "previous_managed_sha256": whitelist_api._sha256(old_sidecar),
                "current_file_exists": current_sidecar_existed,
                "previous_managed_file_exists": state_sidecar_existed,
                "other_entries_match": sidecar_other_match,
            },
            "conflicts": conflicts,
            "panel_changed": False,
            "firewall_changed": False,
        },
    }


def preview_managed_state_reconcile(
    *,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Read-only proof that current drift is confined to Client Whitelist-owned rules."""
    return _reconcile_snapshot(
        client_whitelist_state_file=client_whitelist_state_file,
        sidecar_file=sidecar_file,
        state_file=state_file,
        template_api_call_fn=template_api_call_fn,
    )["report"]


@_serialized_lifecycle
def reconcile_managed_state(
    *,
    confirmed: bool = False,
    expected_state_sha256: str | None = None,
    expected_reconcile_sha256: str | None = None,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Adopt only verified current Whitelist-owned changes as the new managed checkpoint.

    The first pre-enable payloads and baseline sidecar are immutable so Disable
    can still restore the original client templates.
    """
    if confirmed is not True:
        raise ClientWhitelistLifecycleError(
            "managed-state reconciliation requires explicit operator confirmation"
        )
    snapshot = _reconcile_snapshot(
        client_whitelist_state_file=client_whitelist_state_file,
        sidecar_file=sidecar_file,
        state_file=state_file,
        template_api_call_fn=template_api_call_fn,
    )
    report = snapshot["report"]
    if report["status"] == "CONFLICT":
        raise ClientWhitelistLifecycleError(
            "managed-state reconciliation is blocked: " + "; ".join(report["conflicts"])
        )
    if report["status"] == "NO_CHANGE":
        return {
            "mode": "NO_CHANGE",
            "status": "ACTIVE",
            "panel_changed": False,
            "firewall_changed": False,
        }
    if expected_state_sha256 != report["state_sha256"]:
        raise ClientWhitelistLifecycleError(
            "Client Whitelist lifecycle state changed after reconciliation preview; preview again"
        )
    if expected_reconcile_sha256 != report["reconcile_sha256"]:
        raise ClientWhitelistLifecycleError(
            "current templates or Sing-box sidecar changed after reconciliation preview"
        )

    state = snapshot["state"]
    current_payloads = snapshot["current_payloads"]
    current_sidecar = snapshot["current_sidecar"]
    current_sidecar_existed = snapshot["current_sidecar_existed"]

    # Re-read all managed resources immediately before committing the new local checkpoint.
    latest_state = _load_state(state_file)
    if latest_state is None or latest_state.get("state_sha256") != report["state_sha256"]:
        raise ClientWhitelistLifecycleError(
            "Client Whitelist lifecycle state changed while reconciliation was prepared"
        )
    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file, api_call_fn=template_api_call_fn
    )
    for record in state["templates"]:
        latest_payload = _read_payload(
            panel, record, api_call_fn=template_api_call_fn
        )
        if latest_payload != current_payloads[record["uuid"]]:
            raise ClientWhitelistLifecycleError(
                f"{record['format']} template changed during reconciliation; no state was adopted"
            )
    latest_sidecar = whitelist_api.load_singbox_sidecar(Path(sidecar_file))
    latest_sidecar_existed = Path(sidecar_file).exists()
    if (
        latest_sidecar != current_sidecar
        or latest_sidecar_existed != current_sidecar_existed
    ):
        raise ClientWhitelistLifecycleError(
            "Sing-box sidecar changed during reconciliation; no state was adopted"
        )

    backup = whitelist_api._write_unique_backup(
        backup_dir,
        {
            "schema_version": 1,
            "kind": "server-deployment-client-whitelist-reconcile-backup",
            "created_at": _now(),
            "previous_lifecycle_state": state,
            "adopted_template_payloads": [
                {
                    "format": record["format"],
                    "name": record["name"],
                    "uuid": record["uuid"],
                    "field": record["field"],
                    "payload": current_payloads[record["uuid"]],
                }
                for record in state["templates"]
            ],
            "adopted_sidecar": current_sidecar,
            "adopted_sidecar_existed": current_sidecar_existed,
            "reconcile_sha256": report["reconcile_sha256"],
        },
    )

    reconciled = deepcopy(state)
    for record in reconciled["templates"]:
        payload = current_payloads[record["uuid"]]
        record["managed_payload"] = deepcopy(payload)
        record["managed_sha256"] = whitelist_api._sha256(payload)
    reconciled["managed_sidecar"] = deepcopy(current_sidecar)
    reconciled["managed_sidecar_existed"] = current_sidecar_existed
    reconciled["updated_at"] = _now()
    reconciled["last_reconciliation"] = {
        "at": reconciled["updated_at"],
        "previous_state_sha256": state["state_sha256"],
        "reconcile_sha256": report["reconcile_sha256"],
        "backup": str(backup),
        "formats": list(reconciled["formats"]),
        "panel_changed": False,
    }
    _write_state(state_file, reconciled)
    written = _load_state(state_file)
    if written is None or written.get("last_reconciliation", {}).get("reconcile_sha256") != report["reconcile_sha256"]:
        raise ClientWhitelistLifecycleError(
            f"reconciled Lifecycle state could not be verified; backup: {backup}"
        )
    return {
        "mode": "CLIENT_WHITELIST_LIFECYCLE_RECONCILED",
        "status": "ACTIVE",
        "formats": list(reconciled["formats"]),
        "backup": str(backup),
        "previous_state_sha256": state["state_sha256"],
        "state_sha256": written["state_sha256"],
        "panel_changed": False,
        "firewall_changed": False,
    }


@_serialized_lifecycle
def enable_or_update(
    expanded_list_path: str | Path,
    *,
    confirmed: bool = False,
    expected_delivery_fingerprint: str | None = None,
    expected_plan_fingerprint: str | None = None,
    formats_override: list[str] | None = None,
    scope_mode_override: str = "EXPLICIT_ALL_FIVE_FORMATS",
    subscription_settings_state_file: str | Path = subscription_settings.DEFAULT_STATE_FILE,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    host_inspector_state_file: str | Path = whitelist_api.DEFAULT_HOST_INSPECTOR_STATE_FILE,
    selectors_file: str | Path = whitelist_api.DEFAULT_SELECTORS_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    state_file: str | Path = DEFAULT_STATE_FILE,
    subscription_api_call_fn: Callable | None = None,
    template_api_call_fn: Callable | None = None,
    expected_candidate_artifact_sha256: str | None = None,
    expected_candidate_sidecar_sha256: str | None = None,
    overrides_path: str | Path = whitelist_api.DEFAULT_OVERRIDE_FILE,
    provider_config_path: str | Path = whitelist_api.DEFAULT_PROVIDER_FILE,
    expected_managed_sidecar_sha256: str | None = None,
    expected_managed_sidecar_absent: bool = False,
    expected_lifecycle_state_sha256: str | None = None,
    expected_lifecycle_state_absent: bool = False,
    before_apply_check: Callable[[], None] | None = None,
    enforce_current_sources: bool = True,
) -> dict[str, Any]:
    """Enable or update Client Whitelist while retaining the first pre-enable state."""
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("enabling Client Whitelist requires explicit confirmation")
    if type(expected_lifecycle_state_absent) is not bool:
        raise ClientWhitelistLifecycleError("expected_lifecycle_state_absent must be a boolean")
    if expected_lifecycle_state_absent or expected_lifecycle_state_sha256 is not None:
        current_lifecycle, _raw_lifecycle = observe_file(
            "client_whitelist_lifecycle_state",
            state_file,
            max_bytes=1024 * 1024,
        )
        state_matches = (
            current_lifecycle.state == "absent"
            if expected_lifecycle_state_absent
            else (
                current_lifecycle.state == "present"
                and current_lifecycle.sha256 == expected_lifecycle_state_sha256
            )
        )
        if not state_matches:
            raise ClientWhitelistLifecycleError(
                "Client Whitelist lifecycle state changed after the confirmed plan; "
                "no Panel template mutation was attempted"
            )
    if type(expected_managed_sidecar_absent) is not bool:
        raise ClientWhitelistLifecycleError("expected_managed_sidecar_absent must be a boolean")
    if expected_managed_sidecar_absent or expected_managed_sidecar_sha256 is not None:
        current_managed_sidecar, _raw_managed_sidecar = observe_file(
            "client_whitelist_managed_sidecar",
            sidecar_file,
            max_bytes=4 * 1024 * 1024,
        )
        sidecar_matches = (
            current_managed_sidecar.state == "absent"
            if expected_managed_sidecar_absent
            else (
                current_managed_sidecar.state == "present"
                and current_managed_sidecar.sha256 == expected_managed_sidecar_sha256
            )
        )
        if not sidecar_matches:
            raise ClientWhitelistLifecycleError(
                "Client Whitelist managed sidecar changed after the confirmed plan; "
                "no Panel template mutation was attempted"
            )

    client_protection = None
    if formats_override is not None:
        formats = list(formats_override)
        if (
            not formats
            or any(item not in whitelist_api.FORMATS for item in formats)
            or len(set(formats)) != len(formats)
        ):
            raise ClientWhitelistLifecycleError(
                "formats_override must be a unique supported format subset"
            )
        if expected_delivery_fingerprint not in (None, "EXPLICIT_ALL_FIVE_FORMATS"):
            raise ClientWhitelistLifecycleError(
                "explicit format mode does not accept a Response Rules fingerprint"
            )
        expected_delivery_fingerprint = "EXPLICIT_ALL_FIVE_FORMATS"
        scope_mode = scope_mode_override
    else:
        if not isinstance(expected_delivery_fingerprint, str) or len(expected_delivery_fingerprint) != 64:
            raise ClientWhitelistLifecycleError(
                "enable requires the delivery fingerprint from a displayed read-only preview"
            )
        # Imported here to avoid a module-level cycle with client_protection.py.
        from routing import client_protection as protection_module

        client_protection = protection_module
        _settings_panel, settings = client_protection._load_settings_snapshot(
            subscription_settings_state_file,
            api_call_fn=subscription_api_call_fn,
        )
        scope = client_protection.resolve_protection_scope(settings)
        if client_protection._fingerprint(settings) != expected_delivery_fingerprint:
            raise ClientWhitelistLifecycleError(
                "Subscription Settings changed after preview; run preview again"
            )
        if not scope["apply_allowed"]:
            raise ClientWhitelistLifecycleError(
                "Client Whitelist is blocked pending Response Rules mapping: "
                + "; ".join(scope["manual_review_reasons"])
            )
        formats = scope["formats_to_protect"]
        scope_mode = scope["scope_mode"]
        if not formats:
            raise ClientWhitelistLifecycleError(
                "no format-specific client templates are reachable; no template will be patched"
            )

    previous_state = _load_state(state_file)
    if previous_state and previous_state["status"] not in {"OFF", "ACTIVE"}:
        raise ClientWhitelistLifecycleError(
            f"cannot enable while lifecycle state is {previous_state['status']}; inspect recovery first"
        )
    active_state = previous_state if previous_state and previous_state["status"] == "ACTIVE" else None

    try:
        panel, plan = _panel_and_plan(
            expanded_list_path,
            formats,
            client_whitelist_state_file=client_whitelist_state_file,
            host_inspector_state_file=host_inspector_state_file,
            selectors_file=selectors_file,
            sidecar_file=sidecar_file,
            template_api_call_fn=template_api_call_fn,
            expected_candidate_artifact_sha256=expected_candidate_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_candidate_sidecar_sha256,
            enforce_current_sources=enforce_current_sources,
            overrides_path=overrides_path,
            provider_config_path=provider_config_path,
        )
    except Exception as exc:
        raise ClientWhitelistLifecycleError(
            "Client Whitelist template plan could not be rebuilt after preview; "
            "template content changed after preview or became invalid, so no Panel mutation was attempted. "
            + str(exc)
        ) from exc
    if (
        not isinstance(expected_plan_fingerprint, str)
        or len(expected_plan_fingerprint) != 64
    ):
        raise ClientWhitelistLifecycleError(
            "enable requires the exact template plan fingerprint from the displayed preview"
        )
    actual_plan_fingerprint = plan.summary()["plan_sha256"]
    if actual_plan_fingerprint != expected_plan_fingerprint:
        raise ClientWhitelistLifecycleError(
            "Subscription Templates or Sing-box ownership state changed after preview; run preview again"
        )
    sidecar_path = Path(sidecar_file)
    current_sidecar_exists, current_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
    current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
    current_sidecar_raw_sha256 = (
        whitelist_api._raw_sha256(current_sidecar_raw)
        if current_sidecar_raw is not None else None
    )

    old_records = active_state.get("templates", []) if active_state else []
    old_by_format = {
        record["format"]: record for record in old_records
        if isinstance(record, dict) and isinstance(record.get("format"), str)
    }
    if active_state:
        conflicts = _verify_records(
            panel,
            old_records,
            sidecar_file=sidecar_file,
            managed_sidecar=active_state["managed_sidecar"],
            managed_sidecar_existed=active_state["managed_sidecar_existed"],
            api_call_fn=template_api_call_fn,
        )
        if conflicts:
            raise ClientWhitelistLifecycleError(
                "cannot update Client Whitelist because managed state diverged: "
                + "; ".join(conflicts)
            )
        if current_sidecar != active_state["managed_sidecar"] or current_sidecar_exists != active_state["managed_sidecar_existed"]:
            raise ClientWhitelistLifecycleError("Sing-box ownership state changed; refusing update")
        recorded_managed_raw = active_state.get("managed_sidecar_raw_sha256")
        if active_state["managed_sidecar_existed"] and recorded_managed_raw is None:
            raise ClientWhitelistLifecycleError(
                "active lifecycle has no exact managed sidecar bytes; refusing byte-inexact update"
            )
        if recorded_managed_raw is not None and recorded_managed_raw != current_sidecar_raw_sha256:
            raise ClientWhitelistLifecycleError("Sing-box managed sidecar raw bytes changed; refusing update")
        baseline_sidecar_raw = _state_sidecar_raw(active_state, "baseline_sidecar")
    else:
        baseline_sidecar_raw = current_sidecar_raw

    if active_state and active_state.get("baseline_sidecar_existed") and baseline_sidecar_raw is None:
        raise ClientWhitelistLifecycleError(
            "active lifecycle has no exact raw-byte baseline for an existing sidecar; refusing byte-inexact update"
        )

    records_by_uuid = {
        record["uuid"]: deepcopy(record) for record in old_records
        if isinstance(record, dict) and isinstance(record.get("uuid"), str)
    }
    for operation in plan.operations:
        previous = old_by_format.get(operation.target.format)
        if previous and previous["uuid"] != operation.target.uuid:
            raise ClientWhitelistLifecycleError(
                f"{operation.target.format} template selection changed while Whitelist is active; disable first"
            )
        original = previous["original_payload"] if previous else operation.before_payload
        records_by_uuid[operation.target.uuid] = _new_record(operation, original)

    records = sorted(records_by_uuid.values(), key=lambda item: whitelist_api.FORMATS.index(item["format"]))
    if active_state:
        baseline_sidecar = deepcopy(active_state["baseline_sidecar"])
        baseline_sidecar_existed = active_state["baseline_sidecar_existed"]
        created_at = active_state["created_at"]
    else:
        baseline_sidecar = deepcopy(plan.previous_sidecar)
        baseline_sidecar_existed = current_sidecar_exists
        created_at = _now()

    managed_sidecar_existed = current_sidecar_exists or plan.next_sidecar != plan.previous_sidecar
    if managed_sidecar_existed:
        managed_sidecar_raw = (
            whitelist_api._private_json_bytes(plan.next_sidecar)
            if plan.next_sidecar != plan.previous_sidecar
            else current_sidecar_raw
        )
        if managed_sidecar_raw is None:
            raise ClientWhitelistLifecycleError("managed sidecar after-image bytes are unavailable")
    else:
        managed_sidecar_raw = None
    baseline_sidecar_raw_sha256 = (
        whitelist_api._raw_sha256(baseline_sidecar_raw)
        if baseline_sidecar_raw is not None else None
    )
    managed_sidecar_raw_sha256 = (
        whitelist_api._raw_sha256(managed_sidecar_raw)
        if managed_sidecar_raw is not None else None
    )

    observed_artifact_sha256 = _artifact_sha256(expanded_list_path)
    if (
        expected_candidate_artifact_sha256 is not None
        and observed_artifact_sha256 != expected_candidate_artifact_sha256
    ):
        raise ClientWhitelistLifecycleError(
            "generated Client Whitelist artifact changed before the Panel plan could be committed"
        )
    intended = {
        "schema_version": STATE_SCHEMA,
        "kind": STATE_KIND,
        "status": "APPLYING",
        "created_at": created_at,
        "updated_at": _now(),
        "artifact_sha256": observed_artifact_sha256,
        "delivery_fingerprint": expected_delivery_fingerprint,
        "plan_sha256": actual_plan_fingerprint,
        "scope_mode": scope_mode,
        "formats": [record["format"] for record in records],
        "templates": records,
        "baseline_sidecar": baseline_sidecar,
        "baseline_sidecar_existed": baseline_sidecar_existed,
        "baseline_sidecar_raw_sha256": baseline_sidecar_raw_sha256,
        "baseline_sidecar_raw_bytes_b64": (
            base64.b64encode(baseline_sidecar_raw).decode("ascii")
            if baseline_sidecar_raw is not None else None
        ),
        "managed_sidecar": deepcopy(plan.next_sidecar),
        "managed_sidecar_existed": managed_sidecar_existed,
        "managed_sidecar_raw_sha256": managed_sidecar_raw_sha256,
        "managed_sidecar_raw_bytes_b64": (
            base64.b64encode(managed_sidecar_raw).decode("ascii")
            if managed_sidecar_raw is not None else None
        ),
    }
    transaction_resources = []
    operation_by_uuid = {
        operation.target.uuid: operation for operation in plan.operations
    }
    # The journal inventory must cover the complete resulting ACTIVE set,
    # including templates which needed no PATCH during this update. Such
    # entries have identical before/after images and are read-verified during
    # recovery but never need compensation.
    for record in records:
        operation = operation_by_uuid.get(record["uuid"])
        if operation is None:
            before_payload = deepcopy(record["managed_payload"])
            after_payload = deepcopy(record["managed_payload"])
        else:
            before_payload = operation.before_payload
            after_payload = operation.after_payload
        transaction_resources.append(
            _journal_resource(record, before_payload, after_payload)
        )
    # Persist a raw-byte backup before PREPARED/APPLYING. Its exact SHA is
    # embedded in the journal so recovery can reject a corrupt or substituted
    # backup before any compensating Panel PATCH.
    apply_backup = None
    if plan.changed or plan.next_sidecar != plan.previous_sidecar:
        apply_backup = whitelist_api._write_backup(
            backup_dir,
            plan,
            sidecar_existed=current_sidecar_exists,
            sidecar_raw_bytes=current_sidecar_raw,
        )
    intended["transaction_journal"] = _build_transaction_journal(
        "APPLY",
        active_state,
        transaction_resources,
        _journal_sidecar(plan.previous_sidecar, current_sidecar_exists, current_sidecar_raw),
        plan.next_sidecar,
        managed_sidecar_existed,
        backup=apply_backup,
        sidecar_after_raw_bytes=managed_sidecar_raw,
        sidecar_file=sidecar_path,
    )
    _write_state(state_file, intended)

    def verify_before_patch() -> None:
        if expected_candidate_artifact_sha256 is not None:
            whitelist_api.load_generated_expansion(
                expanded_list_path,
                overrides_path=overrides_path,
                provider_config_path=provider_config_path,
                expected_artifact_sha256=expected_candidate_artifact_sha256,
                expected_sidecar_sha256=expected_candidate_sidecar_sha256,
                enforce_current_sources=enforce_current_sources,
            )
        if client_protection is not None:
            _latest_panel, latest_settings = client_protection._load_settings_snapshot(
                subscription_settings_state_file,
                api_call_fn=subscription_api_call_fn,
            )
            if client_protection._fingerprint(latest_settings) != expected_delivery_fingerprint:
                raise ClientWhitelistLifecycleError(
                    "Subscription Settings changed while the plan was being prepared; no template PATCH was attempted"
                )
        latest_sidecar_exists, latest_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
        if (
            whitelist_api.load_singbox_sidecar(sidecar_path) != plan.previous_sidecar
            or latest_sidecar_exists != current_sidecar_exists
            or latest_sidecar_raw != current_sidecar_raw
        ):
            raise ClientWhitelistLifecycleError(
                "Sing-box ownership sidecar raw bytes changed while the plan was being prepared"
            )
        if active_state:
            conflicts = _verify_records(
                panel,
                old_records,
                sidecar_file=sidecar_file,
                managed_sidecar=active_state["managed_sidecar"],
                managed_sidecar_existed=active_state["managed_sidecar_existed"],
                api_call_fn=template_api_call_fn,
            )
            if conflicts:
                raise ClientWhitelistLifecycleError("; ".join(conflicts))
        if before_apply_check is not None:
            before_apply_check()

    def record_apply_transaction_event(
        phase: str,
        operation: whitelist_api.TemplateOperation | None,
    ) -> None:
        journal = intended.get("transaction_journal")
        if not isinstance(journal, dict):
            raise ClientWhitelistLifecycleError(
                "Client Whitelist transaction journal disappeared before a Panel mutation"
            )
        resource_id = (
            operation.target.uuid if operation is not None else "singbox-sidecar"
        )
        matching = next(
            (
                item for item in journal["resources"]
                if item["uuid"] == resource_id
            ),
            None,
        ) if operation is not None else None
        if operation is not None and matching is None:
            raise ClientWhitelistLifecycleError(
                "Panel mutation target is absent from the durable transaction journal"
            )
        event = {
            "at": _now(),
            "phase": phase,
            "resource": resource_id,
        }
        if matching is not None:
            event["before_sha256"] = matching["before_sha256"]
            event["after_sha256"] = matching["after_sha256"]
        journal["recovery_evidence"].append(event)
        if phase.startswith("COMPENSATION"):
            journal["phase"] = "COMPENSATING"
        else:
            journal["phase"] = "APPLYING"
        intended["updated_at"] = _now()
        # This write fsyncs the temporary file and containing directory before
        # the caller may proceed to the next remote side effect.
        _write_state(state_file, intended)

    try:
        result = whitelist_api._apply_plan(
            panel,
            plan,
            sidecar_file=sidecar_file,
            sidecar_existed=current_sidecar_exists,
            backup_dir=backup_dir,
            api_call_fn=template_api_call_fn,
            before_apply_check=verify_before_patch,
            transaction_event_fn=record_apply_transaction_event,
            backup_path=apply_backup,
        )
        conflicts = _verify_records(
            panel,
            records,
            sidecar_file=sidecar_file,
            managed_sidecar=plan.next_sidecar,
            managed_sidecar_existed=sidecar_path.exists(),
            api_call_fn=template_api_call_fn,
        )
        if conflicts:
            raise ClientWhitelistLifecycleError(
                "post-apply verification failed: " + "; ".join(conflicts)
            )
        verified_sidecar_exists, verified_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
        if (
            verified_sidecar_exists != managed_sidecar_existed
            or verified_sidecar_raw != managed_sidecar_raw
        ):
            raise ClientWhitelistLifecycleError(
                "post-apply sing-box sidecar raw-byte verification failed"
            )
        if expected_candidate_artifact_sha256 is not None:
            whitelist_api.load_generated_expansion(
                expanded_list_path,
                overrides_path=overrides_path,
                provider_config_path=provider_config_path,
                expected_artifact_sha256=expected_candidate_artifact_sha256,
                expected_sidecar_sha256=expected_candidate_sidecar_sha256,
                enforce_current_sources=enforce_current_sources,
            )
        journal = intended["transaction_journal"]
        journal["phase"] = "COMMIT_INTENT"
        journal["recovery_evidence"].append({
            "at": _now(), "phase": "APPLY_ALL_RESOURCES_VERIFIED",
            "template_count": len(records),
            "sidecar_sha256": whitelist_api._sha256(plan.next_sidecar),
        })
        intended["updated_at"] = _now()
        # If interrupted after this durable intent, recovery may finalize ACTIVE
        # only after independently reading every exact AFTER image again.
        _write_state(state_file, intended)
        archived = _archive_transaction_journal(state_file, journal, "COMMITTED")
        terminal_active = deepcopy(intended)
        terminal_active.pop("transaction_journal", None)
        terminal_active["status"] = "ACTIVE"
        terminal_active["updated_at"] = _now()
        terminal_active["managed_sidecar_existed"] = sidecar_path.exists()
        terminal_active["managed_sidecar_raw_sha256"] = (
            whitelist_api._raw_sha256(verified_sidecar_raw)
            if verified_sidecar_raw is not None else None
        )
        terminal_active["managed_sidecar_raw_bytes_b64"] = (
            base64.b64encode(verified_sidecar_raw).decode("ascii")
            if verified_sidecar_raw is not None else None
        )
        terminal_active["last_transaction"] = {
            "transaction_id": journal["transaction_id"],
            "operation": "APPLY",
            "completed_at": _now(),
            "result": "COMMITTED",
            **archived,
        }
        _write_state(state_file, terminal_active)
    except BaseException as exc:
        # Keep the prior lifecycle checkpoint only when every template is back
        # at its expected pre-operation state. Otherwise preserve a recovery marker.
        if active_state:
            conflicts = _verify_records(
                panel,
                old_records,
                sidecar_file=sidecar_file,
                managed_sidecar=active_state["managed_sidecar"],
                managed_sidecar_existed=active_state["managed_sidecar_existed"],
                api_call_fn=template_api_call_fn,
            )
            # UPDATE may add formats absent from the previous ACTIVE checkpoint.
            # Verify their exact BEFORE images too, or a failed compensation can
            # leave a newly patched template unmanaged under an ACTIVE state.
            previous_uuids = {
                record["uuid"] for record in old_records
                if isinstance(record, dict) and isinstance(record.get("uuid"), str)
            }
            for operation in plan.operations:
                if operation.target.uuid in previous_uuids:
                    continue
                temporary_record = {
                    "format": operation.target.format,
                    "template_type": operation.target.template_type,
                    "name": operation.target.name,
                    "uuid": operation.target.uuid,
                    "field": operation.field,
                }
                try:
                    current_payload = _read_payload(
                        panel, temporary_record, api_call_fn=template_api_call_fn
                    )
                    if current_payload != operation.before_payload:
                        conflicts.append(
                            f"{operation.target.format}: newly selected template was not restored to its pre-update state"
                        )
                except Exception as read_exc:
                    conflicts.append(
                        f"{operation.target.format}: newly selected template rollback state is UNKNOWN: "
                        f"{type(read_exc).__name__}"
                    )
        else:
            conflicts = []
            for operation in plan.operations:
                temporary_record = {
                    "format": operation.target.format,
                    "template_type": operation.target.template_type,
                    "name": operation.target.name,
                    "uuid": operation.target.uuid,
                    "field": operation.field,
                }
                try:
                    if _read_payload(panel, temporary_record, api_call_fn=template_api_call_fn) != operation.before_payload:
                        conflicts.append(f"{operation.target.format}: rollback state differs from original")
                except Exception as read_exc:
                    conflicts.append(f"{operation.target.format}: {read_exc}")
            try:
                rollback_sidecar_exists, rollback_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
                if (
                    whitelist_api.load_singbox_sidecar(sidecar_path) != plan.previous_sidecar
                    or rollback_sidecar_exists != current_sidecar_exists
                    or rollback_sidecar_raw != current_sidecar_raw
                ):
                    conflicts.append(
                        "Sing-box ownership sidecar raw-byte rollback differs from original"
                    )
            except Exception as sidecar_read_exc:
                conflicts.append(
                    "Sing-box ownership sidecar raw-byte rollback is UNKNOWN: "
                    f"{type(sidecar_read_exc).__name__}"
                )
        if not conflicts:
            # The in-process compensation reached every transaction BEFORE image.
            # Persist a recovery receipt rather than deleting the durable journal
            # or silently removing the OFF checkpoint; this preserves evidence
            # if the final lifecycle checkpoint write itself is interrupted.
            completed = deepcopy(intended)
            completed.pop("transaction_journal", None)
            completed["status"] = active_state["status"] if active_state else "OFF"
            completed["templates"] = deepcopy(active_state["templates"]) if active_state else []
            completed["formats"] = list(active_state["formats"]) if active_state else []
            completed["baseline_sidecar"] = deepcopy(active_state["baseline_sidecar"]) if active_state else deepcopy(plan.previous_sidecar)
            completed["baseline_sidecar_existed"] = active_state["baseline_sidecar_existed"] if active_state else current_sidecar_exists
            completed["baseline_sidecar_raw_sha256"] = (
                active_state.get("baseline_sidecar_raw_sha256")
                if active_state else current_sidecar_raw_sha256
            )
            completed["baseline_sidecar_raw_bytes_b64"] = (
                active_state.get("baseline_sidecar_raw_bytes_b64")
                if active_state else (
                    base64.b64encode(current_sidecar_raw).decode("ascii")
                    if current_sidecar_raw is not None else None
                )
            )
            completed["managed_sidecar"] = deepcopy(active_state["managed_sidecar"]) if active_state else deepcopy(plan.previous_sidecar)
            completed["managed_sidecar_existed"] = active_state["managed_sidecar_existed"] if active_state else current_sidecar_exists
            completed["managed_sidecar_raw_sha256"] = (
                active_state.get("managed_sidecar_raw_sha256")
                if active_state else current_sidecar_raw_sha256
            )
            completed["managed_sidecar_raw_bytes_b64"] = (
                active_state.get("managed_sidecar_raw_bytes_b64")
                if active_state else (
                    base64.b64encode(current_sidecar_raw).decode("ascii")
                    if current_sidecar_raw is not None else None
                )
            )
            journal = intended["transaction_journal"]
            try:
                archived = _archive_transaction_journal(state_file, journal, "ROLLED_BACK")
            except Exception as archive_exc:
                intended["status"] = "RECOVERY_REQUIRED"
                intended["recovery_details"] = [
                    f"transaction archive failed after compensation: {type(archive_exc).__name__}"
                ]
                intended["updated_at"] = _now()
                _write_state(state_file, intended)
            else:
                completed["last_recovery"] = {
                    "transaction_id": journal["transaction_id"],
                    "operation": "APPLY",
                    "completed_at": _now(),
                    "result": "COMPENSATED_TO_BEFORE",
                    **archived,
                }
                completed["last_transaction"] = {
                    "transaction_id": journal["transaction_id"],
                    "operation": "APPLY",
                    "result": "ROLLED_BACK",
                    **archived,
                }
                completed["updated_at"] = _now()
                _write_state(state_file, completed)
        else:
            intended["status"] = "RECOVERY_REQUIRED"
            intended["updated_at"] = _now()
            intended["recovery_details"] = conflicts
            journal = intended.get("transaction_journal")
            if isinstance(journal, dict):
                terminal_archive = (
                    Path(str(state_file) + ".transactions")
                    / (journal["transaction_id"] + ".json")
                )
                terminal_persist_failed = (
                    journal.get("phase") == "COMMIT_INTENT" and terminal_archive.is_file()
                )
                journal["recovery_evidence"].append({
                    "at": _now(),
                    "phase": (
                        "TERMINAL_STATE_PERSIST_FAILED"
                        if terminal_persist_failed
                        else "IN_PROCESS_COMPENSATION_INCOMPLETE"
                    ),
                    "details": conflicts,
                })
            _write_state(state_file, intended)
        raise ClientWhitelistLifecycleError(str(exc)) from exc

    return {
        "mode": "CLIENT_WHITELIST_ENABLED" if not active_state else "CLIENT_WHITELIST_UPDATED",
        "status": "ACTIVE",
        "formats": [record["format"] for record in records],
        "scope_mode": scope_mode,
        "template_apply": result,
        "state_file": str(state_file),
        "panel_changed": bool(result.get("applied")),
    }


def enable_all_formats(
    expanded_list_path: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    """Install-time Extended+ entrypoint: protect all five supported formats."""
    kwargs["formats_override"] = list(whitelist_api.FORMATS)
    kwargs["scope_mode_override"] = "ALL_FIVE_FORMATS_INSTALL_PROFILE"
    kwargs["expected_delivery_fingerprint"] = "EXPLICIT_ALL_FIVE_FORMATS"
    return enable_or_update(expanded_list_path, **kwargs)


def preview_disable(
    *,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    state = _load_state(state_file)
    if state is None or state["status"] == "OFF":
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
            "status": "ALREADY_OFF",
            "can_disable": False,
            "templates": [],
            "panel_changed": False,
        }
    if state["status"] != "ACTIVE":
        return {
            "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
            "status": state["status"],
            "can_disable": False,
            "conflicts": [f"lifecycle state is {state['status']}; recovery is required"],
            "templates": [],
            "panel_changed": False,
        }
    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    conflicts = _verify_records(
        panel,
        state["templates"],
        sidecar_file=sidecar_file,
        managed_sidecar=state["managed_sidecar"],
        managed_sidecar_existed=state["managed_sidecar_existed"],
        api_call_fn=template_api_call_fn,
    )
    return {
        "mode": "READ_ONLY_CLIENT_WHITELIST_DISABLE_PREVIEW",
        "status": "READY" if not conflicts else "CONFLICT",
        "can_disable": not conflicts,
        "formats": state["formats"],
        "templates": [
            {
                "format": item["format"],
                "name": item["name"],
                "uuid": item["uuid"],
                "restore_sha256": item["original_sha256"],
                "current_expected_sha256": item["managed_sha256"],
            }
            for item in state["templates"]
        ],
        "conflicts": conflicts,
        "state_sha256": state["state_sha256"],
        "panel_changed": False,
    }


@_serialized_lifecycle
def disable(
    *,
    confirmed: bool = False,
    expected_state_sha256: str | None = None,
    client_whitelist_state_file: str | Path = remnawave_api.DEFAULT_CLIENT_WHITELIST_STATE_FILE,
    sidecar_file: str | Path = whitelist_api.DEFAULT_SIDECAR_FILE,
    backup_dir: str | Path = whitelist_api.DEFAULT_BACKUP_DIR,
    state_file: str | Path = DEFAULT_STATE_FILE,
    template_api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ClientWhitelistLifecycleError("disabling Client Whitelist requires explicit confirmation")
    state = _load_state(state_file)
    if state is None or state["status"] != "ACTIVE":
        raise ClientWhitelistLifecycleError("Client Whitelist is not in an ACTIVE state")
    if expected_state_sha256 != state.get("state_sha256"):
        raise ClientWhitelistLifecycleError(
            "Client Whitelist state changed after disable preview; run preview again"
        )

    panel = whitelist_api._load_panel_credentials(
        client_whitelist_state_file,
        api_call_fn=template_api_call_fn,
    )
    conflicts = _verify_records(
        panel,
        state["templates"],
        sidecar_file=sidecar_file,
        managed_sidecar=state["managed_sidecar"],
        managed_sidecar_existed=state["managed_sidecar_existed"],
        api_call_fn=template_api_call_fn,
    )
    if conflicts:
        raise ClientWhitelistLifecycleError(
            "disable blocked to protect manual changes: " + "; ".join(conflicts)
        )

    sidecar_path = Path(sidecar_file)
    managed_sidecar_exists, managed_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
    if (
        managed_sidecar_exists != state["managed_sidecar_existed"]
        or whitelist_api.load_singbox_sidecar(sidecar_path) != state["managed_sidecar"]
    ):
        raise ClientWhitelistLifecycleError("managed sidecar changed before DISABLE backup")
    if state["managed_sidecar_existed"] and state.get("managed_sidecar_raw_sha256") is None:
        raise ClientWhitelistLifecycleError(
            "ACTIVE lifecycle has no exact managed sidecar bytes; refusing byte-inexact DISABLE"
        )
    if state.get("managed_sidecar_raw_sha256") is not None and (
        state["managed_sidecar_raw_sha256"] != whitelist_api._raw_sha256(managed_sidecar_raw)
    ):
        raise ClientWhitelistLifecycleError("managed sidecar raw bytes changed before DISABLE backup")
    baseline_sidecar_raw = _state_sidecar_raw(state, "baseline_sidecar")
    if state["baseline_sidecar_existed"] and baseline_sidecar_raw is None:
        raise ClientWhitelistLifecycleError(
            "ACTIVE lifecycle lacks the original sidecar raw-byte baseline; refusing byte-inexact DISABLE"
        )
    managed_sidecar_raw_sha256 = (
        whitelist_api._raw_sha256(managed_sidecar_raw)
        if managed_sidecar_raw is not None else None
    )
    baseline_sidecar_raw_sha256 = (
        whitelist_api._raw_sha256(baseline_sidecar_raw)
        if baseline_sidecar_raw is not None else None
    )

    backup = whitelist_api._write_unique_backup(
        backup_dir,
        {
            "schema_version": 2,
            "kind": "server-deployment-client-whitelist-disable",
            "created_at": _now(),
            "templates": [
                {
                    "format": item["format"],
                    "template_type": item["template_type"],
                    "name": item["name"],
                    "uuid": item["uuid"],
                    "current_managed_payload": item["managed_payload"],
                    "restore_payload": item["original_payload"],
                }
                for item in state["templates"]
            ],
            "managed_sidecar": state["managed_sidecar"],
            "managed_sidecar_existed": managed_sidecar_exists,
            "managed_sidecar_raw_sha256": managed_sidecar_raw_sha256,
            "managed_sidecar_raw_bytes_b64": (
                base64.b64encode(managed_sidecar_raw).decode("ascii")
                if managed_sidecar_raw is not None else None
            ),
            "baseline_sidecar": state["baseline_sidecar"],
            "baseline_sidecar_existed": state["baseline_sidecar_existed"],
            "baseline_sidecar_raw_sha256": baseline_sidecar_raw_sha256,
            "baseline_sidecar_raw_bytes_b64": (
                base64.b64encode(baseline_sidecar_raw).decode("ascii")
                if baseline_sidecar_raw is not None else None
            ),
        },
    )

    disabling = deepcopy(state)
    disabling["status"] = "DISABLING"
    disabling["updated_at"] = _now()
    disabling["managed_sidecar_raw_sha256"] = managed_sidecar_raw_sha256
    disabling["managed_sidecar_raw_bytes_b64"] = (
        base64.b64encode(managed_sidecar_raw).decode("ascii")
        if managed_sidecar_raw is not None else None
    )
    disabling["baseline_sidecar_raw_sha256"] = baseline_sidecar_raw_sha256
    disabling["baseline_sidecar_raw_bytes_b64"] = (
        base64.b64encode(baseline_sidecar_raw).decode("ascii")
        if baseline_sidecar_raw is not None else None
    )
    transaction_resources = []
    for record in state["templates"]:
        transaction_resources.append(
            _journal_resource(record, record["managed_payload"], record["original_payload"])
        )
    disabling["transaction_journal"] = _build_transaction_journal(
        "DISABLE",
        state,
        transaction_resources,
        _journal_sidecar(state["managed_sidecar"], managed_sidecar_exists, managed_sidecar_raw),
        state["baseline_sidecar"],
        state["baseline_sidecar_existed"],
        backup=backup,
        sidecar_after_raw_bytes=baseline_sidecar_raw,
        sidecar_file=sidecar_path,
    )
    _write_state(state_file, disabling)

    attempted: list[dict[str, Any]] = []
    try:
        for record in state["templates"]:
            current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            if current != record["managed_payload"]:
                raise ClientWhitelistLifecycleError(
                    f"{record['format']} template changed immediately before restore"
                )
            attempted.append(record)
            journal = disabling["transaction_journal"]
            journal["recovery_evidence"].append({
                "at": _now(),
                "phase": "PATCH_INTENT",
                "resource": record["format"] + "/" + record["uuid"],
                "before_sha256": record["managed_sha256"],
                "after_sha256": record["original_sha256"],
            })
            journal["phase"] = "APPLYING"
            disabling["updated_at"] = _now()
            _write_state(state_file, disabling)
            body = {"uuid": record["uuid"], **record["original_payload"]}
            whitelist_api._api_call(
                panel,
                "PATCH",
                whitelist_api.TEMPLATE_LIST_PATH,
                body,
                api_call_fn=template_api_call_fn,
            )
            restored = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            if restored != record["original_payload"]:
                raise ClientWhitelistLifecycleError(
                    f"{record['format']} template restore read-back mismatch"
                )
            journal["recovery_evidence"].append({
                "at": _now(),
                "phase": "PATCH_VERIFIED",
                "resource": record["format"] + "/" + record["uuid"],
                "after_sha256": record["original_sha256"],
            })
            disabling["updated_at"] = _now()
            _write_state(state_file, disabling)

        disabling["transaction_journal"]["recovery_evidence"].append({
            "at": _now(), "phase": "SIDECAR_RESTORE_INTENT", "resource": "singbox-sidecar",
            "before_sha256": whitelist_api._sha256(state["managed_sidecar"]),
            "after_sha256": whitelist_api._sha256(state["baseline_sidecar"]),
            "before_raw_sha256": managed_sidecar_raw_sha256,
            "after_raw_sha256": baseline_sidecar_raw_sha256,
        })
        disabling["updated_at"] = _now()
        _write_state(state_file, disabling)
        whitelist_api._restore_sidecar_bytes(
            sidecar_path,
            baseline_sidecar_raw,
            existed_before=state["baseline_sidecar_existed"],
            expected_current_exists=managed_sidecar_exists,
            expected_current_sha256=managed_sidecar_raw_sha256,
        )
        restored_exists, restored_raw = whitelist_api._read_sidecar_raw(sidecar_path)
        current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
        if (
            current_sidecar != state["baseline_sidecar"]
            or restored_exists != state["baseline_sidecar_existed"]
            or restored_raw != baseline_sidecar_raw
        ):
            raise ClientWhitelistLifecycleError("Sing-box ownership sidecar raw-byte restore read-back mismatch")
        disabling["transaction_journal"]["recovery_evidence"].append({
            "at": _now(), "phase": "SIDECAR_RESTORE_VERIFIED", "resource": "singbox-sidecar",
            "after_sha256": whitelist_api._sha256(state["baseline_sidecar"]),
            "after_raw_sha256": baseline_sidecar_raw_sha256,
        })
        disabling["updated_at"] = _now()
        _write_state(state_file, disabling)

        # Re-read the complete participant set after all per-resource writes
        # and sidecar restoration. Per-PATCH read-back alone leaves a race window
        # before COMMIT_INTENT in which an external operator may change an earlier
        # template while a later template or the sidecar is being restored.
        for record in state["templates"]:
            final_payload = _read_payload(panel, record, api_call_fn=template_api_call_fn)
            if final_payload != record["original_payload"]:
                raise ClientWhitelistLifecycleError(
                    f"{record['format']} template changed before DISABLE commit intent"
                )
        final_sidecar_exists, final_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
        final_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
        if (
            final_sidecar != state["baseline_sidecar"]
            or final_sidecar_exists != state["baseline_sidecar_existed"]
            or final_sidecar_raw != baseline_sidecar_raw
        ):
            raise ClientWhitelistLifecycleError(
                "Sing-box sidecar raw bytes changed before DISABLE commit intent"
            )
    except BaseException as exc:
        rollback_errors: list[str] = []
        for record in reversed(attempted):
            try:
                current = _read_payload(panel, record, api_call_fn=template_api_call_fn)
                if current == record["managed_payload"]:
                    continue
                # A failed disable PATCH may have committed the original
                # before-image, but a third value may be a concurrent operator
                # edit. Restore managed state only when the exact disable
                # after-image is still present.
                if current != record["original_payload"]:
                    rollback_errors.append(
                        f"{record['format']}: template no longer matches the disable after-image; "
                        "refusing to overwrite a possible concurrent operator change"
                    )
                    continue
                disabling["transaction_journal"]["recovery_evidence"].append({
                    "at": _now(), "phase": "COMPENSATION_INTENT",
                    "resource": record["format"] + "/" + record["uuid"],
                    "before_sha256": record["original_sha256"],
                    "after_sha256": record["managed_sha256"],
                })
                disabling["transaction_journal"]["phase"] = "COMPENSATING"
                disabling["updated_at"] = _now()
                _write_state(state_file, disabling)
                whitelist_api._api_call(
                    panel,
                    "PATCH",
                    whitelist_api.TEMPLATE_LIST_PATH,
                    {"uuid": record["uuid"], **record["managed_payload"]},
                    api_call_fn=template_api_call_fn,
                )
                verified = _read_payload(panel, record, api_call_fn=template_api_call_fn)
                if verified != record["managed_payload"]:
                    raise ClientWhitelistLifecycleError("managed template rollback read-back mismatch")
                disabling["transaction_journal"]["recovery_evidence"].append({
                    "at": _now(), "phase": "COMPENSATION_VERIFIED",
                    "resource": record["format"] + "/" + record["uuid"],
                    "after_sha256": record["managed_sha256"],
                })
                disabling["updated_at"] = _now()
                _write_state(state_file, disabling)
            except Exception as rollback_exc:
                rollback_errors.append(f"{record['format']}: {type(rollback_exc).__name__}")

        # The managed sidecar is the before-image for disable compensation;
        # the baseline sidecar is its after-image. Never replace a third state.
        try:
            sidecar_path = Path(sidecar_file)
            current_sidecar_existed, current_sidecar_raw = whitelist_api._read_sidecar_raw(sidecar_path)
            current_sidecar = whitelist_api.load_singbox_sidecar(sidecar_path)
            if (
                current_sidecar == state["managed_sidecar"]
                and current_sidecar_existed == managed_sidecar_exists
                and current_sidecar_raw == managed_sidecar_raw
            ):
                pass
            elif (
                current_sidecar == state["baseline_sidecar"]
                and current_sidecar_existed == state["baseline_sidecar_existed"]
                and current_sidecar_raw == baseline_sidecar_raw
            ):
                disabling["transaction_journal"]["recovery_evidence"].append({
                    "at": _now(), "phase": "SIDECAR_COMPENSATION_INTENT",
                    "resource": "singbox-sidecar",
                    "before_sha256": whitelist_api._sha256(state["baseline_sidecar"]),
                    "after_sha256": whitelist_api._sha256(state["managed_sidecar"]),
                    "before_raw_sha256": baseline_sidecar_raw_sha256,
                    "after_raw_sha256": managed_sidecar_raw_sha256,
                })
                disabling["transaction_journal"]["phase"] = "COMPENSATING"
                disabling["updated_at"] = _now()
                _write_state(state_file, disabling)
                whitelist_api._restore_sidecar_bytes(
                    sidecar_path,
                    managed_sidecar_raw,
                    existed_before=managed_sidecar_exists,
                    expected_current_exists=state["baseline_sidecar_existed"],
                    expected_current_sha256=baseline_sidecar_raw_sha256,
                )
                disabling["transaction_journal"]["recovery_evidence"].append({
                    "at": _now(), "phase": "SIDECAR_COMPENSATION_VERIFIED",
                    "resource": "singbox-sidecar",
                    "after_sha256": whitelist_api._sha256(state["managed_sidecar"]),
                    "after_raw_sha256": managed_sidecar_raw_sha256,
                })
                disabling["updated_at"] = _now()
                _write_state(state_file, disabling)
            else:
                raise ClientWhitelistLifecycleError(
                    "Sing-box sidecar changed after disable; refusing to overwrite possible operator state"
                )
        except Exception as sidecar_exc:
            rollback_errors.append(f"sidecar: {type(sidecar_exc).__name__}")
        if rollback_errors:
            disabling["status"] = "RECOVERY_REQUIRED"
            disabling["recovery_details"] = rollback_errors
            disabling["transaction_journal"]["recovery_evidence"].append({
                "at": _now(), "phase": "IN_PROCESS_COMPENSATION_INCOMPLETE",
                "details": rollback_errors,
            })
        else:
            try:
                archived = _archive_transaction_journal(
                    state_file, disabling["transaction_journal"], "ROLLED_BACK"
                )
            except Exception as archive_exc:
                disabling["status"] = "RECOVERY_REQUIRED"
                rollback_errors.append(
                    f"transaction archive failed after compensation: {type(archive_exc).__name__}"
                )
                disabling["recovery_details"] = rollback_errors
            else:
                completed_transaction_id = disabling["transaction_journal"]["transaction_id"]
                disabling["status"] = "ACTIVE"
                disabling.pop("transaction_journal", None)
                disabling["last_recovery"] = {
                    "transaction_id": completed_transaction_id,
                    "operation": "DISABLE",
                    "completed_at": _now(),
                    "result": "COMPENSATED_TO_BEFORE",
                    **archived,
                }
                disabling["last_transaction"] = {
                    "transaction_id": completed_transaction_id,
                    "operation": "DISABLE",
                    "result": "ROLLED_BACK",
                    **archived,
                }
        disabling["updated_at"] = _now()
        _write_state(state_file, disabling)
        raise ClientWhitelistLifecycleError(
            f"Client Whitelist disable failed; recovery backup: {backup}; "
            f"rollback errors: {rollback_errors or 'none'}; cause: {exc}"
        ) from exc

    # Persist a final commit intent before writing OFF. If the OFF state
    # replacement is interrupted, recovery can distinguish a verified,
    # fully restored DISABLE from an operation still being compensated.
    disabling["transaction_journal"]["phase"] = "COMMIT_INTENT"
    disabling["transaction_journal"]["recovery_evidence"].append({
        "at": _now(), "phase": "DISABLE_ALL_RESOURCES_VERIFIED",
        "template_count": len(state["templates"]),
        "sidecar_sha256": whitelist_api._sha256(state["baseline_sidecar"]),
    })
    disabling["updated_at"] = _now()
    _write_state(state_file, disabling)

    archived = _archive_transaction_journal(
        state_file, disabling["transaction_journal"], "COMMITTED"
    )
    off_state = {
        "schema_version": STATE_SCHEMA,
        "kind": STATE_KIND,
        "status": "OFF",
        "created_at": state["created_at"],
        "updated_at": _now(),
        "last_disabled_at": _now(),
        "last_formats": state["formats"],
        "last_backup": str(backup),
        "formats": [],
        "templates": [],
        "artifact_sha256": None,
        "delivery_fingerprint": None,
        "scope_mode": None,
        "baseline_sidecar": {},
        "baseline_sidecar_existed": False,
        "baseline_sidecar_raw_sha256": None,
        "baseline_sidecar_raw_bytes_b64": None,
        "managed_sidecar": {},
        "managed_sidecar_existed": False,
        "managed_sidecar_raw_sha256": None,
        "managed_sidecar_raw_bytes_b64": None,
        "last_transaction": {
            "transaction_id": disabling.get("transaction_journal", {}).get("transaction_id"),
            "operation": "DISABLE",
            "completed_at": _now(),
            "result": "COMMITTED",
            "backup": str(backup),
            **archived,
        },
    }
    _write_state(state_file, off_state)
    return {
        "mode": "CLIENT_WHITELIST_DISABLED",
        "status": "OFF",
        "restored_formats": state["formats"],
        "backup": str(backup),
        "state_file": str(state_file),
        "panel_changed": bool(state["templates"]),
    }


__all__ = [
    "ClientWhitelistLifecycleError",
    "DEFAULT_STATE_FILE",
    "status",
    "preview_managed_state_reconcile",
    "reconcile_managed_state",
    "enable_or_update",
    "enable_all_formats",
    "preview_disable",
    "disable",
    "preview_recovery",
    "recover_interrupted_lifecycle",
    "resolve_recovery_drift",
]
