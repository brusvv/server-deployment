#!/usr/bin/env python3
"""Offline tests for pinned Client Whitelist source providers."""
from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.source_provider import (  # noqa: E402
    ROSCOMVPN_PROXY_TAGS,
    SourceProviderError,
    checkout_path,
    clear_provider_config,
    load_provider_config,
    normalize_github_repository,
    normalize_ref,
    resolve_remote_commit,
    validate_provider_document,
    write_provider_config,
)

assert normalize_github_repository("https://github.com/brusvv/routing-sources") == (
    "https://github.com/brusvv/routing-sources.git"
)
assert normalize_github_repository("https://github.com/org/repo.git") == (
    "https://github.com/org/repo.git"
)
for bad in (
    "http://github.com/org/repo",
    "https://github.com.evil.example/org/repo",
    "https://github.com/org/repo/tree/main",
    "https://user:pass@github.com/org/repo",
    "git@github.com:org/repo.git",
):
    try:
        normalize_github_repository(bad)
    except SourceProviderError:
        pass
    else:
        raise AssertionError(f"unsafe repository URL accepted: {bad}")

assert normalize_ref("main") == "main"
for bad in ("../main", "/main", "main//evil", "main..evil", ""):
    try:
        normalize_ref(bad)
    except SourceProviderError:
        pass
    else:
        raise AssertionError(f"unsafe ref accepted: {bad!r}")

commit = "a" * 40
def fake_ls_remote(command, **kwargs):
    assert command == [
        "git", "ls-remote", "--exit-code", "--refs",
        "https://github.com/brusvv/routing-sources.git", "refs/heads/main",
    ]
    return subprocess.CompletedProcess(command, 0, f"{commit}\trefs/heads/main\n", "")

assert resolve_remote_commit(
    "https://github.com/brusvv/routing-sources",
    "main",
    run_fn=fake_ls_remote,
) == commit

with tempfile.TemporaryDirectory() as temp:
    provider_path = Path(temp) / "state" / "domain-provider.yaml"
    os_state = provider_path.parent
    doc = {
        "schema_version": 1,
        "provider_id": "custom",
        "repository": "https://github.com/brusvv/routing-sources.git",
        "ref": "main",
        "commit": commit,
        "tags": ["proxy", "direct"],
    }
    digest = write_provider_config(doc, path=provider_path)
    loaded, stored_digest = load_provider_config(provider_path)
    assert loaded == doc
    assert stored_digest == digest
    assert hashlib.sha256(provider_path.read_bytes()).hexdigest() == digest
    assert provider_path.stat().st_mode & 0o777 == 0o600
    assert os_state.stat().st_mode & 0o777 == 0o700
    expected_checkout = checkout_path("custom", commit, state_dir=os_state.parent)
    assert expected_checkout.name == "custom-" + commit[:12]
    assert clear_provider_config(provider_path) is True
    assert load_provider_config(provider_path) == (None, None)

roscom = {
    "schema_version": 1,
    "provider_id": "roscomvpn-geosite",
    "repository": "https://github.com/hydraponique/roscomvpn-geosite.git",
    "ref": "master",
    "commit": commit,
    "tags": ["youtube", "google-play", "telegram"],
}
assert validate_provider_document(roscom)["tags"] == ["youtube", "google-play", "telegram"]
for bad_tag in ("category-ru", "category-geoblock-ru", "github"):
    invalid = dict(roscom, tags=[bad_tag])
    try:
        validate_provider_document(invalid)
    except SourceProviderError:
        pass
    else:
        raise AssertionError(f"unsafe/incompatible RoscomVPN category accepted: {bad_tag}")

invalid = dict(roscom, repository="https://github.com/someone/else.git")
try:
    validate_provider_document(invalid)
except SourceProviderError:
    pass
else:
    raise AssertionError("RoscomVPN provider accepted a substituted repository")

print("Pinned source provider tests passed.")
