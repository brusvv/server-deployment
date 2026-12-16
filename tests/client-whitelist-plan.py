#!/usr/bin/env python3
"""Pure contract tests for the Client Whitelist all-input preview plan."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from management.action_contracts import (  # noqa: E402
    ConfigFileState,
    ObservedResourceState,
    ResourceObservation,
)
from routing.client_whitelist_plan import (  # noqa: E402
    ClientWhitelistPlanError,
    ClientWhitelistPreviewPlan,
    InputFileIdentity,
    TemplateTargetObservation,
)
from routing.whitelist.dlc import (  # noqa: E402
    ExpandedClientList,
    expand_dlc_tags,
    render_expansion,
    _read_regular_file_snapshot,
)
from routing.whitelist import api as whitelist_api  # noqa: E402
from routing import protection_manager as protection_manager  # noqa: E402

H = lambda value: hashlib.sha256(value.encode("utf-8")).hexdigest()
COMMIT = "a" * 40


def resource():
    return ResourceObservation(
        resource_id="routing.sources.dlc_checkout",
        resource_kind="git_checkout",
        target_path="/var/lib/server-deployment/routing/sources/dlc",
        repository="https://github.com/v2fly/domain-list-community.git",
        requested_ref="20261201000000",
        desired_commit=COMMIT,
        observed_state=ObservedResourceState.PRESENT,
        observed_head=COMMIT,
        observed_origin="https://github.com/v2fly/domain-list-community.git",
        worktree_clean=True,
    )


def input_file(*, digest=None, inode=11):
    return InputFileIdentity(
        config_id="routing.sources.manifest",
        path="/opt/server-deployment/config/routing/sources/client-whitelist.yaml",
        observed_state=ConfigFileState.PRESENT,
        file_type="regular",
        device=2049,
        inode=inode,
        mode=0o644,
        size_bytes=4096,
        content_sha256=digest or H("manifest"),
    )


def build(**overrides):
    args = {
        "resources": (resource(),),
        "input_files": (input_file(),),
        "candidate_artifact_sha256": H("artifact"),
        "candidate_sidecar_sha256": H("sidecar"),
        "counts": {"suffix_domains": 100, "exact_domains": 20, "cidrs": 3},
        "renderer_version": "client-whitelist-renderers-v1",
        "output_formats": ("xray", "singbox", "mihomo", "stash", "clash"),
        "lifecycle_status": "OFF",
        "operation_id": "1" * 32,
        "created_at": "2026-12-17T10:00:00+00:00",
    }
    args.update(overrides)
    return ClientWhitelistPreviewPlan.build(**args)


first = build()
same = build()
assert first.preview_sha256 == same.preview_sha256
assert first.action_plan.verify_digest()
assert first.verify_digest()
assert first.to_dict()["schema_version"] == 1
json.dumps(first.to_dict(), sort_keys=True)

# Every input identity participates in the outer digest.
changed_content = build(input_files=(input_file(digest=H("changed")),))
changed_inode = build(input_files=(input_file(inode=12),))
assert changed_content.preview_sha256 != first.preview_sha256
assert changed_inode.preview_sha256 != first.preview_sha256

# Candidate artifact and provenance are independently bound.
assert build(candidate_artifact_sha256=H("different")).preview_sha256 != first.preview_sha256
assert build(candidate_sidecar_sha256=H("different")).preview_sha256 != first.preview_sha256
assert build(counts={"suffix_domains": 101, "exact_domains": 20, "cidrs": 3}).preview_sha256 != first.preview_sha256

# Panel delivery, plan and individual target fingerprints are bound when ACTIVE.
target = TemplateTargetObservation(
    format="xray",
    template_type="XRAY",
    name="primary",
    uuid="template-xray",
    before_sha256=H("before"),
    after_sha256=H("after"),
)
active = build(
    lifecycle_status="ACTIVE",
    delivery_fingerprint=H("delivery"),
    template_plan_sha256=H("template-plan"),
    template_targets=(target,),
)
assert active.preview_sha256 != first.preview_sha256
changed_target = TemplateTargetObservation(
    format="xray",
    template_type="XRAY",
    name="primary",
    uuid="template-xray",
    before_sha256=H("before-changed"),
    after_sha256=H("after"),
)
assert build(
    lifecycle_status="ACTIVE",
    delivery_fingerprint=H("delivery"),
    template_plan_sha256=H("template-plan"),
    template_targets=(changed_target,),
).preview_sha256 != active.preview_sha256

# OFF plans cannot accidentally carry a Panel mutation plan.
try:
    build(template_plan_sha256=H("template-plan"))
except ClientWhitelistPlanError:
    pass
else:
    raise AssertionError("OFF plan accepted a Panel template plan")

try:
    build(lifecycle_status="ACTIVE")
except ClientWhitelistPlanError:
    pass
else:
    raise AssertionError("ACTIVE plan accepted missing Panel fingerprints")

# Only absent or regular files can enter a plan; symlinks/special files fail closed.
try:
    InputFileIdentity(
        config_id="routing.sources.symlink",
        path="/var/lib/server-deployment/routing/source.yaml",
        observed_state=ConfigFileState.PRESENT,
        file_type="symlink",
        device=1,
        inode=2,
        mode=0o777,
        size_bytes=12,
        content_sha256=H("target"),
    )
except ClientWhitelistPlanError:
    pass
else:
    raise AssertionError("symlink input was accepted")

absent = InputFileIdentity(
    config_id="routing.output.artifact",
    path="/var/lib/server-deployment/routing/generated/client-whitelist.txt",
    observed_state=ConfigFileState.ABSENT,
    file_type="absent",
)
assert absent.to_config_observation().observed_state == ConfigFileState.ABSENT


# Recursive DLC expansion reports the exact files and bytes consumed by parsing.
with tempfile.TemporaryDirectory() as temporary:
    data = Path(temporary) / "data"
    data.mkdir()
    root_bytes = b"domain:example.com\ninclude:child\n"
    child_bytes = b"full:login.example.com\n"
    (data / "root").write_bytes(root_bytes)
    (data / "child").write_bytes(child_bytes)
    observations = []
    suffix, exact = expand_dlc_tags(
        ["root"], data, file_observations=observations
    )
    assert suffix == ["example.com"]
    assert exact == ["login.example.com"]
    assert [item["tag"] for item in observations] == ["root", "child"]
    by_tag = {item["tag"]: item for item in observations}
    for tag, raw in (("root", root_bytes), ("child", child_bytes)):
        observed = by_tag[tag]
        assert observed["sha256"] == hashlib.sha256(raw).hexdigest()
        assert observed["size_bytes"] == len(raw)
        assert observed["file_type"] == "regular"
        assert observed["device"] >= 0 and observed["inode"] > 0
        assert observed["mode"] >= 0
        assert Path(observed["path"]).name == tag

    # The shared bounded reader exposes the same identity contract for tracked inputs.
    manual = data / "manual.txt"
    manual.write_bytes(b"domain:manual.example\n")
    raw, identity = _read_regular_file_snapshot(
        manual, max_size=1024, label="test manual source"
    )
    assert raw == b"domain:manual.example\n"
    assert identity["sha256"] == hashlib.sha256(raw).hexdigest()
    assert identity["inode"] == manual.stat().st_ino
    assert identity["size_bytes"] == len(raw)


# Pure renderer is deterministic for a fixed timestamp and has no publication side effects.
expanded_fixture = ExpandedClientList(
    suffix_domains=("example.com",),
    exact_domains=("login.example.com",),
    networks=("192.0.2.0/24",),
    source_metadata={"fixture": True},
)
with patch("routing.whitelist.dlc._validate_expansion_provenance"):
    artifact_a, sidecar_a = render_expansion(
        expanded_fixture, generated_at="2026-12-17T12:00:00+00:00"
    )
    artifact_b, sidecar_b = render_expansion(
        expanded_fixture, generated_at="2026-12-17T12:00:00+00:00"
    )
    artifact_c, sidecar_c = render_expansion(
        expanded_fixture, generated_at="2026-12-17T12:01:00+00:00"
    )
assert artifact_a == artifact_b == artifact_c
assert sidecar_a == sidecar_b
assert sidecar_a != sidecar_c
assert json.loads(sidecar_a)["output_sha256"] == hashlib.sha256(artifact_a).hexdigest()


# Panel preview can consume the exact in-memory candidate without re-reading a published artifact.
with (
    patch.object(whitelist_api, "_load_panel_credentials", return_value={"token": "test"}),
    patch.object(whitelist_api, "load_template_selectors", return_value={fmt: None for fmt in whitelist_api.FORMATS}),
    patch.object(whitelist_api, "discover_templates", return_value={}),
    patch.object(whitelist_api, "build_plan") as build_panel_plan,
    patch.object(whitelist_api, "load_xray_proxy_tag", return_value=None),
    patch.object(whitelist_api, "load_generated_expansion", side_effect=AssertionError("candidate was re-read from disk")),
):
    class _Summary:
        def summary(self):
            return {"plan_sha256": H("panel-plan")}

    build_panel_plan.return_value = _Summary()
    preview = whitelist_api.preview_client_whitelist(expanded_data=expanded_fixture)
    assert preview["plan_sha256"] == H("panel-plan")
    assert build_panel_plan.call_args.args[1] is expanded_fixture

for kwargs in ({}, {"expanded_list_path": "published.txt", "expanded_data": expanded_fixture}):
    try:
        whitelist_api.preview_client_whitelist(**kwargs)
    except whitelist_api.WhitelistAPIError:
        pass
    else:
        raise AssertionError("Panel preview accepted an ambiguous candidate source")

# The manager composes the candidate, typed source observations and lifecycle state without publication.
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    manifest = {"dlc": {"release": "pinned-ref", "commit": COMMIT}}
    generation_context = {
        "source": "local",
        "label": "Local source",
        "repository_root": str(root),
    }
    manifest_observation = {
        "config_id": "routing.sources.manifest",
        "path": str(root / "manifest.yaml"),
        "file_type": "regular",
        "device": 1,
        "inode": 2,
        "mode": 0o644,
        "size_bytes": 12,
        "sha256": H("manifest"),
    }

    def _load_manager_manifest(**kwargs):
        kwargs["input_observations"].append(manifest_observation)
        return manifest, generation_context

    def _git_result(_repo, *args):
        if args[:2] == ("remote", "get-url"):
            return "https://github.com/v2fly/domain-list-community.git"
        if args[:2] == ("rev-parse", "--verify"):
            return COMMIT
        return ""

    def _absent_manager_file(path, *, config_id, label, max_size=4 * 1024 * 1024):
        return InputFileIdentity(
            config_id=config_id,
            path=str(Path(path).absolute()),
            observed_state=ConfigFileState.ABSENT,
            file_type="absent",
        )

    active_panel_preview = {
        "delivery_fingerprint": H("delivery"),
        "client_whitelist_preview": {
            "plan_sha256": H("template-plan"),
            "templates": [{
                "format": "xray",
                "template_type": "XRAY",
                "name": "default-xray",
                "uuid": "template-xray",
                "before_sha256": H("before"),
                "after_sha256": H("after"),
            }],
        },
    }

    def _build_manager_plan(lifecycle_status, output_path=None):
        with (
            patch.object(protection_manager, "_load_generation_manifest", side_effect=_load_manager_manifest),
            patch.object(protection_manager, "verify_dlc_checkout", return_value=root / "data"),
            patch.object(protection_manager, "expand_client_whitelist", return_value=expanded_fixture),
            patch.object(protection_manager, "_git", side_effect=_git_result),
            patch.object(protection_manager, "_client_whitelist_optional_file_observation", side_effect=_absent_manager_file),
            patch.object(protection_manager, "render_expansion", return_value=(b"candidate", b"sidecar")),
            patch.object(protection_manager.client_whitelist_lifecycle, "status", return_value={"status": lifecycle_status}),
            patch.object(protection_manager.client_protection, "preview_active_client_protection", return_value=active_panel_preview) as panel_preview,
        ):
            plan = protection_manager.preview_whitelist_plan(
                repo_dir=root,
                ru_zone=root / "ru.zone",
                output=output_path or root / "generated.txt",
                lifecycle_state_file=root / "lifecycle.json",
                generated_at="2026-12-17T12:00:00+00:00",
            )
            return plan, panel_preview

    off_plan, off_panel_preview = _build_manager_plan("OFF")
    assert off_plan.lifecycle_status == "OFF"
    assert off_plan.delivery_fingerprint is None
    assert off_plan.template_targets == ()
    assert off_plan.candidate_artifact_sha256 == H("candidate")
    assert off_plan.candidate_sidecar_sha256 == H("sidecar")
    assert off_plan.verify_digest()
    off_panel_preview.assert_not_called()

    active_plan, active_panel_preview_call = _build_manager_plan("ACTIVE")
    assert active_plan.lifecycle_status == "ACTIVE"
    assert active_plan.delivery_fingerprint == H("delivery")
    assert active_plan.template_plan_sha256 == H("template-plan")
    assert len(active_plan.template_targets) == 1
    assert active_plan.template_targets[0].format == "xray"
    assert active_plan.verify_digest()
    assert active_panel_preview_call.call_args.kwargs["expanded_data"] is expanded_fixture

    try:
        _build_manager_plan("OFF", output_path=root / "manifest.yaml")
    except protection_manager.ProtectionManagerError as exc:
        assert "must not overwrite" in str(exc)
    else:
        raise AssertionError("preview accepted an output path that collides with an observed input")


print("Client Whitelist preview-plan contract tests passed.")
