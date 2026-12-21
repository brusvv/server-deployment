"""Bounded parsers and per-source network inventory normalization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import ipaddress
from io import StringIO
from typing import Iterable

from routing.source_intelligence.contracts import SourceSpec, timestamp_text, utc_timestamp


_MAX_REPORTED_ISSUES = 100


class SourceInventoryError(ValueError):
    """Source content exceeded a hard limit or could not be decoded safely."""


@dataclass(frozen=True)
class ParseIssue:
    line_number: int
    code: str


@dataclass(frozen=True)
class SourceInventory:
    source_id: str
    source_format: str
    fetched_at: datetime
    source_revision: str | None
    source_bytes: int
    source_sha256: str
    records_seen: int
    accepted_records: int
    duplicate_records: int
    rejected_records: int
    normalized_networks: tuple[str, ...]
    issues: tuple[ParseIssue, ...]
    issues_truncated: bool = False

    @property
    def normalized_network_count(self) -> int:
        return len(self.normalized_networks)

    def as_summary(self) -> dict[str, object]:
        return {
            "source_bytes": self.source_bytes,
            "source_sha256": self.source_sha256,
            "records_seen": self.records_seen,
            "accepted_records": self.accepted_records,
            "duplicate_records": self.duplicate_records,
            "rejected_records": self.rejected_records,
            "normalized_network_count": self.normalized_network_count,
            "fetched_at": timestamp_text(self.fetched_at),
            "source_revision": self.source_revision,
            "issues_truncated": self.issues_truncated,
        }


def _network_sort_key(network: ipaddress._BaseNetwork) -> tuple[int, int, int]:
    return (network.version, int(network.network_address), network.prefixlen)


def _parse_record(value: str, source_format: str) -> tuple[ipaddress._BaseNetwork, ...]:
    if source_format == "ip":
        address = ipaddress.ip_address(value)
        prefix = 32 if address.version == 4 else 128
        return (ipaddress.ip_network(f"{address}/{prefix}", strict=True),)

    if source_format == "cidr":
        return (ipaddress.ip_network(value, strict=True),)

    if source_format == "ip_range":
        if value.count("-") != 1:
            raise ValueError("invalid_range")
        start_text, end_text = (part.strip() for part in value.split("-", 1))
        start = ipaddress.ip_address(start_text)
        end = ipaddress.ip_address(end_text)
        if start.version != end.version or int(start) > int(end):
            raise ValueError("invalid_range")
        return tuple(ipaddress.summarize_address_range(start, end))

    raise SourceInventoryError(f"unsupported source format: {source_format}")


def _collapse_networks(networks: Iterable[ipaddress._BaseNetwork]) -> tuple[str, ...]:
    by_version: dict[int, list[ipaddress._BaseNetwork]] = {4: [], 6: []}
    for network in networks:
        by_version[network.version].append(network)

    collapsed: list[ipaddress._BaseNetwork] = []
    for version in (4, 6):
        collapsed.extend(ipaddress.collapse_addresses(by_version[version]))
    collapsed.sort(key=_network_sort_key)
    return tuple(str(network) for network in collapsed)


def parse_source_content(
    spec: SourceSpec,
    payload: bytes,
    fetched_at: datetime,
    *,
    source_revision: str | None = None,
) -> SourceInventory:
    """Parse supplied bytes only; this function never performs network or filesystem I/O."""
    if not isinstance(payload, bytes):
        raise SourceInventoryError("source payload must be bytes")
    if len(payload) > spec.limits.max_download_bytes:
        raise SourceInventoryError("source payload exceeds max_download_bytes")
    fetched_timestamp = utc_timestamp(fetched_at, "fetched_at")
    revision = spec.revision if source_revision is None else source_revision
    if revision is not None and (
        not isinstance(revision, str)
        or not revision
        or len(revision) > 256
        or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in revision)
    ):
        raise SourceInventoryError("source_revision must be a printable string up to 256 characters")

    try:
        text = payload.decode("utf-8-sig")
    except UnicodeError as exc:
        raise SourceInventoryError("source payload must be UTF-8") from exc

    seen_records = 0
    accepted_records = 0
    duplicate_records = 0
    rejected_records = 0
    unique_record_keys: set[tuple[str, ...]] = set()
    network_set: set[ipaddress._BaseNetwork] = set()
    issues: list[ParseIssue] = []
    issues_truncated = False

    for line_number, raw_line in enumerate(StringIO(text, newline=None), start=1):
        value = raw_line.strip()
        if not value or value.startswith("#") or value.startswith("!"):
            continue

        seen_records += 1
        if seen_records > spec.limits.max_records:
            raise SourceInventoryError("source payload exceeds max_records")
        if len(raw_line.encode("utf-8")) > spec.limits.max_line_bytes:
            rejected_records += 1
            if len(issues) < _MAX_REPORTED_ISSUES:
                issues.append(ParseIssue(line_number, "record_too_long"))
            else:
                issues_truncated = True
            continue

        try:
            parsed = _parse_record(value, spec.format)
            record_key = tuple(str(network) for network in sorted(parsed, key=_network_sort_key))
        except (ValueError, TypeError):
            rejected_records += 1
            if len(issues) < _MAX_REPORTED_ISSUES:
                code = "invalid_ip" if spec.format == "ip" else (
                    "invalid_cidr" if spec.format == "cidr" else "invalid_range"
                )
                issues.append(ParseIssue(line_number, code))
            else:
                issues_truncated = True
            continue

        if record_key in unique_record_keys:
            duplicate_records += 1
            continue
        unique_record_keys.add(record_key)
        accepted_records += 1
        network_set.update(parsed)
        if len(network_set) > spec.limits.max_networks:
            raise SourceInventoryError("source payload exceeds max_networks")

    return SourceInventory(
        source_id=spec.source_id,
        source_format=spec.format,
        fetched_at=fetched_timestamp,
        source_revision=revision,
        source_bytes=len(payload),
        source_sha256=hashlib.sha256(payload).hexdigest(),
        records_seen=seen_records,
        accepted_records=accepted_records,
        duplicate_records=duplicate_records,
        rejected_records=rejected_records,
        normalized_networks=_collapse_networks(network_set),
        issues=tuple(issues),
        issues_truncated=issues_truncated,
    )
