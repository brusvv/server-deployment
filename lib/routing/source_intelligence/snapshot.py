"""Canonical provenance report serialization; no artifact or policy publication."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Iterable

from routing.source_intelligence.contracts import timestamp_text, utc_timestamp
from routing.source_intelligence.quality import SourceAssessment


class SourceSnapshotError(ValueError):
    """Invalid source-quality report input."""


def build_source_snapshot(
    assessments: Iterable[SourceAssessment],
    *,
    generated_at: datetime,
    manifest_sha256: str | None = None,
) -> dict[str, object]:
    """Build a deterministic, summary-only snapshot with a self-excluding digest."""
    generated = utc_timestamp(generated_at, "generated_at")
    items = list(assessments)
    identifiers = [item.source_id for item in items]
    if len(identifiers) != len(set(identifiers)):
        raise SourceSnapshotError("snapshot contains duplicate source ids")
    if manifest_sha256 is not None:
        if (
            not isinstance(manifest_sha256, str)
            or len(manifest_sha256) != 64
            or any(ch not in "0123456789abcdef" for ch in manifest_sha256)
        ):
            raise SourceSnapshotError("manifest_sha256 must be lowercase SHA-256")

    sources = []
    for item in sorted(items, key=lambda entry: entry.source_id):
        sources.append({
            "source_id": item.source_id,
            "source_type": item.source_type,
            "provider": item.provider,
            "format": item.format,
            "policy": item.policy,
            "required": item.required,
            "status": item.status,
            "reason_codes": list(item.reason_codes),
            "checked_at": item.checked_at,
            "fetched_at": item.fetched_at,
            "source_revision": item.source_revision,
            "source_bytes": item.source_bytes,
            "source_sha256": item.source_sha256,
            "records_seen": item.records_seen,
            "accepted_records": item.accepted_records,
            "duplicate_records": item.duplicate_records,
            "rejected_records": item.rejected_records,
            "normalized_network_count": item.normalized_network_count,
            "baseline_accepted_records": item.baseline_accepted_records,
            "baseline_source_sha256": item.baseline_source_sha256,
            "accepted_records_change_ratio": item.accepted_records_change_ratio,
        })

    document: dict[str, object] = {
        "schema_version": 1,
        "generated_at": timestamp_text(generated),
        "manifest_sha256": manifest_sha256,
        "sources": sources,
    }
    canonical = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    document["snapshot_sha256"] = hashlib.sha256(canonical).hexdigest()
    return document


def render_source_snapshot(document: dict[str, object]) -> str:
    """Render a stable UTF-8 JSON report with one trailing newline."""
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise SourceSnapshotError("unsupported source snapshot document")
    rendered = json.dumps(
        document, sort_keys=True, indent=2, ensure_ascii=False,
    )
    return rendered + "\n"
