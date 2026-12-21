#!/usr/bin/env python3
"""Read-only diagnosis and forensic preservation for the shared JSONL journal.

This module deliberately has no journal-truncation implementation. The current
journal has no authenticated hash chain or external durable append checkpoint,
so a valid JSON prefix alone cannot prove that dropping a torn tail is safe.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from backup_operation_journal import (
    EVENTS,
    OP_RE,
    RESTORE_EVENTS,
    SHA_RE,
    JournalError,
    _restore_operation_states,
    _validate_restore_record,
)

JOURNAL_NAME = "backup-operations.jsonl"
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
PRESERVE_CONFIRMATION = "PRESERVE_AND_ESCALATE"
REPAIR_CONFIRMATION = "TRUNCATE_VERIFIED_JSONL_PREFIX"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class JournalTailRepairError(RuntimeError):
    """The journal tail cannot be safely repaired."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _signature(st: os.stat_result) -> tuple[int, ...]:
    return (
        st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
        st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
    )


def _open_absolute_directory(path: str | os.PathLike[str]) -> int:
    raw = os.fspath(path)
    if (
        not isinstance(raw, str)
        or not raw.startswith("/")
        or raw == "/"
        or os.path.normpath(raw) != raw
        or chr(0) in raw
        or chr(92) in raw
    ):
        raise JournalTailRepairError("state/evidence directory path must be canonical absolute")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    current_fd = os.open("/", flags)
    try:
        for component in raw.split("/")[1:]:
            if not component or component in (".", ".."):
                raise JournalTailRepairError("state/evidence path contains unsafe component")
            child_fd = os.open(component, flags, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = child_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _read_source(state_dir: str | os.PathLike[str]) -> tuple[int, int, bytes, dict[str, int]]:
    directory_fd = _open_absolute_directory(state_dir)
    try:
        directory_st = os.fstat(directory_fd)
        if (
            not stat.S_ISDIR(directory_st.st_mode)
            or directory_st.st_uid != os.geteuid()
            or stat.S_IMODE(directory_st.st_mode) != 0o700
        ):
            raise JournalTailRepairError("journal state directory must be an owned mode-0700 directory")
        try:
            journal_fd = os.open(
                JOURNAL_NAME,
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=directory_fd,
            )
        except OSError as exc:
            raise JournalTailRepairError(f"cannot safely open journal: {exc}") from exc
        try:
            before = os.fstat(journal_fd)
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_uid != os.geteuid()
                or before.st_nlink != 1
                or stat.S_IMODE(before.st_mode) != 0o600
                or before.st_size < 0
                or before.st_size > MAX_JOURNAL_BYTES
            ):
                raise JournalTailRepairError("journal is not a bounded owned mode-0600 single-link regular file")
            chunks: list[bytes] = []
            offset = 0
            while offset < before.st_size:
                chunk = os.pread(journal_fd, min(1024 * 1024, before.st_size - offset), offset)
                if not chunk:
                    raise JournalTailRepairError("journal was truncated while reading")
                chunks.append(chunk)
                offset += len(chunk)
            data = b"".join(chunks)
            after = os.fstat(journal_fd)
            visible = os.stat(JOURNAL_NAME, dir_fd=directory_fd, follow_symlinks=False)
            if (
                _signature(before) != _signature(after)
                or _signature(before) != _signature(visible)
                or len(data) != before.st_size
            ):
                raise JournalTailRepairError("journal changed or was replaced during read-only diagnosis")
            identity = {
                "device": before.st_dev,
                "inode": before.st_ino,
                "mode": stat.S_IMODE(before.st_mode),
                "uid": before.st_uid,
                "gid": before.st_gid,
                "nlink": before.st_nlink,
                "size": before.st_size,
                "mtime_ns": before.st_mtime_ns,
                "ctime_ns": before.st_ctime_ns,
            }
            return directory_fd, journal_fd, data, identity
        except Exception:
            os.close(journal_fd)
            raise
    except Exception:
        os.close(directory_fd)
        raise


def _classify_tail(data: bytes) -> dict[str, Any]:
    json_prefix_bytes = 0
    json_prefix_records = 0
    malformed_line = False
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(data.splitlines(keepends=True), 1):
        if not line.endswith(bytes((10,))):
            break
        payload = line[:-1]
        if len(payload) > 1024 * 1024:
            malformed_line = True
            break
        try:
            value = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            malformed_line = True
            break
        if (
            not isinstance(value, dict)
            or value.get("schema") != 1
            or not isinstance(value.get("operation_id"), str)
            or not OP_RE.fullmatch(value["operation_id"])
        ):
            malformed_line = True
            break
        event = value.get("event")
        try:
            if event in RESTORE_EVENTS:
                _validate_restore_record(value, line_number)
            elif event in EVENTS:
                if value.get("operation_type") == "restore":
                    raise JournalError("backup event carries Restore operation_type")
                if not isinstance(value.get("plan_digest"), str) or not SHA_RE.fullmatch(value["plan_digest"]):
                    raise JournalError("backup event has invalid plan_digest")
            else:
                raise JournalError("journal event name is unknown")
        except JournalError:
            malformed_line = True
            break
        records.append(value)
        json_prefix_bytes += len(line)
        json_prefix_records += 1

    semantic_error: str | None = None
    if records:
        try:
            _restore_operation_states(records)
        except (JournalError, KeyError, TypeError, ValueError) as exc:
            semantic_error = str(exc)

    if semantic_error is not None:
        status = "semantically_invalid_prefix"
        valid_bytes = 0
        valid_records = 0
        prefix = b""
        tail = data
    else:
        valid_bytes = json_prefix_bytes
        valid_records = json_prefix_records
        prefix = data[:valid_bytes]
        tail = data[valid_bytes:]
        if valid_bytes == len(data):
            status = "complete"
        elif malformed_line:
            status = "malformed_complete_record"
        else:
            status = "unterminated_trailing_record"

    return {
        "tail_status": status,
        "valid_prefix_bytes": valid_bytes,
        "valid_prefix_records": valid_records,
        "json_complete_prefix_bytes": json_prefix_bytes,
        "json_complete_prefix_records": json_prefix_records,
        "semantic_validation_passed": semantic_error is None,
        "journal_semantically_valid": (
            not malformed_line and semantic_error is None and status == "complete"
        ),
        "semantic_validation_error": semantic_error,
        "tail_bytes": len(tail),
        "valid_prefix_sha256": _sha(prefix),
        "tail_sha256": _sha(tail),
        "journal_sha256": _sha(data),
        "journal_bytes": len(data),
        "safe_to_truncate": False,
        "repair_available": False,
        "reason": (
            "journal schema has no authenticated hash chain or independent append checkpoint; "
            "a torn record may be a post-mutation result or phase event"
        ) if status != "complete" else "journal framing and transitions are complete; no repair is needed",
    }


def diagnose_journal_tail(state_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """Read-only byte-exact diagnosis; the original journal is never modified."""
    directory_fd, journal_fd, data, identity = _read_source(state_dir)
    try:
        result = _classify_tail(data)
        after = os.fstat(journal_fd)
        visible = os.stat(JOURNAL_NAME, dir_fd=directory_fd, follow_symlinks=False)
        if _signature(after) != _signature(visible) or after.st_size != len(data):
            raise JournalTailRepairError("journal changed after diagnosis")
        result["journal_identity"] = identity
        result["original_preserved"] = True
        return result
    finally:
        os.close(journal_fd)
        os.close(directory_fd)


def preserve_journal_forensics(
    state_dir: str | os.PathLike[str],
    evidence_dir: str | os.PathLike[str],
    *,
    confirmation: str,
) -> dict[str, Any]:
    """Copy exact journal bytes to a new forensic file; never alter source."""
    if confirmation != PRESERVE_CONFIRMATION:
        raise JournalTailRepairError("typed forensic-preservation confirmation is required")
    diagnosis = diagnose_journal_tail(state_dir)
    source_sha = diagnosis["journal_sha256"]
    source_bytes = diagnosis["journal_bytes"]
    evidence_fd = _open_absolute_directory(evidence_dir)
    source_dir_fd: int | None = None
    source_fd: int | None = None
    try:
        source_dir_fd, source_fd, source_data, source_identity = _read_source(state_dir)
        name = f"backup-operations.{source_sha}.forensic"
        evidence_st = os.fstat(evidence_fd)
        if (
            not stat.S_ISDIR(evidence_st.st_mode)
            or evidence_st.st_uid != os.geteuid()
            or stat.S_IMODE(evidence_st.st_mode) != 0o700
        ):
            raise JournalTailRepairError("evidence directory must be owned mode-0700")
        if _sha(source_data) != source_sha or len(source_data) != source_bytes:
            raise JournalTailRepairError("source journal changed before forensic copy")
        try:
            output_fd = os.open(
                name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=evidence_fd,
            )
        except OSError as exc:
            raise JournalTailRepairError(f"cannot create non-overwriting forensic copy: {exc}") from exc
        try:
            view = memoryview(source_data)
            while view:
                written = os.write(output_fd, view)
                if written <= 0:
                    raise JournalTailRepairError("short write while preserving forensic journal bytes")
                view = view[written:]
            os.fsync(output_fd)
            output_st = os.fstat(output_fd)
            if (
                not stat.S_ISREG(output_st.st_mode)
                or output_st.st_uid != os.geteuid()
                or output_st.st_nlink != 1
                or stat.S_IMODE(output_st.st_mode) != 0o600
                or output_st.st_size != source_bytes
            ):
                raise JournalTailRepairError("forensic copy has unsafe metadata or size")
            readback = bytearray()
            offset = 0
            while offset < source_bytes:
                chunk = os.pread(output_fd, min(1024 * 1024, source_bytes - offset), offset)
                if not chunk:
                    raise JournalTailRepairError("forensic copy truncated during read-back")
                readback.extend(chunk)
                offset += len(chunk)
            if bytes(readback) != source_data or _sha(bytes(readback)) != source_sha:
                raise JournalTailRepairError("forensic copy failed byte-for-byte read-back")
        finally:
            os.close(output_fd)
        evidence_manifest = {
            "schema": 1,
            "source_journal_name": JOURNAL_NAME,
            "source_journal_identity": source_identity,
            "source_journal_sha256": source_sha,
            "source_journal_bytes": source_bytes,
            "tail_status": diagnosis["tail_status"],
            "valid_prefix_bytes": diagnosis["valid_prefix_bytes"],
            "valid_prefix_records": diagnosis["valid_prefix_records"],
            "valid_prefix_sha256": diagnosis["valid_prefix_sha256"],
            "tail_bytes": diagnosis["tail_bytes"],
            "tail_sha256": diagnosis["tail_sha256"],
            "forensic_name": name,
            "forensic_sha256": source_sha,
            "typed_confirmation": confirmation,
            "repair_performed": False,
            "safe_to_truncate": False,
            "operator_resource_classification_required": True,
        }
        manifest_name = name + ".evidence.json"
        manifest_bytes = (
            json.dumps(evidence_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
        ).encode("utf-8")
        try:
            manifest_fd = os.open(
                manifest_name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=evidence_fd,
            )
        except OSError as exc:
            raise JournalTailRepairError(f"cannot create non-overwriting forensic evidence manifest: {exc}") from exc
        try:
            view = memoryview(manifest_bytes)
            while view:
                written = os.write(manifest_fd, view)
                if written <= 0:
                    raise JournalTailRepairError("short write while persisting forensic evidence manifest")
                view = view[written:]
            os.fsync(manifest_fd)
            manifest_readback = os.pread(manifest_fd, len(manifest_bytes), 0)
            manifest_st = os.fstat(manifest_fd)
            if (
                not stat.S_ISREG(manifest_st.st_mode)
                or manifest_readback != manifest_bytes
                or manifest_st.st_size != len(manifest_bytes)
                or manifest_st.st_uid != os.geteuid()
                or manifest_st.st_nlink != 1
                or stat.S_IMODE(manifest_st.st_mode) != 0o600
            ):
                raise JournalTailRepairError("forensic evidence manifest failed durable read-back")
        finally:
            os.close(manifest_fd)
        os.fsync(evidence_fd)
        source_after = os.fstat(source_fd)
        source_visible = os.stat(JOURNAL_NAME, dir_fd=source_dir_fd, follow_symlinks=False)
        expected_source_signature = (
            source_identity["device"], source_identity["inode"],
            (stat.S_IFREG | source_identity["mode"]), source_identity["uid"],
            source_identity["gid"], source_identity["nlink"], source_identity["size"],
            source_identity["mtime_ns"], source_identity["ctime_ns"],
        )
        if (
            _signature(source_after) != _signature(source_visible)
            or _signature(source_after) != expected_source_signature
            or _sha(source_data) != source_sha
        ):
            raise JournalTailRepairError("source journal changed during forensic preservation")
        return {
            "forensic_name": name,
            "source_sha256": source_sha,
            "forensic_sha256": source_sha,
            "bytes_preserved": source_bytes,
            "original_preserved": True,
            "repair_performed": False,
            "tail_status": diagnosis["tail_status"],
            "evidence_manifest_name": manifest_name,
            "evidence_manifest_sha256": _sha(manifest_bytes),
            "safe_to_truncate": False,
        }
    finally:
        if source_fd is not None:
            os.close(source_fd)
        if source_dir_fd is not None:
            os.close(source_dir_fd)
        os.close(evidence_fd)


def repair_torn_journal_tail(
    state_dir: str | os.PathLike[str],
    *,
    confirmation: str,
    forensic_sha256: str,
    external_checkpoint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Refuse truncation until an authenticated journal anchor exists.

    The caller must provide an explicit typed confirmation and a verified
    forensic-copy digest. Even then this schema has no signature/hash-chain
    verifier or independent checkpoint format, so the function deliberately
    refuses to truncate and leaves RECOVERY_REQUIRED/manual intervention.
    """
    if confirmation != REPAIR_CONFIRMATION:
        raise JournalTailRepairError("typed journal-repair confirmation is required")
    if not isinstance(forensic_sha256, str) or not SHA256_RE.fullmatch(forensic_sha256):
        raise JournalTailRepairError("a verified forensic-copy SHA-256 is required")
    diagnosis = diagnose_journal_tail(state_dir)
    if diagnosis["tail_status"] == "complete":
        raise JournalTailRepairError("journal is complete; no repair is required")
    if external_checkpoint is None:
        raise JournalTailRepairError(
            "repair refused: no authenticated external append checkpoint exists; preserve journal and require manual intervention"
        )
    raise JournalTailRepairError(
        "repair refused: this journal schema cannot authenticate external checkpoints; no bytes were truncated"
    )
