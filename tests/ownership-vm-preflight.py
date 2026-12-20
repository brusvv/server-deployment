#!/usr/bin/env python3
"""Read-only preflight and observation collector for Ownership disposable-VM acceptance.

This tool never runs an Ownership lifecycle operation. Use ownership-vm-acceptance.py
for separately confirmed scenario execution. The collector itself is safe to run
only after the operator has provisioned a distinct disposable Ubuntu Server VM.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import types
import uuid
from pathlib import Path
from typing import Any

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
        raise SystemExit("BLOCKED: protected VM commands must execute the pinned source entrypoint directly, not imported or cached bytecode")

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
    protected_commands={"preflight", "snapshot"},
    default_harness_repo=Path("/opt/server-deployment-harness"),
)

from ownership_vm_acceptance_support import (
    AcceptanceError, EvidenceError, EvidenceStore, EXPECTED_ACCEPTANCE_COMMIT,
    EXPECTED_ACCEPTANCE_TREE, PILOT_UNITS, collect_resource_limits, validate_no_secret_environment,
    require_server_profile,
    check_systemd_vm, current_boot_id, get_boot_and_machine_identity,
    require_pristine_systemd, require_server_profile, run_fixed,
    safe_read_file, sanitize_value, utc_now, validate_acceptance_checkout,
    validate_harness_checkout, validate_executed_harness_tools, validate_marker, validate_preflight_record,
)

DEFAULT_EVIDENCE_ROOT = Path("/var/lib/server-deployment/ownership-acceptance")
PILOT_PATHS = tuple(Path("/etc/systemd/system") / unit for unit in PILOT_UNITS)
LEDGER_PATH = Path("/var/lib/server-deployment/ownership/ledger.json")
SCHEDULER_PATH = Path("/var/lib/server-deployment/routing/auto-update.yaml")
SENTINEL_PATH = Path("/etc/systemd/system/ownership-vm-unmanaged-sentinel.service")


def create_run_directory(root: Path) -> tuple[Path, str]:
    """Create one unique root-owned evidence directory without following path symlinks."""
    root = Path(root)
    if not root.is_absolute():
        raise EvidenceError("evidence root must be absolute")
    try:
        info = root.lstat()
    except FileNotFoundError as exc:
        raise EvidenceError("evidence root must be provisioned before preflight") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
        raise EvidenceError("evidence root must be a root-owned real directory with mode 0700")
    from ownership_vm_acceptance_support import open_directory_nofollow
    root_fd = open_directory_nofollow(root, expected_uid=0, required_mode=0o700)
    run_id = str(uuid.uuid4())
    try:
        os.mkdir(run_id, 0o700, dir_fd=root_fd)
        child_fd = os.open(run_id, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                           | getattr(os, "O_NOFOLLOW", 0), dir_fd=root_fd)
        try:
            os.fsync(child_fd)
        finally:
            os.close(child_fd)
        os.fsync(root_fd)
    except FileExistsError as exc:
        raise EvidenceError("generated evidence run ID unexpectedly collided") from exc
    finally:
        os.close(root_fd)
    return root / run_id, run_id


def file_observation(path: Path, *, max_bytes: int = 4 * 1024 * 1024) -> dict[str, Any]:
    try:
        raw, info = safe_read_file(path, max_bytes=max_bytes, owner_uid=0, allow_hardlinks=False)
    except FileNotFoundError:
        return {"path": str(path), "state": "absent"}
    except AcceptanceError as exc:
        # A symlink/non-regular/hard-linked resource is an observation, not an
        # implicit success. Report its unsafe type without following it.
        try:
            metadata = path.lstat()
        except OSError:
            return {"path": str(path), "state": "unreadable"}
        state = "symlink" if stat.S_ISLNK(metadata.st_mode) else "unsafe"
        return {
            "path": str(path), "state": state, "uid": metadata.st_uid,
            "mode": oct(stat.S_IMODE(metadata.st_mode)), "link_count": metadata.st_nlink,
            "error": type(exc).__name__,
        }
    return {
        "path": str(path), "state": "regular", "uid": info.st_uid, "gid": info.st_gid,
        "mode": oct(stat.S_IMODE(info.st_mode)), "link_count": info.st_nlink,
        "device": info.st_dev, "inode": info.st_ino, "size_bytes": info.st_size,
        "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def ledger_summary() -> dict[str, Any]:
    observed = file_observation(LEDGER_PATH, max_bytes=2 * 1024 * 1024)
    if observed["state"] == "absent":
        return observed
    if observed["state"] != "regular":
        raise EvidenceError("ownership ledger is present but is not a trusted regular file")
    raw, _info = safe_read_file(LEDGER_PATH, max_bytes=2 * 1024 * 1024,
                                owner_uid=0, required_mode=0o600)
    from ownership_vm_acceptance_support import load_json_strict
    document = load_json_strict(raw, max_bytes=2 * 1024 * 1024)
    if not isinstance(document, dict) or not isinstance(document.get("resources"), list):
        raise EvidenceError("ownership ledger JSON has an invalid root/resources schema")
    resources = []
    for record in document["resources"]:
        if not isinstance(record, dict):
            raise EvidenceError("ownership ledger contains a non-object resource record")
        identity = record.get("identity")
        ownership = record.get("ownership")
        if not isinstance(identity, dict) or not isinstance(ownership, dict):
            raise EvidenceError("ownership ledger resource identity/provenance is malformed")
        evidence = record.get("evidence")
        if not isinstance(evidence, list):
            raise EvidenceError("ownership ledger resource evidence is malformed")
        resources.append({
            "resource_id": record.get("resource_id"),
            "resource_type": record.get("resource_type"),
            "component": record.get("component"),
            "provider": record.get("provider"),
            "unit_name": identity.get("unit_name"),
            "fragment_path": identity.get("fragment_path"),
            "fragment_sha256": identity.get("fragment_sha256"),
            "directive_name": identity.get("directive_name"),
            "directive_sha256": identity.get("directive_sha256"),
            "ownership_method": ownership.get("method"),
            "operation_id": ownership.get("operation_id"),
            "attestation_id_present": bool(ownership.get("attestation_id")),
            "lifecycle": record.get("lifecycle"),
            "evidence_count": len(evidence),
            "evidence_kinds": sorted({
                item.get("kind") for item in evidence
                if isinstance(item, dict) and isinstance(item.get("kind"), str)
            }),
        })
    return {
        **observed,
        "schema_version": document.get("schema_version"),
        "installation_id": document.get("installation_id"),
        "resource_count": len(resources),
        "resources": resources,
    }


def collect_system_state() -> dict[str, Any]:
    properties = (
        "Id", "LoadState", "FragmentPath", "NeedDaemonReload", "ActiveState",
        "UnitFileState", "ExecStart", "TimersCalendar", "Unit", "DropInPaths",
    )
    unit_show: dict[str, Any] = {}
    for unit in PILOT_UNITS:
        result = run_fixed("systemctl", [
            "show", unit, "--no-pager",
            *[f"--property={item}" for item in properties],
        ], timeout=15)
        unit_show[unit] = {
            "exit_code": result.returncode,
            "stdout_line_count": len(result.stdout.splitlines()),
            "stdout_bytes": len(result.stdout.encode("utf-8")),
            "stdout_sha256": hashlib.sha256(result.stdout.encode("utf-8")).hexdigest(),
            "stderr_present": bool(result.stderr),
            "stderr_sha256": hashlib.sha256(result.stderr.encode("utf-8")).hexdigest(),
        }
    timers = run_fixed("systemctl", ["list-timers", "--all", "--no-pager", PILOT_UNITS[1]], timeout=15)
    timers_data = {
        "exit_code": timers.returncode,
        "stdout_line_count": len(timers.stdout.splitlines()),
        "stdout_bytes": len(timers.stdout.encode("utf-8")),
        "stdout_sha256": hashlib.sha256(timers.stdout.encode("utf-8")).hexdigest(),
        "stderr_present": bool(timers.stderr),
        "stderr_sha256": hashlib.sha256(timers.stderr.encode("utf-8")).hexdigest(),
    }
    try:
        journal = run_fixed("journalctl", [
            "--no-pager", "--output=short-iso", "--lines=100",
            "--unit", PILOT_UNITS[0], "--unit", PILOT_UNITS[1], "--boot",
        ], timeout=20, max_output=256 * 1024)
        journal_data = {
            "exit_code": journal.returncode,
            "stdout_line_count": len(journal.stdout.splitlines()),
            "stdout_bytes": len(journal.stdout.encode("utf-8")),
            "stdout_sha256": hashlib.sha256(journal.stdout.encode("utf-8")).hexdigest(),
            "stderr_present": bool(journal.stderr),
            "stderr_sha256": hashlib.sha256(journal.stderr.encode("utf-8")).hexdigest(),
        }
    except AcceptanceError as exc:
        journal_data = {"available": False, "error": type(exc).__name__}
    return {
        "systemctl_show": unit_show,
        "systemctl_list_timers": timers_data,
        "journal": journal_data,
        "files": {
            unit: file_observation(Path("/etc/systemd/system") / unit)
            for unit in PILOT_UNITS
        } | {
            "unmanaged_sentinel": file_observation(SENTINEL_PATH),
            "scheduler_config": file_observation(SCHEDULER_PATH),
        },
        "ledger": ledger_summary(),
    }


def _attestations(args: argparse.Namespace) -> dict[str, bool]:
    return {
        "ubuntu_server_24_04_image": bool(args.server_image_attested),
        "network_isolated_from_production": bool(args.network_isolation_attested),
        "no_production_credentials_disks_or_endpoints": bool(args.no_production_material_attested),
        "powered_off_snapshot_or_recreate_available": bool(args.snapshot_restore_attested),
        "operator_has_verified_hypervisor_vm_id": bool(args.vm_identity_attested),
    }


def do_preflight(args: argparse.Namespace) -> int:
    if os.geteuid() != 0:
        raise AcceptanceError("preflight must run as root inside the disposable VM")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}", args.vm_id):
        raise AcceptanceError("VM ID must be a non-empty operator-supplied safe identifier")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}", args.snapshot_id):
        raise AcceptanceError("snapshot ID must be a non-empty operator-supplied safe identifier")
    env_summary = validate_no_secret_environment()
    attestations = _attestations(args)
    if not all(attestations.values()):
        missing = [key for key, value in attestations.items() if not value]
        raise AcceptanceError("operator attestations missing: " + ", ".join(missing))
    marker = validate_marker(ack=args.acknowledgement)
    environment = {
        "environment_safety": env_summary,
        "os_release": require_server_profile(),
        "systemd": check_systemd_vm(),
        "resources": collect_resource_limits(),
        "boot_and_machine": __import__("ownership_vm_acceptance_support").get_boot_and_machine_identity(),
    }
    source = validate_acceptance_checkout(args.acceptance_repo)
    harness = validate_harness_checkout(
        args.harness_repo,
        expected_commit=args.expected_harness_commit,
        expected_tree=args.expected_harness_tree,
    )
    pristine = require_pristine_systemd()
    evidence_dir, run_id = create_run_directory(args.evidence_root)
    store = EvidenceStore(evidence_dir)
    payload = {
        "schema_version": 3,
        "result": "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE",
        "run_id": run_id,
        "created_at_utc": utc_now(),
        "repository": "brusvv/server-deployment",
        "vm_id": args.vm_id,
        "snapshot_id": args.snapshot_id,
        "machine_id_sha256": environment["boot_and_machine"]["machine_id_sha256"],
        "boot_id": environment["boot_and_machine"]["boot_id"],
        "acceptance_commit": source["commit"],
        "acceptance_tree": source["tree"],
        "acceptance_parents": source["parents"],
        "harness_commit": harness["commit"],
        "harness_tree": harness["tree"],
        "environment": environment,
        "marker": marker,
        "operator_attestations": attestations,
        "pristine": pristine,
        "scenario_status": {f"VM-{i:02d}": "NOT_RUN" for i in range(1, 9)},
        "limitations": [
            "VM identity, image identity, network isolation and snapshot/recreate capability are operator attestations.",
            "A preflight pass is not live-systemd acceptance and does not execute VM-01..VM-08.",
        ],
    }
    store.write("preflight.json", payload)
    print(json.dumps({
        "result": payload["result"], "run_id": run_id,
        "evidence_dir": str(evidence_dir),
        "acceptance_commit": source["commit"], "acceptance_tree": source["tree"],
        "harness_commit": harness["commit"], "harness_tree": harness["tree"],
        "scenario_status": payload["scenario_status"],
    }, indent=2))
    return 0


def do_snapshot(args: argparse.Namespace) -> int:
    if os.geteuid() != 0:
        raise AcceptanceError("snapshot collection must run as root")
    if args.acknowledgement != "I_CONFIRM_DISPOSABLE_VM":
        raise AcceptanceError("explicit disposable-VM acknowledgement is required")
    validate_no_secret_environment()
    validate_marker(ack=args.acknowledgement)
    require_server_profile()
    collect_resource_limits()
    store = EvidenceStore(args.evidence_dir)
    record = validate_preflight_record(
        store, source_repo=args.acceptance_repo, harness_repo=args.harness_repo,
        expected_harness_commit=args.expected_harness_commit,
        expected_harness_tree=args.expected_harness_tree,
        expected_vm_id=args.vm_id, expected_snapshot_id=args.snapshot_id,
    )
    case = args.case or "main"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", case):
        raise AcceptanceError("case must be a short filesystem-safe identifier")
    boot = __import__("ownership_vm_acceptance_support").get_boot_and_machine_identity()
    state = collect_system_state()
    filename = f"{args.scenario.lower()}-{case}-{args.phase}.json"
    payload = {
        "schema_version": 1,
        "result": "OBSERVATION_ONLY",
        "run_id": record["run_id"],
        "scenario_id": args.scenario,
        "case": case,
        "phase": args.phase,
        "created_at_utc": utc_now(),
        "acceptance_commit": record["acceptance_commit"],
        "acceptance_tree": record["acceptance_tree"],
        "harness_commit": record["harness_commit"],
        "harness_tree": record["harness_tree"],
        "vm_id": record["vm_id"],
        "snapshot_id": record["snapshot_id"],
        "boot_id": boot["boot_id"],
        "machine_id_sha256": boot["machine_id_sha256"],
        "system_state": state,
        "reported_scenario_status": "NOT_RUN",
        "note": "Observation only. This snapshot does not execute lifecycle operations or assert PASS.",
    }
    store.write(filename, payload)
    print(json.dumps({"result": payload["result"], "evidence": str(args.evidence_dir / filename),
                      "scenario": args.scenario, "phase": args.phase, "reported_status": "NOT_RUN"}, indent=2))
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    preflight = sub.add_parser("preflight", help="validate disposable VM and write initial preflight evidence")
    preflight.add_argument("--acceptance-repo", type=Path, default=Path("/opt/server-deployment"))
    preflight.add_argument("--harness-repo", type=Path, default=Path("/opt/server-deployment-harness"))
    preflight.add_argument("--expected-harness-commit", required=True, help="reviewed full Git commit SHA for the harness checkout")
    preflight.add_argument("--expected-harness-tree", required=True, help="reviewed full Git tree SHA for the harness checkout")
    preflight.add_argument("--evidence-root", type=Path, default=DEFAULT_EVIDENCE_ROOT)
    preflight.add_argument("--vm-id", required=True)
    preflight.add_argument("--snapshot-id", required=True)
    preflight.add_argument("--acknowledgement", default=None)
    preflight.add_argument("--server-image-attested", action="store_true")
    preflight.add_argument("--network-isolation-attested", action="store_true")
    preflight.add_argument("--no-production-material-attested", action="store_true")
    preflight.add_argument("--snapshot-restore-attested", action="store_true")
    preflight.add_argument("--vm-identity-attested", action="store_true")
    preflight.set_defaults(handler=do_preflight)

    snapshot = sub.add_parser("snapshot", help="write a read-only before/after system observation")
    snapshot.add_argument("--acceptance-repo", type=Path, default=Path("/opt/server-deployment"))
    snapshot.add_argument("--harness-repo", type=Path, default=Path("/opt/server-deployment-harness"))
    snapshot.add_argument("--expected-harness-commit", required=True, help="reviewed full Git commit SHA for the harness checkout")
    snapshot.add_argument("--expected-harness-tree", required=True, help="reviewed full Git tree SHA for the harness checkout")
    snapshot.add_argument("--evidence-dir", type=Path, required=True)
    snapshot.add_argument("--vm-id", required=True)
    snapshot.add_argument("--snapshot-id", required=True)
    snapshot.add_argument("--acknowledgement", default=None)
    snapshot.add_argument("--scenario", choices=[f"VM-{i:02d}" for i in range(1, 9)], required=True)
    snapshot.add_argument("--case", default="main")
    snapshot.add_argument("--phase", choices=("before", "after"), required=True)
    snapshot.set_defaults(handler=do_snapshot)
    return parser


def main() -> int:
    parser = make_parser()
    args = parser.parse_args()
    try:
        if args.command in {"preflight", "snapshot"}:
            validate_executed_harness_tools(
                args.harness_repo,
                entrypoint_path=Path(__file__),
                expected_commit=args.expected_harness_commit,
                expected_tree=args.expected_harness_tree,
            )
            args.acknowledgement = args.acknowledgement or os.environ.get("OWNERSHIP_DISPOSABLE_VM_ACK")
        return args.handler(args)
    except (AcceptanceError, EvidenceError, OSError, UnicodeError, ValueError, KeyError) as exc:
        print(f"BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
