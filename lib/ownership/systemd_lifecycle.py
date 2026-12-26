"""Fail-closed ownership lifecycle for the Routing Sources systemd units.

This pilot manages only the exact Server Deployment routing-source service and
timer. Discovery never grants ownership; existing units require explicit
adoption. The module never removes unit files or other host resources.
"""
from __future__ import annotations

import hashlib
import fcntl
import os
import secrets
import shlex
import stat
import subprocess
import uuid
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from .schema import OwnershipError
from .store import (
    LedgerConflictError,
    LedgerNotFoundError,
    OwnershipLedgerStore,
)

OWNER_UID = 0
COMPONENT = "routing_source_auto_update"
PROVIDER = "SERVER_DEPLOYMENT_SYSTEMD"
MAX_UNIT_BYTES = 256 * 1024
STABLE_EVIDENCE_KINDS = frozenset({
    "unit_fragment_sha256", "unit_file_owner_uid", "unit_file_mode",
    "unit_file_link_count", "unit_file_device", "unit_file_inode",
    "unit_file_mtime_ns", "unit_file_ctime_ns",
    "systemd_load_state", "systemd_fragment_path", "systemd_dropins",
    "systemd_exec_start_identity_sha256", "systemd_calendar_expression",
    "systemd_unit_binding",
})


class SystemdLifecycleError(OwnershipError):
    """The resource could not be safely created, adopted or verified."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stat_identity(value: os.stat_result) -> tuple[int, int, int, int, int]:
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _open_directory(path: Path, owner_uid: int) -> int:
    if not path.is_absolute() or ".." in path.parts:
        raise SystemdLifecycleError("systemd directory must be an absolute normalized path")
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    current = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, flags, dir_fd=current)
            info = os.fstat(next_fd)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, owner_uid}:
                os.close(next_fd)
                raise SystemdLifecycleError(f"untrusted systemd path component: {part}")
            if stat.S_IMODE(info.st_mode) & 0o022:
                os.close(next_fd)
                raise SystemdLifecycleError(f"writable systemd path component: {part}")
            os.close(current)
            current = next_fd
        return current
    except Exception:
        os.close(current)
        raise


def _directive(content: bytes, name: str) -> str:
    try:
        lines = content.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise SystemdLifecycleError("unit fragment is not UTF-8") from exc
    values = [line.split("=", 1)[1] for line in lines if line.startswith(name + "=")]
    if len(values) != 1 or not values[0].strip():
        raise SystemdLifecycleError(f"unit must contain exactly one non-empty {name}")
    return values[0]


class SystemdUnitLifecycle:
    """Transaction coordinator for one explicitly scoped service/timer pair."""

    def __init__(
        self,
        store: OwnershipLedgerStore,
        *,
        systemd_dir: str | os.PathLike[str] = "/etc/systemd/system",
        systemctl: Callable[..., Any] | None = None,
        owner_uid: int = OWNER_UID,
        effective_uid: Callable[[], int] = os.geteuid,
        fault_hook: Callable[[str], None] | None = None,
    ) -> None:
        self.store = store
        self.systemd_dir = Path(systemd_dir)
        self.owner_uid = owner_uid
        self.effective_uid = effective_uid
        self.fault_hook = fault_hook or (lambda _stage: None)
        self._systemctl = systemctl or self._default_systemctl

    @contextmanager
    def _operation_lock(self):
        """Serialize the full multi-step systemd operation, not just ledger writes."""
        with self.store._open_directory() as directory_fd:
            name = ".routing-source-units.lock"
            flags = (
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            try:
                lock_fd = os.open(name, flags, 0o600, dir_fd=directory_fd)
            except OSError as exc:
                raise SystemdLifecycleError(f"cannot safely open systemd lifecycle lock: {exc}") from exc
            try:
                info = os.fstat(lock_fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != self.owner_uid
                    or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600
                ):
                    raise SystemdLifecycleError("systemd lifecycle lock has unsafe type, owner, links or mode")
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise SystemdLifecycleError("another routing source systemd lifecycle operation is in progress") from exc
                yield
            finally:
                os.close(lock_fd)

    @staticmethod
    def _default_systemctl(*args: str) -> subprocess.CompletedProcess[str]:
        exe = shutil_which_systemctl()
        if not exe:
            raise SystemdLifecycleError("systemctl is not available")
        return subprocess.run(
            [exe, *args], capture_output=True, text=True, timeout=60, check=False
        )

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = self._systemctl(*args)
        if check and getattr(result, "returncode", 1) != 0:
            detail = (getattr(result, "stderr", "") or getattr(result, "stdout", "") or "systemctl failed").strip()
            raise SystemdLifecycleError(f"systemctl {' '.join(args)} failed: {detail}")
        return result

    def _validate_specs(self, specs: list[dict[str, Any]]) -> None:
        expected_names = {
            "server-deployment-routing-sources.service",
            "server-deployment-routing-sources.timer",
        }
        names = [spec.get("name") for spec in specs]
        if len(specs) != 2 or set(names) != expected_names or len(set(names)) != 2:
            raise SystemdLifecycleError("pilot accepts only the exact Routing Sources service/timer pair")
        for spec in specs:
            name = spec["name"]
            expected_directive = "ExecStart" if name.endswith(".service") else "OnCalendar"
            if spec.get("directive_name") != expected_directive:
                raise SystemdLifecycleError(f"invalid identity directive for {name}")
            content = spec.get("content")
            if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_UNIT_BYTES:
                raise SystemdLifecycleError(f"invalid or oversized unit fragment for {name}")
            if _directive(content.encode("utf-8"), expected_directive) != spec.get("directive_value"):
                raise SystemdLifecycleError(f"planned directive value mismatch for {name}")
            if name.endswith(".timer") and _directive(content.encode("utf-8"), "Unit") != "server-deployment-routing-sources.service":
                raise SystemdLifecycleError("routing source timer must activate its exact service unit")
            self._path(spec)

    def _path(self, spec: dict[str, Any]) -> Path:
        name = spec["name"]
        if not isinstance(name, str) or not name.endswith((".service", ".timer")) or "/" in name:
            raise SystemdLifecycleError("invalid systemd unit name")
        return self.systemd_dir / name

    def _read_fragment(self, spec: dict[str, Any]) -> tuple[dict[str, Any], bytes]:
        path = self._path(spec)
        parent_fd = _open_directory(self.systemd_dir, self.owner_uid)
        fd = -1
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
            try:
                fd = os.open(path.name, flags, dir_fd=parent_fd)
            except OSError as exc:
                raise SystemdLifecycleError(f"cannot safely open unit fragment {path}: {exc}") from exc
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_uid != self.owner_uid or before.st_nlink != 1:
                raise SystemdLifecycleError(f"unit fragment must be a single-link regular file owned by UID {self.owner_uid}: {path}")
            if stat.S_IMODE(before.st_mode) != 0o644:
                raise SystemdLifecycleError(f"unit fragment must have mode 0644: {path}")
            if before.st_size > MAX_UNIT_BYTES:
                raise SystemdLifecycleError(f"unit fragment exceeds size limit: {path}")
            chunks: list[bytes] = []
            remaining = MAX_UNIT_BYTES + 1
            while remaining:
                chunk = os.read(fd, min(65536, remaining))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            payload = b"".join(chunks)
            after = os.fstat(fd)
            if _stat_identity(before) != _stat_identity(after) or len(payload) > MAX_UNIT_BYTES:
                raise SystemdLifecycleError(f"unit fragment changed while being read: {path}")
        finally:
            if fd >= 0:
                os.close(fd)
            os.close(parent_fd)

        expected = spec["content"].encode("utf-8")
        if payload != expected:
            raise SystemdLifecycleError(f"unit fragment content drift or mismatch: {path}")
        directive_value = _directive(payload, spec["directive_name"])
        if directive_value != spec["directive_value"]:
            raise SystemdLifecycleError(f"unit {spec['directive_name']} does not match the planned value: {path}")
        identity = {
            "unit_name": spec["name"],
            "fragment_path": str(path),
            "fragment_sha256": sha256(payload),
            "directive_name": spec["directive_name"],
            "directive_sha256": sha256(directive_value.encode("utf-8")),
        }
        evidence = {
            "kind": "unit_fragment_sha256",
            "value": identity["fragment_sha256"],
            "observed_at": utc_now(),
        }
        return {"identity": identity, "evidence": evidence, "stat": after}, payload

    def _show(self, spec: dict[str, Any], *, require_active: bool = False) -> dict[str, str]:
        result = self._run(
            "show", "--no-pager",
            "--property=Id", "--property=LoadState", "--property=FragmentPath",
            "--property=NeedDaemonReload", "--property=ActiveState", "--property=UnitFileState", "--property=ExecStart", "--property=TimersCalendar", "--property=Unit", "--property=DropInPaths",
            spec["name"],
        )
        values: dict[str, str] = {}
        for line in (getattr(result, "stdout", "") or "").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                values[key] = value
        if values.get("Id") != spec["name"] or values.get("LoadState") != "loaded":
            raise SystemdLifecycleError(f"systemd did not load the expected unit {spec['name']}")
        if values.get("FragmentPath") != str(self._path(spec)):
            raise SystemdLifecycleError(f"systemd FragmentPath mismatch for {spec['name']}")
        if values.get("NeedDaemonReload") != "no":
            raise SystemdLifecycleError(
                f"systemd has not confirmed the current on-disk fragment was loaded for {spec['name']}"
            )
        if "DropInPaths" not in values:
            raise SystemdLifecycleError(f"systemd does not expose DropInPaths for {spec['name']}")
        if values["DropInPaths"].strip():
            raise SystemdLifecycleError(f"systemd drop-ins alter the owned unit identity: {spec['name']}")
        if spec["name"].endswith(".service"):
            exec_value = values.get("ExecStart", "").strip().strip("{}")
            fields = [part.strip() for part in exec_value.split(";") if part.strip()]
            paths = [part[len("path="):].strip() for part in fields if part.startswith("path=")]
            argv = [part[len("argv[]="):].strip() for part in fields if part.startswith("argv[]=")]
            expected_tokens = shlex.split(spec["directive_value"])
            if len(paths) != 1 or len(argv) != 1 or not expected_tokens:
                raise SystemdLifecycleError(f"systemd ExecStart shape mismatch for {spec['name']}")
            if paths[0] != expected_tokens[0] or argv[0] != spec["directive_value"]:
                raise SystemdLifecycleError(f"systemd ExecStart read-back mismatch for {spec['name']}")
            values["ExecStartIdentity"] = f"path={paths[0]};argv[]={argv[0]}"
        elif spec["directive_name"] == "OnCalendar":
            calendar_property = values.get("TimersCalendar", "")
            marker = "OnCalendar="
            if marker not in calendar_property:
                raise SystemdLifecycleError(f"systemd did not expose a calendar timer for {spec['name']}")
            observed_calendars = [
                part.split(";", 1)[0].strip().rstrip("}").rstrip(",").strip()
                for part in calendar_property.split(marker)[1:]
            ]
            expected_calendar = spec["directive_value"].strip()
            if len(observed_calendars) != 1 or observed_calendars[0] != expected_calendar:
                raise SystemdLifecycleError(f"systemd TimersCalendar read-back mismatch for {spec['name']}")
            if values.get("Unit") != "server-deployment-routing-sources.service":
                raise SystemdLifecycleError("routing source timer does not reference its expected service")
            values["CalendarIdentity"] = observed_calendars[0]
            values["UnitIdentity"] = values["Unit"]
        else:
            raise SystemdLifecycleError("unsupported timer identity directive")
        if require_active and values.get("ActiveState") != "active":
            raise SystemdLifecycleError(f"systemd unit {spec['name']} is not active after activation")
        return values

    def _ensure_not_loaded_elsewhere(self, specs: list[dict[str, Any]]) -> None:
        for spec in specs:
            result = self._run(
                "show", "--no-pager", "--property=Id", "--property=LoadState",
                "--property=FragmentPath", spec["name"], check=False,
            )
            values = dict(line.split("=", 1) for line in (getattr(result, "stdout", "") or "").splitlines() if "=" in line)
            load_state = values.get("LoadState", "unknown")
            fragment = values.get("FragmentPath", "")
            if load_state != "not-found":
                raise SystemdLifecycleError(
                    f"systemd already resolves {spec['name']} from {fragment or 'an unknown fragment'}; explicit adoption is required"
                )
            if getattr(result, "returncode", 1) not in {0, 1}:
                raise SystemdLifecycleError(f"could not establish that {spec['name']} is absent from systemd")

    def _readback(self, specs: list[dict[str, Any]], *, timer_active: bool) -> list[dict[str, Any]]:
        observations = []
        for spec in specs:
            fragment, _payload = self._read_fragment(spec)
            properties = self._show(
                spec,
                require_active=timer_active and spec["name"].endswith(".timer"),
            )
            # Re-open through the same no-follow path walk after systemd's
            # read-back. A replacement during the verification window is drift.
            fragment_after, _payload_after = self._read_fragment(spec)
            if _stat_identity(fragment["stat"]) != _stat_identity(fragment_after["stat"]):
                raise SystemdLifecycleError(f"unit fragment changed during systemd read-back: {spec['name']}")
            if spec["name"].endswith(".timer") and timer_active and properties.get("UnitFileState") != "enabled":
                raise SystemdLifecycleError("routing source timer is not enabled")
            info = fragment["stat"]
            evidence = [
                fragment["evidence"],
                {"kind": "unit_file_owner_uid", "value": str(info.st_uid), "observed_at": utc_now()},
                {"kind": "unit_file_mode", "value": format(stat.S_IMODE(info.st_mode), "04o"), "observed_at": utc_now()},
                {"kind": "unit_file_link_count", "value": str(info.st_nlink), "observed_at": utc_now()},
                {"kind": "unit_file_device", "value": str(info.st_dev), "observed_at": utc_now()},
                {"kind": "unit_file_inode", "value": str(info.st_ino), "observed_at": utc_now()},
                {"kind": "unit_file_mtime_ns", "value": str(info.st_mtime_ns), "observed_at": utc_now()},
                {"kind": "unit_file_ctime_ns", "value": str(info.st_ctime_ns), "observed_at": utc_now()},
                {"kind": "systemd_load_state", "value": properties["LoadState"], "observed_at": utc_now()},
                {"kind": "systemd_fragment_path", "value": properties["FragmentPath"], "observed_at": utc_now()},
                {"kind": "systemd_dropins", "value": properties.get("DropInPaths", "").strip() or "none", "observed_at": utc_now()},
                {"kind": "systemd_active_state", "value": properties.get("ActiveState", "unknown"), "observed_at": utc_now()},
                {"kind": "systemd_unit_file_state", "value": properties.get("UnitFileState", "unknown"), "observed_at": utc_now()},
            ]
            if "ExecStartIdentity" in properties:
                evidence.append({
                    "kind": "systemd_exec_start_identity_sha256",
                    "value": sha256(properties["ExecStartIdentity"].encode("utf-8")),
                    "observed_at": utc_now(),
                })
            if "CalendarIdentity" in properties:
                evidence.extend([
                    {"kind": "systemd_calendar_expression", "value": properties["CalendarIdentity"], "observed_at": utc_now()},
                    {"kind": "systemd_unit_binding", "value": properties["UnitIdentity"], "observed_at": utc_now()},
                ])
            observations.append({"identity": fragment["identity"], "evidence": evidence})
        return observations

    def _reconcile_orphan_temp_hardlink(self, spec: dict[str, Any]) -> None:
        path = self._path(spec)
        parent_fd = _open_directory(self.systemd_dir, self.owner_uid)
        try:
            directory_info = os.fstat(parent_fd)
            try:
                current_directory = self.systemd_dir.stat(follow_symlinks=False)
            except OSError as exc:
                raise SystemdLifecycleError(f"cannot revalidate systemd unit directory: {exc}") from exc
            if (
                not stat.S_ISDIR(current_directory.st_mode)
                or (directory_info.st_dev, directory_info.st_ino)
                != (current_directory.st_dev, current_directory.st_ino)
            ):
                raise SystemdLifecycleError("systemd unit directory changed during hardlink reconciliation")

            try:
                target_info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            if (
                not stat.S_ISREG(target_info.st_mode)
                or target_info.st_uid != self.owner_uid
                or stat.S_IMODE(target_info.st_mode) != 0o644
                or target_info.st_size > MAX_UNIT_BYTES
            ):
                raise SystemdLifecycleError(f"published unit is unsafe during recovery: {path}")
            if target_info.st_nlink == 1:
                return
            if target_info.st_nlink != 2:
                raise SystemdLifecycleError(
                    f"published unit has unexpected hardlink count {target_info.st_nlink}: {path}"
                )

            prefix = f".{path.name}."
            suffix = ".tmp"
            matches: list[str] = []
            for name in os.listdir(parent_fd):
                if not name.startswith(prefix) or not name.endswith(suffix):
                    continue
                token = name[len(prefix):-len(suffix)]
                if len(token) != 24 or any(character not in "0123456789abcdef" for character in token):
                    continue
                try:
                    candidate_info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if (
                    stat.S_ISREG(candidate_info.st_mode)
                    and candidate_info.st_uid == self.owner_uid
                    and stat.S_IMODE(candidate_info.st_mode) == 0o644
                    and candidate_info.st_nlink == 2
                    and (candidate_info.st_dev, candidate_info.st_ino)
                    == (target_info.st_dev, target_info.st_ino)
                ):
                    matches.append(name)
            if len(matches) != 1:
                raise SystemdLifecycleError(
                    f"cannot identify one exact orphaned unit staging hardlink for {path}"
                )

            fd = os.open(
                path.name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0),
                dir_fd=parent_fd,
            )
            try:
                opened = os.fstat(fd)
                if (opened.st_dev, opened.st_ino) != (target_info.st_dev, target_info.st_ino):
                    raise SystemdLifecycleError(f"published unit changed during recovery: {path}")
                payload = bytearray()
                while True:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        break
                    payload.extend(chunk)
                    if len(payload) > MAX_UNIT_BYTES:
                        raise SystemdLifecycleError(f"published unit exceeds size limit: {path}")
            finally:
                os.close(fd)
            if bytes(payload) != spec["content"].encode("utf-8"):
                raise SystemdLifecycleError(
                    f"orphaned unit staging hardlink does not match the recorded unit: {path}"
                )

            candidate = matches[0]
            current_candidate = os.stat(candidate, dir_fd=parent_fd, follow_symlinks=False)
            if (
                (current_candidate.st_dev, current_candidate.st_ino)
                != (target_info.st_dev, target_info.st_ino)
                or current_candidate.st_nlink != 2
            ):
                raise SystemdLifecycleError(f"orphaned unit staging link changed during recovery: {candidate}")
            os.unlink(candidate, dir_fd=parent_fd)
            os.fsync(parent_fd)
            final_info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
            if (
                (final_info.st_dev, final_info.st_ino) != (target_info.st_dev, target_info.st_ino)
                or final_info.st_nlink != 1
            ):
                raise SystemdLifecycleError(f"unit hardlink reconciliation did not converge: {path}")
            current_directory = self.systemd_dir.stat(follow_symlinks=False)
            if (current_directory.st_dev, current_directory.st_ino) != (
                directory_info.st_dev, directory_info.st_ino
            ):
                raise SystemdLifecycleError("systemd unit directory changed during hardlink reconciliation")
        except OSError as exc:
            raise SystemdLifecycleError(f"cannot reconcile interrupted unit publication: {exc}") from exc
        finally:
            os.close(parent_fd)

    def _publish_create_only(self, spec: dict[str, Any]) -> None:
        path = self._path(spec)
        parent_fd = _open_directory(self.systemd_dir, self.owner_uid)
        temp_name = f".{path.name}.{secrets.token_hex(12)}.tmp"
        fd = -1
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
            fd = os.open(temp_name, flags, 0o600, dir_fd=parent_fd)
            os.fchmod(fd, 0o644)
            payload = spec["content"].encode("utf-8")
            view = memoryview(payload)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise SystemdLifecycleError("short write while creating systemd unit")
                view = view[written:]
            os.fsync(fd)
            os.close(fd)
            fd = -1
            # link() is create-only: an unexpected existing unit is never overwritten.
            os.link(temp_name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
            self.fault_hook("after_unit_link_before_temp_unlink")
            os.unlink(temp_name, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except Exception:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(temp_name, dir_fd=parent_fd)
            except OSError:
                pass
            raise
        finally:
            os.close(parent_fd)

    def _new_record(
        self, spec: dict[str, Any], operation_id: str, method: str, attestation_id: str | None
    ) -> dict[str, Any]:
        expected = spec["content"].encode("utf-8")
        return {
            "resource_id": str(uuid.uuid4()),
            "resource_type": "systemd_unit",
            "component": COMPONENT,
            "provider": PROVIDER,
            "identity": {
                "unit_name": spec["name"],
                "fragment_path": str(self._path(spec)),
                "fragment_sha256": sha256(expected),
                "directive_name": spec["directive_name"],
                "directive_sha256": sha256(spec["directive_value"].encode("utf-8")),
            },
            "ownership": {
                "method": method,
                "operation_id": operation_id,
                "workflow": "routing_source_auto_update",
                "recorded_at": utc_now(),
                "attestation_id": attestation_id,
            },
            "evidence": [],
            "lifecycle": "PLANNED",
        }

    @staticmethod
    def _find_records(document: dict[str, Any], specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        names = {spec["name"] for spec in specs}
        records = [
            record for record in document["resources"]
            if record["resource_type"] == "systemd_unit"
            and record["component"] == COMPONENT
            and record["identity"]["unit_name"] in names
        ]
        return records

    @staticmethod
    def _stable_evidence(items: list[dict[str, Any]]) -> dict[str, str]:
        return {
            item["kind"]: item["value"]
            for item in items
            if item["kind"] in STABLE_EVIDENCE_KINDS
        }

    def _assert_stable_evidence(
        self,
        records: list[dict[str, Any]],
        observations: list[dict[str, Any]],
        *,
        require_existing: bool = False,
    ) -> None:
        for record in records:
            observed = next(
                item for item in observations
                if item["identity"]["unit_name"] == record["identity"]["unit_name"]
            )
            previous = self._stable_evidence(record["evidence"])
            current = self._stable_evidence(observed["evidence"])
            if require_existing and not previous:
                raise SystemdLifecycleError("ACTIVE ownership record has no stable read-back evidence")
            if previous and previous != current:
                raise SystemdLifecycleError(
                    f"stable systemd/file identity evidence drifted for {record['identity']['unit_name']}"
                )

    def _save_state(self, records: list[dict[str, Any]], lifecycle: str, observations: list[dict[str, Any]] | None = None) -> str:
        document, revision = self.store.load()
        ids = {record["resource_id"] for record in records}
        found = [record for record in document["resources"] if record["resource_id"] in ids]
        if len(found) != len(ids):
            raise LedgerConflictError("ownership records changed while systemd lifecycle was running")
        for record in found:
            original = next(item for item in records if item["resource_id"] == record["resource_id"])
            if record["identity"] != original["identity"] or record["ownership"] != original["ownership"]:
                raise LedgerConflictError("ownership identity or provenance changed during systemd operation")
            if record["lifecycle"] != original["lifecycle"] and not (
                lifecycle == "RECOVERY_REQUIRED"
                and record["lifecycle"] in {"PLANNED", "ACTIVE", "RECOVERY_REQUIRED"}
            ):
                raise LedgerConflictError("ownership lifecycle changed during systemd operation")
            record["lifecycle"] = lifecycle
            if observations is not None:
                match = next(item for item in observations if item["identity"]["unit_name"] == record["identity"]["unit_name"])
                record["evidence"] = match["evidence"]
        return self.store.save(document, expected_digest=revision)

    def _mark_recovery(self, records: list[dict[str, Any]]) -> None:
        try:
            self._save_state(records, "RECOVERY_REQUIRED")
        except Exception as exc:
            raise SystemdLifecycleError(
                f"resource operation is uncertain and RECOVERY_REQUIRED could not be persisted: {exc}"
            ) from exc

    def verify_active(self, specs: list[dict[str, Any]]) -> dict[str, Any]:
        """Verify and authorize scheduled execution; drift is persisted as recovery-required."""
        self._validate_specs(specs)
        with self._operation_lock():
            document, _revision = self.store.load()
            records = self._find_records(document, specs)
            expected_names = {spec["name"] for spec in specs}
            if {r["identity"]["unit_name"] for r in records} != expected_names:
                self._mark_recovery(records)
                raise SystemdLifecycleError("scheduled execution has no complete ownership record set")
            if any(record["lifecycle"] != "ACTIVE" for record in records):
                self._mark_recovery(records)
                raise SystemdLifecycleError("scheduled execution is blocked by non-ACTIVE ownership state")
            try:
                for record in records:
                    spec = next(item for item in specs if item["name"] == record["identity"]["unit_name"])
                    expected = self._new_record(
                        spec, record["ownership"]["operation_id"],
                        record["ownership"]["method"], record["ownership"]["attestation_id"],
                    )
                    if record["identity"] != expected["identity"]:
                        raise SystemdLifecycleError("scheduled unit identity differs from its ownership record")
                observations = self._readback(specs, timer_active=True)
                self._assert_stable_evidence(records, observations, require_existing=True)
                return {"status": "VERIFIED_ACTIVE", "resources": [
                    item["identity"]["unit_name"] for item in observations
                ]}
            except Exception as exc:
                self._mark_recovery(records)
                if isinstance(exc, SystemdLifecycleError):
                    raise
                raise SystemdLifecycleError(f"scheduled unit verification is uncertain: {exc}") from exc

    def activate(
        self, specs: list[dict[str, Any]], *,
        persist_enabled: Callable[[], None],
        persist_disabled: Callable[[], None] | None = None,
        verify_disabled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        with self._operation_lock():
            return self._activate_locked(
                specs, persist_enabled=persist_enabled,
                persist_disabled=persist_disabled, verify_disabled=verify_disabled,
            )

    def _compensate_activation(
        self, specs: list[dict[str, Any]], records: list[dict[str, Any]], *,
        persist_disabled: Callable[[], None] | None,
        verify_disabled: Callable[[], bool] | None,
    ) -> tuple[bool, str]:
        """Roll back an activation attempt and prove the resulting disabled state."""
        failures: list[str] = []
        observations = None
        config_verified = False
        timer = next(spec for spec in specs if spec["name"].endswith(".timer"))
        try:
            self._run("disable", "--now", timer["name"], check=False)
            self.fault_hook("after_compensation_disable")
        except Exception as exc:
            failures.append(f"disable request: {exc}")
        persist_error = None
        if persist_disabled is None:
            failures.append("disabled-config persistence callback was not supplied")
        else:
            try:
                persist_disabled()
            except Exception as exc:
                persist_error = exc
        try:
            self.fault_hook("after_compensation_config_persisted")
        except Exception as exc:
            failures.append(f"disabled-config persistence boundary: {exc}")
        try:
            properties = self._show(timer)
            if properties.get("ActiveState") != "inactive":
                raise SystemdLifecycleError("timer ActiveState is not inactive")
            if properties.get("UnitFileState") != "disabled":
                raise SystemdLifecycleError("timer UnitFileState is not disabled")
        except Exception as exc:
            failures.append(f"timer state read-back: {exc}")

        # Configuration verification is independent: a failed systemd query
        # must not suppress the attempt to establish the persisted config state.
        try:
            if verify_disabled is None or verify_disabled() is not True:
                raise SystemdLifecycleError("independent config read-back did not confirm enabled=false")
            config_verified = True
            self.fault_hook("after_compensation_config_readback")
        except Exception as exc:
            failures.append(f"disabled-config read-back: {exc}")

        try:
            observations = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(
                records, observations,
                require_existing=any(bool(self._stable_evidence(r["evidence"])) for r in records),
            )
            timer_observation = next(
                item for item in observations
                if item["identity"]["unit_name"] == timer["name"]
            )
            evidence = {item["kind"]: item["value"] for item in timer_observation["evidence"]}
            if evidence.get("systemd_active_state") != "inactive":
                raise SystemdLifecycleError("timer state changed during compensation read-back")
            if evidence.get("systemd_unit_file_state") != "disabled":
                raise SystemdLifecycleError("timer enablement changed during compensation read-back")
            self.fault_hook("after_compensation_readback")
        except Exception as exc:
            failures.append(f"fragment/systemd identity read-back: {exc}")
        try:
            self._save_state(records, "RECOVERY_REQUIRED", observations)
            self.fault_hook("after_compensation_recovery_commit")
        except Exception as exc:
            failures.append(f"recovery evidence persistence: {exc}")
            try:
                self._mark_recovery(records)
            except Exception as marker_exc:
                failures.append(f"RECOVERY_REQUIRED fallback persistence: {marker_exc}")
        if persist_error is not None and not config_verified:
            failures.append(f"disabled-config persistence: {persist_error}")
        if failures:
            return False, "; ".join(failures)
        return True, "timer inactive/disabled, disabled config and exact unit identities independently verified; RECOVERY_REQUIRED evidence persisted"

    def _activate_locked(
        self, specs: list[dict[str, Any]], *,
        persist_enabled: Callable[[], None],
        persist_disabled: Callable[[], None] | None = None,
        verify_disabled: Callable[[], bool] | None = None,
        _recovery_authorized: bool = False,
    ) -> dict[str, Any]:
        self._validate_specs(specs)
        if self.effective_uid() != self.owner_uid:
            raise SystemdLifecycleError("systemd resource lifecycle must run as the trusted owner")
        if not specs or sum(spec["name"].endswith(".timer") for spec in specs) != 1:
            raise SystemdLifecycleError("pilot activation requires a non-empty unit set with exactly one timer")
        document, revision = self.store.load()
        records = self._find_records(document, specs)
        expected_names = {spec["name"] for spec in specs}
        if records:
            if {r["identity"]["unit_name"] for r in records} != expected_names:
                self._mark_recovery(records)
                raise SystemdLifecycleError("partial ownership ledger record set; manual recovery required")
            if any(r["lifecycle"] == "RECOVERY_REQUIRED" for r in records):
                self._mark_recovery(records)
                raise SystemdLifecycleError("routing source units require explicit recovery before retry")
            if any(r["lifecycle"] == "PLANNED" for r in records) and not _recovery_authorized:
                self._save_state(records, "RECOVERY_REQUIRED")
                raise SystemdLifecycleError("an interrupted PLANNED operation was found; run explicit recovery")
            if any(r["lifecycle"] not in {"PLANNED", "ACTIVE"} for r in records):
                self._mark_recovery(records)
                raise SystemdLifecycleError("routing source unit ledger state is not activatable")
            for record in records:
                spec = next(s for s in specs if s["name"] == record["identity"]["unit_name"])
                expected = self._new_record(spec, record["ownership"]["operation_id"], record["ownership"]["method"], record["ownership"]["attestation_id"])
                if record["identity"] != expected["identity"]:
                    self._mark_recovery(records)
                    raise SystemdLifecycleError(f"ownership identity does not match expected unit {spec['name']}")
        else:
            # Existing files or vendor units are never silently taken over.
            self._ensure_not_loaded_elsewhere(specs)
            for spec in specs:
                path = self._path(spec)
                if path.exists() or path.is_symlink():
                    raise SystemdLifecycleError(f"unmanaged systemd unit exists; explicit adoption required: {path}")
            operation_id = str(uuid.uuid4())
            records = [self._new_record(spec, operation_id, "CREATED", None) for spec in specs]
            document["resources"].extend(records)
            self.store.save(document, expected_digest=revision)
        timer_enable_attempted = False
        enabled_config_attempted = False
        enabled_config_published = False
        try:
            self.fault_hook("after_planned")
            for index, spec in enumerate(specs):
                path = self._path(spec)
                if path.exists() or path.is_symlink():
                    self._read_fragment(spec)
                elif any(
                    r["ownership"]["method"] == "ADOPTED"
                    or r["lifecycle"] == "ACTIVE"
                    or bool(self._stable_evidence(r["evidence"]))
                    for r in records
                    if r["identity"]["unit_name"] == spec["name"]
                ):
                    raise SystemdLifecycleError(f"previously observed or adopted unit fragment is missing; refusing implicit recreation: {path}")
                else:
                    # A missing fragment may be completed only for a PLANNED
                    # create operation that has never been read back.
                    self._ensure_not_loaded_elsewhere([spec])
                    self._publish_create_only(spec)
                self.fault_hook(f"after_unit_create_{index}")
            self._run("daemon-reload")
            self.fault_hook("after_daemon_reload")
            # Resolve the units from systemd before enabling the timer. A
            # successful daemon-reload alone is not identity evidence.
            pre_enable_observations = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(
                records, pre_enable_observations,
                require_existing=any(record["lifecycle"] == "ACTIVE" for record in records),
            )
            # Persist the independent systemd/file read-back while still
            # PLANNED. ACTIVE is reserved for the post-enable verification.
            if any(record["lifecycle"] == "PLANNED" for record in records):
                self._save_state(records, "PLANNED", pre_enable_observations)
                for record in records:
                    match = next(item for item in pre_enable_observations
                                 if item["identity"]["unit_name"] == record["identity"]["unit_name"])
                    record["evidence"] = match["evidence"]
            self.fault_hook("after_pre_enable_readback")
            timer = next(spec for spec in specs if spec["name"].endswith(".timer"))
            timer_enable_attempted = True
            self._run("enable", "--now", timer["name"])
            self.fault_hook("after_enable")
            enabled_config_attempted = True
            persist_enabled()
            enabled_config_published = True
            self.fault_hook("after_config_persisted")
            observations = self._readback(specs, timer_active=True)
            self._assert_stable_evidence(records, observations)
            self.fault_hook("after_readback")
            self._save_state(records, "ACTIVE", observations)
            self.fault_hook("after_active_commit")
            return {"status": "ACTIVE", "ownership_lifecycle": "ACTIVE", "scheduler_state": "ENABLED",
                    "operation_id": records[0]["ownership"]["operation_id"],
                    "resources": [r["identity"]["unit_name"] for r in records]}
        except Exception as exc:
            if timer_enable_attempted or enabled_config_attempted or enabled_config_published:
                compensated, detail = self._compensate_activation(
                    specs, records, persist_disabled=persist_disabled,
                    verify_disabled=verify_disabled,
                )
                if compensated:
                    message = f"activation failed: {exc}; compensation confirmed: {detail}"
                else:
                    message = f"activation failed: {exc}; compensation is incomplete/uncertain: {detail}"
                raise SystemdLifecycleError(message) from exc
            try:
                self._mark_recovery(records)
            except Exception as recovery_exc:
                raise SystemdLifecycleError(
                    f"activation failed: {exc}; RECOVERY_REQUIRED persistence also failed: {recovery_exc}"
                ) from exc
            if isinstance(exc, SystemdLifecycleError):
                raise
            raise SystemdLifecycleError(f"systemd resource operation requires recovery: {exc}") from exc

    def disable(self, specs: list[dict[str, Any]], *, persist_disabled: Callable[[], None]) -> dict[str, Any]:
        with self._operation_lock():
            return self._disable_locked(specs, persist_disabled=persist_disabled)

    def _disable_locked(self, specs: list[dict[str, Any]], *, persist_disabled: Callable[[], None]) -> dict[str, Any]:
        self._validate_specs(specs)
        if self.effective_uid() != self.owner_uid:
            raise SystemdLifecycleError("systemd resource lifecycle must run as the trusted owner")
        document, _revision = self.store.load()
        records = self._find_records(document, specs)
        if not records:
            if any(self._path(spec).exists() or self._path(spec).is_symlink() for spec in specs):
                raise SystemdLifecycleError("unmanaged routing source units were found; they will be preserved")
            persist_disabled()
            return {"status": "DISABLED_UNMANAGED", "ownership_lifecycle": "UNMANAGED",
                    "scheduler_state": "DISABLED", "resources": []}
        if {r["identity"]["unit_name"] for r in records} != {s["name"] for s in specs}:
            self._mark_recovery(records)
            raise SystemdLifecycleError("partial ownership ledger record set; refusing to disable")
        if any(r["lifecycle"] != "ACTIVE" for r in records):
            self._mark_recovery(records)
            raise SystemdLifecycleError("routing source units are not in ACTIVE ownership state")
        try:
            observations_before = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(records, observations_before, require_existing=True)
            # Durable intent precedes the external config write and systemd
            # mutation. A SIGKILL from this point is recoverable as DISABLE.
            self._save_state(records, "RECOVERY_REQUIRED", observations_before)
            self.fault_hook("after_disable_intent")
            persist_disabled()
            self.fault_hook("after_disable_config_persisted")
            timer = next(spec for spec in specs if spec["name"].endswith(".timer"))
            self._run("disable", "--now", timer["name"])
            result = self._run(
                "show", "--no-pager", "--property=Id",
                "--property=ActiveState", "--property=UnitFileState", timer["name"],
            )
            values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            if (
                values.get("Id") != timer["name"]
                or values.get("ActiveState") != "inactive"
                or values.get("UnitFileState") != "disabled"
            ):
                raise SystemdLifecycleError(
                    "timer disable could not be verified: expected ActiveState=inactive and UnitFileState=disabled"
                )
            observations_after = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(records, observations_after, require_existing=True)
            self._save_state(records, "ACTIVE", observations_after)
            return {"status": "DISABLED", "ownership_lifecycle": "ACTIVE",
                    "scheduler_state": "DISABLED", "resources": [r["identity"]["unit_name"] for r in records]}
        except Exception as exc:
            self._mark_recovery(records)
            if isinstance(exc, SystemdLifecycleError):
                raise
            raise SystemdLifecycleError(f"timer disable result is uncertain: {exc}") from exc

    def recover(
        self, specs: list[dict[str, Any]], *, persist_enabled: Callable[[], None],
        persist_disabled: Callable[[], None] | None = None,
        verify_disabled: Callable[[], bool] | None = None,
        confirmation: str,
    ) -> dict[str, Any]:
        with self._operation_lock():
            return self._recover_locked(
                specs, persist_enabled=persist_enabled,
                persist_disabled=persist_disabled, verify_disabled=verify_disabled,
                confirmation=confirmation,
            )

    def _recover_locked(
        self, specs: list[dict[str, Any]], *,
        persist_enabled: Callable[[], None],
        persist_disabled: Callable[[], None] | None = None,
        verify_disabled: Callable[[], bool] | None = None,
        confirmation: str,
    ) -> dict[str, Any]:
        """Resume only the exact previously journaled pilot operation."""
        self._validate_specs(specs)
        if confirmation != "RECOVER server-deployment-routing-sources.timer ENABLE":
            raise SystemdLifecycleError("typed recovery confirmation did not match the pilot resource")
        if self.effective_uid() != self.owner_uid:
            raise SystemdLifecycleError("recovery must run as the trusted owner")
        document, revision = self.store.load()
        records = self._find_records(document, specs)
        expected_names = {spec["name"] for spec in specs}
        if {r["identity"]["unit_name"] for r in records} != expected_names:
            self._mark_recovery(records)
            raise SystemdLifecycleError("no complete ownership record set exists for recovery")
        if any(r["lifecycle"] not in {"PLANNED", "RECOVERY_REQUIRED"} for r in records):
            self._mark_recovery(records)
            raise SystemdLifecycleError("only PLANNED or RECOVERY_REQUIRED pilot records can be recovered")
        for record in records:
            spec = next(item for item in specs if item["name"] == record["identity"]["unit_name"])
            expected = self._new_record(
                spec, record["ownership"]["operation_id"],
                record["ownership"]["method"], record["ownership"]["attestation_id"],
            )
            if record["identity"] != expected["identity"]:
                self._mark_recovery(records)
                raise SystemdLifecycleError("recorded resource identity no longer matches the recovery plan")
        # A SIGKILL between link(2) and unlink(2) leaves the published unit
        # and its exact private staging name as two links to one inode. Reconcile
        # only that narrow, content-verified publication window before readback.
        for spec in specs:
            self._reconcile_orphan_temp_hardlink(spec)
        for record in records:
            record["lifecycle"] = "PLANNED"
        self.store.save(document, expected_digest=revision)
        return self._activate_locked(
            specs, persist_enabled=persist_enabled,
            persist_disabled=persist_disabled, verify_disabled=verify_disabled,
            _recovery_authorized=True,
        )

    def recover_disable(
        self, specs: list[dict[str, Any]], *, persist_disabled: Callable[[], None],
        confirmation: str,
    ) -> dict[str, Any]:
        with self._operation_lock():
            return self._recover_disable_locked(specs, persist_disabled=persist_disabled, confirmation=confirmation)

    def _recover_disable_locked(
        self,
        specs: list[dict[str, Any]],
        *,
        persist_disabled: Callable[[], None],
        confirmation: str,
    ) -> dict[str, Any]:
        """Finish a previously uncertain disable without deleting resources."""
        self._validate_specs(specs)
        if confirmation != "RECOVER server-deployment-routing-sources.timer DISABLE":
            raise SystemdLifecycleError("typed disable-recovery confirmation did not match the pilot resource")
        if self.effective_uid() != self.owner_uid:
            raise SystemdLifecycleError("recovery must run as the trusted owner")
        document, _revision = self.store.load()
        records = self._find_records(document, specs)
        expected_names = {spec["name"] for spec in specs}
        if {r["identity"]["unit_name"] for r in records} != expected_names:
            self._mark_recovery(records)
            raise SystemdLifecycleError("no complete ownership record set exists for disable recovery")
        if any(r["lifecycle"] != "RECOVERY_REQUIRED" for r in records):
            self._mark_recovery(records)
            raise SystemdLifecycleError("disable recovery requires RECOVERY_REQUIRED ownership records")
        for record in records:
            spec = next(item for item in specs if item["name"] == record["identity"]["unit_name"])
            expected = self._new_record(
                spec, record["ownership"]["operation_id"],
                record["ownership"]["method"], record["ownership"]["attestation_id"],
            )
            if record["identity"] != expected["identity"]:
                self._mark_recovery(records)
                raise SystemdLifecycleError("recorded resource identity no longer matches the disable recovery plan")
        try:
            observations_before = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(records, observations_before, require_existing=True)
            persist_disabled()
            timer = next(spec for spec in specs if spec["name"].endswith(".timer"))
            self._run("disable", "--now", timer["name"])
            result = self._run(
                "show", "--no-pager", "--property=Id", "--property=ActiveState",
                "--property=UnitFileState", timer["name"]
            )
            values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            if (
                values.get("Id") != timer["name"]
                or values.get("ActiveState") != "inactive"
                or values.get("UnitFileState") != "disabled"
            ):
                raise SystemdLifecycleError(
                    "timer disable could not be verified: expected ActiveState=inactive and UnitFileState=disabled"
                )
            observations_after = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(records, observations_after, require_existing=True)
            self._save_state(records, "ACTIVE", observations_after)
            return {"status": "DISABLED", "ownership_lifecycle": "ACTIVE",
                    "scheduler_state": "DISABLED", "operation_id": records[0]["ownership"]["operation_id"],
                    "resources": [r["identity"]["unit_name"] for r in records]}
        except Exception as exc:
            self._mark_recovery(records)
            if isinstance(exc, SystemdLifecycleError):
                raise
            raise SystemdLifecycleError(f"disable recovery result is uncertain: {exc}") from exc

    def adopt(self, specs: list[dict[str, Any]], *, attestation_id: str, confirmation: str) -> dict[str, Any]:
        with self._operation_lock():
            return self._adopt_locked(specs, attestation_id=attestation_id, confirmation=confirmation)

    def _adopt_locked(self, specs: list[dict[str, Any]], *, attestation_id: str, confirmation: str) -> dict[str, Any]:
        """Adopt exact matching fragments only after an exact typed confirmation."""
        self._validate_specs(specs)
        if confirmation != "ADOPT server-deployment-routing-sources.timer":
            raise SystemdLifecycleError("typed adoption confirmation did not match the pilot resource")
        if self.effective_uid() != self.owner_uid:
            raise SystemdLifecycleError("adoption must run as the trusted owner")
        try:
            parsed_attestation = uuid.UUID(attestation_id)
            if str(parsed_attestation) != attestation_id:
                raise ValueError("non-canonical UUID")
        except (ValueError, TypeError) as exc:
            raise SystemdLifecycleError("adoption attestation must be a canonical UUID") from exc
        document, revision = self.store.load()
        existing_records = self._find_records(document, specs)
        if existing_records:
            if {r["identity"]["unit_name"] for r in existing_records} != {s["name"] for s in specs}:
                self._mark_recovery(existing_records)
                raise SystemdLifecycleError("partial ownership ledger record set blocks adoption")
            raise SystemdLifecycleError("a routing source unit already has an ownership record")
        operation_id = str(uuid.uuid4())
        records = [self._new_record(spec, operation_id, "ADOPTED", attestation_id) for spec in specs]
        observations = self._readback(specs, timer_active=False)
        for record in records:
            observed = next(item for item in observations if item["identity"]["unit_name"] == record["identity"]["unit_name"])
            if observed["identity"] != record["identity"]:
                raise SystemdLifecycleError("live unit identity does not match the expected routing source unit")
        document["resources"].extend(records)
        self.store.save(document, expected_digest=revision)
        try:
            self._save_state(records, "PLANNED", observations)
            for record in records:
                match = next(item for item in observations
                             if item["identity"]["unit_name"] == record["identity"]["unit_name"])
                record["evidence"] = match["evidence"]
            self.fault_hook("after_adoption_planned")
            observations = self._readback(specs, timer_active=False)
            self._assert_stable_evidence(records, observations, require_existing=True)
            self.fault_hook("after_adoption_readback")
            self._save_state(records, "ACTIVE", observations)
            return {"status": "ADOPTED", "ownership_lifecycle": "ACTIVE",
                    "scheduler_state": "PRESERVED", "operation_id": operation_id,
                    "resources": [r["identity"]["unit_name"] for r in records]}
        except Exception as exc:
            self._mark_recovery(records)
            raise SystemdLifecycleError(f"adoption result is uncertain: {exc}") from exc


def shutil_which_systemctl() -> str | None:
    import shutil
    return shutil.which("systemctl")



def open_or_initialize_ownership_store(
    state_dir: str | os.PathLike[str],
    systemd_dir: str | os.PathLike[str],
    unit_names: tuple[str, ...],
    *,
    owner_uid: int = OWNER_UID,
) -> OwnershipLedgerStore:
    """Open the ledger, initializing it only for a demonstrably clean pilot.

    A missing ledger inside an existing ownership directory is corruption or
    loss, never a reason to create a replacement. Existing unit files also
    block first-time initialization and must use the explicit adoption flow.
    """
    state_path = Path(state_dir)
    state_fd = _open_directory(state_path, owner_uid)
    created = False
    try:
        try:
            info = os.stat("ownership", dir_fd=state_fd, follow_symlinks=False)
        except FileNotFoundError:
            unit_fd = _open_directory(Path(systemd_dir), owner_uid)
            try:
                for name in unit_names:
                    try:
                        os.stat(name, dir_fd=unit_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    raise SystemdLifecycleError(
                        f"existing {name} prevents automatic ledger initialization; inspect and explicitly adopt"
                    )
            finally:
                os.close(unit_fd)
            os.mkdir("ownership", mode=0o700, dir_fd=state_fd)
            os.fsync(state_fd)
            created = True
        else:
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner_uid or stat.S_IMODE(info.st_mode) != 0o700:
                raise SystemdLifecycleError("ownership ledger directory must be trusted-owner mode 0700")
    finally:
        os.close(state_fd)

    store = OwnershipLedgerStore(state_path / "ownership", _owner_uid=owner_uid)
    if created:
        try:
            store.initialize()
        except Exception as exc:
            raise SystemdLifecycleError(f"new ownership ledger initialization failed: {exc}") from exc
    else:
        store.load()
    return store



def initialize_empty_ownership_store(
    state_dir: str | os.PathLike[str], *, owner_uid: int = OWNER_UID
) -> OwnershipLedgerStore:
    """Explicitly initialize an empty ledger; never replace or repair one."""
    state_path = Path(state_dir)
    state_fd = _open_directory(state_path, owner_uid)
    created = False
    try:
        try:
            info = os.stat("ownership", dir_fd=state_fd, follow_symlinks=False)
        except FileNotFoundError:
            os.mkdir("ownership", mode=0o700, dir_fd=state_fd)
            os.fsync(state_fd)
            created = True
        else:
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner_uid or stat.S_IMODE(info.st_mode) != 0o700:
                raise SystemdLifecycleError("ownership ledger directory must be trusted-owner mode 0700")
    finally:
        os.close(state_fd)
    store = OwnershipLedgerStore(state_path / "ownership", _owner_uid=owner_uid)
    if not created:
        try:
            store.load()
        except LedgerNotFoundError as exc:
            raise SystemdLifecycleError("ownership directory exists but ledger is missing; refusing implicit reinitialization") from exc
        raise SystemdLifecycleError("ownership ledger is already initialized")
    try:
        store.initialize()
    except Exception as exc:
        raise SystemdLifecycleError(f"ownership ledger initialization failed: {exc}") from exc
    return store
