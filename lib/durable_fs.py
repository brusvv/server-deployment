"""Durable file publication: stage, fsync, publish, fsync the parent directory.

A leaf module (standard library only). It owns durability and nothing else:
path, symlink, ownership and schema checks, locking and error mapping stay with
the caller. OSError propagates, and an error from the final directory fsync is
raised after the new content is already visible.

Writers that need a pinned parent inode or compare-and-exchange (Client
Whitelist, updater, journals, ownership ledger, nftables) keep their own.
"""
from __future__ import annotations

import os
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
    sync_directory(target.parent)
