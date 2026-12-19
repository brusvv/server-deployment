#!/usr/bin/env python3
"""Fail-closed preflight and snapshot collector for Ownership VM acceptance.

This tool does not run or mutate the Ownership lifecycle. It verifies that the
operator is inside a separately provisioned disposable VM, checks the exact
detached acceptance checkout and systemd prerequisites, and writes sanitized
system observations plus SHA-256 manifests. The eight lifecycle scenarios
remain manual runbook operations on the isolated guest.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

EXPECTED_REPOSITORY = "brusvv/server-deployment"
EXPECTED_BRANCH = "feature/ownership-provenance-lifecycle"
DEFAULT_COMMIT = "992a9514e4a8bf771670d9f1e06cb8b8891bcc19"
DEFAULT_TREE = "e3ab4e63a759bf0f20603b39c2224752c70f7013"
DEFAULT_PARENTS = (
    "e1c76d3971e952237676d6980b893cc24f9267d9",
    "0ab33db0ecfb5f1e93c5fa43580cdeb688760b36",
)
OPT_IN_MARKER = Path("/etc/server-deployment-ownership-disposable-vm")
PILOT_UNITS = (
    "server-deployment-routing-sources.service",
    "server-deployment-routing-sources.timer",
)
SENTINEL = Path("/etc/systemd/system/ownership-vm-unmanaged-sentinel.service")
LEDGER = Path("/var/lib/server-deployment/ownership/ledger.json")
SCHEDULER_CONFIG = Path("/var/lib/server-deployment/routing/auto-update.yaml")
UNIT_ROOTS = (
    Path("/etc/systemd/system"),
    Path("/run/systemd/system"),
    Path("/usr/lib/systemd/system"),
)
SENSITIVE_ENV_NAMES = ("TOKEN", "PASSWORD", "PASSWD", "SECRET", "PRIVATE_KEY", "CREDENTIAL", "API_KEY")
REDACT = re.compile(
    r"(?i)(\b(?:token|password|passwd|secret|authorization|private[_ -]?key|credential)\b\s*[:=]\s*)([^\s,;]+)"
)
COMMAND_LOG: list[dict[str, Any]] = []


class PreflightError(RuntimeError):
    pass


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sanitize(text: str) -> str:
    return REDACT.sub(r"\1[REDACTED]", text)


def run(argv: list[str], *, timeout: int = 20, redact_output: bool = False) -> dict[str, Any]:
    """Run a read-only observation command and retain output/exit status."""
    try:
        completed = subprocess.run(
            argv,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PreflightError(f"command failed to execute: {argv[0]}: {exc}") from exc
    stdout = sanitize(completed.stdout) if redact_output else completed.stdout
    stderr = sanitize(completed.stderr) if redact_output else completed.stderr
    entry = {
        "argv": argv,
        "exit_code": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
    COMMAND_LOG.append(entry)
    return entry


def require_root() -> None:
    if os.geteuid() != 0:
        raise PreflightError("run this collector as root inside the disposable guest")


def require_opt_in() -> None:
    if os.environ.get("OWNERSHIP_DISPOSABLE_VM_ACK") != "I_CONFIRM_DISPOSABLE_VM":
        raise PreflightError(
            "explicit acknowledgement required: set OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM"
        )
    try:
        marker = OPT_IN_MARKER.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PreflightError(f"disposable-VM opt-in marker missing/unreadable: {OPT_IN_MARKER}") from exc
    info = OPT_IN_MARKER.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        raise PreflightError("disposable-VM marker must be a root-owned single-link regular file with mode 0600")
    if marker != "DISPOSABLE OWNERSHIP ACCEPTANCE VM — DO NOT USE ON PRODUCTION":
        raise PreflightError("disposable-VM marker content does not match the exact opt-in phrase")


def require_command(name: str) -> str:
    resolved = shutil.which(name)
    if not resolved:
        raise PreflightError(f"required command not found: {name}")
    return resolved


def read_os_release() -> dict[str, str]:
    result: dict[str, str] = {}
    path = Path("/etc/os-release")
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            result[key] = value.strip().strip('"')
    return result


def require_resource_floor() -> dict[str, int]:
    cpus = os.cpu_count() or 0
    mem_total = 0
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if line.startswith("MemTotal:"):
            mem_total = int(line.split()[1]) * 1024
            break
    fs = os.statvfs("/")
    disk_total = fs.f_frsize * fs.f_blocks
    if cpus < 2:
        raise PreflightError(f"VM must have at least 2 vCPU; detected {cpus}")
    if mem_total < 4 * 1024**3:
        raise PreflightError(f"VM must have at least 4 GiB RAM; detected {mem_total} bytes")
    if disk_total < 20 * 1024**3:
        raise PreflightError(f"VM root filesystem must be at least 20 GiB; detected {disk_total} bytes")
    return {"vcpus": cpus, "memory_bytes": mem_total, "root_filesystem_bytes": disk_total}


def require_vm_systemd() -> dict[str, str]:
    pid1 = run(["ps", "-p", "1", "-o", "comm="])
    if pid1["exit_code"] != 0 or pid1["stdout"].strip() != "systemd":
        raise PreflightError("PID 1 is not systemd; containers/systemd shims are not accepted")
    virt = run(["systemd-detect-virt", "--vm"])
    if virt["exit_code"] != 0 or not virt["stdout"].strip() or virt["stdout"].strip() in {"none", "docker", "podman", "lxc"}:
        raise PreflightError("systemd-detect-virt did not confirm a supported full VM")
    cgroup = Path("/proc/1/cgroup").read_text(encoding="utf-8", errors="replace").lower()
    if any(token in cgroup for token in ("docker", "podman", "kubepods", "containerd", "lxc")):
        raise PreflightError("PID 1 cgroup indicates a container runtime")
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        raise PreflightError("container marker found")
    manager = run(["systemctl", "is-system-running"])
    if manager["exit_code"] not in (0, 1) or manager["stdout"].strip() not in {"running", "degraded"}:
        raise PreflightError("systemd manager is not operational")
    version = run(["systemctl", "--version"])
    version_line = version["stdout"].splitlines()[0] if version["stdout"].splitlines() else "unknown"
    return {
        "pid1": pid1["stdout"].strip(),
        "virtualization": virt["stdout"].strip(),
        "manager_state": manager["stdout"].strip(),
        "systemctl_version": version_line,
    }


def safe_environment_summary() -> dict[str, Any]:
    # Values are never exported. Presence of secret-like names is a hard stop.
    present = sorted(name for name in os.environ if any(token in name.upper() for token in SENSITIVE_ENV_NAMES))
    if present:
        raise PreflightError(
            "secret-like environment variables are present; unset them before evidence collection: "
            + ", ".join(present)
        )
    return {"secret_like_environment_variables": "none_detected"}


def require_baseline(repo: Path, expected_commit: str, expected_tree: str) -> dict[str, Any]:
    if not (repo / ".git").exists():
        raise PreflightError("acceptance repository checkout not found")
    top = run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"])
    head = run(["git", "-C", str(repo), "rev-parse", "HEAD"])
    tree = run(["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"])
    status = run(["git", "-C", str(repo), "status", "--porcelain"])
    remote = run(["git", "-C", str(repo), "remote", "get-url", "origin"], redact_output=True)
    if top["exit_code"] != 0:
        raise PreflightError("acceptance path is not a valid Git checkout")
    if head["exit_code"] != 0 or head["stdout"].strip() != expected_commit:
        raise PreflightError(f"wrong acceptance HEAD: {head['stdout'].strip()}")
    if tree["exit_code"] != 0 or tree["stdout"].strip() != expected_tree:
        raise PreflightError(f"wrong acceptance tree: {tree['stdout'].strip()}")
    if status["exit_code"] != 0 or status["stdout"].strip():
        raise PreflightError("acceptance checkout is not clean")
    origin = remote["stdout"].strip()
    if remote["exit_code"] != 0:
        raise PreflightError("could not inspect Git origin")
    parsed = urlparse(origin)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise PreflightError("origin must use the credential-free HTTPS GitHub URL")
    if parsed.username or parsed.password or parsed.query:
        raise PreflightError("origin contains credentials or query parameters; use a clean repository URL")
    if parsed.path.rstrip("/").removesuffix(".git") != "/brusvv/server-deployment":
        raise PreflightError("origin is not the expected public repository")
    parents = run(["git", "-C", str(repo), "show", "-s", "--format=%P", expected_commit])
    parent_list = parents["stdout"].strip().split()
    if parents["exit_code"] != 0 or parent_list != list(DEFAULT_PARENTS):
        raise PreflightError("acceptance commit parent list does not match recorded merge provenance")
    return {
        "repository": EXPECTED_REPOSITORY,
        "branch_context": EXPECTED_BRANCH,
        "commit": expected_commit,
        "tree": expected_tree,
        "parents": parent_list,
        "clean": True,
        "origin": "https://github.com/brusvv/server-deployment.git",
    }


def find_pilot_references() -> list[str]:
    """Find pilot unit names/aliases in unit roots without following symlinks."""
    found: list[str] = []
    for root in UNIT_ROOTS:
        if not root.is_dir():
            continue
        for current, dirs, files in os.walk(root, followlinks=False):
            names = list(dirs) + list(files)
            for name in names:
                candidate = Path(current) / name
                if name in PILOT_UNITS:
                    if candidate != root / name:
                        found.append(str(candidate))
                elif name in {f"{unit}.d" for unit in PILOT_UNITS}:
                    if candidate != root / name:
                        found.append(str(candidate))
                # systemd aliases are symlinks whose link target names the
                # managed unit. Inspect link text without following it.
                if candidate.is_symlink():
                    try:
                        link_text = os.readlink(candidate)
                    except OSError:
                        found.append(str(candidate))
                    else:
                        if any(unit in link_text for unit in PILOT_UNITS):
                            found.append(str(candidate))
    return sorted(set(found))


def require_pristine() -> dict[str, Any]:
    observations = []
    for unit in PILOT_UNITS:
        state = run(["systemctl", "show", unit, "--property=LoadState", "--value"])
        if state["exit_code"] not in (0, 1, 4) or state["stdout"].strip() not in {"", "not-found"}:
            raise PreflightError(
                f"pilot unit is already known to systemd: {unit} LoadState={state['stdout'].strip()}"
            )
        for root in UNIT_ROOTS:
            for path in (root / unit, root / f"{unit}.d"):
                if path.exists() or path.is_symlink():
                    raise PreflightError(f"pilot unit path already exists; restore clean snapshot: {path}")
        observations.append({"unit": unit, "load_state": state["stdout"].strip() or "not-found"})
    references = find_pilot_references()
    if references:
        raise PreflightError("pilot unit reference found in systemd wants/alias paths: " + ", ".join(references))
    for path in (LEDGER.parent, SCHEDULER_CONFIG):
        if path.exists() or path.is_symlink():
            raise PreflightError(f"pilot state already exists; restore clean snapshot: {path}")
    return {
        "units": observations,
        "unit_references": "none",
        "ownership_ledger": "absent",
        "scheduler_config": "absent",
    }


def file_observation(path: Path) -> dict[str, Any]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"path": str(path), "state": "absent"}
    metadata = {
        "path": str(path),
        "mode": oct(stat.S_IMODE(info.st_mode)),
        "uid": info.st_uid,
        "gid": info.st_gid,
        "link_count": info.st_nlink,
        "device": info.st_dev,
        "inode": info.st_ino,
        "size_bytes": info.st_size,
        "mtime_ns": info.st_mtime_ns,
        "ctime_ns": info.st_ctime_ns,
    }
    if stat.S_ISLNK(info.st_mode):
        return {**metadata, "state": "symlink", "sha256": None}
    if not stat.S_ISREG(info.st_mode):
        return {**metadata, "state": "not_regular", "sha256": None}
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    digest = hashlib.sha256()
    with os.fdopen(fd, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {**metadata, "state": "regular", "sha256": digest.hexdigest()}


def ledger_summary() -> dict[str, Any]:
    observed = file_observation(LEDGER)
    if observed["state"] != "regular":
        return observed
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(LEDGER, flags)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return {**observed, "ledger_parse": f"ERROR: {type(exc).__name__}"}
    resources = []
    for record in document.get("resources", []):
        identity = record.get("identity", {}) if isinstance(record, dict) else {}
        ownership = record.get("ownership", {}) if isinstance(record, dict) else {}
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
            "evidence_count": len(record.get("evidence", [])),
            "evidence_kinds": sorted({
                item.get("kind") for item in record.get("evidence", [])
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
    units = {}
    for unit in PILOT_UNITS:
        units[unit] = run([
            "systemctl", "show", unit, "--no-pager",
            "--property=Id", "--property=LoadState", "--property=FragmentPath",
            "--property=NeedDaemonReload", "--property=ActiveState", "--property=UnitFileState",
            "--property=ExecStart", "--property=TimersCalendar", "--property=Unit", "--property=DropInPaths",
        ])
    timers = run(["systemctl", "list-timers", "--all", "--no-pager", PILOT_UNITS[1]])
    journals = {}
    if shutil.which("journalctl"):
        for unit in PILOT_UNITS:
            journals[unit] = run(
                ["journalctl", "--no-pager", "--output=short-iso", "--lines=200", "--unit", unit, "--boot"],
                timeout=30,
                redact_output=True,
            )
    files = {
        unit: file_observation(Path("/etc/systemd/system") / unit)
        for unit in PILOT_UNITS
    }
    files["unmanaged_sentinel"] = file_observation(SENTINEL)
    config = file_observation(SCHEDULER_CONFIG)
    return {
        "systemctl_show": units,
        "systemctl_list_timers": timers,
        "journal": journals,
        "unit_files": files,
        "scheduler_config_file": config,
        "ledger": ledger_summary(),
    }


def atomic_evidence_write(evidence_dir: Path, filename: str, payload: dict[str, Any]) -> Path:
    evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = evidence_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise PreflightError("evidence directory must be a real root-owned directory, not a symlink")
    os.chmod(evidence_dir, 0o700)
    target = evidence_dir / filename
    hash_path = evidence_dir / f"{filename}.sha256"
    if target.exists() or target.is_symlink():
        raise PreflightError(f"evidence file already exists; use a new run/phase: {target}")
    if hash_path.exists() or hash_path.is_symlink():
        raise PreflightError(f"evidence digest already exists: {hash_path}")
    raw = json.dumps(payload, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    tmp = evidence_dir / f".{filename}.{uuid.uuid4().hex}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        os.chmod(target, 0o600)
        dir_fd = os.open(evidence_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    digest = hashlib.sha256(raw).hexdigest()
    hash_path.write_text(f"{digest}  {filename}\n", encoding="utf-8")
    os.chmod(hash_path, 0o600)
    return target


def common_preflight(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    require_root()
    require_opt_in()
    env_summary = safe_environment_summary()
    os_release = read_os_release()
    if os_release.get("ID") != "ubuntu" or os_release.get("VERSION_ID") != "24.04":
        raise PreflightError("guest must run Ubuntu Server 24.04")
    vm = require_vm_systemd()
    resources = require_resource_floor()
    baseline = require_baseline(args.acceptance_repo, args.expected_commit, args.expected_tree)
    return {
        "os_release": {k: os_release.get(k) for k in ("ID", "VERSION_ID", "PRETTY_NAME", "VERSION_CODENAME")},
        "kernel": run(["uname", "-a"])["stdout"].strip(),
        "hostname": run(["hostnamectl", "--static"])["stdout"].strip(),
        "systemd": vm,
        "resources": resources,
        "checkout": baseline,
        "environment": env_summary,
    }, baseline


def do_preflight(args: argparse.Namespace) -> int:
    if not args.vm_id.strip() or not args.snapshot_id.strip():
        raise PreflightError("VM ID and powered-off snapshot ID are required")
    if not (args.server_image_attested and args.network_isolation_attested and args.no_production_material_attested):
        raise PreflightError(
            "operator attestations required: server image, isolated network, no production secrets/disks/endpoints"
        )
    environment, baseline = common_preflight(args)
    pristine = require_pristine()
    state = collect_system_state()
    run_id = str(uuid.uuid4())
    payload = {
        "schema_version": 1,
        "result": "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE",
        "created_at_utc": utc_now(),
        "run_id": run_id,
        "vm_id": args.vm_id,
        "snapshot_id": args.snapshot_id,
        "operator_attestations": {
            "ubuntu_server_image": True,
            "network_isolated_from_production": True,
            "production_credentials_disks_endpoints_absent": True,
        },
        **environment,
        "pristine": pristine,
        "initial_system_state": state,
        "scenario_status": {f"VM-{i:02d}": "NOT_RUN" for i in range(1, 9)},
        "note": "Preflight only. This command does not execute VM-01..VM-08 or claim lifecycle acceptance.",
        "command_log": COMMAND_LOG,
    }
    target = atomic_evidence_write(args.evidence_dir, "preflight.json", payload)
    print(json.dumps({
        "result": payload["result"], "evidence": str(target), "run_id": run_id,
        "vm_id": args.vm_id, "snapshot_id": args.snapshot_id,
        "commit": baseline["commit"], "tree": baseline["tree"],
    }, indent=2))
    return 0


def do_snapshot(args: argparse.Namespace) -> int:
    require_root()
    require_opt_in()
    env_summary = safe_environment_summary()
    preflight_path = args.evidence_dir / "preflight.json"
    try:
        preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PreflightError("preflight.json missing/invalid; run preflight first") from exc
    digest_path = args.evidence_dir / "preflight.json.sha256"
    try:
        recorded_digest = digest_path.read_text(encoding="ascii").split()[0]
        actual_digest = hashlib.sha256(preflight_path.read_bytes()).hexdigest()
    except (OSError, IndexError) as exc:
        raise PreflightError("preflight evidence digest missing/invalid") from exc
    if recorded_digest != actual_digest:
        raise PreflightError("preflight evidence SHA-256 mismatch; refuse snapshot")
    if preflight.get("result") != "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE":
        raise PreflightError("preflight evidence is not an accepted preflight result")
    if preflight.get("checkout", {}).get("commit") != args.expected_commit:
        raise PreflightError("preflight acceptance commit differs from requested snapshot commit")
    if preflight.get("checkout", {}).get("tree") != args.expected_tree:
        raise PreflightError("preflight acceptance tree differs from requested snapshot tree")
    os_release = read_os_release()
    if os_release.get("ID") != "ubuntu" or os_release.get("VERSION_ID") != "24.04":
        raise PreflightError("guest must still run Ubuntu Server 24.04")
    vm = require_vm_systemd()
    baseline = require_baseline(args.acceptance_repo, args.expected_commit, args.expected_tree)
    state = collect_system_state()
    payload = {
        "schema_version": 1,
        "result": "OBSERVATION_ONLY",
        "created_at_utc": utc_now(),
        "run_id": preflight["run_id"],
        "vm_id": preflight["vm_id"],
        "snapshot_id": preflight["snapshot_id"],
        "scenario": args.scenario,
        "phase": args.phase,
        "reported_scenario_status": "NOT_RUN",
        "checkout": baseline,
        "systemd": vm,
        "environment": env_summary,
        "system_state": state,
        "note": "Observation only. This snapshot does not assert PASS/FAIL and does not execute lifecycle operations.",
        "command_log": COMMAND_LOG,
    }
    case = args.case or "main"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", case):
        raise PreflightError("case must be a short filesystem-safe identifier")
    filename = f"{args.scenario.lower()}-{case}-{args.phase}.json"
    target = atomic_evidence_write(args.evidence_dir, filename, payload)
    print(json.dumps({"result": payload["result"], "evidence": str(target),
                      "scenario": args.scenario, "phase": args.phase}, indent=2))
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--expected-commit", default=DEFAULT_COMMIT)
    common.add_argument("--expected-tree", default=DEFAULT_TREE)
    common.add_argument("--acceptance-repo", type=Path, default=Path("/opt/server-deployment"))
    common.add_argument("--evidence-dir", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    preflight = sub.add_parser("preflight", parents=[common])
    preflight.add_argument("--vm-id", required=True)
    preflight.add_argument("--snapshot-id", required=True)
    preflight.add_argument("--server-image-attested", action="store_true")
    preflight.add_argument("--network-isolation-attested", action="store_true")
    preflight.add_argument("--no-production-material-attested", action="store_true")
    preflight.set_defaults(handler=do_preflight)
    snapshot = sub.add_parser("snapshot", parents=[common])
    snapshot.add_argument("--scenario", choices=[f"VM-{i:02d}" for i in range(1, 9)], required=True)
    snapshot.add_argument("--phase", choices=["before", "after"], required=True)
    snapshot.add_argument("--case", default="main", help="unique subcase name, e.g. after_planned")
    snapshot.set_defaults(handler=do_snapshot)
    return parser


def main() -> int:
    args = make_parser().parse_args()
    try:
        return args.handler(args)
    except PreflightError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"BLOCKED: evidence collector error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
