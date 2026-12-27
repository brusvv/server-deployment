#!/usr/bin/env python3
"""Offline tests for pinned Client Whitelist source providers."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from ownership.systemd_lifecycle import SystemdLifecycleError  # noqa: E402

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
import routing.source_provider_transaction as provider_tx  # noqa: E402


# Provider transaction locks must satisfy the exact shared private lock contract.
with tempfile.TemporaryDirectory() as temp:
    state_dir = Path(temp) / "sources"
    state_dir.mkdir(mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"

    lock_fds = provider_tx._lock_files(provider_path, override_path)
    try:
        expected_locks = (
            state_dir / ".client-whitelist-overrides.lock",
            state_dir / ".domain-provider.yaml.lock",
        )
        for lock_path in expected_locks:
            info = lock_path.stat()
            assert stat.S_ISREG(info.st_mode)
            assert info.st_uid == os.geteuid()
            assert info.st_nlink == 1
            assert stat.S_IMODE(info.st_mode) == 0o600
    finally:
        provider_tx._close_locks(lock_fds)

    provider_lock = state_dir / ".domain-provider.yaml.lock"
    os.link(provider_lock, state_dir / ".provider-lock-alias")
    try:
        provider_tx._lock_files(provider_path, override_path)
    except provider_tx.ProviderTransactionError as exc:
        assert "single-link" in str(exc)
    else:
        raise AssertionError("provider transaction accepted a hard-linked lock inode")

    (state_dir / ".provider-lock-alias").unlink()
    os.chmod(provider_lock, 0o640)
    try:
        provider_tx._lock_files(provider_path, override_path)
    except provider_tx.ProviderTransactionError as exc:
        assert "private" in str(exc)
    else:
        raise AssertionError("provider transaction accepted a non-private lock mode")

# Direct provider writers must never mutate the active config path.
active_provider_doc = {
    "schema_version": 1,
    "provider_id": "v2fly",
    "repository": "https://github.com/v2fly/domain-list-community.git",
    "ref": "refs/heads/master",
    "commit": "a" * 40,
    "tags": ["youtube"],
}
try:
    write_provider_config(active_provider_doc)
except SourceProviderError as exc:
    assert "source_provider_transaction" in str(exc)
else:
    raise AssertionError("direct active provider write was not blocked")
try:
    clear_provider_config()
except SourceProviderError as exc:
    assert "source_provider_transaction" in str(exc)
else:
    raise AssertionError("direct active provider removal was not blocked")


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


# A clean Extended+ install may have neither provider config nor overrides.
# The shared source-input lock directory must be created before observing the
# explicit absent state, so the built-in reviewed v2fly manifest remains usable.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_provider_path = auto.DEFAULT_PROVIDER_FILE
    old_override_path = auto.DEFAULT_OVERRIDE_FILE
    source_dir = root / "state" / "routing" / "sources"
    auto.DEFAULT_PROVIDER_FILE = source_dir / "domain-provider.yaml"
    auto.DEFAULT_OVERRIDE_FILE = source_dir / "client-whitelist-overrides.yaml"
    try:
        assert not source_dir.exists()
        baseline, snapshot = auto._capture_active_source_inputs()
        assert source_dir.is_dir()
        assert stat.S_IMODE(source_dir.stat().st_mode) == 0o700
        assert baseline["provider_config"]["state"] == "absent"
        assert baseline["provider_config"]["sha256"] is None
        assert baseline["operator_overrides"]["state"] == "absent"
        assert baseline["operator_overrides"]["sha256"] is None
        assert snapshot == {"provider_config": None, "operator_overrides": None}
        assert (source_dir / ".domain-provider.yaml.lock").is_file()
        assert (source_dir / ".client-whitelist-overrides.lock").is_file()

        provider, manifest = auto._load_active_source_snapshot(snapshot)
        assert provider is None
        assert manifest["dlc"]["repository"] == "https://github.com/v2fly/domain-list-community.git"
        auto._assert_active_source_inputs_match(baseline)
    finally:
        auto.DEFAULT_PROVIDER_FILE = old_provider_path
        auto.DEFAULT_OVERRIDE_FILE = old_override_path


# Preparation must parse provider and override inputs from the exact captured
# bytes, even if both active files are changed and restored during the run.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_provider_path = auto.DEFAULT_PROVIDER_FILE
    old_override_path = auto.DEFAULT_OVERRIDE_FILE
    source_dir = root / "state" / "routing" / "sources"
    source_dir.mkdir(parents=True, mode=0o700)
    auto.DEFAULT_PROVIDER_FILE = source_dir / "domain-provider.yaml"
    auto.DEFAULT_OVERRIDE_FILE = source_dir / "client-whitelist-overrides.yaml"

    original_provider = {
        "schema_version": 1,
        "provider_id": "v2fly",
        "repository": "https://github.com/v2fly/domain-list-community.git",
        "ref": "refs/heads/master",
        "commit": "a" * 40,
        "tags": ["youtube", "google"],
    }
    original_override = {
        "schema_version": 1,
        "dlc": {"tags": ["youtube"]},
        "client_whitelist": {
            "extra_domains": ["snapshot.example"],
            "extra_cidrs": ["198.51.100.0/24"],
        },
    }
    provider_bytes = yaml.safe_dump(original_provider, sort_keys=False).encode("utf-8")
    override_bytes = yaml.safe_dump(original_override, sort_keys=False).encode("utf-8")
    auto.DEFAULT_PROVIDER_FILE.write_bytes(provider_bytes)
    auto.DEFAULT_PROVIDER_FILE.chmod(0o600)
    auto.DEFAULT_OVERRIDE_FILE.write_bytes(override_bytes)
    auto.DEFAULT_OVERRIDE_FILE.chmod(0o600)

    try:
        baseline, snapshot = auto._capture_active_source_inputs()
        assert snapshot == {
            "provider_config": provider_bytes,
            "operator_overrides": override_bytes,
        }
        assert baseline["provider_config"]["sha256"] == hashlib.sha256(provider_bytes).hexdigest()
        assert baseline["operator_overrides"]["sha256"] == hashlib.sha256(override_bytes).hexdigest()

        transient_provider = dict(original_provider, commit="c" * 40, tags=["google"])
        transient_override = {
            "schema_version": 1,
            "dlc": {"tags": ["google"]},
            "client_whitelist": {
                "extra_domains": ["transient.example"],
                "extra_cidrs": ["203.0.113.0/24"],
            },
        }
        auto.DEFAULT_PROVIDER_FILE.write_bytes(
            yaml.safe_dump(transient_provider, sort_keys=False).encode("utf-8")
        )
        auto.DEFAULT_OVERRIDE_FILE.write_bytes(
            yaml.safe_dump(transient_override, sort_keys=False).encode("utf-8")
        )

        parsed_provider, active_manifest = auto._load_active_source_snapshot(snapshot)
        assert parsed_provider == original_provider
        assert active_manifest["dlc"]["commit"] == original_provider["commit"]
        assert active_manifest["dlc"]["tags"] == ["youtube"]
        assert "snapshot.example" in active_manifest["client_whitelist"]["extra_domains"]
        assert "transient.example" not in active_manifest["client_whitelist"]["extra_domains"]

        candidate_dir = root / "candidate"
        candidate_dir.mkdir(mode=0o700)
        candidate_provider = dict(original_provider, commit="b" * 40)
        candidate_provider_file = candidate_dir / "provider.yaml"
        auto.write_provider_config(candidate_provider, path=candidate_provider_file)
        candidate_manifest = auto._load_candidate_source_manifest(candidate_provider_file, snapshot)
        assert candidate_manifest["dlc"]["commit"] == candidate_provider["commit"]
        assert candidate_manifest["dlc"]["tags"] == ["youtube"]
        assert "snapshot.example" in candidate_manifest["client_whitelist"]["extra_domains"]
        assert "transient.example" not in candidate_manifest["client_whitelist"]["extra_domains"]

        # Restoring the active files makes the final CAS pass, while both
        # manifests above still prove they were built from the captured bytes.
        auto.DEFAULT_PROVIDER_FILE.write_bytes(provider_bytes)
        auto.DEFAULT_OVERRIDE_FILE.write_bytes(override_bytes)
        auto._assert_active_source_inputs_match(baseline)
    finally:
        auto.DEFAULT_PROVIDER_FILE = old_provider_path
        auto.DEFAULT_OVERRIDE_FILE = old_override_path


# Enabling the timer is fail-closed: a systemd failure leaves config disabled.
with tempfile.TemporaryDirectory(dir=os.environ.get("OWNERSHIP_TEST_ROOT", str(ROOT))) as temp:
    root = Path(temp)
    auto.STATE = root / "state"
    auto.STATE.mkdir(mode=0o700)
    os.chmod(auto.STATE, 0o700)
    auto.LOCK = auto.STATE / "routing" / "auto-update.lock"
    auto.CONFIG = auto.STATE / "routing" / "auto-update.yaml"
    auto.SYSTEMD = root / "systemd"
    auto.SYSTEMD.mkdir(mode=0o755)
    real_geteuid = auto.os.geteuid
    real_systemctl = auto.systemctl
    calls = []
    systemd_state = {"loaded": False, "active": False, "unit_file_state": "disabled"}
    specs_by_name = {
        spec["name"]: spec for spec in auto._systemd_unit_specs("weekly")
    }

    def fail_enable(*args, check=True):
        calls.append(args)
        command = args[0] if args else ""
        if command == "daemon-reload":
            systemd_state["loaded"] = True
        elif command == "enable":
            # Simulate an ambiguous enable result: systemd applied the change,
            # but the caller received an error and must prove compensation.
            systemd_state["active"] = True
            systemd_state["unit_file_state"] = "enabled"
            if check:
                raise auto.UpdateError("injected uncertain systemd enable result")
        elif command == "disable":
            systemd_state["active"] = False
            systemd_state["unit_file_state"] = "disabled"
        elif command == "show":
            unit_name = args[-1]
            spec = specs_by_name[unit_name]
            fragment = auto.SYSTEMD / unit_name
            if not systemd_state["loaded"] or not fragment.is_file():
                return subprocess.CompletedProcess(
                    args, 0,
                    f"Id={unit_name}\nLoadState=not-found\nFragmentPath=\n",
                    "",
                )
            properties = [
                f"Id={unit_name}",
                "LoadState=loaded",
                f"FragmentPath={fragment}",
                "NeedDaemonReload=no",
                "DropInPaths=",
                f"ActiveState={'active' if systemd_state['active'] else 'inactive'}",
                f"UnitFileState={systemd_state['unit_file_state'] if unit_name.endswith('.timer') else 'static'}",
            ]
            if unit_name.endswith(".service"):
                executable = spec["directive_value"].split(maxsplit=1)[0]
                properties.append(
                    f"ExecStart={{ path={executable} ; argv[]={spec['directive_value']} ; ignore_errors=no ; }}"
                )
            else:
                properties.extend([
                    f"TimersCalendar={{ OnCalendar={spec['directive_value']} ; next_elapse=not-available }}",
                    f"Unit={auto.SERVICE}",
                ])
            return subprocess.CompletedProcess(args, 0, "\n".join(properties) + "\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    try:
        auto.os.geteuid = lambda: 0
        auto.systemctl = fail_enable
        try:
            auto.configure(True, "weekly")
        except SystemdLifecycleError as exc:
            assert "injected uncertain systemd enable result" in str(exc)
            assert "compensation confirmed" in str(exc)
        else:
            raise AssertionError("uncertain systemd enable result was not compensated")
        assert auto.read_config()["enabled"] is False
        assert ("disable", "--now", auto.TIMER) in calls
    finally:
        auto.os.geteuid = real_geteuid
        auto.systemctl = real_systemctl


def prepare_rollback_fixture(root: Path, *, previous_provider_present=True):
    state = root / "state"
    routing = state / "routing"
    auto.STATE = state
    auto.DEFAULT_PROVIDER_FILE = routing / "domain-provider.yaml"
    auto.DEFAULT_OVERRIDE_FILE = routing / "client-whitelist-overrides.yaml"
    auto.ZONE = root / "etc" / "nftables.d" / "ru.zone"
    auto.GENERATED = routing / "generated" / "client-whitelist.txt"
    auto.PENDING = routing / "pending" / "source-update"
    auto.LOCK = routing / "auto-update.lock"
    auto.BACKUPS = routing / "backups" / "source-auto-update"
    auto.BACKUPS.mkdir(parents=True)
    auto.DEFAULT_PROVIDER_FILE.parent.mkdir(parents=True, exist_ok=True)
    auto.ZONE.parent.mkdir(parents=True, exist_ok=True)
    auto.GENERATED.parent.mkdir(parents=True, exist_ok=True)

    old_commit = "1" * 40
    new_commit = "2" * 40
    auto.DEFAULT_PROVIDER_FILE.write_text("new-provider", encoding="utf-8")
    auto.ZONE.write_text("new-zone", encoding="utf-8")
    auto.GENERATED.write_text("new-generated", encoding="utf-8")
    Path(str(auto.GENERATED) + ".manifest.json").write_text("new-sidecar", encoding="utf-8")
    auto.DEFAULT_PROVIDER_FILE.chmod(0o600)
    auto.ZONE.chmod(0o644)
    auto.GENERATED.chmod(0o600)
    Path(str(auto.GENERATED) + ".manifest.json").chmod(0o600)

    backup = auto.BACKUPS / "20261207T090000.000001Z"
    backup.mkdir()
    if previous_provider_present:
        (backup / "provider.yaml").write_text("old-provider", encoding="utf-8")
    (backup / "ru.zone").write_text("old-zone", encoding="utf-8")
    (backup / "client-whitelist.txt").write_text("old-generated", encoding="utf-8")
    (backup / "client-whitelist.txt.manifest.json").write_text("old-sidecar", encoding="utf-8")

    def checkout_path(provider_id, commit, *, state_dir):
        return Path(state_dir) / "routing" / "sources" / "providers" / f"{provider_id}-{commit[:12]}"

    auto.checkout_path = checkout_path
    previous_provider_id = "custom" if previous_provider_present else "v2fly"
    old_checkout = checkout_path(previous_provider_id, old_commit, state_dir=state)
    new_checkout = checkout_path("custom", new_commit, state_dir=state)
    old_checkout.parent.mkdir(parents=True)
    new_checkout.mkdir(parents=True)
    (new_checkout / ".git").write_text(new_commit, encoding="utf-8")
    previous_checkout = backup / "previous-checkout"
    previous_checkout.mkdir()
    (previous_checkout / ".git").write_text(old_commit, encoding="utf-8")

    active_provider = auto.DEFAULT_PROVIDER_FILE
    backup_provider = backup / "provider.yaml"

    def fake_load_provider_config(path=None):
        target = Path(path) if path is not None else active_provider
        if not target.is_file():
            return None, None
        return {"provider_id": "custom"}, "test-digest"

    def fake_load_source_manifest(path=None, *, overrides_path=None, provider_config_path=None):
        target = Path(provider_config_path) if provider_config_path is not None else active_provider
        is_previous = (
            target == backup_provider
            or (target == active_provider and
                (not target.is_file() or target.read_text(encoding="utf-8") == "old-provider"))
        )
        return {"dlc": {"commit": old_commit if is_previous else new_commit}}

    def fake_verify_dlc_checkout(path, manifest):
        assert Path(path).is_dir() and (Path(path) / ".git").is_file()
        assert (Path(path) / ".git").read_text(encoding="utf-8") == manifest["dlc"]["commit"]

    def fake_load_ru_zone(path):
        assert Path(path).is_file()
        return object()

    def fake_load_generated(path):
        assert Path(path).is_file()
        return object()

    auto.load_provider_config = fake_load_provider_config
    auto.load_source_manifest = fake_load_source_manifest
    auto.verify_dlc_checkout = fake_verify_dlc_checkout
    auto.load_ru_zone = fake_load_ru_zone
    auto.load_generated_expansion = fake_load_generated
    auto.git = lambda args, cwd=None, timeout=300: new_commit

    targets = {
        "provider.yaml": auto.DEFAULT_PROVIDER_FILE,
        "ru.zone": auto.ZONE,
        "client-whitelist.txt": auto.GENERATED,
        "client-whitelist.txt.manifest.json": Path(str(auto.GENERATED) + ".manifest.json"),
    }
    promoted_hashes = {name: auto.file_sha256(path) for name, path in targets.items()}
    index = {
        "schema_version": 2,
        "created_at": "2026-12-07T09:00:00+00:00",
        "files_existed": {name: (previous_provider_present if name == "provider.yaml" else True)
                          for name in targets},
        "previous_checkout": str(old_checkout),
        "new_checkout": str(new_checkout),
        "previous_checkout_moved": True,
        "new_checkout_installed": True,
        "previous_provider_id": previous_provider_id,
        "previous_commit": old_commit,
        "new_provider_id": "custom",
        "new_commit": new_commit,
        "promoted_sha256": promoted_hashes,
    }
    (backup / "backup-index.json").write_text(json.dumps(index), encoding="utf-8")
    return backup, targets, old_checkout, new_checkout, previous_checkout


# Successful manual rollback restores source files and the previous DLC checkout.
with tempfile.TemporaryDirectory() as temp:
    backup, targets, old_checkout, new_checkout, previous_checkout = prepare_rollback_fixture(Path(temp))
    result = auto.rollback_backup(backup)
    assert result["mode"] == "ROLLED_BACK"
    assert targets["provider.yaml"].read_text(encoding="utf-8") == "old-provider"
    assert targets["ru.zone"].read_text(encoding="utf-8") == "old-zone"
    assert targets["client-whitelist.txt"].read_text(encoding="utf-8") == "old-generated"
    assert Path(str(targets["client-whitelist.txt"]) + ".manifest.json").read_text(encoding="utf-8") == "old-sidecar"
    assert old_checkout.is_dir() and (old_checkout / ".git").read_text(encoding="utf-8") == "1" * 40
    assert not new_checkout.exists()
    assert previous_checkout.is_dir()  # the backup remains reusable


# A default v2fly deployment may legitimately have no provider override file.
with tempfile.TemporaryDirectory() as temp:
    backup, targets, old_checkout, new_checkout, previous_checkout = prepare_rollback_fixture(
        Path(temp), previous_provider_present=False
    )
    result = auto.rollback_backup(backup)
    assert result["mode"] == "ROLLED_BACK"
    assert result["previous_provider_id"] == "v2fly"
    assert not targets["provider.yaml"].exists()
    assert targets["ru.zone"].read_text(encoding="utf-8") == "old-zone"
    assert old_checkout.is_dir() and (old_checkout / ".git").read_text(encoding="utf-8") == "1" * 40
    assert not new_checkout.exists()


# Fault injection after the first restored file must put the promoted state back.
with tempfile.TemporaryDirectory() as temp:
    backup, targets, old_checkout, new_checkout, previous_checkout = prepare_rollback_fixture(Path(temp))

    def inject_rollback_failure(name, number):
        if number == 0:
            raise RuntimeError("injected mid-rollback failure")

    try:
        auto.rollback_backup(backup, failure_hook=inject_rollback_failure)
    except auto.UpdateRecoveryRequired as exc:
        assert "manual rollback is incomplete" in str(exc)
    else:
        raise AssertionError("fault-injected rollback unexpectedly succeeded")
    rollback_journal = json.loads((backup / "rollback-journal.json").read_text(encoding="utf-8"))
    assert rollback_journal["phase"] == "ROLLBACK_RECOVERY_REQUIRED"
    assert old_checkout.is_dir()
    assert new_checkout.is_dir() and (new_checkout / ".git").read_text(encoding="utf-8") == "2" * 40
    assert previous_checkout.is_dir()
    assert not list(auto.BACKUPS.glob(".rollback-*"))
    recovered = auto.recover_incomplete_promotions()
    assert any(item["backup"] == str(backup) for item in recovered["recovered"]), recovered
    assert targets["provider.yaml"].read_text(encoding="utf-8") == "old-provider"
    assert targets["ru.zone"].read_text(encoding="utf-8") == "old-zone"
    assert targets["client-whitelist.txt"].read_text(encoding="utf-8") == "old-generated"
    assert Path(str(targets["client-whitelist.txt"]) + ".manifest.json").read_text(encoding="utf-8") == "old-sidecar"
    assert old_checkout.is_dir() and (old_checkout / ".git").read_text(encoding="utf-8") == "1" * 40
    assert not new_checkout.exists()

print("Source auto-update rollback and fail-closed tests passed.")



# Generation source defaults to Local and stores its choice in a private file.
from routing import generation_source as generation
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state = root / "state"
    config_path = state / "routing" / "generation-source.yaml"
    assert generation.read_source_config(config_path)["source"] == "local"
    plan = generation.source_selection_plan("github", config_path)
    result = generation.apply_source_selection(plan, config_path)
    assert result.status.value == "verified" and result.changed is True
    assert result.action_id == "routing.generation.source.select"
    assert generation.read_source_config(config_path)["source"] == "github"
    lock_path = config_path.parent / ("." + config_path.name + ".lock")
    assert lock_path.stat().st_mode & 0o777 == 0o600

    # Plans created from the same state cannot both be applied.
    stale_plan = generation.source_selection_plan("local", config_path)
    fresh_plan = generation.source_selection_plan("github", config_path)
    generation.apply_source_selection(fresh_plan, config_path)
    try:
        generation.apply_source_selection(stale_plan, config_path)
    except generation.GenerationSourceStalePlan:
        pass
    else:
        raise AssertionError("stale generation-source plan was applied")

    # A failure before atomic publication leaves the previous config untouched.
    before = config_path.read_bytes()
    failing_plan = generation.source_selection_plan("local", config_path)
    original_replace = generation.os.replace
    def fail_before_replace(source, destination):
        raise OSError("injected replace failure")
    generation.os.replace = fail_before_replace
    try:
        try:
            generation.apply_source_selection(failing_plan, config_path)
        except OSError:
            pass
        else:
            raise AssertionError("fault-injected replace unexpectedly succeeded")
    finally:
        generation.os.replace = original_replace
    assert config_path.read_bytes() == before
    assert not [item for item in config_path.parent.glob("." + config_path.name + ".*") if item != lock_path]

    # Two concurrent plans for the same old state serialize under flock; only one wins CAS.
    import concurrent.futures
    import threading
    concurrent_path = root / "state" / "routing" / "concurrent-generation-source.yaml"
    plan_a = generation.source_selection_plan("local", concurrent_path)
    plan_b = generation.source_selection_plan("github", concurrent_path)
    barrier = threading.Barrier(2)
    def apply_racing_plan(plan):
        barrier.wait(timeout=5)
        try:
            return generation.apply_source_selection(plan, concurrent_path).status.value
        except generation.GenerationSourceStalePlan:
            return "stale"
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(apply_racing_plan, (plan_a, plan_b)))
    assert sorted(outcomes) == ["stale", "verified"], outcomes

    # A post-replacement read-back failure is surfaced as recovery-required.
    recovery_path = root / "state" / "routing" / "recovery-generation-source.yaml"
    recovery_plan = generation.source_selection_plan("github", recovery_path)
    original_reader = generation.read_source_config
    def fail_readback(path=None):
        raise generation.GenerationSourceError("injected read-back failure")
    generation.read_source_config = fail_readback
    try:
        try:
            generation.apply_source_selection(recovery_plan, recovery_path)
        except generation.GenerationSourceRecoveryRequired:
            pass
        else:
            raise AssertionError("post-replacement read-back failure was not marked recovery-required")
    finally:
        generation.read_source_config = original_reader
    assert recovery_path.is_file()
    assert config_path.stat().st_mode & 0o777 == 0o600
    assert config_path.parent.stat().st_mode & 0o777 == 0o700
    try:
        generation.write_source_selection("invalid", config_path)
    except generation.GenerationSourceError:
        pass
    else:
        raise AssertionError("invalid generation source was accepted")

# GitHub mode syncs an isolated snapshot at the active deployment branch.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    remote = root / "origin.git"
    working = root / "installed"
    state = root / "state"
    config_path = state / "routing" / "generation-source.yaml"

    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "init", "-b", "feature/test-source", str(working)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(working), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(working), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(working), "remote", "add", "origin", str(remote)], check=True)
    source_file = working / "config" / "routing" / "sources" / "client-whitelist.yaml"
    source_file.parent.mkdir(parents=True)
    source_file.write_text("generation: first\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(working), "add", "."], check=True)
    subprocess.run(["git", "-C", str(working), "commit", "-m", "first source"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(working), "push", "-u", "origin", "feature/test-source"], check=True, capture_output=True)

    generation.write_source_selection("github", config_path)
    first = generation.prepare_generation_source(
        config_path=config_path, state_dir=state, repository_root=working, repository_url=str(remote),
    )
    assert first["source"] == "github" and first["branch"] == "feature/test-source"
    snapshot_file = Path(first["repository_root"]) / "config/routing/sources/client-whitelist.yaml"
    assert snapshot_file.read_text(encoding="utf-8") == "generation: first\n"

    source_file.write_text("generation: second\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(working), "add", "."], check=True)
    subprocess.run(["git", "-C", str(working), "commit", "-m", "second source"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(working), "push"], check=True, capture_output=True)
    second = generation.prepare_generation_source(
        config_path=config_path, state_dir=state, repository_root=working, repository_url=str(remote),
    )
    assert second["commit"] != first["commit"]
    assert snapshot_file.read_text(encoding="utf-8") == "generation: second\n"

    snapshot_file.write_text("operator edit\n", encoding="utf-8")
    try:
        generation.prepare_generation_source(
            config_path=config_path, state_dir=state, repository_root=working, repository_url=str(remote),
        )
    except generation.GenerationSourceError as exc:
        assert "local changes" in str(exc)
    else:
        raise AssertionError("dirty GitHub snapshot was overwritten")

    generation.write_source_selection("local", config_path)
    local = generation.prepare_generation_source(
        config_path=config_path, state_dir=state, repository_root=working, repository_url=str(remote),
    )
    assert local["source"] == "local" and Path(local["repository_root"]) == working.resolve()
    assert snapshot_file.read_text(encoding="utf-8") == "operator edit\n"

print("Generation source selection and isolated snapshot tests passed.")


# Provider selection is a two-file compare-and-swap with a durable recovery journal.
from routing.source_provider_transaction import (  # noqa: E402
    ProviderTransactionError,
    apply_provider_selection_plan,
    build_provider_selection_plan,
    read_provider_selection_manifest,
    read_provider_selection_state,
)
from routing.whitelist.dlc import load_source_manifest  # noqa: E402
import yaml  # noqa: E402

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"

    default_manifest = load_source_manifest(overrides_path=None, provider_config_raw=None)
    old_provider = {
        "schema_version": 1,
        "provider_id": "custom",
        "repository": "https://github.com/brusvv/routing-sources.git",
        "ref": "main",
        "commit": commit,
        "tags": ["proxy"],
    }
    old_provider_raw = yaml.safe_dump(old_provider, allow_unicode=True, sort_keys=False).encode()
    provider_path.write_bytes(old_provider_raw)
    os.chmod(provider_path, 0o600)
    before_provider, before_override = read_provider_selection_state(provider_path, override_path)
    candidate_override = {
        "schema_version": 1,
        "dlc": {"tags": list(default_manifest["dlc"]["tags"])},
        "client_whitelist": {
            "extra_domains": list(default_manifest["client_whitelist"]["extra_domains"]),
            "extra_cidrs": list(default_manifest["client_whitelist"]["extra_cidrs"]),
        },
    }
    candidate_override_raw = yaml.safe_dump(
        candidate_override, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode()
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=before_provider,
        expected_override_raw=before_override,
    )
    result = apply_provider_selection_plan(
        plan,
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
    )
    assert result.status.value == "verified", result.to_dict()
    assert provider_path.exists() is False
    assert override_path.read_bytes() == candidate_override_raw
    assert not (state_dir / ".domain-provider-selection.transaction.json").exists()
    assert not list(state_dir.glob("*.backup")) and not list(state_dir.glob("*.stage"))
    no_op_plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=None,
        expected_override_raw=candidate_override_raw,
    )
    no_op = apply_provider_selection_plan(
        no_op_plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert no_op.status.value == "succeeded" and no_op.changed is False

# First-time selection can prepare a missing private state directory without preview-side effects.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "not-created" / "routing" / "sources"
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    before_provider, before_override = read_provider_selection_state(provider_path, override_path)
    assert before_provider is None and before_override is None
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=None,
        expected_override_raw=None,
    )
    assert state_dir.exists() is False
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "verified", result.to_dict()
    assert state_dir.stat().st_mode & 0o777 == 0o700
    assert override_path.read_bytes() == candidate_override_raw
    assert provider_path.exists() is False

# A second-file publication failure restores both original files.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    old_provider_raw = yaml.safe_dump(old_provider, allow_unicode=True, sort_keys=False).encode()
    old_override_raw = yaml.safe_dump(candidate_override, allow_unicode=True, sort_keys=False).encode()
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_replace = provider_tx.os.replace
    failed_once = {"value": False}
    def fail_second_publish(source, destination):
        if Path(destination) == override_path and not failed_once["value"]:
            failed_once["value"] = True
            raise OSError("injected second publication failure")
        return real_replace(source, destination)
    provider_tx.os.replace = fail_second_publish
    try:
        result = apply_provider_selection_plan(
            plan, provider_path=provider_path, override_path=override_path,
            provider_candidate=None, override_candidate=candidate_override_raw,
        )
    finally:
        provider_tx.os.replace = real_replace
    assert result.status.value == "failed", result.to_dict()
    assert provider_path.read_bytes() == old_provider_raw
    assert override_path.read_bytes() == old_override_raw
    assert not (state_dir / ".domain-provider-selection.transaction.json").exists()

# A process interruption after the first rename is rolled back before retry.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_replace = provider_tx.os.replace
    def interrupt_second_publish(source, destination):
        if Path(destination) == override_path:
            raise KeyboardInterrupt()
        return real_replace(source, destination)
    provider_tx.os.replace = interrupt_second_publish
    try:
        try:
            apply_provider_selection_plan(
                plan, provider_path=provider_path, override_path=override_path,
                provider_candidate=None, override_candidate=candidate_override_raw,
            )
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("injected process interruption did not escape")
    finally:
        provider_tx.os.replace = real_replace
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert journal.is_file()
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "verified", result.to_dict()
    assert provider_path.exists() is False
    assert override_path.read_bytes() == candidate_override_raw
    assert not journal.exists()

# A rollback failure leaves a recovery journal that the next invocation reconciles.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_replace = provider_tx.os.replace
    real_restore = provider_tx._restore_entry
    failed_publish = {"value": False}
    def fail_publish_then_allow_restore(source, destination):
        if Path(destination) == override_path and not failed_publish["value"]:
            failed_publish["value"] = True
            raise OSError("injected second publication failure")
        return real_replace(source, destination)
    def fail_rollback(parent, target, entry):
        raise OSError("injected rollback failure")
    provider_tx.os.replace = fail_publish_then_allow_restore
    provider_tx._restore_entry = fail_rollback
    try:
        result = apply_provider_selection_plan(
            plan, provider_path=provider_path, override_path=override_path,
            provider_candidate=None, override_candidate=candidate_override_raw,
        )
    finally:
        provider_tx.os.replace = real_replace
        provider_tx._restore_entry = real_restore
    assert result.status.value == "recovery_required", result.to_dict()
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert journal.is_file()
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "verified", result.to_dict()
    assert provider_path.exists() is False
    assert override_path.read_bytes() == candidate_override_raw
    assert not journal.exists()


# An interrupted APPLYING transaction must preserve a concurrent third-party edit.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_replace = provider_tx.os.replace
    def interrupt_second_publish_with_drift_setup(source, destination):
        if Path(destination) == override_path:
            raise KeyboardInterrupt()
        return real_replace(source, destination)
    provider_tx.os.replace = interrupt_second_publish_with_drift_setup
    try:
        try:
            apply_provider_selection_plan(
                plan, provider_path=provider_path, override_path=override_path,
                provider_candidate=None, override_candidate=candidate_override_raw,
            )
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("injected APPLYING interruption did not escape")
    finally:
        provider_tx.os.replace = real_replace

    concurrent_override = {
        "schema_version": 1,
        "dlc": {"tags": list(candidate_override["dlc"]["tags"])},
        "client_whitelist": {
            "extra_domains": list(candidate_override["client_whitelist"]["extra_domains"]) + ["preserve-me.example"],
            "extra_cidrs": list(candidate_override["client_whitelist"]["extra_cidrs"]),
        },
    }
    concurrent_raw = yaml.safe_dump(
        concurrent_override, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode()
    override_path.write_bytes(concurrent_raw)
    os.chmod(override_path, 0o600)

    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "recovery_required", result.to_dict()
    # The first resource had already reached this transaction's after-image,
    # so it may be safely compensated. The foreign second resource is untouched.
    assert provider_path.read_bytes() == old_provider_raw
    assert override_path.read_bytes() == concurrent_raw
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "RECOVERY_REQUIRED"


# A COMMITTED journal with live drift must never roll back over the edited file.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_cleanup = provider_tx._cleanup_journal
    def leave_committed_journal(parent, journal_path, doc):
        raise OSError("injected committed journal cleanup failure")
    provider_tx._cleanup_journal = leave_committed_journal
    try:
        result = apply_provider_selection_plan(
            plan, provider_path=provider_path, override_path=override_path,
            provider_candidate=None, override_candidate=candidate_override_raw,
        )
    finally:
        provider_tx._cleanup_journal = real_cleanup
    assert result.status.value == "recovery_required", result.to_dict()
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "COMMITTED"
    assert provider_path.exists() is False
    assert override_path.read_bytes() == candidate_override_raw

    concurrent_override = {
        "schema_version": 1,
        "dlc": {"tags": list(candidate_override["dlc"]["tags"])},
        "client_whitelist": {
            "extra_domains": list(candidate_override["client_whitelist"]["extra_domains"]) + ["committed-drift.example"],
            "extra_cidrs": list(candidate_override["client_whitelist"]["extra_cidrs"]),
        },
    }
    concurrent_raw = yaml.safe_dump(
        concurrent_override, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode()
    override_path.write_bytes(concurrent_raw)
    os.chmod(override_path, 0o600)

    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "recovery_required", result.to_dict()
    assert provider_path.exists() is False
    assert override_path.read_bytes() == concurrent_raw
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "COMMITTED"


# A PREPARED journal with unexpected live drift is a manual-recovery gate.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_write_journal = provider_tx._write_journal
    writes = {"count": 0}
    def interrupt_after_prepared(path, document):
        writes["count"] += 1
        if writes["count"] == 2:
            raise KeyboardInterrupt()
        return real_write_journal(path, document)
    provider_tx._write_journal = interrupt_after_prepared
    try:
        try:
            apply_provider_selection_plan(
                plan, provider_path=provider_path, override_path=override_path,
                provider_candidate=None, override_candidate=candidate_override_raw,
            )
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("injected PREPARED interruption did not escape")
    finally:
        provider_tx._write_journal = real_write_journal
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "PREPARED"

    concurrent_provider = old_provider_raw + b"\n# external prepared-state edit\n"
    provider_path.write_bytes(concurrent_provider)
    os.chmod(provider_path, 0o600)
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "recovery_required", result.to_dict()
    assert provider_path.read_bytes() == concurrent_provider
    assert override_path.read_bytes() == old_override_raw
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "RECOVERY_REQUIRED"


# A ROLLED_BACK journal is terminal: later operator edits must never be replaced.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    real_replace = provider_tx.os.replace
    real_cleanup = provider_tx._cleanup_journal
    def fail_second_publish_for_rolled_back(source, destination):
        if Path(destination) == override_path:
            raise OSError("injected publication failure before rollback")
        return real_replace(source, destination)
    def interrupt_rolled_back_cleanup(parent, journal_path, doc):
        raise KeyboardInterrupt()
    provider_tx.os.replace = fail_second_publish_for_rolled_back
    provider_tx._cleanup_journal = interrupt_rolled_back_cleanup
    try:
        try:
            apply_provider_selection_plan(
                plan, provider_path=provider_path, override_path=override_path,
                provider_candidate=None, override_candidate=candidate_override_raw,
            )
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("injected post-rollback cleanup interruption did not escape")
    finally:
        provider_tx.os.replace = real_replace
        provider_tx._cleanup_journal = real_cleanup
    journal = state_dir / ".domain-provider-selection.transaction.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "ROLLED_BACK"
    assert provider_path.read_bytes() == old_provider_raw
    assert override_path.read_bytes() == old_override_raw

    concurrent_provider = old_provider_raw + b"\n# external post-rollback edit\n"
    provider_path.write_bytes(concurrent_provider)
    os.chmod(provider_path, 0o600)
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "recovery_required", result.to_dict()
    assert provider_path.read_bytes() == concurrent_provider
    assert override_path.read_bytes() == old_override_raw
    assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "ROLLED_BACK"

# A stale second resource invalidates the combined plan before either write.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state" / "routing" / "sources"
    state_dir.mkdir(parents=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_path,
        override_path=override_path,
        provider_candidate=None,
        override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw,
        expected_override_raw=old_override_raw,
    )
    concurrent_override = {
        "schema_version": 1,
        "dlc": {"tags": list(candidate_override["dlc"]["tags"])},
        "client_whitelist": {
            "extra_domains": list(candidate_override["client_whitelist"]["extra_domains"]) + ["concurrent.example"],
            "extra_cidrs": list(candidate_override["client_whitelist"]["extra_cidrs"]),
        },
    }
    concurrent_raw = yaml.safe_dump(
        concurrent_override, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode()
    override_path.write_bytes(concurrent_raw)
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
    )
    assert result.status.value == "failed"
    assert provider_path.read_bytes() == old_provider_raw
    assert override_path.read_bytes() == concurrent_raw



# The plan is bound to the exact provider, override and manifest paths.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_a = root / "a"
    state_b = root / "b"
    state_a.mkdir(mode=0o700)
    state_b.mkdir(mode=0o700)
    provider_a, override_a = state_a / "domain-provider.yaml", state_a / "client-whitelist-overrides.yaml"
    provider_b, override_b = state_b / "domain-provider.yaml", state_b / "client-whitelist-overrides.yaml"
    for path in (provider_a, override_a, provider_b, override_b):
        path.write_bytes(old_provider_raw if path.name == "domain-provider.yaml" else old_override_raw)
        os.chmod(path, 0o600)
    plan = build_provider_selection_plan(
        provider_path=provider_a, override_path=override_a,
        provider_candidate=None, override_candidate=candidate_override_raw,
        expected_provider_raw=old_provider_raw, expected_override_raw=old_override_raw,
    )
    try:
        apply_provider_selection_plan(
            plan, provider_path=provider_b, override_path=override_b,
            provider_candidate=None, override_candidate=candidate_override_raw,
        )
    except ProviderTransactionError:
        pass
    else:
        raise AssertionError("provider plan was accepted for different target paths")
    assert provider_b.read_bytes() == old_provider_raw
    assert override_b.read_bytes() == old_override_raw

# A source manifest edit after preview invalidates the plan before either file changes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state"
    state_dir.mkdir(mode=0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_path.write_bytes(old_provider_raw)
    override_path.write_bytes(old_override_raw)
    os.chmod(provider_path, 0o600)
    os.chmod(override_path, 0o600)
    manifest_path = root / "client-whitelist.yaml"
    manifest_raw = read_provider_selection_manifest()
    manifest_path.write_bytes(manifest_raw)
    plan = build_provider_selection_plan(
        provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
        manifest_path=manifest_path,
        expected_provider_raw=old_provider_raw, expected_override_raw=old_override_raw,
        expected_manifest_raw=manifest_raw,
    )
    manifest_path.write_bytes(manifest_raw + b"\\n# changed after preview\\n")
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=None, override_candidate=candidate_override_raw,
        manifest_path=manifest_path,
    )
    assert result.status.value == "failed"
    assert provider_path.read_bytes() == old_provider_raw
    assert override_path.read_bytes() == old_override_raw

# The custom-provider path can create both files when neither exists yet.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    state_dir = root / "state"
    state_dir.mkdir(mode=0o700)
    provider_path = state_dir / "domain-provider.yaml"
    override_path = state_dir / "client-whitelist-overrides.yaml"
    provider_doc = validate_provider_document({
        "schema_version": 1,
        "provider_id": "custom",
        "repository": "https://github.com/brusvv/routing-sources.git",
        "ref": "main",
        "commit": commit,
        "tags": ["proxy"],
    })
    provider_candidate_raw = yaml.safe_dump(
        provider_doc, allow_unicode=True, sort_keys=False
    ).encode()
    custom_override = {
        "schema_version": 1,
        "dlc": {"tags": ["proxy"]},
        "client_whitelist": {
            "extra_domains": list(default_manifest["client_whitelist"]["extra_domains"]),
            "extra_cidrs": list(default_manifest["client_whitelist"]["extra_cidrs"]),
        },
    }
    custom_override_raw = yaml.safe_dump(
        custom_override, allow_unicode=True, sort_keys=False, default_flow_style=False
    ).encode()
    plan = build_provider_selection_plan(
        provider_path=provider_path, override_path=override_path,
        provider_candidate=provider_candidate_raw, override_candidate=custom_override_raw,
        expected_provider_raw=None, expected_override_raw=None,
    )
    result = apply_provider_selection_plan(
        plan, provider_path=provider_path, override_path=override_path,
        provider_candidate=provider_candidate_raw, override_candidate=custom_override_raw,
    )
    assert result.status.value == "verified", result.to_dict()
    assert provider_path.read_bytes() == provider_candidate_raw
    assert override_path.read_bytes() == custom_override_raw
    assert provider_path.stat().st_mode & 0o777 == 0o600

print("Provider selection transaction, path/manifest binding, custom provider, rollback and interruption recovery tests passed.")


# Scheduled source candidates are sealed as one exact bundle; any source,
# generated artifact or provenance byte drift invalidates the whole snapshot.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    candidate = root / "pending" / "source-update"
    checkout = candidate / "checkout"
    checkout.mkdir(parents=True)
    old_provider_path, old_override_path = auto.DEFAULT_PROVIDER_FILE, auto.DEFAULT_OVERRIDE_FILE
    source_input_dir = root / "state" / "routing" / "sources"
    source_input_dir.mkdir(parents=True, mode=0o700)
    auto.DEFAULT_PROVIDER_FILE = source_input_dir / "domain-provider.yaml"
    auto.DEFAULT_OVERRIDE_FILE = source_input_dir / "client-whitelist-overrides.yaml"
    provider = {
        "schema_version": 1,
        "provider_id": "v2fly",
        "repository": "https://github.com/v2fly/domain-list-community.git",
        "ref": "refs/heads/master",
        "commit": "a" * 40,
        "tags": ["youtube", "google"],
    }
    (candidate / "provider.yaml").write_text(
        yaml.safe_dump(provider, sort_keys=False), encoding="utf-8"
    )
    auto.DEFAULT_PROVIDER_FILE.write_text(
        yaml.safe_dump(provider, sort_keys=False), encoding="utf-8"
    )
    for name, raw in (
        ("ru.zone", b"ipv4-zone-snapshot"),
        ("ru6.zone", b"ipv6-zone-snapshot"),
        ("client-whitelist.txt", b"domain:example.org\n"),
        ("client-whitelist.txt.manifest.json", b'{"artifact_sha256":"test"}\\n'),
    ):
        (candidate / name).write_bytes(raw)

    def fake_bundle_git(args, cwd=None, timeout=300):
        if args == ["remote", "get-url", "origin"]:
            return provider["repository"]
        if args == ["rev-parse", "--verify", "HEAD"]:
            return provider["commit"]
        if args == ["status", "--porcelain", "--untracked-files=all"]:
            return ""
        raise AssertionError(args)

    with patch.object(auto, "git", side_effect=fake_bundle_git):
        sealed = auto._seal_candidate_bundle(
            candidate,
            checked_at="2026-12-17T01:00:00+00:00",
            provider_id=provider["provider_id"],
            repository=provider["repository"],
            ref=provider["ref"],
            commit=provider["commit"],
        )
        verified, payload = auto._read_candidate_bundle(candidate)
        assert verified["bundle_sha256"] == sealed["bundle_sha256"]
        assert payload["ru.zone"] == b"ipv4-zone-snapshot"
        assert payload["ru6.zone"] == b"ipv6-zone-snapshot"
        assert (candidate / auto.BUNDLE_MANIFEST_NAME).read_bytes().endswith(b"\n")

        (candidate / "ru6.zone").write_bytes(b"tampered-ipv6-zone")
        try:
            auto._read_candidate_bundle(candidate, expected_bundle_sha256=sealed["bundle_sha256"])
        except auto.UpdateError as exc:
            assert "changed after it was sealed" in str(exc)
        else:
            raise AssertionError("tampered source snapshot passed bundle verification")
    auto.DEFAULT_PROVIDER_FILE = old_provider_path
    auto.DEFAULT_OVERRIDE_FILE = old_override_path


# Source auto-update captures the active Panel plan before promotion and
# includes the plan, delivery and lifecycle-state fingerprints in the bundle.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    candidate = root / "candidate"
    candidate.mkdir()
    (candidate / "client-whitelist.txt").write_bytes(b"domain:panel-candidate")
    (candidate / "client-whitelist.txt.manifest.json").write_bytes(b'{"candidate":"panel"}')
    managed_sidecar = root / "managed" / "client-whitelist-sidecar.json"
    managed_sidecar.parent.mkdir(mode=0o700)
    managed_sidecar.write_bytes(b'{"managed":"singbox-state"}')
    lifecycle_state = root / "lifecycle.json"
    lifecycle_state.write_text('{"status":"ACTIVE"}', encoding="utf-8")
    lifecycle_fingerprint = hashlib.sha256(lifecycle_state.read_bytes()).hexdigest()
    from routing import client_whitelist_lifecycle as panel_lifecycle
    from routing import client_protection as panel_protection
    from routing.whitelist import api as whitelist_api
    old_lifecycle_path = panel_lifecycle.DEFAULT_STATE_FILE
    panel_lifecycle.DEFAULT_STATE_FILE = lifecycle_state
    try:
        with (
            patch.object(
                panel_lifecycle,
                "status",
                return_value={
                    "status": "ACTIVE",
                    "scope_mode": "RESPONSE_RULES",
                    "formats": ["singbox", "xray"],
                },
            ),
            patch.object(
                panel_protection,
                "preview_active_client_protection",
                return_value={
                    "status": "READY",
                    "delivery_fingerprint": "1" * 64,
                    "client_whitelist_preview": {
                        "plan_sha256": "2" * 64,
                        "total_templates": 2,
                    },
                },
            ) as panel_preview,
            patch.object(panel_protection, "DEFAULT_SIDECAR_FILE", managed_sidecar),
        ):
            binding = auto._preview_source_candidate_panel(candidate)
            assert binding["lifecycle_status"] == "ACTIVE"
            assert binding["lifecycle_state_sha256"] == lifecycle_fingerprint
            assert binding["delivery_fingerprint"] == "1" * 64
            assert binding["plan_sha256"] == "2" * 64
            panel_preview.assert_called_once()
            assert panel_preview.call_args.args[0] == candidate / "client-whitelist.txt"
            assert panel_preview.call_args.kwargs["sidecar_file"] == managed_sidecar
            assert (
                panel_preview.call_args.kwargs["expected_candidate_sidecar_sha256"]
                == hashlib.sha256((candidate / "client-whitelist.txt.manifest.json").read_bytes()).hexdigest()
            )
            assert (
                panel_preview.call_args.kwargs["expected_candidate_artifact_sha256"]
                == hashlib.sha256((candidate / "client-whitelist.txt").read_bytes()).hexdigest()
            )

            # The explicit all-five path must use the same managed sidecar
            # while retaining the candidate manifest as a separate digest.
            with (
                patch.object(
                    panel_lifecycle,
                    "status",
                    return_value={
                        "status": "ACTIVE",
                        "scope_mode": "EXPLICIT_ALL_FIVE_FORMATS",
                        "formats": list(whitelist_api.FORMATS),
                    },
                ),
                patch.object(
                    whitelist_api,
                    "preview_client_whitelist",
                    return_value={"plan_sha256": "5" * 64, "total_templates": 5},
                ) as explicit_preview,
            ):
                explicit_binding = auto._preview_source_candidate_panel(candidate)
                explicit_preview.assert_called_once()
                assert explicit_preview.call_args.kwargs["sidecar_file"] == managed_sidecar
                assert (
                    explicit_preview.call_args.kwargs["expected_candidate_sidecar_sha256"]
                    == hashlib.sha256((candidate / "client-whitelist.txt.manifest.json").read_bytes()).hexdigest()
                )
                assert explicit_preview.call_args.kwargs["expected_candidate_artifact_sha256"] == hashlib.sha256(
                    (candidate / "client-whitelist.txt").read_bytes()
                ).hexdigest()
                assert explicit_binding["plan_sha256"] == "5" * 64

            bundle = {
                "panel_binding": binding,
            }
            with patch.object(
                panel_protection,
                "preview_active_client_protection",
                return_value={
                    "status": "READY",
                    "delivery_fingerprint": "3" * 64,
                    "client_whitelist_preview": {
                        "plan_sha256": "2" * 64,
                        "total_templates": 2,
                    },
                },
            ):
                try:
                    auto._verify_source_candidate_panel_binding(candidate, bundle)
                except auto.UpdateError as exc:
                    assert "Panel template plan changed" in str(exc)
                else:
                    raise AssertionError("changed Panel delivery fingerprint passed candidate revalidation")
    finally:
        panel_lifecycle.DEFAULT_STATE_FILE = old_lifecycle_path


# Active Panel synchronization is bound to the exact promoted artifact+sidecar
# fingerprints. A mismatch fails closed and cannot invoke the Panel writer.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    auto.GENERATED = root / "state" / "routing" / "generated" / "client-whitelist.txt"
    auto.GENERATED.parent.mkdir(parents=True, mode=0o700)
    auto.GENERATED.write_bytes(b"domain:example.org\\n")
    sidecar_path = Path(str(auto.GENERATED) + ".manifest.json")
    sidecar_path.write_bytes(b'{"source":"fixture"}\n')
    artifact_sha = hashlib.sha256(auto.GENERATED.read_bytes()).hexdigest()
    sidecar_sha = hashlib.sha256(sidecar_path.read_bytes()).hexdigest()

    from routing import client_protection as client_protection_module
    from routing import client_whitelist_lifecycle as client_lifecycle_module
    with (
        patch.object(
            client_lifecycle_module,
            "status",
            return_value={"status": "ACTIVE"},
        ),
        patch.object(
            client_protection_module,
            "sync_active_client_whitelist",
            return_value={"mode": "SYNCHRONIZED", "status": "ACTIVE", "panel_changed": True},
        ) as panel_sync,
    ):
        panel_binding = {
            "schema_version": 1,
            "lifecycle_status": "ACTIVE",
            "lifecycle_state_sha256": None,
            "delivery_fingerprint": "1" * 64,
            "plan_sha256": "2" * 64,
            "formats": ["singbox"],
        }
        synced = auto.synchronize_active_client_templates(
            expected_artifact_sha256=artifact_sha,
            expected_sidecar_sha256=sidecar_sha,
            panel_binding=panel_binding,
        )
        panel_sync.assert_called_once_with(
            auto.GENERATED,
            expected_plan_fingerprint="2" * 64,
            expected_delivery_fingerprint="1" * 64,
            expected_lifecycle_state_sha256=None,
            expected_candidate_artifact_sha256=artifact_sha,
            expected_candidate_sidecar_sha256=sidecar_sha,
            enforce_current_sources=False,
        )
        assert synced["plan_sha256"] == "2" * 64
        assert synced["delivery_fingerprint"] == "1" * 64
        assert synced["candidate_artifact_sha256"] == artifact_sha
        assert synced["candidate_sidecar_sha256"] == sidecar_sha

    with (
        patch.object(client_lifecycle_module, "status", return_value={"status": "ACTIVE"}),
        patch.object(
            client_protection_module,
            "sync_active_client_whitelist",
            side_effect=AssertionError("Panel writer must not run for a stale source pair"),
        ),
    ):
        stale = auto.synchronize_active_client_templates(
            expected_artifact_sha256="0" * 64,
            expected_sidecar_sha256=sidecar_sha,
        )
        assert stale["mode"] == "FAILED"
        assert stale["status"] == "ACTIVE"
        assert stale["panel_changed"] is False
        assert "matches" in stale["error"]



# Injected failure between the generated artifact and sidecar replacements
# exercises process-level promotion rollback from the durable journal.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_globals = {
        "STATE": auto.STATE,
        "DEFAULT_PROVIDER_FILE": auto.DEFAULT_PROVIDER_FILE,
        "DEFAULT_OVERRIDE_FILE": auto.DEFAULT_OVERRIDE_FILE,
        "ZONE": auto.ZONE,
        "IPV6_ZONE": auto.IPV6_ZONE,
        "GENERATED": auto.GENERATED,
        "BACKUPS": auto.BACKUPS,
    }
    state = root / "state"
    routing = state / "routing"
    generated_dir = routing / "generated"
    source_dir = routing / "sources"
    backups = routing / "backups" / "source-auto-update"
    for path in (routing, generated_dir, source_dir, backups):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    auto.STATE = state
    auto.DEFAULT_PROVIDER_FILE = routing / "provider.yaml"
    auto.DEFAULT_OVERRIDE_FILE = routing / "client-whitelist-overrides.yaml"
    auto.ZONE = routing / "ru.zone"
    auto.IPV6_ZONE = routing / "ru6.zone"
    auto.GENERATED = generated_dir / "client-whitelist.txt"
    auto.BACKUPS = backups

    repo_url = "https://github.com/v2fly/domain-list-community.git"
    old_commit, new_commit = "1" * 40, "2" * 40
    old_provider = {
        "schema_version": 1, "provider_id": "v2fly", "repository": repo_url,
        "ref": "refs/heads/master", "commit": old_commit, "tags": ["youtube"],
    }
    new_provider = dict(old_provider, commit=new_commit)
    old_manifest = {"dlc": {"repository": repo_url, "commit": old_commit, "tags": ["youtube"]}}
    new_manifest = {"dlc": {"repository": repo_url, "commit": new_commit, "tags": ["youtube"]}}

    auto.DEFAULT_PROVIDER_FILE.write_text(yaml.safe_dump(old_provider), encoding="utf-8")
    original_override = b"schema_version: 1\ndomains: []\ncidrs: []\n"
    auto.DEFAULT_OVERRIDE_FILE.write_bytes(original_override)
    auto.ZONE.write_bytes(b"old-ipv4-zone")
    auto.IPV6_ZONE.write_bytes(b"old-ipv6-zone")
    auto.GENERATED.write_bytes(b"old-artifact")
    Path(str(auto.GENERATED) + ".manifest.json").write_bytes(b"old-sidecar")

    old_checkout = source_dir / f"v2fly-{old_commit[:12]}"
    old_checkout.mkdir()
    (old_checkout / ".git").mkdir()
    candidate = routing / "pending" / "source-update"
    candidate.mkdir(parents=True)
    (candidate / "provider.yaml").write_text(yaml.safe_dump(new_provider), encoding="utf-8")
    (candidate / "ru.zone").write_bytes(b"new-ipv4-zone")
    (candidate / "ru6.zone").write_bytes(b"new-ipv6-zone")
    (candidate / "client-whitelist.txt").write_bytes(b"new-artifact")
    (candidate / "client-whitelist.txt.manifest.json").write_bytes(b"new-sidecar")
    new_candidate_checkout = candidate / "checkout"
    new_candidate_checkout.mkdir()
    (new_candidate_checkout / ".git").mkdir()

    def fake_checkout_path(provider_id, commit, *, state_dir):
        return Path(state_dir) / "routing" / "sources" / f"{provider_id}-{commit[:12]}"

    def fake_manifest(*, provider_config_path=None, provider_config_raw=None, **kwargs):
        if provider_config_path is None:
            try:
                current = yaml.safe_load(auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8"))
            except OSError:
                current = None
            return new_manifest if isinstance(current, dict) and current.get("commit") == new_commit else old_manifest
        if Path(provider_config_path).name == "candidate-provider.yaml":
            return new_manifest
        return new_manifest if Path(provider_config_path) == candidate / "provider.yaml" else old_manifest

    def fake_load_provider(path=None):
        if path is None or Path(path) == auto.DEFAULT_PROVIDER_FILE:
            try:
                current = yaml.safe_load(auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8"))
            except OSError:
                current = None
            return (new_provider if isinstance(current, dict) and current.get("commit") == new_commit else old_provider), None
        if Path(path).name == "candidate-provider.yaml":
            return new_provider, None
        if Path(path).name == "provider.yaml":
            return old_provider, None
        return old_provider, None

    def fake_auto_git(args, cwd=None, timeout=300):
        if args == ["remote", "get-url", "origin"]:
            return repo_url
        if args == ["rev-parse", "--verify", "HEAD"]:
            return new_commit
        if args == ["status", "--porcelain", "--untracked-files=all"]:
            return ""
        raise AssertionError(args)

    bundle = None
    with (
        patch.object(auto, "git", side_effect=fake_auto_git),
        patch.object(auto, "checkout_path", side_effect=fake_checkout_path),
        patch.object(auto, "load_source_manifest", side_effect=fake_manifest),
        patch.object(auto, "load_provider_config", side_effect=fake_load_provider),
        patch.object(auto, "verify_dlc_checkout"),
        patch.object(auto, "load_ru_zone", return_value=object()),
        patch.object(auto, "load_ru_ipv6_zone", return_value=object()),
        patch.object(auto, "load_generated_expansion", return_value=object()),
    ):
        bundle = auto._seal_candidate_bundle(
            candidate,
            checked_at="2026-12-17T01:00:00+00:00",
            provider_id="v2fly",
            repository=repo_url,
            ref="refs/heads/master",
            commit=new_commit,
        )

        # A candidate must not overwrite provider or override changes made
        # while it was waiting for manual approval. Both checks run through
        # the same promotion lock set and must fail before backup/publication.
        original_provider = auto.DEFAULT_PROVIDER_FILE.read_bytes()
        original_override = auto.DEFAULT_OVERRIDE_FILE.read_bytes()
        changed_provider = yaml.safe_dump(dict(old_provider, tags=["youtube", "google"])).encode("utf-8")
        for changed_path, changed_bytes, label in (
            (auto.DEFAULT_PROVIDER_FILE, changed_provider, "provider config"),
            (auto.DEFAULT_OVERRIDE_FILE, b"schema_version: 1\ndomains: [stale.example]\ncidrs: []\n", "operator overrides"),
        ):
            changed_path.write_bytes(changed_bytes)
            try:
                auto.promote(candidate)
            except auto.UpdateError as exc:
                assert "active provider config or Client Whitelist source overrides changed" in str(exc), (label, str(exc))
            else:
                raise AssertionError(f"stale source candidate overwrote changed {label}")
            assert not list(backups.iterdir()), f"stale {label} candidate created a promotion backup"
            assert auto.ZONE.read_bytes() == b"old-ipv4-zone"
            assert auto.IPV6_ZONE.read_bytes() == b"old-ipv6-zone"
            assert auto.GENERATED.read_bytes() == b"old-artifact"
            changed_path.write_bytes(
                original_provider if changed_path == auto.DEFAULT_PROVIDER_FILE else original_override
            )
        assert auto.DEFAULT_PROVIDER_FILE.read_bytes() == original_provider
        assert auto.DEFAULT_OVERRIDE_FILE.read_bytes() == original_override

        real_atomic = auto.atomic
        failed_once = {"value": False}
        sidecar_target = Path(str(auto.GENERATED) + ".manifest.json")

        def fail_between_artifact_and_sidecar(path, data, mode=0o600):
            if Path(path) == sidecar_target and not failed_once["value"]:
                failed_once["value"] = True
                raise OSError("injected crash between artifact and sidecar publication")
            return real_atomic(path, data, mode)

        with patch.object(auto, "atomic", side_effect=fail_between_artifact_and_sidecar):
            try:
                auto.promote(candidate)
            except auto.UpdateError as exc:
                assert "previous local state was restored" in str(exc)
            else:
                raise AssertionError("fault-injected source promotion unexpectedly succeeded")

    assert auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8") == yaml.safe_dump(old_provider)
    assert auto.ZONE.read_bytes() == b"old-ipv4-zone"
    assert auto.IPV6_ZONE.read_bytes() == b"old-ipv6-zone"
    assert auto.GENERATED.read_bytes() == b"old-artifact"
    assert Path(str(auto.GENERATED) + ".manifest.json").read_bytes() == b"old-sidecar"
    assert old_checkout.is_dir()
    assert new_candidate_checkout.is_dir()
    journals = list(backups.glob("*/backup-index.json"))
    assert len(journals) == 1
    journal = json.loads(journals[0].read_text(encoding="utf-8"))
    assert journal["schema_version"] == 5
    assert journal["phase"] == "ROLLED_BACK"

    # A successful schema-v5 promotion must remain manually rollbackable.
    from routing import client_whitelist_lifecycle as lifecycle_module
    with (
        patch.object(auto, "git", side_effect=fake_auto_git),
        patch.object(auto, "checkout_path", side_effect=fake_checkout_path),
        patch.object(auto, "load_source_manifest", side_effect=fake_manifest),
        patch.object(auto, "load_provider_config", side_effect=fake_load_provider),
        patch.object(auto, "verify_dlc_checkout"),
        patch.object(auto, "load_ru_zone", return_value=object()),
        patch.object(auto, "load_ru_ipv6_zone", return_value=object()),
        patch.object(auto, "load_generated_expansion", return_value=object()),
        patch.object(lifecycle_module, "status", return_value={"status": "OFF"}),
    ):
        committed = auto.promote(candidate)
        committed_index = json.loads(
            (Path(committed["backup"]) / "backup-index.json").read_text(encoding="utf-8")
        )
        committed["panel_binding"] = committed_index["panel_binding"]
        auto._mark_promotion_panel_result(
            committed,
            {"mode": "SKIPPED_INACTIVE", "status": "OFF", "panel_changed": False},
        )
        rolled_back = auto.rollback_backup(Path(committed["backup"]))
        assert rolled_back["mode"] == "ROLLED_BACK", rolled_back
        assert auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8") == yaml.safe_dump(old_provider)
        assert auto.ZONE.read_bytes() == b"old-ipv4-zone"
        assert auto.IPV6_ZONE.read_bytes() == b"old-ipv6-zone"
        assert auto.GENERATED.read_bytes() == b"old-artifact"
        assert Path(str(auto.GENERATED) + ".manifest.json").read_bytes() == b"old-sidecar"

    # T14: real promote() journal, durable manual rollback, SIGKILL at each
    # target boundary, SIGKILL during recovery, then idempotent startup recovery.
    from routing import client_whitelist_lifecycle as lifecycle_module

    with (
        patch.object(auto, "git", side_effect=fake_auto_git),
        patch.object(auto, "checkout_path", side_effect=fake_checkout_path),
        patch.object(auto, "load_source_manifest", side_effect=fake_manifest),
        patch.object(auto, "load_provider_config", side_effect=fake_load_provider),
        patch.object(auto, "verify_dlc_checkout"),
        patch.object(auto, "load_ru_zone", return_value=object()),
        patch.object(auto, "load_ru_ipv6_zone", return_value=object()),
        patch.object(auto, "load_generated_expansion", return_value=object()),
        patch.object(lifecycle_module, "status", return_value={"status": "OFF"}),
    ):
        for crash_at in range(1, 6):
            if not new_candidate_checkout.exists():
                new_candidate_checkout.mkdir()
                (new_candidate_checkout / ".git").mkdir()
            committed = auto.promote(candidate)
            committed_index = auto._read_promotion_index(Path(committed["backup"]))
            committed["panel_binding"] = committed_index.get("panel_binding")
            auto._mark_promotion_panel_result(
                committed,
                {"mode": "SKIPPED_INACTIVE", "status": "OFF", "panel_changed": False},
            )
            backup = Path(committed["backup"])
            committed_index = auto._read_promotion_index(backup)
            rollback_targets = auto._rollback_targets(include_ipv6=True)
            auto._prepare_manual_rollback_journal(backup, committed_index, rollback_targets)

            child = os.fork()
            if child == 0:
                def kill_during_rollback(name, number):
                    if name.startswith("target:") and number == crash_at - 1:
                        os.kill(os.getpid(), 9)
                auto._resume_manual_rollback_under_resource_locks(
                    backup, auto._read_promotion_index(backup), kill_during_rollback
                )
                os._exit(0)
            _, child_status = os.waitpid(child, 0)
            assert os.WIFSIGNALED(child_status) and os.WTERMSIG(child_status) == 9, (
                "manual rollback child did not die at target boundary", crash_at, child_status
            )

            recovery_child = os.fork()
            if recovery_child == 0:
                def kill_during_recovery(name, number):
                    if name.startswith("target:") and number == 1:
                        os.kill(os.getpid(), 9)
                auto.recover_incomplete_promotions(failure_hook=kill_during_recovery)
                os._exit(0)
            _, recovery_status = os.waitpid(recovery_child, 0)
            assert os.WIFSIGNALED(recovery_status) and os.WTERMSIG(recovery_status) == 9, (
                "recovery child did not die at target boundary", crash_at, recovery_status
            )

            recovered = auto.recover_incomplete_promotions()
            assert any(item["backup"] == str(backup) for item in recovered["recovered"]), recovered
            assert auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8") == yaml.safe_dump(old_provider)
            assert auto.ZONE.read_bytes() == b"old-ipv4-zone"
            assert auto.IPV6_ZONE.read_bytes() == b"old-ipv6-zone"
            assert auto.GENERATED.read_bytes() == b"old-artifact"
            assert Path(str(auto.GENERATED) + ".manifest.json").read_bytes() == b"old-sidecar"
            assert old_checkout.is_dir()
            assert not new_checkout.exists()
            rollback_journal = json.loads(
                (backup / "rollback-journal.json").read_text(encoding="utf-8")
            )
            assert rollback_journal["phase"] == "ROLLBACK_COMPLETED"
            repeated = auto.recover_incomplete_promotions()
            assert repeated["recovered"] == [], repeated
            try:
                auto.rollback_backup(backup)
            except auto.UpdateError:
                pass
            else:
                raise AssertionError("second manual rollback was not rejected")
            time.sleep(1.1)

    # N1: the production schema-v5 rollback allowlist must accept the lifecycle
    # baseline field emitted by promote(), then complete and reject a repeat.
    if not new_candidate_checkout.exists():
        new_candidate_checkout.mkdir()
        (new_candidate_checkout / ".git").mkdir()
    with (
        patch.object(auto, "git", side_effect=fake_auto_git),
        patch.object(auto, "checkout_path", side_effect=fake_checkout_path),
        patch.object(auto, "load_source_manifest", side_effect=fake_manifest),
        patch.object(auto, "load_provider_config", side_effect=fake_load_provider),
        patch.object(auto, "verify_dlc_checkout"),
        patch.object(auto, "load_ru_zone", return_value=object()),
        patch.object(auto, "load_ru_ipv6_zone", return_value=object()),
        patch.object(auto, "load_generated_expansion", return_value=object()),
        patch.object(lifecycle_module, "status", return_value={"status": "OFF"}),
    ):
        committed = auto.promote(candidate)
        committed_index = auto._read_promotion_index(Path(committed["backup"]))
        assert "panel_lifecycle_baseline_sha256" in committed_index
        committed["panel_binding"] = committed_index.get("panel_binding")
        auto._mark_promotion_panel_result(
            committed,
            {"mode": "SKIPPED_INACTIVE", "status": "OFF", "panel_changed": False},
        )
        backup = Path(committed["backup"])
        rolled_back = auto.rollback_backup(backup)
        assert rolled_back["mode"] == "ROLLED_BACK", rolled_back
        terminal_index = auto._read_promotion_index(backup)
        assert terminal_index["phase"] == "ROLLED_BACK"
        assert auto.DEFAULT_PROVIDER_FILE.read_text(encoding="utf-8") == yaml.safe_dump(old_provider)
        assert auto.ZONE.read_bytes() == b"old-ipv4-zone"
        assert auto.IPV6_ZONE.read_bytes() == b"old-ipv6-zone"
        assert auto.GENERATED.read_bytes() == b"old-artifact"
        assert Path(str(auto.GENERATED) + ".manifest.json").read_bytes() == b"old-sidecar"
        assert old_checkout.is_dir()
        assert not new_checkout.exists()
        try:
            auto.rollback_backup(backup)
        except auto.UpdateError:
            pass
        else:
            raise AssertionError("schema-v5 manual rollback was not repeat-safe")
    # TR-1: an opened parent inode remains authoritative if its pathname is
    # replaced immediately before the atomic rename.
    with tempfile.TemporaryDirectory() as tr1_temp:
        tr1_root = Path(tr1_temp)
        parent = tr1_root / "state"
        moved_parent = tr1_root / "state-original"
        swapped_parent = tr1_root / "state-swapped"
        parent.mkdir(mode=0o700)
        swapped_parent.mkdir(mode=0o700)
        target = parent / "provider.yaml"
        target.write_bytes(b"before")
        os.chmod(target, 0o600)
        real_replace = auto.os.replace
        swapped = {"done": False}

        def swap_parent_before_replace(source, destination, *args, **kwargs):
            if (
                Path(destination).name == target.name
                and kwargs.get("dst_dir_fd") is not None
                and not swapped["done"]
            ):
                os.rename(parent, moved_parent)
                os.symlink(swapped_parent, parent)
                swapped["done"] = True
            return real_replace(source, destination, *args, **kwargs)

        auto.os.replace = swap_parent_before_replace
        try:
            try:
                auto.atomic(target, b"after", 0o600)
            except auto.UpdateError:
                pass
            else:
                raise AssertionError("source updater followed a substituted parent pathname")
        finally:
            auto.os.replace = real_replace
        assert swapped["done"]
        assert (moved_parent / target.name).read_bytes() == b"after"
        assert not (swapped_parent / target.name).exists()

    # TR-4: deleting a target that existed before promotion is drift, not an
    # implicit request to recreate it during crash recovery.
    if not new_candidate_checkout.exists():
        new_candidate_checkout.mkdir()
        (new_candidate_checkout / ".git").mkdir()
    with (
        patch.object(auto, "git", side_effect=fake_auto_git),
        patch.object(auto, "checkout_path", side_effect=fake_checkout_path),
        patch.object(auto, "load_source_manifest", side_effect=fake_manifest),
        patch.object(auto, "load_provider_config", side_effect=fake_load_provider),
        patch.object(auto, "verify_dlc_checkout"),
        patch.object(auto, "load_ru_zone", return_value=object()),
        patch.object(auto, "load_ru_ipv6_zone", return_value=object()),
        patch.object(auto, "load_generated_expansion", return_value=object()),
        patch.object(lifecycle_module, "status", return_value={"status": "OFF"}),
    ):
        committed = auto.promote(candidate)
        committed_index = auto._read_promotion_index(Path(committed["backup"]))
        committed["panel_binding"] = committed_index.get("panel_binding")
        auto._mark_promotion_panel_result(
            committed,
            {"mode": "SKIPPED_INACTIVE", "status": "OFF", "panel_changed": False},
        )
        backup = Path(committed["backup"])
        interrupted = auto._read_promotion_index(backup)
        interrupted["phase"] = "APPLYING"
        auto.atomic(
            backup / "backup-index.json",
            json.dumps(interrupted, sort_keys=True, indent=2).encode("utf-8") + b"\n",
            0o600,
        )
        auto.ZONE.unlink()
        try:
            auto.recover_incomplete_promotions()
        except auto.UpdateRecoveryRequired:
            pass
        else:
            raise AssertionError("recovery silently recreated an externally deleted promotion target")
        failed_index = auto._read_promotion_index(backup)
        assert failed_index["phase"] == "LOCAL_RECOVERY_REQUIRED"
        assert not auto.ZONE.exists()

    for name, value in old_globals.items():
        setattr(auto, name, value)

# TR-5b: concurrent callers reserve distinct backup directory names even
# when the clock returns the same microsecond timestamp.
with tempfile.TemporaryDirectory() as tr5_temp:
    old_backups = auto.BACKUPS
    auto.BACKUPS = Path(tr5_temp) / "backups"
    timestamp = "20261227T010000.000001Z"
    start_read, start_write = os.pipe()
    result_read, result_write = os.pipe()
    children = []
    try:
        for _ in range(2):
            pid = os.fork()
            if pid == 0:
                os.close(start_write)
                os.close(result_read)
                try:
                    os.read(start_read, 1)
                    reserved = auto._reserve_backup_directory(timestamp)
                    os.write(result_write, (reserved.name + "\n").encode("utf-8"))
                    os._exit(0)
                except BaseException as exc:
                    os.write(result_write, ("ERROR:" + repr(exc) + "\n").encode("utf-8"))
                    os._exit(1)
            children.append(pid)
        os.close(start_read)
        os.close(result_write)
        os.write(start_write, b"xx")
        os.close(start_write)
        output = bytearray()
        while True:
            chunk = os.read(result_read, 4096)
            if not chunk:
                break
            output.extend(chunk)
        os.close(result_read)
        statuses = [os.waitpid(pid, 0)[1] for pid in children]
        names = output.decode("utf-8").splitlines()
        assert all(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0 for status in statuses), statuses
        assert len(names) == 2 and len(set(names)) == 2, names
        assert all(not name.startswith("ERROR:") for name in names), names
        assert all((auto.BACKUPS / name).is_dir() for name in names), names
    finally:
        auto.BACKUPS = old_backups

# A source-update journal is not considered committed until the Panel result
# is durably attached to the same backup/candidate fingerprints.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_backups, old_backup_dir = auto.BACKUPS, root / "backups"
    auto.BACKUPS = old_backup_dir
    backup = old_backup_dir / "20261217T010000.000001Z"
    backup.mkdir(parents=True)
    index = {
        "schema_version": 5,
        "phase": "LOCAL_COMMITTED_PANEL_PENDING",
        "created_at": "2026-12-17T01:00:00+00:00",
        "files_existed": {},
        "previous_sha256": {},
        "previous_modes": {},
        "previous_checkout": "/tmp/previous",
        "new_checkout": "/tmp/new",
        "previous_checkout_existed": False,
        "new_checkout_existed_before": False,
        "previous_checkout_moved": False,
        "new_checkout_installed": True,
        "previous_provider_id": "v2fly",
        "previous_commit": "1" * 40,
        "new_provider_id": "v2fly",
        "new_commit": "2" * 40,
        "promoted_sha256": {},
        "candidate_bundle_sha256": "a" * 64,
        "candidate_artifact_sha256": "b" * 64,
        "candidate_sidecar_sha256": "c" * 64,
        "candidate_directory": "/tmp/candidate",
        "published_targets": [],
    }
    (backup / "backup-index.json").write_text(json.dumps(index), encoding="utf-8")
    promoted = {
        "backup": str(backup),
        "candidate_bundle_sha256": "a" * 64,
        "candidate_artifact_sha256": "b" * 64,
        "candidate_sidecar_sha256": "c" * 64,
    }
    auto._mark_promotion_panel_result(
        promoted,
        {"mode": "SYNCHRONIZED", "status": "ACTIVE", "panel_changed": True},
    )
    saved_index = json.loads((backup / "backup-index.json").read_text(encoding="utf-8"))
    assert saved_index["phase"] == "COMMITTED"
    assert saved_index["panel_result"]["status"] == "ACTIVE"
    auto.BACKUPS = old_backups


print("Source auto-update bundle sealing and Panel binding regressions passed.")

# The updater state lock serializes concurrent scheduled/manual executions.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_lock = auto.LOCK
    auto.LOCK = root / "state" / "routing" / "source-auto-update.lock"
    barrier = threading.Barrier(2)
    guard = threading.Lock()
    active = {"count": 0, "max": 0}

    def locked_update_probe():
        barrier.wait()
        with auto.state_lock():
            with guard:
                active["count"] += 1
                active["max"] = max(active["max"], active["count"])
            time.sleep(0.04)
            with guard:
                active["count"] -= 1

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(locked_update_probe) for _ in range(2)]
        for future in futures:
            future.result()
    assert active["max"] == 1
    auto.LOCK = old_lock


# Restart recovery reconciles durable local/Panel phases against one exact
# candidate bundle. An uncertain Panel response is retained as recovery
# required, and a later retry can commit only that same sealed candidate.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    old_backups = auto.BACKUPS
    auto.BACKUPS = root / "state" / "routing" / "backups" / "source-auto-update"
    auto.BACKUPS.mkdir(parents=True, mode=0o700)
    panel_binding = {
        "schema_version": 1,
        "lifecycle_status": "ACTIVE",
        "lifecycle_state_sha256": "d" * 64,
        "delivery_fingerprint": "e" * 64,
        "plan_sha256": "f" * 64,
        "formats": ["singbox", "xray"],
    }
    candidate_hashes = {
        "candidate_bundle_sha256": "a" * 64,
        "candidate_artifact_sha256": "b" * 64,
        "candidate_sidecar_sha256": "c" * 64,
    }

    def write_panel_pending_journal(name: str, phase: str) -> Path:
        backup = auto.BACKUPS / name
        backup.mkdir(mode=0o700)
        index = {
            "schema_version": 5,
            "phase": phase,
            "created_at": "2026-12-17T03:00:00+00:00",
            "files_existed": {},
            "previous_sha256": {},
            "previous_modes": {},
            "previous_checkout": str(root / "old-checkout"),
            "new_checkout": str(root / "new-checkout"),
            "previous_checkout_existed": False,
            "new_checkout_existed_before": False,
            "previous_checkout_moved": False,
            "new_checkout_installed": True,
            "previous_provider_id": "v2fly",
            "previous_commit": "1" * 40,
            "new_provider_id": "v2fly",
            "new_commit": "2" * 40,
            "promoted_sha256": {},
            **candidate_hashes,
            "panel_binding": panel_binding,
            "panel_lifecycle_baseline_sha256": None,
            "candidate_directory": str(root / "candidate"),
            "published_targets": [],
        }
        (backup / "backup-index.json").write_text(
            json.dumps(index), encoding="utf-8"
        )
        return backup

    from contextlib import ExitStack, nullcontext
    old_promotion_lock_paths = auto._promotion_lock_paths
    old_resource_paths = auto._managed_resource_lock_paths
    old_ordered_lease = auto.ordered_lock_lease
    auto._promotion_lock_paths = lambda _index: (root / "old-lock", root / "new-lock")
    auto._managed_resource_lock_paths = lambda *_paths: ()
    auto.ordered_lock_lease = lambda _paths: nullcontext()

    def legacy_recovery_verifiers():
        """Keep this synthetic journal fixture focused on phase orchestration.

        These hand-built schema-v5 journals intentionally predate the sealed
        candidate-manifest fixture. The dedicated source-update-recovery-lock
        subprocess suite exercises the real bundle, payload, baseline and
        PRE_SYNC/POST_SYNC verifier paths.
        """
        stack = ExitStack()
        stack.enter_context(
            patch.object(auto, "_verify_panel_recovery_bundle", return_value={})
        )
        stack.enter_context(
            patch.object(
                auto,
                "_verify_lifecycle_checkpoint_for_recovery_under_resource_locks",
                return_value={
                    "state_sha256": panel_binding["lifecycle_state_sha256"],
                    "state_record_sha256": panel_binding["lifecycle_state_sha256"],
                    "baseline_sha256": None,
                    "checkpoint": "PRE_SYNC",
                },
            )
        )
        stack.enter_context(
            patch.object(
                auto,
                "_verify_lifecycle_after_panel_sync_under_resource_locks",
                return_value="UPDATED",
            )
        )
        return stack

    try:
        # Process restart while locally committed but Panel sync is pending:
        # a definitive same-candidate Panel result advances to COMMITTED.
        committed_backup = write_panel_pending_journal(
            "20261217T030001Z", "LOCAL_COMMITTED_PANEL_PENDING"
        )
        success_sync = {
            "mode": "SYNCHRONIZED",
            "status": "ACTIVE",
            "panel_changed": True,
            "plan_sha256": panel_binding["plan_sha256"],
            "delivery_fingerprint": panel_binding["delivery_fingerprint"],
            "lifecycle_state_sha256": panel_binding["lifecycle_state_sha256"],
        }
        with legacy_recovery_verifiers(), patch.object(
            auto,
            "synchronize_active_client_templates",
            return_value=success_sync,
        ) as sync:
            recovered = auto.recover_incomplete_promotions()
            sync.assert_called_once_with(
                expected_artifact_sha256=candidate_hashes["candidate_artifact_sha256"],
                expected_sidecar_sha256=candidate_hashes["candidate_sidecar_sha256"],
                panel_binding=panel_binding,
            )
        committed_index = json.loads(
            (committed_backup / "backup-index.json").read_text(encoding="utf-8")
        )
        assert committed_index["phase"] == "COMMITTED"
        assert recovered["recovered"] == [
            {"backup": str(committed_backup), "phase": "COMMITTED"}
        ]

        # A lost/ambiguous remote response survives restart as
        # PANEL_RECOVERY_REQUIRED and is not reported as a successful commit.
        uncertain_backup = write_panel_pending_journal(
            "20261217T030002Z", "LOCAL_COMMITTED_PANEL_PENDING"
        )
        uncertain_sync = {
            "mode": "FAILED",
            "status": "UNKNOWN",
            "panel_changed": None,
            "error": "simulated lost HTTP response after remote commit",
        }
        with legacy_recovery_verifiers(), patch.object(
            auto,
            "synchronize_active_client_templates",
            return_value=uncertain_sync,
        ):
            try:
                auto.recover_incomplete_promotions()
            except auto.UpdateRecoveryRequired as exc:
                assert "Panel outcome is uncertain" in str(exc)
            else:
                raise AssertionError("uncertain remote response was reported as committed")
        uncertain_index = json.loads(
            (uncertain_backup / "backup-index.json").read_text(encoding="utf-8")
        )
        assert uncertain_index["phase"] == "PANEL_RECOVERY_REQUIRED"

        # A subsequent process restart retries only the same sealed artifact,
        # sidecar and Panel binding and can commit when the outcome is verified.
        with legacy_recovery_verifiers(), patch.object(
            auto,
            "synchronize_active_client_templates",
            return_value=success_sync,
        ) as retry_sync:
            retry = auto.recover_incomplete_promotions()
            retry_sync.assert_called_once_with(
                expected_artifact_sha256=candidate_hashes["candidate_artifact_sha256"],
                expected_sidecar_sha256=candidate_hashes["candidate_sidecar_sha256"],
                panel_binding=panel_binding,
            )
        retried_index = json.loads(
            (uncertain_backup / "backup-index.json").read_text(encoding="utf-8")
        )
        assert retried_index["phase"] == "COMMITTED"
        assert {"backup": str(uncertain_backup), "phase": "COMMITTED"} in retry["recovered"]

        # An interrupted local APPLYING journal is handed to local CAS restore
        # before any new source update can proceed.
        local_backup = write_panel_pending_journal(
            "20261217T030003Z", "APPLYING"
        )

        def fake_local_restore(backup: Path, index: dict) -> None:
            auto._write_index_phase(
                backup,
                index,
                "ROLLED_BACK",
                recovered_at="2026-12-17T03:01:00+00:00",
            )

        with patch.object(auto, "_restore_promotion_snapshot_under_locks", side_effect=fake_local_restore) as restore:
            local_result = auto.recover_incomplete_promotions()
            restore.assert_called_once()
        local_index = json.loads(
            (local_backup / "backup-index.json").read_text(encoding="utf-8")
        )
        assert local_index["phase"] == "ROLLED_BACK"
        assert {"backup": str(local_backup), "phase": "ROLLED_BACK"} in local_result["recovered"]
    finally:
        auto._promotion_lock_paths = old_promotion_lock_paths
        auto._managed_resource_lock_paths = old_resource_paths
        auto.ordered_lock_lease = old_ordered_lease
        auto.BACKUPS = old_backups


print("Source auto-update concurrent lock and restart recovery regressions passed.")
