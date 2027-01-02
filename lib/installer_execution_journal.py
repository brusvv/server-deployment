#!/usr/bin/env python3
"""Durable, secret-free execution journal for installer runs and stages.

This is the outer lifecycle record. It never applies, rolls back, resumes or
retries anything, and it does not read the specialized journals it links to.
Contract: docs/02_architecture/INSTALLER_EXECUTION_JOURNAL.md
"""
from __future__ import annotations

import copy
import fcntl
import json
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import durable_fs
from journal_redaction import has_safe_context, redact_free_text

SCHEMA_VERSION = 1
LOCK_TIMEOUT = 30.0
MAX_DETAIL = 500
MAX_STAGES = 64
MAX_LINKS = 32
MAX_FILE_BYTES = 1024 * 1024

RUN_STATES = {
    "IN_PROGRESS", "COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED",
    "CANCELLED", "RECOVERY_REQUIRED",
}
SAFE_EFFECTS = {"NO_CHANGE", "ROLLED_BACK", "NOT_APPLICABLE"}
EFFECT_STATES = SAFE_EFFECTS | {"APPLIED", "PARTIAL", "UNKNOWN"}
# outcome -> effects a mutating stage may report with it
OUTCOME_EFFECTS = {
    "SUCCEEDED": {"APPLIED", "NO_CHANGE"},
    "SKIPPED": {"NO_CHANGE", "NOT_APPLICABLE"},
    "FAILED": {"NO_CHANGE", "ROLLED_BACK", "APPLIED", "PARTIAL", "UNKNOWN"},
    "MANUAL_REQUIRED": {"NO_CHANGE", "APPLIED", "ROLLED_BACK", "PARTIAL", "UNKNOWN"},
    "UNKNOWN": {"UNKNOWN"},
    "RECOVERY_REQUIRED": {"PARTIAL", "UNKNOWN"},
}
STAGE_STATES = set(OUTCOME_EFFECTS) | {"PENDING", "RUNNING"}
OPERATION_KINDS = {
    "backup-restore", "warp-masque", "client-whitelist", "extended-plus",
    "source-provider",
}

_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_REVISION = re.compile(r"[0-9a-f]{7,64}")
_OPERATION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_JOURNAL_REF = re.compile(r"/?[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")
_SECRET_PATTERNS = (
    _JWT,
    re.compile(r"(?i)\b(authorization|cookie|set-cookie)\b\s*[:=].*"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    # key=value and key: value, including quoted values with spaces
    re.compile(r"(?i)[\w-]*(password|passwd|secret|token|api[_-]?key|private[_-]?key)"
               r"[\w-]*[\"']?\s*[:=]\s*(\"[^\"]*\"|'[^']*'|[^\s,;]+)"),
    # command-line flags: --token VALUE
    re.compile(r"(?i)--[\w-]*(password|passwd|secret|token|key)[\w-]*\s+(\"[^\"]*\"|'[^']*'|\S+)"),
    re.compile(r"(?<=://)[^/\s@]+@"),
    # UUIDs (client credentials), hex and base64 keys.
    re.compile(r"(?<![\w+=-])(?=[\w+=-]*\d)(?=[\w+=-]*[A-Za-z])[\w+=-]{32,}"),
)

_RUN_KEYS = {
    "schema_version", "run_id", "profile_id", "entrypoint", "source_revision",
    "status", "owner", "created_at", "updated_at", "recovery_reason",
    "reconciliation", "stages",
}
_STAGE_KEYS = {
    "id", "mutating", "optional", "status", "effect_state", "exit_code",
    "detail", "started_at", "finished_at", "reconciled", "operations", "workers",
}
MAX_WORKERS = 16


class JournalError(RuntimeError):
    """The request was refused or the journal cannot be trusted."""


# -- process identity ---------------------------------------------------------

def _boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip() or None
    except OSError:
        return None


def _process_stat(pid: int) -> tuple[str, str]:
    """Return (state, start ticks); FileNotFoundError when there is no process."""
    raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    fields = raw[raw.rindex(")") + 1:].split()
    return fields[0], str(int(fields[19]))  # proc(5): fields 3 and 22


def owner_state(owner: dict) -> str:
    """ALIVE, DEAD or UNVERIFIABLE. Only DEAD is positive evidence."""
    boot = _boot_id()
    if boot is None:
        return "UNVERIFIABLE"
    if owner["boot_id"] != boot:
        return "DEAD"
    try:
        state, ticks = _process_stat(owner["pid"])
    except (FileNotFoundError, ProcessLookupError):
        # /proc must itself be readable before absence means anything.
        return "DEAD" if os.path.exists("/proc/self/stat") else "UNVERIFIABLE"
    except (OSError, ValueError, IndexError):
        return "UNVERIFIABLE"
    if ticks != owner["start_ticks"] or state in {"Z", "X"}:
        return "DEAD"
    return "ALIVE"


# -- input validation ----------------------------------------------------------

def _match(pattern: re.Pattern, value: object, name: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise JournalError(f"invalid {name}")
    return value


def _sanitize(text: object, name: str) -> str:
    """Best-effort contextual redaction; callers should pass reason codes."""
    try:
        return redact_free_text(text, limit=MAX_DETAIL)
    except TypeError as exc:
        raise JournalError(f"{name} must be text") from exc


def _sanitize_record_text(record: dict) -> dict:
    """Defend both publication and read-back, including older schema-v1 files."""
    for stage in record.get("stages", []):
        if stage.get("detail") is not None:
            stage["detail"] = _sanitize(stage["detail"], "detail")
    reconciliation = record.get("reconciliation")
    if isinstance(reconciliation, dict) and reconciliation.get("evidence_note") is not None:
        reconciliation["evidence_note"] = _sanitize(reconciliation["evidence_note"], "evidence_note")
    return record


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# -- storage -------------------------------------------------------------------

def _state_root(state_dir: str | os.PathLike[str] | None) -> Path:
    root = Path(state_dir or os.environ.get("STATE_DIR") or "/var/lib/server-deployment")
    if not root.is_absolute() or ".." in root.parts or len(root.parts) < 2:
        raise JournalError("state directory must be an absolute path without '..'")
    return root


def _check_chain(directory: Path, private_from: Path) -> bool:
    """Refuse symlinks and untrusted directories; False if something is absent.

    Writers running as this user or as root are trusted: the checks are by
    path and do not protect against them.
    """
    for part in (*reversed(directory.parents), directory):
        try:
            info = os.lstat(part)
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(info.st_mode):
            raise JournalError(f"journal path component is not a real directory: {part}")
        sticky_root = info.st_uid == 0 and info.st_mode & stat.S_ISVTX
        if info.st_uid not in {0, os.geteuid()} or (info.st_mode & 0o022 and not sticky_root):
            raise JournalError(f"journal path component is not trusted: {part}")
        if part == private_from or private_from in part.parents:
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise JournalError(f"journal directory must be private: {part}")
    return True


def _read_record(path: Path) -> dict:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    # 0 links: replaced by a writer after a lock-free open
                    or info.st_nlink > 1 or stat.S_IMODE(info.st_mode) & 0o077):
                raise JournalError("journal file has unsafe type, owner, links or mode")
            raw = stream.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise JournalError(f"cannot read journal file: {exc.strerror}") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise JournalError("journal file is too large")

    def unique(pairs):
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(pairs)

    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        # Backward-compatible read of schema-v1 records written before worker
        # identity tracking was added. The next successful write persists [].
        if isinstance(record, dict) and isinstance(record.get("stages"), list):
            for stage in record["stages"]:
                if isinstance(stage, dict):
                    stage.setdefault("workers", [])
        _validate(record, path.stem)
        _sanitize_record_text(record)
    except JournalError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise JournalError(f"journal file is corrupt: {type(exc).__name__}") from exc
    return record


def _require(condition: object, where: str) -> None:
    if not condition:
        raise JournalError(f"journal schema violation: {where}")


def _validate(record: object, run_id: str) -> None:
    _require(isinstance(record, dict), "record")
    version = record.get("schema_version")
    _require(type(version) is int and version == SCHEMA_VERSION, "unsupported schema_version")
    _require(set(record) == _RUN_KEYS, "run fields")
    _require(record["run_id"] == run_id and _RUN_ID.fullmatch(run_id), "run_id")
    _require(_SLUG.fullmatch(record["profile_id"]), "profile_id")
    _require(_SLUG.fullmatch(record["entrypoint"]), "entrypoint")
    revision = record["source_revision"]
    _require(revision is None or _REVISION.fullmatch(revision), "source_revision")
    _require(record["status"] in RUN_STATES, "run status")
    owner = record["owner"]
    _require(isinstance(owner, dict) and set(owner) == {"pid", "start_ticks", "boot_id"}, "owner")
    _require(type(owner["pid"]) is int and owner["pid"] > 0, "owner pid")
    _require(all(isinstance(owner[k], str) and owner[k] for k in ("start_ticks", "boot_id")),
             "owner identity")
    for key in ("created_at", "updated_at"):
        _require(isinstance(record[key], str), key)
    reason = record["recovery_reason"]
    _require(reason is None or isinstance(reason, str), "recovery_reason")
    _require(record["reconciliation"] is None or isinstance(record["reconciliation"], dict),
             "reconciliation")
    stages = record["stages"]
    _require(isinstance(stages, list) and 0 < len(stages) <= MAX_STAGES, "stages")
    for stage in stages:
        _require(isinstance(stage, dict) and set(stage) == _STAGE_KEYS, "stage fields")
        _require(_SLUG.fullmatch(stage["id"]), "stage id")
        _require(all(type(stage[k]) is bool for k in ("mutating", "optional", "reconciled")),
                 "stage flags")
        _require(stage["status"] in STAGE_STATES, "stage status")
        effect = stage["effect_state"]
        if stage["status"] in {"PENDING", "RUNNING"}:
            _require(effect is None and stage["exit_code"] is None, "unfinished stage result")
        else:
            _require(effect in EFFECT_STATES, "effect_state")
            code = stage["exit_code"]
            _require(code is None or (type(code) is int and 0 <= code <= 255), "exit_code")
            if not stage["reconciled"] and stage["mutating"]:
                _require(effect in OUTCOME_EFFECTS[stage["status"]], "outcome/effect")
        for key in ("detail", "started_at", "finished_at"):
            _require(stage[key] is None or isinstance(stage[key], str), key)
        _require(isinstance(stage["operations"], list) and len(stage["operations"]) <= MAX_LINKS,
                 "operations")
        for link in stage["operations"]:
            _require(isinstance(link, dict)
                     and set(link) == {"kind", "operation_id", "journal_ref"}, "operation")
            _require(link["kind"] in OPERATION_KINDS
                     and _OPERATION_ID.fullmatch(link["operation_id"])
                     and _JOURNAL_REF.fullmatch(link["journal_ref"]), "operation values")
        workers = stage["workers"]
        _require(isinstance(workers, list) and len(workers) <= MAX_WORKERS, "workers")
        worker_ids = set()
        for worker in workers:
            _require(isinstance(worker, dict)
                     and set(worker) == {"pid", "start_ticks", "boot_id"}, "worker identity")
            _require(type(worker["pid"]) is int and worker["pid"] > 0, "worker pid")
            _require(all(isinstance(worker[k], str) and worker[k]
                         for k in ("start_ticks", "boot_id")), "worker identity values")
            identity = (worker["pid"], worker["start_ticks"], worker["boot_id"])
            _require(identity not in worker_ids, "duplicate worker identity")
            worker_ids.add(identity)
    _require(len({s["id"] for s in stages}) == len(stages), "duplicate stage id")
    _require(sum(s["status"] == "RUNNING" for s in stages) <= 1, "several running stages")
    if record["status"] not in {"IN_PROGRESS", "RECOVERY_REQUIRED"}:
        _require(not any(s["status"] == "RUNNING" or _uncertain(s) for s in stages),
                 "closed run with uncertain work")


def _write(runs: Path, record: dict) -> None:
    _sanitize_record_text(record)
    record["updated_at"] = _now()
    _validate(record, record["run_id"])
    data = (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(data) > MAX_FILE_BYTES:
        raise JournalError("journal record would be too large")
    durable_fs.replace_bytes(runs / f"{record['run_id']}.json", data, mode=0o600)


@contextmanager
def _locked(state_dir):
    """Create the layout, take the writer lock and yield the runs directory."""
    root = _state_root(state_dir)
    base = root / "installer"
    for directory in (root, base, base / "runs", base / "locks"):
        _check_chain(directory, base)  # refuse before creating anything below
        durable_fs.ensure_directory(directory, 0o700)
        if not _check_chain(directory, base):
            raise JournalError("journal directory disappeared")
    path = base / "locks" / "journal.lock"
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        descriptor = os.open(path, flags, 0o600)
    except OSError as exc:
        raise JournalError(f"cannot open journal lock: {exc.strerror}") from exc
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JournalError("journal is locked by another process") from None
                time.sleep(0.02)
        held, named = os.fstat(descriptor), os.lstat(path)
        if not stat.S_ISREG(held.st_mode) or (held.st_dev, held.st_ino) != (named.st_dev, named.st_ino):
            raise JournalError("journal lock file was replaced")
        yield base / "runs"
    finally:
        os.close(descriptor)


def _scan(runs: Path) -> tuple[list[dict], list[dict]]:
    records, invalid = [], []
    for name in sorted(os.listdir(runs)):
        if name.startswith("."):
            continue  # staging leftovers of an interrupted atomic write
        try:
            if not name.endswith(".json") or not _RUN_ID.fullmatch(name[:-5]):
                raise JournalError("unexpected file in the journal directory")
            records.append(_read_record(runs / name))
        except JournalError as exc:
            invalid.append({"file": name, "error": str(exc)})
    return records, invalid


def _load(runs: Path, run_id: str) -> dict:
    _match(_RUN_ID, run_id, "run_id")
    path = runs / f"{run_id}.json"
    if not os.path.lexists(path):
        raise JournalError("unknown run_id")
    return _read_record(path)


# -- state model ---------------------------------------------------------------

def _uncertain(stage: dict) -> bool:
    """A finished stage whose effect on the system still needs a human."""
    if stage["reconciled"] or stage["status"] in {"PENDING", "RUNNING"}:
        return False
    if stage["status"] in {"UNKNOWN", "RECOVERY_REQUIRED"}:
        return True
    if stage["effect_state"] in {"PARTIAL", "UNKNOWN"}:
        return True
    # "failed, but applied" is not safe to repeat either
    return stage["status"] == "FAILED" and stage["effect_state"] not in SAFE_EFFECTS


def _mark_stale(record: dict) -> None:
    for stage in record["stages"]:
        if stage["status"] == "RUNNING":
            stage.update(status="UNKNOWN", effect_state="UNKNOWN", finished_at=_now())
    record["status"] = "RECOVERY_REQUIRED"
    record["recovery_reason"] = "owner process ended before the run was closed"


def _effective(record: dict) -> dict:
    """Read-only view: what the record means right now. Writes nothing."""
    view = copy.deepcopy(record)
    owner = "NOT_CHECKED"
    if record["status"] == "IN_PROGRESS":
        owner = owner_state(record["owner"])
        if owner == "DEAD":
            _mark_stale(view)
        elif owner == "UNVERIFIABLE":
            view["status"] = "RECOVERY_REQUIRED"
            view["recovery_reason"] = "owner process state cannot be verified"
            for stage in view["stages"]:
                if stage["status"] == "RUNNING":
                    stage.update(status="UNKNOWN", effect_state="UNKNOWN")
    view["owner_state"] = owner
    for stage in view["stages"]:
        stage["worker_states"] = [
            {"pid": worker["pid"], "state": owner_state(worker)}
            for worker in stage["workers"]
        ]
    return view


def _active(runs: Path, record: dict) -> None:
    """Allow a transition only on an IN_PROGRESS run with a live owner."""
    if record["status"] != "IN_PROGRESS":
        raise JournalError(f"run is {record['status']}; no further transitions")
    state = owner_state(record["owner"])
    if state == "DEAD":
        _mark_stale(record)
        _write(runs, record)
        raise JournalError("run owner is gone; run is RECOVERY_REQUIRED")
    if state != "ALIVE":
        raise JournalError("run owner cannot be verified; nothing was changed")


def _stage(record: dict, stage_id: str) -> tuple[int, dict]:
    for index, stage in enumerate(record["stages"]):
        if stage["id"] == stage_id:
            return index, stage
    raise JournalError("unknown stage_id")


# -- public API ----------------------------------------------------------------

def begin_run(profile_id: str, stages: list[dict], entrypoint: str, owner_pid: int,
              source_revision: str | None = None, *, state_dir=None) -> str:
    """Declare a run. Refused while any run is active, unresolved or unreadable."""
    _match(_SLUG, profile_id, "profile_id")
    _match(_SLUG, entrypoint, "entrypoint")
    if source_revision is not None:
        _match(_REVISION, source_revision, "source_revision")
    if not isinstance(stages, list) or not 0 < len(stages) <= MAX_STAGES:
        raise JournalError("stages must be a non-empty list")
    declared = []
    for item in stages:
        if (not isinstance(item, dict) or not {"id", "mutating"} <= set(item)
                or set(item) - {"id", "mutating", "optional"}
                or type(item["mutating"]) is not bool
                or type(item.get("optional", False)) is not bool):
            raise JournalError("stage needs 'id', boolean 'mutating' and optional boolean 'optional'")
        declared.append({
            "id": _match(_SLUG, item["id"], "stage id"), "mutating": item["mutating"],
            "optional": item.get("optional", False), "status": "PENDING",
            "effect_state": None, "exit_code": None, "detail": None,
            "started_at": None, "finished_at": None, "reconciled": False,
            "operations": [], "workers": [],
        })
    if len({s["id"] for s in declared}) != len(declared):
        raise JournalError("duplicate stage id")
    if type(owner_pid) is not int or owner_pid <= 0:
        raise JournalError("owner_pid must be a positive integer")
    boot = _boot_id()
    try:
        state, ticks = _process_stat(owner_pid)
    except (OSError, ValueError, IndexError) as exc:
        raise JournalError("cannot identify the owner process") from exc
    if boot is None or state in {"Z", "X"}:
        raise JournalError("cannot identify a live owner process")

    with _locked(state_dir) as runs:
        records, invalid = _scan(runs)
        if invalid:
            raise JournalError(f"unreadable journal entry blocks new runs: {invalid[0]['file']}")
        for other in records:
            if other["status"] == "IN_PROGRESS" and owner_state(other["owner"]) == "DEAD":
                _mark_stale(other)
                _write(runs, other)
            if other["status"] in {"IN_PROGRESS", "RECOVERY_REQUIRED"}:
                raise JournalError(f"run {other['run_id']} is {other['status']}; resolve it first")
        run_id = str(uuid.uuid4())
        if os.path.lexists(runs / f"{run_id}.json"):
            raise JournalError("run id collision")
        _write(runs, {
            "schema_version": SCHEMA_VERSION, "run_id": run_id, "profile_id": profile_id,
            "entrypoint": entrypoint, "source_revision": source_revision,
            "status": "IN_PROGRESS",
            "owner": {"pid": owner_pid, "start_ticks": ticks, "boot_id": boot},
            "created_at": _now(), "updated_at": _now(), "recovery_reason": None,
            "reconciliation": None, "stages": declared,
        })
    return run_id


def start_stage(run_id: str, stage_id: str, *, state_dir=None) -> str:
    """PENDING -> RUNNING, strictly in declared order. Never repeatable."""
    _match(_SLUG, stage_id, "stage id")
    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        _active(runs, record)
        index, stage = _stage(record, stage_id)
        if stage["status"] != "PENDING":
            raise JournalError(f"stage is {stage['status']}, not PENDING")
        for earlier in record["stages"][:index]:
            if earlier["status"] in {"PENDING", "RUNNING"}:
                raise JournalError(f"earlier stage {earlier['id']} is not finished")
            if earlier["status"] == "FAILED" and not earlier["optional"]:
                raise JournalError(f"required stage {earlier['id']} failed")
        stage.update(status="RUNNING", started_at=_now())
        _write(runs, record)
    return "RUNNING"


def register_worker(run_id: str, stage_id: str, pid: int, *, state_dir=None) -> None:
    """Record a stage child process before it is allowed to perform work."""
    _match(_SLUG, stage_id, "stage id")
    if type(pid) is not int or pid <= 0:
        raise JournalError("worker pid must be a positive integer")
    boot = _boot_id()
    if boot is None:
        raise JournalError("cannot identify the worker boot")
    try:
        state, ticks = _process_stat(pid)
    except (OSError, ValueError, IndexError) as exc:
        raise JournalError("cannot identify the worker process") from exc
    if state in {"Z", "X"}:
        raise JournalError("worker process is not alive")
    worker = {"pid": pid, "start_ticks": ticks, "boot_id": boot}
    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        _active(runs, record)
        _, stage = _stage(record, stage_id)
        if stage["status"] != "RUNNING":
            raise JournalError("worker can only be registered for a RUNNING stage")
        if any(item["pid"] == pid for item in stage["workers"]):
            raise JournalError("worker pid is already registered for this stage")
        if len(stage["workers"]) >= MAX_WORKERS:
            raise JournalError("too many registered stage workers")
        stage["workers"].append(worker)
        _write(runs, record)


def unregister_worker(run_id: str, stage_id: str, pid: int, *, state_dir=None) -> None:
    """Remove a registered worker only after its exact process identity is dead."""
    _match(_SLUG, stage_id, "stage id")
    if type(pid) is not int or pid <= 0:
        raise JournalError("worker pid must be a positive integer")
    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        _active(runs, record)
        _, stage = _stage(record, stage_id)
        if stage["status"] != "RUNNING":
            raise JournalError("worker can only be unregistered from a RUNNING stage")
        matches = [worker for worker in stage["workers"] if worker["pid"] == pid]
        if len(matches) != 1:
            raise JournalError("worker pid is not registered exactly once")
        if owner_state(matches[0]) != "DEAD":
            raise JournalError("worker is still alive or its state cannot be verified")
        stage["workers"].remove(matches[0])
        _write(runs, record)


def finish_stage(run_id: str, stage_id: str, outcome: str, exit_code: int,
                 effect_state: str, detail: str | None = None, *, state_dir=None) -> dict:
    """Record a stage result. An identical repeat rewrites the record durably."""
    _match(_SLUG, stage_id, "stage id")
    if outcome not in OUTCOME_EFFECTS:
        raise JournalError("invalid outcome")
    if type(exit_code) is not int or not 0 <= exit_code <= 255:
        raise JournalError("exit_code must be 0..255")
    if effect_state not in EFFECT_STATES:
        raise JournalError("invalid effect_state")
    if (outcome == "SUCCEEDED" and exit_code != 0) or (outcome == "FAILED" and exit_code == 0):
        raise JournalError("exit_code contradicts the outcome")
    detail = None if detail is None else _sanitize(detail, "detail")

    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        _, stage = _stage(record, stage_id)
        allowed = OUTCOME_EFFECTS[outcome]
        if not stage["mutating"] and outcome in {"SUCCEEDED", "FAILED", "MANUAL_REQUIRED"}:
            allowed = {"NO_CHANGE", "NOT_APPLICABLE"}
        if effect_state not in allowed:
            raise JournalError(f"effect_state {effect_state} is not allowed for {outcome}")
        if (stage["mutating"] and outcome == "FAILED"
                and effect_state in SAFE_EFFECTS and not detail):
            raise JournalError(f"a failed mutating stage needs evidence in detail for {effect_state}")
        if stage["workers"]:
            raise JournalError("registered stage workers must be stopped and unregistered before finish")
        result = (outcome, exit_code, effect_state, detail)
        if result == tuple(stage[k] for k in ("status", "exit_code", "effect_state", "detail")):
            _write(runs, record)  # a previous write may not have reached the disk
            return copy.deepcopy(record)
        _active(runs, record)
        if stage["status"] == "PENDING":
            if outcome != "SKIPPED":
                raise JournalError("a PENDING stage can only be SKIPPED")
            earlier = record["stages"][:record["stages"].index(stage)]
            if any(s["status"] in {"PENDING", "RUNNING"} for s in earlier):
                raise JournalError("earlier stages are not finished")
        elif stage["status"] != "RUNNING":
            raise JournalError(f"stage already finished as {stage['status']}")
        stage.update(status=outcome, exit_code=exit_code, effect_state=effect_state,
                     detail=detail, finished_at=_now())
        if _uncertain(stage):
            record["status"] = "RECOVERY_REQUIRED"
            record["recovery_reason"] = f"stage {stage_id} has an uncertain effect"
        _write(runs, record)
        return copy.deepcopy(record)


def link_operation(run_id: str, stage_id: str, operation_kind: str, operation_id: str,
                   journal_ref: str, *, state_dir=None) -> None:
    """Keep a reference to a child journal. Its content is never read."""
    _match(_SLUG, stage_id, "stage id")
    if operation_kind not in OPERATION_KINDS:
        raise JournalError("unknown operation_kind")
    _match(_OPERATION_ID, operation_id, "operation_id")
    _match(_JOURNAL_REF, journal_ref, "journal_ref")
    if (len(journal_ref) > 256 or {".", ".."} & set(journal_ref.split("/"))
            or _JWT.search(operation_id) or _JWT.search(journal_ref)):
        raise JournalError("invalid journal reference")
    link = {"kind": operation_kind, "operation_id": operation_id, "journal_ref": journal_ref}
    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        _, stage = _stage(record, stage_id)
        if stage["status"] == "PENDING":
            raise JournalError("cannot link an operation to a stage that has not started")
        for known in stage["operations"]:
            if (known["kind"], known["operation_id"]) == (operation_kind, operation_id):
                if known != link:
                    raise JournalError("operation is already linked with another reference")
                break
        else:
            if len(stage["operations"]) >= MAX_LINKS:
                raise JournalError("too many linked operations")
            stage["operations"].append(link)
        _write(runs, record)


def finish_run(run_id: str, *, cancelled: bool = False, state_dir=None) -> dict:
    """Close a run. The returned status, not the call succeeding, is the verdict."""
    if type(cancelled) is not bool:
        raise JournalError("cancelled must be a boolean")
    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        if record["status"] != "IN_PROGRESS":
            _write(runs, record)
            return copy.deepcopy(record)
        _active(runs, record)
        stages = record["stages"]
        if any(s["status"] == "RUNNING" for s in stages):
            raise JournalError("a stage is still RUNNING")
        if any(s["workers"] for s in stages):
            raise JournalError("registered stage workers must be stopped and unregistered before finish-run")
        required_failure = any(s["status"] == "FAILED" and not s["optional"] for s in stages)
        if cancelled:
            status = "FAILED" if required_failure else "CANCELLED"
        elif required_failure:
            status = "FAILED"
        elif any(s["status"] == "PENDING" for s in stages):
            raise JournalError("stages are still PENDING")
        elif any(s["status"] in {"FAILED", "MANUAL_REQUIRED"}
                 or (s["status"] == "SKIPPED" and not s["optional"]) for s in stages):
            status = "COMPLETED_WITH_WARNINGS"
        else:
            status = "COMPLETED"
        record["status"] = status
        _write(runs, record)
        return copy.deepcopy(record)


def status(run_id: str | None = None, *, state_dir=None) -> dict:
    """Read-only: creates nothing, locks nothing, writes nothing."""
    base = _state_root(state_dir) / "installer"
    present = _check_chain(base / "runs", base)
    if run_id is not None:
        _match(_RUN_ID, run_id, "run_id")
        if not present:
            raise JournalError("unknown run_id")
        return _effective(_load(base / "runs", run_id))
    records, invalid = _scan(base / "runs") if present else ([], [])
    records.sort(key=lambda r: (r["created_at"], r["run_id"]))
    return {"schema_version": SCHEMA_VERSION,
            "runs": [_effective(r) for r in records], "invalid": invalid}


def reconcile(run_id: str, decisions: list[dict], evidence_note: str, *,
              state_dir=None) -> dict:
    """Close a RECOVERY_REQUIRED run from explicit, evidence-bearing decisions.

    ``decisions`` must name exactly the uncertain stages, each as
    ``{"stage_id": ..., "effect_state": NO_CHANGE|APPLIED|ROLLED_BACK}``.
    The run is closed as FAILED or CANCELLED; nothing is resumed.
    """
    note = _sanitize(evidence_note, "evidence_note")
    if not has_safe_context(note):
        raise JournalError("an evidence note with non-secret context is required")
    if not isinstance(decisions, list):
        raise JournalError("decisions must be a list")
    chosen: dict[str, str] = {}
    for item in decisions:
        if not isinstance(item, dict) or set(item) != {"stage_id", "effect_state"}:
            raise JournalError("each decision needs exactly 'stage_id' and 'effect_state'")
        stage_id = _match(_SLUG, item["stage_id"], "stage id")
        if stage_id in chosen or item["effect_state"] not in {"NO_CHANGE", "APPLIED", "ROLLED_BACK"}:
            raise JournalError("decisions must be unique and state a known effect")
        chosen[stage_id] = item["effect_state"]

    with _locked(state_dir) as runs:
        record = _load(runs, run_id)
        if record["status"] == "IN_PROGRESS":
            state = owner_state(record["owner"])
            if state == "ALIVE":
                raise JournalError("run is still active")
            if state != "DEAD" and any(s["status"] == "RUNNING" for s in record["stages"]):
                raise JournalError("cannot prove that the running stage has stopped")
            _mark_stale(record)
        if record["status"] != "RECOVERY_REQUIRED":
            raise JournalError(f"run is {record['status']}; nothing to reconcile")
        live_workers = [
            (stage["id"], worker["pid"], owner_state(worker))
            for stage in record["stages"] for worker in stage["workers"]
            if owner_state(worker) != "DEAD"
        ]
        if live_workers:
            raise JournalError(
                "cannot reconcile while registered stage workers are alive or unverifiable: "
                + ", ".join(f"{stage_id} PID {pid} ({state})"
                            for stage_id, pid, state in live_workers)
            )
        pending = {s["id"] for s in record["stages"] if _uncertain(s)}
        if set(chosen) != pending:
            raise JournalError(f"decisions must cover exactly: {sorted(pending)}")
        history = []
        for stage in record["stages"]:
            if stage["id"] in chosen:
                history.append({
                    "stage_id": stage["id"], "previous_status": stage["status"],
                    "previous_effect_state": stage["effect_state"],
                    "effect_state": chosen[stage["id"]],
                })
                stage.update(status="FAILED", effect_state=chosen[stage["id"]], reconciled=True)
        record["reconciliation"] = {
            "at": _now(), "evidence_note": note, "decisions": history,
            "previous_recovery_reason": record["recovery_reason"],
        }
        record["status"] = ("FAILED" if any(s["status"] == "FAILED" for s in record["stages"])
                            else "CANCELLED")
        record["recovery_reason"] = None
        _write(runs, record)
        return copy.deepcopy(record)
