"""Immutable, digest-bound candidate primitives for Client Whitelist.

This module deliberately has no Panel or production side effects. It captures
regular-file observations and exact publication bytes in a frozen candidate.
Callers must acquire the documented resource locks before revalidation and
must publish the candidate bytes through the existing artifact transaction.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from typing import Any, Iterable, Mapping


SCHEMA_VERSION = 3
KIND = "server-deployment-client-whitelist-candidate"
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_CANDIDATE_BYTES = 192 * 1024 * 1024
_RESOURCE_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class CandidateError(RuntimeError):
    """Candidate is malformed, stale, or cannot be safely persisted."""


# Linux flock locks are associated with open file descriptions shared by fork().
# We reject fork in the child while any directory lease is held. Exiting from
# the at-fork child hook prevents user code from continuing the inherited
# critical section; closing the child's descriptor references leaves the
# parent's independent process reference and lock intact.
_ACTIVE_DIRECTORY_LEASES = 0
_LEASE_PROCESS_PID = os.getpid()
_FORK_DURING_LEASE_EXIT_CODE = 125


def _abort_fork_child_with_active_directory_lease() -> None:
    global _LEASE_PROCESS_PID
    if _ACTIVE_DIRECTORY_LEASES:
        os._exit(_FORK_DURING_LEASE_EXIT_CODE)
    # A fork performed outside a lease is permitted. Reset process ownership
    # in the child so subsequent lease acquisitions are not mistaken for use
    # of the parent's in-memory coordination state.
    _LEASE_PROCESS_PID = os.getpid()


def _assert_current_process_owns_lease_state() -> None:
    if os.getpid() != _LEASE_PROCESS_PID:
        raise CandidateError(
            "Client Whitelist directory lease state was inherited by a different PID; "
            "refusing to acquire or continue a lifecycle lease"
        )


if not hasattr(os, "register_at_fork"):
    raise RuntimeError("Client Whitelist directory leases require os.register_at_fork")
os.register_at_fork(after_in_child=_abort_fork_child_with_active_directory_lease)


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise CandidateError(f"candidate contains a non-canonical value: {exc}") from exc


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _reject_symlink_components(path: Path) -> None:
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise CandidateError(f"cannot inspect candidate input path {component}: {exc}") from exc
        if stat.S_ISLNK(info.st_mode):
            raise CandidateError(f"symlink in candidate input path: {component}")


@dataclass(frozen=True, slots=True)
class FileFingerprint:
    """Path identity and content digest observed without following symlinks."""

    resource_id: str
    path: str
    state: str
    sha256: str | None = None
    size_bytes: int | None = None
    mode: int | None = None
    device: int | None = None
    inode: int | None = None
    mtime_ns: int | None = None
    ctime_ns: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resource_id, str) or not _RESOURCE_ID_RE.fullmatch(self.resource_id):
            raise CandidateError("resource_id is invalid")
        if not isinstance(self.path, str) or not self.path.startswith("/") or "//" in self.path:
            raise CandidateError("fingerprint path must be absolute and normalized")
        if any(part in {".", ".."} for part in self.path.split("/")):
            raise CandidateError("fingerprint path must not contain dot components")
        if not isinstance(self.state, str) or self.state not in {"present", "absent"}:
            raise CandidateError("fingerprint state is invalid")
        values = (
            self.sha256, self.size_bytes, self.mode, self.device, self.inode,
            self.mtime_ns, self.ctime_ns,
        )
        if self.state == "absent":
            if any(value is not None for value in values):
                raise CandidateError("absent resource must not contain file metadata")
        else:
            if not isinstance(self.sha256, str) or not _SHA256_RE.fullmatch(self.sha256):
                raise CandidateError("present resource requires a SHA-256 digest")
            if type(self.size_bytes) is not int or not 0 <= self.size_bytes <= MAX_INPUT_BYTES:
                raise CandidateError("present resource size is invalid")
            if type(self.mode) is not int or not 0 <= self.mode <= 0o777:
                raise CandidateError("present resource mode is invalid")
            if type(self.device) is not int or self.device < 0:
                raise CandidateError("present resource device is invalid")
            if type(self.inode) is not int or self.inode < 1:
                raise CandidateError("present resource inode is invalid")
            if type(self.mtime_ns) is not int or self.mtime_ns < 0:
                raise CandidateError("present resource mtime is invalid")
            if type(self.ctime_ns) is not int or self.ctime_ns < 0:
                raise CandidateError("present resource ctime is invalid")

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "path": self.path,
            "state": self.state,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "mode": self.mode,
            "device": self.device,
            "inode": self.inode,
            "mtime_ns": self.mtime_ns,
            "ctime_ns": self.ctime_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "FileFingerprint":
        keys = {
            "resource_id", "path", "state", "sha256", "size_bytes",
            "mode", "device", "inode", "mtime_ns", "ctime_ns",
        }
        if not isinstance(value, dict) or set(value) != keys:
            raise CandidateError("file fingerprint has an invalid shape")
        return cls(**value)


@contextmanager
def ordered_lock_lease(paths: Iterable[str | Path]):
    """Acquire a caller-ordered set of private lock files and release in reverse.

    The global resource order is lexicographic order of normalized absolute
    lock paths. Every writer of a managed resource must use the matching lock
    path; an unrelated new lock does not
    serialize a writer that ignores it.
    """
    lock_paths = tuple(Path(item).expanduser().absolute() for item in paths)
    if len(set(lock_paths)) != len(lock_paths):
        raise CandidateError("ordered lock lease contains duplicate paths")
    if any(not path.name or path.name in {".", ".."} for path in lock_paths):
        raise CandidateError("ordered lock lease contains an invalid lock path")
    if tuple(str(path) for path in lock_paths) != tuple(sorted(str(path) for path in lock_paths)):
        raise CandidateError("ordered lock lease paths must be sorted lexicographically")

    descriptors: list[int] = []
    try:
        for path in lock_paths:
            _reject_symlink_components(path)
            try:
                parent = path.parent.stat()
            except OSError as exc:
                raise CandidateError(f"cannot inspect lock directory {path.parent}: {exc}") from exc
            if (
                not stat.S_ISDIR(parent.st_mode)
                or stat.S_IMODE(parent.st_mode) != 0o700
                or parent.st_uid != os.geteuid()
            ):
                raise CandidateError(
                    f"lock directory must be owned by the current operator with mode 0700: {path.parent}"
                )
            try:
                descriptor = os.open(
                    path,
                    os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_CLOEXEC", 0),
                    0o600,
                )
            except OSError as exc:
                raise CandidateError(f"cannot open ordered lock {path}: {exc}") from exc
            try:
                info = os.fstat(descriptor)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600
                ):
                    raise CandidateError(f"ordered lock is not a private regular single-link file: {path}")
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                descriptors.append(descriptor)
            except Exception:
                os.close(descriptor)
                raise
        yield
    finally:
        for descriptor in reversed(descriptors):
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)



@contextmanager
def ordered_directory_lease(paths: Iterable[str | Path]):
    """Lock the actual private directory inodes containing transaction state.

    Locks are acquired in device/inode order, not pathname order, so aliases
    to the same directory inode cannot make two multi-directory callers choose
    opposite lock orders. The opened descriptors pin the inodes for the whole
    lease. Cleanup closes lease-owned descriptors and deliberately never calls
    LOCK_UN, so a duplicate reference cannot be unlocked by parent cleanup.

    Linux flock is associated with an open file description shared by fork().
    This process registers an at-fork child hook that terminates a Python child
    with exit code 125 whenever lease acquisition or ownership is active. When
    no lease is active, the child resets the module's recorded owner PID. Every
    lease acquisition also checks the current PID against that owner, rejecting
    inherited in-memory lease state if an at-fork hook was bypassed. This prevents
    a forked Python worker from continuing the copied lifecycle critical
    section. Exec-only subprocess launches are safe when the child
    performs no Python preexec callback and immediately execs; lease descriptors
    are close-on-exec and cleanup never issues LOCK_UN. Do not use preexec_fn,
    multiprocessing's fork start method, or native fork APIs that bypass Python
    hooks while a lease is active. Host root and same-service-UID code bypassing
    the lifecycle protocol remain trusted principals.
    """
    global _ACTIVE_DIRECTORY_LEASES
    _assert_current_process_owns_lease_state()
    normalized = tuple(sorted({
        Path(os.path.abspath(os.path.normpath(os.fspath(item))))
        for item in paths
    }, key=lambda item: os.fspath(item)))
    if not normalized:
        raise CandidateError("directory lease requires at least one directory")

    opened: list[tuple[tuple[int, int], Path, int]] = []
    identities: list[tuple[Path, tuple[int, int]]] = []
    opened_inodes: set[tuple[int, int]] = set()
    lease_fds: list[int] = []
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    try:
        # Open and validate every participating inode before taking any lock.
        # This lets all processes derive one lock order from stable fstat data.
        for directory in normalized:
            _reject_symlink_components(directory)
            try:
                descriptor = os.open(directory, directory_flags)
            except OSError as exc:
                raise CandidateError(
                    f"cannot open transaction directory without following symlinks: {directory}: {exc}"
                ) from exc
            try:
                try:
                    info = os.fstat(descriptor)
                except OSError as exc:
                    raise CandidateError(
                        f"cannot fstat transaction directory descriptor: {directory}: {exc}"
                    ) from exc
                identity = (info.st_dev, info.st_ino)
                if not stat.S_ISDIR(info.st_mode):
                    raise CandidateError(f"transaction lock target is not a directory: {directory}")
                if info.st_uid != os.geteuid():
                    raise CandidateError(
                        f"transaction directory must be owned by the service user: {directory}"
                    )
                if stat.S_IMODE(info.st_mode) != 0o700:
                    raise CandidateError(
                        f"transaction directory must have exact mode 0700: {directory}"
                    )
                try:
                    named = directory.stat(follow_symlinks=False)
                except OSError as exc:
                    raise CandidateError(
                        f"cannot revalidate transaction directory pathname: {directory}: {exc}"
                    ) from exc
                if (named.st_dev, named.st_ino) != identity or not stat.S_ISDIR(named.st_mode):
                    raise CandidateError(
                        f"transaction directory pathname changed while opening: {directory}"
                    )
                identities.append((directory, identity))
                if identity in opened_inodes:
                    os.close(descriptor)
                else:
                    opened.append((identity, directory, descriptor))
                    opened_inodes.add(identity)
            except BaseException:
                if all(record[2] != descriptor for record in opened):
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
                raise

        # Device/inode is stable while each directory FD is held and gives
        # every process the same total ordering for multi-directory locks.
        for _identity, directory, descriptor in sorted(
            opened, key=lambda record: record[0]
        ):
            # Mark the process fork-prohibited before entering the kernel flock
            # call. This closes the Python signal-interruption window between
            # lock acquisition and process-state accounting. Failed/aborted
            # acquisition is balanced in the common finally block below.
            _ACTIVE_DIRECTORY_LEASES += 1
            lease_fds.append(descriptor)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX)
            except OSError as exc:
                raise CandidateError(
                    f"cannot acquire transaction directory lock: {directory}: {exc}"
                ) from exc

        # Revalidate every path after all locks have been acquired. A
        # directory replacement during acquisition blocks the transaction.
        for directory, identity in identities:
            _reject_symlink_components(directory)
            try:
                named = directory.stat(follow_symlinks=False)
            except OSError as exc:
                raise CandidateError(
                    f"transaction directory disappeared after lock acquisition: {directory}"
                ) from exc
            if (named.st_dev, named.st_ino) != identity or not stat.S_ISDIR(named.st_mode):
                raise CandidateError(
                    f"transaction directory identity changed after lock acquisition: {directory}"
                )
        yield
    finally:
        active_exception = sys.exc_info()[0] is not None
        counted = set(lease_fds)
        cleanup_errors: list[OSError] = []
        # Do not issue LOCK_UN: closing the lease-owned descriptors releases
        # their open-file-description locks and cannot accidentally unlock a
        # duplicated reference. Every descriptor is attempted even if one
        # close reports an error, so partial acquisition cannot strand later
        # descriptors merely because cleanup itself encountered an error.
        for _identity, _directory, descriptor in reversed(opened):
            try:
                os.close(descriptor)
            except OSError as exc:
                cleanup_errors.append(exc)
            else:
                if descriptor in counted:
                    _ACTIVE_DIRECTORY_LEASES -= 1
        if cleanup_errors and not active_exception:
            raise CandidateError(
                f"failed to close {len(cleanup_errors)} transaction directory descriptor(s)"
            ) from cleanup_errors[0]


def observe_file(
    resource_id: str,
    path: str | Path,
    *,
    max_bytes: int = MAX_INPUT_BYTES,
) -> tuple[FileFingerprint, bytes | None]:
    """Read one bounded regular file and bind its path identity to its bytes.

    A missing final component is a valid, explicit observation. Parent
    directories must exist or be absent without any symlink component.
    The returned bytes are the exact bytes whose digest is in the fingerprint.
    """
    target = Path(path).expanduser().absolute()
    if type(max_bytes) is not int or not 0 <= max_bytes <= MAX_INPUT_BYTES:
        raise CandidateError("max_bytes is outside the allowed bound")
    _reject_symlink_components(target)
    try:
        descriptor = os.open(
            target,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
    except FileNotFoundError:
        return FileFingerprint(resource_id, str(target), "absent"), None
    except OSError as exc:
        raise CandidateError(f"cannot safely open candidate input {target}: {exc}") from exc

    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise CandidateError(f"candidate input is not a regular file: {target}")
        if before.st_size < 0 or before.st_size > max_bytes:
            raise CandidateError(f"candidate input exceeds the {max_bytes}-byte bound: {target}")
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(descriptor, min(65536, max_bytes + 1 - total))
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > max_bytes:
                raise CandidateError(f"candidate input exceeds the {max_bytes}-byte bound: {target}")
        raw = b"".join(chunks)
        after = os.fstat(descriptor)
        if (
            before.st_dev != after.st_dev
            or before.st_ino != after.st_ino
            or before.st_size != after.st_size
            or before.st_mode != after.st_mode
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
            or len(raw) != after.st_size
        ):
            raise CandidateError(f"candidate input changed while being read: {target}")
    finally:
        os.close(descriptor)

    try:
        current = target.stat(follow_symlinks=False)
    except OSError as exc:
        raise CandidateError(f"candidate input path changed during observation: {target}") from exc
    if (
        not stat.S_ISREG(current.st_mode)
        or current.st_dev != after.st_dev
        or current.st_ino != after.st_ino
        or current.st_mode != after.st_mode
        or current.st_size != after.st_size
        or current.st_mtime_ns != after.st_mtime_ns
        or current.st_ctime_ns != after.st_ctime_ns
    ):
        raise CandidateError(f"candidate input path was replaced during observation: {target}")

    fingerprint = FileFingerprint(
        resource_id=resource_id,
        path=str(target),
        state="present",
        sha256=_sha256(raw),
        size_bytes=len(raw),
        mode=stat.S_IMODE(after.st_mode),
        device=after.st_dev,
        inode=after.st_ino,
        mtime_ns=after.st_mtime_ns,
        ctime_ns=after.st_ctime_ns,
    )
    return fingerprint, raw


@dataclass(frozen=True, slots=True)
class ClientWhitelistCandidate:
    """Frozen plan plus exact local artifact and provenance publication bytes."""

    operation_id: str
    created_at: str
    observations: tuple[FileFingerprint, ...]
    context: tuple[tuple[str, str], ...]
    artifact_b64: str
    sidecar_b64: str
    artifact_sha256: str
    sidecar_sha256: str
    plan_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not _OPERATION_ID_RE.fullmatch(self.operation_id):
            raise CandidateError("candidate operation_id is invalid")
        if not isinstance(self.created_at, str) or not self.created_at:
            raise CandidateError("candidate created_at is required")
        if not isinstance(self.observations, tuple) or not self.observations:
            raise CandidateError("candidate requires at least one input observation")
        if any(not isinstance(item, FileFingerprint) for item in self.observations):
            raise CandidateError("candidate observations must be FileFingerprint values")
        ids = [item.resource_id for item in self.observations]
        if len(set(ids)) != len(ids):
            raise CandidateError("candidate input resource IDs must be unique")
        if not isinstance(self.context, tuple):
            raise CandidateError("candidate context must be an immutable tuple")
        context_keys = []
        for item in self.context:
            if (
                not isinstance(item, tuple) or len(item) != 2
                or not isinstance(item[0], str) or not _RESOURCE_ID_RE.fullmatch(item[0])
                or not isinstance(item[1], str) or not item[1] or len(item[1]) > 8192
                or any(ord(char) < 32 for char in item[1])
            ):
                raise CandidateError("candidate context observation is invalid")
            context_keys.append(item[0])
        if context_keys != sorted(context_keys) or len(context_keys) != len(set(context_keys)):
            raise CandidateError("candidate context keys must be unique and sorted")
        if not isinstance(self.artifact_sha256, str) or not _SHA256_RE.fullmatch(self.artifact_sha256):
            raise CandidateError("candidate artifact digest is invalid")
        if not isinstance(self.sidecar_sha256, str) or not _SHA256_RE.fullmatch(self.sidecar_sha256):
            raise CandidateError("candidate sidecar digest is invalid")
        if not isinstance(self.plan_sha256, str) or not _SHA256_RE.fullmatch(self.plan_sha256):
            raise CandidateError("candidate plan digest is invalid")
        if not isinstance(self.artifact_b64, str) or not isinstance(self.sidecar_b64, str):
            raise CandidateError("candidate publication bytes must use base64 strings")
        artifact = self.artifact_bytes
        sidecar = self.sidecar_bytes
        if not artifact or not sidecar:
            raise CandidateError("candidate artifact and provenance sidecar must not be empty")
        if _sha256(artifact) != self.artifact_sha256:
            raise CandidateError("candidate artifact digest does not match its bytes")
        if _sha256(sidecar) != self.sidecar_sha256:
            raise CandidateError("candidate sidecar digest does not match its bytes")
        if len(artifact) + len(sidecar) > MAX_CANDIDATE_BYTES:
            raise CandidateError("candidate publication bytes exceed the size limit")
        if not self.verify_digest():
            raise CandidateError("candidate plan digest does not match its contents")

    @property
    def artifact_bytes(self) -> bytes:
        try:
            return base64.b64decode(self.artifact_b64.encode("ascii"), validate=True)
        except (UnicodeError, ValueError) as exc:
            raise CandidateError("candidate artifact encoding is invalid") from exc

    @property
    def sidecar_bytes(self) -> bytes:
        try:
            return base64.b64decode(self.sidecar_b64.encode("ascii"), validate=True)
        except (UnicodeError, ValueError) as exc:
            raise CandidateError("candidate sidecar encoding is invalid") from exc

    def _unsigned_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": KIND,
            "operation_id": self.operation_id,
            "created_at": self.created_at,
            "observations": [item.to_dict() for item in self.observations],
            "context": [{"key": key, "value": value} for key, value in self.context],
            "artifact_b64": self.artifact_b64,
            "sidecar_b64": self.sidecar_b64,
            "artifact_sha256": self.artifact_sha256,
            "sidecar_sha256": self.sidecar_sha256,
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self._unsigned_dict(), "plan_sha256": self.plan_sha256}

    def verify_digest(self) -> bool:
        return _sha256(_canonical(self._unsigned_dict())) == self.plan_sha256

    @classmethod
    def build(
        cls,
        observations: Iterable[FileFingerprint],
        artifact_bytes: bytes,
        sidecar_bytes: bytes,
        *,
        operation_id: str | None = None,
        created_at: str | None = None,
        context: Mapping[str, str] | Iterable[tuple[str, str]] = (),
    ) -> "ClientWhitelistCandidate":
        raw_items = tuple(observations)
        if not raw_items or any(not isinstance(item, FileFingerprint) for item in raw_items):
            raise CandidateError("candidate observations must contain file fingerprints")
        items = tuple(sorted(raw_items, key=lambda item: item.resource_id))
        if len({item.resource_id for item in items}) != len(items):
            raise CandidateError("candidate observations contain duplicate resource IDs")
        if not isinstance(artifact_bytes, bytes) or not artifact_bytes:
            raise CandidateError("artifact candidate must be non-empty bytes")
        if not isinstance(sidecar_bytes, bytes) or not sidecar_bytes:
            raise CandidateError("sidecar candidate must be non-empty bytes")
        if len(artifact_bytes) + len(sidecar_bytes) > MAX_CANDIDATE_BYTES:
            raise CandidateError("candidate publication bytes exceed the size limit")
        op = operation_id or secrets.token_hex(16)
        timestamp = created_at or datetime.now(timezone.utc).isoformat()
        try:
            context_items = tuple(sorted(context.items() if isinstance(context, Mapping) else context))
        except (TypeError, ValueError) as exc:
            raise CandidateError("candidate context must be a mapping or key/value pairs") from exc
        values = {
            "schema_version": SCHEMA_VERSION,
            "kind": KIND,
            "operation_id": op,
            "created_at": timestamp,
            "observations": [item.to_dict() for item in items],
            "context": [{"key": key, "value": value} for key, value in context_items],
            "artifact_b64": base64.b64encode(artifact_bytes).decode("ascii"),
            "sidecar_b64": base64.b64encode(sidecar_bytes).decode("ascii"),
            "artifact_sha256": _sha256(artifact_bytes),
            "sidecar_sha256": _sha256(sidecar_bytes),
        }
        digest = _sha256(_canonical(values))
        return cls(
            operation_id=op,
            created_at=timestamp,
            observations=items,
            context=context_items,
            artifact_b64=values["artifact_b64"],
            sidecar_b64=values["sidecar_b64"],
            artifact_sha256=values["artifact_sha256"],
            sidecar_sha256=values["sidecar_sha256"],
            plan_sha256=digest,
        )

    @classmethod
    def from_dict(cls, value: Any) -> "ClientWhitelistCandidate":
        keys = {
            "schema_version", "kind", "operation_id", "created_at",
            "observations", "context", "artifact_b64", "sidecar_b64",
            "artifact_sha256", "sidecar_sha256", "plan_sha256",
        }
        if not isinstance(value, dict) or set(value) != keys:
            raise CandidateError("candidate document has an invalid shape")
        if value["schema_version"] != SCHEMA_VERSION or value["kind"] != KIND:
            raise CandidateError("candidate schema or kind is unsupported")
        observations = value["observations"]
        context = value["context"]
        if not isinstance(observations, list) or not isinstance(context, list):
            raise CandidateError("candidate observations/context must be lists")
        context_items = []
        for item in context:
            if not isinstance(item, dict) or set(item) != {"key", "value"}:
                raise CandidateError("candidate context entry has an invalid shape")
            context_items.append((item["key"], item["value"]))
        return cls(
            operation_id=value["operation_id"],
            created_at=value["created_at"],
            observations=tuple(FileFingerprint.from_dict(item) for item in observations),
            context=tuple(context_items),
            artifact_b64=value["artifact_b64"],
            sidecar_b64=value["sidecar_b64"],
            artifact_sha256=value["artifact_sha256"],
            sidecar_sha256=value["sidecar_sha256"],
            plan_sha256=value["plan_sha256"],
        )


def revalidate_observations(
    candidate: ClientWhitelistCandidate,
    *,
    current_context: Mapping[str, str] | None = None,
) -> None:
    """Fail closed when any observed source file differs from the preview.

    Caller must already hold the globally agreed locks for every resource in
    the candidate. This helper intentionally acquires no locks itself.
    """
    if not isinstance(candidate, ClientWhitelistCandidate) or not candidate.verify_digest():
        raise CandidateError("cannot revalidate an invalid Client Whitelist candidate")
    if candidate.context:
        if current_context is None:
            raise CandidateError("candidate requires revalidation of its non-file resource context")
        normalized_context = tuple(sorted(current_context.items()))
        if normalized_context != candidate.context:
            changed = sorted(
                key for key in set(dict(candidate.context)) | set(current_context)
                if dict(candidate.context).get(key) != current_context.get(key)
            )
            raise CandidateError(
                "Client Whitelist candidate is stale: non-file resource context changed: "
                + ", ".join(changed)
            )
    elif current_context not in (None, {}):
        raise CandidateError("unexpected non-file context was supplied for this candidate")
    for expected in candidate.observations:
        current, _raw = observe_file(expected.resource_id, expected.path)
        if current != expected:
            raise CandidateError(
                f"Client Whitelist candidate is stale: input {expected.resource_id} changed after preview"
            )


def _read_private_candidate(path: Path) -> bytes:
    _reject_symlink_components(path)
    try:
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NONBLOCK", 0),
        )
    except OSError as exc:
        raise CandidateError(f"cannot open persisted candidate {path}: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise CandidateError("persisted candidate must be a private regular file with mode 0600")
        if info.st_uid != os.geteuid():
            raise CandidateError("persisted candidate must be owned by the current operator")
        if info.st_size <= 0 or info.st_size > MAX_CANDIDATE_BYTES:
            raise CandidateError("persisted candidate size is invalid")
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(descriptor, min(65536, MAX_CANDIDATE_BYTES + 1 - total))
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > MAX_CANDIDATE_BYTES:
                raise CandidateError("persisted candidate exceeds the size limit")
        raw = b"".join(chunks)
        after = os.fstat(descriptor)
        if (
            info.st_dev != after.st_dev
            or info.st_ino != after.st_ino
            or info.st_size != after.st_size
            or len(raw) != after.st_size
        ):
            raise CandidateError("persisted candidate changed while being read")
    finally:
        os.close(descriptor)
    try:
        current = path.stat(follow_symlinks=False)
    except OSError as exc:
        raise CandidateError(f"persisted candidate path changed while reading: {path}") from exc
    if (
        not stat.S_ISREG(current.st_mode)
        or current.st_dev != info.st_dev
        or current.st_ino != info.st_ino
        or stat.S_IMODE(current.st_mode) != 0o600
    ):
        raise CandidateError("persisted candidate path was replaced while reading")
    return raw


def persist_candidate(path: str | Path, candidate: ClientWhitelistCandidate) -> Path:
    """Persist a candidate once; never overwrite an existing operation record."""
    if not isinstance(candidate, ClientWhitelistCandidate) or not candidate.verify_digest():
        raise CandidateError("refusing to persist an invalid candidate")
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    parent = target.parent
    try:
        parent_info = parent.stat()
    except OSError as exc:
        raise CandidateError(f"candidate directory must already exist: {parent}") from exc
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or stat.S_IMODE(parent_info.st_mode) != 0o700
        or parent_info.st_uid != os.geteuid()
    ):
        raise CandidateError("candidate directory must be owned by the current operator with mode 0700")
    raw = _canonical(candidate.to_dict())
    if len(raw) > MAX_CANDIDATE_BYTES:
        raise CandidateError("serialized candidate exceeds the size limit")
    try:
        descriptor = os.open(
            target,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
    except FileExistsError as exc:
        raise CandidateError(f"candidate already exists; refusing to overwrite: {target}") from exc
    except OSError as exc:
        raise CandidateError(f"cannot create persisted candidate {target}: {exc}") from exc
    try:
        os.fchmod(descriptor, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise CandidateError("short write while persisting Client Whitelist candidate")
            view = view[written:]
        os.fsync(descriptor)
    except Exception:
        os.close(descriptor)
        try:
            target.unlink()
        except OSError:
            pass
        raise
    else:
        os.close(descriptor)
    directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    if load_candidate(target) != candidate:
        raise CandidateError(f"persisted candidate read-back mismatch: {target}")
    return target


def load_candidate(path: str | Path) -> ClientWhitelistCandidate:
    """Load and validate a previously persisted, immutable candidate."""
    target = Path(path).expanduser().absolute()
    _reject_symlink_components(target)
    try:
        parent_info = target.parent.stat()
    except OSError as exc:
        raise CandidateError(f"cannot inspect persisted candidate directory {target.parent}: {exc}") from exc
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or stat.S_IMODE(parent_info.st_mode) != 0o700
        or parent_info.st_uid != os.geteuid()
    ):
        raise CandidateError("persisted candidate directory must be owned by the current operator with mode 0700")
    raw = _read_private_candidate(target)
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise CandidateError("persisted Client Whitelist candidate is unreadable") from exc
    return ClientWhitelistCandidate.from_dict(document)


__all__ = [
    "CandidateError",
    "ClientWhitelistCandidate",
    "FileFingerprint",
    "load_candidate",
    "observe_file",
    "ordered_lock_lease",
    "ordered_directory_lease",
    "persist_candidate",
    "revalidate_observations",
]
