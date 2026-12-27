#!/usr/bin/env python3
"""Offline end-to-end regressions for Client Whitelist candidate preview/apply."""
from __future__ import annotations

import datetime as datetime_module
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing import client_whitelist_candidate  # noqa: E402
from routing import client_whitelist_lifecycle  # noqa: E402
from routing.whitelist import api as whitelist_api  # noqa: E402
from routing.whitelist import dlc as whitelist_dlc_module  # noqa: E402
from routing.whitelist.dlc import ExpandedClientList  # noqa: E402
from routing import protection_manager as pm  # noqa: E402


def write_private(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    path.write_bytes(raw)
    os.chmod(path, 0o600)


def setup_fixture(root: Path, *, panel_active: bool = False):
    os.chmod(root, 0o700)
    repo_root = root / "repo"
    manifest_path = repo_root / "config" / "routing" / "sources" / "client-whitelist.yaml"
    provider_path = root / "state" / "sources" / "provider.yaml"
    override_path = root / "state" / "sources" / "overrides.yaml"
    output = root / "generated" / "client-whitelist.txt"
    lifecycle_state = root / "state" / "routing" / "client-whitelist-lifecycle.json"
    whitelist_api_state = root / "state" / "routing" / "client-whitelist-api.json"
    settings_state = root / "state" / "routing" / "subscription-settings.json"
    host_state = root / "state" / "routing" / "host-inspector.json"
    selectors = root / "state" / "routing" / "selectors.json"
    sidecar = root / "state" / "routing" / "singbox-sidecar.json"
    dlc_repo = root / "state" / "sources" / "dlc"
    data_dir = dlc_repo / "data"
    ru_zone = root / "state" / "ru.zone"

    manifest_bytes = b"schema_version: 1\n# fixture manifest\n"
    provider_bytes = b"provider: fixture\n"
    override_bytes = b"schema_version: 1\n"
    manual_suffix = b"domain:manual.example\n"
    manual_exact = b"full:login.manual.example\n"
    manual_cidr = b"198.18.0.0/24\n"
    guide_bytes = b"historical guide identity\n"
    archive_bytes = b"historical archive identity\n"
    dlc_tag_bytes = b"domain:video.example\n"
    ru_bytes = b"validated IPv4 ru zone fixture\n"

    write_private(manifest_path, manifest_bytes)
    write_private(provider_path, provider_bytes)
    write_private(override_path, override_bytes)
    write_private(repo_root / "config/routing/lists/custom/suffix.txt", manual_suffix)
    write_private(repo_root / "config/routing/lists/custom/exact.txt", manual_exact)
    write_private(repo_root / "config/routing/lists/custom/cidr.txt", manual_cidr)
    write_private(repo_root / "guide-fixture.md", guide_bytes)
    write_private(repo_root / "archive-fixture.bin", archive_bytes)
    write_private(data_dir / "youtube", dlc_tag_bytes)
    write_private(ru_zone, ru_bytes)
    for path in (dlc_repo, data_dir, root / "state", output.parent):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path, 0o700)
    if panel_active:
        write_private(lifecycle_state, b"fixture ACTIVE state\n")

    manifest = {
        "dlc": {
            "repository": "https://github.com/v2fly/domain-list-community.git",
            "release": "20261205032744",
            "commit": "3b638b55da25c985a89e9e00fe124030dea87eab",
            "tags": ["youtube"],
        },
        "client_whitelist": {
            "_manual_sources": {
                "suffix_domains": {
                    "path": "config/routing/lists/custom/suffix.txt",
                    "sha256": hashlib.sha256(manual_suffix).hexdigest(),
                    "count": 1,
                },
                "exact_domains": {
                    "path": "config/routing/lists/custom/exact.txt",
                    "sha256": hashlib.sha256(manual_exact).hexdigest(),
                    "count": 1,
                },
                "ipv4_cidrs": {
                    "path": "config/routing/lists/custom/cidr.txt",
                    "sha256": hashlib.sha256(manual_cidr).hexdigest(),
                    "count": 1,
                },
            }
        },
        "guide": {"file": "guide-fixture.md", "sha256": hashlib.sha256(guide_bytes).hexdigest()},
        "source": {"archive": "archive-fixture.bin", "archive_sha256": hashlib.sha256(archive_bytes).hexdigest()},
        "_source_manifest_path": str(manifest_path),
        "_source_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "_source_repository_root": str(repo_root),
        "_source_provider_config_path": str(provider_path),
        "_source_provider_raw_sha256": hashlib.sha256(provider_bytes).hexdigest(),
        "_source_override_path": str(override_path),
        "_source_override_raw_sha256": hashlib.sha256(override_bytes).hexdigest(),
    }

    context = {
        "generation.source_kind": "local",
        "generation.config_path": "<none>",
        "generation.snapshot_path": "<none>",
        "generation.repository_root": str(repo_root),
        "generation.selection_root": str(repo_root),
        "source.provider_path": str(provider_path),
        "source.override_path": str(override_path),
        "source.archive_name": manifest["source"]["archive"],
        "source.archive_sha256": manifest["source"]["archive_sha256"],
        "source.guide_name": manifest["guide"]["file"],
        "source.guide_sha256": manifest["guide"]["sha256"],
        "dlc.checkout_path": str(dlc_repo),
        "artifact.path": str(output),
        "lifecycle.state_path": str(lifecycle_state),
        "ru_zone.lock_path": str(root / "state" / "routing" / "locks" / ".ru-zone.lock"),
        "ru_zone.ipv6.path": str(root / "state" / "ru6.zone"),
        "ru_zone.ipv6_lock_path": str(root / "state" / "routing" / "locks" / ".ru6-zone.lock"),
        "panel.active": "true" if panel_active else "false",
        "panel.lifecycle_status": "ACTIVE" if panel_active else "OFF",
        "panel.delivery_fingerprint": "EXPLICIT_ALL_FIVE_FORMATS" if panel_active else "<none>",
        "panel.plan_sha256": "a" * 64 if panel_active else "<none>",
        "panel.formats": "[]",
        "panel.changed_templates": "1" if panel_active else "0",
        "panel.targets": "[]",
    }

    expanded = ExpandedClientList(
        suffix_domains=("manual.example", "video.example"),
        exact_domains=("login.manual.example",),
        networks=("198.18.0.0/24",),
        source_metadata={
            "ru_zone": {
                "path": str(ru_zone),
                "sha256": hashlib.sha256(ru_bytes).hexdigest(),
                "raw_record_count": 1100,
                "unique_network_count": 1100,
                "collapsed_network_count": 1100,
                "checked_proxy_cidr_count": 1,
                "overlap_check": "passed",
            },
            "dlc_tag_files": {
                "youtube": {
                    "path": str(data_dir / "youtube"),
                    "sha256": hashlib.sha256(dlc_tag_bytes).hexdigest(),
                    "size_bytes": len(dlc_tag_bytes),
                }
            },
        },
    )
    artifact_bytes = b"domain:manual.example\ndomain:video.example\nfull:login.manual.example\n198.18.0.0/24\n"
    sidecar_bytes = (
        json.dumps(
            {
                "schema_version": 1,
                "kind": "server-deployment-client-whitelist",
                "generated_at": "2026-12-17T00:00:00+00:00",
                "output_sha256": hashlib.sha256(artifact_bytes).hexdigest(),
                "counts": {"suffix_domains": 2, "exact_domains": 1, "cidrs": 1},
                "source": expanded.source_metadata,
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")

    return {
        "repo_root": repo_root,
        "manifest_path": manifest_path,
        "manifest": manifest,
        "provider_path": provider_path,
        "override_path": override_path,
        "output": output,
        "lifecycle_state": lifecycle_state,
        "whitelist_api_state": whitelist_api_state,
        "settings_state": settings_state,
        "host_state": host_state,
        "selectors": selectors,
        "sidecar": sidecar,
        "dlc_repo": dlc_repo,
        "data_dir": data_dir,
        "ru_zone": ru_zone,
        "context": context,
        "expanded": expanded,
        "artifact_bytes": artifact_bytes,
        "sidecar_bytes": sidecar_bytes,
    }


def preview_candidate(fixture):
    ctx = fixture["context"]
    root = fixture["repo_root"]
    data_dir = fixture["data_dir"]

    def fake_expand(_manifest, _data_dir, *, observed_dlc_files=None, **_kwargs):
        observed_dlc_files["youtube"] = {
            "path": str(data_dir / "youtube"),
            "sha256": hashlib.sha256((data_dir / "youtube").read_bytes()).hexdigest(),
            "size_bytes": (data_dir / "youtube").stat().st_size,
        }
        return fixture["expanded"]

    with (
        patch.object(pm.generation_source_module, "read_source_config", return_value={"schema_version": 1, "source": "local"}),
        patch.object(pm, "load_source_manifest", return_value=fixture["manifest"]),
        patch.object(pm, "_active_dlc_repo_dir", return_value=fixture["dlc_repo"]),
        patch.object(pm, "_client_whitelist_candidate_context", return_value=ctx),
        patch.object(pm, "_current_client_whitelist_candidate_context", side_effect=lambda expected: expected),
        patch.object(pm, "verify_dlc_checkout", return_value=fixture["data_dir"]),
        patch.object(pm, "_client_whitelist_git_context", return_value={
            "origin": "https://github.com/v2fly/domain-list-community.git",
            "head": fixture["manifest"]["dlc"]["commit"],
            "branch": "<detached>",
            "worktree": "clean",
        }),
        patch.object(pm, "expand_client_whitelist", side_effect=fake_expand),
        patch.object(pm.whitelist_dlc_module, "render_expansion_candidate", return_value=(fixture["artifact_bytes"], fixture["sidecar_bytes"])),
        patch.object(pm, "_preview_candidate_panel", return_value={
            "active": ctx["panel.active"] == "true",
            "lifecycle_status": ctx["panel.lifecycle_status"],
            "delivery_fingerprint": ctx["panel.delivery_fingerprint"],
            "plan_sha256": ctx["panel.plan_sha256"],
            "formats": [],
            "changed_templates": 0,
            "targets": [],
        }),
        patch.object(pm.client_protection, "DEFAULT_SUBSCRIPTION_SETTINGS_STATE", fixture["settings_state"]),
        patch.object(pm.client_protection, "DEFAULT_HOST_INSPECTOR_STATE", fixture["host_state"]),
        patch.object(pm.client_protection, "DEFAULT_SELECTORS_FILE", fixture["selectors"]),
        patch.object(pm.client_protection, "DEFAULT_SIDECAR_FILE", fixture["sidecar"]),
    ):
        return pm.preview_whitelist_candidate(
            manifest_path=fixture["manifest_path"],
            repo_dir=fixture["dlc_repo"],
            ru_zone=fixture["ru_zone"],
            output=fixture["output"],
            whitelist_api_state=fixture["whitelist_api_state"],
            lifecycle_state_file=fixture["lifecycle_state"],
        )


def prepare_apply_mocks(fixture):
    output = fixture["output"]
    lock_file = output.parent / ".test-client-whitelist-lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return (
        patch.object(pm, "_client_whitelist_lock_paths", return_value=(lock_file,)),
        patch.object(pm, "_current_client_whitelist_candidate_context", side_effect=lambda expected: expected),
    )


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx = setup_fixture(root)
    report = preview_candidate(fx)
    assert report["mode"] == "READ_ONLY_CLIENT_WHITELIST_CANDIDATE"
    assert report["status"] == "READY"
    assert report["panel_preview"]["active"] is False
    assert report["action_plan"]["action_id"] == "routing.clientwhitelist.apply"
    assert report["action_plan"]["operation_id"] == report["operation_id"]
    assert report["action_plan"]["confirmation_required"] is True
    candidate = client_whitelist_candidate.load_candidate(report["candidate_file"])
    assert candidate.plan_sha256 == report["plan_sha256"]
    assert candidate.artifact_bytes == fx["artifact_bytes"]
    assert candidate.sidecar_bytes == fx["sidecar_bytes"]
    assert {item.resource_id for item in candidate.observations} >= {
        "generation.manifest",
        "source.provider_config",
        "source.domain_overrides",
        "source.manual_suffix_domains",
        "source.manual_exact_domains",
        "source.manual_ipv4_cidrs",
        "dlc.tag.youtube",
        "ru_zone.ipv4",
        "ru_zone.ipv6",
        "artifact.current",
        "provenance.current",
        "artifact.transaction_journal",
        "lifecycle.state",
    }

    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch, patch.object(
        pm.client_whitelist_lifecycle, "status", return_value={"status": "OFF"}
    ):
        applied = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert applied["status"] == "VERIFIED"
    assert applied["panel"]["status"] == "skipped"
    assert applied["artifact"]["changed"] is True
    assert applied["action_result"]["status"] == "verified"
    assert applied["action_result"]["changed"] is True
    assert {
        item["resource_id"]: item["status"]
        for item in applied["action_result"]["resource_outcomes"]
    } == {
        "client_whitelist.artifact_pair": "succeeded",
        "remnawave.subscription_templates": "skipped",
    }
    assert fx["output"].read_bytes() == fx["artifact_bytes"]
    assert Path(str(fx["output"]) + ".manifest.json").read_bytes() == fx["sidecar_bytes"]

    # Retry of the same confirmed operation is idempotent and does not
    # require the original before-digests after the local commit is complete.
    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch, patch.object(
        pm.client_whitelist_lifecycle, "status", return_value={"status": "OFF"}
    ):
        retried = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert retried["status"] == "VERIFIED"
    assert retried["artifact"]["changed"] is False

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx = setup_fixture(root)
    report = preview_candidate(fx)
    fx["provider_path"].write_bytes(b"provider changed after preview\n")
    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch:
        stale = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert stale["status"] == "FAILED"
    assert not fx["output"].exists()
    assert not Path(str(fx["output"]) + ".manifest.json").exists()

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx = setup_fixture(root, panel_active=True)
    report = preview_candidate(fx)
    candidate = client_whitelist_candidate.load_candidate(report["candidate_file"])
    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch, \
         patch.object(pm.client_protection, "sync_active_client_whitelist", side_effect=RuntimeError("Panel API timed out")), \
         patch.object(pm.client_whitelist_lifecycle, "status", return_value={"status": "ACTIVE"}):
        partial = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert partial["status"] == "PARTIAL"
    assert partial["artifact"]["status"] == "succeeded"
    assert partial["action_result"]["status"] == "partial"
    assert {
        item["resource_id"]: item["status"]
        for item in partial["action_result"]["resource_outcomes"]
    } == {
        "client_whitelist.artifact_pair": "succeeded",
        "remnawave.subscription_templates": "failed",
    }
    assert fx["output"].read_bytes() == candidate.artifact_bytes

    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch, \
         patch.object(pm.client_protection, "sync_active_client_whitelist", return_value={
             "mode": "SYNCHRONIZED",
             "panel_changed": True,
             "changed_templates": 1,
         }) as sync, \
         patch.object(pm.client_whitelist_lifecycle, "status", return_value={"status": "ACTIVE"}):
        recovered = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert recovered["status"] == "VERIFIED"
    assert recovered["artifact"]["changed"] is False
    assert sync.call_args.kwargs["expected_plan_fingerprint"] == "a" * 64
    assert sync.call_args.kwargs["expected_candidate_artifact_sha256"] == candidate.artifact_sha256
    assert sync.call_args.kwargs["enforce_current_sources"] is False
    lifecycle_observation = next(
        item for item in candidate.observations if item.resource_id == "lifecycle.state"
    )
    assert sync.call_args.kwargs["expected_lifecycle_state_sha256"] == lifecycle_observation.sha256

# A concurrent disable/reconcile that changes the lifecycle state after
# candidate preview must block enable_or_update before any Panel interaction.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    os.chmod(root, 0o700)
    lifecycle_file = root / "lifecycle.json"
    client_whitelist_lifecycle._write_state(lifecycle_file, {
        "schema_version": client_whitelist_lifecycle.STATE_SCHEMA,
        "kind": client_whitelist_lifecycle.STATE_KIND,
        "status": "ACTIVE",
    })
    observed, _ = client_whitelist_candidate.observe_file("lifecycle.state", lifecycle_file)
    client_whitelist_lifecycle._write_state(lifecycle_file, {
        "schema_version": client_whitelist_lifecycle.STATE_SCHEMA,
        "kind": client_whitelist_lifecycle.STATE_KIND,
        "status": "OFF",
    })
    raises = client_whitelist_lifecycle.ClientWhitelistLifecycleError
    with patch.dict(
        os.environ,
        {"SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT": str(root / ".resource-locks")},
    ):
        try:
            client_whitelist_lifecycle.enable_or_update(
                root / "missing-artifact.txt",
                confirmed=True,
                expected_plan_fingerprint="a" * 64,
                expected_candidate_artifact_sha256="b" * 64,
                expected_candidate_sidecar_sha256="c" * 64,
                expected_lifecycle_state_sha256=observed.sha256,
                sidecar_file=root / "sidecar" / "singbox-sidecar.json",
                state_file=lifecycle_file,
            )
        except raises as exc:
            assert "lifecycle state changed" in str(exc)
        else:
            raise AssertionError("lifecycle state drift was allowed to re-enable Client Whitelist")
    changed_state = client_whitelist_lifecycle._load_state(lifecycle_file)
    assert changed_state["status"] == "OFF"
    assert client_whitelist_lifecycle.whitelist_api._sha256({
        key: value for key, value in changed_state.items() if key != "state_sha256"
    }) == changed_state["state_sha256"]
    assert hashlib.sha256(lifecycle_file.read_bytes()).hexdigest() != observed.sha256

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx = setup_fixture(root, panel_active=True)
    report = preview_candidate(fx)
    lock_patch, context_patch = prepare_apply_mocks(fx)
    with lock_patch, context_patch, \
         patch.object(pm.client_protection, "sync_active_client_whitelist", side_effect=RuntimeError("ambiguous Panel result")), \
         patch.object(pm.client_whitelist_lifecycle, "status", return_value={"status": "RECOVERY_REQUIRED"}):
        recovery = pm.apply_whitelist_candidate(
            report["candidate_file"],
            confirmed=True,
            expected_plan_sha256=report["plan_sha256"],
            lifecycle_state_file=fx["lifecycle_state"],
        )
    assert recovery["status"] == "RECOVERY_REQUIRED"
    assert recovery["recovery_reference"] == str(fx["lifecycle_state"])
    assert recovery["action_result"]["status"] == "recovery_required"
    assert recovery["action_result"]["recovery_reference"] == str(fx["lifecycle_state"])
    assert {
        item["resource_id"]: item["status"]
        for item in recovery["action_result"]["resource_outcomes"]
    } == {
        "client_whitelist.artifact_pair": "succeeded",
        "remnawave.subscription_templates": "recovery_required",
    }
    assert fx["output"].is_file()


def prepare_artifact_pair_recovery(root: Path, phase: str, drift_target: str):
    fx = setup_fixture(root)
    output = fx["output"]
    sidecar_path = Path(str(output) + ".manifest.json")
    before_artifact = b"previous whitelist artifact\\n"
    before_sidecar = b"previous whitelist provenance\\n"
    after_artifact = fx["artifact_bytes"]
    after_sidecar = fx["sidecar_bytes"]
    foreign_artifact = b"operator edit to the committed artifact\\n"
    foreign_sidecar = b"operator edit to the provenance\\n"
    operation = "a" * 32

    artifact_live = foreign_artifact if drift_target == "artifact" else after_artifact
    sidecar_live = foreign_sidecar if drift_target == "sidecar" else after_sidecar
    write_private(output, artifact_live)
    write_private(sidecar_path, sidecar_live)
    entries = {}
    for key, target, before, after in (
        ("artifact", output, before_artifact, after_artifact),
        ("sidecar", sidecar_path, before_sidecar, after_sidecar),
    ):
        backup_name = f".{target.name}.{operation}.backup"
        write_private(target.parent / backup_name, before)
        entries[key] = {
            "before_sha256": hashlib.sha256(before).hexdigest(),
            "after_sha256": hashlib.sha256(after).hexdigest(),
            "backup_name": backup_name,
            "stage_name": None,
        }

    journal = whitelist_dlc_module._tx_journal_path(output)
    whitelist_dlc_module._tx_journal_write(
        journal,
        {
            "schema_version": 1,
            "kind": "client-whitelist-artifact-transaction",
            "operation_id": operation,
            "phase": phase,
            "output_path": str(output),
            "sidecar_path": str(sidecar_path),
            "artifact": entries["artifact"],
            "sidecar": entries["sidecar"],
        },
    )
    return fx, output, sidecar_path, journal, artifact_live, sidecar_live


# APPLYING recovery must preflight the complete artifact pair before restoring
# either member. A foreign sidecar must survive and the other member must not
# be rolled back merely because its own digest was expected.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx, output, sidecar_path, journal, artifact_live, sidecar_live = prepare_artifact_pair_recovery(
        root, "APPLYING", "sidecar"
    )
    try:
        whitelist_dlc_module.recover_expansion_transaction(output)
    except whitelist_dlc_module.WhitelistArtifactRecoveryRequired:
        pass
    else:
        raise AssertionError("APPLYING recovery overwrote a drifted artifact pair")
    state = json.loads(journal.read_text(encoding="utf-8"))
    assert state["phase"] == "RECOVERY_REQUIRED"
    assert output.read_bytes() == artifact_live == fx["artifact_bytes"]
    assert sidecar_path.read_bytes() == sidecar_live
    assert journal.is_file()


# COMMITTED is terminal. A drifted artifact must not cause recovery to roll
# back the still-expected sidecar or overwrite the operator's edited artifact.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx, output, sidecar_path, journal, artifact_live, sidecar_live = prepare_artifact_pair_recovery(
        root, "COMMITTED", "artifact"
    )
    try:
        whitelist_dlc_module.recover_expansion_transaction(output)
    except whitelist_dlc_module.WhitelistArtifactRecoveryRequired:
        pass
    else:
        raise AssertionError("COMMITTED recovery overwrote a drifted artifact")
    state = json.loads(journal.read_text(encoding="utf-8"))
    assert state["phase"] == "COMMITTED"
    assert output.read_bytes() == artifact_live
    assert sidecar_path.read_bytes() == sidecar_live == fx["sidecar_bytes"]
    assert journal.is_file()


# ROLLED_BACK is terminal too; retry cleanup must not replace drifted bytes.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx, output, sidecar_path, journal, artifact_live, sidecar_live = prepare_artifact_pair_recovery(
        root, "ROLLED_BACK", "artifact"
    )
    # For a ROLLED_BACK journal, both targets should be before-images. Recreate
    # that state, then inject foreign drift into the artifact.
    before_artifact = b"previous whitelist artifact\\n"
    before_sidecar = b"previous whitelist provenance\\n"
    output.write_bytes(b"operator edit after rollback\\n")
    sidecar_path.write_bytes(before_sidecar)
    try:
        whitelist_dlc_module.recover_expansion_transaction(output)
    except whitelist_dlc_module.WhitelistArtifactRecoveryRequired:
        pass
    else:
        raise AssertionError("ROLLED_BACK recovery overwrote a drifted artifact")
    state = json.loads(journal.read_text(encoding="utf-8"))
    assert state["phase"] == "ROLLED_BACK"
    assert output.read_bytes() == b"operator edit after rollback\\n"
    assert sidecar_path.read_bytes() == before_sidecar
    assert journal.is_file()


# A valid interrupted APPLYING transaction rolls both members back to the
# before-image and removes the journal only after the pair is restored.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx, output, sidecar_path, journal, _, _ = prepare_artifact_pair_recovery(
        root, "APPLYING", "none"
    )
    whitelist_dlc_module.recover_expansion_transaction(output)
    assert output.read_bytes() == b"previous whitelist artifact\\n"
    assert sidecar_path.read_bytes() == b"previous whitelist provenance\\n"
    assert not journal.exists()


# Both rollback backups must be verified before the first compensating write.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    fx, output, sidecar_path, journal, artifact_live, sidecar_live = prepare_artifact_pair_recovery(
        root, "APPLYING", "none"
    )
    backup_name = f".{output.name}.{'a' * 32}.backup"
    write_private(output.parent / backup_name, b"corrupt rollback backup\\n")
    try:
        whitelist_dlc_module.recover_expansion_transaction(output)
    except whitelist_dlc_module.WhitelistArtifactRecoveryRequired:
        pass
    else:
        raise AssertionError("recovery proceeded with a corrupt pair backup")
    state = json.loads(journal.read_text(encoding="utf-8"))
    assert state["phase"] == "RECOVERY_REQUIRED"
    assert output.read_bytes() == artifact_live == fx["artifact_bytes"]
    assert sidecar_path.read_bytes() == sidecar_live == fx["sidecar_bytes"]
    assert journal.is_file()



def _unique_backup_writer(directory, barrier, result_queue, writer):
    class FixedDateTime(datetime_module.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, 1, 2, 3, tzinfo=tz)

    whitelist_api.datetime = FixedDateTime
    barrier.wait(timeout=15)
    path = whitelist_api._write_unique_backup(directory, {"writer": writer})
    result_queue.put(path.name)


# TR-5b: same-second backup creation in separate processes must never
# replace or silently lose a complete Client Whitelist backup.
with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary) / "backups"
    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    context = mp.get_context("fork")
    barrier = context.Barrier(2)
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_unique_backup_writer,
            args=(directory, barrier, result_queue, writer),
        )
        for writer in ("A", "B")
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        if process.is_alive():
            process.terminate()
            process.join()
            raise AssertionError("concurrent Client Whitelist backup writer timed out")
        assert process.exitcode == 0, process.exitcode
    names = {result_queue.get(timeout=5) for _ in processes}
    assert len(names) == 2, names
    backups = [json.loads((directory / name).read_text(encoding="utf-8")) for name in names]
    assert {item["writer"] for item in backups} == {"A", "B"}
    for name in names:
        info = (directory / name).stat(follow_symlinks=False)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_uid == os.geteuid()
        assert info.st_nlink == 1
    assert not list(directory.glob(".client-whitelist-backup.*.tmp"))

print("Client Whitelist candidate preview/apply transaction and concurrent backup tests passed.")

