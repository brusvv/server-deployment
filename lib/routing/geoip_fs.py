#!/usr/bin/env python3
"""Descriptor-relative directory traversal for the isolated GeoIP transaction.

This module deliberately exposes directory descriptors rather than resolved
pathnames. Callers must keep returned descriptors open for the full operation
and perform child operations with dir_fd=... APIs.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import stat


class GeoIPFilesystemError(OSError):
    """A directory path cannot be opened under the GeoIP filesystem policy."""


_DIRFD_SUPPORTED = (
    hasattr(os, "O_DIRECTORY")
    and hasattr(os, "O_NOFOLLOW")
    and all(
        operation in getattr(os, "supports_dir_fd", set())
        for operation in (os.open, os.mkdir, os.stat, os.unlink, os.rename)
    )
    and os.listdir in getattr(os, "supports_fd", set())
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
        _check_directory(current, "/", private=private and len(parts) == 1)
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


class GeoIPTransactionFS:
    """Pin every directory used by one GeoIP transaction.

    The context owns all descriptors it opens. Callers must use the descriptor-
    relative methods below for every transaction resource and must not fall
    back to pathname operations while this context is active.
    """

    def __init__(self, state_root: str | os.PathLike[str], *, create: bool = True):
        self.state_root = Path(state_root)
        self._fds: dict[str, int] = {}
        self._closed = False
        root_fd = open_directory(self.state_root, create=create, private=True)
        self._fds["state"] = root_fd
        try:
            routing_fd = open_child_directory(root_fd, "routing", create=create, private=True)
            self._fds["routing"] = routing_fd
            for name in ("sources", "cache", "geoip-transactions"):
                self._fds[name] = open_child_directory(
                    routing_fd, name, create=create, private=True,
                )
        except Exception:
            self.close()
            raise

    def __enter__(self) -> "GeoIPTransactionFS":
        if self._closed:
            raise GeoIPFilesystemError("GeoIP transaction filesystem context is closed")
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for fd in reversed(tuple(self._fds.values())):
            try:
                os.close(fd)
            except OSError:
                pass
        self._fds.clear()

    def directory_fd(self, directory: str) -> int:
        if self._closed:
            raise GeoIPFilesystemError("GeoIP transaction filesystem context is closed")
        try:
            return self._fds[directory]
        except KeyError as exc:
            raise GeoIPFilesystemError(f"Unknown GeoIP transaction directory: {directory}") from exc

    @staticmethod
    def _basename(name: str) -> str:
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            raise GeoIPFilesystemError("GeoIP transaction resource must be a single basename")
        return name

    def open_file(
        self, directory: str, name: str, flags: int = os.O_RDONLY, mode: int = 0o600,
    ) -> int:
        name = self._basename(name)
        return os.open(
            name,
            flags
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
            mode,
            dir_fd=self.directory_fd(directory),
        )

    def create_exclusive(self, directory: str, name: str, mode: int = 0o600) -> int:
        return self.open_file(
            directory, name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode,
        )

    def acquire_lock(self, directory: str, name: str) -> int:
        """Open and exclusively lock a private regular file relative to a pinned directory."""
        fd = self.open_file(
            directory, name, os.O_CREAT | os.O_RDWR, 0o600,
        )
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or info.st_mode & 0o077
            ):
                raise GeoIPFilesystemError(
                    f"GeoIP transaction lock must be owned by the effective user, single-link and private: {name}"
                )
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            return fd
        except Exception:
            os.close(fd)
            raise

    def read_regular(
        self, directory: str, name: str, *, limit: int,
        label: str, require_private: bool = False,
    ) -> bytes | None:
        """Read a bounded regular file through a pinned directory descriptor."""
        try:
            fd = self.open_file(directory, name, os.O_RDONLY)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise GeoIPFilesystemError(f"Cannot open {label}: {name}: {exc}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size < 0 or info.st_size > limit:
                raise GeoIPFilesystemError(f"{label} is not a bounded regular file: {name}")
            if require_private and (
                info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or info.st_mode & 0o077
            ):
                raise GeoIPFilesystemError(
                    f"{label} must be owned by the effective user, single-link and private: {name}"
                )
            chunks: list[bytes] = []
            total = 0
            while True:
                block = os.read(fd, min(1024 * 1024, limit + 1 - total))
                if not block:
                    break
                total += len(block)
                if total > limit:
                    raise GeoIPFilesystemError(f"{label} exceeds its size limit: {name}")
                chunks.append(block)
            after = os.fstat(fd)
            stable_before = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            stable_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if total != info.st_size or stable_after != stable_before:
                raise GeoIPFilesystemError(f"{label} changed while being read: {name}")
            return b"".join(chunks)
        finally:
            os.close(fd)

    def write_exclusive(
        self, directory: str, name: str, raw: bytes, mode: int = 0o600,
    ) -> None:
        """Create, write and fsync a new regular file without pathname resolution."""
        fd = self.create_exclusive(directory, name, mode)
        try:
            os.fchmod(fd, mode)
            view = memoryview(raw)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise GeoIPFilesystemError(f"Short write while creating GeoIP resource: {name}")
                view = view[written:]
            os.fsync(fd)
        except Exception:
            try:
                self.unlink(directory, name, missing_ok=True)
            finally:
                os.close(fd)
            raise
        os.close(fd)

    def stat(self, directory: str, name: str) -> os.stat_result:
        return os.stat(
            self._basename(name), dir_fd=self.directory_fd(directory),
            follow_symlinks=False,
        )

    def replace(
        self, source_directory: str, source_name: str,
        target_directory: str, target_name: str,
    ) -> None:
        os.rename(
            self._basename(source_name), self._basename(target_name),
            src_dir_fd=self.directory_fd(source_directory),
            dst_dir_fd=self.directory_fd(target_directory),
        )

    def unlink(self, directory: str, name: str, *, missing_ok: bool = False) -> None:
        try:
            os.unlink(self._basename(name), dir_fd=self.directory_fd(directory))
        except FileNotFoundError:
            if not missing_ok:
                raise

    def fsync_file(self, directory: str, name: str) -> None:
        """Fsync an existing regular file through a pinned directory descriptor."""
        fd = self.open_file(directory, name, os.O_RDONLY)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise GeoIPFilesystemError(f"GeoIP resource is not a regular file: {name}")
            os.fsync(fd)
        finally:
            os.close(fd)

    def fsync_directory(self, directory: str) -> None:
        os.fsync(self.directory_fd(directory))

    def list_names(self, directory: str, *, limit: int | None = None) -> list[str]:
        fd = self.directory_fd(directory)
        if limit is None:
            return os.listdir(fd)
        if type(limit) is not int or limit < 0:
            raise GeoIPFilesystemError("GeoIP directory listing limit must be a non-negative integer")
        names: list[str] = []
        if limit == 0:
            return names
        # scandir on a pinned directory FD avoids pathname resolution and
        # stops enumeration at the caller's budget instead of materializing
        # an arbitrarily large directory with listdir().
        with os.scandir(fd) as entries:
            for entry in entries:
                names.append(entry.name)
                if len(names) >= limit:
                    break
        return names


__all__ = [
    "GeoIPFilesystemError", "GeoIPTransactionFS",
    "open_directory", "open_child_directory",
]

