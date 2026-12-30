#!/usr/bin/env python3
"""Offline tests for the first read-only Routing & Protection manager."""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import stat
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
spec = importlib.util.spec_from_file_location(
    "protection_manager", ROOT / "lib" / "routing" / "protection_manager.py"
)
pm = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pm
spec.loader.exec_module(pm)

from routing.whitelist.dlc import ExpandedClientList  # noqa: E402
from routing.whitelist import dlc as dlc_module  # noqa: E402
from routing.whitelist import dlc_cli as dlc_cli_module  # noqa: E402

MANIFEST = {
    "dlc": {
        "repository": pm.ALLOWED_DLC_REPOSITORY,
        "release": "20261205032744",
        "commit": "3b638b55da25c985a89e9e00fe124030dea87eab",
        "tags": ["youtube", "google"],
    },
    "client_whitelist": {
        "extra_domains": ["example.com", "example.net"],
        "extra_cidrs": ["198.18.0.0/24"],
    },
}
EXPANDED = ExpandedClientList(
    suffix_domains=("example.com", "example.net"),
    exact_domains=("login.example.org",),
    networks=("198.18.0.0/24",),
    source_metadata={"ru_zone": {"overlap_check": "passed"}},
)


# Status reports local readiness and redacts both API-token values.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "dlc"
    repo_dir.mkdir()
    whitelist_state = root / "client-whitelist-api.json"
    server_state = root / "server-api.json"
    journal_path = root / "state" / "routing" / "extended-plus-journal.json"
    journal_run = pm.extended_plus_journal.begin(
        journal_path, "StealConfig"
    )
    pm.extended_plus_journal.update(
        journal_path, journal_run, "component-start", "Client Whitelist"
    )

    def fake_read_config(path=pm.remnawave_api.DEFAULT_STATE_FILE):
        if Path(path) == whitelist_state:
            return {
                "tokenSource": "server-deployment",
                "token": "WHITELIST_SECRET_MUST_NOT_LEAK",
                "consumers": ["subscription-templates"],
                "scopes": [
                    "subscription-template:list",
                    "subscription-template:get",
                    "subscription-template:update",
                ],
            }
        return {
            "tokenSource": "server-deployment",
            "token": "SERVER_SECRET_MUST_NOT_LEAK",
            "consumers": ["config-profiles"],
            "scopes": [
                "config-profiles:list",
                "config-profiles:get",
                "config-profiles:update",
            ],
        }

    with patch.object(pm, "DEFAULT_EXTENDED_PLUS_JOURNAL", journal_path), \
         patch.object(pm, "load_ru_zone", return_value=SimpleNamespace(
        sha256="a" * 64, raw_record_count=1200, unique_network_count=1100
    )), \
         patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm, "load_source_override", return_value=(None, None)), \
         patch.object(pm, "verify_dlc_checkout", return_value=repo_dir / "data"), \
         patch.object(pm, "load_generated_expansion", return_value=EXPANDED), \
         patch.object(pm, "load_guard_source"), \
         patch.object(pm, "inspect_nft_state", return_value=SimpleNamespace(
             table_exists=False, table_owned=False,
             rules_file_exists=False, hook_file_exists=False
         )), \
         patch.object(pm.shutil, "which", return_value="/usr/sbin/nft"), \
         patch.object(pm.remnawave_api, "read_config", side_effect=fake_read_config):
        report = pm.status_report(
            repo_dir=repo_dir,
            ru_zone=root / "ru.zone",
            output=root / "client-whitelist.txt",
            whitelist_api_state=whitelist_state,
        )

    assert report["mode"] == "READ_ONLY_STATUS"
    assert report["ru_zone"]["status"] == "PASS"
    assert report["client_whitelist"]["manifest"] == "PASS"
    assert report["client_whitelist"]["domain_sources"]["override_active"] is False
    assert report["client_whitelist"]["domain_sources"]["extra_domains"] == 2
    assert report["client_whitelist"]["domain_sources"]["extra_cidrs"] == 1
    assert report["client_whitelist"]["dlc_checkout"] == "PASS"
    assert report["client_whitelist"]["generated_artifact"]["status"] == "PASS"
    assert report["client_whitelist"]["api_credentials"]["status"] == "PRESENT"
    assert report["server_xray_guard"]["panel_api_token"]["status"] == "PRESENT"
    assert report["nftables_guard"]["status"] == "PASS"
    assert report["extended_plus_journal"]["status"] == "IN_PROGRESS"
    assert len(report["extended_plus_journal"]["unresolved_runs"]) == 1
    assert report["extended_plus_journal"]["latest_run"]["profile"] == "StealConfig"
    assert (
        report["extended_plus_journal"]["latest_run"]["components"]["Client Whitelist"]["status"]
        == "IN_PROGRESS"
    )
    serialized = json.dumps(report)
    assert "WHITELIST_SECRET_MUST_NOT_LEAK" not in serialized
    assert "SERVER_SECRET_MUST_NOT_LEAK" not in serialized


# Status rejects the old Config Profiles token as a Client Whitelist credential.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "dlc"
    repo_dir.mkdir()

    def config_only(path=pm.remnawave_api.DEFAULT_STATE_FILE):
        if Path(path).name == "client-whitelist-api.json":
            return {
                "tokenSource": "server-deployment",
                "token": "DO_NOT_LEAK",
                "consumers": ["config-profiles"],
                "scopes": ["config-profiles:list", "config-profiles:get", "config-profiles:update"],
            }
        return {
            "tokenSource": "server-deployment",
            "token": "SERVER_TOKEN",
            "consumers": ["config-profiles"],
        }

    with patch.object(pm, "load_ru_zone", side_effect=ValueError("ru.zone missing")), \
         patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm, "verify_dlc_checkout", return_value=repo_dir / "data"), \
         patch.object(pm, "load_generated_expansion", side_effect=FileNotFoundError("artifact missing")), \
         patch.object(pm, "load_guard_source"), \
         patch.object(pm, "inspect_nft_state", return_value=SimpleNamespace(
             table_exists=False, table_owned=False,
             rules_file_exists=False, hook_file_exists=False
         )), \
         patch.object(pm.shutil, "which", return_value="/usr/sbin/nft"), \
         patch.object(pm.remnawave_api, "read_config", side_effect=config_only):
        report = pm.status_report(
            repo_dir=repo_dir,
            ru_zone=root / "ru.zone",
            output=root / "client-whitelist.txt",
            whitelist_api_state=root / "client-whitelist-api.json",
        )
    assert report["ru_zone"]["status"] == "BLOCKED"
    assert report["client_whitelist"]["api_credentials"]["status"] == "BLOCKED"
    assert "DO_NOT_LEAK" not in json.dumps(report)


# Source preview validates an existing pinned checkout and performs no Panel/API writes.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "dlc"
    repo_dir.mkdir()
    data_dir = repo_dir / "data"
    with patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm, "verify_dlc_checkout", return_value=data_dir) as verify, \
         patch.object(pm, "expand_client_whitelist", return_value=EXPANDED):
        result = pm.source_preview(repo_dir=repo_dir, ru_zone=root / "ru.zone")
    verify.assert_called_once_with(repo_dir, MANIFEST)
    assert result["mode"] == "READ_ONLY_SOURCE_PREVIEW"
    assert result["total_domains"] == 3
    assert result["ipv4_cidrs"] == 1
    assert result["panel_changed"] is False


# Local build captures all sources under the shared lock lease and publishes
# exact rendered artifact/provenance bytes through the journaled pair publisher.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "dlc"
    repo_dir.mkdir()
    output_path = root / "generated" / "client-whitelist.txt"
    data_dir = repo_dir / "data"
    lifecycle_path = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    manifest_path = root / "repo" / "config" / "routing" / "sources" / "client-whitelist.yaml"
    context = {
        "generation.config_path": "<none>",
        "generation.snapshot_path": "<none>",
        "generation.repository_root": str(root / "repo"),
        "generation.selection_root": str(root / "repo"),
        "source.provider_path": str(root / "state" / "sources" / "provider.yaml"),
        "source.override_path": str(root / "state" / "sources" / "overrides.yaml"),
        "dlc.checkout_path": str(repo_dir),
        "artifact.path": str(output_path),
        "lifecycle.state_path": str(lifecycle_path),
        "ru_zone.path": str(root / "ru.zone"),
        "ru_zone.lock_path": str(root / "state" / "routing" / "locks" / ".ru-zone.lock"),
        "ru_zone.ipv6.path": str(root / "state" / "ru6.zone"),
        "ru_zone.ipv6_lock_path": str(root / "state" / "routing" / "locks" / ".ru6-zone.lock"),
    }
    generation_context = {
        "source": "local",
        "label": "Local",
        "repository_root": str(root / "repo"),
        "manifest_path": str(manifest_path),
        "snapshot_path": None,
        "branch": None,
        "commit": None,
    }
    artifact_bytes = b"domain:example.com\n"
    sidecar_bytes = b'{"kind":"server-deployment-client-whitelist"}\n'
    lock_path = root / "locks" / ".candidate.lock"
    fake_absent = SimpleNamespace(state="absent", sha256=None)

    with patch.object(pm.generation_source_module, "read_source_config", return_value={"schema_version": 1, "source": "local"}), \
         patch.object(pm, "_load_generation_manifest", return_value=(MANIFEST, generation_context)), \
         patch.object(pm, "_client_whitelist_candidate_context", return_value=context), \
         patch.object(pm, "_client_whitelist_lock_paths", return_value=(lock_path,)) as lock_plan, \
         patch.object(pm.whitelist_candidate_module, "ordered_lock_lease", side_effect=lambda _paths: contextlib.nullcontext()) as lease, \
         patch.object(pm.client_whitelist_lifecycle, "status", return_value={"status": "OFF"}), \
         patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm, "_active_dlc_repo_dir", return_value=repo_dir), \
         patch.object(pm, "_client_whitelist_git_context", return_value={
             "origin": "https://github.com/v2fly/domain-list-community.git",
             "head": MANIFEST["dlc"]["commit"],
             "branch": "<detached>",
             "worktree": "clean",
         }), \
         patch.object(pm, "verify_dlc_checkout", return_value=data_dir) as verify, \
         patch.object(pm, "expand_client_whitelist", return_value=EXPANDED) as expand, \
         patch.object(pm.whitelist_dlc_module, "render_expansion_candidate", return_value=(artifact_bytes, sidecar_bytes)) as render, \
         patch.object(pm.whitelist_candidate_module, "observe_file", return_value=(fake_absent, None)), \
         patch.object(pm.whitelist_dlc_module, "publish_expansion_candidate", return_value="b" * 64) as publish:
        result = pm.build_whitelist_artifact(
            repo_dir=repo_dir, ru_zone=root / "ru.zone", output=output_path
        )

    lock_plan.assert_called_once()
    lease.assert_called_once_with((lock_path,))
    verify.assert_called_once_with(repo_dir, MANIFEST)
    expand.assert_called_once_with(
        MANIFEST,
        data_dir,
        ru_zone_path=Path(root / "ru.zone"),
        pinned_checkout_verified=True,
        observed_dlc_files={},
    )
    render.assert_called_once()
    publish.assert_called_once()
    assert publish.call_args.args == (output_path.absolute(), artifact_bytes, sidecar_bytes)
    assert publish.call_args.kwargs["lock_held"] is True
    assert publish.call_args.kwargs["expected_before"] == {
        "artifact": pm.whitelist_dlc_module._TX_ABSENT,
        "sidecar": pm.whitelist_dlc_module._TX_ABSENT,
    }
    assert result["mode"] == "LOCAL_ARTIFACT_BUILT"
    assert result["sha256"] == "b" * 64
    assert result["panel_changed"] is False
    assert result["firewall_changed"] is False


# Build-only publication is refused while the managed Panel lifecycle is ACTIVE.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "dlc"
    repo_dir.mkdir()
    manifest_path = root / "repo" / "config" / "routing" / "sources" / "client-whitelist.yaml"
    lifecycle_path = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    context = {
        "generation.config_path": "<none>",
        "generation.snapshot_path": "<none>",
        "generation.repository_root": str(root / "repo"),
        "generation.selection_root": str(root / "repo"),
        "source.provider_path": str(root / "state" / "sources" / "provider.yaml"),
        "source.override_path": str(root / "state" / "sources" / "overrides.yaml"),
        "dlc.checkout_path": str(repo_dir),
        "artifact.path": str(root / "generated" / "client-whitelist.txt"),
        "lifecycle.state_path": str(lifecycle_path),
        "ru_zone.path": str(root / "ru.zone"),
        "ru_zone.lock_path": str(root / "state" / "routing" / "locks" / ".ru-zone.lock"),
        "ru_zone.ipv6.path": str(root / "state" / "ru6.zone"),
        "ru_zone.ipv6_lock_path": str(root / "state" / "routing" / "locks" / ".ru6-zone.lock"),
    }
    generation_context = {
        "source": "local", "label": "Local",
        "repository_root": str(root / "repo"),
        "manifest_path": str(manifest_path),
        "snapshot_path": None, "branch": None, "commit": None,
    }
    lock_path = root / "locks" / ".candidate.lock"
    with patch.object(pm.generation_source_module, "read_source_config", return_value={"schema_version": 1, "source": "local"}), \
         patch.object(pm, "_load_generation_manifest", return_value=(MANIFEST, generation_context)), \
         patch.object(pm, "_client_whitelist_candidate_context", return_value=context), \
         patch.object(pm, "_client_whitelist_lock_paths", return_value=(lock_path,)), \
         patch.object(pm.whitelist_candidate_module, "ordered_lock_lease", side_effect=lambda _paths: contextlib.nullcontext()), \
         patch.object(pm.client_whitelist_lifecycle, "status", return_value={"status": "ACTIVE"}), \
         patch.object(pm.whitelist_dlc_module, "publish_expansion_candidate") as publish:
        try:
            pm.build_whitelist_artifact(
                repo_dir=repo_dir,
                ru_zone=root / "ru.zone",
                output=root / "generated" / "client-whitelist.txt",
            )
        except pm.ProtectionManagerError as exc:
            assert "use client-update" in str(exc)
        else:
            raise AssertionError("build-only path was allowed while Client Whitelist lifecycle was ACTIVE")
        publish.assert_not_called()


# The standalone --apply entrypoint delegates to the shared lock-aware builder.
with patch.dict(sys.modules, {
    "routing.protection_manager": SimpleNamespace(
        build_whitelist_artifact=lambda **kwargs: {
            "sha256": "a" * 64,
            "sidecar_sha256": "b" * 64,
            "dlc_repository": MANIFEST["dlc"]["repository"],
            "dlc_release": MANIFEST["dlc"]["release"],
            "dlc_commit": MANIFEST["dlc"]["commit"],
            "suffix_domains": 2,
            "exact_domains": 1,
            "ipv4_cidrs": 1,
            "ru_zone": {"overlap_check": "passed"},
            "output": kwargs["output"],
            "panel_changed": False,
            "firewall_changed": False,
        }
    )
}):
    output = io.StringIO()
    with patch.object(sys, "stdout", output):
        exit_code = dlc_cli_module.main([
            "--repo-dir", "/tmp/dlc",
            "--output", "/tmp/generated/client-whitelist.txt",
            "--manifest", "/tmp/client-whitelist.yaml",
            "--ru-zone", "/tmp/ru.zone",
            "--apply",
        ])
    assert exit_code == 0
    applied = json.loads(output.getvalue())
    assert applied["mode"] == "applied"
    assert applied["sha256"] == "a" * 64
    assert applied["sidecar_sha256"] == "b" * 64
    assert applied["panel_changed"] is False


# A prepared GitHub Generation snapshot is revalidated against its exact
# origin, commit and clean worktree after acquiring the snapshot lock.
github_generation_context = {
    "source": "github",
    "repository_root": "/tmp/generation-snapshot",
    "snapshot_path": "/tmp/generation-snapshot",
    "repository": "https://github.com/brusvv/server-deployment.git",
    "commit": "a" * 40,
}
with patch.object(pm, "_client_whitelist_git_context", return_value={
    "origin": "https://github.com/brusvv/server-deployment.git",
    "head": "a" * 40,
    "branch": "<detached>",
    "worktree": "clean",
}):
    pm._verify_generation_snapshot_identity(github_generation_context)
with patch.object(pm, "_client_whitelist_git_context", return_value={
    "origin": "https://github.com/brusvv/server-deployment.git",
    "head": "b" * 40,
    "branch": "<detached>",
    "worktree": "clean",
}):
    try:
        pm._verify_generation_snapshot_identity(github_generation_context)
    except pm.ProtectionManagerError as exc:
        assert "snapshot changed after preparation" in str(exc)
    else:
        raise AssertionError("a newer Generation snapshot was accepted with the old preparation context")


# Candidate state preparation must not chmod a shared sticky/world-writable
# directory (for example /tmp) as a side effect of a custom output path.
with tempfile.TemporaryDirectory() as temp:
    shared_dir = Path(temp) / "shared"
    shared_dir.mkdir()
    shared_dir.chmod(0o1777)
    try:
        pm._ensure_private_candidate_directory(shared_dir)
    except pm.ProtectionManagerError as exc:
        assert "shared or world-writable" in str(exc)
    else:
        raise AssertionError("shared world-writable candidate directory was accepted")
    assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o777 | stat.S_ISVTX


# DLC preparation checks out exactly the pinned commit. It never resets an existing directory.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_dir = root / "source" / "dlc"
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[1] == "clone":
            repo_dir.mkdir(parents=True)
            (repo_dir / ".git").mkdir()
        return subprocess.CompletedProcess(command, 0, "", "")

    with patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm.shutil, "which", return_value="/usr/bin/git"), \
         patch.object(pm.subprocess, "run", side_effect=fake_run), \
         patch.object(pm, "verify_dlc_checkout", return_value=repo_dir / "data"):
        result = pm.ensure_pinned_dlc_checkout(repo_dir)
    assert result == repo_dir / "data"
    assert commands[0][0:3] == ["git", "clone", "--filter=blob:none"]
    fetch_command = ["git", "-C", str(repo_dir), "fetch", "--quiet", "origin", MANIFEST["dlc"]["commit"]]
    checkout_command = ["git", "-C", str(repo_dir), "checkout", "--detach", MANIFEST["dlc"]["commit"]]
    assert fetch_command in commands
    assert checkout_command in commands
    assert commands.index(fetch_command) < commands.index(checkout_command)

with tempfile.TemporaryDirectory() as temp:
    repo_dir = Path(temp) / "pre-existing"
    repo_dir.mkdir()
    with patch.object(pm, "load_source_manifest", return_value=MANIFEST), \
         patch.object(pm, "verify_dlc_checkout", side_effect=pm.DLCExpansionError("dirty checkout")) as verify, \
         patch.object(pm.subprocess, "run") as run:
        try:
            pm.ensure_pinned_dlc_checkout(repo_dir)
        except pm.DLCExpansionError:
            pass
        else:
            raise AssertionError("an invalid existing DLC checkout was silently replaced")
        verify.assert_called_once()
        run.assert_not_called()


# A clean verified DLC checkout advances only to a newer manifest pin.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    upstream = root / "upstream.git"
    seed = root / "seed"
    checkout = root / "checkout"
    subprocess.run(["git", "init", "--bare", str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "DLC test"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "dlc-test@example.invalid"], check=True)
    (seed / "data").mkdir()
    (seed / "data" / "youtube").write_text("domain:old.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "data/youtube"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "old DLC"], check=True, capture_output=True)
    old_commit = subprocess.run(
        ["git", "-C", str(seed), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "branch", "-M", "main"], check=True)
    subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-u", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(upstream), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)

    (seed / "data" / "youtube").write_text(
        "domain:old.example.net\ndomain:new.example.net\n", encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(seed), "add", "data/youtube"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "new DLC"], check=True, capture_output=True)
    new_commit = subprocess.run(
        ["git", "-C", str(seed), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "push", "origin", "main"], check=True, capture_output=True)

    subprocess.run(["git", "clone", "--no-checkout", str(upstream), str(checkout)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(checkout), "checkout", "--detach", old_commit], check=True, capture_output=True)

    newer_manifest = copy.deepcopy(MANIFEST)
    newer_manifest["dlc"]["repository"] = str(upstream)
    newer_manifest["dlc"]["commit"] = new_commit
    with patch.object(pm, "load_source_manifest", return_value=newer_manifest):
        result = pm.ensure_pinned_dlc_checkout(checkout)
    head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert result == checkout / "data"
    assert head == new_commit
    assert "new.example.net" in (checkout / "data" / "youtube").read_text(encoding="utf-8")


# Pinned DLC preparation serializes the checkout lifecycle and fetches the exact object
# before the fast-forward ancestry check.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    upstream = root / "upstream.git"
    seed = root / "seed"
    checkout = root / "checkout"
    commands = []
    subprocess.run(["git", "init", "--bare", str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "DLC lock test"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "dlc-lock@example.invalid"], check=True)
    (seed / "data").mkdir()
    (seed / "data" / "youtube").write_text("domain:old.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "data/youtube"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "old pin"], check=True, capture_output=True)
    old_pin = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "branch", "-M", "main"], check=True)
    subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-u", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(upstream), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)

    (seed / "data" / "youtube").write_text("domain:old.example.net\ndomain:new.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "data/youtube"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "new pin"], check=True, capture_output=True)
    new_pin = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "push", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "clone", "--no-checkout", str(upstream), str(checkout)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(checkout), "checkout", "--detach", old_pin], check=True, capture_output=True)

    newer_manifest = copy.deepcopy(MANIFEST)
    newer_manifest["dlc"]["repository"] = str(upstream)
    newer_manifest["dlc"]["commit"] = new_pin
    real_run = subprocess.run

    def record_git(command, **kwargs):
        if command and command[0] == "git" and "-C" in command:
            commands.append(command[command.index("-C") + 2:])
        return real_run(command, **kwargs)

    with (
        patch.object(pm, "load_source_manifest", return_value=newer_manifest),
        patch.object(pm.subprocess, "run", side_effect=record_git),
    ):
        data = pm.ensure_pinned_dlc_checkout(checkout)

    head = real_run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert data == checkout / "data"
    assert head == new_pin
    assert commands.index(["fetch", "--quiet", "origin", new_pin]) < commands.index(["merge-base", "--is-ancestor", old_pin, new_pin])
    assert ["checkout", "--quiet", "--detach", new_pin] in commands
    lock_path = checkout.parent / ("." + checkout.name + ".lock")
    assert lock_path.is_file()
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

# Dirty pinned DLC checkouts fail before any fetch/checkout and leave their files untouched.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    upstream = root / "upstream.git"
    seed = root / "seed"
    checkout = root / "checkout"
    subprocess.run(["git", "init", "--bare", str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "DLC dirty test"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "dlc-dirty@example.invalid"], check=True)
    (seed / "data").mkdir()
    (seed / "data" / "tag").write_text("domain:one.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "."], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "initial"], check=True, capture_output=True)
    pin = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "branch", "-M", "main"], check=True)
    subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-u", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(upstream), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
    subprocess.run(["git", "clone", str(upstream), str(checkout)], check=True, capture_output=True)
    (checkout / "operator-change.txt").write_text("preserve me", encoding="utf-8")
    dirty_manifest = copy.deepcopy(MANIFEST)
    dirty_manifest["dlc"]["repository"] = str(upstream)
    dirty_manifest["dlc"]["commit"] = "f" * 40
    with patch.object(pm, "load_source_manifest", return_value=dirty_manifest):
        try:
            pm.ensure_pinned_dlc_checkout(checkout)
        except pm.ProtectionManagerError as exc:
            message = str(exc).lower()
            assert "local modifications" in message or "локальн" in message
        else:
            raise AssertionError("dirty DLC checkout unexpectedly accepted")
    assert (checkout / "operator-change.txt").read_text(encoding="utf-8") == "preserve me"

# A failed checkout followed by a failed restore is surfaced as recovery-required.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    upstream = root / "upstream.git"
    seed = root / "seed"
    checkout = root / "checkout"
    subprocess.run(["git", "init", "--bare", str(upstream)], check=True, capture_output=True)
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "DLC recovery test"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "dlc-recovery@example.invalid"], check=True)
    (seed / "data").mkdir()
    (seed / "data" / "tag").write_text("domain:old.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "."], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "old pin"], check=True, capture_output=True)
    old_pin = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "branch", "-M", "main"], check=True)
    subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-u", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "--git-dir", str(upstream), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
    (seed / "data" / "tag").write_text("domain:old.example.net\ndomain:new.example.net\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "."], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "new pin"], check=True, capture_output=True)
    new_pin = subprocess.run(["git", "-C", str(seed), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "push", "origin", "main"], check=True, capture_output=True)
    subprocess.run(["git", "clone", "--no-checkout", str(upstream), str(checkout)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(checkout), "checkout", "--detach", old_pin], check=True, capture_output=True)
    newer_manifest = copy.deepcopy(MANIFEST)
    newer_manifest["dlc"]["repository"] = str(upstream)
    newer_manifest["dlc"]["commit"] = new_pin
    original_run = subprocess.run
    injected_failures = {"new_checkout": 0, "restore": 0}

    def inject_checkout_failure(command, **kwargs):
        # Match the Git invocation structurally instead of relying on the
        # exact spelling of the checkout path passed through the helper.
        if (
            isinstance(command, (list, tuple))
            and len(command) >= 7
            and command[0] == "git"
            and command[1] == "-C"
            and Path(command[2]).resolve() == checkout.resolve()
            and command[3:6] == ["checkout", "--quiet", "--detach"]
        ):
            target_commit = command[6]
            if target_commit == new_pin and injected_failures["new_checkout"] == 0:
                injected_failures["new_checkout"] += 1
                failure = subprocess.CompletedProcess(
                    command, 1, "", "injected checkout failure"
                )
            elif target_commit == old_pin:
                injected_failures["restore"] += 1
                failure = subprocess.CompletedProcess(
                    command, 1, "", "injected restore failure"
                )
            else:
                failure = None
            if failure is not None:
                # subprocess.run(check=True) raises; returning a non-zero
                # CompletedProcess would incorrectly simulate success.
                if kwargs.get("check"):
                    raise subprocess.CalledProcessError(
                        failure.returncode,
                        command,
                        output=failure.stdout,
                        stderr=failure.stderr,
                    )
                return failure
        return original_run(command, **kwargs)

    with (
        patch.object(pm, "load_source_manifest", return_value=newer_manifest),
        patch.object(pm.subprocess, "run", side_effect=inject_checkout_failure),
    ):
        try:
            pm.ensure_pinned_dlc_checkout(checkout)
        except pm.DLCCheckoutRecoveryRequired as exc:
            assert exc.recovery_reference == str(checkout)
            assert str(checkout) in str(exc)
        else:
            raise AssertionError("failed rollback did not require recovery")
    assert injected_failures == {"new_checkout": 1, "restore": 1}, injected_failures

# The manager CLI intentionally has no apply/disable action in this first increment.
with contextlib.redirect_stderr(io.StringIO()):
    try:
        pm.main(["apply"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("Protection manager unexpectedly exposed an apply action")


# The candidate CLI alias resolves to the same registered action. The
# dispatcher validates a typed immutable plan before it accepts confirmation.
from routing import client_whitelist_actions as whitelist_actions  # noqa: E402

def registered_test_plan():
    return pm.ActionPlan.build(
        "routing.clientwhitelist.apply",
        targets=(
            pm.PlanTarget("client_whitelist.artifact_pair", "managed", "c" * 64),
            pm.PlanTarget("remnawave.subscription_templates", "managed", "d" * 64),
        ),
        preconditions=("candidate fingerprint: " + "b" * 64,),
        expected_effects=("publish exact candidate artifact pair", "sync confirmed Panel plan"),
        confirmation_required=True,
        operation_id="a" * 32,
    ).to_dict()

assert whitelist_actions.resolve_action("client-update").action_id == "routing.clientwhitelist.apply"
assert whitelist_actions.resolve_action("routing.client_whitelist.update").action_id == "routing.clientwhitelist.apply"


def typed_test_action_result(status: str) -> dict:
    plan = pm.action_contracts_module.action_plan_from_dict(registered_test_plan())
    enum_status = {
        "verified": pm.ActionStatus.VERIFIED,
        "partial": pm.ActionStatus.PARTIAL,
        "recovery_required": pm.ActionStatus.RECOVERY_REQUIRED,
        "failed": pm.ActionStatus.FAILED,
    }[status]
    kwargs = {
        "message_code": "CLIENT_WHITELIST_TEST_RESULT",
        "message": "Client Whitelist test action result.",
        "changed": False,
    }
    if enum_status == pm.ActionStatus.VERIFIED:
        kwargs["verified_checks"] = ("candidate_pair_verified",)
    elif enum_status == pm.ActionStatus.PARTIAL:
        kwargs["changed"] = True
        kwargs["resource_outcomes"] = (
            pm.ResourceOutcome("client_whitelist.artifact_pair", "succeeded", True, "ARTIFACT_PAIR_VERIFIED"),
            pm.ResourceOutcome("remnawave.subscription_templates", "failed", False, "PANEL_SYNC_NOT_COMPLETED"),
        )
    elif enum_status == pm.ActionStatus.RECOVERY_REQUIRED:
        kwargs["recovery_reference"] = "/tmp/client-whitelist-recovery.json"
    return pm.ActionResult.build(plan, enum_status, **kwargs).to_dict()


try:
    whitelist_actions.resolve_action("routing.client-whitelist.unknown")
except whitelist_actions.ClientWhitelistDispatchError:
    pass
else:
    raise AssertionError("unregistered Client Whitelist action was accepted")

# Explicit-format and active-Response-Rules enables share the action registry.
from routing import client_whitelist_lifecycle as lifecycle_actions  # noqa: E402
from routing import client_protection as client_protection_actions  # noqa: E402
from routing.whitelist import api as whitelist_api_actions  # noqa: E402

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact = root / "client-whitelist.txt"
    provenance = Path(str(artifact) + ".manifest.json")
    sidecar = root / "state" / "routing" / "singbox-sidecar.json"
    lifecycle_state = root / "client-whitelist-lifecycle.json"
    artifact.write_bytes(b"domain:registry-candidate.example\\n")
    provenance.write_bytes(b'{"kind":"registry-test"}\\n')

    explicit_template_plan = {
        "plan_sha256": "a" * 64,
        "total_templates": 1,
        "changed_templates": 1,
        "templates": [{"format": "singbox", "name": "registry-fixture"}],
    }
    lifecycle_report = {"status": "OFF"}
    with (
        patch.object(lifecycle_actions, "status", return_value=lifecycle_report),
        patch.object(
            whitelist_api_actions,
            "preview_client_whitelist",
            return_value=explicit_template_plan,
        ) as explicit_preview,
    ):
        enable_preview = whitelist_actions.dispatch(
            "routing.clientwhitelist.enable",
            "preview",
            expanded_list_path=artifact,
            formats=["singbox"],
            scope_mode="EXPLICIT_API_FORMAT_SCOPE",
            client_whitelist_state_file=root / "client-whitelist-api.json",
            host_inspector_state_file=root / "host-inspector.json",
            selectors_file=root / "selectors.json",
            sidecar_file=sidecar,
            lifecycle_state_file=lifecycle_state,
        )
        assert enable_preview["status"] == "READY"
        assert enable_preview["action_plan"]["action_id"] == "routing.clientwhitelist.enable"
        assert enable_preview["lifecycle_state_absent"] is True
        explicit_preview.assert_called_once()

    with (
        patch.object(lifecycle_actions, "status", return_value=lifecycle_report),
        patch.object(
            whitelist_api_actions,
            "preview_client_whitelist",
            return_value=explicit_template_plan,
        ),
        patch.object(
            lifecycle_actions,
            "enable_or_update",
            return_value={
                "mode": "CLIENT_WHITELIST_ENABLED",
                "status": "ACTIVE",
                "formats": ["singbox"],
                "scope_mode": "EXPLICIT_API_FORMAT_SCOPE",
                "state_file": str(lifecycle_state),
                "template_apply": {"applied": True, "changed_templates": 1},
                "panel_changed": True,
            },
        ) as lifecycle_apply,
    ):
        enable_result = whitelist_actions.dispatch(
            "routing.clientwhitelist.enable",
            "apply",
            confirmed=True,
            action_plan=enable_preview["action_plan"],
            expected_plan_sha256=enable_preview["plan_sha256"],
            expanded_list_path=artifact,
            formats=["singbox"],
            scope_mode="EXPLICIT_API_FORMAT_SCOPE",
            client_whitelist_state_file=root / "client-whitelist-api.json",
            host_inspector_state_file=root / "host-inspector.json",
            selectors_file=root / "selectors.json",
            sidecar_file=sidecar,
            lifecycle_state_file=lifecycle_state,
            backup_dir=root / "backups",
        )
        lifecycle_apply.assert_called_once()
        assert lifecycle_apply.call_args.kwargs["expected_lifecycle_state_absent"] is True
        assert lifecycle_apply.call_args.kwargs["expected_managed_sidecar_absent"] is True
        assert lifecycle_apply.call_args.kwargs["expected_plan_fingerprint"] == "a" * 64
        assert enable_result["action_result"]["status"] == "verified"
        assert enable_result["action_result"]["action_id"] == "routing.clientwhitelist.enable"

    # A changed artifact after preview is rejected before the Lifecycle writer.
    artifact.write_bytes(b"domain:external-mutation.example\\n")
    with (
        patch.object(lifecycle_actions, "status", return_value=lifecycle_report),
        patch.object(
            whitelist_api_actions,
            "preview_client_whitelist",
            return_value=explicit_template_plan,
        ),
        patch.object(
            lifecycle_actions,
            "enable_or_update",
            side_effect=AssertionError("stale candidate must not reach Lifecycle"),
        ),
    ):
        try:
            whitelist_actions.dispatch(
                "routing.clientwhitelist.enable",
                "apply",
                confirmed=True,
                action_plan=enable_preview["action_plan"],
                expected_plan_sha256=enable_preview["plan_sha256"],
                expanded_list_path=artifact,
                formats=["singbox"],
                scope_mode="EXPLICIT_API_FORMAT_SCOPE",
                client_whitelist_state_file=root / "client-whitelist-api.json",
                host_inspector_state_file=root / "host-inspector.json",
                selectors_file=root / "selectors.json",
                sidecar_file=sidecar,
                lifecycle_state_file=lifecycle_state,
            )
        except whitelist_actions.ClientWhitelistDispatchError as exc:
            assert "changed after preview" in str(exc)
        else:
            raise AssertionError("artifact changed after preview was accepted")

# Active Response Rules preview is also represented by the same typed enable action.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    artifact = root / "client-whitelist.txt"
    sidecar = root / "sidecar.json"
    artifact.write_bytes(b"domain:active-scope.example\\n")
    Path(str(artifact) + ".manifest.json").write_bytes(b'{"kind":"active-scope-provenance"}\\n')
    sidecar.write_bytes(b'{"kind":"active-scope-managed"}\\n')
    active_preview = {
        "status": "READY",
        "delivery_fingerprint": "b" * 64,
        "protection_scope": {
            "mode": "RESPONSE_RULES",
            "formats_to_protect": ["singbox"],
            "apply_allowed": True,
            "manual_review_reasons": [],
        },
        "client_whitelist_preview": {
            "plan_sha256": "c" * 64,
            "total_templates": 1,
            "changed_templates": 1,
        },
    }
    with (
        patch.object(lifecycle_actions, "status", return_value={"status": "ACTIVE"}),
        patch.object(
            client_protection_actions,
            "preview_active_client_protection",
            return_value=active_preview,
        ),
    ):
        active_action_preview = whitelist_actions.dispatch(
            "routing.clientwhitelist.enable",
            "preview",
            expanded_list_path=artifact,
            formats=None,
            client_whitelist_state_file=root / "client-whitelist-api.json",
            host_inspector_state_file=root / "host-inspector.json",
            selectors_file=root / "selectors.json",
            sidecar_file=sidecar,
            lifecycle_state_file=root / "lifecycle.json",
        )
    assert active_action_preview["status"] == "READY"
    assert active_action_preview["scope_mode"] == "RESPONSE_RULES"
    assert active_action_preview["template_plan_sha256"] == "c" * 64


# Disable and reconcile are registered lifecycle actions, not separate CLI writers.
with patch.object(
    lifecycle_actions,
    "preview_disable",
    return_value={
        "status": "READY",
        "can_disable": True,
        "state_sha256": "e" * 64,
        "templates": [{"format": "singbox", "name": "fixture"}],
        "conflicts": [],
    },
):
    disable_preview = whitelist_actions.dispatch(
        "client-disable",
        "preview",
        state_file="/tmp/lifecycle-disable.json",
    )
assert disable_preview["action_plan"]["action_id"] == "routing.clientwhitelist.disable"
with patch.object(
    lifecycle_actions,
    "disable",
    return_value={
        "mode": "CLIENT_WHITELIST_DISABLED",
        "status": "OFF",
        "panel_changed": True,
    },
) as disable_apply:
    disable_result = whitelist_actions.dispatch(
        "routing.clientwhitelist.disable",
        "apply",
        confirmed=True,
        action_plan=disable_preview["action_plan"],
        expected_plan_sha256=disable_preview["plan_sha256"],
        state_file="/tmp/lifecycle-disable.json",
    )
    disable_apply.assert_called_once_with(
        confirmed=True,
        expected_state_sha256="e" * 64,
        state_file="/tmp/lifecycle-disable.json",
    )
assert disable_result["action_result"]["status"] == "verified"
assert disable_result["action_result"]["action_id"] == "routing.clientwhitelist.disable"

with patch.object(
    lifecycle_actions,
    "preview_managed_state_reconcile",
    return_value={
        "status": "READY",
        "state_sha256": "f" * 64,
        "reconcile_sha256": "1" * 64,
        "conflicts": [],
    },
):
    reconcile_preview = whitelist_actions.dispatch(
        "client-reconcile-state",
        "preview",
        state_file="/tmp/lifecycle-reconcile.json",
    )
assert reconcile_preview["action_plan"]["action_id"] == "routing.clientwhitelist.reconcile"
with patch.object(
    lifecycle_actions,
    "reconcile_managed_state",
    return_value={
        "mode": "CLIENT_WHITELIST_LIFECYCLE_RECONCILED",
        "status": "ACTIVE",
        "panel_changed": False,
    },
) as reconcile_apply:
    reconcile_result = whitelist_actions.dispatch(
        "routing.clientwhitelist.reconcile",
        "apply",
        confirmed=True,
        action_plan=reconcile_preview["action_plan"],
        expected_plan_sha256=reconcile_preview["plan_sha256"],
        state_file="/tmp/lifecycle-reconcile.json",
    )
    reconcile_apply.assert_called_once_with(
        confirmed=True,
        expected_state_sha256="f" * 64,
        expected_reconcile_sha256="1" * 64,
        state_file="/tmp/lifecycle-reconcile.json",
    )
assert reconcile_result["action_result"]["status"] == "verified"
assert reconcile_result["action_result"]["action_id"] == "routing.clientwhitelist.reconcile"


# The legacy client-update backend entrypoint is now preview-first and fail-closed.
candidate_preview = {
    "mode": "READ_ONLY_CLIENT_WHITELIST_CANDIDATE",
    "status": "READY",
    "operation_id": "a" * 32,
    "plan_sha256": "b" * 64,
    "action_plan": registered_test_plan(),
    "artifact_sha256": "c" * 64,
    "sidecar_sha256": "d" * 64,
    "candidate_file": "/tmp/candidates/" + "a" * 32 + ".json",
    "input_count": 12,
    "panel_preview": {"active": False, "lifecycle_status": "OFF"},
}
with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview) as preview, \
     patch.object(pm, "_apply_whitelist_candidate", side_effect=AssertionError("must not mutate before confirmation")):
    result = pm.update_whitelist_and_templates(
        ru_zone="/tmp/ru.zone",
        output="/tmp/generated/client-whitelist.txt",
        whitelist_api_state="/tmp/whitelist-api.json",
    )
    preview.assert_called_once_with(
        repo_dir=None,
        ru_zone="/tmp/ru.zone",
        output="/tmp/generated/client-whitelist.txt",
        whitelist_api_state="/tmp/whitelist-api.json",
        lifecycle_state_file=pm.client_whitelist_lifecycle.DEFAULT_STATE_FILE,
        subscription_api_call_fn=None,
        template_api_call_fn=None,
    )
    assert result["mode"] == "CONFIRMATION_REQUIRED"
    assert result["plan_sha256"] == candidate_preview["plan_sha256"]
    assert result["candidate_file"] == candidate_preview["candidate_file"]
    assert result["panel_changed"] is False
    assert result["firewall_changed"] is False

# Explicit rejection does not publish the artifact or synchronize Panel.
with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview), \
     patch.object(pm, "_apply_whitelist_candidate", side_effect=AssertionError("cancelled candidate was applied")):
    result = pm.update_whitelist_and_templates(confirm_fn=lambda _preview: False)
    assert result["mode"] == "CANCELLED"
    assert result["plan_sha256"] == candidate_preview["plan_sha256"]
    assert result["panel_changed"] is False

# Only a positive callback tied to the displayed preview digest reaches apply.
with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview), \
     patch.object(pm, "_apply_whitelist_candidate", return_value={
         "mode": "CLIENT_WHITELIST_ARTIFACT_PUBLISHED",
         "status": "VERIFIED",
         "operation_id": "a" * 32,
         "plan_sha256": "b" * 64,
         "action_result": typed_test_action_result("verified"),
         "panel_changed": False,
         "firewall_changed": False,
     }) as apply:
    seen = []
    result = pm.update_whitelist_and_templates(
        whitelist_api_state="/tmp/whitelist-api.json",
        lifecycle_state_file="/tmp/lifecycle.json",
        confirm_fn=lambda preview: seen.append(preview["plan_sha256"]) or True,
    )
    apply.assert_called_once_with(
        candidate_file=candidate_preview["candidate_file"],
        confirmed=True,
        expected_plan_sha256=candidate_preview["plan_sha256"],
        whitelist_api_state="/tmp/whitelist-api.json",
        lifecycle_state_file="/tmp/lifecycle.json",
        subscription_api_call_fn=None,
        template_api_call_fn=None,
    )
    assert seen == [candidate_preview["plan_sha256"]]
    assert result["status"] == "VERIFIED"
    assert result["preview"]["plan_sha256"] == candidate_preview["plan_sha256"]

# Source auto-update promotion records the result of active template synchronization.
source_spec = importlib.util.spec_from_file_location(
    "routing_source_auto_update", ROOT / "lib" / "routing" / "source_auto_update.py"
)
source_auto_update = importlib.util.module_from_spec(source_spec)
sys.modules[source_spec.name] = source_auto_update
source_spec.loader.exec_module(source_auto_update)
# The scheduled source updater verifies the exact provider origin, pinned SHA
# and clean working tree before producing trusted provenance metadata.
verified_data = Path("/tmp/dlc-checkout/data")
expanded_fixture = object()
with patch.object(source_auto_update, "verify_dlc_checkout", return_value=verified_data) as verify, \
     patch.object(source_auto_update, "expand_client_whitelist", return_value=expanded_fixture) as expand:
    result = source_auto_update.expand_verified_source(
        {"dlc": {"commit": "a" * 40}},
        Path("/tmp/dlc-checkout"),
        Path("/tmp/ru.zone"),
    )
    verify.assert_called_once_with(
        Path("/tmp/dlc-checkout"),
        {"dlc": {"commit": "a" * 40}},
    )
    expand.assert_called_once_with(
        {"dlc": {"commit": "a" * 40}},
        verified_data,
        ru_zone_path=Path("/tmp/ru.zone"),
        pinned_checkout_verified=True,
    )
    assert result is expanded_fixture



with patch.object(source_auto_update, "synchronize_active_client_templates", return_value={
    "mode": "SYNCHRONIZED",
    "status": "ACTIVE",
    "changed_templates": 3,
    "panel_changed": True,
}):
    result = source_auto_update.attach_template_sync({"mode": "PREPARED"})
    assert result["mode"] == "PREPARED"
    assert result["panel_changed"] is True
    assert result["template_sync"]["changed_templates"] == 3

with patch.object(source_auto_update, "synchronize_active_client_templates", return_value={
    "mode": "SKIPPED_INACTIVE",
    "status": "OFF",
    "changed_templates": 0,
    "panel_changed": False,
}):
    result = source_auto_update.attach_template_sync({"mode": "NO_CHANGE"})
    assert result["mode"] == "NO_CHANGE"
    assert result["panel_changed"] is False
    assert result["template_sync"]["status"] == "OFF"

with patch.object(source_auto_update, "synchronize_active_client_templates", return_value={
    "mode": "FAILED",
    "status": "RECOVERY_REQUIRED",
    "error": "template read-back mismatch",
    "panel_changed": None,
}):
    result = source_auto_update.attach_template_sync({"mode": "PREPARED"})
    assert result["mode"] == "RECOVERY_REQUIRED"
    assert result["source_update_mode"] == "PREPARED"
    assert result["panel_changed"] is None
    assert result["template_sync_required"] is True
    assert "client-update" in result["follow_up"]
    with patch.dict(source_auto_update.os.environ, {"SD_LANGUAGE": "en"}):
        report = source_auto_update.make_report(result)
    assert "Template synchronization failed" in report
    assert "Panel changed: None" in report


# The legacy direct menu action now orchestrates an exact candidate preview,
# typed confirmation and one candidate apply; it must not rebuild on a second read.
candidate_preview = {
    "mode": "READ_ONLY_CLIENT_WHITELIST_CANDIDATE",
    "status": "READY",
    "operation_id": "a" * 32,
    "plan_sha256": "b" * 64,
    "action_plan": registered_test_plan(),
    "artifact_sha256": "c" * 64,
    "sidecar_sha256": "d" * 64,
    "candidate_file": "/tmp/candidate.json",
    "input_count": 17,
    "panel_preview": {"active": False, "lifecycle_status": "OFF"},
}
with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview) as preview, \
     patch.object(pm, "_apply_whitelist_candidate") as apply:
    result = pm.update_whitelist_and_templates(
        output="/tmp/generated/client-whitelist.txt",
    )
    assert result["mode"] == "CONFIRMATION_REQUIRED"
    assert result["candidate_file"] == candidate_preview["candidate_file"]
    assert result["plan_sha256"] == candidate_preview["plan_sha256"]
    apply.assert_not_called()
    preview.assert_called_once()

with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview), \
     patch.object(pm, "_apply_whitelist_candidate") as apply:
    result = pm.update_whitelist_and_templates(
        output="/tmp/generated/client-whitelist.txt",
        confirm_fn=lambda _preview: False,
    )
    assert result["mode"] == "CANCELLED"
    apply.assert_not_called()

for candidate_result in (
    {
        "mode": "CLIENT_WHITELIST_UPDATED_AND_TEMPLATES_SYNCED",
        "status": "VERIFIED",
        "operation_id": "a" * 32,
        "action_result": typed_test_action_result("verified"),
    },
    {
        "mode": "PARTIAL",
        "status": "PARTIAL",
        "operation_id": "a" * 32,
        "action_result": typed_test_action_result("partial"),
    },
    {
        "mode": "RECOVERY_REQUIRED",
        "status": "RECOVERY_REQUIRED",
        "operation_id": "a" * 32,
        "action_result": typed_test_action_result("recovery_required"),
    },
    {
        "mode": "FAILED",
        "status": "FAILED",
        "operation_id": "a" * 32,
        "action_result": typed_test_action_result("failed"),
    },
):
    with patch.object(pm, "preview_whitelist_candidate", return_value=candidate_preview), \
         patch.object(pm, "_apply_whitelist_candidate", return_value=candidate_result) as apply:
        result = pm.update_whitelist_and_templates(
            output="/tmp/generated/client-whitelist.txt",
            whitelist_api_state="/tmp/whitelist-api.json",
            lifecycle_state_file="/tmp/lifecycle.json",
            confirm_fn=lambda value: value["plan_sha256"] == candidate_preview["plan_sha256"],
        )
        assert result["mode"] == candidate_result["mode"]
        assert result["status"] == candidate_result["status"]
        assert result["preview"]["operation_id"] == candidate_preview["operation_id"]
        apply.assert_called_once_with(
            candidate_file=candidate_preview["candidate_file"],
            confirmed=True,
            expected_plan_sha256=candidate_preview["plan_sha256"],
            whitelist_api_state="/tmp/whitelist-api.json",
            lifecycle_state_file="/tmp/lifecycle.json",
            subscription_api_call_fn=None,
            template_api_call_fn=None,
        )

# Interactive provider prompts share the same RU/EN language contract.
_original_language = pm.os.environ.get("SD_LANGUAGE")
try:
    pm.os.environ["SD_LANGUAGE"] = "ru"
    assert pm._operator_text("Provider", "Источник") == "Источник"
    assert pm._operator_text("Custom GitHub repository", "Собственный репозиторий GitHub") == "Собственный репозиторий GitHub"
    pm.os.environ["SD_LANGUAGE"] = "ru_RU"
    assert pm._operator_text("Provider", "Источник") == "Источник"
    pm.os.environ["SD_LANGUAGE"] = "en"
    assert pm._operator_text("Provider", "Источник") == "Provider"

    class TtyIO(io.StringIO):
        def isatty(self):
            return True

    # client-update is a legacy direct menu route: keep its backend root/TTY gate
    # until the action is moved behind the shared dispatcher.
    with patch.object(pm.os, "geteuid", return_value=1000), \
         patch.object(pm.sys, "stdin", TtyIO()), \
         patch.object(pm.sys, "stdout", TtyIO()), \
         patch.object(pm, "update_whitelist_and_templates", side_effect=AssertionError("must not run")):
        assert pm.main(["client-update"]) == 1
    with patch.object(pm.os, "geteuid", return_value=0), \
         patch.object(pm.sys, "stdin", io.StringIO()), \
         patch.object(pm.sys, "stdout", TtyIO()), \
         patch.object(pm, "update_whitelist_and_templates", side_effect=AssertionError("must not run")):
        assert pm.main(["client-update"]) == 1
    with patch.object(pm.os, "geteuid", return_value=0), \
         patch.object(pm.sys, "stdin", TtyIO()), \
         patch.object(pm.sys, "stdout", TtyIO()), \
         patch.object(pm, "update_whitelist_and_templates", return_value={
             "mode": "RECOVERY_REQUIRED",
             "template_sync": {"mode": "FAILED", "status": "RECOVERY_REQUIRED"},
         }):
        assert pm.main(["client-update"]) == 2
    with patch.object(pm.os, "geteuid", return_value=0), \
         patch.object(pm.sys, "stdin", TtyIO()), \
         patch.object(pm.sys, "stdout", TtyIO()), \
         patch.object(pm, "update_whitelist_and_templates", return_value={
             "mode": "PARTIAL",
             "template_sync": {"mode": "FAILED", "status": "ACTIVE"},
         }):
        assert pm.main(["client-update"]) == 3

    for language, expected_heading in (("en", "Client Whitelist domain source provider:"), ("ru", "Источник доменов Client Whitelist:")):
        pm.os.environ["SD_LANGUAGE"] = language
        menu_output = TtyIO()
        with patch.object(pm.sys, "stdin", TtyIO("")), patch.object(pm.sys, "stdout", menu_output), patch.object(pm.os, "geteuid", return_value=0):
            result = pm.select_domain_source_provider(input_fn=lambda prompt: "0")
        assert result.status.value == "cancelled"
        assert result.exit_code == 130
        output_text = menu_output.getvalue()
        assert expected_heading in output_text
        if language == "en":
            assert "Источник доменов Client Whitelist:" not in output_text
        else:
            assert "Client Whitelist domain source provider:" not in output_text
finally:
    if _original_language is None:
        pm.os.environ.pop("SD_LANGUAGE", None)
    else:
        pm.os.environ["SD_LANGUAGE"] = _original_language

print("Routing Protection manager read-only and local preparation tests passed.")
