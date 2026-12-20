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
import sys
import uuid
from pathlib import Path
from typing import Any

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
