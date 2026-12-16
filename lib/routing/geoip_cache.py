#!/usr/bin/env python3
"""Isolated, journaled publication of the managed Xray GeoIP cache and provider config.

This module never activates an Xray runtime resource and never touches GeoSite or
Client Whitelist state. All writes are confined to the two targets in a preview plan.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time
from typing import Any, Callable

from routing.geoip_fs import GeoIPFilesystemError, GeoIPTransactionFS

from routing.geoip_provider import (
    DEFAULT_PROVIDER_FILE,
    DEFAULT_STATE_DIR,
    GeoIPProviderError,
    _BUILTIN_ASSETS,
    _MAX_DATABASE_BYTES,
    _RELEASE_RE,
    _SHA256_RE,
    _canonical_plan_digest,
    _validate_release_asset_url,
    inspect_geoip_database,
    validate_provider_document,
    validate_selected_tags,
    XRAY_RULES_REPOSITORY,
)

DEFAULT_CACHE_FILE = DEFAULT_STATE_DIR / "routing" / "cache" / "geoip.dat"
DEFAULT_TRANSACTION_DIR = DEFAULT_STATE_DIR / "routing" / "geoip-transactions"
_ABSENT = "absent"
_MAX_JOURNAL_BYTES = 64 * 1024
_ORPHAN_MIN_AGE_SECONDS = 24 * 60 * 60
_MAX_ORPHANS_PER_DIRECTORY = 128
_MAX_DIRECTORY_ENTRIES_SCANNED = 4096
_PHASES = {"PREPARED", "APPLYING", "COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}


class GeoIPTransactionError(GeoIPProviderError):
    """GeoIP cache publication failed or requires operator recovery."""


class GeoIPRecoveryRequired(GeoIPTransactionError):
    """A GeoIP transaction cannot be safely completed or rolled back."""


def _digest(raw: bytes | None) -> str:
    return _ABSENT if raw is None else hashlib.sha256(raw).hexdigest()


def _plan_digest(value: Any) -> str:
    return _ABSENT if value is None else value


def _tx_write_stage(
    fs: GeoIPTransactionFS, directory: str, target_name: str,
    raw: bytes, operation_id: str, suffix: str,
) -> str:
    """Create and durably stage a private transaction file relative to pinned FDs."""
    if suffix not in {"stage", "journal", "restore"}:
        raise GeoIPTransactionError("Unsupported GeoIP transaction stage type")
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise GeoIPTransactionError("Invalid GeoIP transaction operation ID")
    stage_name = f".{target_name}.{operation_id}.{suffix}.{secrets.token_hex(4)}"
    fs.write_exclusive(directory, stage_name, raw, 0o600)
    # The stage entry must be durable before a journal can refer to it.
    try:
        fs.fsync_directory(directory)
    except Exception:
        # No journal can refer to this stage yet. Remove it when possible; if
        # cleanup itself fails, the private orphan remains inert and bounded
        # orphan cleanup can reclaim it after the grace period.
        try:
            fs.unlink(directory, stage_name, missing_ok=True)
            fs.fsync_directory(directory)
        except OSError:
            pass
        raise
    return stage_name


def _tx_write_backup(
    fs: GeoIPTransactionFS, directory: str, target_name: str,
    raw: bytes, operation_id: str, *, expected_digest: str,
) -> str:
    """Publish and verify a deterministic rollback backup through pinned FDs."""
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise GeoIPTransactionError("Invalid GeoIP transaction operation ID")
    if _digest(raw) != expected_digest or expected_digest == _ABSENT:
        raise GeoIPTransactionError("GeoIP rollback backup source digest is invalid")
    backup_name = f".{target_name}.{operation_id}.backup"
    try:
        fs.stat(directory, backup_name)
    except FileNotFoundError:
        pass
    else:
        raise GeoIPRecoveryRequired(f"GeoIP rollback backup already exists: {backup_name}")
    stage_name = _tx_write_stage(
        fs, directory, target_name, raw, operation_id, "stage",
    )
    try:
        fs.replace(directory, stage_name, directory, backup_name)
        fs.fsync_directory(directory)
        saved = fs.read_regular(
            directory, backup_name, limit=max(len(raw), 1),
            label="GeoIP rollback backup", require_private=True,
        )
        if saved is None or _digest(saved) != expected_digest:
            raise GeoIPRecoveryRequired(
                f"GeoIP rollback backup verification failed: {backup_name}"
            )
    except Exception:
        # Preserve a backup if publication may have happened. Only the
        # unreferenced random stage is safe to remove here.
        try:
            fs.unlink(directory, stage_name, missing_ok=True)
            fs.fsync_directory(directory)
        except OSError:
            pass
        raise
    return backup_name


def _tx_restore(
    fs: GeoIPTransactionFS, directory: str, target_name: str,
    entry: dict[str, Any], *, limit: int,
) -> None:
    """Restore one target from a verified backup, or restore its absent state."""
    before = entry.get("before_sha256")
    if before == _ABSENT:
        try:
            fs.unlink(directory, target_name, missing_ok=True)
            fs.fsync_directory(directory)
        except OSError as exc:
            raise GeoIPRecoveryRequired(
                f"Cannot remove GeoIP target during rollback: {target_name}"
            ) from exc
    else:
        backup_name = entry.get("backup_name")
        # Journal entries do not carry operation_id; validate the strict
        # deterministic basename shape without accepting path components.
        if (
            not isinstance(backup_name, str)
            or not re.fullmatch(rf"\.{re.escape(target_name)}\.[0-9a-f]{{32}}\.backup", backup_name)
        ):
            raise GeoIPRecoveryRequired(
                f"GeoIP rollback backup name is invalid: {target_name}"
            )
        raw = fs.read_regular(
            directory, backup_name, limit=limit,
            label="GeoIP rollback backup", require_private=True,
        )
        if raw is None or _digest(raw) != before:
            raise GeoIPRecoveryRequired(
                f"GeoIP rollback backup verification failed: {backup_name}"
            )
        operation_id = backup_name.split(".")[-2]
        stage_name = _tx_write_stage(
            fs, directory, target_name, raw, operation_id, "restore",
        )
        try:
            fs.replace(directory, stage_name, directory, target_name)
            fs.fsync_file(directory, target_name)
            fs.fsync_directory(directory)
        except Exception:
            # Keep the stage as recovery evidence if publication is uncertain.
            raise
        restored = fs.read_regular(
            directory, target_name, limit=limit,
            label="GeoIP restored target",
        )
        if restored is None or _digest(restored) != before:
            raise GeoIPRecoveryRequired(
                f"GeoIP rollback read-back failed: {target_name}"
            )
    if before == _ABSENT:
        remaining = fs.read_regular(
            directory, target_name, limit=limit,
            label="GeoIP rollback target",
        )
        if remaining is not None:
            raise GeoIPRecoveryRequired(
                f"GeoIP rollback read-back failed: {target_name}"
            )


def _tx_cleanup_resource(
    fs: GeoIPTransactionFS, directory: str, target_name: str,
    resource_name: str, *, kinds: tuple[str, ...] = ("backup", "stage", "restore"),
) -> bool:
    """Remove one owned transaction artifact through a pinned directory FD."""
    allowed = {"backup", "stage", "restore"}
    if not kinds or any(kind not in allowed for kind in kinds):
        raise GeoIPTransactionError("Unsupported GeoIP transaction cleanup type")
    patterns = []
    for kind in kinds:
        if kind == "backup":
            patterns.append(rf"\.{re.escape(target_name)}\.[0-9a-f]{{32}}\.backup")
        else:
            patterns.append(rf"\.{re.escape(target_name)}\.[0-9a-f]{{32}}\.{kind}\.[a-z0-9_]{{8}}")
    if not any(re.fullmatch(pattern, resource_name) for pattern in patterns):
        raise GeoIPRecoveryRequired(
            f"GeoIP transaction cleanup rejected an unsafe resource name: {resource_name}"
        )
    try:
        info = fs.stat(directory, resource_name)
    except FileNotFoundError:
        return False
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        raise GeoIPRecoveryRequired(
            f"GeoIP transaction cleanup resource must be owned, single-link and private: {resource_name}"
        )
    fs.unlink(directory, resource_name)
    fs.fsync_directory(directory)
    return True


def _tx_write_journal(fs: GeoIPTransactionFS, document: dict[str, Any]) -> None:
    """Atomically publish a journal using only the pinned transaction directory."""
    raw = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    if len(raw) > _MAX_JOURNAL_BYTES:
        raise GeoIPRecoveryRequired("GeoIP transaction journal exceeds its size limit")
    operation_id = document.get("operation_id")
    if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise GeoIPRecoveryRequired("GeoIP transaction journal has an invalid operation ID")
    journal_name = "geoip-cache.transaction.json"
    stage_name = _tx_write_stage(
        fs, "geoip-transactions", journal_name, raw, operation_id, "journal",
    )
    # If replace fails while the stage still exists, the rename did not
    # publish and the stage is safe to remove. If it disappeared, publication
    # may have happened; the caller must inspect the journal through this same
    # pinned context and preserve transaction evidence whenever uncertain.
    try:
        fs.replace("geoip-transactions", stage_name, "geoip-transactions", journal_name)
    except Exception:
        # If rename did not happen, the stage is provably unreferenced and can
        # be removed. If it disappeared, publication may have happened; retain
        # the journal state for the caller's same-context uncertainty check.
        try:
            fs.stat("geoip-transactions", stage_name)
        except FileNotFoundError:
            pass
        else:
            try:
                fs.unlink("geoip-transactions", stage_name)
                fs.fsync_directory("geoip-transactions")
            except OSError:
                pass
        raise
    fs.fsync_file("geoip-transactions", journal_name)
    fs.fsync_directory("geoip-transactions")


def _tx_cleanup_journal(fs: GeoIPTransactionFS) -> bool:
    """Remove the validated transaction journal after all referenced resources."""
    name = "geoip-cache.transaction.json"
    try:
        info = fs.stat("geoip-transactions", name)
    except FileNotFoundError:
        return False
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        raise GeoIPRecoveryRequired(
            "GeoIP transaction journal must be owned, single-link and private"
        )
    fs.unlink("geoip-transactions", name)
    fs.fsync_directory("geoip-transactions")
    return True


def _tx_cleanup(fs: GeoIPTransactionFS, document: dict[str, Any]) -> None:
    """Delete transaction resources first and the journal last."""
    operation_id = document["operation_id"]
    for key, directory, target_name in (
        ("config", "sources", "geoip-provider.yaml"),
        ("artifact", "cache", "geoip.dat"),
    ):
        entry = document[key]
        for field in ("stage_name", "backup_name"):
            name = entry.get(field)
            if name:
                _tx_cleanup_resource(
                    fs, directory, target_name, name,
                    kinds=("stage", "backup"),
                )
        restore_pattern = re.compile(
            rf"\.{re.escape(target_name)}\.{operation_id}\.restore\.[a-z0-9_]{{8}}"
        )
        for name in fs.list_names(directory):
            if restore_pattern.fullmatch(name):
                _tx_cleanup_resource(
                    fs, directory, target_name, name, kinds=("restore",),
                )
    # Journal replacement stages are unreferenced once the terminal phase is durable.
    journal_pattern = re.compile(
        rf"\.geoip-cache\.transaction\.json\.{operation_id}\.journal\.[a-z0-9_]{{8}}"
    )
    for name in fs.list_names("geoip-transactions"):
        if journal_pattern.fullmatch(name):
            _tx_cleanup_resource(
                fs, "geoip-transactions", "geoip-cache.transaction.json",
                name, kinds=("stage",),
            )
    _tx_cleanup_journal(fs)


def _tx_recover_locked(
    fs: GeoIPTransactionFS, config: Path, artifact: Path,
) -> None:
    """Reconcile a GeoIP transaction without resolving managed pathnames."""
    journal = Path(fs.state_root) / "routing" / "geoip-transactions" / "geoip-cache.transaction.json"
    document = _journal_read(journal, config, artifact, fs=fs)
    if document is None:
        return
    phase = document["phase"]
    limits = {"config": 64 * 1024, "artifact": _MAX_DATABASE_BYTES}
    targets = {"config": ("sources", "geoip-provider.yaml"), "artifact": ("cache", "geoip.dat")}

    def pair_matches(field: str) -> bool:
        return all(
            _tx_matches(
                fs, targets[key][0], targets[key][1],
                document[key][field], limit=limits[key],
            )
            for key in ("config", "artifact")
        )

    def finish_cleanup() -> None:
        try:
            _tx_cleanup(fs, document)
        except Exception as exc:
            raise GeoIPRecoveryRequired(
                f"GeoIP transaction state is verified; descriptor-relative cleanup remains pending at {journal}"
            ) from exc

    if phase == "COMMITTED":
        if not pair_matches("after_sha256"):
            raise GeoIPRecoveryRequired(
                f"GeoIP COMMITTED targets do not match the journal; preserve journal and backups at {journal}"
            )
        finish_cleanup()
        return
    if phase == "ROLLED_BACK":
        if not pair_matches("before_sha256"):
            raise GeoIPRecoveryRequired(
                f"GeoIP ROLLED_BACK targets do not match the journal; preserve journal and backups at {journal}"
            )
        finish_cleanup()
        return
    if phase == "PREPARED":
        if not pair_matches("before_sha256"):
            raise GeoIPRecoveryRequired(
                f"GeoIP PREPARED targets changed before publication; preserve journal and backups at {journal}"
            )
        finish_cleanup()
        return
    if phase not in {"APPLYING", "RECOVERY_REQUIRED"}:
        raise GeoIPRecoveryRequired(
            f"Unsupported GeoIP recovery phase {phase!r}; preserve journal at {journal}"
        )

    try:
        for key in ("config", "artifact"):
            directory, target_name = targets[key]
            _tx_restore(
                fs, directory, target_name, document[key], limit=limits[key],
            )
        if not pair_matches("before_sha256"):
            raise GeoIPRecoveryRequired("GeoIP descriptor-relative rollback verification failed")
        document["phase"] = "ROLLED_BACK"
        _tx_write_journal(fs, document)
    except GeoIPRecoveryRequired:
        raise
    except Exception as exc:
        # Keep the original journal and every remaining backup as recovery evidence.
        try:
            document["phase"] = "RECOVERY_REQUIRED"
            _tx_write_journal(fs, document)
        except Exception:
            pass
        raise GeoIPRecoveryRequired(
            f"GeoIP descriptor-relative recovery is incomplete ({exc}); preserve journal and backups at {journal}"
        ) from exc

    # Once ROLLED_BACK is durable, cleanup failure must not downgrade the phase:
    # some backups may already have been removed, so retry must only clean up.
    finish_cleanup()


def _fsync_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _check_path(path: Path, *, label: str) -> None:
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise GeoIPTransactionError(f"Symlink in {label} path: {component}")
        if component == path and not stat.S_ISREG(info.st_mode) and not stat.S_ISDIR(info.st_mode):
            raise GeoIPTransactionError(f"{label} path is not a regular file or directory: {component}")


def _read_regular(
    path: Path, *, limit: int, label: str, require_private: bool = False,
) -> bytes | None:
    _check_path(path, label=label)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise GeoIPTransactionError(f"Cannot open {label}: {path}: {exc}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size < 0 or info.st_size > limit:
            raise GeoIPTransactionError(f"{label} is not a bounded regular file: {path}")
        if require_private and (
            info.st_uid != os.geteuid()
            or info.st_nlink != 1
            or info.st_mode & 0o077
        ):
            raise GeoIPRecoveryRequired(
                f"{label} must be owned by the effective user, single-link and private: {path}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, min(1024 * 1024, limit + 1 - total))
            if not block:
                break
            total += len(block)
            if total > limit:
                raise GeoIPTransactionError(f"{label} exceeds its size limit: {path}")
            chunks.append(block)
        if total != info.st_size:
            raise GeoIPTransactionError(f"{label} changed while being read: {path}")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _write_stage(target: Path, raw: bytes, operation_id: str, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix=f".{target.name}.{operation_id}.{suffix}.", dir=str(target.parent))
    stage = Path(name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return stage
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            stage.unlink()
        except OSError:
            pass
        raise


def _write_journal(path: Path, document: dict[str, Any]) -> None:
    raw = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(raw) > _MAX_JOURNAL_BYTES:
        raise GeoIPRecoveryRequired("GeoIP transaction journal exceeds its size limit")
    stage = _write_stage(path, raw, document["operation_id"], "journal")
    try:
        os.replace(stage, path)
        os.chmod(path, 0o600)
        _fsync_file(path)
        _fsync_dir(path.parent)
    finally:
        try:
            stage.unlink()
        except FileNotFoundError:
            pass


def _journal_read(
    path: Path, config: Path, artifact: Path, *,
    fs: GeoIPTransactionFS | None = None,
) -> dict[str, Any] | None:
    """Read and validate the journal; when fs is supplied, never resolve its pathname."""
    if fs is None:
        raw = _read_regular(path, limit=_MAX_JOURNAL_BYTES, label="GeoIP transaction journal", require_private=True)
    else:
        try:
            raw = fs.read_regular(
                "geoip-transactions", path.name, limit=_MAX_JOURNAL_BYTES,
                label="GeoIP transaction journal", require_private=True,
            )
        except GeoIPFilesystemError as exc:
            raise GeoIPRecoveryRequired(
                f"GeoIP transaction journal is not safe: {exc}: {path}"
            ) from exc
    if raw is None:
        return None
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GeoIPRecoveryRequired(f"GeoIP transaction journal is unreadable: {path}") from exc
    top_keys = {
        "schema_version", "kind", "operation_id", "phase",
        "config_path", "artifact_path", "config", "artifact",
    }
    phase = doc.get("phase") if isinstance(doc, dict) else None
    if (
        not isinstance(doc, dict)
        or set(doc) != top_keys
        or type(doc.get("schema_version")) is not int
        or doc.get("schema_version") != 1
        or doc.get("kind") != "server-deployment-geoip-cache-transaction"
        or not isinstance(phase, str)
        or phase not in _PHASES
        or doc.get("config_path") != str(config)
        or doc.get("artifact_path") != str(artifact)
    ):
        raise GeoIPRecoveryRequired(f"GeoIP transaction journal has invalid schema, phase or target: {path}")
    op = doc.get("operation_id")
    if not isinstance(op, str) or len(op) != 32 or any(ch not in "0123456789abcdef" for ch in op):
        raise GeoIPRecoveryRequired(f"GeoIP transaction journal has an invalid operation ID: {path}")
    for key, target in (("config", config), ("artifact", artifact)):
        entry = doc.get(key)
        if not isinstance(entry, dict) or set(entry) != {
            "before_sha256", "after_sha256", "backup_name", "stage_name",
        }:
            raise GeoIPRecoveryRequired(f"GeoIP transaction journal has invalid {key} fields: {path}")
        for field in ("before_sha256", "after_sha256"):
            value = entry.get(field)
            if not isinstance(value, str) or (value != _ABSENT and not _SHA256_RE.fullmatch(value)):
                raise GeoIPRecoveryRequired(f"GeoIP transaction journal has an invalid digest: {path}")
        backup_name = entry.get("backup_name")
        expected_backup = None if entry["before_sha256"] == _ABSENT else f".{target.name}.{op}.backup"
        if backup_name != expected_backup:
            raise GeoIPRecoveryRequired(f"GeoIP transaction journal has an inconsistent backup name: {path}")
        stage_name = entry.get("stage_name")
        if stage_name is not None and (
            not isinstance(stage_name, str)
            or not re.fullmatch(rf"\.{re.escape(target.name)}\.{op}\.stage\.[a-z0-9_]{{8}}", stage_name)
        ):
            raise GeoIPRecoveryRequired(f"GeoIP transaction journal has an unsafe stage name: {path}")
    stage_names = (doc["config"]["stage_name"], doc["artifact"]["stage_name"])
    if phase == "PREPARED" and any(name is None for name in stage_names):
        raise GeoIPRecoveryRequired(f"GeoIP PREPARED journal must retain both staged candidates: {path}")
    if phase == "COMMITTED" and any(name is not None for name in stage_names):
        raise GeoIPRecoveryRequired(f"GeoIP COMMITTED journal cannot retain unpublished stage names: {path}")
    return doc


def _matches(path: Path, expected: str, *, limit: int) -> bool:
    return _digest(_read_regular(path, limit=limit, label="GeoIP transaction target")) == expected


def _tx_matches(
    fs: GeoIPTransactionFS, directory: str, target_name: str,
    expected: str, *, limit: int,
) -> bool:
    """Compare a managed target through its pinned directory descriptor."""
    raw = fs.read_regular(
        directory, target_name, limit=limit,
        label="GeoIP transaction target",
    )
    return _digest(raw) == expected


def _restore(target: Path, entry: dict[str, Any], *, limit: int) -> None:
    before = entry["before_sha256"]
    if before == _ABSENT:
        _check_path(target, label="GeoIP rollback target")
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        _fsync_dir(target.parent)
    else:
        backup_name = entry.get("backup_name")
        if not backup_name:
            raise GeoIPRecoveryRequired(f"GeoIP rollback backup is missing: {target}")
        backup = target.parent / backup_name
        raw = _read_regular(backup, limit=limit, label="GeoIP rollback backup", require_private=True)
        if raw is None or _digest(raw) != before:
            raise GeoIPRecoveryRequired(f"GeoIP rollback backup verification failed: {backup}")
        stage = _write_stage(target, raw, secrets.token_hex(16), "restore")
        try:
            os.replace(stage, target)
            os.chmod(target, 0o600)
            _fsync_file(target)
            _fsync_dir(target.parent)
        finally:
            try:
                stage.unlink()
            except FileNotFoundError:
                pass
    if not _matches(target, before, limit=limit):
        raise GeoIPRecoveryRequired(f"GeoIP rollback read-back failed: {target}")


def _discard_unjournaled(entries: dict[str, dict[str, Any]], config: Path, artifact: Path) -> None:
    """Remove staged/backup files when targets were never journaled or replaced."""
    for key, target in (("config", config), ("artifact", artifact)):
        entry = entries.get(key, {})
        for field in ("stage_name", "backup_name"):
            name = entry.get(field)
            if not name:
                continue
            candidate = target.parent / name
            _check_path(candidate, label="GeoIP unjournaled staging cleanup")
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
        _fsync_dir(target.parent)


def _cleanup_orphaned_stages(config: Path, artifact: Path, *, now: float | None = None) -> int:
    """Prune only old, private, single-link transaction temps when no journal exists.

    A 24-hour grace period avoids racing external maintenance and makes this a
    bounded leak-prevention mechanism, not a general-purpose temp-file cleaner.
    """
    cutoff = (time.time() if now is None else now) - _ORPHAN_MIN_AGE_SECONDS
    removed = 0
    for target in (config, artifact):
        pattern = re.compile(
            rf"\.{re.escape(target.name)}\.[0-9a-f]{{32}}\.(?:backup|stage|restore)(?:\.[A-Za-z0-9_-]+)?"
        )
        try:
            entries = os.scandir(target.parent)
        except FileNotFoundError:
            continue
        inspected = 0
        scanned = 0
        changed = False
        try:
            for entry in entries:
                if scanned >= _MAX_DIRECTORY_ENTRIES_SCANNED or inspected >= _MAX_ORPHANS_PER_DIRECTORY:
                    break
                scanned += 1
                if not pattern.fullmatch(entry.name):
                    continue
                inspected += 1
                try:
                    info = entry.stat(follow_symlinks=False)
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_uid != os.geteuid()
                        or info.st_nlink != 1
                        or info.st_mtime > cutoff
                        or info.st_mode & 0o077
                    ):
                        continue
                    os.unlink(entry.path)
                    removed += 1
                    changed = True
                except FileNotFoundError:
                    continue
                except OSError:
                    continue
        finally:
            entries.close()
        if changed:
            _fsync_dir(target.parent)
    return removed


def _cleanup(journal: Path, doc: dict[str, Any], config: Path, artifact: Path) -> None:
    for key, target in (("config", config), ("artifact", artifact)):
        for field in ("backup_name", "stage_name"):
            name = doc[key].get(field)
            if name:
                candidate = target.parent / name
                _check_path(candidate, label="GeoIP transaction cleanup")
                try:
                    candidate.unlink()
                except FileNotFoundError:
                    pass
                _fsync_dir(target.parent)
    try:
        journal.unlink()
    except FileNotFoundError:
        pass
    _fsync_dir(journal.parent)


def _recover_locked(config: Path, artifact: Path, journal: Path) -> None:
    doc = _journal_read(journal, config, artifact)
    if doc is None:
        return
    try:
        if doc["phase"] == "COMMITTED" and _matches(config, doc["config"]["after_sha256"], limit=64 * 1024) and _matches(artifact, doc["artifact"]["after_sha256"], limit=_MAX_DATABASE_BYTES):
            try:
                _cleanup(journal, doc, config, artifact)
            except Exception as exc:
                raise GeoIPRecoveryRequired(f"GeoIP pair is committed; cleanup remains pending at {journal}") from exc
            return
        if _matches(config, doc["config"]["before_sha256"], limit=64 * 1024) and _matches(artifact, doc["artifact"]["before_sha256"], limit=_MAX_DATABASE_BYTES):
            doc["phase"] = "ROLLED_BACK"
            _write_journal(journal, doc)
            _cleanup(journal, doc, config, artifact)
            return
        _restore(config, doc["config"], limit=64 * 1024)
        _restore(artifact, doc["artifact"], limit=_MAX_DATABASE_BYTES)
        doc["phase"] = "ROLLED_BACK"
        _write_journal(journal, doc)
        _cleanup(journal, doc, config, artifact)
    except GeoIPRecoveryRequired:
        raise
    except Exception as exc:
        try:
            doc["phase"] = "RECOVERY_REQUIRED"
            _write_journal(journal, doc)
        except Exception:
            pass
        raise GeoIPRecoveryRequired(f"GeoIP transaction requires manual recovery; preserve journal and backups at {journal}") from exc


def _lock(transaction_dir: Path) -> int:
    _check_path(transaction_dir, label="GeoIP transaction directory")
    transaction_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(transaction_dir, 0o700)
    lock_path = transaction_dir / "geoip-cache.lock"
    _check_path(lock_path, label="GeoIP transaction lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        os.close(fd)
        raise GeoIPTransactionError(
            "GeoIP transaction lock must be owned by the effective user, single-link and private"
        )
    os.fchmod(fd, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _validate_layout(config: Path, artifact: Path, transaction_dir: Path) -> Path:
    if (
        config.name != "geoip-provider.yaml"
        or config.parent.name != "sources"
        or config.parent.parent.name != "routing"
        or artifact.name != "geoip.dat"
        or artifact.parent.name != "cache"
        or artifact.parent.parent.name != "routing"
    ):
        raise GeoIPTransactionError("GeoIP targets must use routing/sources/geoip-provider.yaml and routing/cache/geoip.dat")
    config_root = config.parents[2]
    artifact_root = artifact.parents[2]
    if config_root != artifact_root:
        raise GeoIPTransactionError("GeoIP config and cache must belong to the same private state directory")
    expected_transaction_dir = config_root / "routing" / "geoip-transactions"
    if transaction_dir != expected_transaction_dir:
        raise GeoIPTransactionError("GeoIP transaction journal/lock must use routing/geoip-transactions under the same state directory")
    for component in (config_root, config_root / "routing", config.parent, artifact.parent, transaction_dir):
        _check_path(component, label="GeoIP private state")
        component.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(component, 0o700)
    return config_root


def _targets(plan: dict[str, Any], config_path: str | Path | None, artifact_path: str | Path | None, transaction_dir: Path) -> tuple[Path, Path]:
    config = Path(config_path or plan.get("config_path") or DEFAULT_PROVIDER_FILE).expanduser().absolute()
    artifact = Path(artifact_path or plan.get("artifact_path") or DEFAULT_CACHE_FILE).expanduser().absolute()
    if str(config) != plan.get("config_path") or str(artifact) != plan.get("artifact_path"):
        raise GeoIPTransactionError("GeoIP apply paths differ from the preview plan; rebuild the plan")
    if config == artifact or config in artifact.parents or artifact in config.parents:
        raise GeoIPTransactionError("GeoIP provider config and cache artifact paths overlap")
    _validate_layout(config, artifact, transaction_dir)
    _check_path(config, label="GeoIP config")
    _check_path(artifact, label="GeoIP cache")
    config_info = config.lstat() if config.exists() else None
    artifact_info = artifact.lstat() if artifact.exists() else None
    if config_info and artifact_info and (config_info.st_dev, config_info.st_ino) == (artifact_info.st_dev, artifact_info.st_ino):
        raise GeoIPTransactionError("GeoIP config and cache artifact are hard-link aliases")
    return config, artifact


def _tx_discard_unjournaled(
    fs: GeoIPTransactionFS,
    entries: dict[str, dict[str, Any]],
) -> None:
    """Remove only known transaction resources before a journal is published."""
    for key, directory, target_name in (
        ("config", "sources", "geoip-provider.yaml"),
        ("artifact", "cache", "geoip.dat"),
    ):
        entry = entries.get(key, {})
        for field, kind in (("stage_name", "stage"), ("backup_name", "backup")):
            name = entry.get(field)
            if name:
                _tx_cleanup_resource(
                    fs, directory, target_name, name, kinds=(kind,),
                )


def apply_geoip_preview_plan(
    plan: dict[str, Any],
    discovery: dict[str, Any],
    raw: bytes,
    *,
    config_path: str | Path | None = None,
    artifact_path: str | Path | None = None,
    transaction_dir: str | Path = DEFAULT_TRANSACTION_DIR,
    fault_hook: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Publish a verified GeoIP config/cache pair through one pinned FD context."""
    if (
        not isinstance(plan, dict)
        or plan.get("schema_version") != 1
        or plan.get("operation") != "geoip.provider.preview"
        or plan.get("plan_sha256") != _canonical_plan_digest(plan)
    ):
        raise GeoIPTransactionError("GeoIP preview plan is invalid")

    config = Path(config_path or plan.get("config_path") or DEFAULT_PROVIDER_FILE).expanduser().absolute()
    artifact = Path(artifact_path or plan.get("artifact_path") or DEFAULT_CACHE_FILE).expanduser().absolute()
    if str(config) != plan.get("config_path") or str(artifact) != plan.get("artifact_path"):
        raise GeoIPTransactionError("GeoIP apply paths differ from the preview plan; rebuild the plan")
    state_root, config, artifact, tx_dir = _tx_layout_paths(
        config, artifact, transaction_dir,
    )
    journal = tx_dir / "geoip-cache.transaction.json"

    try:
        with GeoIPTransactionFS(state_root, create=True) as fs:
            try:
                lock_fd = fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
            except GeoIPFilesystemError as exc:
                raise GeoIPTransactionError(
                    f"Cannot safely acquire GeoIP transaction lock: {exc}"
                ) from exc
            try:
                _tx_validate_targets(fs)
                _tx_recover_locked(fs, config, artifact)
                removed_orphans = _tx_cleanup_orphaned_stages(fs)
                # Retain the recovery count only for diagnostics; apply's public
                # result remains backward-compatible.
                _ = removed_orphans

                if not isinstance(discovery, dict) or discovery.get("provider_id") != "xray-rules-dat":
                    raise GeoIPTransactionError("GeoIP apply requires verified Xray release metadata")
                release = discovery.get("release")
                edition = discovery.get("edition")
                asset = _BUILTIN_ASSETS.get(edition)
                if (
                    not isinstance(release, str)
                    or not _RELEASE_RE.fullmatch(release)
                    or asset != plan.get("asset")
                    or discovery.get("asset") != asset
                ):
                    raise GeoIPTransactionError("GeoIP apply release identity differs from the preview plan")
                asset_url = _validate_release_asset_url(discovery.get("asset_url"), release, asset)
                checksum_url = _validate_release_asset_url(
                    discovery.get("checksum_url"), release, asset + ".sha256sum",
                )
                inspection = inspect_geoip_database(raw)
                if (
                    discovery.get("repository") != XRAY_RULES_REPOSITORY
                    or asset_url != plan.get("asset_url")
                    or checksum_url != plan.get("checksum_url")
                    or release != plan.get("release")
                    or edition != plan.get("edition")
                    or len(raw) != plan.get("size_bytes")
                    or inspection["sha256"] != plan.get("sha256")
                    or inspection["sha256"] != discovery.get("sha256")
                    or inspection["tags"] != plan.get("available_tags")
                    or inspection["entry_count"] != plan.get("entry_count")
                ):
                    raise GeoIPTransactionError(
                        "GeoIP release metadata or binary bytes differ from the preview plan"
                    )
                selected = validate_selected_tags(plan.get("selected_tags"), inspection["tags"])
                import yaml
                provider_document = validate_provider_document({
                    "schema_version": 1,
                    "provider_id": "xray-rules-dat",
                    "repository": XRAY_RULES_REPOSITORY,
                    "release": release,
                    "edition": edition,
                    "asset": asset,
                    "sha256": inspection["sha256"],
                    "tags": selected,
                })
                config_raw = yaml.safe_dump(
                    provider_document, allow_unicode=True, sort_keys=False,
                ).encode("utf-8")
                if hashlib.sha256(config_raw).hexdigest() != plan.get("candidate_config_sha256"):
                    raise GeoIPTransactionError(
                        "Candidate GeoIP provider config differs from the preview plan"
                    )

                old_config = fs.read_regular(
                    "sources", "geoip-provider.yaml", limit=64 * 1024,
                    label="GeoIP provider config",
                )
                old_artifact = fs.read_regular(
                    "cache", "geoip.dat", limit=_MAX_DATABASE_BYTES,
                    label="GeoIP cache artifact",
                )
                if old_config is not None:
                    config_info = fs.stat("sources", "geoip-provider.yaml")
                    if (
                        not stat.S_ISREG(config_info.st_mode)
                        or stat.S_IMODE(config_info.st_mode) != 0o600
                        or not old_config
                    ):
                        raise GeoIPTransactionError(
                            "GeoIP provider config must be a non-empty regular file with mode 0600"
                        )
                    try:
                        import yaml
                        existing_document = yaml.safe_load(old_config.decode("utf-8"))
                    except Exception as exc:
                        raise GeoIPTransactionError(
                            f"Cannot parse GeoIP provider config: {exc}"
                        ) from exc
                    validate_provider_document(existing_document)
                if (
                    _digest(old_config) != _plan_digest(plan.get("current_config_sha256"))
                    or _digest(old_artifact) != _plan_digest(plan.get("current_artifact_sha256"))
                ):
                    raise GeoIPTransactionError(
                        "GeoIP config or cache changed after preview; rebuild the plan"
                    )

                operation_id = secrets.token_hex(16)
                entries: dict[str, dict[str, Any]] = {}
                try:
                    for key, directory, target_name, old, candidate in (
                        ("config", "sources", "geoip-provider.yaml", old_config, config_raw),
                        ("artifact", "cache", "geoip.dat", old_artifact, raw),
                    ):
                        backup_name = (
                            f".{target_name}.{operation_id}.backup" if old is not None else None
                        )
                        entries[key] = {
                            "before_sha256": _digest(old),
                            "after_sha256": _digest(candidate),
                            "backup_name": backup_name,
                            "stage_name": None,
                        }
                        if old is not None:
                            _tx_write_backup(
                                fs, directory, target_name, old, operation_id,
                                expected_digest=_digest(old),
                            )
                        stage_name = _tx_write_stage(
                            fs, directory, target_name, candidate, operation_id, "stage",
                        )
                        entries[key]["stage_name"] = stage_name
                        if fault_hook:
                            fault_hook(f"{key}_staged")
                except Exception:
                    try:
                        _tx_discard_unjournaled(fs, entries)
                    except Exception as cleanup_exc:
                        raise GeoIPRecoveryRequired(
                            "GeoIP targets were not changed, but descriptor-relative staging cleanup is incomplete"
                        ) from cleanup_exc
                    raise

                # Re-read both targets after staging to detect non-cooperating writers.
                try:
                    current_config = fs.read_regular(
                        "sources", "geoip-provider.yaml", limit=64 * 1024,
                        label="GeoIP provider config",
                    )
                    current_artifact = fs.read_regular(
                        "cache", "geoip.dat", limit=_MAX_DATABASE_BYTES,
                        label="GeoIP cache artifact",
                    )
                    if (
                        _digest(current_config) != entries["config"]["before_sha256"]
                        or _digest(current_artifact) != entries["artifact"]["before_sha256"]
                    ):
                        raise GeoIPTransactionError(
                            "GeoIP config or cache changed while staging; rebuild the preview plan"
                        )
                except Exception as exc:
                    try:
                        _tx_discard_unjournaled(fs, entries)
                    except Exception as cleanup_exc:
                        raise GeoIPRecoveryRequired(
                            "GeoIP targets were not changed, but descriptor-relative staging cleanup is incomplete"
                        ) from cleanup_exc
                    if isinstance(exc, GeoIPTransactionError):
                        raise
                    raise GeoIPTransactionError(
                        f"Cannot revalidate GeoIP targets after staging: {exc}"
                    ) from exc

                document = {
                    "schema_version": 1,
                    "kind": "server-deployment-geoip-cache-transaction",
                    "operation_id": operation_id,
                    "phase": "PREPARED",
                    "config_path": str(config),
                    "artifact_path": str(artifact),
                    "config": entries["config"],
                    "artifact": entries["artifact"],
                }
                try:
                    _tx_write_journal(fs, document)
                except Exception as exc:
                    try:
                        published = _journal_read(journal, config, artifact, fs=fs)
                    except Exception as inspect_exc:
                        raise GeoIPRecoveryRequired(
                            f"GeoIP PREPARED journal publication is uncertain; preserve staging and backups at {journal}"
                        ) from inspect_exc
                    if published is not None:
                        raise GeoIPRecoveryRequired(
                            f"GeoIP PREPARED journal exists but its durability is uncertain; run recovery at {journal}"
                        ) from exc
                    try:
                        _tx_discard_unjournaled(fs, entries)
                    except Exception as cleanup_exc:
                        raise GeoIPRecoveryRequired(
                            "GeoIP PREPARED journal was not published, but descriptor-relative staging cleanup is incomplete"
                        ) from cleanup_exc
                    raise GeoIPTransactionError(
                        f"GeoIP PREPARED journal could not be published; original config/cache were not changed: {exc}"
                    ) from exc

                if fault_hook:
                    fault_hook("prepared")
                document["phase"] = "APPLYING"
                try:
                    _tx_write_journal(fs, document)
                except Exception as exc:
                    try:
                        _tx_recover_locked(fs, config, artifact)
                    except Exception as recovery_exc:
                        raise GeoIPRecoveryRequired(
                            f"GeoIP APPLYING journal update failed and automatic reconciliation is incomplete: {journal}"
                        ) from recovery_exc
                    raise GeoIPTransactionError(
                        f"GeoIP APPLYING journal update failed before target publication; original config/cache preserved: {exc}"
                    ) from exc

                if fault_hook:
                    fault_hook("applying")

                try:
                    for key, directory, target_name, limit in (
                        ("config", "sources", "geoip-provider.yaml", 64 * 1024),
                        ("artifact", "cache", "geoip.dat", _MAX_DATABASE_BYTES),
                    ):
                        stage_name = document[key]["stage_name"]
                        if not isinstance(stage_name, str):
                            raise GeoIPRecoveryRequired(
                                f"GeoIP staged candidate name is missing for {target_name}"
                            )
                        fs.replace(directory, stage_name, directory, target_name)
                        fs.fsync_file(directory, target_name)
                        fs.fsync_directory(directory)
                        document[key]["stage_name"] = None
                        _tx_write_journal(fs, document)
                        if fault_hook:
                            fault_hook(f"{key}_published")

                    if (
                        not _tx_matches(fs, "sources", "geoip-provider.yaml", _digest(config_raw), limit=64 * 1024)
                        or not _tx_matches(fs, "cache", "geoip.dat", _digest(raw), limit=_MAX_DATABASE_BYTES)
                    ):
                        raise GeoIPTransactionError(
                            "GeoIP config/cache publication read-back mismatch"
                        )
                    document["phase"] = "COMMITTED"
                    _tx_write_journal(fs, document)
                except GeoIPRecoveryRequired:
                    raise
                except Exception as exc:
                    try:
                        visible_journal = _journal_read(journal, config, artifact, fs=fs)
                        _tx_recover_locked(fs, config, artifact)
                    except Exception as recovery_exc:
                        raise GeoIPRecoveryRequired(
                            f"GeoIP pair could not be reconciled; preserve journal and backups at {journal}"
                        ) from recovery_exc
                    if visible_journal is not None and visible_journal.get("phase") == "COMMITTED":
                        # COMMITTED may have been atomically replaced before a
                        # later file/directory fsync reported failure. Recovery
                        # verifies the published pair and completes cleanup;
                        # that outcome is a commit, not a rollback.
                        return {
                            "committed": True,
                            "provider_config": str(config),
                            "cache_artifact": str(artifact),
                            "sha256": inspection["sha256"],
                            "selected_tags": selected,
                            "runtime_active": False,
                        }
                    raise GeoIPTransactionError(
                        f"GeoIP cache publication failed; original config/cache restored: {exc}"
                    ) from exc

                try:
                    if fault_hook:
                        fault_hook("committed")
                    _tx_cleanup(fs, document)
                except Exception as exc:
                    raise GeoIPRecoveryRequired(
                        f"GeoIP pair is committed; cleanup remains pending at {journal}"
                    ) from exc

                return {
                    "committed": True,
                    "provider_config": str(config),
                    "cache_artifact": str(artifact),
                    "sha256": inspection["sha256"],
                    "selected_tags": selected,
                    "runtime_active": False,
                }
            finally:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                finally:
                    os.close(lock_fd)
    except GeoIPFilesystemError as exc:
        raise GeoIPTransactionError(
            f"Cannot safely access GeoIP transaction filesystem: {exc}"
        ) from exc


def _tx_layout_paths(
    config_path: str | Path,
    artifact_path: str | Path,
    transaction_dir: str | Path,
) -> tuple[Path, Path, Path, Path]:
    """Validate managed path identity without performing filesystem I/O."""
    config = Path(config_path).expanduser().absolute()
    artifact = Path(artifact_path).expanduser().absolute()
    tx_dir = Path(transaction_dir).expanduser().absolute()
    for candidate in (config, artifact, tx_dir):
        if not candidate.is_absolute() or ".." in candidate.parts:
            raise GeoIPTransactionError("GeoIP transaction paths must be absolute and traversal-free")
    if config == artifact or config in artifact.parents or artifact in config.parents:
        raise GeoIPTransactionError("GeoIP recovery targets overlap")
    if (
        config.name != "geoip-provider.yaml"
        or config.parent.name != "sources"
        or config.parent.parent.name != "routing"
        or artifact.name != "geoip.dat"
        or artifact.parent.name != "cache"
        or artifact.parent.parent.name != "routing"
    ):
        raise GeoIPTransactionError(
            "GeoIP targets must use routing/sources/geoip-provider.yaml and routing/cache/geoip.dat"
        )
    config_root = config.parents[2]
    artifact_root = artifact.parents[2]
    if config_root != artifact_root:
        raise GeoIPTransactionError(
            "GeoIP config and cache must belong to the same private state directory"
        )
    expected_tx_dir = config_root / "routing" / "geoip-transactions"
    if tx_dir != expected_tx_dir:
        raise GeoIPTransactionError(
            "GeoIP transaction journal/lock must use routing/geoip-transactions under the same state directory"
        )
    return config_root, config, artifact, tx_dir


def _tx_validate_targets(fs: GeoIPTransactionFS) -> None:
    """Reject substituted target objects and hard-link aliases via pinned FDs."""
    observed: dict[str, os.stat_result | None] = {}
    for key, directory, name in (
        ("config", "sources", "geoip-provider.yaml"),
        ("artifact", "cache", "geoip.dat"),
    ):
        try:
            info = fs.stat(directory, name)
        except FileNotFoundError:
            info = None
        if info is not None and not stat.S_ISREG(info.st_mode):
            raise GeoIPTransactionError(f"GeoIP {key} target is not a regular file: {name}")
        observed[key] = info
    config_info = observed["config"]
    artifact_info = observed["artifact"]
    if (
        config_info is not None
        and artifact_info is not None
        and (config_info.st_dev, config_info.st_ino)
        == (artifact_info.st_dev, artifact_info.st_ino)
    ):
        raise GeoIPTransactionError("GeoIP config and cache artifact are hard-link aliases")


def _tx_cleanup_orphaned_stages(
    fs: GeoIPTransactionFS, *, now: float | None = None,
) -> int:
    """Prune only old private single-link transaction artifacts under pinned FDs."""
    cutoff = (time.time() if now is None else now) - _ORPHAN_MIN_AGE_SECONDS
    removed = 0
    for directory, target_name in (
        ("sources", "geoip-provider.yaml"),
        ("cache", "geoip.dat"),
    ):
        pattern = re.compile(
            rf"\.{re.escape(target_name)}\.[0-9a-f]{{32}}\.(?:backup|stage|restore)(?:\.[A-Za-z0-9_-]+)?"
        )
        scanned = 0
        inspected = 0
        changed = False
        for name in fs.list_names(directory):
            if scanned >= _MAX_DIRECTORY_ENTRIES_SCANNED or inspected >= _MAX_ORPHANS_PER_DIRECTORY:
                break
            scanned += 1
            if not pattern.fullmatch(name):
                continue
            inspected += 1
            try:
                info = fs.stat(directory, name)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_mtime > cutoff
                    or info.st_mode & 0o077
                ):
                    continue
                fs.unlink(directory, name)
                removed += 1
                changed = True
            except FileNotFoundError:
                continue
            except OSError:
                # Match the legacy cleaner's conservative behavior: one
                # inaccessible orphan must not prevent inspection of others.
                continue
        if changed:
            fs.fsync_directory(directory)
    return removed


def recover_geoip_cache_transaction(
    *,
    config_path: str | Path = DEFAULT_PROVIDER_FILE,
    artifact_path: str | Path = DEFAULT_CACHE_FILE,
    transaction_dir: str | Path = DEFAULT_TRANSACTION_DIR,
) -> dict[str, Any]:
    """Recover GeoIP state using one pinned filesystem context and lock."""
    state_root, config, artifact, tx_dir = _tx_layout_paths(
        config_path, artifact_path, transaction_dir,
    )
    journal = tx_dir / "geoip-cache.transaction.json"
    try:
        with GeoIPTransactionFS(state_root, create=True) as fs:
            try:
                lock_fd = fs.acquire_lock("geoip-transactions", "geoip-cache.lock")
            except GeoIPFilesystemError as exc:
                raise GeoIPTransactionError(
                    f"Cannot safely acquire GeoIP transaction lock: {exc}"
                ) from exc
            try:
                _tx_validate_targets(fs)
                _tx_recover_locked(fs, config, artifact)
                removed_orphans = _tx_cleanup_orphaned_stages(fs)
                return {
                    "recovered": True,
                    "orphaned_temps_removed": removed_orphans,
                    "journal": str(journal),
                    "runtime_active": False,
                }
            finally:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                finally:
                    os.close(lock_fd)
    except GeoIPFilesystemError as exc:
        raise GeoIPTransactionError(
            f"Cannot safely open GeoIP transaction layout: {exc}"
        ) from exc


__all__ = [
    "DEFAULT_CACHE_FILE", "DEFAULT_TRANSACTION_DIR", "GeoIPRecoveryRequired",
    "GeoIPTransactionError", "apply_geoip_preview_plan",
    "recover_geoip_cache_transaction",
]
