#!/usr/bin/env python3
"""Opt-in refresh for Extended+ Routing & Protection sources.

The updater promotes validated local source snapshots and then synchronizes
an already-active Client Whitelist with Remnawave Subscription Templates.
It never implicitly enables Whitelist, applies Server Guard or changes nftables.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
from datetime import datetime, timezone
import fcntl
import json
import os
import re
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import durable_fs  # noqa: E402

from routing.server_guard import (  # noqa: E402
    DEFAULT_IPV6_ZONE_FILE, DEFAULT_ZONE_FILE, load_ru_ipv6_zone, load_ru_zone,
)
from routing.source_provider import (  # noqa: E402
    DEFAULT_PROVIDER_FILE, checkout_path, load_provider_config,
    resolve_remote_commit, validate_provider_document, write_provider_config,
)
from routing.domain_sources import DEFAULT_OVERRIDE_FILE  # noqa: E402
from routing.client_whitelist_candidate import (  # noqa: E402
    CandidateError,
    observe_file,
    ordered_lock_lease,
)
from routing.whitelist.dlc import (  # noqa: E402
    expand_client_whitelist, load_generated_expansion, load_source_manifest,
    verify_dlc_checkout, write_expansion,
)
from ownership.systemd_lifecycle import (  # noqa: E402
    SystemdUnitLifecycle, initialize_empty_ownership_store,
    open_or_initialize_ownership_store,
)

STATE = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
ZONE = Path(os.environ.get("SD_RU_ZONE_FILE", str(DEFAULT_ZONE_FILE)))
IPV6_ZONE = Path(os.environ.get("SD_RU_IPV6_ZONE_FILE", str(DEFAULT_IPV6_ZONE_FILE)))
GENERATED = STATE / "routing" / "generated" / "client-whitelist.txt"
CONFIG = STATE / "routing" / "auto-update.yaml"
PENDING = STATE / "routing" / "pending" / "source-update"
RESULT = STATE / "routing" / "auto-update-result.json"
REPORT = STATE / "routing" / "auto-update-report.md"
LOCK = STATE / "routing" / "auto-update.lock"
BACKUPS = STATE / "routing" / "backups" / "source-auto-update"
SYSTEMD = Path("/etc/systemd/system")
SERVICE = "server-deployment-routing-sources.service"
TIMER = "server-deployment-routing-sources.timer"
IPDENY = "https://www.ipdeny.com/ipblocks/data/countries/ru.zone"
IPVERSE_IPV6 = "https://raw.githubusercontent.com/ipverse/geo-ip-blocks/master/country/ru/ru-ipv6.txt"
BUNDLE_MANIFEST_NAME = "candidate-manifest.json"
BUNDLE_PAYLOAD_FILES = (
    "provider.yaml",
    "ru.zone",
    "ru6.zone",
    "client-whitelist.txt",
    "client-whitelist.txt.manifest.json",
)
BUNDLE_MAX_FILE_BYTES = 64 * 1024 * 1024


def _source_input_lock_paths() -> tuple[Path, ...]:
    """Prepare private source-input directories and return shared writer locks.

    A fresh Extended+ installation may have neither provider config nor
    operator overrides. The absence of those files is a supported default
    (reviewed v2fly manifest), so the lock directory itself must be prepared
    before trying to lock the two absent resources.
    """
    provider = Path(DEFAULT_PROVIDER_FILE).expanduser().absolute()
    overrides = Path(DEFAULT_OVERRIDE_FILE).expanduser().absolute()
    parents = tuple(sorted({provider.parent, overrides.parent}, key=lambda item: str(item)))
    for parent in parents:
        for component in (parent, *parent.parents):
            try:
                info = component.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise UpdateError(f"cannot inspect source-input directory component {component}: {exc}") from exc
            if stat.S_ISLNK(info.st_mode):
                raise UpdateError(f"symlink in source-input directory path: {component}")
            if not stat.S_ISDIR(info.st_mode):
                raise UpdateError(f"source-input path component is not a directory: {component}")
        try:
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            info = parent.stat(follow_symlinks=False)
        except OSError as exc:
            raise UpdateError(f"cannot prepare private source-input directory {parent}: {exc}") from exc
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise UpdateError(f"source-input directory must be owned by the current operator: {parent}")
        if stat.S_IMODE(info.st_mode) != 0o700:
            directory_fd, identity = _open_update_directory(parent, private=True)
            try:
                _assert_update_directory_identity(parent, directory_fd, identity, private=True)
            finally:
                os.close(directory_fd)
    paths = (
        provider.parent / ("." + provider.name + ".lock"),
        overrides.parent / ".client-whitelist-overrides.lock",
    )
    return tuple(sorted(set(paths), key=lambda item: str(item)))


def _validate_source_input_fingerprints(value: Any) -> dict[str, dict[str, Any]]:
    """Validate the immutable before-image of the two active source inputs."""
    names = {"provider_config": DEFAULT_PROVIDER_FILE, "operator_overrides": DEFAULT_OVERRIDE_FILE}
    if not isinstance(value, dict) or set(value) != set(names):
        raise UpdateError("candidate active-source input baseline has an invalid schema")
    validated: dict[str, dict[str, Any]] = {}
    for key, path in names.items():
        record = value.get(key)
        expected_path = str(Path(path).expanduser().absolute())
        if (
            not isinstance(record, dict)
            or set(record) != {"path", "state", "sha256"}
            or record.get("path") != expected_path
            or record.get("state") not in {"present", "absent"}
            or (
                record.get("state") == "present"
                and (
                    not isinstance(record.get("sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
                )
            )
            or (record.get("state") == "absent" and record.get("sha256") is not None)
        ):
            raise UpdateError(f"candidate active-source input baseline is invalid: {key}")
        validated[key] = dict(record)
    return validated


def _capture_active_source_inputs(
    *,
    locks_held: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, bytes | None]]:
    """Capture immutable provider/override bytes and fingerprints under writer locks."""
    def observe() -> tuple[dict[str, dict[str, Any]], dict[str, bytes | None]]:
        fingerprints: dict[str, dict[str, Any]] = {}
        raw_inputs: dict[str, bytes | None] = {}
        for key, path in (
            ("provider_config", DEFAULT_PROVIDER_FILE),
            ("operator_overrides", DEFAULT_OVERRIDE_FILE),
        ):
            absolute = Path(path).expanduser().absolute()
            fingerprint, raw = observe_file(
                "source-update-active-input." + key,
                absolute,
                max_bytes=1024 * 1024,
            )
            if fingerprint.state not in {"present", "absent"}:
                raise UpdateError(f"active source input is unsafe or unreadable: {key}")
            if fingerprint.state == "present" and (raw is None or not fingerprint.sha256):
                raise UpdateError(f"active source input has no stable fingerprint: {key}")
            fingerprints[key] = {
                "path": str(absolute),
                "state": fingerprint.state,
                "sha256": fingerprint.sha256 if fingerprint.state == "present" else None,
            }
            raw_inputs[key] = raw if fingerprint.state == "present" else None
        return fingerprints, raw_inputs

    if locks_held:
        return observe()
    with ordered_lock_lease(_source_input_lock_paths()):
        return observe()


def _active_source_input_fingerprints(*, locks_held: bool = False) -> dict[str, dict[str, Any]]:
    fingerprints, _ = _capture_active_source_inputs(locks_held=locks_held)
    return fingerprints


def _load_active_source_snapshot(
    raw_inputs: dict[str, bytes | None],
) -> tuple[dict[str, Any] | None, dict]:
    """Parse active provider and manifest exclusively from the captured raw bytes."""
    if not isinstance(raw_inputs, dict) or set(raw_inputs) != {
        "provider_config", "operator_overrides"
    }:
        raise UpdateError("active source input snapshot has an invalid shape")
    provider_raw = raw_inputs["provider_config"]
    overrides_raw = raw_inputs["operator_overrides"]
    if provider_raw is not None and not isinstance(provider_raw, bytes):
        raise UpdateError("captured provider config snapshot is invalid")
    if overrides_raw is not None and not isinstance(overrides_raw, bytes):
        raise UpdateError("captured Client Whitelist override snapshot is invalid")

    provider, _ = load_provider_config(
        DEFAULT_PROVIDER_FILE,
        raw_content=provider_raw,
    )
    manifest = load_source_manifest(
        provider_config_path=DEFAULT_PROVIDER_FILE,
        overrides_path=DEFAULT_OVERRIDE_FILE,
        provider_config_raw=provider_raw,
        overrides_raw=overrides_raw,
    )
    return provider, manifest


def _load_candidate_source_manifest(
    provider_file: Path,
    raw_inputs: dict[str, bytes | None],
) -> dict:
    """Parse a candidate manifest using its sealed provider and captured active overrides."""
    if not isinstance(raw_inputs, dict) or set(raw_inputs) != {
        "provider_config", "operator_overrides"
    }:
        raise UpdateError("active source input snapshot has an invalid shape")
    overrides_raw = raw_inputs["operator_overrides"]
    if overrides_raw is not None and not isinstance(overrides_raw, bytes):
        raise UpdateError("captured Client Whitelist override snapshot is invalid")
    provider_file = Path(provider_file)
    try:
        provider_raw = provider_file.read_bytes()
    except OSError as exc:
        raise UpdateError(f"candidate provider config cannot be read: {exc}") from exc
    return load_source_manifest(
        provider_config_path=provider_file,
        overrides_path=DEFAULT_OVERRIDE_FILE,
        provider_config_raw=provider_raw,
        overrides_raw=overrides_raw,
    )


def _assert_active_source_inputs_match(
    expected: Any,
    *,
    locks_held: bool = False,
) -> None:
    """Fail closed when either active source input differs from candidate creation."""
    validated = _validate_source_input_fingerprints(expected)
    actual = _active_source_input_fingerprints(locks_held=locks_held)
    if actual != validated:
        raise UpdateError(
            "active provider config or Client Whitelist source overrides changed after this candidate was prepared; "
            "discard the pending candidate and prepare a fresh one"
        )


def _managed_resource_lock_paths(*checkouts: Path) -> tuple[Path, ...]:
    """Use the exact per-resource lock names shared with Client Whitelist apply."""
    lifecycle_state = STATE / "routing" / "client-whitelist-lifecycle.json"
    provider_locks = _source_input_lock_paths()
    paths = [
        *provider_locks,
        STATE / "routing" / "locks" / ".ru-zone.lock",
        STATE / "routing" / "locks" / ".ru6-zone.lock",
        GENERATED.parent / ("." + GENERATED.name + ".lock"),
        lifecycle_state.parent / ".client-whitelist-lifecycle.lock",
    ]
    for checkout in checkouts:
        paths.append(checkout.parent / ("." + checkout.name + ".lock"))
    unique = tuple(sorted(set(path.expanduser().absolute() for path in paths), key=lambda item: str(item)))
    for lock_path in unique:
        parent = lock_path.parent
        for component in (parent, *parent.parents):
            if component.is_symlink():
                raise UpdateError(f"symlink in managed-resource lock directory: {component}")
        try:
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            info = parent.stat(follow_symlinks=False)
        except OSError as exc:
            raise UpdateError(f"cannot prepare managed-resource lock directory {parent}: {exc}") from exc
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
            raise UpdateError(f"managed-resource lock directory is not owned by the current operator: {parent}")
        if stat.S_IMODE(info.st_mode) != 0o700:
            directory_fd, identity = _open_update_directory(parent, private=True)
            try:
                _assert_update_directory_identity(parent, directory_fd, identity, private=True)
            finally:
                os.close(directory_fd)
    return unique


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english
MINIMUM_IPV6_ZONE_RECORDS = 1000
MAX_ZONE_BYTES = 32 * 1024 * 1024


class UpdateError(RuntimeError):
    pass


class UpdateRecoveryRequired(UpdateError):
    """A source or Panel promotion result is not known to be safe."""


class UpdatePartialRequired(UpdateError):
    """Local source promotion is complete, but Panel synchronization is pending."""


def _open_update_directory(path: Path, *, private: bool = False) -> tuple[int, tuple[int, int]]:
    directory = Path(path).expanduser().absolute()
    for component in (directory, *directory.parents):
        try:
            info = component.lstat()
        except OSError as exc:
            raise UpdateError(f"cannot inspect update directory component {component}: {exc}") from exc
        if stat.S_ISLNK(info.st_mode):
            raise UpdateError(f"refusing symlink update directory component: {component}")
    try:
        fd = os.open(
            directory,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
    except OSError as exc:
        raise UpdateError(f"cannot pin update directory {directory}: {exc}") from exc
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
        os.close(fd)
        raise UpdateError(f"update directory must be a real directory owned by the service UID: {directory}")
    if private:
        if stat.S_IMODE(info.st_mode) != 0o700:
            # Tighten only after verifying ownership; never chmod an unowned path.
            os.fchmod(fd, 0o700)
            os.fsync(fd)
            info = os.fstat(fd)
    elif stat.S_IMODE(info.st_mode) & 0o022:
        os.close(fd)
        raise UpdateError(f"update directory must not be group/world writable: {directory}")
    return fd, (info.st_dev, info.st_ino)


def _assert_update_directory_identity(
    path: Path, directory_fd: int, identity: tuple[int, int], *, private: bool = False
) -> None:
    try:
        opened = os.fstat(directory_fd)
        current = Path(path).stat(follow_symlinks=False)
    except OSError as exc:
        raise UpdateError(f"cannot revalidate update directory {path}: {exc}") from exc
    if (
        not stat.S_ISDIR(current.st_mode)
        or current.st_uid != os.geteuid()
        or (opened.st_dev, opened.st_ino) != identity
        or (current.st_dev, current.st_ino) != identity
    ):
        raise UpdateError(f"update directory changed during filesystem operation: {path}")
    if private:
        if stat.S_IMODE(current.st_mode) != 0o700:
            raise UpdateError(f"private update directory mode changed during operation: {path}")
    elif stat.S_IMODE(current.st_mode) & 0o022:
        raise UpdateError(f"update directory became group/world writable: {path}")


def _update_file_identity(directory_fd: int, name: str) -> tuple[int, ...] | None:
    try:
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
    ):
        raise UpdateError(f"managed update target is not a service-owned single-link regular file: {name}")
    return (
        info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_nlink,
        info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def _renameat2_between(
    source_parent_fd: int, source_name: str,
    destination_parent_fd: int, destination_name: str,
    flags: int,
) -> None:
    if (
        not source_name or source_name in {".", ".."} or "/" in source_name
        or not destination_name or destination_name in {".", ".."} or "/" in destination_name
    ):
        raise UpdateError("directory rename requires plain entry names")
    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, "renameat2", None)
    if function is None:
        raise UpdateError("filesystem does not expose renameat2; refusing unsafe directory publication")
    function.argtypes = [
        ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint
    ]
    function.restype = ctypes.c_int
    result = function(
        source_parent_fd, os.fsencode(source_name),
        destination_parent_fd, os.fsencode(destination_name), flags,
    )
    if result != 0:
        error_number = ctypes.get_errno()
        if flags == 1 and error_number == errno.EEXIST:
            raise FileExistsError(error_number, os.strerror(error_number), destination_name)
        raise OSError(error_number, os.strerror(error_number), source_name, destination_name)


def _rename_directory_noreplace(source: Path, destination: Path) -> None:
    """Move a managed checkout directory without following substituted parents."""
    source = Path(source).expanduser().absolute()
    destination = Path(destination).expanduser().absolute()
    source_fd, source_parent_identity = _open_update_directory(source.parent, private=False)
    destination_fd, destination_parent_identity = _open_update_directory(
        destination.parent, private=False
    )
    try:
        _assert_update_directory_identity(
            source.parent, source_fd, source_parent_identity, private=False
        )
        _assert_update_directory_identity(
            destination.parent, destination_fd, destination_parent_identity, private=False
        )
        source_info = os.stat(source.name, dir_fd=source_fd, follow_symlinks=False)
        if (
            not stat.S_ISDIR(source_info.st_mode)
            or source_info.st_uid != os.geteuid()
            or stat.S_IMODE(source_info.st_mode) & 0o022
        ):
            raise UpdateError(f"managed checkout source is not a safe owned directory: {source}")
        try:
            os.stat(destination.name, dir_fd=destination_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
        if source_info.st_dev != os.fstat(destination_fd).st_dev:
            raise UpdateError("managed checkout rename would cross filesystem boundaries")
        _renameat2_between(source_fd, source.name, destination_fd, destination.name, 1)
        os.fsync(source_fd)
        if destination_fd != source_fd:
            os.fsync(destination_fd)
        _assert_update_directory_identity(
            source.parent, source_fd, source_parent_identity, private=False
        )
        _assert_update_directory_identity(
            destination.parent, destination_fd, destination_parent_identity, private=False
        )
        moved = os.stat(destination.name, dir_fd=destination_fd, follow_symlinks=False)
        if (moved.st_dev, moved.st_ino) != (source_info.st_dev, source_info.st_ino):
            raise UpdateError(f"managed checkout identity changed during rename: {destination}")
        try:
            os.stat(source.name, dir_fd=source_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise UpdateError(f"managed checkout source remained after rename: {source}")
    finally:
        os.close(destination_fd)
        os.close(source_fd)


def atomic(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Atomically publish a managed file through one pinned parent inode."""
    target = Path(path).expanduser().absolute()
    if not isinstance(data, bytes):
        raise UpdateError("atomic update publication requires bytes")
    if type(mode) is not int or mode < 0 or mode > 0o777:
        raise UpdateError("atomic update publication mode is invalid")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700 if mode == 0o600 else 0o755)
    parent_fd, parent_identity = _open_update_directory(parent, private=(mode == 0o600))
    temporary_name = f".{target.name}.{uuid.uuid4().hex}.tmp"
    descriptor: int | None = None
    temporary_created = False
    try:
        _assert_update_directory_identity(
            parent, parent_fd, parent_identity, private=(mode == 0o600)
        )
        before = _update_file_identity(parent_fd, target.name)
        descriptor = os.open(
            temporary_name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            mode,
            dir_fd=parent_fd,
        )
        temporary_created = True
        os.fchmod(descriptor, mode)
        offset = 0
        while offset < len(data):
            written = os.write(descriptor, data[offset:])
            if written <= 0:
                raise OSError("short write while publishing managed update file")
            offset += written
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None

        _assert_update_directory_identity(
            parent, parent_fd, parent_identity, private=(mode == 0o600)
        )
        if _update_file_identity(parent_fd, target.name) != before:
            raise UpdateError(f"managed update target changed during atomic publication: {target}")
        os.replace(
            temporary_name,
            target.name,
            src_dir_fd=parent_fd,
            dst_dir_fd=parent_fd,
        )
        temporary_created = False
        os.fsync(parent_fd)
        after = _update_file_identity(parent_fd, target.name)
        if after is None or stat.S_IMODE(after[3]) != mode:
            raise UpdateError(f"managed update target failed mode/identity verification: {target}")
        read_fd = os.open(
            target.name,
            os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=parent_fd,
        )
        try:
            observed = bytearray()
            while True:
                chunk = os.read(read_fd, 1024 * 1024)
                if not chunk:
                    break
                observed.extend(chunk)
        finally:
            os.close(read_fd)
        if bytes(observed) != data:
            raise UpdateError(f"managed update target read-back mismatch: {target}")
        _assert_update_directory_identity(
            parent, parent_fd, parent_identity, private=(mode == 0o600)
        )
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary_created:
            try:
                os.unlink(temporary_name, dir_fd=parent_fd)
                os.fsync(parent_fd)
            except OSError:
                pass
        os.close(parent_fd)


def read_config() -> dict:
    if CONFIG.is_symlink():
        raise UpdateError("auto-update config must not be a symlink")
    if not CONFIG.exists():
        return {"schema_version": 1, "enabled": False, "schedule": "weekly", "updated_at": None}
    if not CONFIG.is_file() or stat.S_IMODE(CONFIG.stat().st_mode) != 0o600:
        raise UpdateError("auto-update config must be a regular 0600 file")
    try:
        value = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise UpdateError(f"cannot read auto-update config: {exc}") from exc
    if not isinstance(value, dict) or set(value) != {"schema_version", "enabled", "schedule", "updated_at"}:
        raise UpdateError("invalid auto-update config schema")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise UpdateError("unsupported auto-update config version")
    if type(value["enabled"]) is not bool or value["schedule"] not in {"daily", "weekly"}:
        raise UpdateError("invalid auto-update config values")
    return value


def systemctl(*args: str, check: bool = True):
    exe = shutil.which("systemctl")
    if not exe:
        raise UpdateError("systemctl is not available")
    result = subprocess.run([exe, *args], capture_output=True, text=True, timeout=60, check=False)
    if check and result.returncode:
        raise UpdateError((result.stderr or result.stdout or "systemctl failed").strip())
    return result


def _systemd_unit_specs(schedule: str) -> list[dict[str, str]]:
    py = shutil.which("python3") or "/usr/bin/python3"
    service_exec = f"{py} {Path(__file__).resolve()} scheduled-run"
    service = f"""[Unit]
Description=Refresh Server Deployment routing source snapshots
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=root
Group=root
WorkingDirectory={ROOT}
Environment=STATE_DIR={STATE}
Environment=SD_RU_ZONE_FILE={ZONE}
Environment=SD_RU_IPV6_ZONE_FILE={IPV6_ZONE}
ExecStart={service_exec}
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectKernelTunables=yes
ProtectControlGroups=yes
ReadOnlyPaths={ROOT}
ReadWritePaths={STATE} {ZONE.parent} {IPV6_ZONE.parent}
"""
    calendar = "Mon *-*-* 04:23:00 UTC" if schedule == "weekly" else "*-*-* 04:23:00 UTC"
    timer = f"""[Unit]
Description=Scheduled routing source refresh

[Timer]
OnCalendar={calendar}
RandomizedDelaySec=30m
Persistent=true
Unit={SERVICE}

[Install]
WantedBy=timers.target
"""
    return [
        {
            "name": SERVICE,
            "content": service,
            "directive_name": "ExecStart",
            "directive_value": service_exec,
        },
        {
            "name": TIMER,
            "content": timer,
            "directive_name": "OnCalendar",
            "directive_value": calendar,
        },
    ]


def _systemd_lifecycle(specs: list[dict[str, str]]) -> SystemdUnitLifecycle:
    store = open_or_initialize_ownership_store(
        STATE, SYSTEMD, tuple(spec["name"] for spec in specs)
    )
    return SystemdUnitLifecycle(store, systemd_dir=SYSTEMD, systemctl=systemctl)


def _require_typed_tty_confirmation(expected: str, prompt: str) -> bool:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    try:
        tty = open("/dev/tty", "r+", encoding="utf-8")
    except OSError as exc:
        raise UpdateError("this ownership operation requires an interactive controlling TTY") from exc
    try:
        tty.write(prompt)
        tty.write(chr(10))
        tty.flush()
        answer = tty.readline()
    finally:
        tty.close()
    return answer.rstrip(chr(13) + chr(10)) == expected

def initialize_ownership_ledger() -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    with state_lock():
        return _initialize_ownership_ledger_under_admission()


def _initialize_ownership_ledger_under_admission() -> dict:
    if not _require_typed_tty_confirmation(
        "INITIALIZE SERVER DEPLOYMENT OWNERSHIP LEDGER",
        "This creates an empty ownership ledger only; it does not adopt or modify any resource. Type exactly: INITIALIZE SERVER DEPLOYMENT OWNERSHIP LEDGER",
    ):
        return {"mode": "CANCELLED", "ownership_changed": False}
    initialize_empty_ownership_store(STATE)
    return {"mode": "OWNERSHIP_LEDGER_INITIALIZED", "ownership_changed": True}

def _recover_existing_units_under_admission(enabled: bool) -> dict:
    settings = read_config()
    specs = _systemd_unit_specs(settings["schedule"])
    target = "ENABLE" if enabled else "DISABLE"
    confirmation = f"RECOVER server-deployment-routing-sources.timer {target}"
    if not _require_typed_tty_confirmation(
        confirmation,
        f"This explicitly reconciles the recorded service/timer operation to {target.lower()}. Conflicting or drifted units will be preserved. Type exactly: {confirmation}",
    ):
        return {"mode": "CANCELLED", "ownership_changed": False}
    from ownership.store import OwnershipLedgerStore
    store = OwnershipLedgerStore(STATE / "ownership")
    lifecycle = SystemdUnitLifecycle(store, systemd_dir=SYSTEMD)
    if enabled:
        result = lifecycle.recover(
            specs,
            persist_enabled=lambda: atomic(
                CONFIG,
                yaml.safe_dump(
                    {
                        "schema_version": 1,
                        "enabled": True,
                        "schedule": settings["schedule"],
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                    sort_keys=False,
                ).encode(),
            ),
            persist_disabled=lambda: atomic(
                CONFIG,
                yaml.safe_dump(
                    {
                        "schema_version": 1,
                        "enabled": False,
                        "schedule": settings["schedule"],
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                    sort_keys=False,
                ).encode(),
            ),
            verify_disabled=lambda: (
                read_config()["enabled"] is False
                and read_config()["schedule"] == settings["schedule"]
            ),
            confirmation=confirmation,
        )
    else:
        result = lifecycle.recover_disable(
            specs,
            persist_disabled=lambda: atomic(
                CONFIG,
                yaml.safe_dump(
                    {
                        "schema_version": 1,
                        "enabled": False,
                        "schedule": settings["schedule"],
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    },
                    sort_keys=False,
                ).encode(),
            ),
            confirmation=confirmation,
        )
    return {"mode": result["status"], "ownership_changed": True, **result}


def recover_existing_units(enabled: bool) -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    with state_lock():
        return _recover_existing_units_under_admission(enabled)




def _adopt_existing_units_under_admission() -> dict:
    settings = read_config()
    specs = _systemd_unit_specs(settings["schedule"])
    if not _require_typed_tty_confirmation(
        "ADOPT server-deployment-routing-sources.timer",
        "Review the exact service/timer pair and their unit files. This records ownership only; it does not start, stop, replace or remove them. Type exactly: ADOPT server-deployment-routing-sources.timer",
    ):
        return {"mode": "CANCELLED", "ownership_changed": False}
    ownership_dir = STATE / "ownership"
    if ownership_dir.exists() or ownership_dir.is_symlink():
        from ownership.store import OwnershipLedgerStore
        store = OwnershipLedgerStore(ownership_dir)
        store.load()
    else:
        store = initialize_empty_ownership_store(STATE)
    lifecycle = SystemdUnitLifecycle(store, systemd_dir=SYSTEMD)
    result = lifecycle.adopt(
        specs,
        attestation_id=str(uuid.uuid4()),
        confirmation="ADOPT server-deployment-routing-sources.timer",
    )
    return {"mode": result["status"], "ownership_changed": True, **result}


def adopt_existing_units() -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    with state_lock():
        return _adopt_existing_units_under_admission()




def _configure_under_admission(enabled: bool, schedule: str | None = None) -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    current_settings = read_config()
    current_schedule = current_settings["schedule"]

    if not enabled:
        if schedule is not None and schedule != current_schedule:
            raise UpdateError("disabling preserves the existing schedule; omit --schedule")
        schedule = current_schedule
    else:
        schedule = schedule or current_schedule
        if schedule != current_schedule:
            ownership_dir = STATE / "ownership"
            if ownership_dir.exists() or ownership_dir.is_symlink():
                from ownership.store import OwnershipLedgerStore
                ledger, _revision = OwnershipLedgerStore(ownership_dir).load()
                has_pilot_records = any(
                    item["component"] == "routing_source_auto_update"
                    for item in ledger["resources"]
                )
                if has_pilot_records:
                    raise UpdateError(
                        "changing an owned routing-source timer schedule requires a dedicated transactional reconfiguration; "
                        "the current schedule and units were left unchanged"
                    )

    if schedule not in {"daily", "weekly"}:
        raise UpdateError("schedule must be daily or weekly")

    disabled_settings = {
        "schema_version": 1, "enabled": False, "schedule": schedule,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    enabled_settings = {**disabled_settings, "enabled": True}
    specs = _systemd_unit_specs(schedule)

    # Disable the scheduler guard before ledger inspection or any systemd
    # operation. Unmanaged units are preserved, but scheduled-run stays off.
    atomic(CONFIG, yaml.safe_dump(disabled_settings, sort_keys=False).encode())
    lifecycle = _systemd_lifecycle(specs)
    if enabled:
        result = lifecycle.activate(
            specs,
            persist_enabled=lambda: atomic(
                CONFIG, yaml.safe_dump(enabled_settings, sort_keys=False).encode()
            ),
            persist_disabled=lambda: atomic(
                CONFIG, yaml.safe_dump(disabled_settings, sort_keys=False).encode()
            ),
            verify_disabled=lambda: (
                read_config()["enabled"] is False
                and read_config()["schedule"] == schedule
            ),
        )
        mode = "AUTO_UPDATE_ENABLED"
    else:
        result = lifecycle.disable(specs, persist_disabled=lambda: None)
        mode = "AUTO_UPDATE_DISABLED"

    return {
        "mode": mode,
        "enabled": enabled,
        "schedule": schedule,
        "ownership_lifecycle": result.get("ownership_lifecycle", result["status"]),
        "systemd_state": result.get("scheduler_state", result["status"]),
        "resources": result.get("resources", []),
        "panel_changed": False,
        "firewall_changed": False,
    }

def configure(enabled: bool, schedule: str | None = None) -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    with state_lock():
        return _configure_under_admission(enabled, schedule)




def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def state_lock():
    """Shared updater/Ownership admission lease.

    Lock order: admission lock -> systemd lifecycle lock -> ownership ledger
    lock. Callers must never reacquire this flock while already holding it.
    """
    LOCK.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    owner_uid = os.geteuid()
    try:
        parent_info = LOCK.parent.stat(follow_symlinks=False)
    except OSError as exc:
        raise UpdateError(f"cannot inspect updater admission directory: {exc}") from exc
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_uid != owner_uid
        or stat.S_IMODE(parent_info.st_mode) & 0o077
    ):
        raise UpdateError("updater admission directory must be owned by the executing trusted user and deny group/other access")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(LOCK, flags, 0o600)
    except OSError as exc:
        raise UpdateError(f"cannot safely open updater admission lock: {exc}") from exc
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != owner_uid
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise UpdateError("updater admission lock must be a single-link 0600 regular file owned by the executing trusted user")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def git(args: list[str], cwd: Path | None = None, timeout: int = 300) -> str:
    try:
        result = subprocess.run(["git", *args], cwd=cwd, check=True,
                                capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"git {' '.join(args)} failed: {exc}") from exc
    return result.stdout.strip()


def remote_head(repository: str) -> tuple[str, str]:
    output = git(["ls-remote", "--symref", repository, "HEAD"], timeout=60)
    ref, sha = "HEAD", None
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2:
            continue
        if fields[0].startswith("ref: refs/heads/") and fields[1] == "HEAD":
            ref = fields[0][5:]
        elif fields[1] == "HEAD" and len(fields[0]) == 40:
            sha = fields[0]
    if not sha or any(ch not in "0123456789abcdef" for ch in sha):
        raise UpdateError("upstream did not advertise a valid HEAD SHA")
    return ref, sha


def clone(repository: str, sha: str, target: Path) -> Path:
    git(["clone", "--filter=blob:none", "--no-checkout", "--no-tags", repository, str(target)], timeout=300)
    git(["fetch", "--quiet", "origin", sha], cwd=target, timeout=300)
    git(["checkout", "--quiet", "--detach", sha], cwd=target, timeout=120)
    if git(["rev-parse", "--verify", "HEAD"], cwd=target) != sha:
        raise UpdateError("checkout commit does not match resolved source SHA")
    if git(["status", "--porcelain", "--untracked-files=all"], cwd=target):
        raise UpdateError("fresh source checkout is not clean")
    data = target / "data"
    if data.is_symlink() or not data.is_dir():
        raise UpdateError("source repository has no safe data/ directory")
    return data


def download_zone(target: Path, minimum: int) -> dict:
    curl = shutil.which("curl")
    if not curl:
        raise UpdateError("curl is required for IPdeny refresh")
    subprocess.run(
        [curl, "-fsSL", "--retry", "3", "--connect-timeout", "15",
         "--max-time", "180", "--max-filesize", str(MAX_ZONE_BYTES), IPDENY, "-o", str(target)],
        check=True, capture_output=True, text=True, timeout=200,
    )
    if target.is_symlink() or not target.is_file() or target.stat().st_size == 0:
        raise UpdateError("downloaded ru.zone is empty or unsafe")
    zone = load_ru_zone(target)
    if zone.raw_record_count < minimum or zone.unique_network_count < minimum:
        raise UpdateError("downloaded ru.zone is below the minimum record threshold")
    return {"sha256": zone.sha256, "records": zone.raw_record_count,
            "unique_networks": zone.unique_network_count, "bytes": target.stat().st_size}


def download_ipv6_zone(target: Path, minimum: int = MINIMUM_IPV6_ZONE_RECORDS) -> dict:
    """Download and validate the separate IPv6 RU-prefix snapshot."""
    curl = shutil.which("curl")
    if not curl:
        raise UpdateError("curl is required for IPv6 RU-zone refresh")
    subprocess.run(
        [curl, "-fsSL", "--retry", "3", "--connect-timeout", "15",
         "--max-time", "180", "--max-filesize", str(MAX_ZONE_BYTES),
         IPVERSE_IPV6, "-o", str(target)],
        check=True, capture_output=True, text=True, timeout=200,
    )
    if target.is_symlink() or not target.is_file() or target.stat().st_size == 0:
        raise UpdateError("downloaded ru6.zone is empty or unsafe")
    zone = load_ru_ipv6_zone(target)
    if zone.raw_record_count < minimum or zone.unique_network_count < minimum:
        raise UpdateError("downloaded ru6.zone is below the minimum record threshold")
    return {
        "source": IPVERSE_IPV6,
        "sha256": zone.sha256,
        "records": zone.raw_record_count,
        "unique_networks": zone.unique_network_count,
        "bytes": target.stat().st_size,
    }


def _require_managed_zone_target(target: Path) -> bytes | None:
    """Return the current snapshot bytes; refuse anything this project does not own."""
    for component in (target, *target.parents):
        if component.is_symlink():
            raise UpdateError(f"symlink in IPv6 RU-zone path: {component}")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) & 0o022
        or info.st_size > MAX_ZONE_BYTES
    ):
        raise UpdateError(f"refusing to replace an unexpected or foreign-owned IPv6 RU-zone file: {target}")
    return target.read_bytes()


def _refuse_unfinished_promotion() -> None:
    """Recovery may touch the Panel, so this step only detects and refuses."""
    if BACKUPS.is_symlink():
        raise UpdateRecoveryRequired("source-update backup directory must not be a symlink")
    for index_file in sorted(BACKUPS.glob("*/backup-index.json")):
        index = _read_promotion_index(index_file.parent)
        if index.get("schema_version") == 5 and index.get("phase") not in {"COMMITTED", "ROLLED_BACK"}:
            raise UpdateRecoveryRequired(
                f"an unfinished source promotion must be recovered first (run the source updater): {index_file.parent}"
            )


def prepare_ipv6_zone() -> dict:
    """Download, validate and atomically publish ru6.zone. Touches no firewall state."""
    target = IPV6_ZONE.expanduser().absolute()
    lock_paths = _managed_resource_lock_paths()
    with state_lock():
        _refuse_unfinished_promotion()
        with ordered_lock_lease(lock_paths):
            previous = _require_managed_zone_target(target)
            routing_dir = STATE / "routing"
            with tempfile.TemporaryDirectory(prefix=".ru6-prepare-", dir=routing_dir) as temp:
                candidate = Path(temp) / "ru6.zone"
                info = download_ipv6_zone(candidate)
                data = candidate.read_bytes()
            if hashlib.sha256(data).hexdigest() != info["sha256"]:
                raise UpdateError("IPv6 RU-zone candidate changed after validation")
            backup = None
            if previous is not None and previous != data:
                backup_dir = STATE / "routing" / "backups" / "ru-zone"
                durable_fs.ensure_directory(backup_dir, 0o700)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
                backup = backup_dir / f"ru6.zone.{stamp}.bak"
                durable_fs.create_bytes(backup, previous, mode=0o600)
            owner = (os.geteuid(), os.getegid())
            durable_fs.ensure_directory(target.parent, 0o755)
            try:
                durable_fs.replace_bytes(target, data, mode=0o644, owner=owner)
                promoted = _require_managed_zone_target(target)
                if promoted is None or hashlib.sha256(promoted).hexdigest() != info["sha256"]:
                    raise UpdateError("promoted IPv6 RU-zone digest does not match the validated candidate")
            except (OSError, UpdateError) as exc:
                try:
                    if previous is None:
                        target.unlink(missing_ok=True)
                        durable_fs.sync_directory(target.parent)
                    else:
                        durable_fs.replace_bytes(target, previous, mode=0o644, owner=owner)
                except OSError as restore_error:
                    raise UpdateRecoveryRequired(
                        f"IPv6 RU-zone publication failed and restore failed: {restore_error}; previous copy: {backup}"
                    ) from exc
                raise UpdateError(f"IPv6 RU-zone publication failed; previous state restored: {exc}") from exc
    return {
        "mode": "IPV6_ZONE_PREPARED",
        "changed": previous != data,
        "path": str(target),
        "sha256": info["sha256"],
        "records": info["records"],
        "unique_networks": info["unique_networks"],
        "source": info["source"],
        "backup": str(backup) if backup else None,
        "firewall_changed": False,
        "ipv6_firewall_enforced": False,
    }


def expand_verified_source(manifest: dict, checkout: Path, ru_zone: Path):
    """Expand only a checkout that passes the production pinned-checkout verifier."""
    data_dir = verify_dlc_checkout(checkout, manifest)
    return expand_client_whitelist(
        manifest,
        data_dir,
        ru_zone_path=ru_zone,
        pinned_checkout_verified=True,
    )


def rule_sets(expanded):
    domains = {f"domain:{name}" for name in expanded.suffix_domains}
    domains.update(f"full:{name}" for name in expanded.exact_domains)
    return domains, set(expanded.networks)


def compare(expanded) -> dict:
    try:
        current = load_generated_expansion(GENERATED)
        old_domains, old_cidrs = rule_sets(current)
        baseline = True
    except Exception:
        old_domains, old_cidrs, baseline = set(), set(), False
    new_domains, new_cidrs = rule_sets(expanded)
    added_d, removed_d = sorted(new_domains - old_domains), sorted(old_domains - new_domains)
    added_c, removed_c = sorted(new_cidrs - old_cidrs), sorted(old_cidrs - new_cidrs)
    d_limit = max(250, int(max(len(old_domains), 1) * 0.20))
    c_limit = max(10, int(max(len(old_cidrs), 1) * 0.25))
    review = (not baseline or len(added_d) + len(removed_d) > d_limit
              or len(added_c) + len(removed_c) > c_limit)
    return {
        "baseline_available": baseline,
        "added_domains_count": len(added_d), "removed_domains_count": len(removed_d),
        "added_domains": added_d[:250], "removed_domains": removed_d[:250],
        "added_cidrs_count": len(added_c), "removed_cidrs_count": len(removed_c),
        "added_cidrs": added_c[:100], "removed_cidrs": removed_c[:100],
        "review_required": review, "domain_threshold": d_limit, "cidr_threshold": c_limit,
    }


def copy_private(source: Path, target: Path) -> None:
    if source.is_symlink() or not source.is_file():
        raise UpdateError(f"candidate file is missing or unsafe: {source}")
    fingerprint, raw = observe_file(
        "source-update-copy." + source.name,
        source,
        max_bytes=BUNDLE_MAX_FILE_BYTES,
    )
    if fingerprint.state != "present" or raw is None:
        raise UpdateError(f"candidate file is missing or unsafe: {source}")
    atomic(target, raw)


def _preview_source_candidate_panel(candidate: Path) -> dict:
    """Capture the active Panel template plan against the exact temporary candidate bytes."""
    from routing import client_protection, client_whitelist_lifecycle
    from routing.whitelist import api as whitelist_api

    lifecycle_path = Path(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
    before, _raw_before = observe_file(
        "source-update-lifecycle-state",
        lifecycle_path,
        max_bytes=1024 * 1024,
    )
    lifecycle = client_whitelist_lifecycle.status(lifecycle_path)
    status = lifecycle.get("status", "UNKNOWN")
    base = {
        "schema_version": 1,
        "lifecycle_status": status,
        "lifecycle_state_sha256": before.sha256 if before.state == "present" else None,
        "delivery_fingerprint": None,
        "plan_sha256": None,
        "formats": [],
    }
    if status == "OFF":
        after, _raw_after = observe_file(
            "source-update-lifecycle-state",
            lifecycle_path,
            max_bytes=1024 * 1024,
        )
        if after.to_dict() != before.to_dict():
            raise UpdateError("Client Whitelist lifecycle state changed while source candidate was prepared")
        return base
    if status != "ACTIVE":
        raise UpdateRecoveryRequired(
            f"cannot prepare source candidate while Client Whitelist lifecycle is {status!r}"
        )
    if before.state != "present" or not before.sha256:
        raise UpdateRecoveryRequired("ACTIVE Client Whitelist lifecycle has no fingerprinted state file")

    artifact = candidate / "client-whitelist.txt"
    sidecar = candidate / "client-whitelist.txt.manifest.json"
    # The candidate manifest fingerprints the proposed artifact; it is not the
    # managed Sing-box ownership sidecar consumed by the Panel template planner.
    managed_sidecar = client_protection.DEFAULT_SIDECAR_FILE
    artifact_fp, _ = observe_file(
        "source-update-panel-artifact",
        artifact,
        max_bytes=BUNDLE_MAX_FILE_BYTES,
    )
    sidecar_fp, _ = observe_file(
        "source-update-panel-sidecar",
        sidecar,
        max_bytes=BUNDLE_MAX_FILE_BYTES,
    )
    if artifact_fp.state != "present" or sidecar_fp.state != "present":
        raise UpdateError("source candidate is missing its exact artifact/sidecar pair")

    explicit_modes = {
        "EXPLICIT_ALL_FIVE_FORMATS",
        "ALL_FIVE_FORMATS_INSTALL_PROFILE",
    }
    if lifecycle.get("scope_mode") in explicit_modes:
        formats = lifecycle.get("formats")
        if (
            not isinstance(formats, list)
            or not formats
            or set(formats) != set(whitelist_api.FORMATS)
            or len(formats) != len(set(formats))
        ):
            raise UpdateRecoveryRequired("explicit Client Whitelist lifecycle has an invalid format scope")
        plan = whitelist_api.preview_client_whitelist(
            artifact,
            formats=formats,
            state_file=client_protection.DEFAULT_CLIENT_WHITELIST_STATE,
            host_state_file=client_protection.DEFAULT_HOST_INSPECTOR_STATE,
            selectors_file=client_protection.DEFAULT_SELECTORS_FILE,
            sidecar_file=managed_sidecar,
            expected_candidate_artifact_sha256=artifact_fp.sha256,
            expected_candidate_sidecar_sha256=sidecar_fp.sha256,
            enforce_current_sources=False,
        )
        delivery_fingerprint = "EXPLICIT_ALL_FIVE_FORMATS"
    else:
        preview = client_protection.preview_active_client_protection(
            artifact,
            client_whitelist_state_file=client_protection.DEFAULT_CLIENT_WHITELIST_STATE,
            host_inspector_state_file=client_protection.DEFAULT_HOST_INSPECTOR_STATE,
            selectors_file=client_protection.DEFAULT_SELECTORS_FILE,
            sidecar_file=managed_sidecar,
            expected_candidate_artifact_sha256=artifact_fp.sha256,
            expected_candidate_sidecar_sha256=sidecar_fp.sha256,
            enforce_current_sources=False,
        )
        if preview.get("status") != "READY":
            raise UpdatePartialRequired(
                "active Client Whitelist Panel preview is not READY for the source candidate: "
                + str(preview.get("status"))
            )
        plan = preview.get("client_whitelist_preview")
        delivery_fingerprint = preview.get("delivery_fingerprint")

    if (
        not isinstance(plan, dict)
        or not isinstance(plan.get("plan_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", plan["plan_sha256"])
    ):
        raise UpdateError("source candidate Panel preview did not produce a valid plan fingerprint")
    if plan.get("total_templates") != len(lifecycle.get("formats", [])) and lifecycle.get("scope_mode") not in explicit_modes:
        raise UpdateError("source candidate Panel preview did not cover the active lifecycle format scope")

    after, _raw_after = observe_file(
        "source-update-lifecycle-state",
        lifecycle_path,
        max_bytes=1024 * 1024,
    )
    if after.state != before.state or after.sha256 != before.sha256:
        raise UpdateError("Client Whitelist lifecycle state changed while Panel candidate plan was prepared")
    return {
        **base,
        "delivery_fingerprint": delivery_fingerprint,
        "plan_sha256": plan["plan_sha256"],
        "formats": list(lifecycle.get("formats", [])),
    }


def _verify_source_candidate_panel_binding(candidate: Path, bundle: dict) -> None:
    expected = bundle.get("panel_binding")
    if not isinstance(expected, dict):
        raise UpdateError("source candidate has no sealed Panel plan binding")
    actual = _preview_source_candidate_panel(candidate)
    if actual != expected:
        raise UpdateError(
            "active Client Whitelist lifecycle or Panel template plan changed after source candidate preview"
        )


def _verify_lifecycle_binding_under_resource_locks(panel_binding: dict) -> dict:
    from routing import client_whitelist_lifecycle

    state_path = Path(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
    fingerprint, _raw = observe_file(
        "source-update-lifecycle-state",
        state_path,
        max_bytes=1024 * 1024,
    )
    state = client_whitelist_lifecycle._load_state(state_path)
    status = state.get("status") if isinstance(state, dict) else "OFF"
    actual_sha = fingerprint.sha256 if fingerprint.state == "present" else None
    if (
        status != panel_binding.get("lifecycle_status")
        or actual_sha != panel_binding.get("lifecycle_state_sha256")
    ):
        raise UpdateError("Client Whitelist lifecycle state changed while source promotion was acquiring locks")
    baseline_sha = (
        _lifecycle_disable_baseline_sha256(state)
        if status == "ACTIVE" and isinstance(state, dict)
        else None
    )
    return {"state_sha256": actual_sha, "baseline_sha256": baseline_sha}



def _lifecycle_disable_baseline_sha256(state: dict) -> str:
    """Fingerprint only the first pre-Whitelist restore baseline, not mutable active fields."""
    records = state.get("templates")
    if not isinstance(records, list):
        raise UpdateRecoveryRequired("Client Whitelist lifecycle has no valid template baseline")
    immutable_records = []
    for record in records:
        if not isinstance(record, dict):
            raise UpdateRecoveryRequired("Client Whitelist lifecycle template baseline is malformed")
        keys = (
            "format", "template_type", "name", "uuid", "field",
            "original_payload", "original_sha256",
        )
        if any(key not in record for key in keys):
            raise UpdateRecoveryRequired("Client Whitelist lifecycle template baseline is incomplete")
        immutable_records.append({key: record[key] for key in keys})
    baseline = {
        "created_at": state.get("created_at"),
        "baseline_sidecar": state.get("baseline_sidecar"),
        "baseline_sidecar_existed": state.get("baseline_sidecar_existed"),
        "templates": immutable_records,
    }
    return hashlib.sha256(_canonical_bundle_bytes(baseline)).hexdigest()



def _verify_panel_recovery_bundle(backup: Path, index: dict, new_checkout: Path) -> dict:
    """Revalidate the original sealed bundle before retrying an uncertain Panel operation.

    The journal is not sufficient by itself: the backup manifest, provider snapshot,
    all five active payloads, the candidate checkout and the original Panel plan must
    still describe the exact promotion that reached LOCAL_COMMITTED_PANEL_PENDING.
    Caller holds the updater admission lease and the ordered managed-resource lease.
    """
    if backup.is_symlink() or not backup.is_dir() or backup.parent != BACKUPS:
        raise UpdateRecoveryRequired("Panel recovery backup directory is missing or unsafe")

    manifest_path = backup / BUNDLE_MANIFEST_NAME
    try:
        manifest_fp, manifest_raw = observe_file(
            "source-update-recovery-manifest",
            manifest_path,
            max_bytes=1024 * 1024,
        )
    except Exception as exc:
        raise UpdateRecoveryRequired(f"cannot safely inspect sealed candidate manifest: {exc}") from exc
    if manifest_fp.state != "present" or manifest_raw is None:
        raise UpdateRecoveryRequired("Panel recovery has no original sealed candidate manifest")

    try:
        document = json.loads(manifest_raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateRecoveryRequired(f"original candidate manifest is invalid: {exc}") from exc

    legacy_manifest_fields = {
        "schema_version", "kind", "checked_at", "provider_id", "repository",
        "ref", "commit", "files", "checkout_origin", "checkout_head",
        "checkout_clean", "panel_binding", "bundle_sha256",
    }
    current_manifest_fields = legacy_manifest_fields | {"active_source_inputs"}
    manifest_version = document.get("schema_version") if isinstance(document, dict) else None
    required_manifest_fields = (
        current_manifest_fields if manifest_version == 3 else legacy_manifest_fields
    )
    if (
        not isinstance(document, dict)
        or set(document) != required_manifest_fields
        or manifest_version not in {2, 3}
        or document.get("kind") != "server-deployment-routing-source-update-candidate"
        or not isinstance(document.get("checked_at"), str)
        or not document["checked_at"]
        or not isinstance(document.get("provider_id"), str)
        or not isinstance(document.get("repository"), str)
        or not isinstance(document.get("ref"), str)
        or not isinstance(document.get("commit"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", document["commit"])
        or document.get("checkout_clean") is not True
        or document.get("checkout_origin") != document.get("repository")
        or document.get("checkout_head") != document.get("commit")
        or not isinstance(document.get("files"), dict)
        or set(document["files"]) != set(BUNDLE_PAYLOAD_FILES)
        or (
            manifest_version == 3
            and not isinstance(document.get("active_source_inputs"), dict)
        )
    ):
        raise UpdateRecoveryRequired("original candidate manifest has an unsupported or incomplete schema")
    if manifest_version == 3:
        try:
            _validate_source_input_fingerprints(document.get("active_source_inputs"))
        except UpdateError as exc:
            raise UpdateRecoveryRequired(str(exc)) from exc

    for name in BUNDLE_PAYLOAD_FILES:
        digest = document["files"].get(name)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise UpdateRecoveryRequired(f"original candidate manifest has an invalid payload digest: {name}")

    panel_binding = document.get("panel_binding")
    if not isinstance(panel_binding, dict):
        raise UpdateRecoveryRequired("original candidate Panel binding is missing or malformed")
    journal_baseline = index.get("panel_lifecycle_baseline_sha256")
    if panel_binding.get("lifecycle_status") == "ACTIVE":
        if journal_baseline is not None and (
            not isinstance(journal_baseline, str)
            or not re.fullmatch(r"[0-9a-f]{64}", journal_baseline)
        ):
            raise UpdateRecoveryRequired("promotion journal Client Whitelist baseline fingerprint is invalid")
    elif journal_baseline is not None:
        raise UpdateRecoveryRequired("OFF promotion journal contains an unexpected Client Whitelist baseline")
    panel_fields = {
        "schema_version", "lifecycle_status", "lifecycle_state_sha256",
        "delivery_fingerprint", "plan_sha256", "formats",
    }
    if (
        not isinstance(panel_binding, dict)
        or set(panel_binding) != panel_fields
        or panel_binding.get("schema_version") != 1
        or panel_binding.get("lifecycle_status") not in {"OFF", "ACTIVE"}
        or not isinstance(panel_binding.get("formats"), list)
        or any(not isinstance(item, str) or not item for item in panel_binding["formats"])
        or len(panel_binding["formats"]) != len(set(panel_binding["formats"]))
    ):
        raise UpdateRecoveryRequired("original candidate Panel binding has an invalid schema")
    lifecycle_sha = panel_binding.get("lifecycle_state_sha256")
    plan_sha = panel_binding.get("plan_sha256")
    delivery = panel_binding.get("delivery_fingerprint")
    if lifecycle_sha is not None and (
        not isinstance(lifecycle_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", lifecycle_sha)
    ):
        raise UpdateRecoveryRequired("original candidate lifecycle fingerprint is invalid")
    if panel_binding["lifecycle_status"] == "OFF":
        if delivery is not None or plan_sha is not None or panel_binding["formats"]:
            raise UpdateRecoveryRequired("OFF candidate Panel binding contains ACTIVE-only fields")
    elif (
        lifecycle_sha is None
        or not isinstance(delivery, str)
        or not delivery
        or not isinstance(plan_sha, str)
        or not re.fullmatch(r"[0-9a-f]{64}", plan_sha)
        or not panel_binding["formats"]
    ):
        raise UpdateRecoveryRequired("ACTIVE candidate Panel binding is incomplete")

    payload = {key: value for key, value in document.items() if key != "bundle_sha256"}
    actual_bundle_sha = hashlib.sha256(_canonical_bundle_bytes(payload)).hexdigest()
    if (
        document.get("bundle_sha256") != actual_bundle_sha
        or index.get("candidate_bundle_sha256") != actual_bundle_sha
    ):
        raise UpdateRecoveryRequired("original candidate bundle SHA-256 does not match the promotion journal")

    promoted = index.get("promoted_sha256")
    if (
        not isinstance(promoted, dict)
        or set(promoted) != set(BUNDLE_PAYLOAD_FILES)
        or promoted != document["files"]
        or index.get("candidate_artifact_sha256") != document["files"]["client-whitelist.txt"]
        or index.get("candidate_sidecar_sha256") != document["files"]["client-whitelist.txt.manifest.json"]
        or index.get("panel_binding") != panel_binding
    ):
        raise UpdateRecoveryRequired("promotion journal payload or Panel binding differs from the original sealed bundle")

    provider_snapshot = backup / "candidate-provider.yaml"
    try:
        provider_fp, provider_raw = observe_file(
            "source-update-recovery-provider",
            provider_snapshot,
            max_bytes=1024 * 1024,
        )
    except Exception as exc:
        raise UpdateRecoveryRequired(f"cannot safely inspect candidate provider snapshot: {exc}") from exc
    if (
        provider_fp.state != "present"
        or provider_raw is None
        or provider_fp.sha256 != document["files"]["provider.yaml"]
    ):
        raise UpdateRecoveryRequired("candidate provider snapshot does not match the original bundle seal")
    try:
        provider = validate_provider_document(yaml.safe_load(provider_raw.decode("utf-8")))
    except Exception as exc:
        raise UpdateRecoveryRequired(f"candidate provider snapshot is invalid: {exc}") from exc
    if any(
        provider[key] != document[manifest_key]
        for key, manifest_key in (
            ("provider_id", "provider_id"),
            ("repository", "repository"),
            ("ref", "ref"),
            ("commit", "commit"),
        )
    ):
        raise UpdateRecoveryRequired("candidate provider snapshot identity differs from the sealed manifest")

    try:
        expected_checkout = checkout_path(
            document["provider_id"], document["commit"], state_dir=STATE
        )
        actual_checkout = Path(new_checkout).expanduser().absolute()
        if (
            actual_checkout != expected_checkout
            or actual_checkout != Path(index.get("new_checkout", "")).expanduser().absolute()
            or actual_checkout.is_symlink()
            or not actual_checkout.is_dir()
        ):
            raise UpdateRecoveryRequired("candidate checkout path does not match the sealed provider identity")
        origin = git(["remote", "get-url", "origin"], cwd=actual_checkout)
        head = git(["rev-parse", "--verify", "HEAD"], cwd=actual_checkout)
        status = git(["status", "--porcelain", "--untracked-files=all"], cwd=actual_checkout)
    except UpdateRecoveryRequired:
        raise
    except Exception as exc:
        raise UpdateRecoveryRequired(f"cannot verify sealed candidate checkout: {exc}") from exc
    if (
        origin != document["checkout_origin"]
        or origin != document["repository"]
        or head != document["checkout_head"]
        or head != document["commit"]
        or status
    ):
        raise UpdateRecoveryRequired("candidate checkout no longer matches the original clean pinned snapshot")

    targets = _rollback_targets(include_ipv6=True)
    if set(targets) != set(BUNDLE_PAYLOAD_FILES):
        raise UpdateRecoveryRequired("managed source target map does not match the sealed bundle schema")
    for name, target in targets.items():
        try:
            fingerprint, raw = observe_file(
                "source-update-recovery-active." + name,
                target,
                max_bytes=BUNDLE_MAX_FILE_BYTES,
            )
        except Exception as exc:
            raise UpdateRecoveryRequired(f"cannot safely inspect active promoted payload {name}: {exc}") from exc
        if (
            fingerprint.state != "present"
            or raw is None
            or fingerprint.sha256 != document["files"][name]
            or fingerprint.sha256 != promoted[name]
        ):
            raise UpdateRecoveryRequired(
                f"active promoted payload no longer matches the original sealed bundle: {name}"
            )

    return document



def _verify_lifecycle_checkpoint_for_recovery_under_resource_locks(
    panel_binding: dict,
    index: dict,
) -> dict:
    """Classify the exact pre-sync or already-durable post-sync lifecycle checkpoint."""
    from routing import client_whitelist_lifecycle

    state_path = Path(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
    fingerprint, _raw = observe_file(
        "source-update-lifecycle-state",
        state_path,
        max_bytes=1024 * 1024,
    )
    state = client_whitelist_lifecycle._load_state(state_path)
    status = state.get("status") if isinstance(state, dict) else "OFF"
    actual_sha = fingerprint.sha256 if fingerprint.state == "present" else None
    original_status = panel_binding.get("lifecycle_status")
    original_sha = panel_binding.get("lifecycle_state_sha256")
    baseline_sha = (
        _lifecycle_disable_baseline_sha256(state)
        if status == "ACTIVE" and isinstance(state, dict)
        else None
    )
    journal_baseline = index.get("panel_lifecycle_baseline_sha256")
    has_journal_baseline = "panel_lifecycle_baseline_sha256" in index

    if has_journal_baseline:
        if original_status == "ACTIVE":
            if (
                not isinstance(journal_baseline, str)
                or not re.fullmatch(r"[0-9a-f]{64}", journal_baseline)
            ):
                raise UpdateRecoveryRequired("promotion journal has no valid immutable Client Whitelist disable baseline")
        elif journal_baseline is not None:
            raise UpdateRecoveryRequired("OFF promotion journal unexpectedly contains an ACTIVE disable baseline")

    # Exact original bytes are always an acceptable precondition. This also
    # retains compatibility with older schema-v5 journals that predate the
    # separately recorded baseline fingerprint.
    if status == original_status and actual_sha == original_sha:
        if (
            original_status == "ACTIVE"
            and has_journal_baseline
            and baseline_sha != journal_baseline
        ):
            raise UpdateRecoveryRequired("original Client Whitelist disable baseline differs from the promotion journal")
        return {
            "state_sha256": actual_sha,
            "state_record_sha256": state.get("state_sha256") if isinstance(state, dict) else None,
            "baseline_sha256": baseline_sha,
            "checkpoint": "PRE_SYNC",
        }

    # enable_or_update() writes ACTIVE only after its Panel PATCH/read-back and
    # sidecar verification complete. A crash may therefore leave a durable
    # post-sync checkpoint while the promotion journal is still pending. Accept
    # it only when the immutable pre-Whitelist restore baseline and every
    # candidate-bound lifecycle field still match the sealed journal.
    if (
        original_status == "ACTIVE"
        and status == "ACTIVE"
        and isinstance(state, dict)
        and isinstance(actual_sha, str)
        and actual_sha
        and has_journal_baseline
        and baseline_sha == journal_baseline
        and state.get("artifact_sha256") == index.get("candidate_artifact_sha256")
        and state.get("delivery_fingerprint") == panel_binding.get("delivery_fingerprint")
        and state.get("plan_sha256") == panel_binding.get("plan_sha256")
        and state.get("formats") == panel_binding.get("formats")
    ):
        return {
            "state_sha256": actual_sha,
            "state_record_sha256": state.get("state_sha256"),
            "baseline_sha256": baseline_sha,
            "checkpoint": "POST_SYNC",
        }

    raise UpdateRecoveryRequired(
        "Client Whitelist lifecycle is neither the original pre-sync checkpoint nor a verified post-sync checkpoint"
    )



def _verify_lifecycle_after_panel_sync_under_resource_locks(
    panel_binding: dict,
    before: dict,
    index: dict,
) -> str:
    """Verify a completed lifecycle transition without demanding its old state SHA.

    A successful enable_or_update deliberately writes a new lifecycle checkpoint.
    The original candidate SHA is a precondition for entering the Panel call, not
    the expected post-commit SHA. The immutable disable baseline must nevertheless
    remain byte-for-byte equivalent at the semantic-field level.
    """
    from routing import client_whitelist_lifecycle

    state_path = Path(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
    fingerprint, _raw = observe_file(
        "source-update-lifecycle-state",
        state_path,
        max_bytes=1024 * 1024,
    )
    state = client_whitelist_lifecycle._load_state(state_path)
    status = state.get("status") if isinstance(state, dict) else "OFF"
    actual_sha = fingerprint.sha256 if fingerprint.state == "present" else None

    if before.get("checkpoint") == "POST_SYNC":
        if (
            status != "ACTIVE"
            or actual_sha != before.get("state_sha256")
            or not isinstance(state, dict)
            or state.get("artifact_sha256") != index.get("candidate_artifact_sha256")
            or state.get("delivery_fingerprint") != panel_binding.get("delivery_fingerprint")
            or state.get("plan_sha256") != panel_binding.get("plan_sha256")
            or state.get("formats") != panel_binding.get("formats")
            or _lifecycle_disable_baseline_sha256(state) != before.get("baseline_sha256")
        ):
            raise UpdateRecoveryRequired("verified post-sync Client Whitelist checkpoint changed before journal finalization")
        return "UPDATED"

    if panel_binding.get("lifecycle_status") == "OFF":
        if status != "OFF" or actual_sha != before.get("state_sha256"):
            raise UpdateRecoveryRequired("OFF Client Whitelist lifecycle changed during source recovery")
        return "UNCHANGED"

    if status == "ACTIVE" and actual_sha == before.get("state_sha256"):
        return "UNCHANGED"
    if status != "ACTIVE" or not isinstance(state, dict) or not actual_sha:
        raise UpdateRecoveryRequired("Client Whitelist lifecycle is not verifiably ACTIVE after Panel synchronization")
    if (
        state.get("artifact_sha256") != index.get("candidate_artifact_sha256")
        or state.get("delivery_fingerprint") != panel_binding.get("delivery_fingerprint")
        or state.get("plan_sha256") != panel_binding.get("plan_sha256")
        or state.get("formats") != panel_binding.get("formats")
        or _lifecycle_disable_baseline_sha256(state) != before.get("baseline_sha256")
    ):
        raise UpdateRecoveryRequired(
            "post-sync lifecycle does not match the sealed artifact/plan or changed the original disable baseline"
        )
    return "UPDATED"


def _canonical_bundle_bytes(document: dict) -> bytes:
    return json.dumps(
        document,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _seal_candidate_bundle(
    candidate: Path,
    *,
    checked_at: str,
    provider_id: str,
    repository: str,
    ref: str,
    commit: str,
    panel_binding: dict | None = None,
    active_source_inputs: dict | None = None,
) -> dict:
    """Bind candidate payload, source-input before-image, checkout and Panel plan."""

    checkout = candidate / "checkout"
    if checkout.is_symlink() or not checkout.is_dir():
        raise UpdateError("candidate checkout is missing or unsafe")
    origin = git(["remote", "get-url", "origin"], cwd=checkout)
    head = git(["rev-parse", "--verify", "HEAD"], cwd=checkout)
    status = git(["status", "--porcelain", "--untracked-files=all"], cwd=checkout)
    if origin != repository or head != commit or status:
        raise UpdateError("candidate checkout identity or clean-worktree seal failed")

    files: dict[str, str] = {}
    for name in BUNDLE_PAYLOAD_FILES:
        fingerprint, raw = observe_file(
            "source-update-candidate." + name,
            candidate / name,
            max_bytes=BUNDLE_MAX_FILE_BYTES,
        )
        if fingerprint.state != "present" or raw is None or not fingerprint.sha256:
            raise UpdateError(f"candidate bundle is incomplete: {name}")
        files[name] = fingerprint.sha256

    provider = validate_provider_document(
        yaml.safe_load((candidate / "provider.yaml").read_text(encoding="utf-8"))
    )
    if (
        provider["provider_id"] != provider_id
        or provider["repository"] != repository
        or provider["ref"] != ref
        or provider["commit"] != commit
    ):
        raise UpdateError("candidate provider document does not match the reviewed source snapshot")

    source_inputs = (
        _active_source_input_fingerprints()
        if active_source_inputs is None
        else _validate_source_input_fingerprints(active_source_inputs)
    )
    _assert_active_source_inputs_match(source_inputs)

    if panel_binding is None:
        panel_binding = {
            "schema_version": 1,
            "lifecycle_status": "OFF",
            "lifecycle_state_sha256": None,
            "delivery_fingerprint": None,
            "plan_sha256": None,
            "formats": [],
        }
    if (
        not isinstance(panel_binding, dict)
        or set(panel_binding) != {
            "schema_version", "lifecycle_status", "lifecycle_state_sha256",
            "delivery_fingerprint", "plan_sha256", "formats",
        }
        or panel_binding.get("schema_version") != 1
        or panel_binding.get("lifecycle_status") not in {"OFF", "ACTIVE"}
        or not isinstance(panel_binding.get("formats"), list)
        or (
            panel_binding.get("lifecycle_state_sha256") is not None
            and not re.fullmatch(r"[0-9a-f]{64}", str(panel_binding["lifecycle_state_sha256"]))
        )
        or (
            panel_binding.get("lifecycle_status") == "OFF"
            and (
                panel_binding.get("delivery_fingerprint") is not None
                or panel_binding.get("plan_sha256") is not None
                or panel_binding.get("formats") != []
            )
        )
        or (
            panel_binding.get("lifecycle_status") == "ACTIVE"
            and (
                panel_binding.get("lifecycle_state_sha256") is None
                or not isinstance(panel_binding.get("delivery_fingerprint"), str)
                or not isinstance(panel_binding.get("plan_sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", panel_binding["plan_sha256"])
                or not panel_binding.get("formats")
            )
        )
    ):
        raise UpdateError("candidate Panel binding has an invalid schema")
    payload = {
        "schema_version": 3,
        "kind": "server-deployment-routing-source-update-candidate",
        "active_source_inputs": source_inputs,
        "checked_at": checked_at,
        "provider_id": provider_id,
        "repository": repository,
        "ref": ref,
        "commit": commit,
        "files": files,
        "checkout_origin": origin,
        "checkout_head": head,
        "checkout_clean": True,
        "panel_binding": panel_binding,
    }
    document = {
        **payload,
        "bundle_sha256": hashlib.sha256(_canonical_bundle_bytes(payload)).hexdigest(),
    }
    atomic(
        candidate / BUNDLE_MANIFEST_NAME,
        (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    )
    return document


def _read_candidate_bundle(
    candidate: Path,
    *,
    expected_bundle_sha256: str | None = None,
) -> tuple[dict, dict[str, bytes]]:
    """Read and verify a sealed candidate once; callers publish only these bytes."""
    if candidate.is_symlink() or not candidate.is_dir():
        raise UpdateError("pending candidate directory is missing or unsafe")
    manifest_fingerprint, raw_manifest = observe_file(
        "source-update-candidate-manifest",
        candidate / BUNDLE_MANIFEST_NAME,
        max_bytes=1024 * 1024,
    )
    if manifest_fingerprint.state != "present" or raw_manifest is None:
        raise UpdateError("pending source candidate has no immutable bundle manifest")
    try:
        document = json.loads(raw_manifest.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateError(f"pending candidate bundle manifest is invalid: {exc}") from exc
    legacy_required = {
        "schema_version", "kind", "checked_at", "provider_id", "repository",
        "ref", "commit", "files", "checkout_origin", "checkout_head",
        "checkout_clean", "panel_binding", "bundle_sha256",
    }
    current_required = legacy_required | {"active_source_inputs"}
    schema_version = document.get("schema_version") if isinstance(document, dict) else None
    required = current_required if schema_version == 3 else legacy_required
    if (
        not isinstance(document, dict)
        or set(document) != required
        or schema_version not in {2, 3}
        or document.get("kind") != "server-deployment-routing-source-update-candidate"
        or not isinstance(document.get("panel_binding"), dict)
        or set(document["panel_binding"]) != {
            "schema_version", "lifecycle_status", "lifecycle_state_sha256",
            "delivery_fingerprint", "plan_sha256", "formats",
        }
        or document["panel_binding"].get("schema_version") != 1
        or document["panel_binding"].get("lifecycle_status") not in {"OFF", "ACTIVE"}
        or not isinstance(document.get("files"), dict)
        or set(document["files"]) != set(BUNDLE_PAYLOAD_FILES)
        or document.get("checkout_clean") is not True
        or (
            schema_version == 3
            and not isinstance(document.get("active_source_inputs"), dict)
        )
    ):
        raise UpdateError("pending candidate bundle manifest has an unsupported schema")
    if schema_version == 3:
        _validate_source_input_fingerprints(document.get("active_source_inputs"))
    payload = {key: value for key, value in document.items() if key != "bundle_sha256"}
    actual_bundle_sha256 = hashlib.sha256(_canonical_bundle_bytes(payload)).hexdigest()
    if (
        document.get("bundle_sha256") != actual_bundle_sha256
        or (expected_bundle_sha256 is not None and expected_bundle_sha256 != actual_bundle_sha256)
    ):
        raise UpdateError("pending candidate bundle fingerprint does not match its sealed manifest")

    files: dict[str, bytes] = {}
    for name in BUNDLE_PAYLOAD_FILES:
        expected = document["files"].get(name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise UpdateError(f"pending candidate bundle has an invalid fingerprint for {name}")
        fingerprint, raw = observe_file(
            "source-update-candidate." + name,
            candidate / name,
            max_bytes=BUNDLE_MAX_FILE_BYTES,
        )
        if fingerprint.state != "present" or raw is None or fingerprint.sha256 != expected:
            raise UpdateError(f"pending source candidate changed after it was sealed: {name}")
        files[name] = raw

    try:
        provider = validate_provider_document(
            yaml.safe_load(files["provider.yaml"].decode("utf-8"))
        )
    except (UnicodeError, yaml.YAMLError, ValueError) as exc:
        raise UpdateError(f"pending candidate provider document is invalid: {exc}") from exc
    if any(
        provider[key] != document[provider_key]
        for key, provider_key in (
            ("provider_id", "provider_id"),
            ("repository", "repository"),
            ("ref", "ref"),
            ("commit", "commit"),
        )
    ):
        raise UpdateError("pending candidate provider does not match its bundle manifest")

    checkout = candidate / "checkout"
    if checkout.is_symlink() or not checkout.is_dir():
        raise UpdateError("pending candidate Git checkout is missing or unsafe")
    origin = git(["remote", "get-url", "origin"], cwd=checkout)
    head = git(["rev-parse", "--verify", "HEAD"], cwd=checkout)
    status = git(["status", "--porcelain", "--untracked-files=all"], cwd=checkout)
    if (
        origin != document["checkout_origin"]
        or origin != document["repository"]
        or head != document["checkout_head"]
        or head != document["commit"]
        or status
    ):
        raise UpdateError("pending candidate Git snapshot changed after it was sealed")
    return document, files


def make_report(result: dict) -> str:
    diff = result.get("diff", {})
    lines = [
        "# " + _operator_text("Routing source auto-update report", "Отчёт автообновления источников маршрутизации"), "",
        f"- {_operator_text('Status', 'Статус')}: **{result.get('mode')}**",
        f"- {_operator_text('Checked', 'Проверено')}: {result.get('checked_at')}",
        f"- {_operator_text('Provider', 'Провайдер')}: {result.get('provider_id')}",
        f"- {_operator_text('Repository', 'Репозиторий')}: {result.get('repository')}",
        f"- {_operator_text('Previous commit', 'Предыдущий commit')}: {result.get('previous_commit')}",
        f"- {_operator_text('Candidate commit', 'Commit-кандидат')}: {result.get('candidate_commit')}",
        f"- {_operator_text('Candidate bundle SHA-256', 'SHA-256 bundle-кандидата')}: {result.get('candidate_bundle_sha256')}",
        f"- {_operator_text('Candidate artifact SHA-256', 'SHA-256 artifact-кандидата')}: {result.get('candidate_artifact_sha256')}",
        f"- {_operator_text('Candidate sidecar SHA-256', 'SHA-256 sidecar-кандидата')}: {result.get('candidate_sidecar_sha256')}",
        f"- {_operator_text('Previous ru.zone SHA-256', 'Предыдущий SHA-256 ru.zone')}: {result.get('previous_ru_zone_sha256')}",
        f"- {_operator_text('Candidate ru.zone SHA-256', 'SHA-256 ru.zone кандидата')}: {result.get('candidate_ru_zone_sha256')}",
        f"- {_operator_text('Previous ru6.zone SHA-256', 'Предыдущий SHA-256 ru6.zone')}: {result.get('previous_ru6_zone_sha256')}",
        f"- {_operator_text('Candidate ru6.zone SHA-256', 'SHA-256 ru6.zone кандидата')}: {result.get('candidate_ru6_zone_sha256')}",
        f"- {_operator_text('IPv6 GeoIP source', 'Источник IPv6 GeoIP')}: {result.get('ru6_zone', {}).get('source')}",
        "", "## " + _operator_text("Change summary", "Сводка изменений"), "",
        f"- {_operator_text('Domains added/removed', 'Добавлено/удалено доменов')}: {diff.get('added_domains_count', 0)} / {diff.get('removed_domains_count', 0)}",
        f"- {_operator_text('IPv4 CIDRs added/removed', 'Добавлено/удалено IPv4 CIDR')}: {diff.get('added_cidrs_count', 0)} / {diff.get('removed_cidrs_count', 0)}",
        "",
    ]
    for title, key, title_ru in (
        ("Added domains", "added_domains", "Добавленные домены"),
        ("Removed domains", "removed_domains", "Удалённые домены"),
        ("Added CIDRs", "added_cidrs", "Добавленные CIDR"),
        ("Removed CIDRs", "removed_cidrs", "Удалённые CIDR"),
    ):
        values = diff.get(key) or []
        if values:
            lines.extend(["### " + _operator_text(title, title_ru), ""])
            lines.extend(f"- {value}" for value in values)
            lines.append("")
    if diff.get("review_required"):
        lines.extend([
            "## " + _operator_text("Manual review required", "Требуется ручная проверка"), "",
            _operator_text("The diff is unusually large or there is no valid current baseline.", "Изменения слишком велики либо отсутствует корректная текущая базовая версия."),
            _operator_text("The current pin, ru.zone, ru6.zone and generated artifact remain unchanged.", "Текущая фиксация, ru.zone, ru6.zone и сгенерированный артефакт не изменены."),
            _operator_text("Review the candidate and explicitly choose PROMOTE in Manage → Routing.", "Проверь кандидата и явно подтверди PROMOTE через Manage → Routing."), "",
        ])
    else:
        lines.extend([
            "## " + _operator_text("Source promotion", "Применение источников"), "",
            _operator_text("The source pin, ru.zone, ru6.zone and generated artifact were promoted locally.", "Фиксация источника, ru.zone, ru6.zone и сгенерированный артефакт обновлены локально."),
            _operator_text("An already-ACTIVE Client Whitelist is synchronized in the Panel; an OFF lifecycle stays OFF. Server Guard and nftables are not changed.", "Уже АКТИВНЫЙ Client Whitelist синхронизирован с Panel; выключенный жизненный цикл остаётся выключенным. Server Guard и nftables не изменяются."), "",
        ])
    template_sync = result.get("template_sync")
    if isinstance(template_sync, dict):
        lines.extend([
            "## " + _operator_text("Remnawave Subscription Templates", "Шаблоны подписок Remnawave"), "",
            f"- {_operator_text('Synchronization', 'Синхронизация')}: **{template_sync.get('mode')}**",
            f"- {_operator_text('Changed templates', 'Изменено шаблонов')}: {template_sync.get('changed_templates', 0)}",
            f"- {_operator_text('Panel changed', 'Panel изменена')}: {template_sync.get('panel_changed')}",
            "",
        ])
        if template_sync.get("error"):
            lines.extend([f"- {_operator_text('Error', 'Ошибка')}: {template_sync.get('error')}", ""])
    if result.get("template_sync_required") or result.get("mode") in {"PARTIAL", "RECOVERY_REQUIRED", "TEMPLATE_SYNC_FAILED"}:
        lines.extend([
            "## " + _operator_text("Template synchronization failed", "Ошибка синхронизации шаблонов"), "",
            _operator_text("The local source state remains in place. If this operation promoted a candidate, its rollback backup is retained.", "Локальное состояние источников сохранено. Если операция применила кандидата, его резервная копия для отката оставлена."),
            _operator_text("The Client Whitelist lifecycle status indicates whether the Panel state is known.", "Статус жизненного цикла Client Whitelist показывает, известно ли текущее состояние Panel."),
            _operator_text("Resolve the issue and run protection_manager.py client-update to reconcile it.", "Устрани проблему и запусти protection_manager.py client-update для синхронизации."), "",
        ])
    lines.extend([
        "## " + _operator_text("Safety boundary", "Граница безопасности"), "",
        _operator_text("Only an already-ACTIVE Client Whitelist is synchronized. An OFF lifecycle is never enabled implicitly.", "Синхронизируется только уже АКТИВНЫЙ Client Whitelist. Выключенный жизненный цикл никогда не включается автоматически."),
        _operator_text("Xray Server Guard and nftables are not changed by this updater.", "Этот механизм не изменяет Xray Server Guard и nftables."), "",
    ])
    return "\n".join(lines)


def persist(result: dict) -> None:
    atomic(RESULT, (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    atomic(REPORT, make_report(result).encode())


def _write_promotion_journal(index_path: Path, index: dict) -> None:
    atomic(
        index_path,
        (json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    )


def _safe_file_hash(path: Path) -> str | None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise UpdateError(f"promotion target is not a regular file: {path}")
    return file_sha256(path) if path.is_file() else None


def _durable_unlink(path: Path) -> None:
    target = Path(path).expanduser().absolute()
    directory_fd, directory_identity = _open_update_directory(target.parent, private=False)
    try:
        _assert_update_directory_identity(
            target.parent, directory_fd, directory_identity, private=False
        )
        before = _update_file_identity(directory_fd, target.name)
        if before is None:
            return
        if _update_file_identity(directory_fd, target.name) != before:
            raise UpdateError(f"promotion target changed before durable unlink: {target}")
        os.unlink(target.name, dir_fd=directory_fd)
        os.fsync(directory_fd)
        _assert_update_directory_identity(
            target.parent, directory_fd, directory_identity, private=False
        )
        if _update_file_identity(directory_fd, target.name) is not None:
            raise UpdateError(f"promotion target remained after durable unlink: {target}")
    finally:
        os.close(directory_fd)


def _restore_promotion_snapshot_under_locks(backup: Path, index: dict) -> None:
    """Restore a PREPARED/APPLYING local promotion using its durable journal."""
    if backup.is_symlink() or not backup.is_dir() or backup.parent != BACKUPS:
        raise UpdateError("promotion recovery backup directory is missing or unsafe")
    required = {
        "schema_version", "phase", "created_at", "files_existed",
        "previous_sha256", "previous_modes", "previous_checkout", "new_checkout",
        "previous_checkout_existed", "new_checkout_existed_before",
        "previous_checkout_moved", "new_checkout_installed",
        "previous_provider_id", "previous_commit", "new_provider_id", "new_commit",
        "promoted_sha256", "candidate_bundle_sha256", "candidate_artifact_sha256",
        "candidate_sidecar_sha256", "candidate_directory", "published_targets",
    }
    if (
        not isinstance(index, dict)
        or index.get("schema_version") != 5
        or not required.issubset(index)
    ):
        raise UpdateRecoveryRequired(f"promotion journal is invalid; inspect {backup / 'backup-index.json'}")

    targets = _rollback_targets(include_ipv6=True)
    existed = index["files_existed"]
    before_hashes = index["previous_sha256"]
    before_modes = index["previous_modes"]
    after_hashes = index["promoted_sha256"]
    if any(not isinstance(value, bool) for value in existed.values()) or set(existed) != set(targets):
        raise UpdateRecoveryRequired("promotion journal has an invalid previous-file map")
    if set(before_hashes) != set(targets) or set(before_modes) != set(targets) or set(after_hashes) != set(targets):
        raise UpdateRecoveryRequired("promotion journal file fingerprints do not match managed targets")

    for name, target in targets.items():
        current_hash = _safe_file_hash(target)
        previous_hash = before_hashes[name]
        promoted_hash = after_hashes[name]
        # Missing is not an implicit previous image. If the file existed
        # before promotion, an operator deletion is drift, not a rollback
        # instruction; only the exact before/after fingerprints are accepted.
        if current_hash not in {previous_hash, promoted_hash}:
            raise UpdateRecoveryRequired(
                f"active {name} is missing or has a third-party fingerprint; refusing automatic recovery"
            )
        if current_hash == previous_hash:
            continue
        if existed[name]:
            snapshot = backup / name
            fingerprint, raw = observe_file(
                "promotion-recovery-snapshot." + name,
                snapshot,
                max_bytes=BUNDLE_MAX_FILE_BYTES,
            )
            if (
                fingerprint.state != "present"
                or raw is None
                or fingerprint.sha256 != previous_hash
            ):
                raise UpdateRecoveryRequired(f"promotion recovery snapshot is invalid: {name}")
            mode = before_modes[name]
            if type(mode) is not int or mode < 0 or mode > 0o777:
                raise UpdateRecoveryRequired(f"promotion recovery mode is invalid: {name}")
            atomic(target, raw, mode)
        elif current_hash is not None:
            _durable_unlink(target)

    for name, target in targets.items():
        if _safe_file_hash(target) != before_hashes[name]:
            raise UpdateRecoveryRequired(f"previous {name} state could not be verified after recovery")

    previous_provider_file = backup / "provider.yaml"
    candidate_provider_file = backup / "candidate-provider.yaml"
    if previous_provider_file.is_symlink() or candidate_provider_file.is_symlink():
        raise UpdateRecoveryRequired("promotion recovery provider snapshot is unsafe")
    try:
        previous_provider, _ = load_provider_config(previous_provider_file)
        previous_id = previous_provider["provider_id"] if previous_provider else "v2fly"
        previous_manifest = load_source_manifest(provider_config_path=previous_provider_file)
        candidate_provider, _ = load_provider_config(candidate_provider_file)
        if candidate_provider is None:
            raise UpdateError("candidate provider snapshot is missing")
        candidate_manifest = load_source_manifest(provider_config_path=candidate_provider_file)
    except Exception as exc:
        raise UpdateRecoveryRequired(f"promotion recovery provider snapshots are invalid: {exc}") from exc
    if (
        previous_id != index["previous_provider_id"]
        or previous_manifest["dlc"]["commit"] != index["previous_commit"]
        or candidate_provider["provider_id"] != index["new_provider_id"]
        or candidate_manifest["dlc"]["commit"] != index["new_commit"]
    ):
        raise UpdateRecoveryRequired("promotion recovery provider identities do not match the journal")

    previous_checkout = checkout_path(
        previous_id,
        previous_manifest["dlc"]["commit"],
        state_dir=STATE,
    )
    new_checkout = checkout_path(
        candidate_provider["provider_id"],
        candidate_manifest["dlc"]["commit"],
        state_dir=STATE,
    )
    if (
        previous_checkout != Path(index["previous_checkout"]).expanduser().absolute()
        or new_checkout != Path(index["new_checkout"]).expanduser().absolute()
    ):
        raise UpdateRecoveryRequired("promotion recovery checkout paths do not match provider identities")

    previous_existed = index["previous_checkout_existed"]
    new_existed_before = index["new_checkout_existed_before"]
    if type(previous_existed) is not bool or type(new_existed_before) is not bool:
        raise UpdateRecoveryRequired("promotion journal checkout existence flags are invalid")

    previous_snapshot = backup / "previous-checkout"
    if previous_existed:
        if previous_snapshot.is_symlink() or not previous_snapshot.is_dir():
            raise UpdateRecoveryRequired("previous DLC checkout snapshot is missing or unsafe")
        verify_dlc_checkout(previous_snapshot, previous_manifest)
        if not previous_checkout.exists():
            previous_checkout.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copytree(previous_snapshot, previous_checkout, symlinks=True)
        verify_dlc_checkout(previous_checkout, previous_manifest)
    elif previous_checkout.exists():
        raise UpdateRecoveryRequired("an unexpected previous DLC checkout appeared during recovery")

    if new_checkout != previous_checkout and not new_existed_before and new_checkout.exists():
        verify_dlc_checkout(new_checkout, candidate_manifest)
        candidate_directory = Path(index["candidate_directory"]).expanduser().absolute()
        candidate_checkout = candidate_directory / "checkout"
        if candidate_directory.is_dir() and not candidate_directory.is_symlink() and not candidate_checkout.exists():
            _rename_directory_noreplace(new_checkout, candidate_checkout)
        else:
            shutil.rmtree(new_checkout)

    index["phase"] = "ROLLED_BACK"
    index["recovered_at"] = datetime.now(timezone.utc).isoformat()
    index.pop("recovery_error", None)
    _write_promotion_journal(backup / "backup-index.json", index)


def _reserve_backup_directory(timestamp: str | None = None) -> Path:
    """Atomically reserve a unique private backup directory under BACKUPS."""
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    parent_fd, parent_identity = _open_update_directory(BACKUPS, private=True)
    base = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}\.[0-9]{6}Z", base):
        os.close(parent_fd)
        raise UpdateError("backup reservation timestamp is invalid")
    try:
        for attempt in range(1000):
            name = base if attempt == 0 else f"{base}-{attempt:04d}"
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
            except FileExistsError:
                continue
            os.fsync(parent_fd)
            _assert_update_directory_identity(BACKUPS, parent_fd, parent_identity, private=True)
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o700
            ):
                raise UpdateError(f"reserved backup directory is unsafe: {BACKUPS / name}")
            return BACKUPS / name
        raise UpdateError("could not reserve a unique source-update backup directory")
    finally:
        os.close(parent_fd)


def _promote_under_resource_locks(
    candidate: Path,
    *,
    expected_old_checkout: Path,
    expected_new_checkout: Path,
    expected_candidate_provider_sha256: str,
    expected_candidate_bundle_sha256: str,
) -> dict:
    """Promote one sealed source bundle with a durable, recoverable journal."""
    bundle, bundle_files = _read_candidate_bundle(
        candidate,
        expected_bundle_sha256=expected_candidate_bundle_sha256,
    )
    if hashlib.sha256(bundle_files["provider.yaml"]).hexdigest() != expected_candidate_provider_sha256:
        raise UpdateError("pending provider candidate changed while acquiring promotion locks")
    source_inputs = bundle.get("active_source_inputs")
    if source_inputs is None:
        raise UpdateError(
            "pending candidate predates active-source input binding; discard it and prepare a fresh candidate"
        )
    _assert_active_source_inputs_match(source_inputs, locks_held=True)
    lifecycle_checkpoint = _verify_lifecycle_binding_under_resource_locks(bundle["panel_binding"])

    provider_file = candidate / "provider.yaml"
    checkout = candidate / "checkout"
    proposed = validate_provider_document(
        yaml.safe_load(bundle_files["provider.yaml"].decode("utf-8"))
    )
    active_manifest = load_source_manifest()
    active_provider, _ = load_provider_config()
    old_id = active_provider["provider_id"] if active_provider else "v2fly"
    new_manifest = load_source_manifest(
        provider_config_path=provider_file,
        provider_config_raw=bundle_files["provider.yaml"],
    )
    old_checkout = checkout_path(old_id, active_manifest["dlc"]["commit"], state_dir=STATE)
    new_checkout = checkout_path(proposed["provider_id"], new_manifest["dlc"]["commit"], state_dir=STATE)
    if old_checkout != expected_old_checkout or new_checkout != expected_new_checkout:
        raise UpdateError("active provider/checkout identity changed while acquiring the promotion locks")
    if (
        bundle["provider_id"] != proposed["provider_id"]
        or bundle["repository"] != new_manifest["dlc"]["repository"]
        or bundle["commit"] != new_manifest["dlc"]["commit"]
    ):
        raise UpdateError("sealed source bundle does not match the effective provider manifest")
    verify_dlc_checkout(checkout, new_manifest)

    backup = _reserve_backup_directory()
    targets = _rollback_targets(include_ipv6=True)
    existed: dict[str, bool] = {}
    previous_hashes: dict[str, str | None] = {}
    previous_modes: dict[str, int | None] = {}
    for name, target in targets.items():
        current_hash = _safe_file_hash(target)
        existed[name] = current_hash is not None
        previous_hashes[name] = current_hash
        previous_modes[name] = stat.S_IMODE(target.stat().st_mode) if current_hash is not None else None
        if current_hash is not None:
            copy_private(target, backup / name)

    previous_checkout_existed = old_checkout.exists()
    if previous_checkout_existed:
        if old_checkout.is_symlink() or not old_checkout.is_dir():
            raise UpdateError("active DLC checkout is not a safe directory")
        shutil.copytree(old_checkout, backup / "previous-checkout", symlinks=True)
        verify_dlc_checkout(backup / "previous-checkout", active_manifest)

    new_checkout_existed_before = new_checkout.exists()
    if new_checkout_existed_before and new_checkout != old_checkout:
        if new_checkout.is_symlink() or not new_checkout.is_dir():
            raise UpdateError("pre-existing candidate checkout path is unsafe")
        verify_dlc_checkout(new_checkout, new_manifest)

    candidate_manifest_fingerprint, candidate_manifest_raw = observe_file(
        "source-update-bundle-manifest",
        candidate / BUNDLE_MANIFEST_NAME,
        max_bytes=1024 * 1024,
    )
    if candidate_manifest_fingerprint.state != "present" or candidate_manifest_raw is None:
        raise UpdateError("sealed candidate manifest disappeared before backup")
    atomic(backup / BUNDLE_MANIFEST_NAME, candidate_manifest_raw)
    atomic(backup / "candidate-provider.yaml", bundle_files["provider.yaml"])

    index = {
        "schema_version": 5,
        "phase": "PREPARED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files_existed": existed,
        "previous_sha256": previous_hashes,
        "previous_modes": previous_modes,
        "previous_checkout": str(old_checkout),
        "new_checkout": str(new_checkout),
        "previous_checkout_existed": previous_checkout_existed,
        "new_checkout_existed_before": new_checkout_existed_before,
        "previous_checkout_moved": False,
        "new_checkout_installed": False,
        "previous_provider_id": old_id,
        "previous_commit": active_manifest["dlc"]["commit"],
        "new_provider_id": proposed["provider_id"],
        "new_commit": new_manifest["dlc"]["commit"],
        "promoted_sha256": dict(bundle["files"]),
        "candidate_bundle_sha256": bundle["bundle_sha256"],
        "candidate_artifact_sha256": bundle["files"]["client-whitelist.txt"],
        "candidate_sidecar_sha256": bundle["files"]["client-whitelist.txt.manifest.json"],
        "panel_binding": bundle["panel_binding"],
        "panel_lifecycle_baseline_sha256": lifecycle_checkpoint["baseline_sha256"],
        "candidate_directory": str(candidate),
        "published_targets": [],
    }
    index_path = backup / "backup-index.json"
    try:
        # The recovery record is durable before the first active-state change.
        _write_promotion_journal(index_path, index)
        index["phase"] = "APPLYING"
        _write_promotion_journal(index_path, index)

        if not new_checkout_existed_before:
            new_checkout.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            _rename_directory_noreplace(checkout, new_checkout)
            index["new_checkout_installed"] = True
            _write_promotion_journal(index_path, index)

        for name, target, mode in (
            ("provider.yaml", DEFAULT_PROVIDER_FILE, 0o600),
            ("ru.zone", ZONE, 0o644),
            ("ru6.zone", IPV6_ZONE, 0o644),
            ("client-whitelist.txt", GENERATED, 0o600),
            ("client-whitelist.txt.manifest.json", Path(str(GENERATED) + ".manifest.json"), 0o600),
        ):
            atomic(target, bundle_files[name], mode)
            fingerprint, raw = observe_file(
                "source-update-published." + name,
                target,
                max_bytes=BUNDLE_MAX_FILE_BYTES,
            )
            if (
                fingerprint.state != "present"
                or raw is None
                or fingerprint.sha256 != bundle["files"][name]
            ):
                raise UpdateError(f"published source bundle read-back mismatch: {name}")
            index["published_targets"].append(name)
            _write_promotion_journal(index_path, index)

        active = load_source_manifest()
        verify_dlc_checkout(new_checkout, active)
        load_ru_zone(ZONE)
        load_ru_ipv6_zone(IPV6_ZONE)
        load_generated_expansion(
            GENERATED,
            expected_artifact_sha256=bundle["files"]["client-whitelist.txt"],
            expected_sidecar_sha256=bundle["files"]["client-whitelist.txt.manifest.json"],
            enforce_current_sources=False,
        )
        index["phase"] = "LOCAL_COMMITTED_PANEL_PENDING"
        index["local_committed_at"] = datetime.now(timezone.utc).isoformat()
        _write_promotion_journal(index_path, index)
    except Exception as exc:
        try:
            if index_path.is_file() and not index_path.is_symlink():
                _restore_promotion_snapshot_under_locks(backup, index)
            else:
                raise UpdateError("promotion journal was not durably created")
        except Exception as rollback_exc:
            try:
                index["phase"] = "LOCAL_RECOVERY_REQUIRED"
                index["recovery_error"] = str(rollback_exc)
                _write_promotion_journal(index_path, index)
            except Exception:
                pass
            raise UpdateRecoveryRequired(
                f"promotion failed ({exc}); recovery failed ({rollback_exc}); backup: {backup}"
            ) from exc
        raise UpdateError(f"promotion failed; previous local state was restored: {exc}") from exc

    return {
        "backup": str(backup),
        "checkout": str(new_checkout),
        "candidate_bundle_sha256": bundle["bundle_sha256"],
        "candidate_artifact_sha256": bundle["files"]["client-whitelist.txt"],
        "candidate_sidecar_sha256": bundle["files"]["client-whitelist.txt.manifest.json"],
    }


def promote(candidate: Path) -> dict:
    """Promote local source resources under the same ordered lease as Client Whitelist apply."""
    candidate = Path(candidate).expanduser().absolute()
    bundle, bundle_files = _read_candidate_bundle(candidate)
    _verify_source_candidate_panel_binding(candidate, bundle)
    provider_file = candidate / "provider.yaml"
    proposed = validate_provider_document(
        yaml.safe_load(bundle_files["provider.yaml"].decode("utf-8"))
    )
    active_manifest = load_source_manifest()
    active_provider, _ = load_provider_config()
    old_id = active_provider["provider_id"] if active_provider else "v2fly"
    new_manifest = load_source_manifest(
        provider_config_path=provider_file,
        provider_config_raw=bundle_files["provider.yaml"],
    )
    old_checkout = checkout_path(old_id, active_manifest["dlc"]["commit"], state_dir=STATE)
    new_checkout = checkout_path(proposed["provider_id"], new_manifest["dlc"]["commit"], state_dir=STATE)
    lock_paths = _managed_resource_lock_paths(old_checkout, new_checkout)
    with ordered_lock_lease(lock_paths):
        return _promote_under_resource_locks(
            candidate,
            expected_old_checkout=old_checkout,
            expected_new_checkout=new_checkout,
            expected_candidate_provider_sha256=bundle["files"]["provider.yaml"],
            expected_candidate_bundle_sha256=bundle["bundle_sha256"],
        )


def _active_whitelist_pair_hashes() -> tuple[str, str]:
    artifact_fingerprint, artifact_raw = observe_file(
        "source-update-active-artifact",
        GENERATED,
        max_bytes=BUNDLE_MAX_FILE_BYTES,
    )
    sidecar_path = Path(str(GENERATED) + ".manifest.json")
    sidecar_fingerprint, sidecar_raw = observe_file(
        "source-update-active-sidecar",
        sidecar_path,
        max_bytes=BUNDLE_MAX_FILE_BYTES,
    )
    if (
        artifact_fingerprint.state != "present"
        or artifact_raw is None
        or sidecar_fingerprint.state != "present"
        or sidecar_raw is None
        or not artifact_fingerprint.sha256
        or not sidecar_fingerprint.sha256
    ):
        raise UpdateError("active Client Whitelist artifact/provenance pair is incomplete")
    return artifact_fingerprint.sha256, sidecar_fingerprint.sha256


def synchronize_active_client_templates(
    *,
    expected_artifact_sha256: str | None = None,
    expected_sidecar_sha256: str | None = None,
    panel_binding: dict | None = None,
) -> dict:
    """Sync only the exact promoted artifact pair through the active lifecycle."""
    from routing import client_protection, client_whitelist_lifecycle

    try:
        active_artifact_sha256, active_sidecar_sha256 = _active_whitelist_pair_hashes()
        expected_artifact_sha256 = expected_artifact_sha256 or active_artifact_sha256
        expected_sidecar_sha256 = expected_sidecar_sha256 or active_sidecar_sha256
        if (
            active_artifact_sha256 != expected_artifact_sha256
            or active_sidecar_sha256 != expected_sidecar_sha256
        ):
            raise UpdateError("active Client Whitelist artifact pair no longer matches the promoted candidate")
        lifecycle_status = client_whitelist_lifecycle.status().get("status", "UNKNOWN")
        if panel_binding is not None:
            lifecycle_path = Path(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
            lifecycle_fp, _ = observe_file(
                "source-update-lifecycle-state",
                lifecycle_path,
                max_bytes=1024 * 1024,
            )
            current_lifecycle_sha = lifecycle_fp.sha256 if lifecycle_fp.state == "present" else None
            if (
                lifecycle_status != panel_binding.get("lifecycle_status")
                or current_lifecycle_sha != panel_binding.get("lifecycle_state_sha256")
            ):
                raise UpdateError("Client Whitelist lifecycle state no longer matches the sealed source candidate")
        if lifecycle_status == "OFF":
            return {
                "mode": "SKIPPED_INACTIVE",
                "status": "OFF",
                "changed_templates": 0,
                "panel_changed": False,
                "candidate_artifact_sha256": expected_artifact_sha256,
                "candidate_sidecar_sha256": expected_sidecar_sha256,
                "plan_sha256": None,
                "delivery_fingerprint": None,
                "lifecycle_state_sha256": panel_binding.get("lifecycle_state_sha256") if panel_binding else None,
            }
        if lifecycle_status != "ACTIVE":
            return {
                "mode": "FAILED",
                "status": lifecycle_status,
                "error": "Client Whitelist lifecycle is not ACTIVE; Panel synchronization was not attempted.",
                "panel_changed": None,
                "candidate_artifact_sha256": expected_artifact_sha256,
                "candidate_sidecar_sha256": expected_sidecar_sha256,
            }
        sync_result = client_protection.sync_active_client_whitelist(
            GENERATED,
            expected_plan_fingerprint=(
                panel_binding.get("plan_sha256") if panel_binding else None
            ),
            expected_delivery_fingerprint=(
                panel_binding.get("delivery_fingerprint") if panel_binding else None
            ),
            expected_lifecycle_state_sha256=(
                panel_binding.get("lifecycle_state_sha256") if panel_binding else None
            ),
            expected_candidate_artifact_sha256=expected_artifact_sha256,
            expected_candidate_sidecar_sha256=expected_sidecar_sha256,
            enforce_current_sources=False,
        )
        if not isinstance(sync_result, dict):
            raise UpdateError("Client Whitelist lifecycle returned an invalid synchronization result")
        sync_result["candidate_artifact_sha256"] = expected_artifact_sha256
        sync_result["candidate_sidecar_sha256"] = expected_sidecar_sha256
        if panel_binding is not None:
            sync_result["plan_sha256"] = panel_binding.get("plan_sha256")
            sync_result["delivery_fingerprint"] = panel_binding.get("delivery_fingerprint")
            sync_result["lifecycle_state_sha256"] = panel_binding.get("lifecycle_state_sha256")
        return sync_result
    except Exception as exc:
        try:
            lifecycle_state = client_whitelist_lifecycle.status().get("status", "UNKNOWN")
        except Exception:
            lifecycle_state = "UNKNOWN"
        return {
            "mode": "FAILED",
            "status": lifecycle_state,
            "error": str(exc),
            "panel_changed": False if lifecycle_state == "ACTIVE" else None,
        }


def _read_promotion_index(backup: Path) -> dict:
    index_path = backup / "backup-index.json"
    if (
        backup.is_symlink()
        or not backup.is_dir()
        or backup.parent != BACKUPS
        or index_path.is_symlink()
        or not index_path.is_file()
    ):
        raise UpdateRecoveryRequired(f"unsafe source-promotion journal: {backup}")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateRecoveryRequired(f"cannot read source-promotion journal {index_path}: {exc}") from exc
    if not isinstance(index, dict):
        raise UpdateRecoveryRequired(f"source-promotion journal is not an object: {index_path}")
    return index


def _write_index_phase(backup: Path, index: dict, phase: str, **fields: Any) -> None:
    if backup.is_symlink() or backup.parent != BACKUPS or not backup.is_dir():
        raise UpdateRecoveryRequired("source-promotion journal path is unsafe")
    index.update(fields)
    index["phase"] = phase
    index["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_promotion_journal(backup / "backup-index.json", index)


def _promotion_lock_paths(index: dict) -> tuple[Path, Path]:
    previous_id = index.get("previous_provider_id")
    previous_commit = index.get("previous_commit")
    new_id = index.get("new_provider_id")
    new_commit = index.get("new_commit")
    if (
        not isinstance(previous_id, str)
        or not isinstance(previous_commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}", previous_commit)
        or not isinstance(new_id, str)
        or not isinstance(new_commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}", new_commit)
    ):
        raise UpdateRecoveryRequired("source-promotion journal provider identity is invalid")
    return (
        checkout_path(previous_id, previous_commit, state_dir=STATE),
        checkout_path(new_id, new_commit, state_dir=STATE),
    )


def _mark_promotion_panel_result(result: dict, sync: dict) -> None:
    backup_value = result.get("backup")
    if not isinstance(backup_value, str) or not backup_value:
        return
    backup = Path(backup_value).expanduser().absolute()
    if backup.parent != BACKUPS:
        raise UpdateRecoveryRequired("promotion backup reference is outside the managed backup directory")
    index = _read_promotion_index(backup)
    for result_key, index_key in (
        ("candidate_bundle_sha256", "candidate_bundle_sha256"),
        ("candidate_artifact_sha256", "candidate_artifact_sha256"),
        ("candidate_sidecar_sha256", "candidate_sidecar_sha256"),
        ("panel_binding", "panel_binding"),
    ):
        expected = index.get(index_key)
        actual = result.get(result_key)
        if expected is not None and actual != expected:
            raise UpdateRecoveryRequired("Panel result is not bound to the committed source candidate")
    mode = sync.get("mode")
    lifecycle_status = sync.get("status")
    panel_binding = index.get("panel_binding")
    if (
        isinstance(panel_binding, dict)
        and panel_binding.get("lifecycle_status") == "ACTIVE"
        and mode == "SYNCHRONIZED"
        and (
            sync.get("plan_sha256") != panel_binding.get("plan_sha256")
            or sync.get("delivery_fingerprint") != panel_binding.get("delivery_fingerprint")
            or sync.get("lifecycle_state_sha256") != panel_binding.get("lifecycle_state_sha256")
        )
    ):
        raise UpdateRecoveryRequired("Panel synchronization did not confirm the sealed candidate plan")
    if mode in {"SYNCHRONIZED", "SKIPPED_INACTIVE"}:
        _write_index_phase(
            backup,
            index,
            "COMMITTED",
            panel_result={
                "mode": mode,
                "status": lifecycle_status,
                "panel_changed": sync.get("panel_changed"),
                "changed_templates": sync.get("changed_templates", 0),
                "delivery_fingerprint": sync.get("delivery_fingerprint"),
                "plan_sha256": sync.get("plan_sha256"),
            },
        )
        return
    if lifecycle_status in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED", "UNKNOWN"} or sync.get("panel_changed") is None:
        _write_index_phase(
            backup,
            index,
            "PANEL_RECOVERY_REQUIRED",
            panel_error=str(sync.get("error") or sync.get("mode") or "Panel synchronization outcome is uncertain"),
        )
        return
    _write_index_phase(
        backup,
        index,
        "PANEL_SYNC_FAILED",
        panel_error=str(sync.get("error") or sync.get("mode") or "Panel synchronization was not completed"),
    )


def recover_incomplete_promotions(failure_hook=None) -> dict:
    """Recover local crash journals and reconcile exact pending Panel generations.

    The caller must hold the updater admission lease. Local recovery is performed
    under the ordered resource lease. Panel lifecycle work is deliberately run
    after releasing that lease because its action/lifecycle path acquires the same
    resource locks itself. The lease is reacquired and the full sealed bundle is
    revalidated before the journal may be marked COMMITTED.
    """
    if BACKUPS.is_symlink():
        raise UpdateRecoveryRequired("source-update backup directory must not be a symlink")
    if not BACKUPS.exists():
        return {"mode": "NO_PENDING_RECOVERY", "recovered": []}
    if not BACKUPS.is_dir():
        raise UpdateRecoveryRequired("source-update backup path is not a directory")

    recovered: list[dict[str, Any]] = []
    entries = sorted(
        (
            item for item in BACKUPS.iterdir()
            if item.is_dir() and not item.is_symlink()
            and (item / "backup-index.json").is_file()
            and not (item / "backup-index.json").is_symlink()
        ),
        key=lambda item: item.name,
    )
    for backup in entries:
        index = _read_promotion_index(backup)
        rollback_journal = _rollback_journal_path(backup)
        if rollback_journal.is_symlink():
            raise UpdateRecoveryRequired(f"manual rollback journal is symlinked: {rollback_journal}")
        if rollback_journal.is_file():
            old_checkout, new_checkout = _promotion_lock_paths(index)
            with ordered_lock_lease(_managed_resource_lock_paths(old_checkout, new_checkout)):
                latest = _read_promotion_index(backup)
                result = _resume_manual_rollback_under_resource_locks(
                    backup, latest, failure_hook
                )
            if result.get("recovered"):
                recovered.append({"backup": str(backup), "phase": "ROLLBACK_COMPLETED"})
            continue
        if index.get("schema_version") != 5:
            continue
        phase = index.get("phase")
        if phase in {
            "ROLLBACK_PREPARED", "ROLLBACK_APPLYING",
            "ROLLBACK_RECOVERY_REQUIRED", "ROLLBACK_COMPLETED",
        }:
            raise UpdateRecoveryRequired(
                f"manual rollback phase has no durable rollback journal; inspect {backup}"
            )
        if phase in {"COMMITTED", "ROLLED_BACK"}:
            continue
        old_checkout, new_checkout = _promotion_lock_paths(index)

        with ordered_lock_lease(_managed_resource_lock_paths(old_checkout, new_checkout)):
            index = _read_promotion_index(backup)
            phase = index.get("phase")
            if phase in {"COMMITTED", "ROLLED_BACK"}:
                continue
            if phase in {"PREPARED", "APPLYING", "LOCAL_RECOVERY_REQUIRED"}:
                try:
                    _restore_promotion_snapshot_under_locks(backup, index)
                except Exception as exc:
                    try:
                        _write_index_phase(
                            backup,
                            index,
                            "LOCAL_RECOVERY_REQUIRED",
                            recovery_error=str(exc),
                        )
                    except Exception:
                        pass
                    raise UpdateRecoveryRequired(
                        f"source promotion recovery is incomplete; inspect {backup}"
                    ) from exc
                recovered.append({"backup": str(backup), "phase": "ROLLED_BACK"})
                continue

            if phase not in {"LOCAL_COMMITTED_PANEL_PENDING", "PANEL_SYNC_FAILED", "PANEL_RECOVERY_REQUIRED"}:
                raise UpdateRecoveryRequired(f"unsupported source-promotion journal phase {phase!r}: {backup}")

            try:
                _verify_panel_recovery_bundle(backup, index, new_checkout)
                lifecycle_before = _verify_lifecycle_checkpoint_for_recovery_under_resource_locks(
                    index["panel_binding"],
                    index,
                )
                recovery_phase = phase
                recovery_baseline_present = "panel_lifecycle_baseline_sha256" in index
                recovery_baseline_sha256 = index.get("panel_lifecycle_baseline_sha256")
            except Exception as exc:
                try:
                    _write_index_phase(
                        backup,
                        index,
                        "PANEL_RECOVERY_REQUIRED",
                        recovery_error=str(exc),
                    )
                except Exception:
                    pass
                raise UpdateRecoveryRequired(
                    f"sealed source candidate failed recovery verification; Panel sync was not attempted; inspect {backup}"
                ) from exc

        # Do not hold the updater's full resource set here. The Client Whitelist
        # action registry and lifecycle manager acquire overlapping locks as part
        # of their own validated transaction; nesting those flocks deadlocks.
        already_synced = lifecycle_before.get("checkpoint") == "POST_SYNC"
        if already_synced:
            # Read-only Panel verification is sufficient to finalize a durable
            # ACTIVE checkpoint. Do not retry the mutating lifecycle transaction.
            try:
                from routing import client_whitelist_lifecycle

                readback = client_whitelist_lifecycle.preview_disable()
                if (
                    readback.get("status") != "READY"
                    or readback.get("state_sha256") != lifecycle_before.get("state_record_sha256")
                ):
                    raise UpdateRecoveryRequired(
                        "post-sync ACTIVE checkpoint does not match the live Panel template read-back"
                    )
                sync = {
                    "mode": "SYNCHRONIZED",
                    "status": "ACTIVE",
                    # This recovery invocation performs only a read-only Panel
                    # verification; the prior mutation is evidenced by the
                    # durable ACTIVE checkpoint and live template read-back.
                    "panel_changed": False,
                    "changed_templates": 0,
                    "plan_sha256": index["panel_binding"].get("plan_sha256"),
                    "delivery_fingerprint": index["panel_binding"].get("delivery_fingerprint"),
                    # Preserve the original pre-sync binding in the journal result.
                    "lifecycle_state_sha256": index["panel_binding"].get("lifecycle_state_sha256"),
                    "reconciled_existing_checkpoint": True,
                }
            except Exception as exc:
                sync = {
                    "mode": "FAILED",
                    "status": "UNKNOWN",
                    "panel_changed": None,
                    "error": str(exc),
                    "reconciled_existing_checkpoint": True,
                }
        else:
            try:
                sync = synchronize_active_client_templates(
                    expected_artifact_sha256=index.get("candidate_artifact_sha256"),
                    expected_sidecar_sha256=index.get("candidate_sidecar_sha256"),
                    panel_binding=index.get("panel_binding"),
                )
            except Exception as exc:
                sync = {
                    "mode": "FAILED",
                    "status": "UNKNOWN",
                    "panel_changed": None,
                    "error": str(exc),
                }

        with ordered_lock_lease(_managed_resource_lock_paths(old_checkout, new_checkout)):
            latest = _read_promotion_index(backup)
            latest_baseline_present = "panel_lifecycle_baseline_sha256" in latest
            if (
                latest.get("phase") != recovery_phase
                or latest.get("candidate_bundle_sha256") != index.get("candidate_bundle_sha256")
                or latest.get("panel_binding") != index.get("panel_binding")
                or latest_baseline_present != recovery_baseline_present
                or (
                    recovery_baseline_present
                    and latest.get("panel_lifecycle_baseline_sha256") != recovery_baseline_sha256
                )
            ):
                raise UpdateRecoveryRequired(
                    f"source promotion journal changed while Panel synchronization was running; inspect {backup}"
                )
            try:
                _verify_panel_recovery_bundle(backup, latest, new_checkout)
                lifecycle_after = _verify_lifecycle_after_panel_sync_under_resource_locks(
                    latest["panel_binding"],
                    lifecycle_before,
                    latest,
                )
            except Exception as exc:
                try:
                    _write_index_phase(
                        backup,
                        latest,
                        "PANEL_RECOVERY_REQUIRED",
                        recovery_error=str(exc),
                    )
                except Exception:
                    pass
                raise UpdateRecoveryRequired(
                    f"source candidate or lifecycle changed during Panel synchronization; inspect {backup}"
                ) from exc

            if sync.get("mode") in {"SYNCHRONIZED", "SKIPPED_INACTIVE"}:
                panel_binding = latest.get("panel_binding", {})
                if (
                    (panel_binding.get("lifecycle_status") == "ACTIVE" and lifecycle_after != "UPDATED")
                    or (panel_binding.get("lifecycle_status") == "OFF" and lifecycle_after != "UNCHANGED")
                ):
                    _write_index_phase(
                        backup,
                        latest,
                        "PANEL_RECOVERY_REQUIRED",
                        recovery_error="Panel reported success without the expected durable lifecycle checkpoint",
                    )
                    raise UpdateRecoveryRequired(
                        f"Panel reported success without the expected durable lifecycle checkpoint; inspect {backup}"
                    )
                if (
                    panel_binding.get("lifecycle_status") == "ACTIVE"
                    and sync.get("mode") == "SYNCHRONIZED"
                    and (
                        sync.get("plan_sha256") != panel_binding.get("plan_sha256")
                        or sync.get("delivery_fingerprint") != panel_binding.get("delivery_fingerprint")
                        or sync.get("lifecycle_state_sha256") != panel_binding.get("lifecycle_state_sha256")
                    )
                ):
                    _write_index_phase(
                        backup,
                        latest,
                        "PANEL_RECOVERY_REQUIRED",
                        recovery_error="Panel result does not match the original sealed plan binding",
                    )
                    raise UpdateRecoveryRequired(
                        f"Panel result does not match the original sealed plan binding; inspect {backup}"
                    )
                _write_index_phase(
                    backup,
                    latest,
                    "COMMITTED",
                    panel_result={
                        "mode": sync.get("mode"),
                        "status": sync.get("status"),
                        "panel_changed": sync.get("panel_changed"),
                        "changed_templates": sync.get("changed_templates", 0),
                        "delivery_fingerprint": sync.get("delivery_fingerprint"),
                        "plan_sha256": sync.get("plan_sha256"),
                        "reconciled_existing_checkpoint": sync.get("reconciled_existing_checkpoint") is True,
                    },
                )
                recovered.append({"backup": str(backup), "phase": "COMMITTED"})
                continue

            known_failure = (
                sync.get("status") == "ACTIVE"
                and sync.get("panel_changed") is False
                and lifecycle_after == "UNCHANGED"
            )
            next_phase = "PANEL_SYNC_FAILED" if known_failure else "PANEL_RECOVERY_REQUIRED"
            _write_index_phase(
                backup,
                latest,
                next_phase,
                panel_error=str(sync.get("error") or sync.get("mode") or "Panel synchronization failed"),
            )
            if known_failure:
                raise UpdatePartialRequired(
                    f"local source promotion is committed but Client Whitelist Panel synchronization is pending; inspect {backup}"
                )
            raise UpdateRecoveryRequired(
                f"source promotion Panel outcome is uncertain; inspect lifecycle state and {backup}"
            )

    return {"mode": "RECOVERY_COMPLETED", "recovered": recovered}


def attach_template_sync(result: dict) -> dict:
    """Bind the Panel lifecycle operation to the exact source-bundle artifact bytes."""
    from routing import client_whitelist_lifecycle

    source_mode = result.get("mode")
    bundle_sha256 = result.get("candidate_bundle_sha256")
    artifact_sha256 = result.get("candidate_artifact_sha256")
    sidecar_sha256 = result.get("candidate_sidecar_sha256")
    panel_binding = result.get("panel_binding")
    sync = synchronize_active_client_templates(
        expected_artifact_sha256=artifact_sha256,
        expected_sidecar_sha256=sidecar_sha256,
        panel_binding=panel_binding,
    )
    if artifact_sha256 is None:
        artifact_sha256 = sync.get("candidate_artifact_sha256")
    if sidecar_sha256 is None:
        sidecar_sha256 = sync.get("candidate_sidecar_sha256")
    if bundle_sha256:
        sync["candidate_bundle_sha256"] = bundle_sha256
    if artifact_sha256:
        sync["candidate_artifact_sha256"] = artifact_sha256
        result["candidate_artifact_sha256"] = artifact_sha256
    if sidecar_sha256:
        sync["candidate_sidecar_sha256"] = sidecar_sha256
        result["candidate_sidecar_sha256"] = sidecar_sha256
    if bundle_sha256:
        result["candidate_bundle_sha256"] = bundle_sha256
    result["template_sync"] = sync
    if sync.get("mode") == "FAILED":
        result["source_update_mode"] = source_mode
        result["template_sync_required"] = True
        result["follow_up"] = (
            "Resolve the reported Client Whitelist/lifecycle issue, then run "
            "protection_manager.py client-update to reconcile templates."
        )
        if (
            sync.get("status") in {"APPLYING", "DISABLING", "RECOVERY_REQUIRED", "UNKNOWN"}
            or sync.get("panel_changed") is None
        ):
            result["mode"] = "RECOVERY_REQUIRED"
            result["status"] = "RECOVERY_REQUIRED"
            result["recovery_reference"] = str(client_whitelist_lifecycle.DEFAULT_STATE_FILE)
        else:
            result["mode"] = "PARTIAL"
            result["status"] = "PARTIAL"
        result["panel_changed"] = sync.get("panel_changed")
    else:
        result["panel_changed"] = bool(sync.get("panel_changed"))

    if result.get("backup") and result.get("candidate_bundle_sha256"):
        try:
            _mark_promotion_panel_result(result, sync)
        except Exception as exc:
            result["mode"] = "RECOVERY_REQUIRED"
            result["status"] = "RECOVERY_REQUIRED"
            result["panel_changed"] = None
            result["recovery_reference"] = str(result.get("backup"))
            result["journal_error"] = str(exc)
    return result


def run_update(scheduled: bool = False) -> dict:
    if os.geteuid() != 0:
        raise UpdateError("run as root")
    # Admission is acquired before config or Ownership state is observed.
    # It remains held through source I/O, promotion, recovery, Panel sync and
    # final status publication, so Disable waits for every admitted run.
    with state_lock():
        settings = read_config()
        if scheduled and not settings["enabled"]:
            return {"mode": "SKIPPED_DISABLED", "panel_changed": False, "firewall_changed": False}
        source_input_baseline, source_input_snapshot = _capture_active_source_inputs()
        if scheduled:
            from ownership.store import OwnershipLedgerStore
            specs = _systemd_unit_specs(settings["schedule"])
            store = OwnershipLedgerStore(STATE / "ownership")
            SystemdUnitLifecycle(store, systemd_dir=SYSTEMD).verify_active(specs)
        # Read the scheduler flag only after admission. A scheduled process
        # that waited behind Disable must observe the committed disabled state,
        # not a stale enabled=True value captured before acquiring this lock.
        settings = read_config()
        if scheduled and not settings["enabled"]:
            return {"mode": "SKIPPED_DISABLED", "panel_changed": False, "firewall_changed": False}
        recover_incomplete_promotions()
        if PENDING.exists():
            result = {"mode": "REVIEW_ALREADY_PENDING", "pending_candidate": str(PENDING),
                      "panel_changed": False, "firewall_changed": False}
            persist(result)
            return result
        checked = datetime.now(timezone.utc).isoformat()
        provider, base = _load_active_source_snapshot(source_input_snapshot)
        _assert_active_source_inputs_match(source_input_baseline)
        pin = provider or {
            "provider_id": "v2fly", "repository": base["dlc"]["repository"],
            "ref": "HEAD", "commit": base["dlc"]["commit"], "tags": base["dlc"]["tags"],
        }
        if pin["provider_id"] == "v2fly":
            ref, commit = remote_head(pin["repository"])
        else:
            ref, commit = pin["ref"], resolve_remote_commit(pin["repository"], pin["ref"])

        routing_dir = STATE / "routing"
        routing_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix=".routing-refresh-", dir=routing_dir) as temp:
            temp = Path(temp)
            repo = temp / "checkout"
            data = clone(pin["repository"], commit, repo)
            zone = temp / "ru.zone"
            zone_info = download_zone(zone, base["validation"]["minimum_ru_zone_records"])
            ipv6_zone = temp / "ru6.zone"
            ipv6_zone_info = download_ipv6_zone(ipv6_zone)
            provider_doc = {
                "schema_version": 1, "provider_id": pin["provider_id"],
                "repository": pin["repository"], "ref": ref, "commit": commit,
                "tags": list(pin["tags"]),
            }
            provider_file = temp / "provider.yaml"
            write_provider_config(provider_doc, path=provider_file)
            manifest = _load_candidate_source_manifest(provider_file, source_input_snapshot)
            expanded = expand_verified_source(manifest, repo, zone)
            output = temp / "client-whitelist.txt"
            digest = write_expansion(output, expanded, expected_manifest=manifest)
            diff = compare(expanded)
            previous_ru_sha = None
            previous_ru6_sha = None
            try:
                previous_ru_sha = load_ru_zone(ZONE).sha256
            except Exception:
                pass
            try:
                previous_ru6_sha = load_ru_ipv6_zone(IPV6_ZONE).sha256
            except Exception:
                pass
            if (diff["baseline_available"] and base["dlc"]["commit"] == commit
                    and previous_ru_sha == zone_info["sha256"]
                    and previous_ru6_sha == ipv6_zone_info["sha256"]):
                _assert_active_source_inputs_match(source_input_baseline)
                result = {
                    "mode": "NO_CHANGE", "checked_at": checked, "commit": commit,
                    "generated_sha256": digest, "ru_zone": zone_info,
                    "ru6_zone": ipv6_zone_info,
                    "panel_changed": False, "firewall_changed": False,
                }
                persist(result)
                return result

            candidate = temp / "candidate"
            candidate.mkdir(mode=0o700)
            for source, name in (
                (provider_file, "provider.yaml"), (zone, "ru.zone"),
                (ipv6_zone, "ru6.zone"),
                (output, "client-whitelist.txt"),
                (Path(str(output) + ".manifest.json"), "client-whitelist.txt.manifest.json"),
            ):
                copy_private(source, candidate / name)
            shutil.copytree(repo, candidate / "checkout", symlinks=True)
            panel_binding = _preview_source_candidate_panel(candidate)
            _assert_active_source_inputs_match(source_input_baseline)
            bundle = _seal_candidate_bundle(
                candidate,
                checked_at=checked,
                provider_id=pin["provider_id"],
                repository=pin["repository"],
                ref=ref,
                commit=commit,
                panel_binding=panel_binding,
                active_source_inputs=source_input_baseline,
            )
            result = {
                "mode": "REVIEW_REQUIRED" if diff["review_required"] else "PREPARED",
                "checked_at": checked, "provider_id": pin["provider_id"],
                "repository": pin["repository"], "ref": ref,
                "previous_commit": base["dlc"]["commit"], "candidate_commit": commit,
                "previous_ru_zone_sha256": previous_ru_sha,
                "candidate_ru_zone_sha256": zone_info["sha256"],
                "previous_ru6_zone_sha256": previous_ru6_sha,
                "candidate_ru6_zone_sha256": ipv6_zone_info["sha256"],
                "generated_sha256": digest, "ru_zone": zone_info,
                "ru6_zone": ipv6_zone_info, "diff": diff,
                "candidate_bundle_sha256": bundle["bundle_sha256"],
                "candidate_artifact_sha256": bundle["files"]["client-whitelist.txt"],
                "candidate_sidecar_sha256": bundle["files"]["client-whitelist.txt.manifest.json"],
                "panel_binding": bundle["panel_binding"],
                "panel_changed": False, "firewall_changed": False,
            }
            atomic(candidate / "report.json", (json.dumps(result, indent=2) + "\n").encode())
            durable_fs.ensure_directory(PENDING.parent, 0o700)
            durable_fs.publish_directory(candidate, PENDING)

        if result["mode"] == "REVIEW_REQUIRED":
            result["pending_candidate"] = str(PENDING)
            persist(result)
            return result
        _verify_source_candidate_panel_binding(PENDING, bundle)
        promoted = promote(PENDING)
        result["mode"] = "PREPARED"
        result["promoted_at"] = datetime.now(timezone.utc).isoformat()
        result["backup"] = promoted["backup"]
        result["candidate_bundle_sha256"] = promoted["candidate_bundle_sha256"]
        result["candidate_artifact_sha256"] = promoted["candidate_artifact_sha256"]
        result["candidate_sidecar_sha256"] = promoted["candidate_sidecar_sha256"]
        shutil.rmtree(PENDING)
        result = attach_template_sync(result)
        persist(result)
        return result


def _rollback_targets(include_ipv6: bool = True) -> dict[str, Path]:
    targets = {
        "provider.yaml": DEFAULT_PROVIDER_FILE,
        "ru.zone": ZONE,
        "client-whitelist.txt": GENERATED,
        "client-whitelist.txt.manifest.json": Path(str(GENERATED) + ".manifest.json"),
    }
    if include_ipv6:
        targets["ru6.zone"] = IPV6_ZONE
    return targets


def _checked_backup_path(value: str, provider_id: str, commit: str) -> Path:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9-]{1,48}", provider_id):
        raise UpdateError("backup contains an invalid checkout identity")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise UpdateError("backup contains an invalid checkout commit")
    expected = checkout_path(provider_id, commit, state_dir=STATE)
    if value != str(expected) or expected.is_symlink():
        raise UpdateError("backup checkout path does not match its provider/commit")
    return expected




def _rollback_journal_path(backup: Path) -> Path:
    return backup / "rollback-journal.json"


def _write_rollback_journal(backup: Path, journal: dict) -> None:
    journal["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_promotion_journal(
        _rollback_journal_path(backup),
        journal,
    )


def _read_rollback_journal(backup: Path, index: dict) -> dict:
    journal_path = _rollback_journal_path(backup)
    if journal_path.is_symlink() or not journal_path.is_file():
        raise UpdateRecoveryRequired(f"manual rollback journal is missing or unsafe: {journal_path}")
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateRecoveryRequired(f"cannot read manual rollback journal {journal_path}: {exc}") from exc
    required = {
        "schema_version", "kind", "transaction_id", "backup_name",
        "backup_schema_version", "previous_commit", "new_commit",
        "previous_checkout", "new_checkout", "previous_checkout_moved",
        "snapshot_dir", "checkout", "targets", "phase", "created_at",
    }
    optional = {"updated_at", "last_error", "completed_at"}
    if (
        not isinstance(journal, dict)
        or not required.issubset(journal)
        or not set(journal).issubset(required | optional)
        or journal.get("schema_version") != 1
        or journal.get("kind") != "source-update-manual-rollback"
        or not isinstance(journal.get("transaction_id"), str)
        or not re.fullmatch(r"[0-9a-f]{32}", journal["transaction_id"])
        or journal.get("backup_name") != backup.name
        or journal.get("backup_schema_version") != index.get("schema_version")
        or journal.get("previous_commit") != index.get("previous_commit")
        or journal.get("new_commit") != index.get("new_commit")
        or journal.get("previous_checkout") != index.get("previous_checkout")
        or journal.get("new_checkout") != index.get("new_checkout")
        or type(journal.get("previous_checkout_moved")) is not bool
        or journal.get("phase") not in {
            "ROLLBACK_PREPARED", "ROLLBACK_APPLYING",
            "ROLLBACK_RECOVERY_REQUIRED", "ROLLBACK_COMPLETED",
        }
        or not isinstance(journal.get("targets"), dict)
        or not isinstance(journal.get("checkout"), dict)
    ):
        raise UpdateRecoveryRequired(f"manual rollback journal schema or identity is invalid: {journal_path}")

    targets = _rollback_targets(include_ipv6=index.get("schema_version") in {3, 4, 5})
    if set(journal["targets"]) != set(targets):
        raise UpdateRecoveryRequired("manual rollback target inventory does not match the backup schema")
    snapshot_dir = Path(journal["snapshot_dir"])
    if (
        snapshot_dir.is_absolute()
        or ".." in snapshot_dir.parts
        or snapshot_dir.parts != (f"rollback-snapshot-{journal['transaction_id']}",)
    ):
        raise UpdateRecoveryRequired("manual rollback snapshot directory is unsafe")
    absolute_snapshot_dir = backup / snapshot_dir
    if absolute_snapshot_dir.is_symlink() or not absolute_snapshot_dir.is_dir():
        raise UpdateRecoveryRequired("manual rollback snapshot directory is missing or unsafe")

    for name, target in targets.items():
        entry = journal["targets"].get(name)
        if not isinstance(entry, dict) or set(entry) != {
            "path", "before", "after", "snapshot", "state"
        }:
            raise UpdateRecoveryRequired(f"manual rollback target journal is invalid: {name}")
        if entry["path"] != str(target.expanduser().absolute()):
            raise UpdateRecoveryRequired(f"manual rollback target path changed: {name}")
        if entry["state"] not in {"PENDING", "APPLYING", "AFTER"}:
            raise UpdateRecoveryRequired(f"manual rollback target state is invalid: {name}")
        for image_name in ("before", "after"):
            image = entry[image_name]
            if (
                not isinstance(image, dict)
                or set(image) != {"exists", "sha256", "mode"}
                or type(image["exists"]) is not bool
                or (image["exists"] and (
                    not isinstance(image["sha256"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", image["sha256"])
                    or type(image["mode"]) is not int
                    or image["mode"] < 0
                    or image["mode"] > 0o777
                ))
                or (not image["exists"] and (image["sha256"] is not None or image["mode"] is not None))
            ):
                raise UpdateRecoveryRequired(f"manual rollback target image is invalid: {name}/{image_name}")
        expected_snapshot = str(snapshot_dir / name) if entry["before"]["exists"] else None
        if entry["snapshot"] != expected_snapshot:
            raise UpdateRecoveryRequired(f"manual rollback snapshot reference is invalid: {name}")
        if expected_snapshot is not None:
            snapshot = backup / expected_snapshot
            if snapshot.is_symlink() or not snapshot.is_file():
                raise UpdateRecoveryRequired(f"manual rollback current-generation snapshot is missing: {name}")
            if file_sha256(snapshot) != entry["before"]["sha256"]:
                raise UpdateRecoveryRequired(f"manual rollback current-generation snapshot is corrupt: {name}")

    checkout = journal["checkout"]
    if set(checkout) != {
        "status", "stage_path", "snapshot_path",
        "new_checkout_status", "new_checkout_snapshot_path",
    }:
        raise UpdateRecoveryRequired("manual rollback checkout journal is invalid")
    expected_stage = Path(journal["previous_checkout"]).parent / (
        "." + Path(journal["previous_checkout"]).name + ".rollback-" + journal["transaction_id"]
    )
    expected_new_snapshot = (
        f"rollback-new-checkout-{journal['transaction_id']}"
        if index.get("new_checkout_installed") else None
    )
    if (
        checkout["status"] not in {"PENDING", "STAGING", "RESTORED", "VERIFIED"}
        or checkout["stage_path"] != str(expected_stage)
        or checkout["snapshot_path"] != ("previous-checkout" if journal["previous_checkout_moved"] else None)
        or checkout["new_checkout_status"] not in {"PENDING", "MOVED", "UNCHANGED"}
        or checkout["new_checkout_snapshot_path"] != expected_new_snapshot
    ):
        raise UpdateRecoveryRequired("manual rollback checkout identity is invalid")
    return journal


def _rollback_file_image(path: Path) -> dict:
    if path.is_symlink():
        return {"state": "UNKNOWN"}
    try:
        info = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return {"exists": False, "sha256": None, "mode": None}
    except OSError:
        return {"state": "UNKNOWN"}
    if not stat.S_ISREG(info.st_mode):
        return {"state": "UNKNOWN"}
    try:
        digest = file_sha256(path)
    except OSError:
        return {"state": "UNKNOWN"}
    return {
        "exists": True,
        "sha256": digest,
        "mode": stat.S_IMODE(info.st_mode),
    }


def _rollback_image_matches(actual: dict, expected: dict) -> bool:
    return actual == expected


def _fsync_rollback_directory(path: Path) -> None:
    fd = os.open(
        path,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
    )
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_rollback_tree(root: Path) -> None:
    for current, directories, files in os.walk(root, topdown=False, followlinks=False):
        current_path = Path(current)
        for name in files:
            path = current_path / name
            if path.is_symlink():
                continue
            fd = os.open(
                path,
                os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0),
            )
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        for name in directories:
            path = current_path / name
            if path.is_symlink():
                continue
            _fsync_rollback_directory(path)
        _fsync_rollback_directory(current_path)


def _prepare_manual_rollback_journal(
    backup: Path,
    index: dict,
    targets: dict[str, Path],
    failure_hook=None,
) -> dict:
    transaction_id = uuid.uuid4().hex
    snapshot_dir = backup / f"rollback-snapshot-{transaction_id}"
    snapshot_dir.mkdir(mode=0o700)
    _fsync_rollback_directory(backup)

    existed = index["files_existed"]
    promoted_hashes = index["promoted_sha256"]
    previous_hashes = index.get("previous_sha256", {})
    previous_modes = index.get("previous_modes", {})
    target_journal = {}
    for name, target in targets.items():
        before = _rollback_file_image(target)
        expected_promoted_mode = 0o644 if name in {"ru.zone", "ru6.zone"} else 0o600
        if (
            before.get("exists") is not True
            or before.get("sha256") != promoted_hashes.get(name)
            or before.get("mode") != expected_promoted_mode
        ):
            raise UpdateError(f"active {name} content or mode changed before durable rollback intent; refusing rollback")
        snapshot = snapshot_dir / name
        raw = target.read_bytes()
        if hashlib.sha256(raw).hexdigest() != before["sha256"]:
            raise UpdateError(f"active {name} changed while creating rollback snapshot")
        atomic(snapshot, raw, before["mode"])

        if existed[name]:
            saved = backup / name
            if saved.is_symlink() or not saved.is_file():
                raise UpdateError(f"backup previous snapshot is missing or unsafe: {name}")
            after_hash = file_sha256(saved)
            expected_previous_hash = previous_hashes.get(name)
            if expected_previous_hash is not None and after_hash != expected_previous_hash:
                raise UpdateError(f"backup previous snapshot fingerprint is invalid: {name}")
            after_mode = previous_modes.get(name, 0o644 if name in {"ru.zone", "ru6.zone"} else 0o600)
            if type(after_mode) is not int or after_mode < 0 or after_mode > 0o777:
                raise UpdateError(f"backup previous mode is invalid: {name}")
            after = {"exists": True, "sha256": after_hash, "mode": after_mode}
            snapshot_reference = str(snapshot.relative_to(backup))
        else:
            after = {"exists": False, "sha256": None, "mode": None}
            snapshot_reference = str(snapshot.relative_to(backup))

        target_journal[name] = {
            "path": str(target.expanduser().absolute()),
            "before": before,
            "after": after,
            "snapshot": snapshot_reference,
            "state": "PENDING",
        }

    previous_checkout = Path(index["previous_checkout"]).expanduser().absolute()
    stage_path = previous_checkout.parent / (
        "." + previous_checkout.name + ".rollback-" + transaction_id
    )
    new_checkout_snapshot_path = backup / f"rollback-new-checkout-{transaction_id}"
    if index["new_checkout_installed"] and (
        new_checkout_snapshot_path.exists() or new_checkout_snapshot_path.is_symlink()
    ):
        raise UpdateError("manual rollback new-checkout snapshot path is already occupied")
    journal = {
        "schema_version": 1,
        "kind": "source-update-manual-rollback",
        "transaction_id": transaction_id,
        "backup_name": backup.name,
        "backup_schema_version": index["schema_version"],
        "previous_commit": index["previous_commit"],
        "new_commit": index["new_commit"],
        "previous_checkout": str(previous_checkout),
        "new_checkout": str(Path(index["new_checkout"]).expanduser().absolute()),
        "previous_checkout_moved": index["previous_checkout_moved"],
        "snapshot_dir": snapshot_dir.name,
        "checkout": {
            "status": "PENDING",
            "stage_path": str(stage_path),
            "snapshot_path": "previous-checkout" if index["previous_checkout_moved"] else None,
            "new_checkout_status": "PENDING" if index["new_checkout_installed"] else "UNCHANGED",
            "new_checkout_snapshot_path": (
                f"rollback-new-checkout-{transaction_id}" if index["new_checkout_installed"] else None
            ),
        },
        "targets": target_journal,
        "phase": "ROLLBACK_PREPARED",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_rollback_journal(backup, journal)
    if index["schema_version"] == 5:
        _write_index_phase(backup, index, "ROLLBACK_PREPARED")
    if failure_hook is not None:
        failure_hook("journal:ROLLBACK_PREPARED", -1)
    return journal


def _resume_manual_rollback_under_resource_locks(
    backup: Path,
    index: dict,
    failure_hook=None,
) -> dict:
    journal = _read_rollback_journal(backup, index)
    if journal["phase"] == "ROLLBACK_COMPLETED":
        if index.get("schema_version") == 5 and index.get("phase") != "ROLLED_BACK":
            _write_index_phase(backup, index, "ROLLED_BACK")
        return {
            "mode": "ROLLED_BACK",
            "backup": str(backup),
            "previous_provider_id": index["previous_provider_id"],
            "previous_commit": index["previous_commit"],
            "new_provider_id": index["new_provider_id"],
            "new_commit": index["new_commit"],
            "panel_changed": False,
            "firewall_changed": False,
            "recovered": False,
        }
    if index.get("schema_version") == 5 and index.get("phase") == "ROLLED_BACK":
        raise UpdateRecoveryRequired("promotion index is terminal but manual rollback journal is incomplete")

    def persist_journal(phase: str, **fields: Any) -> None:
        journal.update(fields)
        journal["phase"] = phase
        _write_rollback_journal(backup, journal)
        if index.get("schema_version") == 5:
            latest = _read_promotion_index(backup)
            _write_index_phase(backup, latest, phase)
        if failure_hook is not None:
            failure_hook("journal:" + phase, -1)

    try:
        persist_journal("ROLLBACK_APPLYING", last_error=None)

        previous_provider_file = backup / "provider.yaml"
        previous_provider, _ = load_provider_config(previous_provider_file)
        previous_id = previous_provider["provider_id"] if previous_provider else "v2fly"
        previous_manifest = load_source_manifest(provider_config_path=previous_provider_file)
        if previous_id != index["previous_provider_id"] or previous_manifest["dlc"]["commit"] != index["previous_commit"]:
            raise UpdateRecoveryRequired("manual rollback previous provider snapshot no longer matches its journal")

        previous_checkout = Path(journal["previous_checkout"])
        checkout = journal["checkout"]
        if journal["previous_checkout_moved"]:
            previous_snapshot = backup / checkout["snapshot_path"]
            if previous_snapshot.is_symlink() or not previous_snapshot.is_dir():
                raise UpdateRecoveryRequired("manual rollback previous checkout snapshot is missing or unsafe")
            if previous_checkout.exists() or previous_checkout.is_symlink():
                if previous_checkout.is_symlink() or not previous_checkout.is_dir():
                    raise UpdateRecoveryRequired("previous checkout destination is unsafe")
                verify_dlc_checkout(previous_checkout, previous_manifest)
                checkout["status"] = "RESTORED"
            else:
                stage = Path(checkout["stage_path"])
                marker = stage / (".rollback-" + journal["transaction_id"] + ".marker")
                if stage.exists() or stage.is_symlink():
                    if stage.is_symlink() or not stage.is_dir():
                        raise UpdateRecoveryRequired("manual rollback checkout staging path is unsafe")
                    if marker.is_file() and not marker.is_symlink():
                        if marker.read_text(encoding="utf-8").strip() != journal["transaction_id"]:
                            raise UpdateRecoveryRequired("manual rollback staging marker is foreign")
                        shutil.rmtree(stage)
                    else:
                        try:
                            verify_dlc_checkout(stage, previous_manifest)
                        except Exception as exc:
                            raise UpdateRecoveryRequired(
                                "manual rollback checkout staging path is neither owned nor a verified checkout"
                            ) from exc
                if not stage.exists():
                    stage.mkdir(mode=0o700)
                    atomic(marker, (journal["transaction_id"] + "\n").encode("ascii"), 0o600)
                    shutil.copytree(previous_snapshot, stage, dirs_exist_ok=True, symlinks=True)
                    marker.unlink()
                    _fsync_rollback_tree(stage)
                    verify_dlc_checkout(stage, previous_manifest)
                if previous_checkout.exists() or previous_checkout.is_symlink():
                    raise UpdateRecoveryRequired("previous checkout destination appeared during rollback")
                _rename_directory_noreplace(stage, previous_checkout)
                _fsync_rollback_directory(previous_checkout.parent)
                verify_dlc_checkout(previous_checkout, previous_manifest)
                checkout["status"] = "RESTORED"
        else:
            if previous_checkout.is_symlink() or not previous_checkout.is_dir():
                raise UpdateRecoveryRequired("required previous checkout is missing; refusing partial rollback")
            verify_dlc_checkout(previous_checkout, previous_manifest)
            checkout["status"] = "VERIFIED"
        persist_journal("ROLLBACK_APPLYING")

        for number, (name, entry) in enumerate(journal["targets"].items()):
            target = Path(entry["path"])
            current = _rollback_file_image(target)
            if current.get("state") == "UNKNOWN":
                raise UpdateRecoveryRequired(f"manual rollback target is UNKNOWN: {name}")
            before = entry["before"]
            after = entry["after"]
            before_match = _rollback_image_matches(current, before)
            after_match = _rollback_image_matches(current, after)
            if not before_match and not after_match:
                raise UpdateRecoveryRequired(f"manual rollback target is THIRD: {name}")
            if before_match and not after_match:
                entry["state"] = "APPLYING"
                persist_journal("ROLLBACK_APPLYING")
                if after["exists"]:
                    saved = backup / name
                    if saved.is_symlink() or not saved.is_file() or file_sha256(saved) != after["sha256"]:
                        raise UpdateRecoveryRequired(f"manual rollback previous snapshot changed: {name}")
                    atomic(target, saved.read_bytes(), after["mode"])
                else:
                    _durable_unlink(target)
                current = _rollback_file_image(target)
                if not _rollback_image_matches(current, after):
                    raise UpdateRecoveryRequired(f"manual rollback target read-back failed: {name}")
            entry["state"] = "AFTER"
            persist_journal("ROLLBACK_APPLYING")
            if failure_hook is not None:
                failure_hook("target:" + name, number)

        restored_provider, _ = load_provider_config()
        restored_id = restored_provider["provider_id"] if restored_provider else "v2fly"
        restored_manifest = load_source_manifest()
        if restored_id != previous_id or restored_manifest["dlc"]["commit"] != previous_manifest["dlc"]["commit"]:
            raise UpdateRecoveryRequired("manual rollback provider manifest did not converge to the previous generation")
        if previous_checkout.is_symlink() or not previous_checkout.is_dir():
            raise UpdateRecoveryRequired("manual rollback previous checkout is missing after publication")
        verify_dlc_checkout(previous_checkout, previous_manifest)
        for name, entry in journal["targets"].items():
            if not _rollback_image_matches(_rollback_file_image(Path(entry["path"])), entry["after"]):
                raise UpdateRecoveryRequired(f"manual rollback final target verification failed: {name}")
        load_ru_zone(ZONE)
        if IPV6_ZONE.is_file():
            load_ru_ipv6_zone(IPV6_ZONE)
        load_generated_expansion(GENERATED)


        if index["new_checkout_installed"]:
            new_checkout = Path(journal["new_checkout"])
            new_checkout_snapshot = backup / checkout["new_checkout_snapshot_path"]
            if new_checkout.is_symlink() or new_checkout_snapshot.is_symlink():
                raise UpdateRecoveryRequired("manual rollback new checkout or snapshot is symlinked")
            if new_checkout.exists():
                if not new_checkout.is_dir() or new_checkout_snapshot.exists():
                    raise UpdateRecoveryRequired("manual rollback new checkout state is ambiguous")
                if git(["rev-parse", "--verify", "HEAD"], cwd=new_checkout) != index["new_commit"]:
                    raise UpdateRecoveryRequired("manual rollback new checkout changed before retirement")
                _rename_directory_noreplace(new_checkout, new_checkout_snapshot)
                _fsync_rollback_directory(new_checkout.parent)
                _fsync_rollback_directory(backup)
            elif new_checkout_snapshot.is_dir():
                if git(["rev-parse", "--verify", "HEAD"], cwd=new_checkout_snapshot) != index["new_commit"]:
                    raise UpdateRecoveryRequired("manual rollback retired new checkout does not match its commit")
            else:
                raise UpdateRecoveryRequired("manual rollback new checkout disappeared before retirement")
            checkout["new_checkout_status"] = "MOVED"
            persist_journal("ROLLBACK_APPLYING")
        else:
            checkout["new_checkout_status"] = "UNCHANGED"
            persist_journal("ROLLBACK_APPLYING")

        journal["completed_at"] = datetime.now(timezone.utc).isoformat()
        persist_journal("ROLLBACK_COMPLETED")
        if index.get("schema_version") == 5:
            latest = _read_promotion_index(backup)
            _write_index_phase(backup, latest, "ROLLED_BACK")
        return {
            "mode": "ROLLED_BACK",
            "backup": str(backup),
            "previous_provider_id": previous_id,
            "previous_commit": previous_manifest["dlc"]["commit"],
            "new_provider_id": index["new_provider_id"],
            "new_commit": index["new_commit"],
            "panel_changed": False,
            "firewall_changed": False,
            "recovered": True,
        }
    except UpdateRecoveryRequired as exc:
        try:
            persist_journal("ROLLBACK_RECOVERY_REQUIRED", last_error=str(exc))
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            persist_journal("ROLLBACK_RECOVERY_REQUIRED", last_error=str(exc))
        except Exception:
            pass
        raise UpdateRecoveryRequired(
            f"manual rollback is incomplete; retry startup recovery and inspect {backup}: {exc}"
        ) from exc


def _rollback_journal_completed(backup: Path) -> bool:
    journal_path = _rollback_journal_path(backup)
    if not journal_path.exists() and not journal_path.is_symlink():
        return False
    if journal_path.is_symlink():
        raise UpdateRecoveryRequired("manual rollback journal must not be a symlink")
    index = _read_promotion_index(backup)
    return _read_rollback_journal(backup, index).get("phase") == "ROLLBACK_COMPLETED"

def _rollback_backup_under_resource_locks(
    backup: Path,
    failure_hook=None,
    *,
    expected_previous_checkout: Path,
    expected_new_checkout: Path,
) -> dict:
    """Restore a verified promotion backup through a durable, resumable rollback journal."""
    if backup.is_symlink() or not backup.is_dir() or backup.parent != BACKUPS:
        raise UpdateError("rollback backup directory is missing or unsafe")
    index = _read_promotion_index(backup)
    rollback_journal = _rollback_journal_path(backup)
    if rollback_journal.is_symlink():
        raise UpdateRecoveryRequired("manual rollback journal must not be a symlink")
    if rollback_journal.is_file():
        if (
            Path(index.get("previous_checkout", "")).expanduser().absolute() != expected_previous_checkout
            or Path(index.get("new_checkout", "")).expanduser().absolute() != expected_new_checkout
        ):
            raise UpdateRecoveryRequired("rollback checkout identity changed while acquiring locks")
        return _resume_manual_rollback_under_resource_locks(backup, index, failure_hook)

    required = {
        "schema_version", "created_at", "files_existed", "previous_checkout",
        "new_checkout", "previous_checkout_moved", "new_checkout_installed",
        "previous_provider_id", "previous_commit", "new_provider_id", "new_commit",
        "promoted_sha256",
    }
    candidate_fields = {
        "candidate_bundle_sha256", "candidate_artifact_sha256", "candidate_sidecar_sha256",
    }
    journal_fields = {
        "phase", "previous_sha256", "previous_modes", "previous_checkout_existed",
        "new_checkout_existed_before", "candidate_directory", "published_targets",
        "panel_binding", "panel_lifecycle_baseline_sha256",
    }
    optional_journal_fields = {
        "local_committed_at", "updated_at", "panel_result", "panel_error",
        "recovery_error", "recovered_at",
    }
    if not isinstance(index, dict) or index.get("schema_version") not in {2, 3, 4, 5}:
        raise UpdateError("backup is legacy or has an invalid rollback schema; refusing unsafe rollback")
    version = index["schema_version"]
    expected_fields = required
    if version in {4, 5}:
        expected_fields |= candidate_fields
    if version == 5:
        expected_fields |= journal_fields
        if index.get("phase") != "COMMITTED":
            raise UpdateError("source promotion is not fully committed; recover Panel synchronization before rollback")
    if (
        (version == 5 and (
            not expected_fields.issubset(index)
            or not set(index).issubset(expected_fields | optional_journal_fields)
        ))
        or (version != 5 and set(index) != expected_fields)
    ):
        raise UpdateError("backup index fields do not match its schema")

    targets = _rollback_targets(include_ipv6=version in {3, 4, 5})
    existed = index["files_existed"]
    promoted_hashes = index["promoted_sha256"]
    if not isinstance(existed, dict) or set(existed) != set(targets):
        raise UpdateError("backup file-existence map is invalid")
    if any(type(value) is not bool for value in existed.values()):
        raise UpdateError("backup file-existence map contains invalid values")
    if not isinstance(promoted_hashes, dict) or set(promoted_hashes) != set(targets):
        raise UpdateError("backup promoted-hash map is invalid")
    if type(index["previous_checkout_moved"]) is not bool or type(index["new_checkout_installed"]) is not bool:
        raise UpdateError("backup checkout flags are invalid")

    if version in {4, 5}:
        for key in candidate_fields:
            value = index.get(key)
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
                raise UpdateError(f"backup candidate fingerprint is invalid: {key}")
        candidate_manifest = backup / BUNDLE_MANIFEST_NAME
        if candidate_manifest.is_symlink() or not candidate_manifest.is_file():
            raise UpdateError("sealed candidate manifest is missing from source-update backup")
        try:
            candidate_document = json.loads(candidate_manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise UpdateError(f"sealed candidate manifest in backup is invalid: {exc}") from exc
        if (
            candidate_document.get("bundle_sha256") != index["candidate_bundle_sha256"]
            or candidate_document.get("files", {}).get("client-whitelist.txt")
            != index["candidate_artifact_sha256"]
            or candidate_document.get("files", {}).get("client-whitelist.txt.manifest.json")
            != index["candidate_sidecar_sha256"]
            or (version == 5 and candidate_document.get("panel_binding") != index.get("panel_binding"))
        ):
            raise UpdateError("source-update backup candidate seal does not match its index")
        if version == 5:
            candidate_provider = backup / "candidate-provider.yaml"
            if candidate_provider.is_symlink() or not candidate_provider.is_file():
                raise UpdateError("source-update candidate provider snapshot is missing")
            provider_fingerprint, _ = observe_file(
                "rollback-candidate-provider",
                candidate_provider,
                max_bytes=1024 * 1024,
            )
            if provider_fingerprint.sha256 != candidate_document.get("files", {}).get("provider.yaml"):
                raise UpdateError("source-update candidate provider snapshot does not match its seal")

    required_previous = {
        "ru.zone", "client-whitelist.txt", "client-whitelist.txt.manifest.json"
    }
    if not all(existed.get(name) for name in required_previous):
        raise UpdateError("backup predates a complete Client Whitelist state; refusing partial rollback")
    for name in required_previous:
        saved = backup / name
        if saved.is_symlink() or not saved.is_file():
            raise UpdateError(f"backup is incomplete: {name}")
    previous_provider_file = backup / "provider.yaml"
    if existed["provider.yaml"]:
        if previous_provider_file.is_symlink() or not previous_provider_file.is_file():
            raise UpdateError("backup provider config is missing or unsafe")
    elif previous_provider_file.exists() or previous_provider_file.is_symlink():
        raise UpdateError("backup provider-config absence marker conflicts with a saved file")

    previous_provider, _ = load_provider_config(previous_provider_file)
    parsed_previous_id = previous_provider["provider_id"] if previous_provider else "v2fly"
    if parsed_previous_id != index["previous_provider_id"]:
        raise UpdateError("backup previous provider does not match its index")
    previous_manifest = load_source_manifest(provider_config_path=previous_provider_file)
    if previous_manifest["dlc"]["commit"] != index["previous_commit"]:
        raise UpdateError("backup previous commit does not match its provider manifest")
    previous_checkout = _checked_backup_path(
        index["previous_checkout"], parsed_previous_id, previous_manifest["dlc"]["commit"]
    )

    active_manifest = load_source_manifest()
    active_provider, _ = load_provider_config()
    active_id = active_provider["provider_id"] if active_provider else "v2fly"
    if active_id != index["new_provider_id"] or active_manifest["dlc"]["commit"] != index["new_commit"]:
        raise UpdateError("active provider/commit changed since this backup; refusing to overwrite newer state")
    new_checkout = _checked_backup_path(
        index["new_checkout"], active_id, active_manifest["dlc"]["commit"]
    )
    if previous_checkout != expected_previous_checkout or new_checkout != expected_new_checkout:
        raise UpdateError("provider/checkout identity changed while acquiring rollback locks")

    for name, target in targets.items():
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise UpdateError(f"active target is unsafe: {target}")
        current_hash = file_sha256(target) if target.is_file() else None
        if current_hash != promoted_hashes[name]:
            raise UpdateError(f"active {name} has changed since promotion; refusing rollback")

    verify_dlc_checkout(new_checkout, active_manifest)
    if git(["rev-parse", "--verify", "HEAD"], cwd=new_checkout) != index["new_commit"]:
        raise UpdateError("active source checkout does not match the recorded promoted commit")
    if index["previous_checkout_moved"]:
        old_snapshot = backup / "previous-checkout"
        if old_snapshot.is_symlink() or not old_snapshot.is_dir():
            raise UpdateError("backup previous checkout is missing or unsafe")
        verify_dlc_checkout(old_snapshot, previous_manifest)
    else:
        if previous_checkout.is_symlink() or not previous_checkout.is_dir():
            raise UpdateError("required previous checkout is missing; refusing partial rollback")
        verify_dlc_checkout(previous_checkout, previous_manifest)

    journal = _prepare_manual_rollback_journal(backup, index, targets, failure_hook)
    return _resume_manual_rollback_under_resource_locks(backup, index, failure_hook)



def rollback_backup(backup: Path, failure_hook=None) -> dict:
    """Restore a promotion backup while excluding Client Whitelist apply/source writers."""
    backup = Path(backup).expanduser().absolute()
    if backup.is_symlink() or not backup.is_dir() or backup.parent != BACKUPS:
        raise UpdateError("rollback backup directory is missing or unsafe")
    index_path = backup / "backup-index.json"
    if index_path.is_symlink() or not index_path.is_file():
        raise UpdateError("backup has no safe backup-index.json")
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise UpdateError(f"cannot read backup index: {exc}") from exc
    if not isinstance(index, dict):
        raise UpdateError("backup index is invalid")
    rollback_journal = _rollback_journal_path(backup)
    if rollback_journal.is_symlink():
        raise UpdateRecoveryRequired("manual rollback journal must not be a symlink")
    if rollback_journal.is_file():
        journal = _read_rollback_journal(backup, index)
        if journal.get("phase") == "ROLLBACK_COMPLETED":
            raise UpdateError("this promotion backup has already been rolled back")
        previous_checkout, new_checkout = _promotion_lock_paths(index)
        with ordered_lock_lease(_managed_resource_lock_paths(previous_checkout, new_checkout)):
            return _rollback_backup_under_resource_locks(
                backup,
                failure_hook,
                expected_previous_checkout=previous_checkout,
                expected_new_checkout=new_checkout,
            )
    if index.get("phase") in {
        "ROLLBACK_PREPARED", "ROLLBACK_APPLYING",
        "ROLLBACK_RECOVERY_REQUIRED", "ROLLBACK_COMPLETED", "ROLLED_BACK",
    }:
        raise UpdateRecoveryRequired("manual rollback index phase has no resumable rollback journal")
    previous_provider_file = backup / "provider.yaml"
    previous_provider, _ = load_provider_config(previous_provider_file)
    previous_id = previous_provider["provider_id"] if previous_provider else "v2fly"
    previous_manifest = load_source_manifest(provider_config_path=previous_provider_file)
    if (
        previous_id != index.get("previous_provider_id")
        or previous_manifest["dlc"]["commit"] != index.get("previous_commit")
    ):
        raise UpdateError("backup previous provider/commit identity is invalid")
    previous_checkout = _checked_backup_path(
        index.get("previous_checkout"), previous_id, previous_manifest["dlc"]["commit"]
    )

    active_manifest = load_source_manifest()
    active_provider, _ = load_provider_config()
    active_id = active_provider["provider_id"] if active_provider else "v2fly"
    if (
        active_id != index.get("new_provider_id")
        or active_manifest["dlc"]["commit"] != index.get("new_commit")
    ):
        raise UpdateError("active provider/commit changed since this backup; refusing rollback")
    new_checkout = _checked_backup_path(
        index.get("new_checkout"), active_id, active_manifest["dlc"]["commit"]
    )

    lock_paths = _managed_resource_lock_paths(previous_checkout, new_checkout)
    with ordered_lock_lease(lock_paths):
        return _rollback_backup_under_resource_locks(
            backup,
            failure_hook,
            expected_previous_checkout=previous_checkout,
            expected_new_checkout=new_checkout,
        )


def rollback_latest() -> dict:
    if os.geteuid() != 0 or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise UpdateError("manual rollback requires root and an interactive terminal")
    with state_lock():
        recover_incomplete_promotions()
        if PENDING.exists() or PENDING.is_symlink():
            raise UpdateError("a pending source candidate exists; review or discard it before rollback")
        if BACKUPS.is_symlink() or not BACKUPS.is_dir():
            raise UpdateError("no safe source-update backup directory exists")
        candidates = sorted(
            (
                path for path in BACKUPS.iterdir()
                if path.is_dir() and not path.is_symlink()
                and (path / "backup-index.json").is_file()
                and not (path / "backup-index.json").is_symlink()
                and not _rollback_journal_completed(path)
                and (
                    (json.loads((path / "backup-index.json").read_text(encoding="utf-8")).get("schema_version") != 5)
                    or json.loads((path / "backup-index.json").read_text(encoding="utf-8")).get("phase") == "COMMITTED"
                )
            ),
            key=lambda path: path.name,
            reverse=True,
        )
        if not candidates:
            raise UpdateError("no completed source-update rollback point is available")
        backup = candidates[0]
        index_file = backup / "backup-index.json"
        if index_file.is_symlink():
            raise UpdateError("latest backup index is symlinked")
        index = json.loads(index_file.read_text(encoding="utf-8"))
        print(_operator_text(f"Latest local source promotion: {backup.name}", f"Последнее локальное обновление источников: {backup.name}"))
        print(_operator_text(f"Previous commit: {index.get('previous_commit')}", f"Предыдущий commit: {index.get('previous_commit')}"))
        print(_operator_text(f"Promoted commit: {index.get('new_commit')}", f"Применённый commit: {index.get('new_commit')}"))
        print(_operator_text("Only local provider files, ru.zone, ru6.zone, generated Client Whitelist and DLC checkout will be reverted.", "Будут восстановлены только локальные файлы провайдера, ru.zone, ru6.zone, сгенерированный Client Whitelist и checkout DLC."))
        print(_operator_text("After rollback, an already-ACTIVE Client Whitelist will be synchronized automatically; OFF stays OFF. Server Guard and the live firewall are not changed.", "После отката уже АКТИВНЫЙ Client Whitelist будет автоматически синхронизирован; выключенный останется выключенным. Server Guard и активный firewall не изменяются."))
        if input(_operator_text("Type ROLLBACK to restore this backup: ", "Введи ROLLBACK, чтобы восстановить эту резервную копию: ")).strip() != "ROLLBACK":
            return {"mode": "CANCELLED", "panel_changed": False, "firewall_changed": False}
        result = rollback_backup(backup)
        result["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        result = attach_template_sync(result)
        persist(result)
        return result


def approve_pending() -> dict:
    if os.geteuid() != 0 or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise UpdateError("pending promotion requires root and an interactive terminal")
    with state_lock():
        recover_incomplete_promotions()
        if PENDING.is_symlink() or not PENDING.is_dir():
            raise UpdateError("no safe pending source candidate exists")
        bundle, _bundle_files = _read_candidate_bundle(PENDING)
        source_inputs = bundle.get("active_source_inputs")
        if source_inputs is None:
            raise UpdateError(
                "pending candidate predates active-source input binding; discard it and prepare a fresh candidate"
            )
        _assert_active_source_inputs_match(source_inputs)
        report_file = PENDING / "report.json"
        if report_file.is_symlink() or not report_file.is_file():
            raise UpdateError("pending report is missing or unsafe")
        try:
            result = json.loads(report_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise UpdateError(f"pending candidate report is invalid: {exc}") from exc
        expected_report = {
            "candidate_bundle_sha256": bundle["bundle_sha256"],
            "candidate_artifact_sha256": bundle["files"]["client-whitelist.txt"],
            "candidate_sidecar_sha256": bundle["files"]["client-whitelist.txt.manifest.json"],
            "panel_binding": bundle["panel_binding"],
            "candidate_commit": bundle["commit"],
            "provider_id": bundle["provider_id"],
            "repository": bundle["repository"],
        }
        if any(result.get(key) != value for key, value in expected_report.items()):
            raise UpdateError("pending candidate report does not match its sealed source bundle")
        diff = result.get("diff", {})
        print(_operator_text(f"Candidate commit: {result.get('candidate_commit')}", f"Кандидат commit: {result.get('candidate_commit')}"))
        print(_operator_text(f"Domain changes: +{diff.get('added_domains_count', 0)} / -{diff.get('removed_domains_count', 0)}", f"Изменения доменов: +{diff.get('added_domains_count', 0)} / -{diff.get('removed_domains_count', 0)}"))
        print(_operator_text(f"IPv4 CIDR changes: +{diff.get('added_cidrs_count', 0)} / -{diff.get('removed_cidrs_count', 0)}", f"Изменения IPv4 CIDR: +{diff.get('added_cidrs_count', 0)} / -{diff.get('removed_cidrs_count', 0)}"))
        print(_operator_text("After promotion, an already-ACTIVE Client Whitelist will be synchronized automatically; OFF stays OFF. Server Guard and the live firewall are not changed.", "После применения уже АКТИВНЫЙ Client Whitelist будет автоматически синхронизирован; выключенный останется выключенным. Server Guard и активный firewall не изменяются."))
        _verify_source_candidate_panel_binding(PENDING, bundle)
        if input(_operator_text("Type PROMOTE to accept: ", "Введи PROMOTE, чтобы принять обновление: ")).strip() != "PROMOTE":
            return {"mode": "CANCELLED", "panel_changed": False, "firewall_changed": False}
        _verify_source_candidate_panel_binding(PENDING, bundle)
        promoted = promote(PENDING)
        result["mode"] = "PREPARED"
        result["manual_approval"] = True
        result["promoted_at"] = datetime.now(timezone.utc).isoformat()
        result["backup"] = promoted["backup"]
        result["candidate_bundle_sha256"] = promoted["candidate_bundle_sha256"]
        result["candidate_artifact_sha256"] = promoted["candidate_artifact_sha256"]
        result["candidate_sidecar_sha256"] = promoted["candidate_sidecar_sha256"]
        shutil.rmtree(PENDING)
        result = attach_template_sync(result)
        persist(result)
        return result


def read_source_update_report() -> str | None:
    """Read the last report without creating or updating any state."""
    for component in (REPORT, *REPORT.parents):
        if component.is_symlink():
            raise UpdateError(f"refusing symlink in source-update report path: {component}")
    if not REPORT.exists():
        return None
    if not REPORT.is_file():
        raise UpdateError("source-update report must be a regular file")
    return REPORT.read_text(encoding="utf-8")


def status() -> dict:
    settings = read_config()
    timer_state = "unknown"
    if shutil.which("systemctl"):
        timer_state = "active" if systemctl("is-active", TIMER, check=False).returncode == 0 else "inactive"
    try:
        last = json.loads(RESULT.read_text(encoding="utf-8")) if RESULT.is_file() else None
    except (OSError, json.JSONDecodeError):
        last = {"mode": "FAILED_TO_READ_RESULT"}
    try:
        ipv6 = load_ru_ipv6_zone(IPV6_ZONE)
        ipv6_status = {
            "available": True, "path": str(IPV6_ZONE), "sha256": ipv6.sha256,
            "records": ipv6.raw_record_count,
            "unique_networks": ipv6.unique_network_count,
        }
    except Exception as exc:
        ipv6_status = {"available": False, "path": str(IPV6_ZONE), "error": str(exc)}
    return {
        "mode": "READ_ONLY_AUTO_UPDATE_STATUS", "enabled": settings["enabled"],
        "schedule": settings["schedule"], "timer": timer_state,
        "ipv6_ru_zone": ipv6_status,
        "pending_candidate": PENDING.is_dir() and not PENDING.is_symlink(),
        "last_result": last,
        "panel_changed": last.get("panel_changed") if isinstance(last, dict) else False,
        "firewall_changed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("status")
    sub.add_parser("prepare-ipv6-zone")
    sub.add_parser("initialize-ownership-ledger")
    sub.add_parser("adopt-existing-units")
    recover_parser = sub.add_parser("recover-existing-units")
    recover_toggle = recover_parser.add_mutually_exclusive_group(required=True)
    recover_toggle.add_argument("--enable", action="store_true")
    recover_toggle.add_argument("--disable", action="store_true")
    configure_parser = sub.add_parser("configure")
    toggle = configure_parser.add_mutually_exclusive_group(required=True)
    toggle.add_argument("--enable", action="store_true")
    toggle.add_argument("--disable", action="store_true")
    configure_parser.add_argument("--schedule", choices=("daily", "weekly"), default=None)
    sub.add_parser("run-now")
    sub.add_parser("scheduled-run")
    sub.add_parser("report")
    sub.add_parser("approve-pending")
    sub.add_parser("rollback-latest")
    args = parser.parse_args()
    if args.action == "prepare-ipv6-zone":
        # An installer step: its outcome must not overwrite the updater's result.
        try:
            print(json.dumps(prepare_ipv6_zone(), ensure_ascii=False, indent=2))
            return 0
        except Exception as exc:
            print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
            return 1
    try:
        if args.action == "status":
            result = status()
        elif args.action == "initialize-ownership-ledger":
            result = initialize_ownership_ledger()
        elif args.action == "adopt-existing-units":
            result = adopt_existing_units()
        elif args.action == "recover-existing-units":
            result = recover_existing_units(args.enable)
        elif args.action == "configure":
            result = configure(args.enable, args.schedule)
        elif args.action == "run-now":
            result = run_update()
        elif args.action == "scheduled-run":
            result = run_update(scheduled=True)
        elif args.action == "report":
            # Keep report inspection outside the state-persisting error path:
            # a failed read must never write RESULT or another state file.
            try:
                report_text = read_source_update_report()
            except (OSError, UnicodeError, UpdateError) as exc:
                print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
                return 1
            if report_text is not None:
                print(report_text, end="" if report_text.endswith("\n") else "\n")
            else:
                print(json.dumps({"mode": "NO_REPORT"}, ensure_ascii=False, indent=2))
            return 0
        elif args.action == "approve-pending":
            result = approve_pending()
        else:
            result = rollback_latest()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result.get("mode") == "RECOVERY_REQUIRED" else (3 if result.get("mode") == "PARTIAL" else (1 if result.get("mode") == "TEMPLATE_SYNC_FAILED" else 0))
    except Exception as exc:
        recovery_required = isinstance(exc, UpdateRecoveryRequired)
        failed = {
            "mode": "RECOVERY_REQUIRED" if recovery_required else "FAILED",
            "status": "RECOVERY_REQUIRED" if recovery_required else "FAILED",
            "error": str(exc),
            "recovery_reference": str(BACKUPS) if recovery_required else None,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "panel_changed": None if recovery_required else False,
            "firewall_changed": False,
        }
        try:
            persist(failed)
        except Exception:
            pass
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 2 if recovery_required else (3 if isinstance(exc, UpdatePartialRequired) else 1)


if __name__ == "__main__":
    raise SystemExit(main())
