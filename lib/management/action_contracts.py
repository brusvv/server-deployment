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
from typing import Any, Iterable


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
        }[self.status]
        if self.exit_code != expected_exit:
            raise ActionContractError(f"{self.status.value} result must use exit_code {expected_exit}")

    @classmethod
    def build(
        cls,
        plan: ActionPlan,
        status: ActionStatus,
        *,
        message_code: str,
        message: str,
        changed: bool = False,
        verified_checks: Iterable[str] = (),
        recovery_reference: str | None = None,
    ) -> "ActionResult":
        if not isinstance(status, ActionStatus):
            raise ActionContractError("status must be an ActionStatus")
        if not isinstance(plan, ActionPlan):
            raise ActionContractError("plan must be an ActionPlan")
        exit_code = {
            ActionStatus.SUCCEEDED: 0,
            ActionStatus.VERIFIED: 0,
            ActionStatus.CANCELLED: 130,
            ActionStatus.FAILED: 1,
            ActionStatus.RECOVERY_REQUIRED: 2,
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
        )

    def to_dict(self) -> dict[str, Any]:
        return {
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
