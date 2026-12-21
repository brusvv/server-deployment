"""Validated contracts for read-only routing-source intelligence."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
from urllib.parse import urlsplit


_SOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SOURCE_TYPES = {"network_ranges"}
_PROVIDERS = {"https", "github", "local"}
_FORMATS = {"ip", "cidr", "ip_range"}
_POLICIES = {"deny", "allow", "observe"}


class SourceContractError(ValueError):
    """A source descriptor or its limits violate the contract."""


def utc_timestamp(value: datetime, label: str = "timestamp") -> datetime:
    """Return a timezone-aware timestamp normalized to UTC."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise SourceContractError(f"{label} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def timestamp_text(value: datetime) -> str:
    """Serialize a timezone-aware timestamp in canonical UTC form."""
    normalized = utc_timestamp(value)
    return normalized.isoformat().replace("+00:00", "Z")


def _positive_int(value: int, label: str, maximum: int) -> None:
    if type(value) is not int or value < 1 or value > maximum:
        raise SourceContractError(f"{label} must be an integer from 1 to {maximum}")


@dataclass(frozen=True)
class SourceLimits:
    """Hard resource ceilings applied before or during parsing."""

    max_download_bytes: int = 10 * 1024 * 1024
    max_records: int = 250_000
    max_networks: int = 500_000
    max_line_bytes: int = 4096

    def __post_init__(self) -> None:
        _positive_int(self.max_download_bytes, "max_download_bytes", 64 * 1024 * 1024)
        _positive_int(self.max_records, "max_records", 1_000_000)
        _positive_int(self.max_networks, "max_networks", 1_000_000)
        _positive_int(self.max_line_bytes, "max_line_bytes", 64 * 1024)


@dataclass(frozen=True)
class QualityRules:
    """Source-specific quality thresholds; no cross-source aggregation."""

    min_networks: int = 1
    reject_empty: bool = True
    max_age_seconds: int | None = 86_400
    max_growth_factor: float | None = 3.0
    min_baseline_ratio: float | None = 0.25

    def __post_init__(self) -> None:
        if type(self.min_networks) is not int or not 0 <= self.min_networks <= 1_000_000_000:
            raise SourceContractError("min_networks must be an integer from 0 to 1000000000")
        if type(self.reject_empty) is not bool:
            raise SourceContractError("reject_empty must be a boolean")
        if self.max_age_seconds is not None:
            _positive_int(self.max_age_seconds, "max_age_seconds", 31_536_000)
        if self.max_growth_factor is not None:
            if (
                isinstance(self.max_growth_factor, bool)
                or not isinstance(self.max_growth_factor, (int, float))
                or not math.isfinite(float(self.max_growth_factor))
                or not 1.0 < float(self.max_growth_factor) <= 1000.0
            ):
                raise SourceContractError("max_growth_factor must be greater than 1 and at most 1000")
            object.__setattr__(self, "max_growth_factor", float(self.max_growth_factor))
        if self.min_baseline_ratio is not None:
            if (
                isinstance(self.min_baseline_ratio, bool)
                or not isinstance(self.min_baseline_ratio, (int, float))
                or not math.isfinite(float(self.min_baseline_ratio))
                or not 0.0 <= float(self.min_baseline_ratio) <= 1.0
            ):
                raise SourceContractError("min_baseline_ratio must be between 0 and 1")
            object.__setattr__(self, "min_baseline_ratio", float(self.min_baseline_ratio))


@dataclass(frozen=True)
class SourceSpec:
    """One independently evaluated source and its semantic policy boundary."""

    source_id: str
    source_type: str
    provider: str
    format: str
    policy: str
    required: bool
    url: str | None = None
    revision: str | None = None
    limits: SourceLimits = SourceLimits()
    quality: QualityRules = QualityRules()

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not _SOURCE_ID_RE.fullmatch(self.source_id):
            raise SourceContractError("source id must be a lowercase identifier up to 64 characters")
        if not isinstance(self.source_type, str) or self.source_type not in _SOURCE_TYPES:
            raise SourceContractError(f"unsupported source type: {self.source_type!r}")
        if not isinstance(self.provider, str) or self.provider not in _PROVIDERS:
            raise SourceContractError(f"unsupported provider: {self.provider!r}")
        if not isinstance(self.format, str) or self.format not in _FORMATS:
            raise SourceContractError(f"unsupported source format: {self.format!r}")
        if not isinstance(self.policy, str) or self.policy not in _POLICIES:
            raise SourceContractError(f"unsupported policy: {self.policy!r}")
        if type(self.required) is not bool:
            raise SourceContractError("required must be a boolean")
        if not isinstance(self.limits, SourceLimits) or not isinstance(self.quality, QualityRules):
            raise SourceContractError("limits and quality must use validated contract objects")

        if self.provider == "local":
            if self.url is not None:
                raise SourceContractError("local sources must not declare a URL")
        else:
            if not isinstance(self.url, str) or not self.url:
                raise SourceContractError(f"{self.provider} sources require an HTTPS URL")
            try:
                parts = urlsplit(self.url)
                hostname = parts.hostname
                port = parts.port
            except ValueError as exc:
                raise SourceContractError("source URL is malformed") from exc
            if (
                parts.scheme != "https"
                or not hostname
                or port == 0
                or parts.username is not None
                or parts.password is not None
                or parts.query
                or parts.fragment
                or any(ord(ch) < 33 or ord(ch) == 127 for ch in self.url)
            ):
                raise SourceContractError(
                    "source URL must be a plain HTTPS URL without credentials, query, or fragment"
                )
            if self.provider == "github" and hostname.lower() not in {
                "github.com", "raw.githubusercontent.com"
            }:
                raise SourceContractError(
                    "github provider URL must use github.com or raw.githubusercontent.com"
                )

        if self.revision is not None:
            if (
                not isinstance(self.revision, str)
                or not self.revision
                or len(self.revision) > 256
                or any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in self.revision)
            ):
                raise SourceContractError("revision must be a printable string up to 256 characters")
