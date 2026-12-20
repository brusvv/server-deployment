"""Per-source quality evaluation with explicit UNKNOWN and fail-closed states."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re

from routing.source_intelligence.contracts import SourceSpec, timestamp_text, utc_timestamp
from routing.source_intelligence.inventory import SourceInventory


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class QualityStatus:
    HEALTHY = "HEALTHY"
    STALE = "STALE"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SourceBaseline:
    """Last explicitly accepted count for one source; never inferred from another source."""

    accepted_records: int
    observed_at: datetime
    source_sha256: str | None = None

    def __post_init__(self) -> None:
        if (
            type(self.accepted_records) is not int
            or self.accepted_records < 0
            or self.accepted_records > 1_000_000_000
        ):
            raise ValueError("baseline accepted record count must be a non-negative integer")
        object.__setattr__(self, "observed_at", utc_timestamp(self.observed_at, "baseline observed_at"))
        if self.source_sha256 is not None and not _SHA256_RE.fullmatch(self.source_sha256):
            raise ValueError("baseline source_sha256 must be lowercase SHA-256")


@dataclass(frozen=True)
class SourceAssessment:
    source_id: str
    source_type: str
    provider: str
    format: str
    policy: str
    required: bool
    status: str
    reason_codes: tuple[str, ...]
    checked_at: str
    fetched_at: str | None
    source_revision: str | None
    source_bytes: int | None
    source_sha256: str | None
    records_seen: int | None
    accepted_records: int | None
    duplicate_records: int | None
    rejected_records: int | None
    normalized_network_count: int | None
    baseline_accepted_records: int | None
    baseline_source_sha256: str | None
    accepted_records_change_ratio: float | None


def assess_source_quality(
    spec: SourceSpec,
    inventory: SourceInventory | None,
    *,
    checked_at: datetime,
    baseline: SourceBaseline | None = None,
    fetch_error: str | None = None,
) -> SourceAssessment:
    """Evaluate one source in isolation. Error text is intentionally not persisted."""
    checked_timestamp = utc_timestamp(checked_at, "checked_at")
    if fetch_error is not None and (not isinstance(fetch_error, str) or not fetch_error.strip()):
        raise ValueError("fetch_error must be a non-empty string when supplied")
    if inventory is not None:
        if inventory.source_id != spec.source_id or inventory.source_format != spec.format:
            raise ValueError("inventory does not match the declared source")
    if baseline is not None and not isinstance(baseline, SourceBaseline):
        raise ValueError("baseline must be a SourceBaseline")

    reasons: list[str] = []
    status = QualityStatus.HEALTHY

    if fetch_error is not None:
        status = QualityStatus.FAILED
        reasons.append("fetch_failed")
    elif inventory is None:
        status = QualityStatus.FAILED
        reasons.append("inventory_missing")

    if inventory is None:
        return SourceAssessment(
            source_id=spec.source_id,
            source_type=spec.source_type,
            provider=spec.provider,
            format=spec.format,
            policy=spec.policy,
            required=spec.required,
            status=status,
            reason_codes=tuple(reasons),
            checked_at=timestamp_text(checked_timestamp),
            fetched_at=None,
            source_revision=spec.revision,
            source_bytes=None,
            source_sha256=None,
            records_seen=None,
            accepted_records=None,
            duplicate_records=None,
            rejected_records=None,
            normalized_network_count=None,
            baseline_accepted_records=(baseline.accepted_records if baseline else None),
            baseline_source_sha256=(baseline.source_sha256 if baseline else None),
            accepted_records_change_ratio=None,
        )

    fetched_timestamp = utc_timestamp(inventory.fetched_at, "inventory fetched_at")
    age_seconds = (checked_timestamp - fetched_timestamp).total_seconds()
    if age_seconds < 0:
        status = QualityStatus.FAILED
        reasons.append("observation_from_future")
    elif (
        spec.quality.max_age_seconds is not None
        and age_seconds > spec.quality.max_age_seconds
    ):
        if status != QualityStatus.FAILED:
            status = QualityStatus.STALE
        reasons.append("snapshot_stale")

    normalized_count = inventory.normalized_network_count
    if normalized_count == 0 and spec.quality.reject_empty:
        status = QualityStatus.FAILED
        reasons.append("empty_source")
    elif normalized_count < spec.quality.min_networks:
        if status not in {QualityStatus.FAILED, QualityStatus.STALE}:
            status = QualityStatus.DEGRADED
        reasons.append("below_minimum_networks")

    if inventory.rejected_records:
        if status not in {QualityStatus.FAILED, QualityStatus.STALE}:
            status = QualityStatus.DEGRADED
        reasons.append("malformed_records")
    if inventory.duplicate_records:
        if status not in {QualityStatus.FAILED, QualityStatus.STALE}:
            status = QualityStatus.DEGRADED
        reasons.append("duplicate_records")

    change_ratio: float | None = None

    if baseline is None:
        reasons.append("baseline_missing")
        if status == QualityStatus.HEALTHY:
            status = QualityStatus.UNKNOWN
    elif baseline.observed_at >= fetched_timestamp:
        reasons.append("baseline_not_older_than_snapshot")
        if status == QualityStatus.HEALTHY:
            status = QualityStatus.UNKNOWN
    elif baseline.accepted_records == 0:
        reasons.append("baseline_empty")
        if status == QualityStatus.HEALTHY:
            status = QualityStatus.UNKNOWN
    else:
        ratio = inventory.accepted_records / baseline.accepted_records
        change_ratio = ratio
        if (
            spec.quality.max_growth_factor is not None
            and ratio > spec.quality.max_growth_factor
        ):
            if status not in {QualityStatus.FAILED, QualityStatus.STALE}:
                status = QualityStatus.DEGRADED
            reasons.append("unexpected_growth")
        if (
            spec.quality.min_baseline_ratio is not None
            and ratio < spec.quality.min_baseline_ratio
        ):
            if status not in {QualityStatus.FAILED, QualityStatus.STALE}:
                status = QualityStatus.DEGRADED
            reasons.append("unexpected_drop")

    return SourceAssessment(
        source_id=spec.source_id,
        source_type=spec.source_type,
        provider=spec.provider,
        format=spec.format,
        policy=spec.policy,
        required=spec.required,
        status=status,
        reason_codes=tuple(dict.fromkeys(reasons)),
        checked_at=timestamp_text(checked_timestamp),
        fetched_at=timestamp_text(fetched_timestamp),
        source_revision=inventory.source_revision,
        source_bytes=inventory.source_bytes,
        source_sha256=inventory.source_sha256,
        records_seen=inventory.records_seen,
        accepted_records=inventory.accepted_records,
        duplicate_records=inventory.duplicate_records,
        rejected_records=inventory.rejected_records,
        normalized_network_count=normalized_count,
        baseline_accepted_records=(baseline.accepted_records if baseline else None),
        baseline_source_sha256=(baseline.source_sha256 if baseline else None),
        accepted_records_change_ratio=change_ratio,
    )
