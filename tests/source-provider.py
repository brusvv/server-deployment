#!/usr/bin/env python3
"""Offline tests for pinned Client Whitelist source providers."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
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


# Runtime pins can also represent the reviewed v2fly repository.
v2fly = {
    "schema_version": 1,
    "provider_id": "v2fly",
    "repository": "https://github.com/v2fly/domain-list-community.git",
    "ref": "refs/heads/master",
    "commit": commit,
    "tags": ["youtube", "google"],
}
assert validate_provider_document(v2fly)["provider_id"] == "v2fly"
try:
    validate_provider_document(dict(v2fly, repository="https://github.com/attacker/repo.git"))
except SourceProviderError:
    pass
else:
    raise AssertionError("v2fly pin accepted a substituted repository")


def fake_annotated_tag(command, **kwargs):
    if command[-1] == "refs/heads/v1":
        return subprocess.CompletedProcess(command, 0, "", "")
    assert command == [
        "git", "ls-remote", "--exit-code",
        "https://github.com/example/repo.git", "refs/tags/v1",
    ]
    return subprocess.CompletedProcess(
        command, 0, f"{'d' * 40}\trefs/tags/v1\n{'e' * 40}\trefs/tags/v1^{{}}\n", ""
    )


assert resolve_remote_commit(
    "https://github.com/example/repo", "v1", run_fn=fake_annotated_tag
) == "e" * 40

# Server-side updater configuration is typed and private; large diffs require review.
import importlib.util
import yaml
auto_spec = importlib.util.spec_from_file_location(
    "source_auto_update", ROOT / "lib" / "routing" / "source_auto_update.py"
)
assert auto_spec is not None and auto_spec.loader is not None
auto = importlib.util.module_from_spec(auto_spec)
sys.modules[auto_spec.name] = auto
auto_spec.loader.exec_module(auto)

with tempfile.TemporaryDirectory() as temp:
    config = Path(temp) / "state" / "routing" / "auto-update.yaml"
    auto.CONFIG = config
    config_doc = {
        "schema_version": 1,
        "enabled": True,
        "schedule": "weekly",
        "updated_at": "2026-12-07T04:23:00+00:00",
    }
    auto.atomic(config, yaml.safe_dump(config_doc, sort_keys=False).encode())
    assert auto.read_config()["enabled"] is True
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.parent.stat().st_mode & 0o777 == 0o700

class ChangedRules:
    suffix_domains = tuple(f"new-{i}.example" for i in range(300))
    exact_domains = ("login.example",)
    networks = ("198.51.100.0/24",)

assert auto.compare(ChangedRules())["review_required"] is True



# Enabling the timer is fail-closed: a lifecycle failure leaves config disabled.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    auto.CONFIG = root / "state" / "routing" / "auto-update.yaml"
    auto.SYSTEMD = root / "systemd"
    real_geteuid = auto.os.geteuid
    real_lifecycle_factory = auto._systemd_lifecycle

    class FailingLifecycle:
        def activate(
            self, specs, *, persist_enabled, persist_disabled=None, verify_disabled=None
        ):
            raise auto.UpdateError(
                "injected systemd enable failure; auto-update remains disabled and recovery is required"
            )

    try:
        auto.os.geteuid = lambda: 0
        auto._systemd_lifecycle = lambda specs: FailingLifecycle()
        try:
            auto.configure(True, "weekly")
        except auto.UpdateError as exc:
            assert "remains disabled" in str(exc)
        else:
            raise AssertionError("systemd enable failure was not reported")
        assert auto.read_config()["enabled"] is False
        assert auto.CONFIG.stat().st_mode & 0o777 == 0o600
    finally:
        auto.os.geteuid = real_geteuid
        auto._systemd_lifecycle = real_lifecycle_factory
