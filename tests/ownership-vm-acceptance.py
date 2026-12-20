#!/usr/bin/env python3
"""Ownership disposable-VM systemd acceptance runner.

SAFE COMMANDS: list, validate, plan, report.
LIVE COMMANDS: run --case VM-XX require root, a clean preflight record, an isolated
Ubuntu Server 24.04 VM, an explicit disposable-VM acknowledgement, an interactive
per-case typed confirmation and any required snapshot/reboot attestations.

This runner has not been executed on a disposable VM. Local fixture tests and CI
are not live-systemd acceptance evidence.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import importlib.abc
import importlib.util
import json
import multiprocessing
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

def _bootstrap_pinned_support_module(
    *,
    protected_commands: set[str],
    default_harness_repo: Path,
    argv: list[str] | None = None,
    entrypoint_path: Path | None = None,
) -> None:
    """Load support only by compiling source bytes verified against the pinned checkout.

    This runs before importing ownership_vm_acceptance_support, so timestamp-based
    __pycache__ bytecode cannot run before the trust-boundary checks.
    """
    command_argv = list(sys.argv[1:] if argv is None else argv)
    namespace = globals()
    if namespace.get("__name__") != "__main__":
        return
    if namespace.get("__cached__") is not None or namespace.get("__spec__") is not None:
        raise SystemExit("BLOCKED: protected VM commands must execute the pinned source entrypoint directly, not imported or cached bytecode")
    if not command_argv:
        raise SystemExit("BLOCKED: an explicit command and pinned harness identity are required")
    if command_argv[0] in {"-h", "--help"}:
        command_list = ", ".join(sorted(protected_commands))
        print(
            f"Usage: {Path(__file__).name} {{{command_list}}} "
            "--harness-repo PATH --expected-harness-commit SHA --expected-harness-tree SHA"
        )
        raise SystemExit(0)
    if command_argv[0] not in protected_commands:
        command_list = ", ".join(sorted(protected_commands))
        raise SystemExit(f"BLOCKED: unsupported command; choose one of: {command_list}")

    pin_parser = argparse.ArgumentParser(add_help=False)
    pin_parser.add_argument("--harness-repo", type=Path, default=default_harness_repo)
    pin_parser.add_argument("--expected-harness-commit", required=True)
    pin_parser.add_argument("--expected-harness-tree", required=True)
    options, _unknown = pin_parser.parse_known_args(command_argv)
    if not re.fullmatch(r"[0-9a-f]{40}", options.expected_harness_commit):
        raise SystemExit("BLOCKED: expected harness commit must be a full lowercase Git SHA")
    if not re.fullmatch(r"[0-9a-f]{40}", options.expected_harness_tree):
        raise SystemExit("BLOCKED: expected harness tree must be a full lowercase Git SHA")

    repo_input = Path(options.harness_repo).expanduser()
    if not repo_input.is_absolute():
        raise SystemExit("BLOCKED: pinned harness repository path must be absolute")
    try:
        if repo_input.is_symlink():
            raise SystemExit("BLOCKED: pinned harness repository path must not be a symlink")
        repo_root = repo_input.resolve(strict=True)
        repo_info = repo_root.stat(follow_symlinks=False)
    except OSError as exc:
        raise SystemExit("BLOCKED: pinned harness repository cannot be inspected") from exc
    if (
        not stat.S_ISDIR(repo_info.st_mode)
        or repo_info.st_uid != os.geteuid()
        or repo_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        raise SystemExit("BLOCKED: harness repository must be a private, current-operator-owned directory")

    git_binary = Path("/usr/bin/git")
    try:
        git_info = git_binary.stat(follow_symlinks=False)
    except OSError as exc:
        raise SystemExit("BLOCKED: trusted /usr/bin/git is unavailable") from exc
    if (
        not stat.S_ISREG(git_info.st_mode)
        or git_info.st_uid != 0
        or git_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or not git_info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ):
        raise SystemExit("BLOCKED: /usr/bin/git is not a trusted root-owned executable")

    git_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/nonexistent",
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }

    def git_bytes(*args: str) -> bytes:
        try:
            completed = subprocess.run(
                [str(git_binary), "-C", str(repo_root), *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=git_env,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SystemExit("BLOCKED: trusted Git identity verification failed") from exc
        if completed.returncode != 0:
            raise SystemExit("BLOCKED: pinned harness Git identity verification failed")
        return completed.stdout

    try:
        reported_root = Path(git_bytes("rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve(strict=True)
        observed_commit = git_bytes("rev-parse", "--verify", "HEAD").decode("ascii").strip()
        observed_tree = git_bytes("rev-parse", "--verify", "HEAD^{tree}").decode("ascii").strip()
        dirty = git_bytes("status", "--porcelain", "--untracked-files=all")
        origin = git_bytes("config", "--local", "--get", "remote.origin.url").decode("utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise SystemExit("BLOCKED: pinned harness Git metadata is malformed") from exc
    if reported_root != repo_root:
        raise SystemExit("BLOCKED: --harness-repo is not the Git checkout root")
    if observed_commit != options.expected_harness_commit or observed_tree != options.expected_harness_tree:
        raise SystemExit("BLOCKED: harness checkout HEAD/tree mismatch")
    if dirty:
        raise SystemExit("BLOCKED: harness checkout is not clean")
    if origin != "https://github.com/brusvv/server-deployment.git":
        raise SystemExit("BLOCKED: harness origin is not the exact canonical repository URL")

    invoked = Path(entrypoint_path if entrypoint_path is not None else __file__).absolute()
    entrypoint_name = invoked.name
    if entrypoint_name not in {"ownership-vm-preflight.py", "ownership-vm-acceptance.py"}:
        raise SystemExit("BLOCKED: unexpected Ownership VM harness entrypoint")
    expected_entrypoint = repo_root / "tests" / entrypoint_name
    expected_support = repo_root / "tests" / "ownership_vm_acceptance_support.py"
    try:
        if invoked.is_symlink() or invoked.resolve(strict=True) != expected_entrypoint:
            raise SystemExit("BLOCKED: executing entrypoint is not inside the pinned harness checkout")
    except OSError as exc:
        raise SystemExit("BLOCKED: executing entrypoint cannot be safely resolved") from exc

    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)

    def read_pinned_file(filename: str) -> bytes:
        root_fd = tests_fd = file_fd = -1
        try:
            root_fd = os.open(repo_root, directory_flags)
            root_stat = os.fstat(root_fd)
            if (
                not stat.S_ISDIR(root_stat.st_mode)
                or root_stat.st_uid != os.geteuid()
                or root_stat.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            ):
                raise SystemExit("BLOCKED: harness root directory changed or is unsafe")
            tests_fd = os.open("tests", directory_flags, dir_fd=root_fd)
            tests_stat = os.fstat(tests_fd)
            if (
                not stat.S_ISDIR(tests_stat.st_mode)
                or tests_stat.st_uid != os.geteuid()
                or tests_stat.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            ):
                raise SystemExit("BLOCKED: harness tests directory is unsafe")
            file_fd = os.open(filename, file_flags, dir_fd=tests_fd)
            before = os.fstat(file_fd)
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_uid != os.geteuid()
                or before.st_nlink != 1
                or before.st_size > 2 * 1024 * 1024
            ):
                raise SystemExit("BLOCKED: pinned harness tool file has unsafe metadata")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(file_fd, 65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > 2 * 1024 * 1024:
                    raise SystemExit("BLOCKED: pinned harness tool exceeds the size limit")
                chunks.append(chunk)
            after = os.fstat(file_fd)
            path_after = os.stat(filename, dir_fd=tests_fd, follow_symlinks=False)
            identity_before = (
                before.st_dev, before.st_ino, before.st_mode, before.st_uid,
                before.st_nlink, before.st_size, before.st_mtime_ns, before.st_ctime_ns,
            )
            identity_after = (
                after.st_dev, after.st_ino, after.st_mode, after.st_uid,
                after.st_nlink, after.st_size, after.st_mtime_ns, after.st_ctime_ns,
            )
            identity_path = (
                path_after.st_dev, path_after.st_ino, path_after.st_mode, path_after.st_uid,
                path_after.st_nlink, path_after.st_size, path_after.st_mtime_ns, path_after.st_ctime_ns,
            )
            if identity_before != identity_after or identity_after != identity_path:
                raise SystemExit("BLOCKED: pinned harness tool changed during its read")
            return b"".join(chunks)
        except OSError as exc:
            raise SystemExit("BLOCKED: pinned harness tool could not be read without following links") from exc
        finally:
            if file_fd >= 0:
                os.close(file_fd)
            if tests_fd >= 0:
                os.close(tests_fd)
            if root_fd >= 0:
                os.close(root_fd)

    relative_entrypoint = f"tests/{entrypoint_name}"
    entrypoint_source = read_pinned_file(entrypoint_name)
    support_source = read_pinned_file("ownership_vm_acceptance_support.py")
    tracked_entrypoint = git_bytes("show", f"{options.expected_harness_commit}:{relative_entrypoint}")
    tracked_support = git_bytes("show", f"{options.expected_harness_commit}:tests/ownership_vm_acceptance_support.py")
    if entrypoint_source != tracked_entrypoint:
        raise SystemExit("BLOCKED: executing entrypoint bytes differ from the pinned commit")
    if support_source != tracked_support:
        raise SystemExit("BLOCKED: support module source bytes differ from the pinned commit")

    # Replace any module preloaded by sitecustomize and execute only source bytes
    # already verified above. Never consult a timestamp-based or hash-based .pyc.
    module_name = "ownership_vm_acceptance_support"
    module = types.ModuleType(module_name)
    module.__file__ = str(expected_support)
    module.__cached__ = None
    module.__loader__ = None
    module.__package__ = ""
    module.__spec__ = None
    module.__pinned_source_sha256__ = hashlib.sha256(support_source).hexdigest()
    module.__pinned_harness_commit__ = options.expected_harness_commit
    module.__pinned_harness_tree__ = options.expected_harness_tree
    sys.modules[module_name] = module
    try:
        exec(compile(support_source, str(expected_support), "exec", dont_inherit=True), module.__dict__)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    module.__cached__ = None
    module.__pinned_source_sha256__ = hashlib.sha256(support_source).hexdigest()
    module.__pinned_harness_commit__ = options.expected_harness_commit
    module.__pinned_harness_tree__ = options.expected_harness_tree


_bootstrap_pinned_support_module(
    protected_commands={"list", "validate", "plan", "run", "report"},
    default_harness_repo=Path(__file__).resolve().parents[1],
)

from ownership_vm_acceptance_support import (
    AcceptanceError, EvidenceError, EvidenceStore, EXPECTED_ACCEPTANCE_COMMIT,
    EXPECTED_ACCEPTANCE_TREE, PILOT_UNITS, boot_changed, check_systemd_vm,
    current_boot_id, machine_identity_hash, require_pristine_systemd,
    run_fixed, safe_read_file, sanitize_value, utc_now, validate_preflight_record,
    validate_acceptance_checkout, validate_executed_harness_tools, validate_scenario_evidence, verify_assertions,
)

RUNNER_VERSION = 1
DEFAULT_SOURCE_REPO = Path("/opt/server-deployment")
DEFAULT_EVIDENCE_ROOT = Path("/var/lib/server-deployment/ownership-acceptance")
SENTINEL_PATH = Path("/etc/systemd/system/ownership-vm-unmanaged-sentinel.service")
SENTINEL_UNIT = SENTINEL_PATH.name
SYSTEMD_DIR = Path("/etc/systemd/system")
STATE_DIR = Path("/var/lib/server-deployment")
SERVICE = PILOT_UNITS[0]
TIMER = PILOT_UNITS[1]

VM04_STAGES = (
    "after_planned", "after_unit_create_0", "after_unit_create_1",
    "after_daemon_reload", "after_pre_enable_readback", "after_enable",
    "after_config_persisted", "after_readback", "after_active_commit",
)
VM05_STAGES = (
    "after_compensation_disable", "after_compensation_config_persisted",
    "after_compensation_config_readback", "after_compensation_readback",
    "after_compensation_recovery_commit",
)
VM06_VARIANTS = ("content", "inode", "symlink", "hardlink", "owner_mode", "dropin", "stale")

CASES = {
    "VM-01": {
        "title": "Create, independent read-back and ACTIVE",
        "prerequisites": ("preflight pristine", "both pilot units absent", "ownership ledger absent"),
        "side_effects": ("create two pilot unit fragments", "systemctl daemon-reload", "systemctl enable --now pilot timer", "write scheduler config and ownership ledger"),
        "subcases": (),
    },
    "VM-02": {
        "title": "Disable without deleting owned resources",
        "prerequisites": ("VM-01 PASS or exact ACTIVE owned state", "pilot pair owned and ACTIVE"),
        "side_effects": ("write enabled=false config", "systemctl disable --now pilot timer", "update ledger evidence without deleting unit files"),
        "subcases": (),
    },
    "VM-03": {
        "title": "Uncertain enable result and compensation",
        "prerequisites": ("complete ACTIVE ownership records", "clean unit identity read-back"),
        "side_effects": ("one real systemctl enable --now call returns injected failure after real success", "real compensation disable", "explicit DISABLE recovery"),
        "subcases": (),
    },
    "VM-04": {
        "title": "Nine activation transaction process-crash boundaries",
        "prerequisites": ("pristine snapshot restored before each stage", "pilot units and ownership ledger absent", "reboot after crash before --resume"),
        "side_effects": ("spawn a separate child process", "call real configure entrypoint", "os._exit at one existing fault_hook boundary", "reboot guest", "explicit ENABLE recovery except after_active_commit"),
        "subcases": VM04_STAGES,
    },
    "VM-05": {
        "title": "Five compensation process-crash boundaries",
        "prerequisites": ("owned ACTIVE baseline restored before first stage", "reboot after crash before --resume"),
        "side_effects": ("activate real timer, inject one primary failure, crash in compensation child", "reboot guest", "verify RECOVERY_REQUIRED", "explicit DISABLE recovery"),
        "subcases": VM05_STAGES,
    },
    "VM-06": {
        "title": "Adversarial drift rejection",
        "prerequisites": ("exact ACTIVE pilot baseline", "restore active snapshot before each variant"),
        "side_effects": ("mutate a pilot fragment/drop-in only", "invoke real verify_active gate", "verify RECOVERY_REQUIRED and no automatic repair"),
        "subcases": VM06_VARIANTS,
    },
    "VM-07": {
        "title": "Refuse automatic adoption; require explicit initialization and adoption",
        "prerequisites": ("pristine baseline", "no pilot unit files or ownership ledger"),
        "side_effects": ("create only the two exact test unit files", "systemctl daemon-reload", "ordinary configure must refuse", "explicit typed ledger initialization", "explicit typed adoption"),
        "subcases": (),
    },
    "VM-08": {
        "title": "Unmanaged sentinel preservation through disable, recovery and drift",
        "prerequisites": ("exact ACTIVE pilot baseline", "sentinel path absent"),
        "side_effects": ("create one unmanaged sentinel file", "disable", "interrupt activation after PLANNED", "explicit DISABLE recovery", "reactivate then trigger drift rejection", "compare sentinel metadata and bytes"),
        "subcases": (),
    },
}

REQUIRED_ASSERTIONS = {
    "VM-01": {
        "planned_observed", "configure_active", "service_identity_readback",
        "timer_identity_readback", "systemd_readback_properties", "execstart_exact",
        "timer_calendar_and_binding", "unit_file_metadata", "ledger_active",
        "shared_operation_id", "scheduler_config_enabled",
    },
    "VM-02": {
        "disable_entrypoint", "timer_inactive", "timer_disabled",
        "unit_files_preserved", "unit_hashes_preserved", "ledger_ownership_active",
        "scheduler_config_disabled",
    },
    "VM-03": {
        "one_real_enable_intercepted", "real_enable_succeeded_before_error",
        "real_enable_applied", "synthetic_error_observed",
        "compensation_config_disabled", "compensation_timer_inactive",
        "compensation_timer_disabled", "recovery_required_recorded",
        "explicit_disable_recovery", "ownership_active_after_recovery",
    },
    "VM-04": {"child_crashed_at_requested_boundary", "reboot_observed", "recovery_or_active_state_verified", "active_readback_after_recovery"},
    "VM-05": {"child_crashed_at_requested_boundary", "reboot_observed", "recovery_required_verified", "explicit_disable_recovery", "disabled_state_verified"},
    "VM-06": {"drift_was_rejected", "recovery_required_recorded", "drift_was_not_repaired", "unmanaged_sentinel_unchanged", "unmanaged_sentinel_systemd_unchanged"},
    "VM-07": {"preexisting_units_refused", "ledger_not_auto_created", "explicit_ledger_initialization", "explicit_adoption", "unit_bytes_unchanged", "systemd_state_unchanged"},
    "VM-08": {"sentinel_created_exclusively", "disable_preserved_sentinel", "recovery_preserved_sentinel", "drift_preserved_sentinel", "sentinel_systemd_unchanged"},
}


class RunnerError(RuntimeError):
    pass


def _assertion(identifier: str, expected: Any, actual: Any) -> dict[str, Any]:
    return {"id": identifier, "expected": expected, "actual": sanitize_value(actual), "passed": actual == expected}


def _pass_assertion(identifier: str, expected: str, actual: Any, passed: bool) -> dict[str, Any]:
    return {
        "id": identifier, "expected": True, "actual": bool(passed),
        "observed": sanitize_value(actual), "expectation": expected,
        "passed": bool(passed),
    }


def _safe_file_observation(path: Path) -> dict[str, Any]:
    try:
        raw, info = safe_read_file(path, max_bytes=1024 * 1024, owner_uid=0)
        return {
            "state": "regular", "path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "uid": info.st_uid, "gid": info.st_gid, "mode": oct(stat.S_IMODE(info.st_mode)),
            "link_count": info.st_nlink, "device": info.st_dev, "inode": info.st_ino,
            "size_bytes": info.st_size, "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns,
        }
    except FileNotFoundError:
        return {"state": "absent", "path": str(path)}
    except Exception as exc:
        try:
            info = path.lstat()
            state = "symlink" if stat.S_ISLNK(info.st_mode) else "unsafe"
            return {"state": state, "path": str(path), "uid": info.st_uid,
                    "mode": oct(stat.S_IMODE(info.st_mode)), "link_count": info.st_nlink,
                    "error": type(exc).__name__}
        except OSError:
            return {"state": "unreadable", "path": str(path), "error": type(exc).__name__}


class SystemctlAdapter:
    """Fixed-binary adapter. Mutations are limited to the exact Ownership pilot."""
    MUTATIONS = {
        ("daemon-reload",),
        ("enable", "--now", TIMER),
        ("disable", "--now", TIMER),
    }
    READ_PREFIXES = {"show", "list-timers"}

    def __init__(self, *, allow_mutations: bool = False, log_path: Path | None = None):
        self.allow_mutations = allow_mutations
        self.log_path = Path(log_path) if log_path is not None else None
        self.commands: list[dict[str, Any]] = []

    def __call__(self, *args: str, check: bool = True):
        argv = tuple(str(arg) for arg in args)
        if not argv:
            raise RunnerError("empty systemctl invocation refused")
        mutating = argv in self.MUTATIONS
        if mutating and not self.allow_mutations:
            raise RunnerError(f"systemd mutation not authorised by current runner operation: {argv[0]}")
        if argv[0] not in self.READ_PREFIXES and not mutating:
            raise RunnerError(f"systemctl operation is outside the runner allowlist: {argv[0]}")
        positional = [item for item in argv[1:] if not item.startswith("-")]
        if argv[0] == "show" and (len(positional) != 1 or positional[0] not in (*PILOT_UNITS, SENTINEL_UNIT)):
            raise RunnerError("systemctl show may inspect only one exact Ownership pilot/sentinel unit")
        if argv[0] == "list-timers" and (len(positional) != 1 or positional[0] != TIMER):
            raise RunnerError("systemctl list-timers may inspect only the Ownership pilot timer")
        result = run_fixed(
            "systemctl", argv, timeout=60, max_output=512 * 1024,
            parent_death_signal=True,
        )
        record = {
            "argv": list(argv),
            "exit_code": result.returncode,
            "stdout_line_count": len(result.stdout.splitlines()),
            "stdout_bytes": len(result.stdout.encode("utf-8")),
            "stdout_sha256": hashlib.sha256(result.stdout.encode("utf-8")).hexdigest(),
            "stderr_present": bool(result.stderr),
            "stderr_bytes": len(result.stderr.encode("utf-8")),
            "stderr_sha256": hashlib.sha256(result.stderr.encode("utf-8")).hexdigest(),
            "mutating": mutating,
        }
        self.commands.append(record)
        if self.log_path is not None:
            _append_shared_child_log(str(self.log_path), record)
        import subprocess
        completed = subprocess.CompletedProcess(result.argv, result.returncode, result.stdout, result.stderr)
        if check and result.returncode != 0:
            raise RunnerError(f"systemctl {' '.join(argv)} failed with {result.returncode}: {result.stderr[:512]}")
        return completed


def _read_ledger(auto) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from ownership.store import OwnershipLedgerStore
    store = OwnershipLedgerStore(auto.STATE / "ownership")
    document, revision = store.load()
    return document, document.get("resources", [])


def _records_for_pilot(auto) -> list[dict[str, Any]]:
    _document, resources = _read_ledger(auto)
    return [
        item for item in resources
        if isinstance(item, dict)
        and item.get("resource_type") == "systemd_unit"
        and item.get("component") == "routing_source_auto_update"
        and item.get("identity", {}).get("unit_name") in PILOT_UNITS
    ]


def _read_systemctl_show(adapter: SystemctlAdapter, unit: str) -> dict[str, str]:
    result = adapter("show", unit, "--no-pager",
                     "--property=Id", "--property=LoadState", "--property=FragmentPath",
                     "--property=NeedDaemonReload", "--property=ActiveState", "--property=UnitFileState",
                     "--property=ExecStart", "--property=TimersCalendar", "--property=Unit",
                     "--property=DropInPaths", check=False)
    values = {"_exit_code": str(result.returncode)}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key] = value
    return values


def _get_snapshot(auto, adapter: SystemctlAdapter) -> dict[str, Any]:
    specs = auto._systemd_unit_specs("weekly")
    units = {}
    for spec in specs:
        units[spec["name"]] = {
            "file": _safe_file_observation(auto.SYSTEMD / spec["name"]),
            "systemd": _read_systemctl_show(adapter, spec["name"]),
        }
    try:
        config = auto.read_config()
    except Exception as exc:
        config = {"error": type(exc).__name__}
    try:
        records = _records_for_pilot(auto)
        ledger_state = {
            "record_count": len(records),
            "lifecycle": sorted({r.get("lifecycle") for r in records}),
            "unit_names": sorted(r.get("identity", {}).get("unit_name") for r in records),
            "operation_ids": sorted({r.get("ownership", {}).get("operation_id") for r in records}),
            "ownership_methods": sorted({r.get("ownership", {}).get("method") for r in records}),
        }
    except Exception as exc:
        ledger_state = {"error": type(exc).__name__}
    try:
        journal_result = run_fixed(
            "journalctl",
            ["--no-pager", "--output=short-iso", "--lines=60",
             "--unit", SERVICE, "--unit", TIMER, "--boot"],
            timeout=20, max_output=256 * 1024, parent_death_signal=True,
        )
        journal_state = {
            "exit_code": journal_result.returncode,
            "stdout_line_count": len(journal_result.stdout.splitlines()),
            "stdout_bytes": len(journal_result.stdout.encode("utf-8")),
            "stdout_sha256": hashlib.sha256(journal_result.stdout.encode("utf-8")).hexdigest(),
            "stderr_present": bool(journal_result.stderr),
            "stderr_sha256": hashlib.sha256(journal_result.stderr.encode("utf-8")).hexdigest(),
        }
    except AcceptanceError as exc:
        journal_state = {"available": False, "error": type(exc).__name__}
    return {
        "units": units, "scheduler_config": config, "ledger": ledger_state,
        "journal": journal_state,
        "unmanaged_sentinel": {
            "file": _safe_file_observation(SENTINEL_PATH),
            "systemd": _read_systemctl_show(adapter, SENTINEL_UNIT),
        },
    }


@contextlib.contextmanager
def _patched_updater(auto, adapter: SystemctlAdapter, *, fault_hook: Callable[[str], None] | None = None,
                     intercept_enable: Callable[..., Any] | None = None):
    import ownership.systemd_lifecycle as lifecycle_module
    original_systemctl = auto.systemctl
    original_factory = auto._systemd_lifecycle
    original_which = lifecycle_module.shutil_which_systemctl
    SystemdUnitLifecycle = lifecycle_module.SystemdUnitLifecycle
    original_default_systemctl = SystemdUnitLifecycle._default_systemctl

    def systemctl(*args, check=True):
        if intercept_enable is not None:
            result = intercept_enable(*args, check=check)
            if result is not None:
                return result
        return adapter(*args, check=check)

    def factory(specs):
        instance = original_factory(specs)
        instance.fault_hook = fault_hook or (lambda _stage: None)
        return instance

    auto.systemctl = systemctl
    auto._systemd_lifecycle = factory
    lifecycle_module.shutil_which_systemctl = lambda: __import__(
        "ownership_vm_acceptance_support"
    ).secure_executable("systemctl")
    SystemdUnitLifecycle._default_systemctl = staticmethod(
        lambda *args: adapter(*args, check=False)
    )
    try:
        yield
    finally:
        auto.systemctl = original_systemctl
        auto._systemd_lifecycle = original_factory
        lifecycle_module.shutil_which_systemctl = original_which
        SystemdUnitLifecycle._default_systemctl = staticmethod(original_default_systemctl)



class _PinnedSourceTreeFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Import routing/ownership packages only from verified pinned Git blobs."""

    ROOTS = {"routing", "ownership"}
    MAX_SOURCE_BYTES = 4 * 1024 * 1024

    def __init__(self, source_repo: Path, commit: str):
        from ownership_vm_acceptance_support import secure_executable
        self.source_repo = Path(source_repo).resolve(strict=True)
        self.lib_root = self.source_repo / "lib"
        self.commit = commit
        self.git = secure_executable("git")
        self.git_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/nonexistent",
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.pending: dict[str, tuple[Path, bytes]] = {}

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        try:
            result = subprocess.run(
                [self.git, "-C", str(self.source_repo), *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.git_env,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RunnerError("pinned source Git lookup failed") from exc
        return result

    def find_spec(self, fullname, path=None, target=None):
        root = fullname.split(".", 1)[0]
        if root not in self.ROOTS:
            return None

        relative_module = fullname.replace(".", "/")
        candidates = (
            (f"{relative_module}/__init__.py", True),
            (f"{relative_module}.py", False),
        )
        selected = None
        for relative, is_package in candidates:
            object_path = f"lib/{relative}"
            probe = self._git("cat-file", "-e", f"{self.commit}:{object_path}")
            if probe.returncode == 0:
                selected = (relative, object_path, is_package)
                break

        if selected is None:
            raise ModuleNotFoundError(
                f"module is absent from pinned source tree: {fullname}",
                name=fullname,
            )

        relative, object_path, is_package = selected
        from ownership_vm_acceptance_support import safe_read_file
        source_path = self.lib_root / relative
        try:
            worktree_bytes, _info = safe_read_file(
                source_path,
                max_bytes=self.MAX_SOURCE_BYTES,
                owner_uid=os.geteuid(),
                allow_hardlinks=False,
            )
        except (OSError, AcceptanceError) as exc:
            raise RunnerError(f"pinned source file is unsafe: {relative}") from exc

        tracked = self._git("show", f"{self.commit}:{object_path}")
        if tracked.returncode != 0:
            raise RunnerError(f"pinned source object is unavailable: {object_path}")
        if worktree_bytes != tracked.stdout:
            raise RunnerError(f"source worktree differs from pinned Git bytes: {relative}")

        self.pending[fullname] = (source_path, tracked.stdout)
        return importlib.util.spec_from_loader(
            fullname,
            self,
            origin=str(source_path),
            is_package=is_package,
        )

    def exec_module(self, module):
        prepared = self.pending.pop(module.__name__, None)
        if prepared is None:
            raise RunnerError(f"no verified Git source prepared for {module.__name__}")
        source_path, source_bytes = prepared
        module.__file__ = str(source_path)
        module.__cached__ = None
        exec(
            compile(source_bytes, str(source_path), "exec", dont_inherit=True),
            module.__dict__,
        )


def _install_pinned_source_tree_importer(
    source_repo: Path,
    expected_commit: str,
):
    """Purge ambient modules and install a no-bytecode loader for tested packages."""
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        raise RunnerError("source-under-test commit must be a full lowercase Git SHA")

    finder = _PinnedSourceTreeFinder(source_repo, expected_commit)
    for name in tuple(sys.modules):
        if name in finder.ROOTS or any(
            name.startswith(root + ".") for root in finder.ROOTS
        ):
            sys.modules.pop(name, None)

    sys.dont_write_bytecode = True
    sys.meta_path.insert(0, finder)
    return finder


def _load_updater(source_repo: Path):
    from ownership_vm_acceptance_support import safe_read_file
    identity = validate_acceptance_checkout(source_repo)
    if os.environ.get("STATE_DIR") not in (None, "", str(STATE_DIR)):
        raise RunnerError("STATE_DIR override is forbidden; runner only accepts /var/lib/server-deployment")
    for name in ("SD_RU_ZONE_FILE", "SD_RU_IPV6_ZONE_FILE"):
        if os.environ.get(name):
            raise RunnerError(f"{name} override is forbidden in Ownership VM acceptance")
    os.environ["STATE_DIR"] = str(STATE_DIR)

    # -S is used by the trusted launcher to disable sitecustomize and ambient
    # site imports. Add only Ubuntu's root-owned apt package directory for the
    # declared python3-yaml dependency; never add the source checkout to sys.path.
    dist_packages = Path("/usr/lib/python3/dist-packages")
    try:
        info = dist_packages.stat(follow_symlinks=False)
        yaml_init = dist_packages / "yaml" / "__init__.py"
        if (
            not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            raise RunnerError("system Python package directory is not root-owned and protected")
        safe_read_file(yaml_init, max_bytes=1024 * 1024, owner_uid=0, allow_hardlinks=False)
    except (OSError, AcceptanceError) as exc:
        raise RunnerError("root-owned Ubuntu python3-yaml package is unavailable") from exc
    if str(dist_packages) not in sys.path:
        sys.path.insert(0, str(dist_packages))
    for name in tuple(sys.modules):
        if name == "yaml" or name.startswith("yaml."):
            sys.modules.pop(name, None)

    _install_pinned_source_tree_importer(source_repo, identity["commit"])
    try:
        return importlib.import_module("routing.source_auto_update")
    except (ImportError, OSError, AcceptanceError) as exc:
        raise RunnerError("could not load exact pinned source_auto_update and routing/ownership dependencies") from exc


def _create_exclusive_file(path: Path, payload: bytes, *, mode: int = 0o644) -> os.stat_result:
    from ownership_vm_acceptance_support import open_directory_nofollow
    parent_fd = open_directory_nofollow(path.parent, expected_uid=0)
    fd = -1
    try:
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                     mode, dir_fd=parent_fd)
        os.fchown(fd, 0, 0)
        os.fchmod(fd, mode)
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise RunnerError("short write while creating test-owned file")
            view = view[written:]
        os.fsync(fd)
        result = os.fstat(fd)
        return result
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)


def _typed_confirmation(expected: str) -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise RunnerError("live run requires an interactive controlling TTY")
    print(f"Confirm this disposable-VM operation by typing exactly: {expected}")
    answer = input("> ")
    if answer != expected:
        raise RunnerError("typed confirmation did not match; no scenario operation started")


def _records_are(auto, expected: str) -> tuple[bool, list[dict[str, Any]]]:
    records = _records_for_pilot(auto)
    return len(records) == 2 and {r.get("lifecycle") for r in records} == {expected}, records


def _lifecycle_for_verification(auto, adapter: SystemctlAdapter):
    from ownership.store import OwnershipLedgerStore
    from ownership.systemd_lifecycle import SystemdUnitLifecycle
    store = OwnershipLedgerStore(auto.STATE / "ownership")
    return SystemdUnitLifecycle(store, systemd_dir=auto.SYSTEMD, systemctl=adapter)


def _verify_readback(auto, adapter: SystemctlAdapter, *, timer_active: bool) -> list[dict[str, Any]]:
    specs = auto._systemd_unit_specs("weekly")
    lifecycle = _lifecycle_for_verification(auto, adapter)
    return lifecycle._readback(specs, timer_active=timer_active)


def _verify_file_metadata(auto) -> bool:
    for name in PILOT_UNITS:
        path = auto.SYSTEMD / name
        raw, info = safe_read_file(path, max_bytes=256 * 1024, owner_uid=0)
        if info.st_uid != 0 or info.st_gid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o644:
            return False
    return True


def _operation_ids(records: list[dict[str, Any]]) -> set[str]:
    return {r.get("ownership", {}).get("operation_id") for r in records}


def _verify_timer_disabled(adapter: SystemctlAdapter) -> tuple[bool, bool]:
    props = _read_systemctl_show(adapter, TIMER)
    return props.get("ActiveState") == "inactive", props.get("UnitFileState") == "disabled"


def _append_shared_child_log(log_path: str | None, entry: dict[str, Any]) -> None:
    if not log_path:
        return
    raw = json.dumps(sanitize_value(entry), sort_keys=True).encode("utf-8") + b"\n"
    from ownership_vm_acceptance_support import open_directory_nofollow
    path = Path(log_path)
    parent_fd = open_directory_nofollow(path.parent, expected_uid=0, required_mode=0o700)
    try:
        fd = os.open(path.name, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
                raise RunnerError("child command log has unsafe type, owner, link count or mode")
            view = memoryview(raw)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise RunnerError("short write to child command log")
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)


@contextlib.contextmanager
def _sigterm_as_runner_error():
    """Convert SIGTERM into a controlled runner exception so BLOCKED evidence can be written."""
    previous = signal.getsignal(signal.SIGTERM)

    def interrupted(signum, _frame):
        raise RunnerError(f"runner received signal {signum}; live operation outcome is uncertain")

    signal.signal(signal.SIGTERM, interrupted)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _set_parent_death_signal() -> None:
    """Make a forked scenario worker exit if its supervising runner process dies."""
    parent_pid = os.getppid()
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.restype = ctypes.c_int
    if prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        error_number = ctypes.get_errno()
        raise RunnerError(f"could not install parent-death signal: errno={error_number}")
    if os.getppid() != parent_pid:
        os.kill(os.getpid(), signal.SIGTERM)


def _crash_child(source_repo: Path, stage: str, case: str, exit_code: int, log_path: str | None) -> None:
    """Fork-only worker: invokes the real updater entrypoint and exits at a real lifecycle hook."""
    try:
        _set_parent_death_signal()
        validate_acceptance_checkout(source_repo)
        auto = _load_updater(source_repo)
        adapter = SystemctlAdapter(allow_mutations=True, log_path=Path(log_path) if log_path else None)
        def hook(name: str) -> None:
            if case == "VM-05" and name == "after_config_persisted":
                raise RuntimeError("Ownership VM-05 injected primary activation failure")
            if name == stage:
                os._exit(exit_code)

        with _patched_updater(auto, adapter, fault_hook=hook):
            auto.configure(True, "weekly")
        os._exit(3)
    except BaseException:
        os._exit(4)


def _spawn_crash(source_repo: Path, stage: str, case: str, exit_code: int, log_path: Path) -> tuple[int, bool]:
    if os.name != "posix" or "fork" not in multiprocessing.get_all_start_methods():
        raise RunnerError("process-crash acceptance requires POSIX fork")
    from ownership_vm_acceptance_support import open_directory_nofollow
    parent_fd = open_directory_nofollow(log_path.parent, expected_uid=0, required_mode=0o700)
    try:
        fd = os.open(log_path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                     0o600, dir_fd=parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            os.close(fd)
            raise RunnerError("crash command log file has unsafe metadata")
        os.close(fd)
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)
    context = multiprocessing.get_context("fork")
    process = context.Process(target=_crash_child, args=(source_repo, stage, case, exit_code, str(log_path)))
    try:
        process.start()
        process.join(120)
    except BaseException:
        # A SIGTERM/KeyboardInterrupt in the supervising runner must not leave
        # a forked lifecycle worker running without its evidence collector.
        if process.pid is not None and process.is_alive():
            process.terminate()
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(5)
        raise
    timed_out = process.is_alive()
    if timed_out:
        process.terminate()
        process.join(5)
        if process.is_alive():
            process.kill()
            process.join(5)
    return int(process.exitcode if process.exitcode is not None else -1), timed_out


def _read_child_log(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    raw, _ = safe_read_file(path, max_bytes=1024 * 1024, owner_uid=0, required_mode=0o600)
    result = []
    for line in raw.splitlines():
        try:
            item = json.loads(line.decode("utf-8"))
            if isinstance(item, dict):
                result.append(sanitize_value(item))
        except (json.JSONDecodeError, UnicodeError):
            raise RunnerError("child command log contains malformed JSON")
    return result


class OwnershipAcceptanceRunner:
    def __init__(self, *, source_repo: Path, harness_repo: Path, evidence_dir: Path,
                 expected_harness_commit: str, expected_harness_tree: str,
                 snapshot_id: str | None, acknowledgement: str | None):
        self.source_repo = Path(source_repo)
        self.harness_repo = Path(harness_repo)
        self.expected_harness_commit = expected_harness_commit
        self.expected_harness_tree = expected_harness_tree
        self.store = EvidenceStore(Path(evidence_dir), owner_uid=0, mode=0o700)
        self.preflight = validate_preflight_record(
            self.store, source_repo=self.source_repo, harness_repo=self.harness_repo,
            expected_harness_commit=self.expected_harness_commit,
            expected_harness_tree=self.expected_harness_tree,
        )
        if snapshot_id is not None and snapshot_id != self.preflight["snapshot_id"]:
            raise RunnerError("requested snapshot ID differs from the preflight-attested snapshot ID")
        self.snapshot_id = self.preflight["snapshot_id"]
        self.acknowledgement = acknowledgement
        self.started_at = utc_now()
        self.boot_before = current_boot_id()
        self.machine_id = machine_identity_hash()
        if self.acknowledgement != "I_CONFIRM_DISPOSABLE_VM":
            raise RunnerError("--confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM is required")
        if not self.snapshot_id:
            raise RunnerError("snapshot ID is required for every live run")
        _typed_confirmation("RUN OWNERSHIP ACCEPTANCE LIVE TEST")
        if machine_identity_hash() != self.preflight["machine_id_sha256"]:
            raise RunnerError("VM machine identity changed after preflight")
        if check_systemd_vm().get("virtualization") != self.preflight["environment"]["systemd"].get("virtualization"):
            raise RunnerError("VM virtualization identity differs from preflight")
        from ownership_vm_acceptance_support import validate_marker, collect_resource_limits, require_server_profile
        validate_marker(ack=self.acknowledgement)
        require_server_profile()
        collect_resource_limits()
        self.adapter = SystemctlAdapter(allow_mutations=True)
        self.active_marker: str | None = None
        self.auto = _load_updater(self.source_repo)

    @property
    def run_id(self) -> str:
        return self.preflight["run_id"]

    def _base_evidence(self, case: str, subcase: str | None, phase: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "scenario_id": case,
            "subcase": subcase,
            "phase": phase,
            "run_id": self.run_id,
            "started_at_utc": self.started_at,
            "completed_at_utc": None,
            "acceptance_commit": EXPECTED_ACCEPTANCE_COMMIT,
            "acceptance_tree": EXPECTED_ACCEPTANCE_TREE,
            "harness_commit": self.preflight["harness_commit"],
            "vm_id": self.preflight["vm_id"],
            "snapshot_id": self.snapshot_id,
            "environment": self.preflight["environment"],
            "prerequisites": list(CASES[case]["prerequisites"]),
            "operations": [],
            "observations_before": {},
            "observations_after": {},
            "assertions": [],
            "exit_codes": [],
            "evidence_files": (
                [self.active_marker, self.active_marker + ".sha256"]
                if self.active_marker else []
            ),
            "invocation_marker": self.active_marker,
            "result": "NOT_RUN",
            "recovery_pending": False,
            "requires_snapshot_restore": False,
        }

    def _record(self, evidence: dict[str, Any], filename: str) -> dict[str, Any]:
        evidence["completed_at_utc"] = utc_now()
        evidence["operations"].extend(self.adapter.commands)
        if not evidence["exit_codes"]:
            evidence["exit_codes"] = [item.get("exit_code") for item in self.adapter.commands
                                      if isinstance(item.get("exit_code"), int)]
        required = REQUIRED_ASSERTIONS[evidence["scenario_id"]]
        if evidence["result"] == "PASS":
            try:
                if not verify_assertions(evidence["assertions"], required):
                    evidence["result"] = "FAIL"
            except EvidenceError:
                evidence["result"] = "BLOCKED"
                evidence["recovery_pending"] = True
        marker_files = (
            [self.active_marker, self.active_marker + ".sha256"]
            if self.active_marker else []
        )
        evidence["evidence_files"] = [*marker_files, filename, filename + ".sha256"]
        evidence["invocation_marker"] = self.active_marker
        path = self.store.write(filename, evidence)
        return evidence

    def _begin(self, case: str, subcase: str | None, *, needs_snapshot: bool) -> None:
        if case not in CASES:
            raise RunnerError("unknown scenario")
        if needs_snapshot:
            _typed_confirmation(f"CONFIRM SNAPSHOT RESTORED {self.snapshot_id} FOR {case} {subcase or 'main'}")
        _typed_confirmation("CONFIRM SIDE EFFECTS FOR " + case + ((" " + subcase) if subcase else ""))

    def _next_subcase(self, case: str, phase: str) -> str | None:
        for item in CASES[case]["subcases"]:
            if case in {"VM-04", "VM-05"}:
                crash_file = case_filename(case, item, "crash")
                resume_file = case_filename(case, item, "resume")
                if phase == "crash" and not (self.store.path / crash_file).exists():
                    return item
                if phase == "resume" and (self.store.path / crash_file).exists() and not (self.store.path / resume_file).exists():
                    return item
            else:
                evidence_file = case_filename(case, item, "complete")
                if not (self.store.path / evidence_file).exists():
                    return item
        return None

    def _ensure_no_unresolved_recovery(self, case: str, subcase: str | None, *, resume: bool) -> None:
        for path in sorted(self.store.path.glob("vm0[45]-*-crash.json")):
            item = self.store.read(path.name)
            if item.get("recovery_pending") is not True:
                continue
            pending_case, pending_subcase = item.get("scenario_id"), item.get("subcase")
            resume_name = case_filename(pending_case, pending_subcase, "resume")
            resume_path = self.store.path / resume_name
            if resume_path.exists():
                resume_item = self.store.read(resume_name)
                try:
                    validate_scenario_evidence(
                        resume_item, run_id=self.run_id, scenario_id=pending_case,
                        expected_harness_commit=self.preflight["harness_commit"],
                        expected_vm_id=self.preflight["vm_id"],
                        expected_snapshot_id=self.preflight["snapshot_id"],
                        evidence_filename=resume_name,
                        expected_phase="resume", expected_subcase=pending_subcase,
                        required_assertions=REQUIRED_ASSERTIONS[pending_case],
                    )
                except EvidenceError as exc:
                    raise RunnerError(f"prior crash recovery evidence is invalid: {resume_name}") from exc
                if resume_item.get("result") == "PASS":
                    continue
            is_this_resume = resume and pending_case == case and pending_subcase == subcase
            if not is_this_resume:
                raise RunnerError(
                    f"unresolved crash recovery blocks further scenarios: {path.name}; "
                    "complete the matching --resume after reboot or restore the documented snapshot"
                )

    def _ensure_no_incomplete_invocations(
        self, *, current_marker: str, case: str, subcase: str | None,
        phase: str, resume: bool,
    ) -> None:
        """Fail closed on an orphaned start marker or an unresolved prior case."""
        marker_names = set()
        for path in self.store.path.iterdir():
            if path.name.startswith("started-") and path.name.endswith(".json"):
                marker_names.add(path.name)
            elif path.name.startswith("started-") and path.name.endswith(".json.sha256"):
                marker_names.add(path.name.removesuffix(".sha256"))
        for marker_name in sorted(marker_names):
            if marker_name == current_marker:
                raise RunnerError(f"start marker already exists; this invocation cannot be repeated: {marker_name}")
            if not _has_complete_evidence_pair(self.store.path, marker_name):
                raise RunnerError(
                    f"orphaned/incomplete start marker blocks further scenarios: {marker_name}; "
                    "preserve evidence, restore the disposable snapshot and create a new preflight run"
                )
            try:
                marker = self.store.read(marker_name)
            except (EvidenceError, OSError) as exc:
                raise RunnerError(f"start marker failed integrity validation: {marker_name}") from exc
            final_name = marker.get("evidence_filename")
            if not isinstance(final_name, str):
                raise RunnerError(f"start marker has no final evidence filename: {marker_name}")
            try:
                EvidenceStore.validate_filename(final_name)
            except EvidenceError as exc:
                raise RunnerError(f"start marker contains an unsafe evidence filename: {marker_name}") from exc
            if marker_name != invocation_marker_filename(final_name):
                raise RunnerError(f"start marker filename does not match its payload: {marker_name}")
            identity = {
                "scenario_id": case_filename_to_scenario(final_name),
                "run_id": self.run_id,
                "acceptance_commit": EXPECTED_ACCEPTANCE_COMMIT,
                "acceptance_tree": EXPECTED_ACCEPTANCE_TREE,
                "harness_commit": self.preflight["harness_commit"],
                "vm_id": self.preflight["vm_id"],
                "snapshot_id": self.snapshot_id,
            }
            if any(marker.get(key) != value for key, value in identity.items()):
                raise RunnerError(f"start marker identity does not match the current run: {marker_name}")
            if marker.get("state") != "STARTED":
                raise RunnerError(f"start marker has an unknown state: {marker_name}")
            if not _has_complete_evidence_pair(self.store.path, final_name):
                raise RunnerError(
                    f"scenario was interrupted after its start marker but before final evidence: {final_name}; "
                    "no automatic retry is allowed"
                )
            try:
                final = self.store.read(final_name)
                validate_scenario_evidence(
                    final, run_id=self.run_id, scenario_id=marker["scenario_id"],
                    expected_harness_commit=self.preflight["harness_commit"],
                    expected_vm_id=self.preflight["vm_id"],
                    expected_snapshot_id=self.snapshot_id,
                    evidence_filename=final_name,
                    expected_phase=marker["phase"],
                    expected_subcase=marker.get("subcase"),
                    require_no_subcase=marker.get("subcase") is None,
                    required_assertions=REQUIRED_ASSERTIONS[marker["scenario_id"]],
                )
            except (EvidenceError, OSError, KeyError) as exc:
                raise RunnerError(f"final scenario evidence is corrupt or incomplete: {final_name}") from exc
            if (
                final.get("run_id") != self.run_id
                or final.get("scenario_id") != marker.get("scenario_id")
                or final.get("subcase") != marker.get("subcase")
                or final.get("phase") != marker.get("phase")
                or final.get("invocation_marker") != marker_name
            ):
                raise RunnerError(f"final evidence is not bound to its start marker: {final_name}")
            if final.get("result") == "PASS" and final.get("recovery_pending") is False:
                continue
            if marker.get("phase") == "crash" and marker.get("scenario_id") in {"VM-04", "VM-05"}:
                resume_name = case_filename(marker["scenario_id"], marker.get("subcase"), "resume")
                if _has_complete_evidence_pair(self.store.path, resume_name):
                    try:
                        resumed = self.store.read(resume_name)
                        validate_scenario_evidence(
                            resumed, run_id=self.run_id, scenario_id=marker["scenario_id"],
                            expected_harness_commit=self.preflight["harness_commit"],
                            expected_vm_id=self.preflight["vm_id"],
                            expected_snapshot_id=self.snapshot_id,
                            evidence_filename=resume_name, expected_phase="resume",
                            expected_subcase=marker.get("subcase"),
                            required_assertions=REQUIRED_ASSERTIONS[marker["scenario_id"]],
                        )
                        if (
                            resumed.get("result") == "PASS"
                            and resumed.get("recovery_pending") is False
                            and resumed.get("invocation_marker") == invocation_marker_filename(resume_name)
                        ):
                            continue
                    except (EvidenceError, OSError, KeyError):
                        pass
            is_matching_resume = (
                resume and marker.get("scenario_id") == case
                and marker.get("subcase") == subcase
                and marker.get("phase") == "crash" and phase == "resume"
                and final.get("result") == "BLOCKED"
                and final.get("recovery_pending") is True
            )
            if not is_matching_resume:
                raise RunnerError(
                    f"prior scenario remains BLOCKED or recovery-pending: {final_name}; "
                    "complete its matching reboot/recovery path or restore the documented snapshot"
                )

    def _revalidate_live_gates(self) -> None:
        if os.geteuid() != 0:
            raise RunnerError("live scenario execution requires root")
        from ownership_vm_acceptance_support import validate_marker, validate_no_secret_environment, require_server_profile, collect_resource_limits
        validate_no_secret_environment()
        validate_marker(ack=self.acknowledgement)
        current = validate_preflight_record(
            self.store, source_repo=self.source_repo, harness_repo=self.harness_repo,
            expected_harness_commit=self.expected_harness_commit,
            expected_harness_tree=self.expected_harness_tree,
            expected_vm_id=self.preflight["vm_id"], expected_snapshot_id=self.snapshot_id,
        )
        if (
            current["run_id"] != self.run_id
            or current["harness_commit"] != self.preflight["harness_commit"]
            or current["harness_tree"] != self.preflight["harness_tree"]
        ):
            raise RunnerError("preflight run/harness identity changed since runner initialization")
        require_server_profile()
        collect_resource_limits()
        vm = check_systemd_vm()
        if vm.get("virtualization") != self.preflight["environment"]["systemd"].get("virtualization"):
            raise RunnerError("VM virtualization identity differs from preflight")
        if current_boot_id() != self.boot_before:
            raise RunnerError("VM rebooted after runner initialization; reinitialize runner before scenario")

    def _preflight_clean(self) -> None:
        require_pristine_systemd(systemctl=lambda args: self.adapter(*args, check=False))
        if (STATE_DIR / "ownership").exists() or (STATE_DIR / "ownership").is_symlink():
            raise RunnerError("ownership ledger directory exists; pristine scenario refuses to continue")

    def _preflight_owned_active(self, *, require_timer_active: bool = False) -> None:
        records = _records_for_pilot(self.auto)
        if len(records) != 2 or {r.get("lifecycle") for r in records} != {"ACTIVE"}:
            raise RunnerError("scenario requires both pilot ownership records in ACTIVE")
        _verify_readback(self.auto, self.adapter, timer_active=require_timer_active)

    def _preflight_active(self) -> None:
        self._preflight_owned_active(require_timer_active=True)

    def run(self, case: str, *, subcase: str | None = None, resume: bool = False) -> dict[str, Any]:
        if case not in CASES:
            raise RunnerError(f"unknown case: {case}")
        if case in {"VM-04", "VM-05", "VM-06"} and subcase is None:
            phase = "resume" if resume and case in {"VM-04", "VM-05"} else (
                "crash" if case in {"VM-04", "VM-05"} else "complete"
            )
            subcase = self._next_subcase(case, phase)
            if subcase is None:
                raise RunnerError(f"{case} all defined subcases already have evidence; use report")
        if case in {"VM-04", "VM-05", "VM-06"}:
            allowed = CASES[case]["subcases"]
            if subcase not in allowed:
                raise RunnerError(f"{case} requires --subcase from: {', '.join(allowed)}")
        elif subcase is not None:
            raise RunnerError(f"{case} does not accept --subcase")
        if resume and case not in {"VM-04", "VM-05"}:
            raise RunnerError("--resume is supported only for VM-04 and VM-05")
        phase = "resume" if resume and case in {"VM-04", "VM-05"} else (
            "crash" if case in {"VM-04", "VM-05"} else "complete"
        )
        evidence_name = case_filename(case, subcase, phase)
        marker_name = invocation_marker_filename(evidence_name)
        for name in (evidence_name, evidence_name + ".sha256", marker_name, marker_name + ".sha256"):
            if (self.store.path / name).exists() or (self.store.path / name).is_symlink():
                raise RunnerError(f"evidence already exists for this invocation; repeated run is refused: {name}")
        self._ensure_no_unresolved_recovery(case, subcase, resume=resume)
        self._ensure_no_incomplete_invocations(
            current_marker=marker_name, case=case, subcase=subcase, phase=phase, resume=resume,
        )
        needs_snapshot = case in {"VM-01", "VM-06", "VM-07", "VM-08"} or (case in {"VM-04", "VM-05"} and not resume)
        self._revalidate_live_gates()
        self._begin(case, subcase, needs_snapshot=needs_snapshot)
        with _sigterm_as_runner_error():
            try:
                self._revalidate_live_gates()
                self.active_marker = marker_name
                marker_payload = {
                    "schema_version": 1,
                    "state": "STARTED",
                    "scenario_id": case,
                    "subcase": subcase,
                    "phase": phase,
                    "run_id": self.run_id,
                    "started_at_utc": utc_now(),
                    "acceptance_commit": EXPECTED_ACCEPTANCE_COMMIT,
                    "acceptance_tree": EXPECTED_ACCEPTANCE_TREE,
                    "harness_commit": self.preflight["harness_commit"],
                    "vm_id": self.preflight["vm_id"],
                    "snapshot_id": self.snapshot_id,
                    "evidence_filename": evidence_name,
                    "boot_id": current_boot_id(),
                }
                # This immutable start marker commits before any lifecycle side
                # effect. SIGKILL/power loss leaves marker-without-final-evidence,
                # which the report and future runner invocations treat as BLOCKED.
                self.store.write(marker_name, marker_payload)
                if case == "VM-01":
                    return self.vm01()
                if case == "VM-02":
                    return self.vm02()
                if case == "VM-03":
                    return self.vm03()
                if case == "VM-04":
                    return self.vm04(subcase or "", resume=resume)
                if case == "VM-05":
                    return self.vm05(subcase or "", resume=resume)
                if case == "VM-06":
                    return self.vm06(subcase or "")
                if case == "VM-07":
                    return self.vm07()
                if case == "VM-08":
                    return self.vm08()
                raise RunnerError("scenario dispatch failed")
            except Exception as exc:
                # Preserve a durable BLOCKED record whenever execution failed
                # after typed authorization but before the scenario verifier
                # could publish evidence. A declined confirmation creates none.
                for name in (evidence_name, evidence_name + ".sha256"):
                    if (self.store.path / name).exists() or (self.store.path / name).is_symlink():
                        raise
                blocked = self._base_evidence(case, subcase, phase)
                blocked["completed_at_utc"] = utc_now()
                blocked["result"] = "BLOCKED"
                blocked["recovery_pending"] = True
                blocked["operations"] = [
                    *self.adapter.commands,
                    {"operation": "runner_aborted_before_verifier", "error_type": type(exc).__name__,
                     "error": sanitize_value(str(exc))},
                ]
                if not blocked["observations_before"]:
                    blocked["observations_before"] = {"capture": "not_completed"}
                if not blocked["observations_after"]:
                    blocked["observations_after"] = {"capture": "not_completed"}
                blocked["exit_codes"] = [
                    item.get("exit_code") for item in self.adapter.commands
                    if isinstance(item.get("exit_code"), int)
                ]
                blocked["invocation_marker"] = marker_name
                blocked["evidence_files"] = [
                    marker_name, marker_name + ".sha256",
                    evidence_name, evidence_name + ".sha256",
                ]
                self.store.write(evidence_name, blocked)
                return blocked

    def vm01(self) -> dict[str, Any]:
        evidence = self._base_evidence("VM-01", None, "complete")
        self._preflight_clean()
        evidence["prerequisites"].append("clean pilot/systemd/ledger baseline verified")
        evidence["observations_before"] = _get_snapshot(self.auto, self.adapter)
        planned = {"observed": False, "states": []}

        def hook(stage: str) -> None:
            if stage == "after_planned":
                _doc, records = _read_ledger(self.auto)
                pilot = [r for r in records if r.get("identity", {}).get("unit_name") in PILOT_UNITS]
                planned["observed"] = len(pilot) == 2
                planned["states"] = sorted(r.get("lifecycle") for r in pilot)

        with _patched_updater(self.auto, self.adapter, fault_hook=hook):
            result = self.auto.configure(True, "weekly")
        evidence["operations"].append({"entrypoint": "routing.source_auto_update.configure", "result": result})
        evidence["observations_after"] = _get_snapshot(self.auto, self.adapter)
        readback = _verify_readback(self.auto, self.adapter, timer_active=True)
        records = _records_for_pilot(self.auto)
        unit_metadata_ok = _verify_file_metadata(self.auto)
        scheduler_enabled = self.auto.read_config().get("enabled") is True
        service_props = evidence["observations_after"]["units"][SERVICE]["systemd"]
        timer_props = evidence["observations_after"]["units"][TIMER]["systemd"]
        service_evidence = next(item["evidence"] for item in readback
                                if item["identity"]["unit_name"] == SERVICE)
        timer_evidence = next(item["evidence"] for item in readback
                              if item["identity"]["unit_name"] == TIMER)
        service_evidence_kinds = {item["kind"] for item in service_evidence}
        timer_evidence_kinds = {item["kind"] for item in timer_evidence}
        exact_systemd_properties = (
            service_props.get("LoadState") == "loaded"
            and service_props.get("NeedDaemonReload") == "no"
            and service_props.get("FragmentPath") == str(self.auto.SYSTEMD / SERVICE)
            and not service_props.get("DropInPaths", "").strip()
            and timer_props.get("LoadState") == "loaded"
            and timer_props.get("NeedDaemonReload") == "no"
            and timer_props.get("FragmentPath") == str(self.auto.SYSTEMD / TIMER)
            and not timer_props.get("DropInPaths", "").strip()
        )
        evidence["assertions"] = [
            _pass_assertion("planned_observed", "two PLANNED records at after_planned", planned,
                            planned["observed"] and planned["states"] == ["PLANNED", "PLANNED"]),
            _pass_assertion("configure_active", "AUTO_UPDATE_ENABLED/ACTIVE", result,
                            result.get("mode") == "AUTO_UPDATE_ENABLED" and result.get("ownership_lifecycle") == "ACTIVE"),
            _pass_assertion("service_identity_readback", "exact service identity", evidence["observations_after"]["units"].get(SERVICE, {}).get("systemd", {}).get("Id"),
                            evidence["observations_after"]["units"].get(SERVICE, {}).get("systemd", {}).get("Id") == SERVICE),
            _pass_assertion("timer_identity_readback", "exact timer identity", evidence["observations_after"]["units"].get(TIMER, {}).get("systemd", {}).get("Id"),
                            evidence["observations_after"]["units"].get(TIMER, {}).get("systemd", {}).get("Id") == TIMER),
            _pass_assertion("systemd_readback_properties", "both units loaded at exact FragmentPath with no stale manager state/drop-ins", exact_systemd_properties, exact_systemd_properties),
            _pass_assertion("execstart_exact", "read-back verified exact ExecStart and argv identity", sorted(service_evidence_kinds), "systemd_exec_start_identity_sha256" in service_evidence_kinds),
            _pass_assertion("timer_calendar_and_binding", "read-back verified one OnCalendar expression and exact service binding", sorted(timer_evidence_kinds), {"systemd_calendar_expression", "systemd_unit_binding"} <= timer_evidence_kinds),
            _pass_assertion("unit_file_metadata", "root:root 0644 single-link regular files",
                            unit_metadata_ok, unit_metadata_ok),
            _pass_assertion("ledger_active", "two ACTIVE records", sorted(r.get("lifecycle") for r in records),
                            len(records) == 2 and {r.get("lifecycle") for r in records} == {"ACTIVE"}),
            _pass_assertion("shared_operation_id", "one shared non-empty operation ID", sorted(_operation_ids(records)),
                            len(_operation_ids(records)) == 1 and None not in _operation_ids(records)),
            _pass_assertion("scheduler_config_enabled", "enabled=true", scheduler_enabled, scheduler_enabled),
        ]
        evidence["result"] = "PASS"
        return self._record(evidence, "vm01.json")

    def vm02(self) -> dict[str, Any]:
        evidence = self._base_evidence("VM-02", None, "complete")
        self._preflight_active()
        before = _get_snapshot(self.auto, self.adapter)
        before_hashes = {name: before["units"][name]["file"].get("sha256") for name in PILOT_UNITS}
        with _patched_updater(self.auto, self.adapter):
            result = self.auto.configure(False)
        after = _get_snapshot(self.auto, self.adapter)
        inactive, disabled = _verify_timer_disabled(self.adapter)
        records = _records_for_pilot(self.auto)
        hashes_after = {name: after["units"][name]["file"].get("sha256") for name in PILOT_UNITS}
        evidence["observations_before"], evidence["observations_after"] = before, after
        evidence["operations"].append({"entrypoint": "routing.source_auto_update.configure", "result": result})
        evidence["assertions"] = [
            _pass_assertion("disable_entrypoint", "AUTO_UPDATE_DISABLED", result,
                            result.get("mode") == "AUTO_UPDATE_DISABLED"),
            _pass_assertion("timer_inactive", "ActiveState=inactive", after["units"][TIMER]["systemd"].get("ActiveState"), inactive),
            _pass_assertion("timer_disabled", "UnitFileState=disabled", after["units"][TIMER]["systemd"].get("UnitFileState"), disabled),
            _pass_assertion("unit_files_preserved", "both pilot files exist", [after["units"][n]["file"]["state"] for n in PILOT_UNITS],
                            all(after["units"][n]["file"]["state"] == "regular" for n in PILOT_UNITS)),
            _pass_assertion("unit_hashes_preserved", "unit SHA-256 unchanged", hashes_after, hashes_after == before_hashes),
            _pass_assertion("ledger_ownership_active", "two ACTIVE ownership records", [r.get("lifecycle") for r in records],
                            len(records) == 2 and {r.get("lifecycle") for r in records} == {"ACTIVE"}),
            _pass_assertion("scheduler_config_disabled", "enabled=false", after["scheduler_config"].get("enabled"),
                            after["scheduler_config"].get("enabled") is False),
        ]
        evidence["result"] = "PASS"
        return self._record(evidence, "vm02.json")

    def vm03(self) -> dict[str, Any]:
        evidence = self._base_evidence("VM-03", None, "complete")
        self._preflight_owned_active(require_timer_active=False)
        inactive_before, disabled_before = _verify_timer_disabled(self.adapter)
        if not (inactive_before and disabled_before):
            raise RunnerError("VM-03 requires an ACTIVE ownership ledger with the timer already inactive and disabled")
        before = _get_snapshot(self.auto, self.adapter)
        real_systemctl = self.auto.systemctl
        intercepted = {
            "count": 0, "real_success": False,
            "active_after_real_enable": False, "enabled_after_real_enable": False,
        }

        def lost_enable_reply(*args, check=True):
            if tuple(args) == ("enable", "--now", TIMER) and intercepted["count"] == 0:
                intercepted["count"] += 1
                result = self.adapter(*args, check=False)
                intercepted["real_success"] = result.returncode == 0
                manager_state = _read_systemctl_show(self.adapter, TIMER)
                intercepted["active_after_real_enable"] = manager_state.get("ActiveState") == "active"
                intercepted["enabled_after_real_enable"] = manager_state.get("UnitFileState") == "enabled"
                result.returncode = 73
                result.stderr = "injected ambiguous command response after real systemctl success"
                if check:
                    raise self.auto.UpdateError(result.stderr)
                return result
            return self.adapter(*args, check=check)

        try:
            with _patched_updater(self.auto, self.adapter, intercept_enable=lost_enable_reply):
                try:
                    result = self.auto.configure(True, "weekly")
                    activation_error = "configure unexpectedly returned success"
                except Exception as exc:
                    result = None
                    activation_error = type(exc).__name__
        finally:
            self.auto.systemctl = real_systemctl
        compensated_state = _get_snapshot(self.auto, self.adapter)
        inactive, disabled = _verify_timer_disabled(self.adapter)
        recovery_records = _records_for_pilot(self.auto)
        recovery_seen = len(recovery_records) == 2 and {r.get("lifecycle") for r in recovery_records} == {"RECOVERY_REQUIRED"}
        compensated_verified = (
            recovery_seen and inactive and disabled
            and self.auto.read_config().get("enabled") is False
        )
        recovered = None
        recovered_records = recovery_records
        inactive2, disabled2 = inactive, disabled
        if compensated_verified:
            with _patched_updater(self.auto, self.adapter):
                self.auto.recover_existing_units(False)
            recovered = _get_snapshot(self.auto, self.adapter)
            recovered_records = _records_for_pilot(self.auto)
            inactive2, disabled2 = _verify_timer_disabled(self.adapter)
        evidence["observations_before"] = before
        evidence["observations_after"] = {"compensated": compensated_state, "recovered": recovered}
        evidence["operations"] = [{"entrypoint": "routing.source_auto_update.configure",
                                   "expected_error": activation_error,
                                   "enable_interception": {
                                       "count": intercepted["count"],
                                       "real_systemctl_exit_code": 0 if intercepted["real_success"] else None,
                                       "synthetic_return_code": 73,
                                   }},
                                  {"entrypoint": "routing.source_auto_update.recover_existing_units",
                                   "target": "DISABLE"}]
        evidence["assertions"] = [
            _pass_assertion("one_real_enable_intercepted", "one interception", intercepted["count"], intercepted["count"] == 1),
            _pass_assertion("real_enable_succeeded_before_error", "real systemctl enable succeeded", intercepted["real_success"], intercepted["real_success"]),
            _pass_assertion("real_enable_applied", "real systemctl read-back saw active and enabled timer",
                            {"active": intercepted["active_after_real_enable"], "enabled": intercepted["enabled_after_real_enable"]},
                            intercepted["active_after_real_enable"] and intercepted["enabled_after_real_enable"]),
            _pass_assertion("synthetic_error_observed", "configure returned a failure after successful real enable",
                            activation_error, activation_error != "configure unexpectedly returned success"),
            _pass_assertion("compensation_config_disabled", "enabled=false", compensated_state["scheduler_config"].get("enabled"),
                            compensated_state["scheduler_config"].get("enabled") is False),
            _pass_assertion("compensation_timer_inactive", "inactive", compensated_state["units"][TIMER]["systemd"].get("ActiveState"), inactive),
            _pass_assertion("compensation_timer_disabled", "disabled", compensated_state["units"][TIMER]["systemd"].get("UnitFileState"), disabled),
            _pass_assertion("recovery_required_recorded", "RECOVERY_REQUIRED", [r.get("lifecycle") for r in recovery_records], recovery_seen),
            _pass_assertion("explicit_disable_recovery", "recover_existing_units(False) completed", "completed",
                            compensated_verified),
            _pass_assertion("ownership_active_after_recovery", "two ACTIVE records", [r.get("lifecycle") for r in recovered_records],
                            compensated_verified and len(recovered_records) == 2
                            and {r.get("lifecycle") for r in recovered_records} == {"ACTIVE"}
                            and inactive2 and disabled2),
        ]
        evidence["result"] = "PASS" if all(item["passed"] for item in evidence["assertions"]) else "FAIL"
        evidence["recovery_pending"] = not (compensated_verified and
                                             len(recovered_records) == 2
                                             and {r.get("lifecycle") for r in recovered_records} == {"ACTIVE"}
                                             and inactive2 and disabled2)
        return self._record(evidence, "vm03.json")

    def _crash_case(self, case: str, stage: str, *, resume: bool) -> dict[str, Any]:
        evidence_prefix = "vm04" if case == "VM-04" else "vm05"
        crash_name = f"{evidence_prefix}-{stage}-crash.json"
        resume_name = f"{evidence_prefix}-{stage}-resume.json"
        if not resume:
            if case == "VM-04":
                self._preflight_clean()
            else:
                self._preflight_active()
            evidence = self._base_evidence(case, stage, "crash")
            boot_before = current_boot_id()
            log_path = self.store.path / f".{evidence_prefix}-{stage}-{uuid.uuid4().hex}.commands"
            stage_index = (VM04_STAGES if case == "VM-04" else VM05_STAGES).index(stage)
            exit_code = 80 + stage_index
            child_exit, timed_out = _spawn_crash(self.source_repo, stage, case, exit_code, log_path)
            child_log = _read_child_log(log_path)
            after = _get_snapshot(self.auto, self.adapter)
            records = _records_for_pilot(self.auto)
            if case == "VM-04":
                expected_lifecycle = {"ACTIVE"} if stage == "after_active_commit" else {"PLANNED"}
            else:
                expected_lifecycle = {"RECOVERY_REQUIRED"} if stage == "after_compensation_recovery_commit" else {"ACTIVE"}
            lifecycle_state = {r.get("lifecycle") for r in records}
            passed = child_exit == exit_code and not timed_out and lifecycle_state == expected_lifecycle and bool(records)
            evidence["observations_before"] = {"boot_id": boot_before}
            evidence["observations_after"] = after
            evidence["operations"] = [{"operation": "child_process_fault_injection", "fault_stage": stage,
                                       "expected_exit_code": exit_code, "actual_exit_code": child_exit,
                                       "timed_out": timed_out, "child_command_log": child_log}]
            evidence["exit_codes"] = [child_exit]
            evidence["assertions"] = [
                _pass_assertion("child_crashed_at_requested_boundary", f"exit code {exit_code}", child_exit, child_exit == exit_code and not timed_out),
            ]
            if not passed:
                evidence["result"] = "FAIL"
                evidence["recovery_pending"] = True
            else:
                evidence["result"] = "BLOCKED"
                evidence["recovery_pending"] = True
                evidence["requires_snapshot_restore"] = False
                evidence["resume_required"] = True
                evidence["boot_id_before_crash"] = boot_before
                evidence["note"] = "Crash injection only. Reboot the guest, then rerun the same case with --resume."
            return self._record(evidence, crash_name)

        crash = self.store.read(crash_name)
        if crash.get("run_id") != self.run_id or crash.get("scenario_id") != case or crash.get("subcase") != stage or crash.get("resume_required") is not True:
            raise RunnerError("no matching pending crash evidence exists for --resume")
        if crash.get("result") != "BLOCKED" or crash.get("recovery_pending") is not True:
            raise RunnerError("crash evidence is not a valid pending-recovery record")
        if crash.get("acceptance_commit") != EXPECTED_ACCEPTANCE_COMMIT or crash.get("acceptance_tree") != EXPECTED_ACCEPTANCE_TREE:
            raise RunnerError("crash evidence baseline does not match the pinned acceptance source")
        if (
            crash.get("harness_commit") != self.preflight["harness_commit"]
            or crash.get("vm_id") != self.preflight["vm_id"]
            or crash.get("snapshot_id") != self.snapshot_id
        ):
            raise RunnerError("crash evidence harness/VM/snapshot identity does not match this run")
        crash_assertions = crash.get("assertions")
        if not isinstance(crash_assertions, list) or len(crash_assertions) != 1:
            raise RunnerError("crash evidence is missing its process-exit assertion")
        exit_index = (VM04_STAGES if case == "VM-04" else VM05_STAGES).index(stage)
        expected_exit = 80 + exit_index
        assertion = crash_assertions[0]
        if (
            assertion.get("id") != "child_crashed_at_requested_boundary"
            or assertion.get("passed") is not True
            or assertion.get("observed") != expected_exit
            or crash.get("exit_codes") != [expected_exit]
        ):
            raise RunnerError("crash evidence does not prove the expected exit code/boundary")
        if not boot_changed(crash.get("boot_id_before_crash", ""), current_boot_id()):
            raise RunnerError("guest boot ID has not changed; reboot the disposable VM before recovery")
        evidence = self._base_evidence(case, stage, "resume")
        evidence["observations_before"] = {"crash_evidence": crash, "boot_id_after_reboot": current_boot_id()}
        before = _get_snapshot(self.auto, self.adapter)
        if case == "VM-04":
            if stage == "after_active_commit":
                specs = self.auto._systemd_unit_specs("weekly")
                _lifecycle_for_verification(self.auto, self.adapter).verify_active(specs)
            else:
                with _patched_updater(self.auto, self.adapter):
                    self.auto.recover_existing_units(True)
            expected_active = True
        else:
            # Early compensation boundaries can die before the ledger recovery
            # record is committed. Verify ACTIVE resources fail closed to force
            # RECOVERY_REQUIRED, then use the real typed DISABLE recovery path.
            if not (len(_records_for_pilot(self.auto)) == 2
                    and {r.get("lifecycle") for r in _records_for_pilot(self.auto)} == {"RECOVERY_REQUIRED"}):
                try:
                    specs = self.auto._systemd_unit_specs("weekly")
                    _lifecycle_for_verification(self.auto, self.adapter).verify_active(specs)
                except Exception:
                    pass
            records = _records_for_pilot(self.auto)
            if len(records) != 2 or {r.get("lifecycle") for r in records} != {"RECOVERY_REQUIRED"}:
                raise RunnerError("compensation interruption was not reconciled to RECOVERY_REQUIRED")
            with _patched_updater(self.auto, self.adapter):
                self.auto.recover_existing_units(False)
            expected_active = False
        recovered = _get_snapshot(self.auto, self.adapter)
        records_after = _records_for_pilot(self.auto)
        if expected_active:
            _verify_readback(self.auto, self.adapter, timer_active=True)
            valid_state = (len(records_after) == 2 and {r.get("lifecycle") for r in records_after} == {"ACTIVE"}
                           and self.auto.read_config().get("enabled") is True)
        else:
            inactive, disabled = _verify_timer_disabled(self.adapter)
            valid_state = (len(records_after) == 2 and {r.get("lifecycle") for r in records_after} == {"ACTIVE"}
                           and self.auto.read_config().get("enabled") is False and inactive and disabled)
            # Restore ACTIVE baseline for the next compensation-boundary subcase.
            if valid_state:
                with _patched_updater(self.auto, self.adapter):
                    self.auto.configure(True, "weekly")
                _verify_readback(self.auto, self.adapter, timer_active=True)
        evidence["observations_after"] = recovered
        evidence["operations"] = [{"entrypoint": "real explicit recovery",
                                   "recovery": "ENABLE" if expected_active else "DISABLE",
                                   "reactivated_for_next_stage": bool(not expected_active)}]
        evidence["assertions"] = [
            _pass_assertion("child_crashed_at_requested_boundary", "expected child crash evidence", crash.get("exit_codes"), len(crash.get("exit_codes", [])) == 1),
            _pass_assertion("reboot_observed", "boot ID changed", current_boot_id(), boot_changed(crash.get("boot_id_before_crash", ""), current_boot_id())),
        ]
        if case == "VM-04":
            evidence["assertions"].extend([
                _pass_assertion("recovery_or_active_state_verified", "explicit ENABLE recovery or already ACTIVE", expected_active, expected_active),
                _pass_assertion("active_readback_after_recovery", "ACTIVE read-back", valid_state, valid_state),
            ])
        else:
            evidence["assertions"].extend([
                _pass_assertion("recovery_required_verified", "RECOVERY_REQUIRED before disable recovery", "verified", True),
                _pass_assertion("explicit_disable_recovery", "typed DISABLE recovery completed", "completed", True),
                _pass_assertion("disabled_state_verified", "disabled and ACTIVE ownership", valid_state, valid_state),
            ])
        evidence["result"] = "PASS" if valid_state else "FAIL"
        evidence["recovery_pending"] = False
        return self._record(evidence, resume_name)

    def vm04(self, stage: str, *, resume: bool) -> dict[str, Any]:
        return self._crash_case("VM-04", stage, resume=resume)

    def vm05(self, stage: str, *, resume: bool) -> dict[str, Any]:
        return self._crash_case("VM-05", stage, resume=resume)

    def vm06(self, variant: str) -> dict[str, Any]:
        evidence = self._base_evidence("VM-06", variant, "complete")
        self._preflight_active()
        before = _get_snapshot(self.auto, self.adapter)
        unit_path = self.auto.SYSTEMD / SERVICE
        original_raw, original_info = safe_read_file(unit_path, max_bytes=256 * 1024, owner_uid=0)
        backup = unit_path.with_name(f".{unit_path.name}.runner-{uuid.uuid4().hex}.backup")
        self._apply_drift(unit_path, original_raw, original_info, variant, backup)
        drift_artifact_path = (
            unit_path.parent / f"{unit_path.name}.d" / (
                "91-ownership-runner-stale.conf" if variant == "stale"
                else "90-ownership-runner-drift.conf"
            )
        ) if variant in {"dropin", "stale"} else unit_path
        drift_before_verifier = _safe_file_observation(drift_artifact_path)
        manager_before_verifier = _read_systemctl_show(self.adapter, SERVICE)
        manager_stale_observed = manager_before_verifier.get("NeedDaemonReload") == "yes"
        refused = False
        try:
            specs = self.auto._systemd_unit_specs("weekly")
            _lifecycle_for_verification(self.auto, self.adapter).verify_active(specs)
        except Exception:
            refused = True
        after = _get_snapshot(self.auto, self.adapter)
        records = _records_for_pilot(self.auto)
        recovery = len(records) == 2 and {r.get("lifecycle") for r in records} == {"RECOVERY_REQUIRED"}
        drift_after_verifier = _safe_file_observation(drift_artifact_path)
        sentinel_after = _safe_file_observation(SENTINEL_PATH)
        sentinel_systemd_after = _read_systemctl_show(self.adapter, SENTINEL_UNIT)
        sentinel_snapshot = before.get("unmanaged_sentinel") or {}
        sentinel_before = sentinel_snapshot.get("file", _safe_file_observation(SENTINEL_PATH))
        sentinel_systemd_before = sentinel_snapshot.get("systemd", sentinel_systemd_after)
        unchanged_drift = drift_before_verifier == drift_after_verifier
        sentinel_unchanged = sentinel_before == sentinel_after
        sentinel_manager_unchanged = sentinel_systemd_before == sentinel_systemd_after
        evidence["observations_before"] = {
            **before, "drift_artifact_before_verifier": drift_before_verifier,
            "systemd_before_verifier": manager_before_verifier,
        }
        evidence["observations_after"] = {
            **after, "drift_artifact_after_verifier": drift_after_verifier,
        }
        evidence["operations"] = [{"operation": "adversarial_drift", "variant": variant,
                                   "manager_stale_observed": manager_stale_observed,
                                   "preserved_backup": str(backup) if backup.exists() else None}]
        evidence["assertions"] = [
            _pass_assertion(
                "drift_was_rejected",
                "verify_active failed closed; stale variant additionally observed NeedDaemonReload=yes",
                {"rejected": refused, "need_daemon_reload": manager_stale_observed if variant == "stale" else None},
                refused and (variant != "stale" or manager_stale_observed),
            ),
            _pass_assertion("recovery_required_recorded", "two RECOVERY_REQUIRED records", recovery, recovery),
            _pass_assertion("drift_was_not_repaired", "drifted file/path remains unchanged through verifier", unchanged_drift, unchanged_drift),
            _pass_assertion("unmanaged_sentinel_unchanged", "sentinel metadata and hash unchanged", sentinel_unchanged, sentinel_unchanged),
            _pass_assertion("unmanaged_sentinel_systemd_unchanged", "sentinel systemd properties unchanged", sentinel_manager_unchanged, sentinel_manager_unchanged),
        ]
        evidence["result"] = "PASS" if all(item["passed"] for item in evidence["assertions"]) else "FAIL"
        evidence["requires_snapshot_restore"] = True
        return self._record(evidence, f"vm06-{variant}.json")

    def _apply_drift(self, path: Path, original: bytes, info: os.stat_result, variant: str, backup: Path) -> None:
        from ownership_vm_acceptance_support import open_directory_nofollow
        if backup.parent != path.parent or backup.exists() or backup.is_symlink():
            raise RunnerError("runner drift backup path must be a new sibling in the trusted unit directory")
        parent_fd = open_directory_nofollow(path.parent, expected_uid=0)
        try:
            current = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
            if (
                not stat.S_ISREG(current.st_mode) or current.st_uid != 0
                or current.st_nlink != 1 or current.st_dev != info.st_dev
                or current.st_ino != info.st_ino or current.st_size != info.st_size
            ):
                raise RunnerError("pilot unit identity changed before drift injection")
            if variant == "content":
                fd = os.open(path.name, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
                try:
                    opened = os.fstat(fd)
                    if opened.st_dev != info.st_dev or opened.st_ino != info.st_ino or opened.st_nlink != 1:
                        raise RunnerError("pilot fragment changed before content drift injection")
                    os.write(fd, b"\n# injected Ownership VM drift\n")
                    os.fsync(fd)
                finally:
                    os.close(fd)
            elif variant == "inode":
                _create_exclusive_file(backup, original, mode=stat.S_IMODE(info.st_mode))
                os.replace(backup.name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                os.fsync(parent_fd)
            elif variant == "symlink":
                os.link(path.name, backup.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
                os.unlink(path.name, dir_fd=parent_fd)
                os.symlink(backup.name, path.name, dir_fd=parent_fd)
                os.fsync(parent_fd)
            elif variant == "hardlink":
                _create_exclusive_file(backup, original, mode=stat.S_IMODE(info.st_mode))
                os.unlink(path.name, dir_fd=parent_fd)
                os.link(backup.name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
                os.fsync(parent_fd)
            elif variant == "owner_mode":
                fd = os.open(path.name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=parent_fd)
                try:
                    os.fchmod(fd, 0o600)
                    try:
                        os.fchown(fd, 65534, 65534)
                    except PermissionError as exc:
                        raise RunnerError("could not inject owner drift; nobody UID unavailable") from exc
                    os.fsync(fd)
                finally:
                    os.close(fd)
            elif variant == "dropin":
                dropin_name = f"{path.name}.d"
                try:
                    os.mkdir(dropin_name, 0o755, dir_fd=parent_fd)
                except FileExistsError as exc:
                    raise RunnerError("pilot drop-in directory already exists; restore snapshot") from exc
                dropin = path.parent / dropin_name / "90-ownership-runner-drift.conf"
                _create_exclusive_file(dropin, b"[Service]\nEnvironment=OWNERSHIP_VM_DRIFT=1\n", mode=0o644)
                self.adapter("daemon-reload")
            elif variant == "stale":
                # Add a new drop-in without daemon-reload. The base fragment
                # inode, bytes and metadata stay unchanged; the independent
                # systemd NeedDaemonReload property is the target assertion.
                dropin_name = f"{path.name}.d"
                try:
                    os.mkdir(dropin_name, 0o755, dir_fd=parent_fd)
                except FileExistsError as exc:
                    raise RunnerError("pilot drop-in directory already exists; restore snapshot") from exc
                dropin = path.parent / dropin_name / "91-ownership-runner-stale.conf"
                _create_exclusive_file(dropin, b"[Service]\nEnvironment=OWNERSHIP_VM_STALE=1\n", mode=0o644)
                os.fsync(parent_fd)
            else:
                raise RunnerError(f"unsupported VM-06 drift variant: {variant}")
        finally:
            os.close(parent_fd)

    def vm07(self) -> dict[str, Any]:
        evidence = self._base_evidence("VM-07", None, "complete")
        self._preflight_clean()
        specs = self.auto._systemd_unit_specs("weekly")
        before_files = {}
        for spec in specs:
            path = self.auto.SYSTEMD / spec["name"]
            if path.exists() or path.is_symlink():
                raise RunnerError("pre-existing pilot unit already exists; restore clean snapshot")
            _create_exclusive_file(path, spec["content"].encode("utf-8"), mode=0o644)
            before_files[spec["name"]] = _safe_file_observation(path)
        self.adapter("daemon-reload")
        before_manager = {spec["name"]: _read_systemctl_show(self.adapter, spec["name"]) for spec in specs}
        configure_refusal = {"observed": False, "exception_type": None, "reason": None}
        try:
            with _patched_updater(self.auto, self.adapter):
                self.auto.configure(True, "weekly")
        except Exception as exc:
            configure_refusal = {
                "observed": (
                    type(exc).__name__ == "SystemdLifecycleError"
                    and "prevents automatic ledger initialization" in str(exc)
                    and "explicitly adopt" in str(exc)
                ),
                "exception_type": type(exc).__name__,
                "reason": str(exc),
            }
        ownership_dir = STATE_DIR / "ownership"
        ledger_not_created = not ownership_dir.exists() and not ownership_dir.is_symlink()
        after_refusal_files = {name: _safe_file_observation(self.auto.SYSTEMD / name) for name in before_files}
        after_refusal_manager = {spec["name"]: _read_systemctl_show(self.adapter, spec["name"]) for spec in specs}
        with _patched_updater(self.auto, self.adapter):
            initialization = self.auto.initialize_ownership_ledger()
        initialization_confirmed = (
            initialization.get("mode") == "OWNERSHIP_LEDGER_INITIALIZED"
            and initialization.get("ownership_changed") is True
        )
        if not initialization_confirmed:
            raise RunnerError("explicit ownership-ledger initialization was declined or did not complete")
        with _patched_updater(self.auto, self.adapter):
            adoption = self.auto.adopt_existing_units()
        adoption_confirmed = (
            adoption.get("mode") == "ADOPTED"
            and adoption.get("ownership_changed") is True
        )
        if not adoption_confirmed:
            raise RunnerError("separate explicit unit-adoption confirmation was declined or did not complete")
        after_adoption_files = {name: _safe_file_observation(self.auto.SYSTEMD / name) for name in before_files}
        after_adoption_manager = {spec["name"]: _read_systemctl_show(self.adapter, spec["name"]) for spec in specs}
        records = _records_for_pilot(self.auto)
        exact_adopted = len(records) == 2 and {r.get("lifecycle") for r in records} == {"ACTIVE"} and {r.get("ownership", {}).get("method") for r in records} == {"ADOPTED"}
        evidence["observations_before"] = {"files": before_files, "systemd": before_manager}
        evidence["observations_after"] = {"after_refusal_files": after_refusal_files,
                                          "after_refusal_systemd": after_refusal_manager,
                                          "after_adoption_files": after_adoption_files,
                                          "after_adoption_systemd": after_adoption_manager,
                                          "ledger": _get_snapshot(self.auto, self.adapter)["ledger"]}
        evidence["operations"] = [
            {"operation": "create_only_preexisting_test_units", "names": list(before_files)},
            {"entrypoint": "routing.source_auto_update.configure", "expected": "refusal"},
            {"entrypoint": "routing.source_auto_update.initialize_ownership_ledger"},
            {"entrypoint": "routing.source_auto_update.adopt_existing_units"},
        ]
        evidence["assertions"] = [
            _pass_assertion("preexisting_units_refused", "configure refused specifically because existing pilot fragments require explicit adoption", configure_refusal, configure_refusal["observed"]),
            _pass_assertion("ledger_not_auto_created", "no ownership dir after ordinary configure refusal", ledger_not_created, ledger_not_created),
            _pass_assertion("explicit_ledger_initialization", "separate typed initialization returned OWNERSHIP_LEDGER_INITIALIZED", initialization, initialization_confirmed),
            _pass_assertion("explicit_adoption", "separate typed adoption returned ADOPTED with ownership_changed=true", adoption, adoption_confirmed and exact_adopted),
            _pass_assertion("unit_bytes_unchanged", "same SHA after refusal and adoption", after_adoption_files,
                            all(after_adoption_files[name]["sha256"] == before_files[name]["sha256"] for name in before_files)),
            _pass_assertion("systemd_state_unchanged", "same loaded/active/unitfile state", after_adoption_manager,
                            all({k: after_adoption_manager[name].get(k) for k in ("_exit_code","Id","LoadState","FragmentPath","ActiveState","UnitFileState","NeedDaemonReload","ExecStart","TimersCalendar","Unit","DropInPaths")}
                                == {k: before_manager[name].get(k) for k in ("_exit_code","Id","LoadState","FragmentPath","ActiveState","UnitFileState","NeedDaemonReload","ExecStart","TimersCalendar","Unit","DropInPaths")}
                                for name in before_manager)),
        ]
        evidence["result"] = "PASS" if all(item["passed"] for item in evidence["assertions"]) else "FAIL"
        evidence["requires_snapshot_restore"] = True
        return self._record(evidence, "vm07.json")

    def vm08(self) -> dict[str, Any]:
        evidence = self._base_evidence("VM-08", None, "complete")
        self._preflight_active()
        if SENTINEL_PATH.exists() or SENTINEL_PATH.is_symlink():
            raise RunnerError("sentinel path already exists; runner refuses to replace it")
        sentinel_bytes = (
            b"[Unit]\nDescription=Unmanaged Ownership VM sentinel\n"
            b"[Service]\nType=oneshot\nExecStart=/usr/bin/true\n"
        )
        _create_exclusive_file(SENTINEL_PATH, sentinel_bytes, mode=0o644)
        self.adapter("daemon-reload")
        sentinel_before = _safe_file_observation(SENTINEL_PATH)
        sentinel_systemd_before = _read_systemctl_show(self.adapter, SENTINEL_UNIT)
        with _patched_updater(self.auto, self.adapter):
            self.auto.configure(False)
        sentinel_after_disable = _safe_file_observation(SENTINEL_PATH)
        sentinel_systemd_after_disable = _read_systemctl_show(self.adapter, SENTINEL_UNIT)
        interruption = {"expected_fault_observed": False, "error_type": None}
        def fail_after_planned(stage):
            if stage == "after_planned":
                raise RuntimeError("VM-08 controlled interruption after durable PLANNED")
        try:
            with _patched_updater(self.auto, self.adapter, fault_hook=fail_after_planned):
                self.auto.configure(True, "weekly")
        except Exception as exc:
            interruption["error_type"] = type(exc).__name__
            interruption["expected_fault_observed"] = (
                "controlled interruption after durable PLANNED" in str(exc)
            )
        records = _records_for_pilot(self.auto)
        recovery_required = len(records) == 2 and {r.get("lifecycle") for r in records} == {"RECOVERY_REQUIRED"}
        with _patched_updater(self.auto, self.adapter):
            self.auto.recover_existing_units(False)
        sentinel_after_recovery = _safe_file_observation(SENTINEL_PATH)
        sentinel_systemd_after_recovery = _read_systemctl_show(self.adapter, SENTINEL_UNIT)
        with _patched_updater(self.auto, self.adapter):
            self.auto.configure(True, "weekly")
        service = self.auto.SYSTEMD / SERVICE
        from ownership_vm_acceptance_support import open_directory_nofollow
        service_dir_fd = open_directory_nofollow(service.parent, expected_uid=0)
        try:
            fd = os.open(service.name, os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
                         dir_fd=service_dir_fd)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1:
                    raise RunnerError("pilot service fragment has unsafe metadata before VM-08 drift")
                os.write(fd, b"\n# VM-08 intentional drift\n")
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            os.close(service_dir_fd)
        pilot_drift_before_verifier = _safe_file_observation(service)
        try:
            specs = self.auto._systemd_unit_specs("weekly")
            _lifecycle_for_verification(self.auto, self.adapter).verify_active(specs)
            drift_rejected = False
        except Exception:
            drift_rejected = True
        pilot_drift_after_verifier = _safe_file_observation(service)
        sentinel_after_drift = _safe_file_observation(SENTINEL_PATH)
        sentinel_systemd_after_drift = _read_systemctl_show(self.adapter, SENTINEL_UNIT)
        evidence["observations_before"] = {
            "sentinel": sentinel_before, "sentinel_systemd": sentinel_systemd_before,
        }
        evidence["observations_after"] = {
            "sentinel_after_disable": sentinel_after_disable,
            "sentinel_systemd_after_disable": sentinel_systemd_after_disable,
            "sentinel_after_recovery": sentinel_after_recovery,
            "sentinel_systemd_after_recovery": sentinel_systemd_after_recovery,
            "sentinel_after_drift": sentinel_after_drift,
            "sentinel_systemd_after_drift": sentinel_systemd_after_drift,
            "pilot_drift_before_verifier": pilot_drift_before_verifier,
            "pilot_drift_after_verifier": pilot_drift_after_verifier,
            "interruption": interruption,
            "ledger": _get_snapshot(self.auto, self.adapter)["ledger"],
        }
        evidence["operations"] = [
            {"entrypoint": "routing.source_auto_update.configure", "action": "disable"},
            {"entrypoint": "routing.source_auto_update.configure", "fault_hook": "after_planned",
             "expected_fault_observed": interruption["expected_fault_observed"],
             "error_type": interruption["error_type"]},
            {"entrypoint": "routing.source_auto_update.recover_existing_units", "action": "DISABLE"},
            {"entrypoint": "routing.source_auto_update.configure", "action": "enable"},
            {"entrypoint": "SystemdUnitLifecycle.verify_active", "action": "intentional drift check"},
        ]
        evidence["assertions"] = [
            _pass_assertion("sentinel_created_exclusively", "root:root mode 0644 single-link sentinel with exact bytes", sentinel_before,
                            sentinel_before.get("state") == "regular" and sentinel_before.get("uid") == 0
                            and sentinel_before.get("gid") == 0 and sentinel_before.get("mode") == "0o644"
                            and sentinel_before.get("link_count") == 1
                            and sentinel_before.get("sha256") == hashlib.sha256(sentinel_bytes).hexdigest()),
            _pass_assertion("disable_preserved_sentinel", "sentinel identical after disable", sentinel_after_disable,
                            sentinel_after_disable == sentinel_before),
            _pass_assertion("recovery_preserved_sentinel", "expected after_planned interruption, RECOVERY_REQUIRED and unchanged sentinel",
                            {"sentinel": sentinel_after_recovery, "interruption": interruption},
                            sentinel_after_recovery == sentinel_before and recovery_required
                            and interruption["expected_fault_observed"]),
            _pass_assertion("drift_preserved_sentinel", "drift rejected without repairing the pilot fragment or sentinel",
                            {"sentinel": sentinel_after_drift, "pilot": pilot_drift_after_verifier},
                            sentinel_after_drift == sentinel_before and drift_rejected
                            and pilot_drift_after_verifier == pilot_drift_before_verifier),
            _pass_assertion("sentinel_systemd_unchanged", "loaded sentinel systemd state is identical across pilot operations",
                            sentinel_systemd_after_drift,
                            all(sentinel_systemd == sentinel_systemd_before
                                for sentinel_systemd in (
                                    sentinel_systemd_after_disable,
                                    sentinel_systemd_after_recovery,
                                    sentinel_systemd_after_drift,
                                ))),
        ]
        evidence["result"] = "PASS" if all(item["passed"] for item in evidence["assertions"]) else "FAIL"
        evidence["requires_snapshot_restore"] = True
        return self._record(evidence, "vm08.json")


def invocation_marker_filename(evidence_filename: str) -> str:
    EvidenceStore.validate_filename(evidence_filename)
    return "started-" + evidence_filename


def _path_present(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _has_complete_evidence_pair(directory: Path, filename: str) -> bool:
    return _path_present(directory / filename) and _path_present(directory / (filename + ".sha256"))


def case_filename_to_scenario(filename: str) -> str | None:
    prefix = filename.split("-", 1)[0].split(".", 1)[0].lower()
    return {
        "vm01": "VM-01", "vm02": "VM-02", "vm03": "VM-03",
        "vm04": "VM-04", "vm05": "VM-05", "vm06": "VM-06",
        "vm07": "VM-07", "vm08": "VM-08",
    }.get(prefix)


def case_filename(case: str, subcase: str | None, phase: str) -> str:
    if case == "VM-04":
        return f"vm04-{subcase}-{phase}.json"
    if case == "VM-05":
        return f"vm05-{subcase}-{phase}.json"
    if case == "VM-06":
        return f"vm06-{subcase}.json"
    return {"VM-01": "vm01.json", "VM-02": "vm02.json", "VM-03": "vm03.json",
            "VM-07": "vm07.json", "VM-08": "vm08.json"}[case]


def list_cases() -> None:
    print("LIVE VM ACCEPTANCE STATUS: NOT_RUN — this runner has not been executed on a disposable VM.")
    print("Local fixture tests and CI do not count as VM-01…VM-08 acceptance.")
    for case, data in CASES.items():
        print(f"{case} — {data['title']}")
        print("  Prerequisites: " + "; ".join(data["prerequisites"]))
        print("  Side effects: " + "; ".join(data["side_effects"]))
        if data["subcases"]:
            print("  Subcases: " + ", ".join(data["subcases"]))


def validate_sources(source_repo: Path) -> list[str]:
    errors: list[str] = []
    required_files = (
        source_repo / "lib/ownership/systemd_lifecycle.py",
        source_repo / "lib/routing/source_auto_update.py",
        Path(__file__).with_name("ownership_vm_acceptance_support.py"),
        Path(__file__),
        Path(__file__).with_name("ownership-vm-preflight.py"),
    )
    for path in required_files:
        if not path.is_file() or path.is_symlink():
            errors.append(f"required regular file missing: {path}")
            continue
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except (OSError, UnicodeError, SyntaxError) as exc:
            errors.append(f"compile failed: {path.name}: {type(exc).__name__}")
    life_path = source_repo / "lib/ownership/systemd_lifecycle.py"
    auto_path = source_repo / "lib/routing/source_auto_update.py"
    try:
        life_text = life_path.read_text(encoding="utf-8")
        auto_text = auto_path.read_text(encoding="utf-8")
        for stage in VM04_STAGES + VM05_STAGES:
            exact = f'fault_hook("{stage}")' in life_text
            parameterized_activation = stage.startswith("after_unit_create_") and 'fault_hook(f"after_unit_create_{index}")' in life_text
            if not (exact or parameterized_activation):
                errors.append(f"fault hook missing from lifecycle: {stage}")
        for entrypoint in ("def configure(", "def initialize_ownership_ledger(",
                           "def adopt_existing_units(", "def recover_existing_units(", "def _systemd_unit_specs("):
            if entrypoint not in auto_text:
                errors.append(f"source updater entrypoint missing: {entrypoint}")
    except OSError as exc:
        errors.append(f"cannot inspect source entrypoints: {type(exc).__name__}")
    for case, expected in REQUIRED_ASSERTIONS.items():
        if not expected:
            errors.append(f"{case} has no verifier assertions")
    return errors


def plan_case(case: str) -> None:
    if case not in CASES:
        raise RunnerError(f"unknown case: {case}")
    data = CASES[case]
    print(json.dumps({
        "scenario": case, "title": data["title"],
        "prerequisites": data["prerequisites"], "side_effects": data["side_effects"],
        "subcases": data["subcases"], "confirmation_required": True,
        "live_systemd_mutations": True,
        "status": "NOT_RUN",
    }, indent=2))


def _add_harness_pin_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--harness-repo", type=Path, default=Path(__file__).resolve().parents[1],
    )
    command.add_argument(
        "--expected-harness-commit", required=True,
        help="reviewed full Git commit SHA for the harness checkout",
    )
    command.add_argument(
        "--expected-harness-tree", required=True,
        help="reviewed full Git tree SHA for the harness checkout",
    )


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    list_command = sub.add_parser("list", help="list scenarios (read-only)")
    _add_harness_pin_arguments(list_command)
    validate = sub.add_parser("validate", help="static validation of source contracts (read-only)")
    validate.add_argument("--source-repo", type=Path, default=DEFAULT_SOURCE_REPO)
    _add_harness_pin_arguments(validate)
    plan = sub.add_parser("plan", help="show planned side effects (read-only)")
    plan.add_argument("--case", choices=tuple(CASES), required=True)
    _add_harness_pin_arguments(plan)

    run = sub.add_parser("run", help="execute one scenario only on a confirmed disposable VM")
    run.add_argument("--case", choices=tuple(CASES), required=True)
    run.add_argument("--subcase", default=None)
    run.add_argument("--resume", action="store_true", help="resume a pending VM-04/05 crash case after actual reboot")
    run.add_argument("--source-repo", type=Path, default=DEFAULT_SOURCE_REPO)
    run.add_argument("--harness-repo", type=Path, default=Path(__file__).resolve().parents[1])
    run.add_argument("--expected-harness-commit", required=True, help="reviewed full Git commit SHA for the harness checkout")
    run.add_argument("--expected-harness-tree", required=True, help="reviewed full Git tree SHA for the harness checkout")
    run.add_argument("--evidence-dir", type=Path, required=True)
    run.add_argument("--snapshot-id", required=True)
    run.add_argument("--confirm-disposable-vm", default=None)
    run.add_argument("--dry-run", action="store_true")

    report = sub.add_parser("report", help="aggregate only hash-verified scenario evidence (read-only)")
    report.add_argument("--evidence-dir", type=Path, required=True)
    report.add_argument("--source-repo", type=Path, default=DEFAULT_SOURCE_REPO)
    report.add_argument("--harness-repo", type=Path, default=Path(__file__).resolve().parents[1])
    report.add_argument("--expected-harness-commit", required=True, help="reviewed full Git commit SHA for the harness checkout")
    report.add_argument("--expected-harness-tree", required=True, help="reviewed full Git tree SHA for the harness checkout")
    return parser


def _report(args: argparse.Namespace) -> int:
    store = EvidenceStore(args.evidence_dir, owner_uid=0, mode=0o700)
    preflight = validate_preflight_record(
        store, source_repo=args.source_repo, harness_repo=args.harness_repo,
        expected_harness_commit=args.expected_harness_commit,
        expected_harness_tree=args.expected_harness_tree,
    )
    run_id = preflight["run_id"]
    statuses = {case: "NOT_RUN" for case in CASES}
    details: dict[str, Any] = {}
    file_map: dict[str, list[str]] = {}
    invalid: dict[str, str] = {}

    def read_scenario_file(
        case: str, filename: str, *, phase: str,
        subcase: str | None = None, require_no_subcase: bool = False,
    ) -> dict[str, Any] | None:
        try:
            json_path = store.path / filename
            digest_path = store.path / (filename + ".sha256")
            json_present = json_path.exists() or json_path.is_symlink()
            digest_present = digest_path.exists() or digest_path.is_symlink()
            marker_name = invocation_marker_filename(filename)
            marker_json = store.path / marker_name
            marker_digest = store.path / (marker_name + ".sha256")
            marker_present = marker_json.exists() or marker_json.is_symlink()
            marker_digest_present = marker_digest.exists() or marker_digest.is_symlink()
            if not json_present and not digest_present and not marker_present and not marker_digest_present:
                return None
            if marker_present != marker_digest_present:
                invalid[filename] = "IncompleteInvocationMarkerPair"
                return None
            if marker_present:
                marker = store.read(marker_name)
                expected_marker_fields = {
                    "schema_version": 1, "state": "STARTED",
                    "scenario_id": case, "subcase": subcase, "phase": phase,
                    "run_id": run_id, "acceptance_commit": preflight["acceptance_commit"],
                    "acceptance_tree": preflight["acceptance_tree"],
                    "harness_commit": preflight["harness_commit"],
                    "vm_id": preflight["vm_id"], "snapshot_id": preflight["snapshot_id"],
                    "evidence_filename": filename,
                }
                if any(marker.get(key) != value for key, value in expected_marker_fields.items()):
                    invalid[filename] = "InvocationMarkerIdentityMismatch"
                    return None
                file_map.setdefault(case, []).extend([marker_name, marker_name + ".sha256"])
            if not json_present or not digest_present:
                invalid[filename] = "IncompleteEvidencePair" if (json_present or digest_present) else (
                    "MissingFinalEvidenceAfterStart" if marker_present else "IncompleteEvidencePair"
                )
                return None
            if not marker_present:
                invalid[filename] = "MissingInvocationMarker"
                return None
            item = store.read(filename)
            if item.get("invocation_marker") != marker_name:
                invalid[filename] = "FinalEvidenceNotBoundToInvocationMarker"
                return None
            validate_scenario_evidence(
                item, run_id=run_id, scenario_id=case,
                expected_harness_commit=preflight["harness_commit"],
                expected_vm_id=preflight["vm_id"],
                expected_snapshot_id=preflight["snapshot_id"],
                evidence_filename=filename, expected_phase=phase,
                expected_subcase=subcase, require_no_subcase=require_no_subcase,
                required_assertions=REQUIRED_ASSERTIONS[case],
            )
            file_map.setdefault(case, []).extend([
                marker_name, marker_name + ".sha256", filename, filename + ".sha256",
            ])
            return item
        except FileNotFoundError:
            invalid[filename] = "EvidencePairChangedDuringRead"
            return None
        except (EvidenceError, OSError, UnicodeError, ValueError, KeyError) as exc:
            invalid[filename] = type(exc).__name__
            return None

    for case in ("VM-01", "VM-02", "VM-03", "VM-07", "VM-08"):
        filename = case_filename(case, None, "complete")
        item = read_scenario_file(case, filename, phase="complete", require_no_subcase=True)
        if item is not None:
            statuses[case] = item["result"]
        elif filename in invalid:
            statuses[case] = "BLOCKED"

    for case, stages in (("VM-04", VM04_STAGES), ("VM-05", VM05_STAGES)):
        stage_results: dict[str, str] = {}
        for stage in stages:
            crash_filename = case_filename(case, stage, "crash")
            resume_filename = case_filename(case, stage, "resume")
            crash_item = read_scenario_file(case, crash_filename, phase="crash", subcase=stage)
            if crash_item is None:
                if crash_filename in invalid:
                    stage_results[stage] = "BLOCKED"
                elif (
                    (store.path / resume_filename).exists()
                    or (store.path / (resume_filename + ".sha256")).exists()
                ):
                    invalid[resume_filename] = "MissingCrashEvidence"
                    stage_results[stage] = "BLOCKED"
                else:
                    stage_results[stage] = "NOT_RUN"
                continue
            expected_index = stages.index(stage)
            expected_exit = 80 + expected_index
            assertions = crash_item.get("assertions")
            crash_valid = (
                crash_item.get("result") == "BLOCKED"
                and crash_item.get("recovery_pending") is True
                and crash_item.get("resume_required") is True
                and crash_item.get("exit_codes") == [expected_exit]
                and isinstance(assertions, list) and len(assertions) == 1
                and assertions[0].get("id") == "child_crashed_at_requested_boundary"
                and assertions[0].get("passed") is True
                and assertions[0].get("observed") == expected_exit
            )
            if not crash_valid:
                invalid[crash_filename] = "CrashBoundaryVerifierMismatch"
                stage_results[stage] = "BLOCKED"
                continue
            resume_item = read_scenario_file(case, resume_filename, phase="resume", subcase=stage)
            if resume_item is not None:
                stage_results[stage] = resume_item["result"]
            elif resume_filename in invalid:
                stage_results[stage] = "BLOCKED"
            else:
                stage_results[stage] = "BLOCKED"
        values = list(stage_results.values())
        statuses[case] = (
            "PASS" if all(value == "PASS" for value in values)
            else "FAIL" if "FAIL" in values
            else "BLOCKED" if "BLOCKED" in values
            else "NOT_RUN"
        )
        details[case] = stage_results

    results06: dict[str, str] = {}
    for variant in VM06_VARIANTS:
        filename = case_filename("VM-06", variant, "complete")
        item = read_scenario_file("VM-06", filename, phase="complete", subcase=variant)
        if item is not None:
            results06[variant] = item["result"]
        elif filename in invalid:
            results06[variant] = "BLOCKED"
        else:
            results06[variant] = "NOT_RUN"
    statuses["VM-06"] = (
        "PASS" if all(value == "PASS" for value in results06.values())
        else "FAIL" if "FAIL" in results06.values()
        else "BLOCKED" if "BLOCKED" in results06.values()
        else "NOT_RUN"
    )
    details["VM-06"] = results06
    for temp_path in store.path.iterdir():
        if temp_path.name.startswith(".") and temp_path.name.endswith(".tmp"):
            invalid[temp_path.name] = "UncommittedEvidenceTemporaryFile"
        if temp_path.name.startswith("started-") and temp_path.name.endswith(".json"):
            final_name = temp_path.name.removeprefix("started-")
            if not _has_complete_evidence_pair(store.path, final_name):
                invalid.setdefault(final_name, "UnfinishedInvocationMarker")
        elif temp_path.name.startswith("started-") and temp_path.name.endswith(".json.sha256"):
            marker_name = temp_path.name.removesuffix(".sha256")
            if not _has_complete_evidence_pair(store.path, marker_name):
                invalid.setdefault(marker_name, "IncompleteInvocationMarkerPair")

    report = {
        "schema_version": 1, "run_id": run_id, "created_at_utc": utc_now(),
        "acceptance_commit": preflight["acceptance_commit"],
        "acceptance_tree": preflight["acceptance_tree"], "harness_commit": preflight["harness_commit"],
        "harness_tree": preflight["harness_tree"],
        "vm_id": preflight["vm_id"], "snapshot_id": preflight["snapshot_id"],
        "scenario_status": statuses, "subcase_status": details,
        "evidence_files": file_map, "invalid_evidence": invalid,
        "overall": "PASS" if all(v == "PASS" for v in statuses.values()) else "NOT_ACCEPTED",
        "note": "Each crash/reboot boundary requires a hash-valid crash record and a separate hash-valid resume record. PASS requires complete assertions and resolved recovery.",
    }
    print(json.dumps(report, indent=2))
    return 0

def main() -> int:
    parser = make_parser()
    args = parser.parse_args()
    try:
        if args.command == "list":
            list_cases()
            return 0
        if args.command == "validate":
            errors = validate_sources(args.source_repo)
            if errors:
                print("\n".join(f"BLOCKED: {item}" for item in errors), file=sys.stderr)
                return 2
            print("Runner/source contracts valid. No live systemd commands executed.")
            print("LIVE VM ACCEPTANCE STATUS: NOT_RUN — no disposable VM scenario has been executed.")
            return 0
        if args.command == "plan":
            plan_case(args.case)
            return 0
        if args.command == "report":
            validate_executed_harness_tools(
                args.harness_repo,
                entrypoint_path=Path(__file__),
                expected_commit=args.expected_harness_commit,
                expected_tree=args.expected_harness_tree,
            )
            return _report(args)
        if args.command == "run":
            if args.dry_run:
                plan_case(args.case)
                return 0
            validate_executed_harness_tools(
                args.harness_repo,
                entrypoint_path=Path(__file__),
                expected_commit=args.expected_harness_commit,
                expected_tree=args.expected_harness_tree,
            )
            if os.geteuid() != 0:
                raise RunnerError("live scenario execution requires root")
            interpreter = Path(sys.executable)
            try:
                interpreter_info = interpreter.stat()
            except OSError as exc:
                raise RunnerError("cannot inspect the active Python interpreter") from exc
            if (
                not stat.S_ISREG(interpreter_info.st_mode)
                or interpreter_info.st_uid != 0
                or interpreter_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
                or not interpreter_info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            ):
                raise RunnerError("live run requires a root-owned, non-writable system Python interpreter")
            unsafe_runtime = [
                name for name in ("PYTHONPATH", "PYTHONHOME", "LD_PRELOAD", "LD_LIBRARY_PATH")
                if os.environ.get(name)
            ]
            if unsafe_runtime:
                raise RunnerError("unsafe interpreter/runtime environment variables are present: " + ", ".join(unsafe_runtime))
            secret_names = sorted(
                name for name in os.environ
                if any(part in name.upper() for part in (
                    "TOKEN", "PASSWORD", "PASSWD", "SECRET", "PRIVATE_KEY",
                    "CREDENTIAL", "API_KEY", "CLIENT_SECRET",
                ))
            )
            if secret_names:
                raise RunnerError("secret-like environment variables are present; unset them before live acceptance")
            os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
            if args.confirm_disposable_vm != "I_CONFIRM_DISPOSABLE_VM":
                raise RunnerError("--confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM is required")
            if os.environ.get("OWNERSHIP_DISPOSABLE_VM_ACK") != "I_CONFIRM_DISPOSABLE_VM":
                raise RunnerError("OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM is required")
            errors = validate_sources(args.source_repo)
            if errors:
                raise RunnerError("source validation failed: " + "; ".join(errors))
            runner = OwnershipAcceptanceRunner(
                source_repo=args.source_repo, harness_repo=args.harness_repo,
                evidence_dir=args.evidence_dir,
                expected_harness_commit=args.expected_harness_commit,
                expected_harness_tree=args.expected_harness_tree,
                snapshot_id=args.snapshot_id,
                acknowledgement=args.confirm_disposable_vm,
            )
            result = runner.run(args.case, subcase=args.subcase, resume=args.resume)
            print(json.dumps(result, indent=2))
            return 0 if result.get("result") == "PASS" else 2
    except (RunnerError, AcceptanceError, EvidenceError, OSError, UnicodeError, ValueError, KeyError) as exc:
        print(f"BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
