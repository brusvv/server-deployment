#!/usr/bin/env python3
"""Offline contract, parser, quality, and snapshot tests for Source Intelligence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.source_intelligence import (  # noqa: E402
    QualityStatus,
    SourceBaseline,
    SourceInventoryError,
    SourceManifestError,
    SourceSpec,
    assess_source_quality,
    build_source_snapshot,
    parse_source_content,
    parse_source_manifest,
    render_source_snapshot,
)
from routing.source_intelligence.contracts import QualityRules, SourceLimits, timestamp_text  # noqa: E402
from routing.source_intelligence.manifest import source_manifest_sha256  # noqa: E402


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
BASELINE_TIME = NOW - timedelta(hours=12)

precise_timestamp = datetime(2026, 12, 20, 12, 0, 0, 123456, tzinfo=timezone.utc)
assert timestamp_text(precise_timestamp) == "2026-12-20T12:00:00.123456Z"


def make_spec(
    source_id: str = "fixture-deny",
    *,
    source_format: str = "ip",
    policy: str = "deny",
    revision: str | None = None,
    limits: SourceLimits | None = None,
    quality: QualityRules | None = None,
) -> SourceSpec:
    return SourceSpec(
        source_id=source_id,
        source_type="network_ranges",
        provider="local",
        format=source_format,
        policy=policy,
        required=False,
        revision=revision,
        limits=limits or SourceLimits(),
        quality=quality or QualityRules(),
    )


# Catalog schema, provider URL restrictions, duplicate-key rejection and
# policy independence are all checked without contacting a source.
catalog = b"""schema_version: 1
sources:
  - id: deny-feed
    type: network_ranges
    provider: https
    url: https://feeds.example.invalid/deny.txt
    format: cidr
    policy: deny
    required: true
    limits:
      max_download_bytes: 4096
      max_records: 100
      max_networks: 200
    quality:
      min_networks: 1
      reject_empty: true
      max_age_seconds: 3600
      max_growth_factor: 4
      min_baseline_ratio: 0.2
  - id: allow-feed
    type: network_ranges
    provider: github
    url: https://raw.githubusercontent.com/example/project/main/allow.txt
    format: ip
    policy: allow
    required: false
  - id: local-observe
    type: network_ranges
    provider: local
    format: ip_range
    policy: observe
    required: false
"""
specs = parse_source_manifest(catalog)
assert [spec.source_id for spec in specs] == ["allow-feed", "deny-feed", "local-observe"]
assert {spec.policy for spec in specs} == {"deny", "allow", "observe"}
assert specs[1].limits.max_download_bytes == 4096
assert specs[1].quality.max_growth_factor == 4.0
assert source_manifest_sha256(catalog) == hashlib.sha256(catalog).hexdigest()

for bad_catalog, expected in (
    (
        b"schema_version: 1\nschema_version: 1\nsources: []\n",
        "duplicate YAML key",
    ),
    (
        b"schema_version: 1\nsources:\n  - id: x\n    id: y\n    type: network_ranges\n    provider: local\n    format: ip\n    policy: deny\n    required: false\n",
        "duplicate YAML key",
    ),
    (
        b"schema_version: 1\nsources:\n  - id: x\n    type: network_ranges\n    provider: https\n    url: http://feeds.example.invalid/list\n    format: ip\n    policy: deny\n    required: false\n",
        "HTTPS",
    ),
    (
        b"schema_version: 1\nsources:\n  - id: x\n    type: network_ranges\n    provider: https\n    url: https://feeds.example.invalid:99999/list\n    format: ip\n    policy: deny\n    required: false\n",
        "malformed",
    ),
    (
        b"schema_version: 1\nsources:\n  - id: x\n    type: network_ranges\n    provider: local\n    format: ip\n    policy: firewall\n    required: false\n",
        "policy",
    ),
    (
        b"schema_version: 1\nsources:\n  - id: x\n    type: network_ranges\n    provider: local\n    format: ip\n    policy: deny\n    required: false\n  - id: x\n    type: network_ranges\n    provider: local\n    format: ip\n    policy: deny\n    required: false\n",
        "duplicate source id",
    ),
):
    try:
        parse_source_manifest(bad_catalog)
    except SourceManifestError as exc:
        assert expected.lower() in str(exc).lower(), (expected, str(exc))
    else:
        raise AssertionError(f"invalid source catalog was accepted: {expected}")

try:
    parse_source_manifest(b"x" * (256 * 1024 + 1))
except SourceManifestError:
    pass
else:
    raise AssertionError("oversized source manifest was accepted")


# Plain IP parsing counts duplicates and malformed rows without leaking
# the rejected source line into the report.
ip_spec = make_spec()
ip_payload = b"# fixture\n198.51.100.1\n198.51.100.1\nnot-an-ip\n2001:db8::1\n"
for control_code, label in (
    (127, "DEL"),
    (128, "C1 start"),
    (159, "C1 end"),
):
    invalid_revision = "bad" + chr(control_code) + "revision"
    try:
        make_spec(revision=invalid_revision)
    except ValueError:
        pass
    else:
        raise AssertionError(f"{label} control character in manifest revision was accepted")
    try:
        parse_source_content(ip_spec, b"198.51.100.1", NOW, source_revision=invalid_revision)
    except SourceInventoryError:
        pass
    else:
        raise AssertionError(f"{label} control character in source revision was accepted")

inventory = parse_source_content(ip_spec, ip_payload, NOW - timedelta(minutes=5))
assert inventory.records_seen == 4
assert inventory.accepted_records == 2
assert inventory.duplicate_records == 1
assert inventory.rejected_records == 1
assert inventory.normalized_networks == ("198.51.100.1/32", "2001:db8::1/128")
assert inventory.source_sha256 == hashlib.sha256(ip_payload).hexdigest()
assert inventory.issues[0].code == "invalid_ip"
assert "not-an-ip" not in repr(inventory.issues)

# Streaming line iteration preserves CR-only feeds without materializing a
# list of every line in memory.
cr_inventory = parse_source_content(
    ip_spec,
    b"198.51.100.10\r198.51.100.11\r# CR-only comment\r",
    NOW,
)
assert cr_inventory.records_seen == 2
assert cr_inventory.accepted_records == 2
assert cr_inventory.normalized_networks == (
    "198.51.100.10/31",
)


# CIDR parsing is strict; host bits are not silently normalized.
cidr_spec = make_spec("fixture-cidr", source_format="cidr")
cidr_inventory = parse_source_content(
    cidr_spec,
    b"198.51.100.0/24\n198.51.101.0/24\n198.51.100.0/24\n198.51.100.9/24\n",
    NOW - timedelta(minutes=1),
)
assert cidr_inventory.accepted_records == 2
assert cidr_inventory.duplicate_records == 1
assert cidr_inventory.rejected_records == 1
assert cidr_inventory.normalized_networks == ("198.51.100.0/23",)


# Range parsing summarizes only within this source and keeps both families.
range_spec = make_spec("fixture-range", source_format="ip_range", policy="observe")
range_payload = b"198.51.100.1-198.51.100.6\n2001:db8::1-2001:db8::3\n"
range_inventory = parse_source_content(range_spec, range_payload, NOW)
assert range_inventory.accepted_records == 2
assert range_inventory.normalized_network_count == 6
assert range_inventory.normalized_networks == (
    "198.51.100.1/32",
    "198.51.100.2/31",
    "198.51.100.4/31",
    "198.51.100.6/32",
    "2001:db8::1/128",
    "2001:db8::2/127",
)


# Resource limits fail closed instead of returning a truncated snapshot.
byte_limited = make_spec(
    "byte-limited",
    limits=SourceLimits(max_download_bytes=4, max_records=10, max_networks=10, max_line_bytes=16),
)
record_limited = make_spec(
    "record-limited",
    limits=SourceLimits(max_download_bytes=4096, max_records=1, max_networks=10, max_line_bytes=16),
)
network_limited = make_spec(
    "network-limited",
    source_format="ip_range",
    limits=SourceLimits(max_download_bytes=4096, max_records=10, max_networks=1, max_line_bytes=64),
)
for limited_spec, content in (
    (byte_limited, b"198.51.100.1"),
    (record_limited, b"1.1.1.1\n2.2.2.2\n"),
    (network_limited, b"198.51.100.1-198.51.100.6\n"),
):
    try:
        parse_source_content(limited_spec, content, NOW)
    except SourceInventoryError:
        pass
    else:
        raise AssertionError(f"source resource ceiling was not enforced: {limited_spec.source_id}")

try:
    parse_source_content(ip_spec, b"\xff", NOW)
except SourceInventoryError:
    pass
else:
    raise AssertionError("non-UTF-8 source content was accepted")


# UNKNOWN is not HEALTHY: a valid snapshot without a trusted baseline stays UNKNOWN.
clean_spec = make_spec(
    "quality-fixture",
    quality=QualityRules(
        min_networks=1,
        reject_empty=True,
        max_age_seconds=3600,
        max_growth_factor=2.0,
        min_baseline_ratio=0.5,
    ),
)
clean_inventory = parse_source_content(
    clean_spec, b"198.51.100.1\n198.51.100.2\n", NOW - timedelta(minutes=5),
)
unknown = assess_source_quality(clean_spec, clean_inventory, checked_at=NOW)
assert unknown.status == QualityStatus.UNKNOWN
assert "baseline_missing" in unknown.reason_codes

healthy = assess_source_quality(
    clean_spec,
    clean_inventory,
    checked_at=NOW,
    baseline=SourceBaseline(2, BASELINE_TIME),
)
assert healthy.status == QualityStatus.HEALTHY
assert healthy.reason_codes == ()
assert healthy.baseline_accepted_records == 2
assert healthy.accepted_records_change_ratio == 1.0


# Unexpected growth/drop, stale data and malformed rows produce visible
# non-healthy states; a failed fetch is FAILED and does not persist error text.
growth_inventory = parse_source_content(
    clean_spec,
    b"198.51.100.1\n198.51.100.2\n198.51.100.3\n198.51.100.4\n198.51.100.5\n",
    NOW,
)
growth = assess_source_quality(
    clean_spec, growth_inventory, checked_at=NOW,
    baseline=SourceBaseline(2, BASELINE_TIME),
)
assert growth.status == QualityStatus.DEGRADED
assert "unexpected_growth" in growth.reason_codes

drop_inventory = parse_source_content(clean_spec, b"198.51.100.1\n", NOW)
drop = assess_source_quality(
    clean_spec, drop_inventory, checked_at=NOW,
    baseline=SourceBaseline(4, BASELINE_TIME),
)
assert drop.status == QualityStatus.DEGRADED
assert "unexpected_drop" in drop.reason_codes

stale_inventory = parse_source_content(
    clean_spec, b"198.51.100.1\n", NOW - timedelta(hours=2),
)
stale = assess_source_quality(
    clean_spec, stale_inventory, checked_at=NOW,
    baseline=SourceBaseline(1, BASELINE_TIME - timedelta(days=1)),
)
assert stale.status == QualityStatus.STALE
assert "snapshot_stale" in stale.reason_codes

malformed_inventory = parse_source_content(
    clean_spec, b"198.51.100.1\nbroken\n", NOW,
)
degraded = assess_source_quality(
    clean_spec, malformed_inventory, checked_at=NOW,
    baseline=SourceBaseline(1, BASELINE_TIME),
)
assert degraded.status == QualityStatus.DEGRADED
assert "malformed_records" in degraded.reason_codes

failed = assess_source_quality(
    clean_spec, None, checked_at=NOW, fetch_error="private token must not be copied",
)
assert failed.status == QualityStatus.FAILED
assert failed.reason_codes == ("fetch_failed",)
assert "private token" not in repr(failed)


# Empty or future-dated snapshots fail closed; an empty baseline is UNKNOWN.
empty_inventory = parse_source_content(clean_spec, b"# empty\n", NOW)
empty = assess_source_quality(
    clean_spec, empty_inventory, checked_at=NOW,
    baseline=SourceBaseline(1, BASELINE_TIME),
)
assert empty.status == QualityStatus.FAILED
assert "empty_source" in empty.reason_codes

future_inventory = parse_source_content(
    clean_spec, b"198.51.100.1\n", NOW + timedelta(minutes=1),
)
future = assess_source_quality(
    clean_spec, future_inventory, checked_at=NOW,
    baseline=SourceBaseline(1, BASELINE_TIME),
)
assert future.status == QualityStatus.FAILED
assert "observation_from_future" in future.reason_codes

zero_baseline = assess_source_quality(
    clean_spec, clean_inventory, checked_at=NOW,
    baseline=SourceBaseline(0, BASELINE_TIME),
)
assert zero_baseline.status == QualityStatus.UNKNOWN
assert "baseline_empty" in zero_baseline.reason_codes


# Snapshot serialization is deterministic, sorted, digest-bound, and keeps
# deny/allow/observe sources distinct rather than merging their networks.
payload_by_format = {
    "ip": b"198.51.100.8\n",
    "cidr": b"198.51.100.0/24\n",
    "ip_range": b"198.51.100.8-198.51.100.8\n",
}
assessments = [
    assess_source_quality(
        spec,
        parse_source_content(spec, payload_by_format[spec.format], NOW),
        checked_at=NOW,
        baseline=SourceBaseline(1, BASELINE_TIME),
    )
    for spec in specs
]
manifest_digest = source_manifest_sha256(catalog)
snapshot_a = build_source_snapshot(
    assessments, generated_at=NOW, manifest_sha256=manifest_digest,
)
snapshot_b = build_source_snapshot(
    reversed(assessments), generated_at=NOW, manifest_sha256=manifest_digest,
)
assert snapshot_a == snapshot_b
assert [item["source_id"] for item in snapshot_a["sources"]] == [
    "allow-feed", "deny-feed", "local-observe",
]
assert [item["policy"] for item in snapshot_a["sources"]] == [
    "allow", "deny", "observe",
]
assert {item["status"] for item in snapshot_a["sources"]} == {QualityStatus.HEALTHY}
rendered = render_source_snapshot(snapshot_a)
assert rendered.endswith("\n")
assert json.loads(rendered) == snapshot_a
assert len(snapshot_a["snapshot_sha256"]) == 64

print("Source Intelligence offline tests passed.")
