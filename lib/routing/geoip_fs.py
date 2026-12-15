#!/usr/bin/env python3
"""Descriptor-relative directory traversal for the isolated GeoIP transaction.

This module deliberately exposes directory descriptors rather than resolved
pathnames. Callers must keep returned descriptors open for the full operation
and perform child operations with dir_fd=... APIs.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat


class GeoIPFilesystemError(OSError):
    """A directory path cannot be opened under the GeoIP filesystem policy."""


_DIRFD_SUPPORTED = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and os.open in getattr(os, "supports_dir_fd", set())
    and os.mkdir in getattr(os, "supports_dir_fd", set())
)


_DIRECTORY_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


def _check_directory(fd: int, path: str, *, private: bool) -> os.stat_result:
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode):
        raise GeoIPFilesystemError(f"Not a directory while opening GeoIP path: {path}")
    if private:
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise GeoIPFilesystemError(
                f"GeoIP private directory must be owned by the effective user and mode 0700 or stricter: {path}"
            )
    elif info.st_mode & 0o022:
        # A root-owned sticky shared directory (e.g. /tmp) is safe for
        # component traversal because entries cannot be removed by peers.
        if not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
            raise GeoIPFilesystemError(
                f"Writable untrusted ancestor in GeoIP path: {path}"
            )
    return info


def open_directory(
    path: str | os.PathLike[str],
    *,
    create: bool = False,
    private: bool = False,
    mode: int = 0o700,
) -> int:
    """Open an absolute directory by walking one component at a time.

    The returned FD is owned by the caller. Every lookup after opening /
    is relative to the already-open parent FD and rejects symlinks. When
    create is true, missing components are created relative to that FD.
    private applies the stricter owner/mode check to the final directory.
    Existing directories are never chmodded implicitly.
    """
    if not _DIRFD_SUPPORTED:
        raise GeoIPFilesystemError("This platform lacks required no-follow directory-FD primitives")
    target = Path(path)
    if not target.is_absolute():
        raise GeoIPFilesystemError("GeoIP directory path must be absolute")
    parts = target.parts
    if any(part in (".", "..") for part in parts[1:]):
        raise GeoIPFilesystemError("GeoIP directory path contains traversal components")

    current = os.open("/", _DIRECTORY_FLAGS)
    try:
        _check_directory(current, "/", private=False)
        walked = "/"
        for index, part in enumerate(parts[1:]):
            walked = os.path.join(walked, part)
            is_final = index == len(parts[1:]) - 1
            try:
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=current)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=mode, dir_fd=current)
                except FileExistsError:
                    pass
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=current)
            _check_directory(child, walked, private=private and is_final)
            os.close(current)
            current = child
        result = current
        current = -1
        return result
    except OSError as exc:
        if isinstance(exc, GeoIPFilesystemError):
            raise
        raise GeoIPFilesystemError(f"Cannot safely open GeoIP directory {target}: {exc}") from exc
    finally:
        if current >= 0:
            os.close(current)


def open_child_directory(
    parent_fd: int,
    name: str,
    *,
    create: bool = False,
    private: bool = True,
    mode: int = 0o700,
) -> int:
    """Open one child directory relative to a pinned parent descriptor."""
    if not _DIRFD_SUPPORTED:
        raise GeoIPFilesystemError("This platform lacks required no-follow directory-FD primitives")
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise GeoIPFilesystemError("GeoIP child directory name must be one basename")
    try:
        child = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent_fd)
    except FileNotFoundError:
        if not create:
            raise
        try:
            os.mkdir(name, mode=mode, dir_fd=parent_fd)
        except FileExistsError:
            pass
        child = os.open(name, _DIRECTORY_FLAGS, dir_fd=parent_fd)
    try:
        _check_directory(child, name, private=private)
        return child
    except Exception:
        os.close(child)
        raise


__all__ = ["GeoIPFilesystemError", "open_directory", "open_child_directory"]
