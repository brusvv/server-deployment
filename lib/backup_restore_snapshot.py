#!/usr/bin/env python3
"""Private before-state snapshot for a future transactional Restore operation.

This module is deliberately not wired to restore_backup(). It creates a
verified operation-scoped snapshot from a digest-bound read-only plan, but
does not publish destinations, update the operation journal, apply changes,
or perform rollback.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from typing import Any

from backup_archive import MAX_SINGLE_FILE_BYTES, MAX_TOTAL_FILE_BYTES
from backup_restore_plan import (
    RestorePlanError,
    _canonical_json,
    _metadata,
    _normalize_root_specs,
    revalidate_restore_plan,
)

OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SNAPSHOT_PREFIX = ".sd-restore-before-"
CHUNK_SIZE = 1024 * 1024


class RestoreSnapshotError(RuntimeError):
    """Snapshot failed; any created operation directory is preserved as evidence."""


def _open_dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_root_path(path: str) -> int:
    if not isinstance(path, str) or not path.startswith("/"):
        raise RestoreSnapshotError("filesystem_root must be absolute")
    normalized = os.path.normpath(path)
    if normalized != path and not (path.endswith("/") and normalized == path.rstrip("/")):
        raise RestoreSnapshotError(f"filesystem_root is not canonical: {path!r}")
    fd = os.open("/", _open_dir_flags())
    try:
        for component in normalized.split("/")[1:]:
            if not component:
                continue
            next_fd = os.open(component, _open_dir_flags(), dir_fd=fd)
            os.close(fd)
            fd = next_fd
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            raise RestoreSnapshotError("filesystem_root is not a directory")
        return fd
    except Exception:
        os.close(fd)
        raise


def _open_child_dir(parent_fd: int, name: str, expected_device: int | None = None) -> int:
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise RestoreSnapshotError(f"invalid destination path component: {name!r}")
    try:
        fd = os.open(name, _open_dir_flags(), dir_fd=parent_fd)
    except OSError as exc:
        raise RestoreSnapshotError(f"cannot safely open destination directory {name!r}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise RestoreSnapshotError(f"destination component is not a directory: {name!r}")
        if expected_device is not None and st.st_dev != expected_device:
            raise RestoreSnapshotError(f"destination path crosses filesystem boundary at {name!r}")
        if stat.S_IMODE(st.st_mode) & 0o022:
            raise RestoreSnapshotError(f"destination directory is group/world-writable: {name!r}")
        return fd
    except Exception:
        os.close(fd)
        raise


def _open_dir_chain(
    base_fd: int,
    components: list[str],
    expected_chain: list[dict[str, Any]] | None = None,
    *,
    expected_device: int | None = None,
) -> tuple[int, list[dict[str, int]]]:
    current_fd = os.dup(base_fd)
    identities: list[dict[str, int]] = []
    try:
        for index, component in enumerate(components):
            child_fd = _open_child_dir(current_fd, component, expected_device)
            child_st = os.fstat(child_fd)
            child_meta = _metadata(child_st)
            if expected_chain is not None:
                if index >= len(expected_chain) or child_meta != expected_chain[index]:
                    os.close(child_fd)
                    raise RestoreSnapshotError(
                        f"destination directory identity differs from approved plan at {component!r}"
                    )
            identities.append(child_meta)
            os.close(current_fd)
            current_fd = child_fd
        if expected_chain is not None and len(identities) != len(expected_chain):
            raise RestoreSnapshotError("destination directory chain differs from approved plan")
        return current_fd, identities
    except Exception:
        os.close(current_fd)
        raise


def _open_roots(
    filesystem_root: str,
    root_specs: list[dict[str, str]],
    expected_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[int], int]:
    fs_fd = _open_root_path(filesystem_root)
    opened: list[int] = []
    records: list[dict[str, Any]] = []
    try:
        expected_root_meta = expected_records[0].get("filesystem_root_identity") if expected_records else None
        # The filesystem-root identity is checked by the caller before invoking this helper.
        for spec, expected in zip(root_specs, expected_records):
            parts = spec["parts"]
            if spec["kind"] == "directory":
                expected_chain = expected.get("chain", [])
                root_fd, chain = _open_dir_chain(
                    fs_fd, parts, expected_chain, expected_device=None
                )
                opened.append(root_fd)
                root_st = os.fstat(root_fd)
                if _metadata(root_st) != expected.get("identity"):
                    raise RestoreSnapshotError(f"configured directory root changed: {spec['path']}")
                records.append({
                    "spec": spec, "fd": root_fd, "parent_fd": None,
                    "basename": None, "identity": _metadata(root_st),
                    "parent_identity": None, "chain": chain, "exists": True,
                })
                continue

            parent_parts = parts[:-1]
            parent_chain_expected = expected.get("chain", [])
            parent_fd, chain = _open_dir_chain(
                fs_fd, parent_parts, parent_chain_expected, expected_device=None
            )
            opened.append(parent_fd)
            parent_st = os.fstat(parent_fd)
            if _metadata(parent_st) != expected.get("parent_identity"):
                raise RestoreSnapshotError(f"configured file-root parent changed: {spec['path']}")
            basename = parts[-1]
            try:
                entry_st = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                entry_st = None
            if (entry_st is not None) != bool(expected.get("exists")):
                raise RestoreSnapshotError(f"configured file-root existence changed: {spec['path']}")
            if entry_st is not None:
                if not stat.S_ISREG(entry_st.st_mode) or entry_st.st_nlink != 1:
                    raise RestoreSnapshotError(f"configured file root is not a regular single-link file: {spec['path']}")
                if _metadata(entry_st) != expected.get("identity"):
                    raise RestoreSnapshotError(f"configured file root changed: {spec['path']}")
            records.append({
                "spec": spec, "fd": None, "parent_fd": parent_fd,
                "basename": basename,
                "identity": _metadata(entry_st) if entry_st is not None else None,
                "parent_identity": _metadata(parent_st),
                "chain": chain, "exists": entry_st is not None,
            })
        return records, opened, fs_fd
    except Exception:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass
        os.close(fs_fd)
        raise


def _select_root(member_path: str, roots: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    for root in roots:
        relative = root["relative"]
        if root["kind"] == "file" and member_path.startswith(relative + "/"):
            raise RestoreSnapshotError(f"archive member is nested below a configured file root: {member_path}")
    exact_file = next(
        (root for root in roots if root["kind"] == "file" and root["relative"] == member_path),
        None,
    )
    if exact_file is not None:
        return exact_file, []
    matches = [
        root for root in roots
        if root["kind"] == "directory"
        and (member_path == root["relative"] or member_path.startswith(root["relative"] + "/"))
    ]
    if not matches:
        raise RestoreSnapshotError(f"resource is outside configured roots: {member_path}")
    root = max(matches, key=lambda item: len(item["relative"]))
    if member_path == root["relative"]:
        return root, []
    return root, member_path[len(root["relative"]) + 1:].split("/")


def _same_metadata(actual: os.stat_result, expected: dict[str, Any], path: str) -> None:
    if _metadata(actual) != expected:
        raise RestoreSnapshotError(f"destination metadata/fingerprint changed since preview: {path}")


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise RestoreSnapshotError("short write while creating current-state snapshot")
        view = view[written:]


def _hash_fd(fd: int, size: int) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        chunk = os.pread(fd, min(CHUNK_SIZE, size - offset), offset)
        if not chunk:
            raise RestoreSnapshotError("snapshot blob was truncated during verification")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(fd, 1, size):
        raise RestoreSnapshotError("snapshot blob grew during verification")
    return digest.hexdigest()


def _open_resource_parent(
    root_record: dict[str, Any],
    relative_parts: list[str],
    expected_parent_chain: list[dict[str, Any]],
    *,
    expected_device: int,
) -> tuple[int, str]:
    if root_record["spec"]["kind"] == "file":
        if relative_parts:
            raise RestoreSnapshotError("file root cannot contain descendants")
        return os.dup(root_record["parent_fd"]), root_record["basename"]

    if not relative_parts:
        raise RestoreSnapshotError("configured directory root itself is not a file resource")
    parent_parts = relative_parts[:-1]
    root_metadata = root_record["identity"]
    nested_expected = expected_parent_chain[1:] if expected_parent_chain else []
    parent_fd, _ = _open_dir_chain(
        root_record["fd"], parent_parts, nested_expected, expected_device=expected_device
    )
    return parent_fd, relative_parts[-1]


def _verify_absent(
    parent_fd: int,
    basename: str,
    path: str,
) -> None:
    try:
        os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise RestoreSnapshotError(f"cannot revalidate absent target {path}: {exc}") from exc
    raise RestoreSnapshotError(f"target appeared after preview: {path}")


def _snapshot_resource(
    resource: dict[str, Any],
    root_record: dict[str, Any],
    snapshot_root_fd: int,
    index: int,
    current_total: int,
) -> tuple[dict[str, Any], int]:
    path = resource["path"]
    before = resource["before"]
    expected_type = resource["type"]
    root = root_record["spec"]
    relative_parts = []
    if root["kind"] == "directory":
        relative = path[len(root["relative"]):].lstrip("/")
        relative_parts = relative.split("/") if relative else []
    elif root["kind"] == "file" and path != root["relative"]:
        raise RestoreSnapshotError(f"resource does not match configured file root: {path}")

    if before["state"] == "absent-parent":
        if root["kind"] != "directory":
            raise RestoreSnapshotError(f"absent file root parent is unsupported for snapshot: {path}")
        parent_expected = before.get("parent_chain", [])
        if not parent_expected:
            raise RestoreSnapshotError(f"missing-parent plan lacks parent identity evidence: {path}")
        existing_parent_parts = relative_parts[: max(0, len(parent_expected) - 1)]
        nested_expected = parent_expected[1:]
        parent_fd, _ = _open_dir_chain(
            root_record["fd"], existing_parent_parts, nested_expected,
            expected_device=root_record["identity"]["device"],
        )
        try:
            missing = before.get("missing_components") or []
            if not missing:
                raise RestoreSnapshotError(f"missing-parent plan lacks component evidence: {path}")
            _verify_absent(parent_fd, missing[0], path)
        finally:
            os.close(parent_fd)
        return ({
            "path": path, "type": expected_type, "state": "absent-parent",
            "missing_components": missing, "before": before,
            "blob": None,
        }, current_total)

    if expected_type == "dir" and root["kind"] == "directory" and not relative_parts:
        root_st = os.fstat(root_record["fd"])
        _same_metadata(root_st, before["metadata"], path)
        return ({
            "path": path, "type": "dir", "state": "present",
            "before": before, "metadata": before["metadata"], "blob": None,
        }, current_total)

    parent_fd, basename = _open_resource_parent(
        root_record, relative_parts,
        before.get("parent_chain", []) if root["kind"] == "directory" else [],
        expected_device=root_record["identity"]["device"] if root["kind"] == "directory"
            else root_record["parent_identity"]["device"],
    )
    try:
        if before["state"] == "absent":
            _verify_absent(parent_fd, basename, path)
            return ({
                "path": path, "type": expected_type, "state": "absent",
                "before": before, "blob": None,
            }, current_total)

        if before["state"] != "present":
            raise RestoreSnapshotError(f"unsupported before-state for {path}: {before['state']}")

        try:
            target_st = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
        except OSError as exc:
            raise RestoreSnapshotError(f"cannot revalidate current target {path}: {exc}") from exc
        expected_metadata = before["metadata"]
        _same_metadata(target_st, expected_metadata, path)

        if expected_type == "dir":
            if not stat.S_ISDIR(target_st.st_mode):
                raise RestoreSnapshotError(f"directory target changed type: {path}")
            target_fd = _open_child_dir(parent_fd, basename, expected_device=target_st.st_dev)
            try:
                _same_metadata(os.fstat(target_fd), expected_metadata, path)
            finally:
                os.close(target_fd)
            return ({
                "path": path, "type": "dir", "state": "present",
                "before": before, "metadata": expected_metadata, "blob": None,
            }, current_total)

        if expected_type != "file" or not stat.S_ISREG(target_st.st_mode) or target_st.st_nlink != 1:
            raise RestoreSnapshotError(f"current file target is not regular and single-link: {path}")

        source_flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            source_fd = os.open(basename, source_flags, dir_fd=parent_fd)
        except OSError as exc:
            raise RestoreSnapshotError(f"cannot open current target for snapshot {path}: {exc}") from exc
        try:
            source_st = os.fstat(source_fd)
            _same_metadata(source_st, expected_metadata, path)
            size = source_st.st_size
            if size > MAX_SINGLE_FILE_BYTES:
                raise RestoreSnapshotError(f"current target exceeds the snapshot per-file limit: {path}")
            current_total += size
            if current_total > MAX_TOTAL_FILE_BYTES:
                raise RestoreSnapshotError("current-state snapshot exceeds the aggregate size limit")

            blob_name = f"resource-{index:06d}.blob"
            blob_flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
            try:
                blob_fd = os.open(blob_name, blob_flags, 0o600, dir_fd=snapshot_root_fd)
            except OSError as exc:
                raise RestoreSnapshotError(f"cannot create current-state snapshot blob for {path}: {exc}") from exc
            try:
                os.fchmod(blob_fd, 0o600)
                digest = hashlib.sha256()
                offset = 0
                while offset < size:
                    chunk = os.pread(source_fd, min(CHUNK_SIZE, size - offset), offset)
                    if not chunk:
                        raise RestoreSnapshotError(f"current target truncated while snapshotting: {path}")
                    _write_all(blob_fd, chunk)
                    digest.update(chunk)
                    offset += len(chunk)

                after_source = os.fstat(source_fd)
                _same_metadata(after_source, expected_metadata, path)
                content_sha = digest.hexdigest()
                if content_sha != before.get("content_sha256"):
                    raise RestoreSnapshotError(f"current target content differs from approved plan: {path}")
                os.fsync(blob_fd)
                blob_st = os.fstat(blob_fd)
                if (
                    not stat.S_ISREG(blob_st.st_mode)
                    or blob_st.st_uid != os.geteuid()
                    or blob_st.st_nlink != 1
                    or stat.S_IMODE(blob_st.st_mode) != 0o600
                    or blob_st.st_size != size
                    or _hash_fd(blob_fd, size) != content_sha
                ):
                    raise RestoreSnapshotError(f"current-state snapshot blob failed read-back: {path}")
                os.fsync(snapshot_root_fd)
                return ({
                    "path": path, "type": "file", "state": "present",
                    "before": before, "metadata": expected_metadata,
                    "size": size, "content_sha256": content_sha,
                    "blob": blob_name,
                }, current_total)
            finally:
                os.close(blob_fd)
        finally:
            os.close(source_fd)
    finally:
        os.close(parent_fd)


def _write_manifest(snapshot_root_fd: int, manifest: dict[str, Any]) -> tuple[str, str]:
    unsigned = dict(manifest)
    canonical = _canonical_json(unsigned)
    manifest_sha = hashlib.sha256(canonical).hexdigest()
    document = dict(unsigned)
    document["snapshot_sha256"] = manifest_sha
    payload = _canonical_json(document)
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("manifest.json", flags, 0o600, dir_fd=snapshot_root_fd)
    try:
        os.fchmod(fd, 0o600)
        _write_all(fd, payload)
        os.fsync(fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
            raise RestoreSnapshotError("snapshot manifest file identity is unsafe")
        if _hash_fd(fd, len(payload)) != hashlib.sha256(payload).hexdigest():
            raise RestoreSnapshotError("snapshot manifest read-back digest mismatch")
        if os.pread(fd, len(payload), 0) != payload:
            raise RestoreSnapshotError("snapshot manifest read-back bytes differ")
        os.fsync(snapshot_root_fd)
        return manifest_sha, hashlib.sha256(payload).hexdigest()
    finally:
        os.close(fd)


def create_current_state_snapshot(
    archive_fd: int,
    allowed_roots: list[dict[str, str]],
    plan: dict[str, Any],
    snapshot_parent_fd: int,
) -> dict[str, Any]:
    """Create and verify a private before-state snapshot for every planned resource.

    The caller must persist the operation ID and expected snapshot directory in
    a durable Restore journal before calling this function. That journal
    integration does not exist yet, so this function must not precede apply.
    Partial/ambiguous snapshot directories are retained; this function never
    removes them automatically.
    """
    operation_id = plan.get("operation_id") if isinstance(plan, dict) else None
    if not isinstance(operation_id, str) or not OPERATION_ID_RE.fullmatch(operation_id):
        raise RestoreSnapshotError("invalid or missing Restore operation_id")
    parent_st = os.fstat(snapshot_parent_fd)
    if (
        not stat.S_ISDIR(parent_st.st_mode)
        or parent_st.st_uid != os.geteuid()
        or stat.S_IMODE(parent_st.st_mode) != 0o700
    ):
        raise RestoreSnapshotError("snapshot parent must be an owned directory with mode 0700")
    try:
        revalidated = revalidate_restore_plan(
            archive_fd, allowed_roots, plan, plan["filesystem_root"]
        )
    except (RestorePlanError, OSError, KeyError) as exc:
        raise RestoreSnapshotError(f"Restore plan failed revalidation before snapshot: {exc}") from exc
    if not revalidated.get("revalidated") or revalidated.get("plan_sha256") != plan["plan_sha256"]:
        raise RestoreSnapshotError("Restore plan revalidation did not confirm the requested plan")

    normalized_roots = _normalize_root_specs(allowed_roots)
    expected_root_records = []
    for item in plan["root_identities"]:
        expected_root_records.append(item)
    fs_root_fd = _open_root_path(plan["filesystem_root"])
    fs_root_meta = _metadata(os.fstat(fs_root_fd))
    if fs_root_meta != plan["filesystem_root_identity"]:
        os.close(fs_root_fd)
        raise RestoreSnapshotError("filesystem_root identity changed since Restore preview")

    # Open and pin every configured root. Root record order follows the
    # canonical normalized root order used when the plan was constructed.
    root_records: list[dict[str, Any]] = []
    root_fds: list[int] = []
    try:
        for spec, expected in zip(normalized_roots, expected_root_records):
            parts = spec["parts"]
            if spec["kind"] == "directory":
                root_fd, chain = _open_dir_chain(fs_root_fd, parts, expected.get("chain", []))
                root_fds.append(root_fd)
                identity = _metadata(os.fstat(root_fd))
                if identity != expected.get("identity"):
                    raise RestoreSnapshotError(f"configured directory root changed: {spec['path']}")
                root_records.append({
                    "spec": spec, "fd": root_fd, "parent_fd": None,
                    "basename": None, "identity": identity,
                    "parent_identity": None, "chain": chain,
                    "exists": True,
                })
            else:
                parent_fd, chain = _open_dir_chain(fs_root_fd, parts[:-1], expected.get("chain", []))
                root_fds.append(parent_fd)
                parent_identity = _metadata(os.fstat(parent_fd))
                if parent_identity != expected.get("parent_identity"):
                    raise RestoreSnapshotError(f"configured file-root parent changed: {spec['path']}")
                basename = parts[-1]
                try:
                    current = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
                except FileNotFoundError:
                    current = None
                if (current is not None) != bool(expected.get("exists")):
                    raise RestoreSnapshotError(f"configured file-root existence changed: {spec['path']}")
                if current is not None:
                    if not stat.S_ISREG(current.st_mode) or current.st_nlink != 1:
                        raise RestoreSnapshotError(f"configured file-root is not regular and single-link: {spec['path']}")
                    if _metadata(current) != expected.get("identity"):
                        raise RestoreSnapshotError(f"configured file-root changed: {spec['path']}")
                root_records.append({
                    "spec": spec, "fd": None, "parent_fd": parent_fd,
                    "basename": basename,
                    "identity": _metadata(current) if current is not None else None,
                    "parent_identity": parent_identity, "chain": chain,
                    "exists": current is not None,
                })
    except Exception:
        for fd in root_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        os.close(fs_root_fd)
        raise

    snapshot_name = f"{SNAPSHOT_PREFIX}{operation_id}"
    snapshot_root_fd: int | None = None
    created = False
    try:
        try:
            os.mkdir(snapshot_name, 0o700, dir_fd=snapshot_parent_fd)
            created = True
        except FileExistsError as exc:
            raise RestoreSnapshotError(
                f"snapshot operation path already exists; refusing to overwrite: {snapshot_name}"
            ) from exc
        os.fsync(snapshot_parent_fd)
        snapshot_root_fd = _open_child_dir(snapshot_parent_fd, snapshot_name, parent_st.st_dev)
        snapshot_root_st = os.fstat(snapshot_root_fd)
        if stat.S_IMODE(snapshot_root_st.st_mode) != 0o700 or snapshot_root_st.st_uid != os.geteuid():
            raise RestoreSnapshotError("snapshot operation directory is not private and owned")

        by_path = {record["spec"]["path"]: record for record in root_records}
        resource_entries: list[dict[str, Any]] = []
        current_total = 0
        for index, resource in enumerate(plan["resources"], 1):
            root_record = by_path.get(resource["root"])
            if root_record is None:
                raise RestoreSnapshotError(f"plan resource refers to an unknown configured root: {resource['path']}")
            entry, current_total = _snapshot_resource(
                resource, root_record, snapshot_root_fd, index, current_total
            )
            resource_entries.append(entry)

        snapshot_manifest = {
            "schema": 1,
            "operation_id": operation_id,
            "plan_sha256": plan["plan_sha256"],
            "archive_sha256": plan["archive"]["sha256"],
            "member_manifest_sha256": plan["manifest_sha256"],
            "filesystem_root": plan["filesystem_root"],
            "filesystem_root_identity": plan["filesystem_root_identity"],
            "root_identities": plan["root_identities"],
            "resources": resource_entries,
            "total_file_bytes": current_total,
        }
        snapshot_sha, manifest_file_sha = _write_manifest(snapshot_root_fd, snapshot_manifest)
        os.fsync(snapshot_root_fd)
        os.fsync(snapshot_parent_fd)

        # Final directory entry identity check catches operation-directory
        # replacement while its FD remained pinned.
        visible = os.stat(snapshot_name, dir_fd=snapshot_parent_fd, follow_symlinks=False)
        if (
            not stat.S_ISDIR(visible.st_mode)
            or visible.st_dev != snapshot_root_st.st_dev
            or visible.st_ino != snapshot_root_st.st_ino
        ):
            raise RestoreSnapshotError("snapshot operation directory entry changed during creation")

        return {
            "operation_id": operation_id,
            "snapshot_name": snapshot_name,
            "snapshot_sha256": snapshot_sha,
            "manifest_file_sha256": manifest_file_sha,
            "resource_count": len(resource_entries),
            "file_count": sum(1 for item in resource_entries if item.get("blob")),
            "total_file_bytes": current_total,
            "verified": True,
            "retained": True,
        }
    except RestoreSnapshotError:
        raise
    except (OSError, RestorePlanError, ValueError, TypeError) as exc:
        suffix = " (private snapshot evidence retained)" if created else ""
        raise RestoreSnapshotError(f"current-state snapshot failed: {exc}{suffix}") from exc
    finally:
        if snapshot_root_fd is not None:
            os.close(snapshot_root_fd)
        for fd in root_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        os.close(fs_root_fd)
