#!/usr/bin/env python3
"""Choose the source tree used for Client Whitelist generation.

GitHub mode synchronizes an isolated data checkout. It never updates the
installed server-deployment checkout or its executable code.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
CONFIG_FILE = STATE_DIR / "routing" / "generation-source.yaml"
SNAPSHOT_DIR = STATE_DIR / "routing" / "sources" / "generation-source-checkout"
REPOSITORY_URL = "https://github.com/brusvv/server-deployment.git"
MANIFEST_RELATIVE = Path("config/routing/sources/client-whitelist.yaml")


class GenerationSourceError(RuntimeError):
    """Invalid generation-source configuration or unavailable source snapshot."""


def _no_symlinks(path: Path, label: str) -> None:
    for item in (path, *path.parents):
        if item.is_symlink():
            raise GenerationSourceError(f"symlink in {label} path is not allowed: {item}")


def _canonical_remote(value: str) -> str:
    value = value.strip()
    if value.startswith("git@github.com:"):
        value = "https://github.com/" + value.split(":", 1)[1]
    elif value.startswith("ssh://git@github.com/"):
        value = "https://github.com/" + value[len("ssh://git@github.com/"):]
    return value.removesuffix(".git").rstrip("/")


def _run(command: list[str], *, timeout: int = 300) -> str:
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise GenerationSourceError(f"Git/source operation failed: {exc}") from exc
    return result.stdout.strip()


def _git(root: Path, *args: str, timeout: int = 300) -> str:
    return _run(["git", "-C", str(root), *args], timeout=timeout)


def read_source_config(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path or CONFIG_FILE)
    _no_symlinks(target, "generation-source config")
    if not target.exists():
        return {"schema_version": 1, "source": "local"}
    try:
        if not target.is_file() or target.stat().st_size > 16 * 1024:
            raise GenerationSourceError("generation-source config must be a regular file up to 16 KiB")
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except GenerationSourceError:
        raise
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise GenerationSourceError(f"cannot read generation-source config: {exc}") from exc
    if (not isinstance(document, dict)
            or set(document) - {"schema_version", "source", "updated_at"}
            or document.get("schema_version") != 1
            or document.get("source") not in {"github", "local"}):
        raise GenerationSourceError("invalid generation-source config; expected schema_version: 1 and source: github/local")
    return document


def write_source_selection(source: str, path: str | Path | None = None) -> dict[str, Any]:
    if source not in {"github", "local"}:
        raise GenerationSourceError("generation source must be 'github' or 'local'")
    target = Path(path or CONFIG_FILE).expanduser().absolute()
    _no_symlinks(target, "generation-source config")
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(parent, 0o700)
    document = {
        "schema_version": 1,
        "source": source,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    raw = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return document


def generation_source_summary(path: str | Path | None = None) -> dict[str, Any]:
    source = read_source_config(path)["source"]
    return {
        "source": source,
        "label": "GitHub" if source == "github" else "Локальная копия",
        "config_file": str(Path(path or CONFIG_FILE)),
        "sync_before_generation": source == "github",
        "installed_repository_is_updated": False,
    }


def _active_branch(root: Path, repository_url: str) -> str:
    actual = _git(root, "remote", "get-url", "origin")
    if _canonical_remote(actual) != _canonical_remote(repository_url):
        raise GenerationSourceError("installed repository origin does not match the configured GitHub repository")
    branch = os.environ.get("SD_GENERATION_GITHUB_BRANCH", "").strip()
    if not branch:
        branch = _git(root, "branch", "--show-current")
    if not branch:
        raise GenerationSourceError("cannot determine active Git branch; check out a named branch first")
    _git(root, "check-ref-format", "--branch", branch)
    return branch


def _sync_snapshot(repository_url: str, branch: str, snapshot: Path) -> str:
    _no_symlinks(snapshot, "GitHub generation snapshot")
    snapshot.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(snapshot.parent, 0o700)
    if snapshot.exists():
        if not snapshot.is_dir() or snapshot.is_symlink():
            raise GenerationSourceError(f"GitHub snapshot path is not a real directory: {snapshot}")
        if _git(snapshot, "status", "--porcelain", "--untracked-files=all"):
            raise GenerationSourceError("GitHub generation snapshot has local changes; refusing to overwrite it")
        actual = _git(snapshot, "remote", "get-url", "origin")
        if _canonical_remote(actual) != _canonical_remote(repository_url):
            raise GenerationSourceError("GitHub snapshot origin does not match the expected repository")
        _git(snapshot, "fetch", "--quiet", "--depth=1", "origin", branch)
        _git(snapshot, "checkout", "--quiet", "--detach", "FETCH_HEAD", timeout=120)
    else:
        _run([
            "git", "clone", "--quiet", "--depth", "1",
            "--single-branch", "--branch", branch, repository_url, str(snapshot)
        ])
        os.chmod(snapshot, 0o700)
    commit = _git(snapshot, "rev-parse", "--verify", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise GenerationSourceError("GitHub snapshot did not resolve to a full commit SHA")
    manifest = snapshot / MANIFEST_RELATIVE
    _no_symlinks(manifest, "GitHub source manifest")
    if not manifest.is_file():
        raise GenerationSourceError(f"GitHub snapshot does not contain {MANIFEST_RELATIVE.as_posix()}")
    return commit


def prepare_generation_source(
    *,
    config_path: str | Path | None = None,
    state_dir: str | Path | None = None,
    repository_root: str | Path | None = None,
    repository_url: str = REPOSITORY_URL,
) -> dict[str, Any]:
    """Resolve the selected source and pin the GitHub snapshot to one commit."""
    config = read_source_config(config_path)
    root = Path(repository_root or ROOT).expanduser().resolve(strict=True)
    if config["source"] == "local":
        manifest = root / MANIFEST_RELATIVE
        _no_symlinks(manifest, "local source manifest")
        if not manifest.is_file():
            raise GenerationSourceError(f"local source manifest is missing: {manifest}")
        branch = commit = None
        try:
            branch = _git(root, "branch", "--show-current") or None
            commit = _git(root, "rev-parse", "--verify", "HEAD") or None
        except GenerationSourceError:
            pass
        return {
            "source": "local", "label": "Локальная копия",
            "repository_root": str(root), "manifest_path": str(manifest),
            "branch": branch, "commit": commit, "snapshot_path": None,
        }

    branch = _active_branch(root, repository_url)
    state = Path(state_dir or STATE_DIR).expanduser().absolute()
    snapshot = state / "routing" / "sources" / "generation-source-checkout"
    commit = _sync_snapshot(repository_url, branch, snapshot)
    return {
        "source": "github", "label": "GitHub", "repository": repository_url,
        "repository_root": str(snapshot),
        "manifest_path": str(snapshot / MANIFEST_RELATIVE),
        "branch": branch, "commit": commit, "snapshot_path": str(snapshot),
    }
