"""Root-owned, atomic persistence for the resource ownership ledger.

The store persists provenance only. It never discovers resources or authorizes
host mutations. The default trust boundary is root-owned runtime state.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .schema import OwnershipError, validate_ledger

DEFAULT_LEDGER_DIRECTORY = Path("/var/lib/server-deployment/ownership")
LEDGER_FILENAME = "ledger.json"
LOCK_FILENAME = ".ledger.lock"
MAX_LEDGER_BYTES = 8 * 1024 * 1024
OWNER_UID = 0


class LedgerStoreError(OwnershipError):
    """Raised when the ledger cannot be read or safely persisted."""


class LedgerNotFoundError(LedgerStoreError):
    """Raised when no initialized ledger exists."""


class LedgerConflictError(LedgerStoreError):
    """Raised when a compare-and-swap write sees a stale or unexpected ledger."""


def _object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LedgerStoreError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise LedgerStoreError(f"non-standard JSON constant is not allowed: {value}")


def _stat_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


class OwnershipLedgerStore:
    """Secure ledger store.

    The _owner_uid argument is an internal test seam. Production callers must
    use the default root owner. The directory must already exist; the store
    never creates or repairs its trust boundary implicitly.
    """

    def __init__(
        self,
        directory: str | os.PathLike[str] = DEFAULT_LEDGER_DIRECTORY,
        *,
        _owner_uid: int = OWNER_UID,
    ) -> None:
        raw_directory = Path(directory)
        if not raw_directory.is_absolute() or ".." in raw_directory.parts:
            raise LedgerStoreError("ledger directory must be absolute and must not contain parent traversal")
        self.directory = raw_directory
        self._owner_uid = _owner_uid

    @contextmanager
    def _open_directory(self) -> Iterator[int]:
        parts = self.directory.parts
        if not self.directory.is_absolute() or len(parts) < 2 or not parts[-1] or parts[-1] in {".", ".."}:
            raise LedgerStoreError("ledger directory path must be an absolute non-root path")

        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            current_fd = os.open("/", flags)
        except OSError as exc:
            raise LedgerStoreError(f"cannot open filesystem root: {exc}") from exc

        directory_fd = -1
        try:
            # Walk every component with openat + O_NOFOLLOW. A writable
            # ancestor would let another principal replace a later component.
            for index, part in enumerate(parts[1:-1], start=1):
                try:
                    next_fd = os.open(part, flags, dir_fd=current_fd)
                except OSError as exc:
                    raise LedgerStoreError(f"cannot safely open ledger path component {part}: {exc}") from exc
                component_stat = os.fstat(next_fd)
                if not stat.S_ISDIR(component_stat.st_mode):
                    os.close(next_fd)
                    raise LedgerStoreError(f"ledger path component {part} is not a directory")
                if stat.S_IMODE(component_stat.st_mode) & 0o022:
                    os.close(next_fd)
                    raise LedgerStoreError(f"ledger path component {part} is group/world writable")
                if index == len(parts) - 2 and component_stat.st_uid != self._owner_uid:
                    os.close(next_fd)
                    raise LedgerStoreError("ledger parent directory must be owned by the trusted owner")
                os.close(current_fd)
                current_fd = next_fd

            try:
                directory_fd = os.open(parts[-1], flags, dir_fd=current_fd)
            except OSError as exc:
                raise LedgerStoreError(f"cannot safely open ledger directory: {exc}") from exc
            directory_stat = os.fstat(directory_fd)
            if not stat.S_ISDIR(directory_stat.st_mode) or directory_stat.st_uid != self._owner_uid:
                raise LedgerStoreError("ledger directory must be owned by the trusted owner")
            if stat.S_IMODE(directory_stat.st_mode) & 0o077:
                raise LedgerStoreError("ledger directory permissions must deny group/other access")
            yield directory_fd
        finally:
            if directory_fd >= 0:
                os.close(directory_fd)
            os.close(current_fd)

    def _read_at(
        self, directory_fd: int, *, missing_ok: bool = False
    ) -> tuple[dict[str, Any], str, tuple[int, int, int, int, int]] | None:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(LEDGER_FILENAME, flags, dir_fd=directory_fd)
        except FileNotFoundError:
            if missing_ok:
                return None
            raise LedgerNotFoundError("ownership ledger is not initialized")
        except OSError as exc:
            raise LedgerStoreError(f"cannot safely open ownership ledger: {exc}") from exc

        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_uid != self._owner_uid or before.st_nlink != 1:
                raise LedgerStoreError("ledger must be a single-link regular file owned by the trusted owner")
            if stat.S_IMODE(before.st_mode) != 0o600:
                raise LedgerStoreError("ledger file permissions must be exactly 0600")
            if before.st_size > MAX_LEDGER_BYTES:
                raise LedgerStoreError("ownership ledger exceeds the 8 MiB size limit")

            with os.fdopen(fd, "rb", closefd=False) as handle:
                payload = handle.read(MAX_LEDGER_BYTES + 1)
            after = os.fstat(fd)
            if _stat_identity(before) != _stat_identity(after):
                raise LedgerStoreError("ownership ledger changed while it was being read")
        finally:
            os.close(fd)

        if len(payload) > MAX_LEDGER_BYTES:
            raise LedgerStoreError("ownership ledger exceeds the 8 MiB size limit")
        try:
            decoded = payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LedgerStoreError("ownership ledger must be UTF-8") from exc
        try:
            document = json.loads(
                decoded,
                object_pairs_hook=_object_without_duplicates,
                parse_constant=_reject_constant,
            )
        except json.JSONDecodeError as exc:
            raise LedgerStoreError(
                f"invalid ownership ledger JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
            ) from exc
        try:
            validate_ledger(document)
        except OwnershipError as exc:
            raise LedgerStoreError(f"ownership ledger schema validation failed: {exc}") from exc
        return document, hashlib.sha256(payload).hexdigest(), _stat_identity(after)

    @contextmanager
    def _locked_directory(self) -> Iterator[int]:
        with self._open_directory() as directory_fd:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            try:
                lock_fd = os.open(LOCK_FILENAME, flags, 0o600, dir_fd=directory_fd)
            except OSError as exc:
                raise LedgerStoreError(f"cannot safely open ownership ledger lock: {exc}") from exc
            try:
                lock_stat = os.fstat(lock_fd)
                if (
                    not stat.S_ISREG(lock_stat.st_mode)
                    or lock_stat.st_uid != self._owner_uid
                    or lock_stat.st_nlink != 1
                    or stat.S_IMODE(lock_stat.st_mode) & 0o077
                ):
                    raise LedgerStoreError("ownership ledger lock has unsafe type, owner, links or permissions")
                os.fchmod(lock_fd, 0o600)
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                yield directory_fd
            finally:
                os.close(lock_fd)

    def initialize(self) -> tuple[dict[str, Any], str]:
        """Explicitly create a new empty ledger for a clean installation.

        This is create-only. It never repairs or replaces an existing ledger,
        and callers must not use it as recovery for a missing ledger on an
        already-installed host.
        """
        document: dict[str, Any] = {
            "schema_version": 1,
            "installation_id": str(uuid.uuid4()),
            "resources": [],
        }
        digest = self.save(document, expected_digest=None)
        return document, digest

    def load(self) -> tuple[dict[str, Any], str]:
        """Return the validated document and its SHA-256 revision."""
        with self._open_directory() as directory_fd:
            result = self._read_at(directory_fd)
            assert result is not None
            document, digest, _identity = result
            return document, digest

    def save(self, document: Any, *, expected_digest: str | None) -> str:
        """Atomically save with compare-and-swap; None means create-only.

        Existing ledgers are never overwritten without the caller's current
        SHA-256 revision. This prevents lost updates between cooperating writers.
        """
        validate_ledger(document)
        payload = (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        if len(payload) > MAX_LEDGER_BYTES:
            raise LedgerStoreError("serialized ownership ledger exceeds the 8 MiB size limit")
        if expected_digest is not None and (
            not isinstance(expected_digest, str)
            or len(expected_digest) != 64
            or any(char not in "0123456789abcdef" for char in expected_digest)
        ):
            raise LedgerStoreError("expected_digest must be a lowercase SHA-256 hex digest or null")

        with self._locked_directory() as directory_fd:
            current = self._read_at(directory_fd, missing_ok=True)
            if expected_digest is None:
                if current is not None:
                    raise LedgerConflictError("ownership ledger already exists; create-only write refused")
            elif current is None or current[1] != expected_digest:
                raise LedgerConflictError("ownership ledger revision changed; reload before writing")

            temp_name = f".ledger.{secrets.token_hex(12)}.tmp"
            try:
                temp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                try:
                    temp_fd = os.open(temp_name, temp_flags, 0o600, dir_fd=directory_fd)
                except OSError as exc:
                    raise LedgerStoreError(f"cannot create temporary ownership ledger: {exc}") from exc

                try:
                    os.fchmod(temp_fd, 0o600)
                    with os.fdopen(temp_fd, "wb", closefd=False) as handle:
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
                except OSError as exc:
                    raise LedgerStoreError(f"cannot write temporary ownership ledger: {exc}") from exc
                finally:
                    os.close(temp_fd)

                current_after = self._read_at(directory_fd, missing_ok=True)
                if current is None:
                    if current_after is not None:
                        raise LedgerConflictError("ownership ledger appeared during create")
                elif current_after is None or current_after[2] != current[2]:
                    raise LedgerConflictError("ownership ledger changed during write")

                try:
                    os.replace(temp_name, LEDGER_FILENAME, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                    temp_name = ""
                    os.fsync(directory_fd)
                except OSError as exc:
                    raise LedgerStoreError(
                        f"ownership ledger replacement/durability failed; reload before retrying: {exc}"
                    ) from exc
            finally:
                if temp_name:
                    try:
                        os.unlink(temp_name, dir_fd=directory_fd)
                    except OSError:
                        pass

        return hashlib.sha256(payload).hexdigest()
