#!/usr/bin/env python3
"""Pure contract tests for the Client Whitelist all-input preview plan."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from management.action_contracts import ResourceObservation  # noqa: E402
from routing.client_whitelist_plan import (  # noqa: E402
    ClientWhitelistPlanError,
    ClientWhitelistPreviewPlan,
    InputFileIdentity,
    TemplateTargetObservation,
)
from management.action_contracts import ConfigFileState  # noqa: E402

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
        observed_state=__import__("management.action_contracts", fromlist=["ObservedResourceState"]).ObservedResourceState.PRESENT,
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

print("Client Whitelist preview-plan contract tests passed.")
