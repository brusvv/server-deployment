#!/usr/bin/env python3
"""Shared safety, host inspection and tamper-evident evidence helpers for Ownership VM acceptance."""
from __future__ import annotations

import hashlib
import json
import os
import re
import resource
import signal
import stat
import sys
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

EXPECTED_REPOSITORY = "brusvv/server-deployment"
# Immutable source-under-test baseline for the consolidated PR #84 candidate.
# The separate harness checkout is pinned independently by the operator/reviewer.
EXPECTED_ACCEPTANCE_COMMIT = "3ce02bdbb9d865514d593b4546a0e734b14af4b1"
EXPECTED_ACCEPTANCE_TREE = "34c485b85da60eb4cc280a824d63c3f241198af4"
EXPECTED_ACCEPTANCE_PARENTS = (
    "0b676d4dbf9a5cc1280bb181ecaebfc92fae8708",
)
EXPECTED_MARKER = "DISPOSABLE OWNERSHIP ACCEPTANCE VM — DO NOT USE ON PRODUCTION"
MARKER_PATH = Path("/etc/server-deployment-ownership-disposable-vm")
PILOT_UNITS = (
    "server-deployment-routing-sources.service",
    "server-deployment-routing-sources.timer",
)
SECRET_KEY_PARTS = (
    "token", "password", "passwd", "secret", "private_key", "private-key",
    "credential", "authorization", "api_key", "apikey", "client_secret",
)
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)(\b(?:token|password|passwd|secret|authorization|api[_-]?key|client[_-]?secret)\b\s*[:=]\s*)([^\s,;\"']+)"),
    re.compile(r"(?i)(\b(?:token|password|secret|api[_-]?key)\b\s*\"\s*:\s*\")([^\"]+)"),
    re.compile(r"(?i)(://[^:/\s]+:)[^@/\s]+(@)"),
    re.compile(r"(?i)(--(?:token|password|secret|api[-_]?key)(?:=|\s+))([^\s]+)"),
    re.compile(r"(?i)(\b(?:gh[pousr]_|github_pat_))([A-Za-z0-9_]{12,})"),
    re.compile(r"(?i)(\bsk-)([A-Za-z0-9_-]{16,})"),
)
_ALLOWED_EXECUTABLES = {
    "git": ("/usr/bin/git", "/bin/git"),
    "ps": ("/usr/bin/ps", "/bin/ps"),
    "systemctl": ("/usr/bin/systemctl", "/bin/systemctl"),
    "systemd-detect-virt": ("/usr/bin/systemd-detect-virt", "/bin/systemd-detect-virt"),
    "systemd-analyze": ("/usr/bin/systemd-analyze", "/bin/systemd-analyze"),
    "journalctl": ("/usr/bin/journalctl", "/bin/journalctl"),
    "hostnamectl": ("/usr/bin/hostnamectl", "/bin/hostnamectl"),
    "dpkg-query": ("/usr/bin/dpkg-query", "/bin/dpkg-query"),
}


class AcceptanceError(RuntimeError):
    pass


class EvidenceError(AcceptanceError):
    pass


@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_text(value: str) -> str:
    result = value
    for pattern in _SECRET_PATTERNS:
        if pattern.pattern.startswith("(?i)(://"):
            result = pattern.sub(r"\1[REDACTED]\2", result)
        else:
            result = pattern.sub(r"\1[REDACTED]", result)
    result = re.sub(
        r"(?i)(--(?:token|password|secret|api[-_]?key)(?:=|\s+))([^\s]+)",
        r"\1[REDACTED]", result,
    )
    result = re.sub(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----",
        "[REDACTED PRIVATE KEY]", result, flags=re.IGNORECASE,
    )
    result = re.sub(
        r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}(?![A-Za-z0-9_-])",
        "[REDACTED JWT]", result,
    )
    result = re.sub(r"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])", "[REDACTED AWS KEY]", result)
    return result


def sanitize_value(value: Any, *, key: str = "") -> Any:
    lowered = key.lower().replace("-", "_")
    if any(part in lowered for part in SECRET_KEY_PARTS):
        return "[REDACTED]"
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        return {str(k): sanitize_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item, key=key) for item in value]
    if isinstance(value, tuple):
        return [sanitize_value(item, key=key) for item in value]
    if value is None or type(value) in (str, int, float, bool):
        return value
    return repr(type(value).__name__)


def reject_unsanitized_secrets(value: Any, *, path: str = "$") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).lower().replace("-", "_")
            if any(part in lowered for part in SECRET_KEY_PARTS) and child not in (None, "[REDACTED]"):
                raise EvidenceError(f"secret-like field was not redacted at {path}.{key}")
            reject_unsanitized_secrets(child, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            reject_unsanitized_secrets(child, path=f"{path}[{index}]")
    elif isinstance(value, str):
        # Sanitization is applied before verification. Remove only the exact
        # markers emitted by sanitize_text(), so "Authorization: [REDACTED]"
        # is accepted but original Bearer/CLI/URL credentials still match.
        # Remove the complete sensitive key/value when its value is already
        # marked. Replace with whitespace so the next CLI argument cannot be
        # mistaken for the redacted field's value (e.g. Authorization: then --token).
        inspect_value = re.sub(
            r"(?i)\b(?:token|password|passwd|secret|authorization|api[_-]?key|client[_-]?secret)\b"
            r"\s*[:=]\s*(?:Bearer\s+)?\[REDACTED(?: PRIVATE KEY| JWT| AWS KEY)?\]",
            " ",
            value,
        )
        inspect_value = re.sub(
            r"\[REDACTED(?: PRIVATE KEY| JWT| AWS KEY)?\]",
            " ",
            inspect_value,
        )
        command_secret = re.compile(r"(?i)--(?:token|password|secret|api[-_]?key)(?:=|\s+)[^\s]+")
        extra_patterns = (
            re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}(?![A-Za-z0-9_-])"),
            re.compile(r"(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])"),
        )
        for pattern in (*_SECRET_PATTERNS, command_secret, *extra_patterns):
            if pattern.search(inspect_value):
                raise EvidenceError(f"secret-like value was not redacted at {path}")


def _stat_identity(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
        info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def open_directory_nofollow(path: Path, *, expected_uid: int | None = None,
                            required_mode: int | None = None) -> int:
    """Open every directory component with O_NOFOLLOW; return final directory fd."""
    path = Path(path)
    if not path.is_absolute():
        raise AcceptanceError(f"directory path must be absolute: {path}")
    fd = os.open("/", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        components = path.parts[1:]
        for index, part in enumerate(components):
            if part in ("", ".", ".."):
                raise AcceptanceError(f"unsafe directory component in {path}")
            next_fd = os.open(
                part,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                dir_fd=fd,
            )
            info = os.fstat(next_fd)
            if not stat.S_ISDIR(info.st_mode):
                os.close(next_fd)
                raise AcceptanceError(f"non-directory path component: {part}")
            if info.st_uid not in {0, os.geteuid()}:
                os.close(next_fd)
                raise AcceptanceError(f"directory component has an untrusted owner: {part}")
            if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                is_final = index == len(components) - 1
                sticky_tmp = not is_final and info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
                if not sticky_tmp:
                    os.close(next_fd)
                    raise AcceptanceError(f"writable path component is not trusted: {part}")
            os.close(fd)
            fd = next_fd
        info = os.fstat(fd)
        if expected_uid is not None and info.st_uid != expected_uid:
            raise AcceptanceError(f"directory owner mismatch: {path}")
        if required_mode is not None and stat.S_IMODE(info.st_mode) != required_mode:
            raise AcceptanceError(f"directory mode mismatch: {path}")
        return fd
    except Exception:
        os.close(fd)
        raise


def safe_read_file(path: Path, *, max_bytes: int = 1024 * 1024, owner_uid: int | None = None,
                   required_mode: int | None = None, allow_hardlinks: bool = False) -> tuple[bytes, os.stat_result]:
    """Read one regular file without following its final symlink and detect replacement races."""
    path = Path(path)
    parent_fd = open_directory_nofollow(path.parent)
    fd = -1
    try:
        before_path = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if not stat.S_ISREG(before_path.st_mode):
            raise AcceptanceError(f"expected regular file: {path}")
        if owner_uid is not None and before_path.st_uid != owner_uid:
            raise AcceptanceError(f"unexpected file owner: {path}")
        if not allow_hardlinks and before_path.st_nlink != 1:
            raise AcceptanceError(f"hard-linked file is forbidden: {path}")
        if required_mode is not None and stat.S_IMODE(before_path.st_mode) != required_mode:
            raise AcceptanceError(f"unexpected file mode: {path}")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path.name, flags, dir_fd=parent_fd)
        before_fd = os.fstat(fd)
        if _stat_identity(before_path) != _stat_identity(before_fd):
            raise AcceptanceError(f"file changed between lstat and open: {path}")
        if not stat.S_ISREG(before_fd.st_mode):
            raise AcceptanceError(f"opened object is not a regular file: {path}")
        if before_fd.st_size > max_bytes:
            raise AcceptanceError(f"file exceeds size limit: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise AcceptanceError(f"file exceeds size limit while reading: {path}")
        after_fd = os.fstat(fd)
        after_path = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if _stat_identity(before_fd) != _stat_identity(after_fd) or _stat_identity(after_fd) != _stat_identity(after_path):
            raise AcceptanceError(f"file was replaced or modified while being read: {path}")
        return b"".join(chunks), after_fd
    finally:
        if fd >= 0:
            os.close(fd)
        os.close(parent_fd)


def secure_executable(name: str) -> str:
    candidates = _ALLOWED_EXECUTABLES.get(name)
    if not candidates:
        raise AcceptanceError(f"command is not on the fixed executable allowlist: {name}")
    for candidate in candidates:
        try:
            info = os.stat(candidate, follow_symlinks=True)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0:
            raise AcceptanceError(f"command binary is not a root-owned regular file: {candidate}")
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise AcceptanceError(f"command binary is group/world writable: {candidate}")
        if not info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
            raise AcceptanceError(f"command binary is not executable: {candidate}")
        return os.path.realpath(candidate)
    raise AcceptanceError(f"required system executable is unavailable: {name}")


def _install_parent_death_signal() -> None:
    """Linux subprocess pre-exec hook: terminate the command if its runner dies."""
    parent_pid = os.getppid()
    import ctypes
    import signal
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        os._exit(127)
    if os.getppid() != parent_pid:
        os.kill(os.getpid(), signal.SIGTERM)


def _install_child_output_guard(*, parent_death_signal: bool, max_output: int) -> None:
    if parent_death_signal:
        if not sys.platform.startswith("linux"):
            os._exit(127)
        _install_parent_death_signal()
    limit = max_output + 1
    _soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    if hard != resource.RLIM_INFINITY and hard < limit:
        os._exit(127)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    except (OSError, ValueError):
        os._exit(127)


def _terminate_process_group(process: subprocess.Popen[Any], *, grace_seconds: float = 3.0) -> None:
    """Stop the complete command process group and always reap its leader."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            process.terminate()
        except OSError:
            pass
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass

    # The group may outlive its leader. Give descendants a bounded grace period,
    # then kill the whole group even when process.poll() already reports exit.
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            pass
        time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            process.kill()
        except OSError:
            pass
    if process.poll() is None:
        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired as exc:
            raise AcceptanceError("command process group could not be reaped after SIGKILL") from exc


def run_fixed(name: str, args: Iterable[str] = (), *, timeout: int = 15,
              max_output: int = 1024 * 1024, env: dict[str, str] | None = None,
              parent_death_signal: bool = False) -> CommandResult:
    if type(timeout) not in (int, float) or timeout <= 0 or timeout > 120:
        raise AcceptanceError("subprocess timeout must be within 0..120 seconds")
    if type(max_output) is not int or max_output < 1024 or max_output > 16 * 1024 * 1024:
        raise AcceptanceError("subprocess output limit must be within 1 KiB..16 MiB per stream")
    argv = [secure_executable(name), *[str(arg) for arg in args]]
    if any("\x00" in item for item in argv):
        raise AcceptanceError("NUL in subprocess argument")
    safe_env = {
        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8", "SYSTEMD_PAGER": "cat", "SYSTEMD_COLORS": "0",
    }
    if env:
        for key, value in env.items():
            if key not in {"SYSTEMD_UNIT_PATH", "SYSTEMD_OFFLINE"}:
                raise AcceptanceError(f"environment override is not permitted: {key}")
            safe_env[key] = value
    if parent_death_signal and not sys.platform.startswith("linux"):
        raise AcceptanceError("parent-death subprocess protection is Linux-only")
    try:
        with tempfile.TemporaryFile(mode="w+b") as stdout_file, tempfile.TemporaryFile(mode="w+b") as stderr_file:
            try:
                process = subprocess.Popen(
                    argv, stdin=subprocess.DEVNULL, stdout=stdout_file, stderr=stderr_file,
                    env=safe_env, close_fds=True, start_new_session=True,
                    preexec_fn=lambda: _install_child_output_guard(
                        parent_death_signal=parent_death_signal, max_output=max_output,
                    ),
                )
            except OSError as exc:
                raise AcceptanceError(f"{name} could not be executed safely: {type(exc).__name__}") from exc
            try:
                returncode = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                _terminate_process_group(process)
                raise AcceptanceError(f"{name} timed out after {timeout} seconds") from exc
            except BaseException:
                # A signal handler/KeyboardInterrupt can interrupt wait(). Kill
                # every descendant before propagating so no systemctl/journalctl
                # process is left running after the runner records BLOCKED.
                _terminate_process_group(process)
                raise
            stdout_file.flush()
            stderr_file.flush()
            stdout_size = os.fstat(stdout_file.fileno()).st_size
            stderr_size = os.fstat(stderr_file.fileno()).st_size
            if stdout_size > max_output or stderr_size > max_output:
                raise AcceptanceError(f"{name} exceeded its {max_output}-byte output limit")
            stdout_file.seek(0)
            stderr_file.seek(0)
            stdout_raw = stdout_file.read(max_output + 1)
            stderr_raw = stderr_file.read(max_output + 1)
    except subprocess.TimeoutExpired as exc:
        raise AcceptanceError(f"{name} timed out after {timeout} seconds") from exc
    except AcceptanceError:
        raise
    except OSError as exc:
        raise AcceptanceError(f"{name} could not be executed safely: {type(exc).__name__}") from exc
    stdout = sanitize_text(stdout_raw.decode("utf-8", errors="replace"))
    stderr = sanitize_text(stderr_raw.decode("utf-8", errors="replace"))
    return CommandResult(tuple(argv), returncode, stdout, stderr)

@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


def parse_os_release(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in raw.splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Z0-9_]+", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        result[key] = value
    return result


def read_os_release() -> dict[str, str]:
    # Ubuntu exposes /etc/os-release as a symlink; accept only the canonical
    # relative target and read the real vendor file with O_NOFOLLOW.
    link = Path("/etc/os-release")
    try:
        target = os.readlink(link)
    except OSError as exc:
        raise AcceptanceError("/etc/os-release must be the canonical Ubuntu symlink") from exc
    if target not in {"../usr/lib/os-release", "/usr/lib/os-release"}:
        raise AcceptanceError("unexpected /etc/os-release symlink target")
    raw, _info = safe_read_file(Path("/usr/lib/os-release"), max_bytes=65536, owner_uid=0, allow_hardlinks=True)
    data = parse_os_release(raw.decode("utf-8", errors="strict"))
    if data.get("ID") != "ubuntu" or data.get("VERSION_ID") != "24.04":
        raise AcceptanceError("guest must be Ubuntu 24.04")
    return data


def cpu_list_count(value: str) -> int:
    total = 0
    for item in value.strip().split(","):
        if not item:
            continue
        if "-" in item:
            left, right = item.split("-", 1)
            start, end = int(left), int(right)
            if start < 0 or end < start:
                raise ValueError("invalid CPU range")
            total += end - start + 1
        else:
            if int(item) < 0:
                raise ValueError("invalid CPU id")
            total += 1
    return total


def cgroup_limits(*, cpu_max: str | None = None, cpuset: str | None = None,
                  memory_max: str | None = None, proc_cpus: int | None = None,
                  proc_memory_bytes: int | None = None) -> dict[str, int | None]:
    quota_cpus = None
    if cpu_max:
        parts = cpu_max.split()
        if len(parts) == 2 and parts[0] != "max":
            quota, period = int(parts[0]), int(parts[1])
            if quota > 0 and period > 0:
                quota_cpus = max(1, quota // period) if quota % period == 0 else max(1, int(quota / period))
    cpuset_count = cpu_list_count(cpuset) if cpuset else None
    effective_cpus = min([n for n in (proc_cpus, quota_cpus, cpuset_count) if n is not None], default=0)
    memory_limit = None
    if memory_max and memory_max != "max":
        value = int(memory_max)
        if value > 0:
            memory_limit = value
    effective_memory = min([n for n in (proc_memory_bytes, memory_limit) if n is not None], default=0)
    return {"vcpus": effective_cpus, "cpu_quota_vcpus": quota_cpus,
            "cpuset_vcpus": cpuset_count, "memory_bytes": effective_memory,
            "memory_cgroup_limit_bytes": memory_limit}


def _read_optional(path: Path, *, max_bytes: int = 4096) -> str | None:
    try:
        raw, _ = safe_read_file(path, max_bytes=max_bytes, owner_uid=0, allow_hardlinks=True)
    except FileNotFoundError:
        return None
    except (OSError, AcceptanceError, UnicodeError) as exc:
        raise AcceptanceError(f"cannot safely inspect cgroup control {path}: {type(exc).__name__}") from exc
    return raw.decode("ascii", errors="strict").strip()


def cgroup_hierarchy_values(*, cgroup_root: Path, cgroup_relative: str) -> dict[str, list[str]]:
    relative = Path(cgroup_relative)
    if relative.is_absolute():
        relative = Path(*relative.parts[1:])
    if any(part in {"", ".", ".."} for part in relative.parts):
        if cgroup_relative != "/":
            raise AcceptanceError("unsafe cgroup membership path")
        relative = Path(".")
    paths = [cgroup_root]
    current = cgroup_root
    for part in relative.parts:
        if part == ".":
            continue
        current = current / part
        paths.append(current)
    result = {"cpu_max": [], "cpuset": [], "memory_max": []}
    for path in paths:
        for key, filename in (("cpu_max", "cpu.max"), ("cpuset", "cpuset.cpus.effective"), ("memory_max", "memory.max")):
            value = _read_optional(path / filename)
            if value and value not in {"max", ""}:
                result[key].append(value)
        fallback = _read_optional(path / "cpuset.cpus")
        if fallback:
            result["cpuset"].append(fallback)
    return result


def cgroup_constraints(*, cpu_max_values: list[str], cpuset_values: list[str],
                       memory_max_values: list[str], proc_cpus: int,
                       proc_memory_bytes: int) -> dict[str, int | None]:
    quota_counts: list[int] = []
    for value in cpu_max_values:
        parts = value.split()
        if len(parts) != 2:
            raise AcceptanceError("malformed cgroup cpu.max value")
        if parts[0] == "max":
            continue
        quota, period = int(parts[0]), int(parts[1])
        if quota <= 0 or period <= 0:
            raise AcceptanceError("non-positive cgroup CPU quota")
        quota_counts.append(max(1, quota // period))
    cpusets = [cpu_list_count(value) for value in cpuset_values]
    memory_limits = []
    for value in memory_max_values:
        if value == "max":
            continue
        amount = int(value)
        if amount <= 0:
            raise AcceptanceError("non-positive cgroup memory.max value")
        memory_limits.append(amount)
    effective_cpus = min([proc_cpus, *quota_counts, *cpusets]) if proc_cpus > 0 else 0
    effective_memory = min([proc_memory_bytes, *memory_limits]) if proc_memory_bytes > 0 else 0
    return {
        "vcpus": effective_cpus,
        "cpu_quota_vcpus": min(quota_counts) if quota_counts else None,
        "cpuset_vcpus": min(cpusets) if cpusets else None,
        "memory_bytes": effective_memory,
        "memory_cgroup_limit_bytes": min(memory_limits) if memory_limits else None,
    }


def collect_resource_limits(*, proc_cpu_count: int | None = None, proc_memory_bytes: int | None = None,
                            statvfs: os.statvfs_result | None = None,
                            cgroup_root: Path = Path("/sys/fs/cgroup"),
                            cgroup_membership: str | None = None,
                            affinity_count: int | None = None) -> dict[str, int]:
    cpus = proc_cpu_count if proc_cpu_count is not None else (os.cpu_count() or 0)
    if affinity_count is None:
        try:
            affinity_count = len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            affinity_count = cpus
    if proc_memory_bytes is None:
        meminfo, _ = safe_read_file(Path("/proc/meminfo"), max_bytes=65536, owner_uid=0, allow_hardlinks=True)
        proc_memory_bytes = next((int(line.split()[1]) * 1024 for line in meminfo.decode().splitlines() if line.startswith("MemTotal:")), 0)
    if cgroup_membership is None:
        raw, _ = safe_read_file(Path(f"/proc/{os.getpid()}/cgroup"), max_bytes=65536, owner_uid=0, allow_hardlinks=True)
        unified = [line.split("::", 1)[1] for line in raw.decode("ascii", errors="strict").splitlines() if line.startswith("0::")]
        if len(unified) != 1:
            raise AcceptanceError("unified cgroup v2 membership could not be established")
        cgroup_membership = unified[0]
    hierarchy = cgroup_hierarchy_values(cgroup_root=cgroup_root, cgroup_relative=cgroup_membership)
    limits = cgroup_constraints(
        cpu_max_values=hierarchy["cpu_max"], cpuset_values=hierarchy["cpuset"],
        memory_max_values=hierarchy["memory_max"], proc_cpus=min(cpus, affinity_count),
        proc_memory_bytes=proc_memory_bytes,
    )
    fs = statvfs if statvfs is not None else os.statvfs("/")
    total, available = fs.f_frsize * fs.f_blocks, fs.f_bavail * fs.f_frsize
    if limits["vcpus"] < 2:
        raise AcceptanceError(f"VM must have at least 2 effective vCPU after affinity/cgroup limits; detected {limits['vcpus']}")
    if limits["memory_bytes"] < 4 * 1024**3:
        raise AcceptanceError(f"VM must have at least 4 GiB effective RAM after cgroup limits; detected {limits['memory_bytes']} bytes")
    if total < 20 * 1024**3:
        raise AcceptanceError(f"root filesystem total must be at least 20 GiB; detected {total} bytes")
    if available < 5 * 1024**3:
        raise AcceptanceError(f"root filesystem must have at least 5 GiB available; detected {available} bytes")
    return {"vcpus": int(limits["vcpus"]), "memory_bytes": int(limits["memory_bytes"]),
            "filesystem_total_bytes": int(total), "filesystem_available_bytes": int(available)}


def current_boot_id() -> str:
    raw, _ = safe_read_file(Path("/proc/sys/kernel/random/boot_id"), max_bytes=128, allow_hardlinks=True)
    value = raw.decode("ascii", errors="strict").strip()
    if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", value):
        raise AcceptanceError("kernel boot ID has invalid format")
    return value


def machine_identity_hash() -> str:
    raw, _ = safe_read_file(Path("/etc/machine-id"), max_bytes=128, owner_uid=0, allow_hardlinks=True)
    value = raw.decode("ascii", errors="strict").strip()
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise AcceptanceError("machine-id has invalid format")
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def validate_no_secret_environment(environment: dict[str, str] | None = None) -> dict[str, Any]:
    """Reject secret-bearing, interpreter-injection and explicit production environments.

    Only variable names are ever included in errors/evidence; values are not copied.
    """
    values = dict(os.environ if environment is None else environment)
    secret_tokens = (
        "TOKEN", "PASSWORD", "PASSWD", "SECRET", "PRIVATE_KEY",
        "CREDENTIAL", "API_KEY", "CLIENT_SECRET",
    )
    sensitive = sorted(
        name for name in values
        if any(token in name.upper() for token in secret_tokens)
        and values.get(name) not in (None, "")
    )
    if sensitive:
        raise AcceptanceError(
            "secret-like environment variables are present; unset them: " + ", ".join(sensitive)
        )

    unsafe_runtime = sorted(
        name for name in ("PYTHONPATH", "PYTHONHOME", "LD_PRELOAD", "LD_LIBRARY_PATH")
        if values.get(name)
    )
    if unsafe_runtime:
        raise AcceptanceError(
            "interpreter/loader environment overrides are forbidden: " + ", ".join(unsafe_runtime)
        )

    production_keys = {
        "ENV", "ENVIRONMENT", "APP_ENV", "APPLICATION_ENV", "NODE_ENV",
        "DEPLOY_ENV", "DEPLOYMENT_ENV", "SERVER_DEPLOYMENT_ENV",
        "SD_ENV", "SD_DEPLOYMENT_ENV", "RUNTIME_ENV", "APP_STAGE",
    }
    production_markers = []
    for name in sorted(production_keys.intersection(values)):
        value = str(values.get(name, "")).strip().lower()
        if value in {"prod", "production", "live", "release"}:
            production_markers.append(name)
    for name in ("IS_PRODUCTION", "PRODUCTION", "PROD", "LIVE"):
        value = str(values.get(name, "")).strip().lower()
        if value in {"1", "true", "yes", "on"}:
            production_markers.append(name)
    if production_markers:
        raise AcceptanceError(
            "unsafe deployment environment marker detected: "
            + ", ".join(sorted(set(production_markers)))
        )
    return {
        "secret_like_variables": "none_detected",
        "interpreter_overrides": "none_detected",
        "production_markers": "none_detected",
    }


def validate_marker(path: Path = MARKER_PATH, *, ack: str | None = None) -> dict[str, Any]:
    if ack != "I_CONFIRM_DISPOSABLE_VM":
        raise AcceptanceError("explicit disposable-VM acknowledgement is required")
    raw, info = safe_read_file(path, max_bytes=256, owner_uid=0, required_mode=0o600)
    if info.st_nlink != 1:
        raise AcceptanceError("disposable VM marker must have exactly one hard link")
    if raw.decode("utf-8", errors="strict").strip() != EXPECTED_MARKER:
        raise AcceptanceError("disposable VM marker content does not match")
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(),
            "uid": info.st_uid, "gid": info.st_gid, "mode": oct(stat.S_IMODE(info.st_mode)),
            "link_count": info.st_nlink, "device": info.st_dev, "inode": info.st_ino,
            "mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns}


def load_json_strict(raw: bytes, *, max_bytes: int = 4 * 1024 * 1024) -> Any:
    if len(raw) > max_bytes:
        raise EvidenceError("JSON document exceeds the configured size limit")
    def pairs_hook(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise EvidenceError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    try:
        return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=pairs_hook)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError("invalid JSON evidence") from exc


class EvidenceStore:
    """Root-owned evidence store with no-follow directory access and no-overwrite publication.

    The digest is published first, then the JSON hard-link is published as the
    commit point. An interruption can leave an orphan digest, never an
    apparently complete JSON without its digest.
    """
    def __init__(self, path: Path, *, owner_uid: int = 0, mode: int = 0o700):
        self.path = Path(path)
        self.owner_uid, self.mode = owner_uid, mode
        if not self.path.is_absolute():
            raise EvidenceError("evidence directory must be absolute")
        try:
            info = self.path.lstat()
        except FileNotFoundError as exc:
            raise EvidenceError("evidence directory must already exist; create it in provisioning") from exc
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise EvidenceError("evidence directory must be a real directory, not a symlink")
        if info.st_uid != owner_uid or stat.S_IMODE(info.st_mode) != mode:
            raise EvidenceError("evidence directory must have the expected owner and mode")
        self._identity = (info.st_dev, info.st_ino)
        fd = open_directory_nofollow(self.path, expected_uid=owner_uid, required_mode=mode)
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != self._identity:
            os.close(fd)
            raise EvidenceError("evidence directory changed during validation")
        os.close(fd)

    @staticmethod
    def validate_filename(filename: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.json", filename):
            raise EvidenceError("evidence filename must be a safe JSON basename")

    def write(self, filename: str, payload: dict[str, Any]) -> Path:
        self.validate_filename(filename)
        if not isinstance(payload, dict):
            raise EvidenceError("evidence payload must be a JSON object")
        clean = sanitize_value(payload)
        reject_unsanitized_secrets(clean)
        encoded = json.dumps(clean, sort_keys=True, indent=2, allow_nan=False).encode("utf-8") + b"\n"
        digest = hashlib.sha256(encoded).hexdigest()
        digest_name = filename + ".sha256"
        dir_fd = open_directory_nofollow(self.path, expected_uid=self.owner_uid, required_mode=self.mode)
        current_dir = os.fstat(dir_fd)
        if (current_dir.st_dev, current_dir.st_ino) != self._identity:
            os.close(dir_fd)
            raise EvidenceError("evidence directory identity changed after preflight")
        tmp_json, tmp_digest = f".{filename}.{uuid.uuid4().hex}.tmp", f".{digest_name}.{uuid.uuid4().hex}.tmp"
        fds: list[int] = []
        try:
            for temp_name, data in ((tmp_json, encoded), (tmp_digest, f"{digest}  {filename}\n".encode("ascii"))):
                fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                             0o600, dir_fd=dir_fd)
                fds.append(fd)
                metadata = os.fstat(fd)
                if (
                    not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != self.owner_uid
                    or metadata.st_nlink != 1 or stat.S_IMODE(metadata.st_mode) != 0o600
                ):
                    raise EvidenceError("temporary evidence file has unsafe metadata")
                with os.fdopen(fd, "wb", closefd=False) as handle:
                    handle.write(data); handle.flush(); os.fsync(handle.fileno())
            os.close(fds[0]); fds[0] = -1
            os.close(fds[1]); fds[1] = -1
            os.link(tmp_digest, digest_name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
            os.fsync(dir_fd)
            os.link(tmp_json, filename, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
            os.fsync(dir_fd)
        except FileExistsError as exc:
            raise EvidenceError("evidence file already exists; repeated invocation is refused") from exc
        finally:
            for fd in fds:
                if fd >= 0:
                    os.close(fd)
            for name in (tmp_json, tmp_digest):
                try:
                    os.unlink(name, dir_fd=dir_fd)
                except FileNotFoundError:
                    pass
            os.fsync(dir_fd)
            os.close(dir_fd)
        return self.path / filename

    def read(self, filename: str) -> dict[str, Any]:
        self.validate_filename(filename)
        raw, info = safe_read_file(self.path / filename, max_bytes=4 * 1024 * 1024,
                                   owner_uid=self.owner_uid, required_mode=0o600)
        digest_raw, digest_info = safe_read_file(self.path / (filename + ".sha256"), max_bytes=256,
                                                  owner_uid=self.owner_uid, required_mode=0o600)
        tokens = digest_raw.decode("ascii", errors="strict").split()
        if len(tokens) != 2 or tokens[1] != filename:
            raise EvidenceError("evidence SHA-256 sidecar is malformed")
        if tokens[0] != hashlib.sha256(raw).hexdigest():
            raise EvidenceError("evidence SHA-256 mismatch")
        if info.st_nlink != 1 or digest_info.st_nlink != 1:
            raise EvidenceError("evidence files must be single-link regular files")
        data = load_json_strict(raw)
        if not isinstance(data, dict):
            raise EvidenceError("evidence root must be a JSON object")
        reject_unsanitized_secrets(data)
        fd = open_directory_nofollow(self.path, expected_uid=self.owner_uid, required_mode=self.mode)
        try:
            current_dir = os.fstat(fd)
            if (current_dir.st_dev, current_dir.st_ino) != self._identity:
                raise EvidenceError("evidence directory identity changed before read")
        finally:
            os.close(fd)
        return data


def get_boot_and_machine_identity() -> dict[str, str]:
    return {"boot_id": current_boot_id(), "machine_id_sha256": machine_identity_hash()}


def get_git_identity(repo: Path) -> dict[str, Any]:
    repo = Path(repo)
    if not repo.is_absolute() or not (repo / ".git").exists():
        raise AcceptanceError("Git repository checkout is missing")
    root = run_fixed("git", ["-C", str(repo), "rev-parse", "--show-toplevel"]).stdout.strip()
    head = run_fixed("git", ["-C", str(repo), "rev-parse", "HEAD"]).stdout.strip()
    tree = run_fixed("git", ["-C", str(repo), "rev-parse", "HEAD^{tree}"]).stdout.strip()
    status = run_fixed("git", ["-C", str(repo), "status", "--porcelain"]).stdout
    origin = run_fixed("git", ["-C", str(repo), "remote", "get-url", "origin"]).stdout.strip()
    parents = run_fixed("git", ["-C", str(repo), "show", "-s", "--format=%P", head]).stdout.strip().split()
    if status:
        raise AcceptanceError("Git checkout is dirty")
    return {"root": root, "commit": head, "tree": tree, "origin": origin, "parents": parents, "clean": True}


def _validate_origin(origin: str, *, exact: bool) -> None:
    parsed = urlparse(origin)
    # Compare the complete authority, not only parsed.username/password:
    # an empty user-info prefix (https://@github.com/...) otherwise parses
    # with username="" and slips through a truthiness check.
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or parsed.hostname != "github.com":
        raise AcceptanceError("Git origin must use the exact HTTPS github.com authority without user-info or a port")
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise AcceptanceError("Git origin must not contain credentials, query strings or fragments")
    expected = "/brusvv/server-deployment.git"
    expected_no_git = "/brusvv/server-deployment"
    path = parsed.path
    if exact:
        if path != expected:
            raise AcceptanceError("acceptance origin must be the exact canonical .git repository URL")
    elif path not in {expected, expected_no_git}:
        raise AcceptanceError("harness origin is not the expected canonical server-deployment repository URL")


def validate_acceptance_checkout(repo: Path) -> dict[str, Any]:
    identity = get_git_identity(repo)
    if identity["commit"] != EXPECTED_ACCEPTANCE_COMMIT or identity["tree"] != EXPECTED_ACCEPTANCE_TREE:
        raise AcceptanceError("acceptance checkout HEAD/tree mismatch")
    if identity["parents"] != list(EXPECTED_ACCEPTANCE_PARENTS):
        raise AcceptanceError("acceptance checkout merge parents mismatch")
    _validate_origin(identity["origin"], exact=True)
    return identity


def validate_harness_checkout(
    repo: Path, *, expected_commit: str, expected_tree: str,
) -> dict[str, Any]:
    """Accept only the operator/reviewer-pinned immutable harness revision."""
    if not isinstance(expected_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        raise AcceptanceError("expected harness commit must be a full lowercase Git SHA")
    if not isinstance(expected_tree, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_tree):
        raise AcceptanceError("expected harness tree must be a full lowercase Git SHA")
    identity = get_git_identity(repo)
    if identity["commit"] != expected_commit or identity["tree"] != expected_tree:
        raise AcceptanceError("harness checkout HEAD/tree mismatch")
    _validate_origin(identity["origin"], exact=True)
    return identity


def validate_executed_harness_tools(
    repo: Path,
    *,
    entrypoint_path: Path,
    expected_commit: str,
    expected_tree: str,
) -> dict[str, Any]:
    """Bind the executing entrypoint and imported support module to the pinned checkout."""
    identity = validate_harness_checkout(
        repo,
        expected_commit=expected_commit,
        expected_tree=expected_tree,
    )
    root = Path(identity["root"]).resolve(strict=True)
    raw_entrypoint = Path(entrypoint_path).absolute()
    raw_support = Path(__file__).absolute()
    if raw_entrypoint.is_symlink() or raw_support.is_symlink():
        raise AcceptanceError("executed harness tools must not be symlinks")
    entrypoint = raw_entrypoint.resolve(strict=True)
    support_file = raw_support.resolve(strict=True)
    allowed_entrypoints = {
        root / "tests" / "ownership-vm-preflight.py",
        root / "tests" / "ownership-vm-acceptance.py",
    }
    expected_support = root / "tests" / "ownership_vm_acceptance_support.py"
    if entrypoint not in allowed_entrypoints:
        raise AcceptanceError("executing entrypoint is outside the exact pinned harness checkout")
    if support_file != expected_support:
        raise AcceptanceError("imported support module is outside the exact pinned harness checkout")
    if not entrypoint.is_file() or not support_file.is_file():
        raise AcceptanceError("executed harness entrypoint/support module is not a regular file")

    loaded = sys.modules.get("ownership_vm_acceptance_support")
    loaded_file = getattr(loaded, "__file__", None) if loaded is not None else None
    if not isinstance(loaded_file, str) or Path(loaded_file).resolve(strict=True) != expected_support:
        raise AcceptanceError("loaded support module path does not match the pinned harness checkout")
    if (
        getattr(loaded, "__cached__", None) is not None
        or getattr(loaded, "__pinned_harness_commit__", None) != expected_commit
        or getattr(loaded, "__pinned_harness_tree__", None) != expected_tree
    ):
        raise AcceptanceError("loaded support module was not compiled by the pinned-source bootstrap")

    for path in (entrypoint, support_file):
        relative = path.relative_to(root).as_posix()
        tracked = run_fixed(
            "git",
            ["-C", str(root), "show", f"{expected_commit}:{relative}"],
        )
        if tracked.returncode != 0:
            raise AcceptanceError(f"executed harness tool is not present in the pinned commit: {relative}")
        try:
            actual, _metadata = safe_read_file(
                path,
                max_bytes=2 * 1024 * 1024,
                owner_uid=os.geteuid(),
                allow_hardlinks=False,
            )
        except (OSError, UnicodeError, AcceptanceError) as exc:
            raise AcceptanceError(f"cannot safely read executed harness tool: {relative}") from exc
        if actual != tracked.stdout.encode("utf-8"):
            raise AcceptanceError(f"executed harness tool bytes differ from the pinned commit: {relative}")
        if path == support_file and getattr(loaded, "__pinned_source_sha256__", None) != hashlib.sha256(actual).hexdigest():
            raise AcceptanceError("loaded support module source digest differs from the verified pinned bytes")

    return {
        **identity,
        "executed_entrypoint": entrypoint.relative_to(root).as_posix(),
        "imported_support_module": support_file.relative_to(root).as_posix(),
    }


def check_systemd_vm() -> dict[str, Any]:
    pid = run_fixed("ps", ["-p", "1", "-o", "comm="])
    if pid.returncode != 0 or pid.stdout.strip() != "systemd":
        raise AcceptanceError("PID 1 is not real systemd")
    cgroup, _ = safe_read_file(Path("/proc/1/cgroup"), max_bytes=65536, allow_hardlinks=True)
    if any(token in cgroup.decode("utf-8", errors="replace").lower()
           for token in ("docker", "podman", "kubepods", "containerd", "lxc")):
        raise AcceptanceError("PID 1 cgroup shows a container runtime")
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        raise AcceptanceError("container marker is present")
    container_virt = run_fixed("systemd-detect-virt", ["--container"])
    container_name = container_virt.stdout.strip().lower()
    if container_virt.returncode == 0:
        detected = container_name or "unknown"
        raise AcceptanceError(f"container virtualization was detected: {detected}")
    if container_virt.returncode != 1 or container_name not in {"", "none"}:
        raise AcceptanceError("container virtualization could not be independently excluded")
    virt = run_fixed("systemd-detect-virt", ["--vm"])
    if virt.returncode != 0 or not virt.stdout.strip() or virt.stdout.strip() == "none":
        raise AcceptanceError("full VM virtualization was not confirmed")
    status = run_fixed("systemctl", ["is-system-running"])
    if status.stdout.strip() not in {"running", "degraded"}:
        raise AcceptanceError("systemd manager is not operational")
    version = run_fixed("systemctl", ["--version"])
    analyze = run_fixed("systemd-analyze", ["unit-paths"])
    paths = [line.strip() for line in analyze.stdout.splitlines() if line.strip().startswith("/")]
    return {"pid1": pid.stdout.strip(), "virtualization": virt.stdout.strip(),
            "container_virtualization": "none",
            "manager_state": status.stdout.strip(),
            "systemctl_version": version.stdout.splitlines()[0] if version.stdout else "unknown",
            "unit_paths": paths}


def require_server_profile() -> dict[str, Any]:
    os_release = read_os_release()
    target = run_fixed("systemctl", ["get-default"])
    if target.returncode != 0 or target.stdout.strip() != "multi-user.target":
        raise AcceptanceError("Ubuntu Server profile requires multi-user.target as default")
    desktop_packages = []
    format_arg = "-f=" + "$" + "{db:Status-Status}"
    for package in ("ubuntu-desktop", "ubuntu-desktop-minimal", "ubuntu-desktop-provision"):
        result = run_fixed("dpkg-query", ["-W", format_arg, package])
        if result.returncode == 0 and result.stdout.strip() == "installed":
            desktop_packages.append(package)
    if desktop_packages:
        raise AcceptanceError("desktop meta-packages detected; use a clean Ubuntu Server image")
    server_package = run_fixed("dpkg-query", ["-W", format_arg, "ubuntu-server"])
    server_meta = server_package.returncode == 0 and server_package.stdout.strip() == "installed"
    minimal_package = run_fixed("dpkg-query", ["-W", format_arg, "ubuntu-server-minimal"])
    minimal_meta = minimal_package.returncode == 0 and minimal_package.stdout.strip() == "installed"
    if not (server_meta or minimal_meta):
        raise AcceptanceError("ubuntu-server or ubuntu-server-minimal metapackage is not installed")
    yaml_package = run_fixed("dpkg-query", ["-W", format_arg, "python3-yaml"])
    yaml_installed = yaml_package.returncode == 0 and yaml_package.stdout.strip() == "installed"
    if not yaml_installed:
        raise AcceptanceError("python3-yaml is required by the pinned Ownership source updater")
    return {"id": os_release.get("ID"), "version_id": os_release.get("VERSION_ID"),
            "pretty_name": os_release.get("PRETTY_NAME"), "default_target": target.stdout.strip(),
            "ubuntu_server_metapackage_installed": server_meta,
            "ubuntu_server_minimal_metapackage_installed": minimal_meta,
            "python3_yaml_installed": yaml_installed,
            "desktop_metapackages": desktop_packages,
            "server_profile_evidence": "Ubuntu Server metapackage and python3-yaml installed; multi-user.target; desktop metapackages absent"}


def list_systemd_unit_paths() -> list[Path]:
    result = run_fixed("systemd-analyze", ["unit-paths"])
    if result.returncode != 0:
        raise AcceptanceError("systemd-analyze unit-paths failed; full unit paths are unknown")
    paths = [Path(os.path.realpath(line.strip())) for line in result.stdout.splitlines()
             if line.strip().startswith("/") and Path(line.strip()).is_absolute()]
    extra = [
        Path("/etc/systemd/system"), Path("/run/systemd/system"),
        Path("/usr/lib/systemd/system"), Path("/lib/systemd/system"),
        Path("/usr/local/lib/systemd/system"), Path("/etc/systemd/system.control"),
        Path("/run/systemd/system.control"), Path("/run/systemd/transient"),
        Path("/run/systemd/generator"), Path("/run/systemd/generator.early"),
        Path("/run/systemd/generator.late"),
    ]
    seen, merged = set(), []
    for path in [*paths, *extra]:
        canonical = Path(os.path.realpath(path))
        if str(canonical) not in seen:
            seen.add(str(canonical)); merged.append(canonical)
    return merged


def find_pilot_references(unit_paths: Iterable[Path] | None = None) -> list[str]:
    """Search system unit dirs, wants/requires, aliases, drop-ins and symlink targets."""
    roots = list(unit_paths if unit_paths is not None else list_systemd_unit_paths())
    found: set[str] = set()
    inspected = 0
    for root in roots:
        if not root.is_dir():
            continue
        for current, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not Path(current, d).is_symlink()]
            for name in [*dirs, *files]:
                candidate = Path(current, name)
                inspected += 1
                if inspected > 100000:
                    raise AcceptanceError("systemd unit path scan exceeds 100000 entries")
                if name in PILOT_UNITS or name in {f"{unit}.d" for unit in PILOT_UNITS}:
                    found.add(str(candidate))
                if candidate.is_symlink():
                    try:
                        target = os.readlink(candidate)
                    except OSError:
                        found.add(str(candidate))
                    else:
                        if any(unit in target for unit in PILOT_UNITS):
                            found.add(str(candidate))
                    continue
                if candidate.is_file() and candidate.suffix in {
                    ".service", ".timer", ".target", ".socket", ".path",
                    ".mount", ".automount", ".conf",
                }:
                    raw, _ = safe_read_file(candidate, max_bytes=256 * 1024, allow_hardlinks=True)
                    text = raw.decode("utf-8", errors="replace")
                    if any(unit in text for unit in PILOT_UNITS):
                        found.add(str(candidate))
    return sorted(found)


def require_pristine_systemd(
    systemctl: Callable[[list[str]], CommandResult] | None = None,
    *,
    state_root: Path = Path("/var/lib/server-deployment"),
) -> dict[str, Any]:
    run_query = systemctl or (lambda args: run_fixed("systemctl", args))
    observations = []
    for unit in PILOT_UNITS:
        result = run_query(["show", unit, "--property=LoadState", "--value"])
        load_state = result.stdout.strip()
        if result.returncode != 0 or load_state != "not-found":
            raise AcceptanceError(
                f"could not independently establish pilot unit absence: {unit} "
                f"exit={result.returncode} LoadState={load_state or 'empty'}"
            )
        for root in list_systemd_unit_paths():
            for path in (root / unit, root / f"{unit}.d"):
                if path.exists() or path.is_symlink():
                    raise AcceptanceError(f"pilot unit path/drop-in already exists: {path}")
        observations.append({"unit": unit, "load_state": load_state or "not-found"})
    references = find_pilot_references()
    if references:
        raise AcceptanceError("pilot unit aliases/references exist: " + ", ".join(references))
    state_root = Path(state_root)
    for path in (state_root / "ownership", state_root / "routing" / "auto-update.yaml"):
        if path.exists() or path.is_symlink():
            raise AcceptanceError(f"pilot ownership/config state already exists: {path}")
    return {"units": observations, "references": [], "ownership_ledger": "absent", "scheduler_config": "absent"}


def validate_preflight_record(
    store: EvidenceStore, *, source_repo: Path, harness_repo: Path,
    expected_harness_commit: str, expected_harness_tree: str,
    expected_vm_id: str | None = None, expected_snapshot_id: str | None = None,
) -> dict[str, Any]:
    record = store.read("preflight.json")
    if record.get("schema_version") != 3 or record.get("result") != "PREFLIGHT_PASS_NOT_VM_ACCEPTANCE":
        raise EvidenceError("preflight evidence schema/result is not accepted")
    if record.get("repository") != EXPECTED_REPOSITORY:
        raise EvidenceError("preflight repository identity is missing or unexpected")
    run_id = record.get("run_id")
    try:
        parsed_run_id = uuid.UUID(run_id)
        if str(parsed_run_id) != run_id:
            raise ValueError("non-canonical UUID")
    except (ValueError, TypeError, AttributeError) as exc:
        raise EvidenceError("preflight run_id must be a canonical UUID") from exc
    for field in ("vm_id", "snapshot_id"):
        value = record.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}", value):
            raise EvidenceError(f"preflight {field} is missing or malformed")
    expected_attestations = {
        "ubuntu_server_24_04_image", "network_isolated_from_production",
        "no_production_credentials_disks_or_endpoints",
        "powered_off_snapshot_or_recreate_available",
        "operator_has_verified_hypervisor_vm_id",
    }
    attestations = record.get("operator_attestations")
    if (
        not isinstance(attestations, dict)
        or set(attestations) != expected_attestations
        or any(value is not True for value in attestations.values())
    ):
        raise EvidenceError("preflight operator attestations are missing, malformed or not all true")
    expected_scenarios = {f"VM-{index:02d}": "NOT_RUN" for index in range(1, 9)}
    if record.get("scenario_status") != expected_scenarios:
        raise EvidenceError("preflight scenario manifest must initialize every VM case as NOT_RUN")
    if record.get("acceptance_parents") != list(EXPECTED_ACCEPTANCE_PARENTS):
        raise EvidenceError("preflight acceptance parent manifest mismatch")
    pristine = record.get("pristine")
    expected_units = [{"unit": unit, "load_state": "not-found"} for unit in PILOT_UNITS]
    if (
        not isinstance(pristine, dict)
        or pristine.get("units") != expected_units
        or pristine.get("references") != []
        or pristine.get("ownership_ledger") != "absent"
        or pristine.get("scheduler_config") != "absent"
    ):
        raise EvidenceError("preflight pristine-systemd manifest is incomplete or inconsistent")
    environment = record.get("environment")
    if not isinstance(environment, dict):
        raise EvidenceError("preflight environment manifest is missing")
    os_release = environment.get("os_release")
    if not isinstance(os_release, dict) or os_release.get("id") != "ubuntu" or os_release.get("version_id") != "24.04":
        raise EvidenceError("preflight OS manifest is not Ubuntu Server 24.04")
    resources = environment.get("resources")
    if (
        not isinstance(resources, dict)
        or type(resources.get("vcpus")) is not int or resources["vcpus"] < 2
        or type(resources.get("memory_bytes")) is not int or resources["memory_bytes"] < 4 * 1024**3
        or type(resources.get("filesystem_total_bytes")) is not int or resources["filesystem_total_bytes"] < 20 * 1024**3
        or type(resources.get("filesystem_available_bytes")) is not int or resources["filesystem_available_bytes"] < 5 * 1024**3
    ):
        raise EvidenceError("preflight resource manifest is below the required VM floor")
    boot_identity = environment.get("boot_and_machine")
    if (
        not isinstance(boot_identity, dict)
        or record.get("boot_id") != boot_identity.get("boot_id")
        or record.get("machine_id_sha256") != boot_identity.get("machine_id_sha256")
    ):
        raise EvidenceError("preflight boot/machine identity manifest is inconsistent")
    identity = validate_acceptance_checkout(source_repo)
    if record.get("acceptance_commit") != identity["commit"] or record.get("acceptance_tree") != identity["tree"]:
        raise EvidenceError("preflight evidence acceptance commit/tree mismatch")
    harness_identity = validate_harness_checkout(
        harness_repo,
        expected_commit=expected_harness_commit,
        expected_tree=expected_harness_tree,
    )
    if (
        record.get("harness_commit") != harness_identity["commit"]
        or record.get("harness_tree") != harness_identity["tree"]
        or record.get("harness_commit") != expected_harness_commit
        or record.get("harness_tree") != expected_harness_tree
    ):
        raise EvidenceError("preflight evidence harness commit/tree mismatch")
    if record.get("machine_id_sha256") != machine_identity_hash():
        raise EvidenceError("VM machine identity differs from preflight evidence")
    current_vm = check_systemd_vm()
    previous_vm = record.get("environment", {}).get("systemd", {})
    if (
        current_vm.get("pid1") != previous_vm.get("pid1")
        or current_vm.get("virtualization") != previous_vm.get("virtualization")
        or current_vm.get("container_virtualization") != "none"
        or previous_vm.get("container_virtualization") != "none"
    ):
        raise EvidenceError("VM/systemd/container identity changed since preflight")
    if expected_vm_id is not None and expected_vm_id != record.get("vm_id"):
        raise EvidenceError("VM ID differs from recorded preflight")
    if expected_snapshot_id is not None and expected_snapshot_id != record.get("snapshot_id"):
        raise EvidenceError("snapshot ID differs from recorded preflight")
    current_marker = validate_marker(ack="I_CONFIRM_DISPOSABLE_VM")
    recorded_marker = record.get("marker")
    if not isinstance(recorded_marker, dict) or any(
        recorded_marker.get(field) != current_marker.get(field)
        for field in ("path", "sha256", "uid", "gid", "mode", "link_count",
                      "device", "inode", "mtime_ns", "ctime_ns")
    ):
        raise EvidenceError("disposable-VM opt-in marker identity differs from preflight")
    return record


def verify_assertions(assertions: list[dict[str, Any]], required_ids: set[str]) -> bool:
    if not required_ids:
        raise EvidenceError("verifier requires a non-empty assertion set")
    if not isinstance(assertions, list):
        raise EvidenceError("assertions must be a list")
    observed_ids = []
    for item in assertions:
        if not isinstance(item, dict) or not {"id", "passed", "expected", "actual"} <= set(item):
            raise EvidenceError("malformed assertion entry")
        if not isinstance(item["id"], str) or not item["id"]:
            raise EvidenceError("assertion ID must be a non-empty string")
        observed_ids.append(item["id"])
        if type(item["passed"]) is not bool:
            raise EvidenceError("assertion pass state must be a boolean")
        if item["passed"] is not (item["actual"] is True):
            raise EvidenceError("assertion pass state does not match its independently recorded boolean observation")
        if item["expected"] is not True:
            raise EvidenceError("verifier assertion expected value must be boolean true")
    if len(observed_ids) != len(set(observed_ids)) or set(observed_ids) != required_ids:
        raise EvidenceError("missing, duplicate or unexpected verifier assertion IDs")
    return all(item["passed"] is True for item in assertions)


def validate_scenario_evidence(
    data: dict[str, Any], *, run_id: str, scenario_id: str,
    expected_commit: str = EXPECTED_ACCEPTANCE_COMMIT,
    expected_tree: str = EXPECTED_ACCEPTANCE_TREE,
    expected_harness_commit: str | None = None,
    expected_vm_id: str | None = None,
    expected_snapshot_id: str | None = None,
    evidence_filename: str | None = None,
    expected_phase: str | None = None,
    expected_subcase: str | None = None,
    require_no_subcase: bool = False,
    required_assertions: set[str] | None = None,
) -> bool:
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("scenario_id") != scenario_id:
        raise EvidenceError("scenario evidence schema or scenario ID mismatch")
    if data.get("run_id") != run_id:
        raise EvidenceError("stale evidence from another run")
    if data.get("acceptance_commit") != expected_commit or data.get("acceptance_tree") != expected_tree:
        raise EvidenceError("evidence source baseline mismatch")
    if expected_harness_commit is not None and data.get("harness_commit") != expected_harness_commit:
        raise EvidenceError("evidence harness commit mismatch")
    if expected_vm_id is not None and data.get("vm_id") != expected_vm_id:
        raise EvidenceError("evidence VM identity mismatch")
    if expected_snapshot_id is not None and data.get("snapshot_id") != expected_snapshot_id:
        raise EvidenceError("evidence snapshot identity mismatch")
    if data.get("result") not in {"PASS", "FAIL", "BLOCKED", "NOT_RUN"}:
        raise EvidenceError("invalid evidence result")
    if expected_phase is not None and data.get("phase") != expected_phase:
        raise EvidenceError("scenario evidence phase mismatch")
    if expected_subcase is not None and data.get("subcase") != expected_subcase:
        raise EvidenceError("scenario evidence subcase mismatch")
    if require_no_subcase and data.get("subcase") is not None:
        raise EvidenceError("single-transition scenario must not name a subcase")
    required_fields = {
        "started_at_utc", "completed_at_utc", "harness_commit", "vm_id", "snapshot_id",
        "environment", "prerequisites", "operations", "observations_before",
        "observations_after", "assertions", "exit_codes", "evidence_files",
        "recovery_pending",
    }
    missing = required_fields - set(data)
    if missing:
        raise EvidenceError("scenario evidence is incomplete: " + ", ".join(sorted(missing)))
    for field in ("started_at_utc", "completed_at_utc", "harness_commit", "vm_id", "snapshot_id"):
        if not isinstance(data[field], str) or not data[field]:
            raise EvidenceError(f"scenario evidence field is empty or invalid: {field}")
    try:
        started = datetime.fromisoformat(data["started_at_utc"].replace("Z", "+00:00"))
        completed = datetime.fromisoformat(data["completed_at_utc"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise EvidenceError("scenario evidence timestamp is not ISO-8601") from exc
    if started.utcoffset() != timezone.utc.utcoffset(started) or completed.utcoffset() != timezone.utc.utcoffset(completed):
        raise EvidenceError("scenario evidence timestamps must be UTC")
    if completed < started:
        raise EvidenceError("scenario completion timestamp precedes its start")
    for field in ("environment", "observations_before", "observations_after"):
        if not isinstance(data[field], dict) or not data[field]:
            raise EvidenceError(f"scenario evidence observation object is empty or invalid: {field}")
    for field in ("prerequisites", "operations", "assertions", "exit_codes", "evidence_files"):
        if not isinstance(data[field], list):
            raise EvidenceError(f"scenario evidence field must be an array: {field}")
    if data["result"] == "PASS":
        if data["recovery_pending"] is not False:
            raise EvidenceError("PASS scenario has unresolved or unspecified recovery state")
        if not data["operations"] or not data["exit_codes"]:
            raise EvidenceError("PASS scenario has no recorded operations/exit codes")
    elif type(data["recovery_pending"]) is not bool:
        raise EvidenceError("non-PASS scenario recovery_pending must be explicit boolean")
    if evidence_filename is not None:
        expected_files = {evidence_filename, evidence_filename + ".sha256"}
        if not expected_files.issubset(set(data["evidence_files"])):
            raise EvidenceError("scenario evidence file list does not include its JSON and SHA-256 sidecar")
    if data.get("result") == "PASS":
        if not verify_assertions(data.get("assertions", []), required_assertions or set()):
            raise EvidenceError("PASS result lacks a complete passing verifier assertion set")
    return True


def boot_changed(previous: str, current: str) -> bool:
    return bool(previous and current and previous != current)


__all__ = [
    "AcceptanceError", "EvidenceError", "EvidenceStore", "PILOT_UNITS",
    "EXPECTED_ACCEPTANCE_COMMIT", "EXPECTED_ACCEPTANCE_TREE", "EXPECTED_ACCEPTANCE_PARENTS",
    "EXPECTED_REPOSITORY", "MARKER_PATH", "EXPECTED_MARKER", "utc_now",
    "sanitize_text", "sanitize_value", "reject_unsanitized_secrets",
    "safe_read_file", "open_directory_nofollow", "run_fixed", "secure_executable",
    "_install_parent_death_signal",
    "parse_os_release", "read_os_release", "cpu_list_count", "cgroup_limits",
    "collect_resource_limits", "cgroup_hierarchy_values", "cgroup_constraints",
    "current_boot_id", "machine_identity_hash",
    "validate_marker", "validate_no_secret_environment",
    "load_json_strict", "get_boot_and_machine_identity",
    "get_git_identity", "validate_acceptance_checkout", "validate_harness_checkout",
    "check_systemd_vm", "require_server_profile", "list_systemd_unit_paths",
    "find_pilot_references", "require_pristine_systemd", "validate_preflight_record",
    "verify_assertions", "validate_scenario_evidence", "boot_changed",
]
