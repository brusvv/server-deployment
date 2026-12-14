"""Typed, side-effect-free contracts for management action plans and results.

This module deliberately does not execute actions, persist state, prompt operators,
or decide whether an operation is authorized. Those responsibilities remain in
the domain backend and the allow-listed application boundary.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Mapping


_ACTION_RE = re.compile(r"^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*)+$")
_RESOURCE_RE = re.compile(r"^[a-z][a-z0-9_.:/-]{0,255}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SECRET_RE = re.compile(r"(?:token|password|passwd|secret|credential|private.?key)", re.I)


class ActionContractError(ValueError):
    """Raised when an action plan/result violates the public contract."""


class ActionStatus(str, Enum):
    SUCCEEDED = "succeeded"
    VERIFIED = "verified"
    CANCELLED = "cancelled"
    FAILED = "failed"
    RECOVERY_REQUIRED = "recovery_required"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class PlanTarget:
    """One explicitly identified resource and the state expected before apply."""

    resource_id: str
    ownership: str
    expected_state_sha256: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resource_id, str) or not _RESOURCE_RE.fullmatch(self.resource_id):
            raise ActionContractError("target resource_id is invalid")
        if self.ownership not in {"managed", "adopted", "external", "unknown", "not_applicable"}:
            raise ActionContractError("target ownership is invalid")
        if self.expected_state_sha256 is not None and not _SHA256_RE.fullmatch(self.expected_state_sha256):
            raise ActionContractError("target expected_state_sha256 must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class ActionPlan:
    """Immutable preview of intended effects; digest covers all plan fields."""

    action_id: str
    operation_id: str
    created_at: str
    targets: tuple[PlanTarget, ...]
    preconditions: tuple[str, ...]
    expected_effects: tuple[str, ...]
    confirmation_required: bool
    plan_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.action_id, str) or not _ACTION_RE.fullmatch(self.action_id):
            raise ActionContractError("action_id is invalid")
        if not isinstance(self.operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", self.operation_id):
            raise ActionContractError("operation_id must be a 32-character lowercase UUID hex")
        if not isinstance(self.created_at, str):
            raise ActionContractError("created_at must be an ISO-8601 timestamp")
        try:
            parsed = datetime.fromisoformat(self.created_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ActionContractError("created_at must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ActionContractError("created_at must be UTC and timezone-aware")
        if not isinstance(self.targets, tuple) or any(not isinstance(item, PlanTarget) for item in self.targets):
            raise ActionContractError("targets must be a tuple of PlanTarget values")
        if len({item.resource_id for item in self.targets}) != len(self.targets):
            raise ActionContractError("plan targets must not contain duplicate resource IDs")
        if not isinstance(self.preconditions, tuple) or not isinstance(self.expected_effects, tuple):
            raise ActionContractError("preconditions and expected_effects must be tuples")
        self._safe_texts(self.preconditions, "preconditions")
        self._safe_texts(self.expected_effects, "expected_effects")
        if type(self.confirmation_required) is not bool:
            raise ActionContractError("confirmation_required must be a boolean")
        if not isinstance(self.plan_sha256, str) or not _SHA256_RE.fullmatch(self.plan_sha256):
            raise ActionContractError("plan_sha256 must be lowercase SHA-256")
        if not self.verify_digest():
            raise ActionContractError("plan digest does not match its contents")

    @staticmethod
    def _canonical(payload: dict[str, Any]) -> bytes:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")

    @classmethod
    def build(
        cls,
        action_id: str,
        *,
        targets: Iterable[PlanTarget] = (),
        preconditions: Iterable[str] = (),
        expected_effects: Iterable[str] = (),
        confirmation_required: bool = False,
        operation_id: str | None = None,
        created_at: str | None = None,
    ) -> "ActionPlan":
        if not isinstance(action_id, str) or not _ACTION_RE.fullmatch(action_id):
            raise ActionContractError("action_id is invalid")
        op_id = operation_id or uuid.uuid4().hex
        if not re.fullmatch(r"[0-9a-f]{32}", op_id):
            raise ActionContractError("operation_id must be a 32-character lowercase UUID hex")
        if created_at is not None and not isinstance(created_at, str):
            raise ActionContractError("created_at must be an ISO-8601 timestamp")
        timestamp = created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ActionContractError("created_at must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ActionContractError("created_at must be UTC and timezone-aware")
        target_tuple = tuple(targets)
        precondition_tuple = cls._safe_texts(preconditions, "preconditions")
        effects_tuple = cls._safe_texts(expected_effects, "expected_effects")
        if type(confirmation_required) is not bool:
            raise ActionContractError("confirmation_required must be a boolean")
        if len({target.resource_id for target in target_tuple}) != len(target_tuple):
            raise ActionContractError("plan targets must not contain duplicate resource IDs")
        payload = {
            "schema_version": 1,
            "action_id": action_id,
            "operation_id": op_id,
            "created_at": timestamp,
            "targets": [
                {
                    "resource_id": item.resource_id,
                    "ownership": item.ownership,
                    "expected_state_sha256": item.expected_state_sha256,
                }
                for item in target_tuple
            ],
            "preconditions": list(precondition_tuple),
            "expected_effects": list(effects_tuple),
            "confirmation_required": confirmation_required,
        }
        digest = hashlib.sha256(cls._canonical(payload)).hexdigest()
        return cls(action_id, op_id, timestamp, target_tuple, precondition_tuple, effects_tuple, confirmation_required, digest)

    @staticmethod
    def _safe_texts(values: Iterable[str], field: str) -> tuple[str, ...]:
        result = tuple(values)
        for value in result:
            if not isinstance(value, str) or not value.strip() or len(value) > 1024:
                raise ActionContractError(f"{field} must contain non-empty strings up to 1024 characters")
            if any(ord(char) < 32 for char in value):
                raise ActionContractError(f"{field} must not contain control characters")
            if _SECRET_RE.search(value):
                raise ActionContractError(f"{field} must not contain secret-like labels or values")
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "action_id": self.action_id,
            "operation_id": self.operation_id,
            "created_at": self.created_at,
            "targets": [
                {
                    "resource_id": item.resource_id,
                    "ownership": item.ownership,
                    "expected_state_sha256": item.expected_state_sha256,
                }
                for item in self.targets
            ],
            "preconditions": list(self.preconditions),
            "expected_effects": list(self.expected_effects),
            "confirmation_required": self.confirmation_required,
            "plan_sha256": self.plan_sha256,
        }

    def verify_digest(self) -> bool:
        document = self.to_dict()
        supplied = document.pop("plan_sha256")
        document.pop("schema_version")
        return hashlib.sha256(self._canonical(document | {"schema_version": 1})).hexdigest() == supplied


class ObservedResourceState(str, Enum):
    """Explicit observation state for a managed resource target."""

    ABSENT = "absent"
    PRESENT = "present"
    UNKNOWN = "unknown"


_REPOSITORY_RE = re.compile(
    r"^(?:https://[A-Za-z0-9._~:/@+-]+|ssh://[A-Za-z0-9._~:/@+-]+|"
    r"git@[A-Za-z0-9.-]+:[A-Za-z0-9._/-]+|file:///[A-Za-z0-9._/-]+)$"
)
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_RESOURCE_KIND_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


@dataclass(frozen=True, slots=True)
class ResourceObservation:
    """Typed, digest-bound desired and observed state for one checkout resource."""

    resource_id: str
    resource_kind: str
    target_path: str
    repository: str
    requested_ref: str
    desired_commit: str
    observed_state: ObservedResourceState
    observed_head: str | None = None
    observed_origin: str | None = None
    worktree_clean: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resource_id, str) or not _RESOURCE_RE.fullmatch(self.resource_id):
            raise ActionContractError("resource observation resource_id is invalid")
        if not isinstance(self.resource_kind, str) or not _RESOURCE_KIND_RE.fullmatch(self.resource_kind):
            raise ActionContractError("resource observation resource_kind is invalid")
        if not isinstance(self.target_path, str) or not self.target_path.startswith("/"):
            raise ActionContractError("resource observation target_path must be absolute")
        path_parts = self.target_path.split("/")
        if any(part in {".", ".."} for part in path_parts) or "//" in self.target_path or len(self.target_path) > 4096:
            raise ActionContractError("resource observation target_path must be normalized")
        if not isinstance(self.repository, str) or not _REPOSITORY_RE.fullmatch(self.repository):
            raise ActionContractError("resource observation repository is invalid")
        if "@" in self.repository.split("://", 1)[-1].split("/", 1)[0] and self.repository.startswith(("https://", "ssh://")):
            raise ActionContractError("resource observation repository must not contain credentials")
        ActionPlan._safe_texts((self.requested_ref,), "requested_ref")
        if not isinstance(self.desired_commit, str) or not _COMMIT_RE.fullmatch(self.desired_commit):
            raise ActionContractError("resource observation desired_commit must be a full lowercase commit SHA")
        if not isinstance(self.observed_state, ObservedResourceState):
            raise ActionContractError("resource observation state is invalid")
        if self.observed_state == ObservedResourceState.ABSENT:
            if any(value is not None for value in (self.observed_head, self.observed_origin, self.worktree_clean)):
                raise ActionContractError("absent resource must not include observed checkout fields")
        elif self.observed_state == ObservedResourceState.UNKNOWN:
            if any(value is not None for value in (self.observed_head, self.observed_origin, self.worktree_clean)):
                raise ActionContractError("unknown resource must not claim observed checkout fields")
        else:
            if not isinstance(self.observed_head, str) or not _COMMIT_RE.fullmatch(self.observed_head):
                raise ActionContractError("present resource requires a full observed HEAD SHA")
            if not isinstance(self.observed_origin, str) or not _REPOSITORY_RE.fullmatch(self.observed_origin):
                raise ActionContractError("present resource requires a valid observed origin")
            if "@" in self.observed_origin.split("://", 1)[-1].split("/", 1)[0] and self.observed_origin.startswith(("https://", "ssh://")):
                raise ActionContractError("observed origin must not contain credentials")
            if type(self.worktree_clean) is not bool:
                raise ActionContractError("present resource requires a boolean worktree_clean value")

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "resource_kind": self.resource_kind,
            "target_path": self.target_path,
            "repository": self.repository,
            "requested_ref": self.requested_ref,
            "desired_commit": self.desired_commit,
            "observed_state": self.observed_state.value,
            "observed_head": self.observed_head,
            "observed_origin": self.observed_origin,
            "worktree_clean": self.worktree_clean,
        }


@dataclass(frozen=True, slots=True)
class ActionPlanV2:
    """Versioned plan whose digest also binds typed resource observations.

    ActionPlan v1 remains unchanged so existing callers and persisted digests
    retain their original canonical representation.
    """

    action_id: str
    operation_id: str
    created_at: str
    targets: tuple[PlanTarget, ...]
    resources: tuple[ResourceObservation, ...]
    preconditions: tuple[str, ...]
    expected_effects: tuple[str, ...]
    confirmation_required: bool
    plan_sha256: str

    def __post_init__(self) -> None:
        ActionPlan.build(
            self.action_id,
            targets=self.targets,
            preconditions=self.preconditions,
            expected_effects=self.expected_effects,
            confirmation_required=self.confirmation_required,
            operation_id=self.operation_id,
            created_at=self.created_at,
        )
        if not isinstance(self.resources, tuple) or any(not isinstance(item, ResourceObservation) for item in self.resources):
            raise ActionContractError("resources must be a tuple of ResourceObservation values")
        if len({item.resource_id for item in self.resources}) != len(self.resources):
            raise ActionContractError("resource observations must not contain duplicate resource IDs")
        if {item.resource_id for item in self.resources} != {item.resource_id for item in self.targets}:
            raise ActionContractError("resource observations must match plan targets exactly")
        for observation in self.resources:
            target = next(item for item in self.targets if item.resource_id == observation.resource_id)
            expected = hashlib.sha256(ActionPlan._canonical(observation.to_dict())).hexdigest()
            if target.expected_state_sha256 != expected:
                raise ActionContractError("target expected state digest does not match resource observation")
        if not isinstance(self.plan_sha256, str) or not _SHA256_RE.fullmatch(self.plan_sha256):
            raise ActionContractError("plan_sha256 must be lowercase SHA-256")
        if not self.verify_digest():
            raise ActionContractError("plan digest does not match its contents")

    @classmethod
    def build(
        cls,
        action_id: str,
        *,
        resources: Iterable[ResourceObservation],
        ownership: str = "managed",
        ownership_by_resource: Mapping[str, str] | None = None,
        preconditions: Iterable[str] = (),
        expected_effects: Iterable[str] = (),
        confirmation_required: bool = True,
        operation_id: str | None = None,
        created_at: str | None = None,
    ) -> "ActionPlanV2":
        base = ActionPlan.build(
            action_id,
            preconditions=preconditions,
            expected_effects=expected_effects,
            confirmation_required=confirmation_required,
            operation_id=operation_id,
            created_at=created_at,
        )
        resource_tuple = tuple(resources)
        if not resource_tuple or any(not isinstance(item, ResourceObservation) for item in resource_tuple):
            raise ActionContractError("resources must contain at least one ResourceObservation value")
        if len({item.resource_id for item in resource_tuple}) != len(resource_tuple):
            raise ActionContractError("resource observations must not contain duplicate resource IDs")
        if ownership_by_resource is not None:
            if not isinstance(ownership_by_resource, Mapping):
                raise ActionContractError("ownership_by_resource must be a mapping")
            resource_ids = {item.resource_id for item in resource_tuple}
            if set(ownership_by_resource) != resource_ids:
                raise ActionContractError("ownership_by_resource must match resource IDs exactly")
        targets = tuple(
            PlanTarget(
                item.resource_id,
                ownership_by_resource[item.resource_id] if ownership_by_resource is not None else ownership,
                hashlib.sha256(ActionPlan._canonical(item.to_dict())).hexdigest(),
            )
            for item in resource_tuple
        )
        payload = {
            "schema_version": 2,
            "action_id": base.action_id,
            "operation_id": base.operation_id,
            "created_at": base.created_at,
            "targets": [
                {
                    "resource_id": item.resource_id,
                    "ownership": item.ownership,
                    "expected_state_sha256": item.expected_state_sha256,
                }
                for item in targets
            ],
            "resources": [item.to_dict() for item in resource_tuple],
            "preconditions": list(base.preconditions),
            "expected_effects": list(base.expected_effects),
            "confirmation_required": base.confirmation_required,
        }
        digest = hashlib.sha256(ActionPlan._canonical(payload)).hexdigest()
        return cls(
            base.action_id, base.operation_id, base.created_at, targets, resource_tuple,
            base.preconditions, base.expected_effects, base.confirmation_required, digest,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "action_id": self.action_id,
            "operation_id": self.operation_id,
            "created_at": self.created_at,
            "targets": [
                {
                    "resource_id": item.resource_id,
                    "ownership": item.ownership,
                    "expected_state_sha256": item.expected_state_sha256,
                }
                for item in self.targets
            ],
            "resources": [item.to_dict() for item in self.resources],
            "preconditions": list(self.preconditions),
            "expected_effects": list(self.expected_effects),
            "confirmation_required": self.confirmation_required,
            "plan_sha256": self.plan_sha256,
        }

    def verify_digest(self) -> bool:
        document = self.to_dict()
        supplied = document.pop("plan_sha256")
        return hashlib.sha256(ActionPlan._canonical(document)).hexdigest() == supplied




class ConfigFileState(str, Enum):
    """Whether a configuration file existed when a plan was resolved."""
    ABSENT = "absent"
    PRESENT = "present"


@dataclass(frozen=True, slots=True)
class ConfigFileObservation:
    """No-secret, digest-bound identity and content fingerprint of a config file."""
    config_id: str
    path: str
    observed_state: ConfigFileState
    content_sha256: str | None = None
    mode: int | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.config_id, str) or not _RESOURCE_RE.fullmatch(self.config_id):
            raise ActionContractError("config observation config_id is invalid")
        if not isinstance(self.path, str) or not self.path.startswith("/") or len(self.path) > 4096:
            raise ActionContractError("config observation path must be absolute")
        parts = self.path.split("/")
        if "//" in self.path or any(part in {".", ".."} for part in parts):
            raise ActionContractError("config observation path must be normalized")
        if not isinstance(self.observed_state, ConfigFileState):
            raise ActionContractError("config observation state is invalid")
        if self.observed_state == ConfigFileState.ABSENT:
            if any(value is not None for value in (self.content_sha256, self.mode, self.size_bytes)):
                raise ActionContractError("absent config observation must not include file metadata")
        else:
            if not isinstance(self.content_sha256, str) or not _SHA256_RE.fullmatch(self.content_sha256):
                raise ActionContractError("present config observation requires lowercase SHA-256")
            if type(self.mode) is not int or not 0 <= self.mode <= 0o777:
                raise ActionContractError("present config observation requires permission mode")
            if type(self.size_bytes) is not int or self.size_bytes < 0:
                raise ActionContractError("present config observation requires non-negative size")

    def to_dict(self) -> dict[str, Any]:
        return {"config_id": self.config_id, "path": self.path,
                "observed_state": self.observed_state.value,
                "content_sha256": self.content_sha256, "mode": self.mode,
                "size_bytes": self.size_bytes}


@dataclass(frozen=True, slots=True)
class ActionPlanV3:
    """Plan v3 binds checkout observations and explicit config-file fingerprints."""
    action_id: str
    operation_id: str
    created_at: str
    targets: tuple[PlanTarget, ...]
    resources: tuple[ResourceObservation, ...]
    config_files: tuple[ConfigFileObservation, ...]
    preconditions: tuple[str, ...]
    expected_effects: tuple[str, ...]
    confirmation_required: bool
    plan_sha256: str

    def __post_init__(self) -> None:
        ActionPlan.build(self.action_id, targets=self.targets, preconditions=self.preconditions,
                         expected_effects=self.expected_effects,
                         confirmation_required=self.confirmation_required,
                         operation_id=self.operation_id, created_at=self.created_at)
        if not isinstance(self.resources, tuple) or not self.resources or any(not isinstance(x, ResourceObservation) for x in self.resources):
            raise ActionContractError("resources must contain ResourceObservation values")
        if not isinstance(self.config_files, tuple) or not self.config_files or any(not isinstance(x, ConfigFileObservation) for x in self.config_files):
            raise ActionContractError("config_files must contain ConfigFileObservation values")
        ids = [x.resource_id for x in self.resources]
        config_ids = [x.config_id for x in self.config_files]
        if len(set(ids)) != len(ids) or len(set(config_ids)) != len(config_ids):
            raise ActionContractError("plan resource and config IDs must be unique")
        if set(ids) != {x.resource_id for x in self.targets}:
            raise ActionContractError("resource observations must match plan targets exactly")
        for observation in self.resources:
            target = next(x for x in self.targets if x.resource_id == observation.resource_id)
            expected = hashlib.sha256(ActionPlan._canonical(observation.to_dict())).hexdigest()
            if target.expected_state_sha256 != expected:
                raise ActionContractError("target expected state digest does not match resource observation")
        if not isinstance(self.plan_sha256, str) or not _SHA256_RE.fullmatch(self.plan_sha256):
            raise ActionContractError("plan_sha256 must be lowercase SHA-256")
        if not self.verify_digest():
            raise ActionContractError("plan digest does not match its contents")

    @classmethod
    def build(cls, action_id: str, *, resources: Iterable[ResourceObservation],
              config_files: Iterable[ConfigFileObservation], ownership: str = "managed",
              ownership_by_resource: Mapping[str, str] | None = None,
              preconditions: Iterable[str] = (), expected_effects: Iterable[str] = (),
              confirmation_required: bool = True, operation_id: str | None = None,
              created_at: str | None = None) -> "ActionPlanV3":
        base = ActionPlan.build(action_id, preconditions=preconditions, expected_effects=expected_effects,
                                confirmation_required=confirmation_required,
                                operation_id=operation_id, created_at=created_at)
        resource_tuple, config_tuple = tuple(resources), tuple(config_files)
        if not resource_tuple or any(not isinstance(x, ResourceObservation) for x in resource_tuple):
            raise ActionContractError("resources must contain ResourceObservation values")
        if not config_tuple or any(not isinstance(x, ConfigFileObservation) for x in config_tuple):
            raise ActionContractError("config_files must contain ConfigFileObservation values")
        resource_ids = {x.resource_id for x in resource_tuple}
        if len(resource_ids) != len(resource_tuple):
            raise ActionContractError("resource observations must not contain duplicate resource IDs")
        if len({x.config_id for x in config_tuple}) != len(config_tuple):
            raise ActionContractError("config observations must not contain duplicate config IDs")
        if ownership_by_resource is not None and (
            not isinstance(ownership_by_resource, Mapping) or set(ownership_by_resource) != resource_ids
        ):
            raise ActionContractError("ownership_by_resource must match resource IDs exactly")
        targets = tuple(PlanTarget(
            x.resource_id,
            ownership_by_resource[x.resource_id] if ownership_by_resource is not None else ownership,
            hashlib.sha256(ActionPlan._canonical(x.to_dict())).hexdigest(),
        ) for x in resource_tuple)
        payload = {
            "schema_version": 3, "action_id": base.action_id, "operation_id": base.operation_id,
            "created_at": base.created_at,
            "targets": [{"resource_id": x.resource_id, "ownership": x.ownership,
                         "expected_state_sha256": x.expected_state_sha256} for x in targets],
            "resources": [x.to_dict() for x in resource_tuple],
            "config_files": [x.to_dict() for x in config_tuple],
            "preconditions": list(base.preconditions), "expected_effects": list(base.expected_effects),
            "confirmation_required": base.confirmation_required,
        }
        digest = hashlib.sha256(ActionPlan._canonical(payload)).hexdigest()
        return cls(base.action_id, base.operation_id, base.created_at, targets, resource_tuple,
                   config_tuple, base.preconditions, base.expected_effects,
                   base.confirmation_required, digest)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 3, "action_id": self.action_id, "operation_id": self.operation_id,
            "created_at": self.created_at,
            "targets": [{"resource_id": x.resource_id, "ownership": x.ownership,
                         "expected_state_sha256": x.expected_state_sha256} for x in self.targets],
            "resources": [x.to_dict() for x in self.resources],
            "config_files": [x.to_dict() for x in self.config_files],
            "preconditions": list(self.preconditions), "expected_effects": list(self.expected_effects),
            "confirmation_required": self.confirmation_required, "plan_sha256": self.plan_sha256,
        }

    def verify_digest(self) -> bool:
        document = self.to_dict()
        supplied = document.pop("plan_sha256")
        return hashlib.sha256(ActionPlan._canonical(document)).hexdigest() == supplied


def _strict_object(value: Any, required: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ActionContractError(f"{label} must be an object")
    keys = set(value)
    missing = required - keys
    unknown = keys - required
    if missing:
        raise ActionContractError(f"{label} is missing required fields: {', '.join(sorted(missing))}")
    if unknown:
        raise ActionContractError(f"{label} contains unknown fields: {', '.join(sorted(unknown))}")
    return value


def _parse_plan_target(value: Any) -> PlanTarget:
    item = _strict_object(
        value, {"resource_id", "ownership", "expected_state_sha256"}, "plan target"
    )
    return PlanTarget(
        resource_id=item["resource_id"],
        ownership=item["ownership"],
        expected_state_sha256=item["expected_state_sha256"],
    )


def _parse_resource_observation(value: Any) -> ResourceObservation:
    item = _strict_object(
        value,
        {
            "resource_id", "resource_kind", "target_path", "repository",
            "requested_ref", "desired_commit", "observed_state", "observed_head",
            "observed_origin", "worktree_clean",
        },
        "resource observation",
    )
    if not isinstance(item["observed_state"], str):
        raise ActionContractError("resource observation state must be a string")
    try:
        state = ObservedResourceState(item["observed_state"])
    except ValueError as exc:
        raise ActionContractError("resource observation state is unknown") from exc
    return ResourceObservation(
        resource_id=item["resource_id"],
        resource_kind=item["resource_kind"],
        target_path=item["target_path"],
        repository=item["repository"],
        requested_ref=item["requested_ref"],
        desired_commit=item["desired_commit"],
        observed_state=state,
        observed_head=item["observed_head"],
        observed_origin=item["observed_origin"],
        worktree_clean=item["worktree_clean"],
    )


def action_plan_from_dict(document: Any) -> ActionPlan | ActionPlanV2 | ActionPlanV3:
    """Parse a serialized plan without schema guessing, migration or downgrade.

    Each schema has an exact field set. Unknown versions, missing fields, extra
    fields and invalid enum markers fail closed; constructors verify invariants
    and the supplied canonical digest before a plan is returned.
    """
    if not isinstance(document, dict):
        raise ActionContractError("action plan must be an object")
    version = document.get("schema_version")
    if type(version) is not int:
        raise ActionContractError("action plan schema_version must be an integer")
    common = {
        "schema_version", "action_id", "operation_id", "created_at", "targets",
        "preconditions", "expected_effects", "confirmation_required", "plan_sha256",
    }
    if version == 1:
        item = _strict_object(document, common, "ActionPlan v1")
        if not isinstance(item["targets"], list):
            raise ActionContractError("ActionPlan v1 targets must be an array")
        if not isinstance(item["preconditions"], list) or not isinstance(item["expected_effects"], list):
            raise ActionContractError("ActionPlan v1 text fields must be arrays")
        return ActionPlan(
            action_id=item["action_id"],
            operation_id=item["operation_id"],
            created_at=item["created_at"],
            targets=tuple(_parse_plan_target(target) for target in item["targets"]),
            preconditions=tuple(item["preconditions"]),
            expected_effects=tuple(item["expected_effects"]),
            confirmation_required=item["confirmation_required"],
            plan_sha256=item["plan_sha256"],
        )
    if version == 2:
        item = _strict_object(document, common | {"resources"}, "ActionPlan v2")
        if not isinstance(item["targets"], list) or not isinstance(item["resources"], list):
            raise ActionContractError("ActionPlan v2 targets and resources must be arrays")
        if not isinstance(item["preconditions"], list) or not isinstance(item["expected_effects"], list):
            raise ActionContractError("ActionPlan v2 text fields must be arrays")
        return ActionPlanV2(
            action_id=item["action_id"],
            operation_id=item["operation_id"],
            created_at=item["created_at"],
            targets=tuple(_parse_plan_target(target) for target in item["targets"]),
            resources=tuple(_parse_resource_observation(resource) for resource in item["resources"]),
            preconditions=tuple(item["preconditions"]),
            expected_effects=tuple(item["expected_effects"]),
            confirmation_required=item["confirmation_required"],
            plan_sha256=item["plan_sha256"],
        )

    if version == 3:
        item = _strict_object(document, common | {"resources", "config_files"}, "ActionPlan v3")
        if not all(isinstance(item[key], list) for key in ("targets", "resources", "config_files")):
            raise ActionContractError("ActionPlan v3 targets, resources and config_files must be arrays")
        if not isinstance(item["preconditions"], list) or not isinstance(item["expected_effects"], list):
            raise ActionContractError("ActionPlan v3 text fields must be arrays")
        configs = []
        for raw in item["config_files"]:
            config = _strict_object(raw, {"config_id", "path", "observed_state", "content_sha256", "mode", "size_bytes"}, "config observation")
            if not isinstance(config["observed_state"], str):
                raise ActionContractError("config observation state must be a string")
            try:
                state = ConfigFileState(config["observed_state"])
            except ValueError as exc:
                raise ActionContractError("config observation state is unknown") from exc
            configs.append(ConfigFileObservation(
                config_id=config["config_id"], path=config["path"], observed_state=state,
                content_sha256=config["content_sha256"], mode=config["mode"], size_bytes=config["size_bytes"],
            ))
        return ActionPlanV3(
            action_id=item["action_id"], operation_id=item["operation_id"], created_at=item["created_at"],
            targets=tuple(_parse_plan_target(x) for x in item["targets"]),
            resources=tuple(_parse_resource_observation(x) for x in item["resources"]),
            config_files=tuple(configs), preconditions=tuple(item["preconditions"]),
            expected_effects=tuple(item["expected_effects"]),
            confirmation_required=item["confirmation_required"], plan_sha256=item["plan_sha256"],
        )

    raise ActionContractError(f"unsupported action plan schema_version: {version!r}")


@dataclass(frozen=True, slots=True)
class ResourceOutcome:
    """Operator-safe result for one independently applied plan resource."""

    resource_id: str
    status: str
    changed: bool
    message_code: str
    recovery_reference: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resource_id, str) or not _RESOURCE_RE.fullmatch(self.resource_id):
            raise ActionContractError("resource outcome resource_id is invalid")
        if self.status not in {"succeeded", "failed", "recovery_required", "skipped"}:
            raise ActionContractError("resource outcome status is invalid")
        if type(self.changed) is not bool:
            raise ActionContractError("resource outcome changed must be a boolean")
        if not isinstance(self.message_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", self.message_code):
            raise ActionContractError("resource outcome message_code is invalid")
        if self.status == "recovery_required" and not self.recovery_reference:
            raise ActionContractError("recovery-required resource outcome needs a recovery_reference")
        if self.recovery_reference is not None:
            ActionPlan._safe_texts((self.recovery_reference,), "resource recovery_reference")

    def to_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "status": self.status,
            "changed": self.changed,
            "message_code": self.message_code,
            "recovery_reference": self.recovery_reference,
        }


@dataclass(frozen=True, slots=True)
class ActionResult:
    """Normalized outcome; messages must be operator-safe and contain no secrets."""

    action_id: str
    operation_id: str
    status: ActionStatus
    message_code: str
    message: str
    changed: bool
    verified_checks: tuple[str, ...] = ()
    recovery_reference: str | None = None
    exit_code: int = 0
    resource_outcomes: tuple[ResourceOutcome, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.action_id, str) or not _ACTION_RE.fullmatch(self.action_id):
            raise ActionContractError("result action_id is invalid")
        if not isinstance(self.operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", self.operation_id):
            raise ActionContractError("result operation_id is invalid")
        if not isinstance(self.status, ActionStatus):
            raise ActionContractError("result status must be an ActionStatus")
        if not isinstance(self.message_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", self.message_code):
            raise ActionContractError("message_code must be a stable uppercase code")
        if not isinstance(self.message, str) or not self.message.strip() or len(self.message) > 2048:
            raise ActionContractError("message must be non-empty and at most 2048 characters")
        if any(ord(char) < 32 and char not in "\t" for char in self.message):
            raise ActionContractError("message must not contain control characters")
        if _SECRET_RE.search(self.message):
            raise ActionContractError("message must not contain secret-like labels or values")
        if type(self.changed) is not bool:
            raise ActionContractError("changed must be a boolean")
        if type(self.exit_code) is not int or not 0 <= self.exit_code <= 255:
            raise ActionContractError("exit_code must be an integer from 0 to 255")
        ActionPlan._safe_texts(self.verified_checks, "verified_checks")
        if not isinstance(self.resource_outcomes, tuple) or any(not isinstance(item, ResourceOutcome) for item in self.resource_outcomes):
            raise ActionContractError("resource_outcomes must be a tuple of ResourceOutcome values")
        if len({item.resource_id for item in self.resource_outcomes}) != len(self.resource_outcomes):
            raise ActionContractError("resource outcomes must not contain duplicate resource IDs")
        if self.status == ActionStatus.PARTIAL:
            states = {item.status for item in self.resource_outcomes}
            if not ({"succeeded"} & states and ({"failed", "recovery_required"} & states)):
                raise ActionContractError("partial result needs both a successful and an unsuccessful resource outcome")
            if self.changed != any(item.changed for item in self.resource_outcomes):
                raise ActionContractError("partial result changed flag must match resource outcomes")
        elif self.resource_outcomes and self.status not in {ActionStatus.SUCCEEDED, ActionStatus.VERIFIED, ActionStatus.FAILED, ActionStatus.RECOVERY_REQUIRED}:
            raise ActionContractError("resource outcomes are not valid for this result status")
        if self.status == ActionStatus.RECOVERY_REQUIRED and not self.recovery_reference:
            raise ActionContractError("recovery_required result needs a recovery_reference")
        if self.recovery_reference is not None:
            ActionPlan._safe_texts((self.recovery_reference,), "recovery_reference")
        if self.status == ActionStatus.CANCELLED and self.changed:
            raise ActionContractError("cancelled result must not report changes")
        if self.status == ActionStatus.VERIFIED and not self.verified_checks:
            raise ActionContractError("verified result needs at least one verified check")
        expected_exit = {
            ActionStatus.SUCCEEDED: 0,
            ActionStatus.VERIFIED: 0,
            ActionStatus.CANCELLED: 130,
            ActionStatus.FAILED: 1,
            ActionStatus.RECOVERY_REQUIRED: 2,
            ActionStatus.PARTIAL: 3,
        }[self.status]
        if self.exit_code != expected_exit:
            raise ActionContractError(f"{self.status.value} result must use exit_code {expected_exit}")

    @classmethod
    def build(
        cls,
        plan: ActionPlan | ActionPlanV2 | ActionPlanV3,
        status: ActionStatus,
        *,
        message_code: str,
        message: str,
        changed: bool = False,
        verified_checks: Iterable[str] = (),
        recovery_reference: str | None = None,
        resource_outcomes: Iterable[ResourceOutcome] = (),
    ) -> "ActionResult":
        if not isinstance(status, ActionStatus):
            raise ActionContractError("status must be an ActionStatus")
        if not isinstance(plan, (ActionPlan, ActionPlanV2, ActionPlanV3)):
            raise ActionContractError("plan must be an ActionPlan or ActionPlanV2")
        exit_code = {
            ActionStatus.SUCCEEDED: 0,
            ActionStatus.VERIFIED: 0,
            ActionStatus.CANCELLED: 130,
            ActionStatus.FAILED: 1,
            ActionStatus.RECOVERY_REQUIRED: 2,
            ActionStatus.PARTIAL: 3,
        }[status]
        return cls(
            action_id=plan.action_id,
            operation_id=plan.operation_id,
            status=status,
            message_code=message_code,
            message=message,
            changed=changed,
            verified_checks=tuple(verified_checks),
            recovery_reference=recovery_reference,
            exit_code=exit_code,
            resource_outcomes=tuple(resource_outcomes),
        )

    def to_dict(self) -> dict[str, Any]:
        document = {
            "schema_version": 1,
            "action_id": self.action_id,
            "operation_id": self.operation_id,
            "status": self.status.value,
            "message_code": self.message_code,
            "message": self.message,
            "changed": self.changed,
            "verified_checks": list(self.verified_checks),
            "recovery_reference": self.recovery_reference,
            "exit_code": self.exit_code,
        }
        if self.resource_outcomes:
            document["schema_version"] = 2
            document["resource_outcomes"] = [item.to_dict() for item in self.resource_outcomes]
        return document
