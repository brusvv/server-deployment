"""Immutable all-input preview-plan contract for Client Whitelist generation.

This module is pure: it does not read files, contact Panel, publish artifacts,
or acquire locks. Resource observations and file identities must be collected
by the workflow before this contract is built.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable, Mapping

from management.action_contracts import (
    ActionPlanV3,
    ConfigFileObservation,
    ConfigFileState,
    ObservedResourceState,
    ResourceObservation,
)


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_FORMATS = {"xray", "singbox", "mihomo", "stash", "clash"}


class ClientWhitelistPlanError(ValueError):
    """Client Whitelist preview-plan input is incomplete or inconsistent."""


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class InputFileIdentity:
    """No-follow observation of one file consumed or targeted by the plan."""

    config_id: str
    path: str
    observed_state: ConfigFileState
    file_type: str
    device: int | None = None
    inode: int | None = None
    mode: int | None = None
    size_bytes: int | None = None
    content_sha256: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.config_id, str) or not _ID_RE.fullmatch(self.config_id):
            raise ClientWhitelistPlanError("input file config_id is invalid")
        if not isinstance(self.path, str) or not self.path.startswith("/") or len(self.path) > 4096:
            raise ClientWhitelistPlanError("input file path must be absolute")
        parts = self.path.split("/")
        if "//" in self.path or any(part in {".", ".."} for part in parts):
            raise ClientWhitelistPlanError("input file path must be normalized")
        if not isinstance(self.observed_state, ConfigFileState):
            raise ClientWhitelistPlanError("input file state is invalid")
        if self.observed_state == ConfigFileState.ABSENT:
            if self.file_type != "absent" or any(
                value is not None
                for value in (self.device, self.inode, self.mode, self.size_bytes, self.content_sha256)
            ):
                raise ClientWhitelistPlanError("absent input must not contain file metadata")
        else:
            if self.file_type != "regular":
                raise ClientWhitelistPlanError("only regular input files may be planned")
            if type(self.device) is not int or self.device < 0:
                raise ClientWhitelistPlanError("present input requires a device identity")
            if type(self.inode) is not int or self.inode < 1:
                raise ClientWhitelistPlanError("present input requires an inode identity")
            if type(self.mode) is not int or not 0 <= self.mode <= 0o777:
                raise ClientWhitelistPlanError("present input requires permission mode")
            if type(self.size_bytes) is not int or self.size_bytes < 0:
                raise ClientWhitelistPlanError("present input requires a non-negative size")
            if not isinstance(self.content_sha256, str) or not _SHA256_RE.fullmatch(self.content_sha256):
                raise ClientWhitelistPlanError("present input requires lowercase SHA-256")

    def to_dict(self) -> dict:
        return {
            "config_id": self.config_id,
            "path": self.path,
            "observed_state": self.observed_state.value,
            "file_type": self.file_type,
            "device": self.device,
            "inode": self.inode,
            "mode": self.mode,
            "size_bytes": self.size_bytes,
            "content_sha256": self.content_sha256,
        }

    def to_config_observation(self) -> ConfigFileObservation:
        return ConfigFileObservation(
            config_id=self.config_id,
            path=self.path,
            observed_state=self.observed_state,
            content_sha256=self.content_sha256,
            mode=self.mode,
            size_bytes=self.size_bytes,
        )


@dataclass(frozen=True, slots=True)
class TemplateTargetObservation:
    """Secret-free identity and render fingerprints for one Panel template."""

    format: str
    template_type: str
    name: str
    uuid: str
    before_sha256: str
    after_sha256: str

    def __post_init__(self) -> None:
        if self.format not in _FORMATS:
            raise ClientWhitelistPlanError("template target format is unsupported")
        for value, label in (
            (self.template_type, "template_type"),
            (self.name, "name"),
            (self.uuid, "uuid"),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                raise ClientWhitelistPlanError(f"template target {label} is invalid")
            if any(ord(char) < 32 for char in value):
                raise ClientWhitelistPlanError(f"template target {label} contains control characters")
        for value in (self.before_sha256, self.after_sha256):
            if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
                raise ClientWhitelistPlanError("template target fingerprints must be lowercase SHA-256")

    def to_dict(self) -> dict:
        return {
            "format": self.format,
            "template_type": self.template_type,
            "name": self.name,
            "uuid": self.uuid,
            "before_sha256": self.before_sha256,
            "after_sha256": self.after_sha256,
        }


@dataclass(frozen=True, slots=True)
class ClientWhitelistPreviewPlan:
    """Versioned preview whose outer digest covers inputs, candidate and Panel plan."""

    action_plan: ActionPlanV3
    input_files: tuple[InputFileIdentity, ...]
    candidate_artifact_sha256: str
    candidate_sidecar_sha256: str
    counts: tuple[tuple[str, int], ...]
    renderer_version: str
    output_formats: tuple[str, ...]
    lifecycle_status: str
    delivery_fingerprint: str | None
    template_plan_sha256: str | None
    template_targets: tuple[TemplateTargetObservation, ...]
    preview_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.action_plan, ActionPlanV3):
            raise ClientWhitelistPlanError("action_plan must be ActionPlanV3")
        if not isinstance(self.input_files, tuple) or not self.input_files or any(
            not isinstance(item, InputFileIdentity) for item in self.input_files
        ):
            raise ClientWhitelistPlanError("input_files must contain InputFileIdentity values")
        if len({item.config_id for item in self.input_files}) != len(self.input_files):
            raise ClientWhitelistPlanError("input file IDs must be unique")
        if not isinstance(self.counts, tuple) or not self.counts:
            raise ClientWhitelistPlanError("counts must be a non-empty tuple")
        if len({key for key, _ in self.counts}) != len(self.counts):
            raise ClientWhitelistPlanError("count keys must be unique")
        for key, value in self.counts:
            if not isinstance(key, str) or not _ID_RE.fullmatch(key) or type(value) is not int or value < 0:
                raise ClientWhitelistPlanError("expansion counts are invalid")
        for value in (self.candidate_artifact_sha256, self.candidate_sidecar_sha256):
            if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
                raise ClientWhitelistPlanError("candidate fingerprints must be lowercase SHA-256")
        if not isinstance(self.renderer_version, str) or not self.renderer_version.strip():
            raise ClientWhitelistPlanError("renderer_version is required")
        if not isinstance(self.output_formats, tuple) or not self.output_formats:
            raise ClientWhitelistPlanError("output_formats must be a non-empty tuple")
        if len(set(self.output_formats)) != len(self.output_formats) or any(
            item not in _FORMATS for item in self.output_formats
        ):
            raise ClientWhitelistPlanError("output_formats must be unique supported formats")
        if self.lifecycle_status not in {"OFF", "ACTIVE", "RECOVERY_REQUIRED", "UNKNOWN"}:
            raise ClientWhitelistPlanError("lifecycle_status is invalid")
        if self.lifecycle_status == "ACTIVE":
            if not isinstance(self.delivery_fingerprint, str) or not _SHA256_RE.fullmatch(self.delivery_fingerprint):
                raise ClientWhitelistPlanError("ACTIVE plan requires a delivery fingerprint")
            if not isinstance(self.template_plan_sha256, str) or not _SHA256_RE.fullmatch(self.template_plan_sha256):
                raise ClientWhitelistPlanError("ACTIVE plan requires a template plan fingerprint")
        elif self.delivery_fingerprint is not None or self.template_plan_sha256 is not None or self.template_targets:
            raise ClientWhitelistPlanError("non-ACTIVE plan must not contain Panel template observations")
        if not isinstance(self.template_targets, tuple) or any(
            not isinstance(item, TemplateTargetObservation) for item in self.template_targets
        ):
            raise ClientWhitelistPlanError("template_targets must contain TemplateTargetObservation values")
        if len({item.format for item in self.template_targets}) != len(self.template_targets):
            raise ClientWhitelistPlanError("template target formats must be unique")
        if not isinstance(self.preview_sha256, str) or not _SHA256_RE.fullmatch(self.preview_sha256):
            raise ClientWhitelistPlanError("preview_sha256 must be lowercase SHA-256")
        if not self.verify_digest():
            raise ClientWhitelistPlanError("preview plan digest does not match its contents")

    @classmethod
    def build(
        cls,
        *,
        resources: Iterable[ResourceObservation],
        input_files: Iterable[InputFileIdentity],
        candidate_artifact_sha256: str,
        candidate_sidecar_sha256: str,
        counts: Mapping[str, int],
        renderer_version: str,
        output_formats: Iterable[str],
        lifecycle_status: str,
        delivery_fingerprint: str | None = None,
        template_plan_sha256: str | None = None,
        template_targets: Iterable[TemplateTargetObservation] = (),
        source_preconditions: Iterable[str] = (),
        operation_id: str | None = None,
        created_at: str | None = None,
    ) -> "ClientWhitelistPreviewPlan":
        resource_tuple = tuple(resources)
        file_tuple = tuple(input_files)
        target_tuple = tuple(template_targets)
        count_tuple = tuple(sorted(counts.items()))
        format_tuple = tuple(output_formats)
        if not resource_tuple or any(not isinstance(item, ResourceObservation) for item in resource_tuple):
            raise ClientWhitelistPlanError("resources must contain ResourceObservation values")
        if not file_tuple or any(not isinstance(item, InputFileIdentity) for item in file_tuple):
            raise ClientWhitelistPlanError("input_files must contain InputFileIdentity values")
        config_files = tuple(item.to_config_observation() for item in file_tuple)
        preconditions = [
            "client-whitelist-preview-schema:1",
            "candidate-artifact-sha256:" + candidate_artifact_sha256,
            "candidate-sidecar-sha256:" + candidate_sidecar_sha256,
            "renderer-version:" + renderer_version,
            "output-formats:" + ",".join(format_tuple),
            "lifecycle-status:" + lifecycle_status,
            "expansion-counts:" + json.dumps(dict(count_tuple), sort_keys=True, separators=(",", ":")),
        ]
        if delivery_fingerprint is not None:
            preconditions.append("delivery-fingerprint:" + delivery_fingerprint)
        if template_plan_sha256 is not None:
            preconditions.append("template-plan-sha256:" + template_plan_sha256)
        preconditions.extend(
            "input-identity:" + item.config_id + ":" + item.observed_state.value + ":" +
            item.file_type + ":" + str(item.device) + ":" + str(item.inode)
            for item in file_tuple
        )
        preconditions.extend(source_preconditions)
        action_plan = ActionPlanV3.build(
            "routing.client_whitelist.update",
            resources=resource_tuple,
            config_files=config_files,
            ownership="managed",
            preconditions=preconditions,
            expected_effects=(
                "Generate a candidate Client Whitelist artifact and provenance sidecar",
                "Synchronize only the currently managed Client Whitelist template targets when lifecycle is ACTIVE",
            ),
            confirmation_required=True,
            operation_id=operation_id,
            created_at=created_at,
        )
        payload = {
            "schema_version": 1,
            "action_plan": action_plan.to_dict(),
            "input_files": [item.to_dict() for item in file_tuple],
            "candidate": {
                "artifact_sha256": candidate_artifact_sha256,
                "sidecar_sha256": candidate_sidecar_sha256,
                "counts": dict(count_tuple),
                "renderer_version": renderer_version,
                "output_formats": list(format_tuple),
            },
            "panel": {
                "lifecycle_status": lifecycle_status,
                "delivery_fingerprint": delivery_fingerprint,
                "template_plan_sha256": template_plan_sha256,
                "template_targets": [item.to_dict() for item in target_tuple],
            },
        }
        digest = hashlib.sha256(_canonical(payload)).hexdigest()
        return cls(
            action_plan=action_plan,
            input_files=file_tuple,
            candidate_artifact_sha256=candidate_artifact_sha256,
            candidate_sidecar_sha256=candidate_sidecar_sha256,
            counts=count_tuple,
            renderer_version=renderer_version,
            output_formats=format_tuple,
            lifecycle_status=lifecycle_status,
            delivery_fingerprint=delivery_fingerprint,
            template_plan_sha256=template_plan_sha256,
            template_targets=target_tuple,
            preview_sha256=digest,
        )

    def to_dict(self) -> dict:
        return {
            "schema_version": 1,
            "action_plan": self.action_plan.to_dict(),
            "input_files": [item.to_dict() for item in self.input_files],
            "candidate": {
                "artifact_sha256": self.candidate_artifact_sha256,
                "sidecar_sha256": self.candidate_sidecar_sha256,
                "counts": dict(self.counts),
                "renderer_version": self.renderer_version,
                "output_formats": list(self.output_formats),
            },
            "panel": {
                "lifecycle_status": self.lifecycle_status,
                "delivery_fingerprint": self.delivery_fingerprint,
                "template_plan_sha256": self.template_plan_sha256,
                "template_targets": [item.to_dict() for item in self.template_targets],
            },
            "preview_sha256": self.preview_sha256,
        }

    def verify_digest(self) -> bool:
        document = self.to_dict()
        supplied = document.pop("preview_sha256")
        return hashlib.sha256(_canonical(document)).hexdigest() == supplied


def resource_from_verified_checkout(
    *,
    resource_id: str,
    resource_kind: str,
    target_path: str,
    repository: str,
    requested_ref: str,
    desired_commit: str,
    observed_head: str,
    observed_origin: str,
    worktree_clean: bool,
) -> ResourceObservation:
    """Construct a strict present-checkout observation after external verification."""
    return ResourceObservation(
        resource_id=resource_id,
        resource_kind=resource_kind,
        target_path=target_path,
        repository=repository,
        requested_ref=requested_ref,
        desired_commit=desired_commit,
        observed_state=ObservedResourceState.PRESENT,
        observed_head=observed_head,
        observed_origin=observed_origin,
        worktree_clean=worktree_clean,
    )
