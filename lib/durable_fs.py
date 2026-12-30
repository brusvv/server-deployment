"""Durable file publication: stage, fsync, publish, fsync the parent directory.

A leaf module (standard library only). It owns durability and nothing else:
path, symlink, ownership and schema checks, locking and error mapping stay with
the caller. OSError propagates, and an error from the final directory fsync is
raised after the new content is already visible.

Writers that need a pinned parent inode or compare-and-exchange (Client
Whitelist, updater, journals, ownership ledger, nftables) keep their own.
"""
from __future__ import annotations

import errno
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path


def _sync_path(path: Path, flags: int) -> None:
    descriptor = os.open(path, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def sync_file(path: str | Path) -> None:
    _sync_path(Path(path), os.O_RDONLY)


def sync_directory(path: str | Path) -> None:
    _sync_path(Path(path), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))


def ensure_directory(path: str | os.PathLike[str], mode: int = 0o777) -> None:
    """``mkdir -p`` that raises instead of returning with a required sync skipped.

    On success these entries have been synced into their parents: every
    directory this call found missing, and the deepest one that already
    existed, because an interrupted or concurrent creator may not have synced
    it.  Higher ancestors are assumed durable; that does not hold for a tree
    someone created without syncing it.  Any ``OSError`` from opening or
    syncing a parent propagates, permission errors included.

    ``mode`` applies to the last component only, as with ``Path.mkdir``.  An
    existing directory keeps its mode and owner.  If the parent of a directory
    created by this call cannot be synced, removing that directory is attempted
    (a retry syncs it if it stays); one created by someone else is never removed.
    """
    target = Path(path)
    missing = []
    for component in (target, *target.parents):
        if component.is_dir():
            sync_directory(component.parent)
            break
        missing.append(component)
    for component in reversed(missing):
        created = False
        try:
            component.mkdir(mode=mode if component == target else 0o777)
            created = True
        except FileExistsError:
            if not component.is_dir():
                raise
        try:
            sync_directory(component.parent)
        except OSError:
            if created:
                try:
                    component.rmdir()
                except OSError:
                    pass
            raise


def _sync_tree(root: Path) -> None:
    """Fsync every regular file and directory below ``root``, children first."""

    def fail(error: OSError) -> None:
        raise error

    for directory, _subdirectories, names in os.walk(root, topdown=False, onerror=fail):
        for name in names:
            entry = Path(directory, name)
            # A symlink has no content; syncing its directory persists it.
            if stat.S_ISREG(entry.lstat().st_mode):
                sync_file(entry)
        sync_directory(directory)


def publish_directory(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
    """Move a finished directory tree to ``target``, contents durable first.

    Both paths must be on one filesystem.  ``target`` must not be a non-empty
    directory.  A failure before the rename leaves ``target`` absent; a failure
    syncing afterwards raises although the complete tree is already visible.
    Both parents are attempted even if one fails; the rename is not undone.
    """
    source_path, target_path = Path(source), Path(target)
    _sync_tree(source_path)
    os.rename(source_path, target_path)
    parents = [target_path.parent]
    if source_path.parent != target_path.parent:
        parents.append(source_path.parent)
    failures: list[OSError] = []
    for parent in parents:
        try:
            sync_directory(parent)
        except OSError as exc:
            failures.append(exc)
    if len(failures) == 1:
        raise failures[0]
    if failures:
        raise OSError(
            failures[0].errno or errno.EIO,
            "both parent directory syncs failed after rename: "
            + "; ".join(str(failure) for failure in failures),
        ) from failures[0]


@contextmanager
def _staged(target: Path, data: bytes, mode: int, owner: tuple[int, int] | None):
    descriptor, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if owner is not None:
                try:
                    os.fchown(stream.fileno(), *owner)
                except PermissionError:
                    pass
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield temporary
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def replace_bytes(
    path: str | Path, data: bytes, *, mode: int = 0o600, owner: tuple[int, int] | None = None
) -> None:
    """Atomically create or replace ``path``. The parent must already exist.

    ``owner`` is applied when permitted; an unprivileged caller keeps its own.
    """
    target = Path(path)
    with _staged(target, data, mode, owner) as temporary:
        os.replace(temporary, target)
    sync_directory(target.parent)


def create_bytes(path: str | Path, data: bytes, *, mode: int = 0o600) -> None:
    """Atomically publish a new file; raise FileExistsError instead of replacing."""
    target = Path(path)
    with _staged(target, data, mode, None) as temporary:
        os.link(temporary, target)
        os.unlink(temporary)  # one directory sync then covers both entries
    sync_directory(target.parent)
