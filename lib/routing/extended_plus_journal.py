#!/usr/bin/env python3
"""Durable, secret-free execution journal for the three Extended+ components."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import uuid

LIB_ROOT = str(Path(__file__).resolve().parents[1])
if LIB_ROOT not in sys.path:
    sys.path.insert(0, LIB_ROOT)
from journal_redaction import has_safe_context, redact_free_text

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_JOURNAL = DEFAULT_STATE_DIR / "routing" / "extended-plus-journal.json"
LEGACY_COMPONENTS = ("Client Whitelist", "Xray Server Guard", "nftables Guard")
COMPONENTS = ("Xray Host Binding", *LEGACY_COMPONENTS)
TERMINAL = {"APPLIED", "FAILED", "PARTIALLY_APPLIED"}
RUN_STATUSES = TERMINAL | {"IN_PROGRESS", "RECOVERY_REQUIRED"}
# Component states each run status can hold, as produced by update().
ALLOWED_STATES = {
    "IN_PROGRESS": {"PENDING", "IN_PROGRESS", "APPLIED"},
    "RECOVERY_REQUIRED": {"PENDING", "IN_PROGRESS", "APPLIED", "UNKNOWN"},
    "APPLIED": {"APPLIED"},
    "FAILED": {"PENDING", "FAILED"},
    "PARTIALLY_APPLIED": {"PENDING", "APPLIED", "FAILED", "UNKNOWN"},
}
COMPONENT_STATUSES = set().union(*ALLOWED_STATES.values())
RUN_FIELDS = {
    "run_id", "started_at", "updated_at", "profile", "owner_pid",
    "owner_start_ticks", "boot_id", "status", "components",
}
RUN_OPTIONAL_FIELDS = {"recovery_reason", "recovery_note", "reconciled_at"}
COMPONENT_OPTIONAL_FIELDS = {
    "started_at", "completed_at", "reconciled_at", "capture_path",
    "backup_path", "backup_role", "error", "exit_code",
}


def _boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    except OSError:
        return None


def _process_start_ticks(pid: int) -> str | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        tail = raw[raw.rfind(")") + 1 :].split()
        return tail[19]  # proc(5): field 22, starttime
    except (OSError, IndexError, ValueError):
        return None


def _owner_alive(run: dict) -> bool:
    try:
        pid = int(run["owner_pid"])
    except (KeyError, TypeError, ValueError):
        return False
    if run.get("boot_id") != _boot_id():
        return False
    expected = run.get("owner_start_ticks")
    actual = _process_start_ticks(pid)
    return actual is not None and expected is not None and actual == str(expected)


def _effective_status(run: dict) -> str:
    if run.get("status") == "IN_PROGRESS" and not _owner_alive(run):
        return "RECOVERY_REQUIRED"
    return str(run.get("status", "UNKNOWN"))


class JournalError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalized_path(path: Path | str) -> Path:
    target = Path(path)
    if (
        not target.is_absolute()
        or ".." in target.parts
        or not target.name
        or target.name in {".", ".."}
    ):
        raise JournalError("Extended+ journal path must be absolute and contain no parent traversal")
    return target


def _stat_identity(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
        info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def _directory_identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)


def _open_parent_directory(path: Path | str, *, create: bool) -> int | None:
    """Open the journal parent by walking from / with O_NOFOLLOW and pinned FDs."""
    target = _normalized_path(path)
    parts = target.parent.parts[1:]
    if not parts:
        raise JournalError("Extended+ journal must not be stored directly in the filesystem root")
    flags = (
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        current_fd = os.open("/", flags)
    except OSError as exc:
        raise JournalError(f"cannot safely open filesystem root for Extended+ journal: {exc}") from exc

    try:
        for index, part in enumerate(parts):
            if part in {"", ".", ".."}:
                raise JournalError("unsafe Extended+ journal directory component")
            try:
                next_fd = os.open(part, flags, dir_fd=current_fd)
            except FileNotFoundError:
                if not create:
                    os.close(current_fd)
                    return None
                try:
                    os.mkdir(part, 0o700, dir_fd=current_fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, flags, dir_fd=current_fd)
            except OSError as exc:
                raise JournalError(
                    f"cannot safely open Extended+ journal directory component {part}: {exc}"
                ) from exc

            try:
                info = os.fstat(next_fd)
                mode = stat.S_IMODE(info.st_mode)
                sticky_root_tmp = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
                if not stat.S_ISDIR(info.st_mode):
                    raise JournalError(f"Extended+ journal path component {part} is not a directory")
                if info.st_uid not in {0, os.geteuid()}:
                    raise JournalError(f"Extended+ journal path component {part} has an untrusted owner")
                if mode & 0o022 and not sticky_root_tmp:
                    raise JournalError(f"Extended+ journal path component {part} is group/world writable")
                if index == len(parts) - 1:
                    if (
                        info.st_uid != os.geteuid()
                        or mode & 0o022
                        or (mode & 0o700) != 0o700
                    ):
                        raise JournalError(
                            "Extended+ journal parent must be owned by the current user, owner-accessible and not group/world writable"
                        )
            except Exception:
                os.close(next_fd)
                raise
            os.close(current_fd)
            current_fd = next_fd
        return current_fd
    except Exception:
        os.close(current_fd)
        raise


def _assert_parent_still_named(path: Path | str, directory_fd: int) -> None:
    current_fd = _open_parent_directory(path, create=False)
    if current_fd is None:
        raise JournalError("Extended+ journal parent disappeared during the operation")
    try:
        if _directory_identity(os.fstat(current_fd)) != _directory_identity(os.fstat(directory_fd)):
            raise JournalError("Extended+ journal parent was replaced during the operation")
    finally:
        os.close(current_fd)


def _read_file_at(directory_fd: int, filename: str):
    flags = (
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(filename, flags, dir_fd=directory_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise JournalError(f"cannot safely open Extended+ journal file: {exc}") from exc

    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != 0o600
        ):
            raise JournalError(
                "Extended+ journal must be a single-link regular file owned by the current user with mode 0600"
            )
        if before.st_size < 0 or before.st_size > 2 * 1024 * 1024:
            raise JournalError("Extended+ journal exceeds the 2 MiB size limit")

        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > 2 * 1024 * 1024:
                raise JournalError("Extended+ journal expanded beyond the 2 MiB size limit while being read")
            chunks.append(chunk)
        raw = b"".join(chunks)

        after = os.fstat(fd)
        try:
            named = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise JournalError("Extended+ journal pathname changed while being read") from exc
        identity = _stat_identity(after)
        if _stat_identity(before) != identity or _stat_identity(named) != identity:
            raise JournalError("Extended+ journal changed while being read")
        revision = (identity, hashlib.sha256(raw).hexdigest())
        return raw, revision
    finally:
        os.close(fd)


def _unique_object(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return result


def _require(condition: bool, where: str) -> None:
    if not condition:
        raise JournalError(f"unsupported or malformed Extended+ journal: {where}")


def _is_text(value, limit: int) -> bool:
    if type(value) is not str or not 0 < len(value) <= limit:
        return False
    # Lone surrogates parse as JSON but cannot be written or printed.
    return not any("\ud800" <= ch <= "\udfff" for ch in value)


def _is_time(value) -> bool:
    if not _is_text(value, 64):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _is_record_path(value) -> bool:
    return (
        _is_text(value, 1024) and Path(value).is_absolute()
        and not any(ch in value for ch in ("\r", "\n", "\x00"))
    )


def _validate_component(item, where: str) -> None:
    _require(type(item) is dict, where)
    _require("status" in item and set(item) <= COMPONENT_OPTIONAL_FIELDS | {"status"}, f"{where} fields")
    _require(type(item["status"]) is str and item["status"] in COMPONENT_STATUSES, f"{where}.status")
    for key in ("started_at", "completed_at", "reconciled_at"):
        _require(key not in item or _is_time(item[key]), f"{where}.{key}")
    for key in ("backup_path", "capture_path"):
        _require(key not in item or _is_record_path(item[key]), f"{where}.{key}")
    _require(("backup_path" in item) == ("backup_role" in item), f"{where} backup fields")
    _require("backup_role" not in item or item["backup_role"] in ("pre_apply", "recovery"), f"{where}.backup_role")
    _require("error" not in item or _is_text(item["error"], 512), f"{where}.error")
    _require("exit_code" not in item or type(item["exit_code"]) is int, f"{where}.exit_code")


def _validate(data) -> None:
    """Reject anything update() could not have written, before any use of it."""
    _require(type(data) is dict and set(data) == {"schema_version", "runs"}, "root object")
    _require(type(data["schema_version"]) is int and data["schema_version"] == 1, "schema_version")
    _require(type(data["runs"]) is list, "runs")
    seen: set[str] = set()
    for index, run in enumerate(data["runs"]):
        where = f"runs[{index}]"
        _require(type(run) is dict, where)
        _require(RUN_FIELDS <= set(run) <= RUN_FIELDS | RUN_OPTIONAL_FIELDS, f"{where} fields")
        _require(_is_text(run["run_id"], 128) and run["run_id"] not in seen, f"{where}.run_id")
        seen.add(run["run_id"])
        _require(_is_text(run["profile"], 256), f"{where}.profile")
        _require(type(run["owner_pid"]) is int and run["owner_pid"] > 0, f"{where}.owner_pid")
        for key in ("owner_start_ticks", "boot_id"):
            _require(run[key] is None or _is_text(run[key], 128), f"{where}.{key}")
        for key in ("started_at", "updated_at"):
            _require(_is_time(run[key]), f"{where}.{key}")
        _require("reconciled_at" not in run or _is_time(run["reconciled_at"]), f"{where}.reconciled_at")
        for key in ("recovery_reason", "recovery_note"):
            _require(key not in run or _is_text(run[key], 512), f"{where}.{key}")
        status = run["status"]
        _require(type(status) is str and status in RUN_STATUSES, f"{where}.status")
        components = run["components"]
        _require(type(components) is dict and set(components) in (set(LEGACY_COMPONENTS), set(COMPONENTS)), f"{where}.components")
        for name, item in components.items():
            _validate_component(item, f"{where}.components[{name!r}]")
        states = [item["status"] for item in components.values()]
        _require(set(states) <= ALLOWED_STATES[status], f"{where}: {status} with component states {states}")
        _require(states.count("IN_PROGRESS") <= 1, f"{where}: several components IN_PROGRESS")
        if status == "PARTIALLY_APPLIED":
            _require(
                any(state in {"APPLIED", "UNKNOWN"} for state in states)
                and any(state != "APPLIED" for state in states),
                f"{where}: PARTIALLY_APPLIED with component states {states}",
            )


def _sanitize_text(value: object, field: str) -> str:
    try:
        return redact_free_text(value, limit=512)
    except TypeError as exc:
        raise JournalError(f"{field} must be text") from exc


def _sanitize_record_text(data: dict) -> dict:
    """Redact persisted free-text on reads and before every publication."""
    for run in data.get("runs", []):
        if run.get("recovery_note") is not None:
            run["recovery_note"] = _sanitize_text(run["recovery_note"], "recovery_note")
        for component in run.get("components", {}).values():
            if component.get("error") is not None:
                component["error"] = _sanitize_text(component["error"], "error")
    return data


def _read_at(directory_fd: int, filename: str) -> tuple[dict, tuple | None]:
    opened = _read_file_at(directory_fd, filename)
    if opened is None:
        return {"schema_version": 1, "runs": []}, None
    raw, revision = opened
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise JournalError(f"cannot read Extended+ journal: {exc}") from exc
    _validate(data)
    _sanitize_record_text(data)
    return data, revision


def _write_at(
    directory_fd: int,
    path: Path | str,
    data: dict,
    expected_revision: tuple | None,
) -> None:
    target = _normalized_path(path)
    _sanitize_record_text(data)
    _validate(data)
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > 2 * 1024 * 1024:
        raise JournalError("Extended+ journal exceeds the 2 MiB size limit")
    temp_name = f".{target.name}.{uuid.uuid4().hex}.tmp"
    temp_fd = -1
    try:
        flags = (
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        )
        temp_fd = os.open(temp_name, flags, 0o600, dir_fd=directory_fd)
        created = os.fstat(temp_fd)
        if (
            not stat.S_ISREG(created.st_mode)
            or created.st_uid != os.geteuid()
            or created.st_nlink != 1
            or stat.S_IMODE(created.st_mode) != 0o600
        ):
            raise JournalError("Extended+ journal staging file has unsafe type, owner, links or permissions")

        view = memoryview(payload)
        while view:
            written = os.write(temp_fd, view)
            if written <= 0:
                raise JournalError("short write while staging Extended+ journal")
            view = view[written:]
        os.fsync(temp_fd)

        # The old revision is checked after the new bytes are durable and immediately
        # before descriptor-relative publication. A substituted parent or journal
        # pathname is never followed or overwritten.
        _assert_parent_still_named(target, directory_fd)
        current = _read_file_at(directory_fd, target.name)
        if expected_revision is None:
            if current is not None:
                raise JournalError("Extended+ journal appeared during create; refusing to overwrite it")
        elif current is None or current[1] != expected_revision:
            raise JournalError("Extended+ journal changed during write; refusing to overwrite it")

        staged = os.fstat(temp_fd)
        try:
            staged_name = os.stat(temp_name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise JournalError("Extended+ journal staging pathname changed before publication") from exc
        if _stat_identity(staged) != _stat_identity(staged_name):
            raise JournalError("Extended+ journal staging file was replaced before publication")

        os.replace(
            temp_name, target.name,
            src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
        )
        temp_name = ""
        published_entry = _read_file_at(directory_fd, target.name)
        if published_entry is None or published_entry[0] != payload:
            raise JournalError("Extended+ journal publication read-back did not match the staged payload")
        published_fd_state = os.fstat(temp_fd)
        try:
            published_name_state = os.stat(target.name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise JournalError("Extended+ journal publication outcome is ambiguous") from exc
        if _stat_identity(published_fd_state) != _stat_identity(published_name_state):
            raise JournalError("Extended+ journal publication identity changed")
        os.fsync(directory_fd)
    except JournalError:
        raise
    except OSError as exc:
        raise JournalError(f"cannot safely publish Extended+ journal: {exc}") from exc
    finally:
        if temp_fd >= 0:
            os.close(temp_fd)
        if temp_name:
            try:
                os.unlink(temp_name, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            except OSError:
                pass


@contextmanager
def _locked(path: Path | str, *, shared: bool = False):
    target = _normalized_path(path)
    directory_fd = _open_parent_directory(target, create=True)
    lock_fd = -1
    acquired = False
    try:
        lock_name = target.name + ".lock"
        flags = (
            os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        )
        try:
            lock_fd = os.open(lock_name, flags, 0o600, dir_fd=directory_fd)
        except OSError as exc:
            raise JournalError(f"cannot safely open Extended+ journal lock: {exc}") from exc
        before = os.fstat(lock_fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size != 0
        ):
            raise JournalError(
                "Extended+ journal lock must be an empty single-link regular file owned by the current user with mode 0600"
            )
        try:
            named = os.stat(lock_name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise JournalError("Extended+ journal lock pathname changed after open") from exc
        if _stat_identity(before) != _stat_identity(named):
            raise JournalError("Extended+ journal lock pathname no longer names the opened file")

        fcntl.flock(lock_fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        acquired = True
        after = os.fstat(lock_fd)
        named_after = os.stat(lock_name, dir_fd=directory_fd, follow_symlinks=False)
        if _stat_identity(after) != _stat_identity(before) or _stat_identity(named_after) != _stat_identity(after):
            raise JournalError("Extended+ journal lock changed while being acquired")
        _assert_parent_still_named(target, directory_fd)
        yield directory_fd
    except JournalError:
        raise
    except OSError as exc:
        raise JournalError(f"Extended+ journal storage operation failed: {exc}") from exc
    finally:
        if acquired:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        if lock_fd >= 0:
            os.close(lock_fd)
        os.close(directory_fd)


def _mutate(path: Path, callback):
    target = _normalized_path(path)
    with _locked(target) as directory_fd:
        _assert_parent_still_named(target, directory_fd)
        data, revision = _read_at(directory_fd, target.name)
        result = callback(data)
        _write_at(directory_fd, target, data, revision)
        return result


def begin(path: Path, profile: str, owner_pid: int | None = None) -> str:
    if not profile or len(profile) > 256:
        raise JournalError("a valid Config Profile name is required")
    run_id = uuid.uuid4().hex
    owner_pid = os.getppid() if owner_pid is None else int(owner_pid)
    owner_start_ticks = _process_start_ticks(owner_pid)
    boot_id = _boot_id()
    blocked: list[str] = []

    def change(data):
        for previous in data["runs"]:
            if previous.get("status") == "IN_PROGRESS" and _effective_status(previous) == "RECOVERY_REQUIRED":
                previous["status"] = "RECOVERY_REQUIRED"
                previous["recovery_reason"] = "orchestrator process ended or host rebooted before completion"
                previous["updated_at"] = _now()
        unresolved = [item for item in data["runs"] if item.get("status") not in TERMINAL]
        if unresolved:
            blocked.extend((_effective_status(item), item["run_id"]) for item in unresolved)
            return
        data["runs"].append({
            "run_id": run_id,
            "started_at": _now(),
            "updated_at": _now(),
            "profile": profile,
            "owner_pid": owner_pid,
            "owner_start_ticks": owner_start_ticks,
            "boot_id": boot_id,
            "status": "IN_PROGRESS",
            "components": {name: {"status": "PENDING"} for name in COMPONENTS},
        })
        terminal_ids = [item["run_id"] for item in data["runs"] if item.get("status") in TERMINAL]
        keep_terminal = set(terminal_ids[-20:])
        data["runs"] = [
            item for item in data["runs"]
            if item.get("status") not in TERMINAL or item.get("run_id") in keep_terminal
        ]
    _mutate(path, change)
    if blocked:
        stuck = next((identifier for state, identifier in blocked if state == "RECOVERY_REQUIRED"), None)
        if stuck is not None:
            raise JournalError(
                "previous Extended+ run requires manual reconciliation before a new run. "
                "Check the state of all recorded components, then run: "
                f"python3 {Path(__file__).resolve()} --journal {path} resolve-recovery {stuck} --note \"what you verified\""
            )
        raise JournalError("another Extended+ run is already in progress")
    return run_id


def _record_backup(component_state: dict, backup_path: str, role: str) -> None:
    path = str(backup_path).strip()
    if not path or len(path) > 1024 or not Path(path).is_absolute() or any(ch in path for ch in ("\r", "\n", "\x00")):
        raise JournalError("backup path must be an absolute path of at most 1024 characters")
    if role not in {"pre_apply", "recovery"}:
        raise JournalError("backup role must be pre_apply or recovery")
    component_state["backup_path"] = path
    component_state["backup_role"] = role


def _record_capture(component_state: dict, capture_path: str) -> None:
    path = str(capture_path).strip()
    if not path or len(path) > 1024 or not Path(path).is_absolute() or any(ch in path for ch in ("\r", "\n", "\x00")):
        raise JournalError("capture path must be an absolute path of at most 1024 characters")
    component_state["capture_path"] = path


def update(
    path: Path,
    run_id: str,
    action: str,
    component: str | None = None,
    *,
    error: str | None = None,
    exit_code: int | None = None,
    backup_path: str | None = None,
    backup_role: str | None = None,
    capture_path: str | None = None,
    recovery_required: bool = False,
) -> dict:
    def change(data):
        run = next((item for item in reversed(data["runs"]) if item.get("run_id") == run_id), None)
        if run is None:
            raise JournalError("Extended+ run was not found in the journal")
        if action != "resolve-recovery":
            if run.get("status") in TERMINAL:
                raise JournalError(f"Extended+ run is already terminal: {run['status']}")
            if _effective_status(run) == "RECOVERY_REQUIRED":
                raise JournalError("interrupted Extended+ run requires manual recovery reconciliation")
        if action == "component-start":
            if component not in run["components"]:
                raise JournalError("unknown Extended+ component")
            state = run["components"][component]["status"]
            if any(item["status"] == "IN_PROGRESS" for item in run["components"].values()):
                raise JournalError("another Extended+ component is already IN_PROGRESS")
            if state == "APPLIED":
                raise JournalError(f"{component} is already marked APPLIED")
            run["components"][component] = {"status": "IN_PROGRESS", "started_at": _now()}
            if capture_path:
                _record_capture(run["components"][component], capture_path)
        elif action == "component-success":
            if component not in run["components"] or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component success requires a matching IN_PROGRESS component")
            run["components"][component].update({"status": "APPLIED", "completed_at": _now()})
            if backup_path:
                _record_backup(run["components"][component], backup_path, backup_role or "pre_apply")
            run["components"][component].pop("capture_path", None)
        elif action == "component-fail":
            if component not in run["components"] or run["components"][component]["status"] != "IN_PROGRESS":
                raise JournalError("component failure requires a matching IN_PROGRESS component")
            failed_state = "UNKNOWN" if recovery_required else "FAILED"
            run["components"][component].update({"status": failed_state, "completed_at": _now()})
            if error:
                run["components"][component]["error"] = _sanitize_text(error, "error")
            if exit_code is not None:
                run["components"][component]["exit_code"] = int(exit_code)
            if backup_path:
                _record_backup(run["components"][component], backup_path, backup_role or "recovery")
            if not recovery_required:
                run["components"][component].pop("capture_path", None)
            if recovery_required:
                # The caller cannot prove that the component's own rollback completed.
                # Keep the run non-terminal and block a new Extended+ apply until an
                # operator inspects component state and explicitly reconciles it.
                run["status"] = "RECOVERY_REQUIRED"
                run["recovery_reason"] = (
                    f"{component} apply returned failure; verify the component state before retrying"
                )
            else:
                applied = any(item["status"] == "APPLIED" for item in run["components"].values())
                run["status"] = "PARTIALLY_APPLIED" if applied else "FAILED"
        elif action == "resolve-recovery":
            if _effective_status(run) != "RECOVERY_REQUIRED":
                raise JournalError("only an interrupted Extended+ run can be reconciled")
            if not isinstance(component, str) or not component.strip() or len(component) > 512:
                raise JournalError("a manual reconciliation note (1-512 characters) is required")
            note = _sanitize_text(component, "recovery_note").strip()
            if not has_safe_context(note):
                raise JournalError("a manual reconciliation note with non-secret context is required")
            for item in run["components"].values():
                if item.get("status") == "IN_PROGRESS":
                    item.update({"status": "UNKNOWN", "reconciled_at": _now()})
            states = [item.get("status") for item in run["components"].values()]
            if all(state == "APPLIED" for state in states):
                run["status"] = "APPLIED"
            elif any(state in {"APPLIED", "UNKNOWN"} for state in states):
                run["status"] = "PARTIALLY_APPLIED"
            else:
                run["status"] = "FAILED"
            run["recovery_note"] = note
            run["reconciled_at"] = _now()
        elif action == "finish":
            states = [item["status"] for item in run["components"].values()]
            if not all(state == "APPLIED" for state in states):
                raise JournalError(
                    "cannot finish an Extended+ run until every component is APPLIED"
                )
            run["status"] = "APPLIED"
        else:
            raise JournalError("unknown journal action")
        run["updated_at"] = _now()
        return run
    return _mutate(path, change)


def status(path: Path) -> dict:
    """Return a consistent journal snapshot without creating any filesystem object.

    Writers retain the exclusive manager-owned lock and publish journal files
    atomically with descriptor-relative replacement. A reader can therefore
    safely read the old or new complete inode without creating/opening a lock
    file. A missing parent or journal is an empty journal, not a reason to
    initialize storage during observation.
    """
    target = _normalized_path(path)
    directory_fd = _open_parent_directory(target, create=False)
    if directory_fd is None:
        return {"schema_version": 1, "runs": []}
    try:
        _assert_parent_still_named(target, directory_fd)
        data, _revision = _read_at(directory_fd, target.name)
        data = copy.deepcopy(data)
        for run in data["runs"]:
            effective = _effective_status(run)
            if effective == "RECOVERY_REQUIRED":
                run["status"] = effective
                run.setdefault("recovery_reason", "orchestrator process ended or host rebooted before completion")
        return data
    finally:
        os.close(directory_fd)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", default=str(DEFAULT_JOURNAL))
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("begin")
    start.add_argument("--profile", required=True)
    start.add_argument("--owner-pid", type=int, default=os.getppid())
    for action in ("component-start", "component-success", "component-fail"):
        item = sub.add_parser(action)
        item.add_argument("run_id")
        item.add_argument("--component", required=True)
        if action == "component-start":
            item.add_argument("--capture-path")
        if action in {"component-success", "component-fail"}:
            item.add_argument("--backup-path")
            item.add_argument("--backup-role", choices=("pre_apply", "recovery"))
        if action == "component-fail":
            item.add_argument("--error")
            item.add_argument("--exit-code", type=int)
            item.add_argument("--recovery-required", action="store_true")
    finish = sub.add_parser("finish")
    finish.add_argument("run_id")
    reconcile = sub.add_parser("resolve-recovery")
    reconcile.add_argument("run_id")
    reconcile.add_argument("--note", required=True)
    show = sub.add_parser("status")
    args = parser.parse_args(argv)
    path = Path(args.journal)
    try:
        if args.action == "begin":
            print(begin(path, args.profile, args.owner_pid))
        elif args.action == "status":
            print(json.dumps(status(path), ensure_ascii=False, indent=2))
        else:
            detail = getattr(args, "component", None) if args.action != "resolve-recovery" else args.note
            run = update(
                path, args.run_id, args.action, detail,
                error=getattr(args, "error", None),
                exit_code=getattr(args, "exit_code", None),
                backup_path=getattr(args, "backup_path", None),
                backup_role=getattr(args, "backup_role", None),
                capture_path=getattr(args, "capture_path", None),
                recovery_required=getattr(args, "recovery_required", False),
            )
            print(json.dumps({"run_id": run["run_id"], "status": run["status"], "components": run["components"]}, ensure_ascii=False))
    except JournalError as exc:
        parser.exit(1, f"ERROR: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
