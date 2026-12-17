#!/usr/bin/env python3
"""Read-only Observe/Plan/Revalidate primitives for the future Restore executor.

This module never creates, replaces, chmods, chowns or deletes destination
resources. A plan is an immutable observation bound to one opened archive FD
and exact identities/fingerprints of configured destination roots and targets.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import uuid
from typing import Any

from backup_archive import (
    ArchiveValidationError,
    MAX_SINGLE_FILE_BYTES,
    MAX_TOTAL_FILE_BYTES,
    inspect_archive_fd,
)

PLAN_SCHEMA = 1
OPERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
CHUNK_SIZE = 1024 * 1024


class RestorePlanError(RuntimeError):
    """The requested Restore observation or revalidation is unsafe."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _normalize_absolute_path(raw: str) -> tuple[str, list[str]]:
    if not isinstance(raw, str) or not raw.startswith("/") or raw == "/":
        raise RestorePlanError("destination roots must be absolute non-root paths")
    if "\x00" in raw or "\\" in raw:
        raise RestorePlanError(f"destination root contains an invalid character: {raw!r}")
    trimmed = raw.rstrip("/")
    parts = trimmed.split("/")[1:]
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise RestorePlanError(f"destination root is not canonical: {raw!r}")
    canonical = "/" + "/".join(parts)
    return canonical, parts


def _metadata(st: os.stat_result) -> dict[str, int]:
    return {
        "device": st.st_dev,
        "inode": st.st_ino,
        "mode": stat.S_IMODE(st.st_mode),
        "uid": st.st_uid,
        "gid": st.st_gid,
        "nlink": st.st_nlink,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
    }


def _same_object(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mode == right.st_mode
        and left.st_uid == right.st_uid
        and left.st_gid == right.st_gid
        and left.st_nlink == right.st_nlink
        and left.st_size == right.st_size
        and left.st_mtime_ns == right.st_mtime_ns
        and left.st_ctime_ns == right.st_ctime_ns
    )


def _open_dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_absolute_directory(path: str) -> int:
    if not os.path.isabs(path):
        raise RestorePlanError("filesystem_root must be absolute")
    normalized = os.path.normpath(path)
    if normalized != path and not (path.endswith("/") and normalized == path.rstrip("/")):
        raise RestorePlanError(f"filesystem_root is not canonical: {path!r}")
    fd = os.open("/", _open_dir_flags())
    try:
        for component in normalized.split("/")[1:]:
            if not component:
                continue
            child_fd = os.open(component, _open_dir_flags(), dir_fd=fd)
            os.close(fd)
            fd = child_fd
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise RestorePlanError("filesystem_root is not a directory")
        return fd
    except Exception:
        os.close(fd)
        raise


def _open_child_directory(parent_fd: int, name: str, expected_device: int | None = None) -> int:
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise RestorePlanError(f"invalid destination path component: {name!r}")
    try:
        child_fd = os.open(name, _open_dir_flags(), dir_fd=parent_fd)
    except OSError as exc:
        raise RestorePlanError(f"cannot safely open destination directory {name!r}: {exc}") from exc
    try:
        st = os.fstat(child_fd)
        if not stat.S_ISDIR(st.st_mode):
            raise RestorePlanError(f"destination component is not a directory: {name!r}")
        if expected_device is not None and st.st_dev != expected_device:
            raise RestorePlanError(f"destination path crosses a filesystem boundary at {name!r}")
        if stat.S_IMODE(st.st_mode) & 0o022:
            raise RestorePlanError(f"destination directory is group/world-writable: {name!r}")
        return child_fd
    except Exception:
        os.close(child_fd)
        raise


def _open_directory_chain(
    base_fd: int,
    components: list[str],
    expected_device: int | None = None,
) -> tuple[int, list[dict[str, int]]]:
    current_fd = os.dup(base_fd)
    identities: list[dict[str, int]] = []
    try:
        for component in components:
            child_fd = _open_child_directory(current_fd, component, expected_device)
            child_st = os.fstat(child_fd)
            identities.append(_metadata(child_st))
            os.close(current_fd)
            current_fd = child_fd
        return current_fd, identities
    except Exception:
        os.close(current_fd)
        raise


def _normalize_root_specs(allowed_roots: list[dict[str, str]]) -> list[dict[str, Any]]:
    if not isinstance(allowed_roots, list) or not allowed_roots:
        raise RestorePlanError("no destination roots were configured")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in allowed_roots:
        if not isinstance(spec, dict):
            raise RestorePlanError("each destination root must declare path and kind")
        path, parts = _normalize_absolute_path(spec.get("path"))
        kind = spec.get("kind")
        if kind not in ("directory", "file"):
            raise RestorePlanError(f"destination root kind must be directory or file: {path}")
        if path in seen:
            raise RestorePlanError(f"duplicate destination root: {path}")
        seen.add(path)
        normalized.append({"path": path, "kind": kind, "parts": parts, "relative": "/".join(parts)})
    for candidate in normalized:
        if candidate["kind"] == "file":
            prefix = candidate["relative"] + "/"
            if any(other["relative"].startswith(prefix) for other in normalized if other["path"] != candidate["path"]):
                raise RestorePlanError(f"a configured file root is an ancestor of another root: {candidate['path']}")
    return sorted(normalized, key=lambda item: (item["path"], item["kind"]))


def _open_root_records(
    filesystem_root_fd: int,
    roots: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[int]]:
    opened: list[int] = []
    records: list[dict[str, Any]] = []
    try:
        for spec in roots:
            parts = spec["parts"]
            if spec["kind"] == "directory":
                root_fd, chain = _open_directory_chain(filesystem_root_fd, parts)
                opened.append(root_fd)
                root_st = os.fstat(root_fd)
                if stat.S_IMODE(root_st.st_mode) & 0o022:
                    raise RestorePlanError(f"configured destination root is group/world-writable: {spec['path']}")
                records.append({
                    "spec": spec,
                    "fd": root_fd,
                    "parent_fd": None,
                    "basename": None,
                    "identity": _metadata(root_st),
                    "parent_identity": None,
                    "exists": True,
                    "chain": chain,
                })
                continue

            parent_fd, chain = _open_directory_chain(filesystem_root_fd, parts[:-1])
            opened.append(parent_fd)
            parent_st = os.fstat(parent_fd)
            if stat.S_IMODE(parent_st.st_mode) & 0o022:
                raise RestorePlanError(f"configured file-root parent is group/world-writable: {spec['path']}")
            basename = parts[-1]
            try:
                root_st = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                root_st = None
            except OSError as exc:
                raise RestorePlanError(f"cannot inspect configured file root {spec['path']}: {exc}") from exc

            if root_st is not None:
                if not stat.S_ISREG(root_st.st_mode) or root_st.st_nlink != 1:
                    raise RestorePlanError(
                        f"configured file root must be a regular single-link file: {spec['path']}"
                    )
                if root_st.st_dev != parent_st.st_dev:
                    raise RestorePlanError(f"configured file root crosses a filesystem boundary: {spec['path']}")
            records.append({
                "spec": spec,
                "fd": None,
                "parent_fd": parent_fd,
                "basename": basename,
                "identity": _metadata(root_st) if root_st is not None else None,
                "parent_identity": _metadata(parent_st),
                "exists": root_st is not None,
                "chain": chain,
            })
        return records, opened
    except Exception:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass
        raise


def _target_signature(st: os.stat_result) -> tuple[int, ...]:
    return (
        st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid,
        st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
    )


def _hash_regular_file(fd: int, size: int) -> str:
    if size < 0 or size > MAX_SINGLE_FILE_BYTES:
        raise RestorePlanError(f"current target exceeds the supported snapshot size: {size}")
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        chunk = os.pread(fd, min(CHUNK_SIZE, size - offset), offset)
        if not chunk:
            raise RestorePlanError("current destination file was truncated during observation")
        digest.update(chunk)
        offset += len(chunk)
    if os.pread(fd, 1, size):
        raise RestorePlanError("current destination file grew during observation")
    return digest.hexdigest()


def _observe_leaf(
    parent_fd: int,
    basename: str,
    expected_type: str,
    resource_path: str,
    expected_device: int,
) -> dict[str, Any]:
    try:
        before = os.stat(basename, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return {"state": "absent", "type": expected_type}
    except OSError as exc:
        raise RestorePlanError(f"cannot inspect destination {resource_path}: {exc}") from exc

    if stat.S_ISLNK(before.st_mode):
        raise RestorePlanError(f"destination contains a symlink: {resource_path}")
    if before.st_dev != expected_device:
        raise RestorePlanError(f"destination crosses a filesystem boundary: {resource_path}")

    if expected_type == "file":
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise RestorePlanError(f"file destination must be regular and single-link: {resource_path}")
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            file_fd = os.open(basename, flags, dir_fd=parent_fd)
        except OSError as exc:
            raise RestorePlanError(f"cannot safely open destination file {resource_path}: {exc}") from exc
        try:
            opened = os.fstat(file_fd)
            if not _same_object(before, opened):
                raise RestorePlanError(f"destination changed while opening: {resource_path}")
            if opened.st_size > MAX_SINGLE_FILE_BYTES:
                raise RestorePlanError(f"current target exceeds the supported snapshot size: {resource_path}")
            digest = _hash_regular_file(file_fd, opened.st_size)
            after = os.fstat(file_fd)
            if _target_signature(after) != _target_signature(opened):
                raise RestorePlanError(f"destination changed while hashing: {resource_path}")
            return {
                "state": "present",
                "type": "file",
                "metadata": _metadata(opened),
                "content_sha256": digest,
                "metadata_policy": "preserve-existing-owner-group-mode",
            }
        finally:
            os.close(file_fd)

    if expected_type != "dir":
        raise RestorePlanError(f"unknown archive resource type for {resource_path}")
    if not stat.S_ISDIR(before.st_mode):
        raise RestorePlanError(f"directory destination conflicts with a non-directory: {resource_path}")
    directory_fd = _open_child_directory(parent_fd, basename, expected_device)
    try:
        opened = os.fstat(directory_fd)
        if not _same_object(before, opened):
            raise RestorePlanError(f"destination directory changed while opening: {resource_path}")
        return {
            "state": "present",
            "type": "dir",
            "metadata": _metadata(opened),
            "metadata_policy": "preserve-existing-directory",
        }
    finally:
        os.close(directory_fd)


def _observe_directory_target(root_record: dict[str, Any], relative_parts: list[str], expected_type: str, path: str) -> dict[str, Any]:
    root_fd = root_record["fd"]
    root_st = os.fstat(root_fd)
    root_device = root_st.st_dev
    if not relative_parts:
        if expected_type != "dir":
            raise RestorePlanError(f"archive file would replace a configured directory root: {path}")
        return {
            "state": "present",
            "type": "dir",
            "metadata": _metadata(root_st),
            "metadata_policy": "preserve-existing-directory-root",
            "parent_chain": [],
        }

    parent_parts = relative_parts[:-1]
    basename = relative_parts[-1]
    current_fd = os.dup(root_fd)
    parent_chain: list[dict[str, Any]] = [{"path": root_record["spec"]["path"], "metadata": _metadata(root_st)}]
    try:
        for index, component in enumerate(parent_parts):
            try:
                entry_st = os.stat(component, dir_fd=current_fd, follow_symlinks=False)
            except FileNotFoundError:
                missing = parent_parts[index:] + [basename]
                return {
                    "state": "absent-parent",
                    "type": expected_type,
                    "missing_components": missing,
                    "parent_chain": parent_chain,
                }
            except OSError as exc:
                raise RestorePlanError(f"cannot inspect destination parent for {path}: {exc}") from exc

            if stat.S_ISLNK(entry_st.st_mode) or not stat.S_ISDIR(entry_st.st_mode):
                raise RestorePlanError(f"destination parent is not a real directory: {path}")
            child_fd = _open_child_directory(current_fd, component, root_device)
            try:
                opened_st = os.fstat(child_fd)
                if not _same_object(entry_st, opened_st):
                    raise RestorePlanError(f"destination parent changed while opening: {path}")
                parent_chain.append({
                    "path": "/".join([root_record["spec"]["relative"], *parent_parts[:index + 1]]),
                    "metadata": _metadata(opened_st),
                })
            except Exception:
                os.close(child_fd)
                raise
            os.close(current_fd)
            current_fd = child_fd

        result = _observe_leaf(current_fd, basename, expected_type, path, root_device)
        result["parent_chain"] = parent_chain
        return result
    finally:
        os.close(current_fd)


def _select_root(member_path: str, roots: list[dict[str, Any]], member_type: str) -> tuple[dict[str, Any], list[str]]:
    for root in roots:
        relative = root["relative"]
        if root["kind"] == "file" and member_path.startswith(relative + "/"):
            raise RestorePlanError(f"archive member is nested below a configured file root: {member_path}")
    exact_file = next((root for root in roots if root["kind"] == "file" and root["relative"] == member_path), None)
    if exact_file is not None:
        if member_type != "file":
            raise RestorePlanError(f"archive directory conflicts with configured file root: {member_path}")
        return exact_file, []
    matches = [
        root for root in roots
        if root["kind"] == "directory"
        and (member_path == root["relative"] or member_path.startswith(root["relative"] + "/"))
    ]
    if not matches:
        raise RestorePlanError(f"archive member is outside configured destination roots: {member_path}")
    selected = max(matches, key=lambda root: len(root["relative"]))
    if member_path == selected["relative"]:
        if member_type != "dir":
            raise RestorePlanError(f"archive file conflicts with configured directory root: {member_path}")
        return selected, []
    relative_path = member_path[len(selected["relative"]) + 1:]
    return selected, relative_path.split("/")


def observe_restore_plan(
    archive_fd: int,
    allowed_roots: list[dict[str, str]],
    filesystem_root: str = "/",
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Build a digest-bound read-only plan from one open archive and pinned roots.

    Root specs must explicitly identify each path as a directory or a single
    file. New destination files/directories are recorded but block apply until
    a reviewed ownership/permission policy exists for creating them.
    """
    if not hasattr(os, "pread") or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise RestorePlanError("required no-follow descriptor-relative primitives are unavailable")
    op = operation_id or uuid.uuid4().hex
    if not OPERATION_ID_RE.fullmatch(op):
        raise RestorePlanError("invalid Restore operation_id")
    roots = _normalize_root_specs(allowed_roots)
    root_specs = [{"path": root["path"], "kind": root["kind"]} for root in roots]
    try:
        manifest = inspect_archive_fd(archive_fd, [root["path"] for root in roots], filesystem_root)
    except (ArchiveValidationError, OSError) as exc:
        raise RestorePlanError(f"archive validation failed during Observe: {exc}") from exc

    filesystem_root_path = os.path.normpath(filesystem_root)
    filesystem_root_fd = _open_absolute_directory(filesystem_root_path)
    root_fd_list: list[int] = []
    try:
        filesystem_root_st = os.fstat(filesystem_root_fd)
        root_records, root_fd_list = _open_root_records(filesystem_root_fd, roots)
        by_path = {record["spec"]["path"]: record for record in root_records}
        root_identities = []
        for record in root_records:
            root_identities.append({
                "path": record["spec"]["path"],
                "kind": record["spec"]["kind"],
                "exists": record["exists"],
                "identity": record["identity"],
                "parent_identity": record["parent_identity"],
                "chain": record["chain"],
            })

        resources: list[dict[str, Any]] = []
        current_total_bytes = 0
        blockers = [
            "destination-publication-apply-and-recovery-not-implemented",
        ]
        for member in manifest["members"]:
            root_spec, relative_parts = _select_root(member["path"], roots, member["type"])
            root_record = by_path[root_spec["path"]]
            if root_spec["kind"] == "file":
                observed = _observe_leaf(
                    root_record["parent_fd"],
                    root_record["basename"],
                    "file",
                    member["path"],
                    root_record["parent_identity"]["device"],
                )
            else:
                observed = _observe_directory_target(
                    root_record, relative_parts, member["type"], member["path"]
                )

            if observed["state"] != "present":
                blockers.append("new-target-requires-reviewed-owner-group-mode-policy")
            if observed["state"] == "present" and observed["type"] == "file":
                current_total_bytes += observed["metadata"]["size"]
                if current_total_bytes > MAX_TOTAL_FILE_BYTES:
                    raise RestorePlanError("current destination snapshot exceeds the supported aggregate size")

            resources.append({
                "path": member["path"],
                "type": member["type"],
                "expected_size": member["size"],
                "expected_sha256": member["content_sha256"],
                "root": root_spec["path"],
                "root_kind": root_spec["kind"],
                "before": observed,
            })

        plan: dict[str, Any] = {
            "schema": PLAN_SCHEMA,
            "operation_id": op,
            "filesystem_root": filesystem_root_path,
            "filesystem_root_identity": _metadata(filesystem_root_st),
            "archive": manifest["archive"],
            "manifest_sha256": manifest["manifest_sha256"],
            "roots": root_specs,
            "root_identities": root_identities,
            "resources": resources,
            "apply_ready": False,
            "blockers": sorted(set(blockers)),
        }
        plan["plan_sha256"] = _digest(plan)
        return plan
    finally:
        for fd in root_fd_list:
            try:
                os.close(fd)
            except OSError:
                pass
        os.close(filesystem_root_fd)


def revalidate_restore_plan(
    archive_fd: int,
    allowed_roots: list[dict[str, str]],
    plan: dict[str, Any],
    filesystem_root: str | None = None,
    *,
    preserve_confirmed_archive_identity: bool = False,
) -> dict[str, Any]:
    """Re-observe and require an exact digest match to the confirmed plan.

    A durable byte-for-byte archive copy has a new filesystem inode and
    timestamps. Its content SHA-256 and member inventory are verified by the
    caller; in that mode retain the original journaled archive identity while
    still re-observing every destination root/resource fingerprint.
    """
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise RestorePlanError("unsupported or malformed Restore plan")
    expected = plan.get("plan_sha256")
    unsigned = {key: value for key, value in plan.items() if key != "plan_sha256"}
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected) or _digest(unsigned) != expected:
        raise RestorePlanError("Restore plan digest is invalid or has been modified")
    observed = observe_restore_plan(
        archive_fd,
        allowed_roots,
        filesystem_root or plan["filesystem_root"],
        operation_id=plan.get("operation_id"),
    )
    if preserve_confirmed_archive_identity:
        confirmed_archive = plan.get("archive", {})
        observed_archive = observed.get("archive", {})
        if (
            observed_archive.get("sha256") != confirmed_archive.get("sha256")
            or observed_archive.get("size") != confirmed_archive.get("size")
            or observed.get("resources") != plan.get("resources")
            or observed.get("root_identities") != plan.get("root_identities")
            or observed.get("filesystem_root_identity") != plan.get("filesystem_root_identity")
        ):
            raise RestorePlanError(
                "Restore plan is stale: durable archive content, roots or destination state changed"
            )
        observed["archive"] = confirmed_archive
        observed["manifest_sha256"] = plan.get("manifest_sha256")
        observed_unsigned = {key: value for key, value in observed.items() if key != "plan_sha256"}
        observed["plan_sha256"] = _digest(observed_unsigned)
    if observed["plan_sha256"] != expected:
        raise RestorePlanError("Restore plan is stale: archive, roots or destination state changed; preview and confirmation are required again")
    return {
        "operation_id": plan["operation_id"],
        "plan_sha256": expected,
        "revalidated": True,
        "apply_ready": False,
        "blockers": plan["blockers"],
    }
