#!/usr/bin/env python3
"""Pinned runtime selectors for Client Whitelist domain-list repositories."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from typing import Any, Callable
from urllib.parse import urlsplit

import yaml

from routing.client_whitelist_candidate import ordered_lock_lease

DEFAULT_STATE_DIR = Path(os.environ.get("STATE_DIR", "/var/lib/server-deployment"))
DEFAULT_PROVIDER_FILE = DEFAULT_STATE_DIR / "routing" / "sources" / "domain-provider.yaml"
V2FLY_REPOSITORY = "https://github.com/v2fly/domain-list-community.git"
ROSCOMVPN_REPOSITORY = "https://github.com/hydraponique/roscomvpn-geosite.git"
ROSCOMVPN_PROXY_TAGS = ("youtube", "google-play", "telegram", "twitch", "twitch-ads")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9!._-]{0,127}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_REPO_PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$")


class SourceProviderError(ValueError):
    """Invalid or unsafe active domain source provider."""


def normalize_github_repository(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceProviderError("GitHub repository URL is required")
    raw = value.strip()
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not _REPO_PATH_RE.fullmatch(parsed.path)
    ):
        raise SourceProviderError(
            "Only public GitHub HTTPS repository URLs are accepted (https://github.com/owner/repo)"
        )
    path = parsed.path.rstrip("/")
    if not path.endswith(".git"):
        path += ".git"
    return "https://github.com" + path


def normalize_ref(value: str) -> str:
    if not isinstance(value, str) or not _REF_RE.fullmatch(value):
        raise SourceProviderError("Git ref must be a simple branch or tag name")
    if value.startswith("/") or value.endswith("/") or ".." in value or "//" in value or "@{" in value:
        raise SourceProviderError("Git ref contains an unsafe path sequence")
    return value


def validate_tags(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise SourceProviderError("At least one domain-list tag/category must be selected")
    tags: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _TAG_RE.fullmatch(item):
            raise SourceProviderError(f"Invalid domain-list tag: {item!r}")
        tags.append(item)
    if len(tags) != len(set(tags)):
        raise SourceProviderError("Domain-list tags contain duplicates")
    return tags


def resolve_remote_commit(
    repository: str,
    ref: str,
    *,
    run_fn: Callable = subprocess.run,
) -> str:
    """Resolve a branch or tag to an immutable commit SHA; branches win on name collision."""
    repo = normalize_github_repository(repository)
    branch_or_tag = normalize_ref(ref)

    def query(command: list[str], expected_ref: str, *, peel_tags: bool = False) -> str | None:
        try:
            proc = run_fn(
                command, check=True, capture_output=True, text=True, timeout=30
            )
        except (OSError, subprocess.SubprocessError):
            return None
        rows = [line.split() for line in (proc.stdout or "").splitlines() if line.strip()]
        refs = {
            row[1]: row[0] for row in rows
            if len(row) >= 2 and _SHA_RE.fullmatch(row[0])
        }
        if peel_tags and expected_ref + "^{}" in refs:
            return refs[expected_ref + "^{}"]
        return refs.get(expected_ref)

    if branch_or_tag.startswith("refs/tags/"):
        resolved = query(
            ["git", "ls-remote", "--exit-code", repo, branch_or_tag],
            branch_or_tag, peel_tags=True,
        )
    elif branch_or_tag.startswith("refs/"):
        resolved = query(
            ["git", "ls-remote", "--exit-code", "--refs", repo, branch_or_tag],
            branch_or_tag,
        )
    else:
        branch_ref = f"refs/heads/{branch_or_tag}"
        resolved = query(
            ["git", "ls-remote", "--exit-code", "--refs", repo, branch_ref],
            branch_ref,
        )
        if resolved is None:
            tag_ref = f"refs/tags/{branch_or_tag}"
            resolved = query(
                ["git", "ls-remote", "--exit-code", repo, tag_ref],
                tag_ref, peel_tags=True,
            )
    if resolved is None or not _SHA_RE.fullmatch(resolved):
        raise SourceProviderError(f"Git ref {branch_or_tag!r} did not resolve to one commit")
    return resolved


def validate_provider_document(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
        "schema_version", "provider_id", "repository", "ref", "commit", "tags"
    }:
        raise SourceProviderError("Domain provider document has an invalid schema")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise SourceProviderError("Unsupported domain provider schema_version")
    provider_id = value["provider_id"]
    if not isinstance(provider_id, str) or provider_id not in {"v2fly", "roscomvpn-geosite", "custom"}:
        raise SourceProviderError("Only roscomvpn-geosite and custom runtime providers may be stored")
    repository = normalize_github_repository(value["repository"])
    expected = ROSCOMVPN_REPOSITORY if provider_id == "roscomvpn-geosite" else V2FLY_REPOSITORY if provider_id == "v2fly" else repository
    if repository != expected:
        raise SourceProviderError("Provider repository does not match the selected provider")
    ref = normalize_ref(value["ref"])
    commit = value["commit"]
    if not isinstance(commit, str) or not _SHA_RE.fullmatch(commit):
        raise SourceProviderError("Provider commit must be a full 40-character SHA")
    tags = validate_tags(value["tags"])
    if provider_id == "roscomvpn-geosite" and any(tag not in ROSCOMVPN_PROXY_TAGS for tag in tags):
        raise SourceProviderError(
            "RoscomVPN Client Whitelist supports only proxy-compatible domain categories: "
            + ", ".join(ROSCOMVPN_PROXY_TAGS)
        )
    return {
        "schema_version": 1,
        "provider_id": provider_id,
        "repository": repository,
        "ref": ref,
        "commit": commit,
        "tags": tags,
    }


def _private_path(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise SourceProviderError(f"Symlink in domain provider path: {component}")


_READ_FROM_PATH = object()


def load_provider_config(
    path: str | Path = DEFAULT_PROVIDER_FILE, *, raw_content: bytes | None | object = _READ_FROM_PATH,
) -> tuple[dict[str, Any] | None, str | None]:
    target = Path(path)
    _private_path(target)
    if raw_content is _READ_FROM_PATH:
        if not target.exists():
            return None, None
        try:
            info = target.stat()
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
                raise SourceProviderError("Domain provider config must be a regular file with mode 0600")
            if stat.S_IMODE(target.parent.stat().st_mode) & 0o077:
                raise SourceProviderError("Domain provider directory must have mode 0700")
            if info.st_size <= 0 or info.st_size > 64 * 1024:
                raise SourceProviderError("Domain provider config is empty or too large")
            raw = target.read_bytes()
        except SourceProviderError:
            raise
        except OSError as exc:
            raise SourceProviderError(f"Cannot read domain provider config: {exc}") from exc
    else:
        raw = raw_content
        if raw is None:
            return None, None
        if not isinstance(raw, bytes) or not raw or len(raw) > 64 * 1024:
            raise SourceProviderError("Domain provider config is empty or too large")
        try:
            info = target.stat(follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info is not None and (
            not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise SourceProviderError("Domain provider config must be a regular file with mode 0600")
        try:
            parent_info = target.parent.stat()
        except FileNotFoundError:
            parent_info = None
        if parent_info is not None and stat.S_IMODE(parent_info.st_mode) & 0o077:
            raise SourceProviderError("Domain provider directory must have mode 0700")
    try:
        parsed = yaml.safe_load(raw.decode("utf-8"))
    except SourceProviderError:
        raise
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise SourceProviderError(f"Cannot read domain provider config: {exc}") from exc
    return validate_provider_document(parsed), hashlib.sha256(raw).hexdigest()


def write_provider_config(
    document: dict[str, Any],
    *,
    path: str | Path = DEFAULT_PROVIDER_FILE,
) -> str:
    validated = validate_provider_document(document)
    target = Path(path).expanduser().absolute()
    if target == Path(DEFAULT_PROVIDER_FILE).expanduser().absolute():
        raise SourceProviderError(
            "active provider config must be changed through source_provider_transaction; "
            "write_provider_config is reserved for staged candidate files"
        )
    _private_path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    raw = yaml.safe_dump(validated, allow_unicode=True, sort_keys=False).encode("utf-8")
    lock_path = target.parent / ("." + target.name + ".lock")
    with ordered_lock_lease((lock_path,)):
        descriptor, temporary = tempfile.mkstemp(prefix="." + target.name + ".", dir=str(target.parent))
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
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
    return hashlib.sha256(raw).hexdigest()


def clear_provider_config(path: str | Path = DEFAULT_PROVIDER_FILE) -> bool:
    target = Path(path).expanduser().absolute()
    if target == Path(DEFAULT_PROVIDER_FILE).expanduser().absolute():
        raise SourceProviderError(
            "active provider config must be reset through source_provider_transaction"
        )
    _private_path(target)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)
    lock_path = target.parent / ("." + target.name + ".lock")
    with ordered_lock_lease((lock_path,)):
        if not target.exists():
            return False
        if not target.is_file() or stat.S_IMODE(target.stat().st_mode) != 0o600:
            raise SourceProviderError("Refusing to remove a non-regular or non-private provider file")
        target.unlink()
        directory_fd = os.open(target.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return True


def checkout_path(
    provider_id: str | None,
    commit: str,
    *,
    state_dir: str | Path = DEFAULT_STATE_DIR,
) -> Path:
    base = Path(state_dir) / "routing" / "sources"
    if not provider_id or provider_id == "v2fly":
        return base / "domain-list-community"
    if not _SHA_RE.fullmatch(commit):
        raise SourceProviderError("Cannot build a provider checkout path from an invalid commit")
    safe_id = provider_id if re.fullmatch(r"[a-z0-9-]{1,48}", provider_id) else "custom"
    return base / "providers" / f"{safe_id}-{commit[:12]}"


def provider_summary(path: str | Path = DEFAULT_PROVIDER_FILE) -> dict[str, Any]:
    config, digest = load_provider_config(path)
    if config is None:
        return {
            "provider_id": "v2fly",
            "repository": V2FLY_REPOSITORY,
            "ref": "manifest-pinned",
            "commit": None,
            "tags": None,
            "override_active": False,
            "sha256": None,
        }
    return {**config, "override_active": True, "sha256": digest}


__all__ = [
    "DEFAULT_PROVIDER_FILE",
    "ROSCOMVPN_REPOSITORY",
    "ROSCOMVPN_PROXY_TAGS",
    "SourceProviderError",
    "clear_provider_config",
    "checkout_path",
    "load_provider_config",
    "normalize_github_repository",
    "normalize_ref",
    "provider_summary",
    "resolve_remote_commit",
    "validate_provider_document",
    "validate_tags",
    "write_provider_config",
]
