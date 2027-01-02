#!/usr/bin/env python3
"""Guarded Server Xray RU Guard for Remnawave Config Profiles.

The implementation preserves every unowned rule/outbound, validates the
outside-RU allowlist against a supplied current RU-zone snapshot and current
A/AAAA DNS answers, and uses the shared Remnawave API token store.

Only source-backed ALLOW, RU-domain BLOCK and geoip:ru BLOCK rules are
generated. The runbook-only geoip:private and bittorrent rules are not added.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any, Callable, Iterable
import uuid as uuidlib

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import durable_fs  # noqa: E402
import remnawave_api  # noqa: E402
import remnawave_config_inspector  # noqa: E402
from routing import dns_preflight  # noqa: E402
from routing import allowlist_decisions  # noqa: E402
from routing.common.models import normalize_domain  # noqa: E402

DEFAULT_SOURCE_FILE = _ROOT / "config/routing/sources/server-guard.yaml"
DEFAULT_ZONE_FILE = Path("/etc/nftables.d/ru.zone")
DEFAULT_IPV6_ZONE_FILE = Path(
    os.environ.get("SD_RU_IPV6_ZONE_FILE", "/etc/nftables.d/ru6.zone")
)
DEFAULT_BACKUP_DIR = remnawave_api.DEFAULT_STATE_DIR / "routing" / "backups"
DEFAULT_PROFILE_SELECTOR_FILE = (
    remnawave_api.DEFAULT_STATE_DIR / "routing" / "server-profile-selectors.json"
)
PROFILE_LIST_PATH = "/api/config-profiles"
PROFILE_BY_UUID_PATH = "/api/config-profiles/"
PROFILE_PATCH_PATH = "/api/config-profiles"
_MIN_ZONE_RECORDS = 1000
_MAX_ZONE_BYTES = 32 * 1024 * 1024
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


_BACKUP_FILENAME_RE = re.compile(r"^server-ru-guard-\d{8}T\d{6}Z(?:-\d+)?\.json$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_PROFILE_BACKUP_BYTES = 64 * 1024 * 1024


class ServerGuardError(ValueError):
    """Server RU Guard source data, DNS preflight, or policy error."""


class ServerGuardDNSNameNotFound(ServerGuardError):
    """The system resolver reported that an ALLOW apex name does not exist."""


class ServerGuardAPIError(RuntimeError):
    """Server RU Guard Panel API operation failed."""


class ServerGuardApplyCancelled(ServerGuardAPIError):
    """The operator did not explicitly approve the live Config Profile update."""


class ServerGuardPlanChanged(ServerGuardApplyCancelled):
    """The plan no longer matches the confirmed preview; nothing was changed."""


PLAN_FINGERPRINT_VERSION = 1
CONFIRMATION_ROUNDS = 3


def _operator_text(english: str, russian: str) -> str:
    """Select operator-facing CLI text without translating API/config identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def _read_ascii_confirmation(prompt: str, expected: str) -> bool:
    """Read an exact ASCII confirmation without decoding arbitrary terminal bytes as UTF-8."""
    try:
        expected_bytes = expected.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("confirmation token must be ASCII") from exc

    binary_stdin = getattr(sys.stdin, "buffer", None)
    if binary_stdin is None:
        # Test doubles and non-standard streams may not expose a binary buffer.
        return input(prompt).strip() == expected

    sys.stdout.write(prompt)
    sys.stdout.flush()
    raw = binary_stdin.readline()
    return isinstance(raw, bytes) and raw.strip() == expected_bytes


@dataclass(frozen=True, slots=True)
class ZoneSnapshot:
    path: str
    sha256: str
    raw_record_count: int
    unique_network_count: int
    networks: tuple[ipaddress.IPv4Network, ...]


@dataclass(frozen=True, slots=True)
class IPv6ZoneSnapshot:
    path: str
    sha256: str
    raw_record_count: int
    unique_network_count: int
    networks: tuple[ipaddress.IPv6Network, ...]


@dataclass(frozen=True, slots=True)
class AllowResolution:
    domain_count: int
    address_count: int
    ipv4_address_count: int
    ipv6_address_count: int
    ipv6_zone_sha256: str | None
    dns_sha256: str
    ru_zone_overlaps: tuple[tuple[str, str, str, str], ...]
    apex_without_addresses: tuple[str, ...]
    apex_not_found: tuple[str, ...]
    # (domain, DNS status, resolved addresses, addresses overlapping the RU-zone)
    domain_diagnostics: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...]
    dns_reports: tuple[dns_preflight.DomainReport, ...] = ()


@dataclass(frozen=True, slots=True)
class GuardSource:
    source_sha256: str
    ru_domain_rules: tuple[str, ...]
    allow_domains: tuple[str, ...]
    block_ip_tags: tuple[str, ...]
    manifest_sha256: str = ""
    base_allow_domains: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GuardPlan:
    profile_uuid: str
    profile_name: str
    before_config: dict[str, Any]
    after_config: dict[str, Any]
    before_sha256: str
    after_sha256: str
    source: GuardSource
    zone: ZoneSnapshot
    ipv6_zone: IPv6ZoneSnapshot | None
    allow_resolution: AllowResolution
    server_egress: dict[str, Any]
    require_vps_a: bool = False

    @property
    def fingerprint(self) -> str:
        """Identity of everything an operator confirms; no secrets or timestamps."""
        dns = self.allow_resolution
        return _sha256({
            "version": PLAN_FINGERPRINT_VERSION,
            "profile": [self.profile_uuid, self.profile_name],
            "before_config": self.before_sha256,
            "after_config": self.after_sha256,
            "source": self.source.source_sha256,
            "allow_domains": list(self.source.allow_domains),
            "ru_zone": self.zone.sha256,
            "ru_zone_ipv6": self.ipv6_zone.sha256 if self.ipv6_zone else None,
            "require_vps_a": self.require_vps_a,
            "vps_a_status": self.server_egress.get("vps_a_egress", {}).get("status"),
            "dns_addresses": dns.dns_sha256,
            "dns_statuses": sorted(
                [r.domain, r.status, r.a_status, r.aaaa_status] for r in dns.dns_reports
            ),
            "resolvers": sorted({
                item.resolver for r in dns.dns_reports for item in r.resolver_results
            }),
            "ru_overlaps": sorted(list(item) for item in dns.ru_zone_overlaps),
            "apex_without_addresses": sorted(dns.apex_without_addresses),
            "apex_not_found": sorted(dns.apex_not_found),
        })

    @property
    def changed(self) -> bool:
        return self.before_config != self.after_config

    def summary(self) -> dict[str, Any]:
        return {
            "profile": {
                "name": self.profile_name,
                "uuid": self.profile_uuid,
            },
            "changed": self.changed,
            "before_config_sha256": self.before_sha256,
            "after_config_sha256": self.after_sha256,
            "plan_fingerprint": self.fingerprint,
            "generated_rules": {
                "allow_domains": len(self.source.allow_domains),
                "ru_domain_rules": len(self.source.ru_domain_rules),
                "ru_ip_rules": len(self.source.block_ip_tags),
            },
            "preserved_zone": {
                "sha256": self.zone.sha256,
                "raw_records": self.zone.raw_record_count,
                "unique_ipv4_networks": self.zone.unique_network_count,
            },
            "preserved_ipv6_zone": (
                {
                    "path": self.ipv6_zone.path,
                    "sha256": self.ipv6_zone.sha256,
                    "raw_records": self.ipv6_zone.raw_record_count,
                    "unique_ipv6_networks": self.ipv6_zone.unique_network_count,
                }
                if self.ipv6_zone is not None
                else {
                    "available": False,
                    "expected_path": str(DEFAULT_IPV6_ZONE_FILE),
                    "required_when_aaaa_answers_exist": True,
                }
            ),
            "server_egress": self.server_egress,
            "manual_allow_routing_policy": _manual_allow_routing_policy(),
            "allow_match": {
                "mode": "domain suffix",
                "scope": "each active apex name and all of its subdomains",
            },
            "allow_dns_preflight": {
                "domains": self.allow_resolution.domain_count,
                "addresses": self.allow_resolution.address_count,
                "ipv4_addresses": self.allow_resolution.ipv4_address_count,
                "ipv6_addresses": self.allow_resolution.ipv6_address_count,
                "ipv6_zone_sha256": self.allow_resolution.ipv6_zone_sha256,
                "sha256": self.allow_resolution.dns_sha256,
                "result": _dns_result(self.allow_resolution),
                **_dns_report_fields(self.allow_resolution),
                "scope": "the listed active apex names only; arbitrary subdomain DNS is not exhaustively enumerable",
                "apex_without_addresses": list(self.allow_resolution.apex_without_addresses),
                "apex_without_addresses_count": len(self.allow_resolution.apex_without_addresses),
                "apex_not_found": list(self.allow_resolution.apex_not_found),
                "apex_not_found_count": len(self.allow_resolution.apex_not_found),
                "apex_not_found_policy": "NXDOMAIN is reported separately as a missing apex warning; keep the explicit suffix rule visible for review. SERVFAIL, REFUSED, TIMEOUT and NETWORK_ERROR are never treated as a missing name.",
                "apex_without_addresses_policy": "NODATA (no A or AAAA at an existing apex) is a warning, not a blocker: domain suffix rules also cover subdomains. Lookups that could not be completed are reported as UNVERIFIED, never as a pass.",
                "ipv6_policy": "AAAA answers are checked against the separate IPv6 RU-zone; if AAAA exists and that source is missing, preflight fails",
                "manual_allow_diagnostics": _manual_allow_diagnostic_rows(self.allow_resolution),
                "manual_allow_ru_overlaps": [
                    {"domain": domain, "address": address, "network": network, "family": family}
                    for domain, address, network, family in self.allow_resolution.ru_zone_overlaps
                ],
                "manual_allow_ru_overlap_count": len(self.allow_resolution.ru_zone_overlaps),
                "manual_allow_policy": "RU-zone overlaps are reported as warnings, not rejected: explicit ALLOW rules intentionally take precedence over geoip:ru BLOCK",
            },
            "restart_required": True,
        }


def _mapping(value: Any, label: str, required: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ServerGuardError(f"{label} must be a mapping")
    missing = required - set(value)
    if missing:
        raise ServerGuardError(f"{label} is missing keys: {', '.join(sorted(missing))}")
    return value


def load_guard_source(
    path: str | Path = DEFAULT_SOURCE_FILE, *, include_removed: bool = False
) -> GuardSource:
    """Load the migrated server_bh.py source manifest, validating all entries."""
    source_path = Path(path)
    for component in (source_path, *source_path.parents):
        if component.is_symlink():
            raise ServerGuardError(f"symlink in Server Guard source path: {component}")
    try:
        if source_path.stat().st_size > 256 * 1024:
            raise ServerGuardError("Server Guard source manifest exceeds 256 KiB")
        raw_source = source_path.read_bytes()
        document = yaml.safe_load(raw_source.decode("utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ServerGuardError(f"cannot read Server Guard source manifest: {exc}") from exc

    root = _mapping(document, "manifest", {"schema_version", "source", "xray_ru_guard"})
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise ServerGuardError("unsupported Server Guard source manifest schema_version")
    provenance = _mapping(root["source"], "source", {"file", "sha256"})
    if provenance["file"] != "server_bh.py":
        raise ServerGuardError("Server Guard provenance must identify server_bh.py")
    source_hash = provenance["sha256"]
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in source_hash)
    ):
        raise ServerGuardError("server_bh.py source SHA-256 is invalid")

    policy = _mapping(
        root["xray_ru_guard"],
        "xray_ru_guard",
        {"ru_domain_rules", "allow_domains", "block_ip_tags", "legacy_runbook_only_rules"},
    )
    raw_domains = policy["ru_domain_rules"]
    if not isinstance(raw_domains, list) or len(raw_domains) != 9:
        raise ServerGuardError("Server Guard source must contain exactly 9 RU domain rules")
    if raw_domains[0] != "geosite:category-ru":
        raise ServerGuardError("the first RU domain rule must remain geosite:category-ru")
    ru_rules = [raw_domains[0]]
    for index, value in enumerate(raw_domains[1:], start=1):
        if not isinstance(value, str) or not value.startswith("domain:"):
            raise ServerGuardError(f"RU domain rule {index} must use domain: suffix syntax")
        domain = normalize_domain(value[len("domain:"):])
        ru_rules.append("domain:" + domain)

    allow_values = policy["allow_domains"]
    if not isinstance(allow_values, list) or len(allow_values) > 512:
        raise ServerGuardError("Server Guard ALLOW domains must be an array of at most 512 entries")
    allow_domains = [normalize_domain(value) for value in allow_values]
    if len(allow_domains) != len(set(allow_domains)):
        raise ServerGuardError("Server Guard ALLOW list contains duplicate domains")
    base_allow_domains = tuple(allow_domains)
    manifest_sha256 = hashlib.sha256(raw_source).hexdigest()
    if not include_removed and source_path.resolve() == DEFAULT_SOURCE_FILE.resolve():
        decision_path = remnawave_api.DEFAULT_STATE_DIR / "routing" / "allowlist-decisions.json"
        try:
            removed = set(allowlist_decisions.load_removed_domains(
                decision_path, manifest_sha256, allow_domains
            ))
        except allowlist_decisions.AllowlistDecisionError as exc:
            raise ServerGuardError(str(exc)) from exc
        allow_domains = [domain for domain in allow_domains if domain not in removed]

    block_tags = policy["block_ip_tags"]
    if block_tags != ["geoip:ru"]:
        raise ServerGuardError("Server Guard source must block only geoip:ru")

    # Preserve the audit distinction: these were mentioned by the runbook,
    # but the actual server_bh.py script does not add them.
    runbook_only = policy["legacy_runbook_only_rules"]
    if runbook_only != ["geoip:private", "bittorrent"]:
        raise ServerGuardError("runbook-only Server Guard source markers changed")

    return GuardSource(
        source_sha256=source_hash,
        ru_domain_rules=tuple(ru_rules),
        allow_domains=tuple(allow_domains),
        block_ip_tags=tuple(block_tags),
        manifest_sha256=manifest_sha256,
        base_allow_domains=base_allow_domains,
    )


def load_ru_zone(path: str | Path, *, minimum_records: int = _MIN_ZONE_RECORDS) -> ZoneSnapshot:
    """Load a complete IPv4 RU-zone snapshot; reject malformed/IPv6/duplicate-only data."""
    zone_path = Path(path)
    for component in (zone_path, *zone_path.parents):
        if component.is_symlink():
            raise ServerGuardError(f"symlink in RU-zone path: {component}")
    try:
        info = zone_path.stat()
        if not zone_path.is_file():
            raise ServerGuardError("RU-zone source must be a regular file")
        if info.st_size <= 0 or info.st_size > _MAX_ZONE_BYTES:
            raise ServerGuardError("RU-zone source is empty or exceeds 32 MiB")
        raw = zone_path.read_bytes()
    except OSError as exc:
        raise ServerGuardError(f"cannot read RU-zone source {zone_path}: {exc}") from exc
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ServerGuardError("RU-zone source is not UTF-8") from exc

    networks: list[ipaddress.IPv4Network] = []
    records = 0
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        token = raw_line.split("#", 1)[0].strip()
        if not token:
            continue
        records += 1
        try:
            network = ipaddress.ip_network(token, strict=False)
        except ValueError as exc:
            raise ServerGuardError(
                f"RU-zone line {line_number} is not valid CIDR: {token!r}"
            ) from exc
        if network.version != 4:
            raise ServerGuardError(
                f"RU-zone line {line_number} is IPv6; this Guard source contains IPv4 only"
            )
        networks.append(network)

    unique = set(networks)
    if records < minimum_records or len(unique) < minimum_records:
        raise ServerGuardError(
            f"RU-zone source is incomplete: {records} records / {len(unique)} unique; "
            f"at least {minimum_records} are required"
        )
    collapsed = tuple(ipaddress.collapse_addresses(unique))
    return ZoneSnapshot(
        path=str(zone_path),
        sha256=hashlib.sha256(raw).hexdigest(),
        raw_record_count=records,
        unique_network_count=len(unique),
        networks=collapsed,
    )


def load_ru_ipv6_zone(
    path: str | Path = DEFAULT_IPV6_ZONE_FILE,
    *,
    minimum_records: int = _MIN_ZONE_RECORDS,
) -> IPv6ZoneSnapshot:
    """Load a complete IPv6 RU-prefix snapshot used only by Server Xray Guard preflight."""
    zone_path = Path(path)
    for component in (zone_path, *zone_path.parents):
        if component.is_symlink():
            raise ServerGuardError(f"symlink in IPv6 RU-zone path: {component}")
    try:
        info = zone_path.stat()
        if not zone_path.is_file():
            raise ServerGuardError("IPv6 RU-zone source must be a regular file")
        if info.st_size <= 0 or info.st_size > _MAX_ZONE_BYTES:
            raise ServerGuardError("IPv6 RU-zone source is empty or exceeds 32 MiB")
        raw = zone_path.read_bytes()
    except OSError as exc:
        raise ServerGuardError(f"cannot read IPv6 RU-zone source {zone_path}: {exc}") from exc
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ServerGuardError("IPv6 RU-zone source is not UTF-8") from exc

    networks: list[ipaddress.IPv6Network] = []
    records = 0
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        token = raw_line.split("#", 1)[0].strip()
        if not token:
            continue
        records += 1
        try:
            network = ipaddress.ip_network(token, strict=False)
        except ValueError as exc:
            raise ServerGuardError(
                f"IPv6 RU-zone line {line_number} is not valid CIDR: {token!r}"
            ) from exc
        if network.version != 6:
            raise ServerGuardError(
                f"IPv6 RU-zone line {line_number} is IPv4; this source must contain IPv6 only"
            )
        networks.append(network)

    unique = set(networks)
    if records < minimum_records or len(unique) < minimum_records:
        raise ServerGuardError(
            f"IPv6 RU-zone source is incomplete: {records} records / {len(unique)} unique; "
            f"at least {minimum_records} are required"
        )
    collapsed = tuple(ipaddress.collapse_addresses(unique))
    return IPv6ZoneSnapshot(
        path=str(zone_path),
        sha256=hashlib.sha256(raw).hexdigest(),
        raw_record_count=records,
        unique_network_count=len(unique),
        networks=collapsed,
    )


def _default_resolver(domain: str) -> dns_preflight.DomainReport:
    return dns_preflight.lookup(domain)


def validate_allow_domains(
    domains: Iterable[str],
    zone: ZoneSnapshot,
    *,
    resolver: Callable[[str], Any] = _default_resolver,
    ipv6_zone: IPv6ZoneSnapshot | None = None,
) -> AllowResolution:
    """Validate ALLOW DNS answers and report any matches in RU prefix snapshots.

    IPv4 answers use ru.zone. AAAA answers require the separate ru6.zone source;
    without it, their location is unknown and the preflight remains fail-closed.
    RU-zone overlaps are warnings, because an explicit ALLOW route intentionally
    takes precedence over the later geoip:ru BLOCK rule.

    ``resolver`` returns either a DomainReport or a plain address iterable. An
    incomplete DomainReport is recorded as UNVERIFIED and is never a pass: the
    preview shows it and ``_require_verified_dns`` blocks the apply.
    """
    domain_list = tuple(domains)
    digest_rows: list[str] = []
    address_count = 0
    ipv4_count = 0
    ipv6_count = 0
    ru_zone_overlaps: list[tuple[str, str, str, str]] = []
    apex_without_addresses: list[str] = []
    apex_not_found: list[str] = []
    domain_diagnostics: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = []
    reports: list[dns_preflight.DomainReport] = []
    if resolver is _default_resolver:
        resolver = dns_preflight.lookup_many(domain_list, _default_resolver).__getitem__
    for domain in domain_list:
        report = None
        try:
            raw_answer = resolver(domain)
            if isinstance(raw_answer, dns_preflight.DomainReport):
                report = raw_answer
                reports.append(report)
                raw_answer = report.ipv4 + report.ipv6
            answers = sorted(set(raw_answer))
            if report is not None and report.status == dns_preflight.NXDOMAIN:
                raise ServerGuardDNSNameNotFound(domain)
        except ServerGuardDNSNameNotFound:
            apex_not_found.append(domain)
            domain_diagnostics.append((domain, "NAME_NOT_FOUND", (), ()))
            digest_rows.append(f"{domain} <EAI_NONAME>")
            continue
        incomplete = report is not None and not report.complete
        if not answers and incomplete:
            domain_diagnostics.append((domain, "UNVERIFIED", (), ()))
            digest_rows.append(f"{domain} <UNVERIFIED>")
            continue
        if not answers:
            apex_without_addresses.append(domain)
            domain_diagnostics.append((domain, "NO_ADDRESS", (), ()))
            digest_rows.append(f"{domain} <NO_A_AAAA>")
            continue
        resolved_addresses: list[str] = []
        domain_overlap_addresses: list[str] = []
        for raw_address in answers:
            normalized_address = dns_preflight._normalize_address(str(raw_address))
            if normalized_address is None:
                raise ServerGuardError(
                    f"DNS resolver returned an unusable address for {domain}: {raw_address!r}"
                )
            address = ipaddress.ip_address(normalized_address)
            resolved_addresses.append(str(address))
            if address.version == 6:
                if ipv6_zone is None:
                    raise ServerGuardError(
                        f"ALLOW domain {domain} has AAAA address {address}; "
                        f"IPv6 RU-zone data is required at {DEFAULT_IPV6_ZONE_FILE} "
                        "or pass --ru-zone-ipv6"
                    )
                overlaps = [network for network in ipv6_zone.networks if address in network]
                if overlaps:
                    ru_zone_overlaps.append((domain, str(address), str(overlaps[0]), "IPv6"))
                    domain_overlap_addresses.append(str(address))
                ipv6_count += 1
            else:
                overlaps = [network for network in zone.networks if address in network]
                if overlaps:
                    ru_zone_overlaps.append((domain, str(address), str(overlaps[0]), "IPv4"))
                    domain_overlap_addresses.append(str(address))
                ipv4_count += 1
            address_count += 1
            digest_rows.append(f"{domain} {address}")
        if incomplete:
            digest_rows.append(f"{domain} <UNVERIFIED>")
        domain_diagnostics.append((
            domain,
            "UNVERIFIED" if incomplete else "RESOLVES",
            tuple(resolved_addresses),
            tuple(domain_overlap_addresses),
        ))
    digest_rows.sort()
    canonical = ("\n".join(digest_rows) + "\n").encode("utf-8")
    return AllowResolution(
        domain_count=len(domain_list),
        address_count=address_count,
        ipv4_address_count=ipv4_count,
        ipv6_address_count=ipv6_count,
        ipv6_zone_sha256=ipv6_zone.sha256 if ipv6_zone is not None and ipv6_count else None,
        dns_sha256=hashlib.sha256(canonical).hexdigest(),
        ru_zone_overlaps=tuple(ru_zone_overlaps),
        apex_without_addresses=tuple(apex_without_addresses),
        apex_not_found=tuple(apex_not_found),
        domain_diagnostics=tuple(domain_diagnostics),
        dns_reports=tuple(reports),
    )


def _dns_result(dns: AllowResolution) -> str:
    if any(not report.complete for report in dns.dns_reports):
        return "unverified"
    if dns.domain_count and dns.address_count == 0:
        return "unverified"
    if dns.ru_zone_overlaps or dns.apex_without_addresses or dns.apex_not_found:
        return "passed_with_warnings"
    return "passed"


def _require_verified_dns(dns: AllowResolution) -> None:
    """Incomplete DNS evidence or an all-negative ALLOW set never authorizes a Panel change."""
    domains = [report.domain for report in dns.dns_reports if not report.complete]
    if domains:
        raise ServerGuardError(_operator_text(
            "DNS check is UNVERIFIED, Server Guard apply is blocked: ",
            "DNS-проверка UNVERIFIED, применение Server Guard заблокировано: ",
        ) + ", ".join(domains))
    if dns.domain_count and dns.address_count == 0:
        raise ServerGuardError(_operator_text(
            "DNS check is UNVERIFIED: no ALLOW domain produced a usable A/AAAA address; Server Guard apply is blocked.",
            "DNS-проверка UNVERIFIED: ни один домен ALLOW не вернул пригодный A/AAAA-адрес; применение Server Guard заблокировано.",
        ))


def _dns_report_fields(dns: AllowResolution) -> dict[str, Any]:
    if not dns.dns_reports:
        return {}
    counts = dict.fromkeys(("RESOLVED", "NXDOMAIN", "NODATA", "UNVERIFIED"), 0)
    rows = []
    for report in dns.dns_reports:
        counts[report.status] += 1
        overlaps = [item for item in dns.ru_zone_overlaps if item[0] == report.domain]
        rows.append({
            "domain": report.domain,
            "a_status": report.a_status,
            "aaaa_status": report.aaaa_status,
            "resolver_results": [item.as_dict() for item in report.resolver_results],
            "ipv4_addresses": list(report.ipv4),
            "ipv6_addresses": list(report.ipv6),
            "ipv4_overlaps": [item[1] for item in overlaps if item[3] == "IPv4"],
            "ipv6_overlaps": [item[1] for item in overlaps if item[3] == "IPv6"],
            "final_status": report.status,
            "complete": report.complete,
        })
    warnings = [
        {
            "domain": report.domain,
            "status": report.status,
            "a_status": report.a_status,
            "aaaa_status": report.aaaa_status,
        }
        for report in dns.dns_reports
        if report.status in (dns_preflight.NODATA, dns_preflight.NXDOMAIN)
    ]
    return {
        "complete": not counts["UNVERIFIED"] and bool(dns.address_count),
        "no_usable_addresses": bool(dns.domain_count and dns.address_count == 0),
        "status_counts": counts,
        "unverified_domains": [r.domain for r in dns.dns_reports if not r.complete],
        "dns_warnings": warnings,
        "domain_reports": rows,
    }


def _manual_allow_routing_policy() -> dict[str, Any]:
    """Describe the generated ALLOW priority without claiming a live profile check."""
    return {
        "priority": 1,
        "rule_position": "routing.rules[0]",
        "outbound_tag": "DIRECT",
        "matcher": "domain suffix",
        "precedes": ["RU domain BLOCK", "geoip:ru BLOCK", "preserved profile rules"],
        "scope": "each listed apex and all matching subdomains",
        "live_profile_verified": False,
        "note": "This is the generated Server Guard policy; inspect/preview the selected Config Profile separately to verify deployed state.",
    }


def _manual_allow_diagnostic_rows(dns: AllowResolution) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for domain, dns_status, addresses, overlap_addresses in dns.domain_diagnostics:
        if dns_status == "UNVERIFIED" and overlap_addresses:
            zone_status = "OVERLAP"
        elif dns_status != "RESOLVES":
            zone_status = "NOT_CHECKED"
        else:
            zone_status = "OVERLAP" if overlap_addresses else "NO_OVERLAP"
        rows.append({
            "domain": domain,
            "source": "manual allow_domains",
            "routing": {
                "priority": 1,
                "rule_position": "routing.rules[0]",
                "outbound_tag": "DIRECT",
                "matcher": "domain suffix",
            },
            "dns": {
                "status": dns_status,
                "addresses": list(addresses),
            },
            "ru_zone": {
                "status": zone_status,
                "overlap_addresses": list(overlap_addresses),
            },
        })
    return rows


def inspect_manual_allowlist(
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    zone_path: str | Path = DEFAULT_ZONE_FILE,
    ipv6_zone_path: str | Path = DEFAULT_IPV6_ZONE_FILE,
    *,
    resolver: Callable[[str], Any] = _default_resolver,
) -> dict[str, Any]:
    """Inspect every manually curated ALLOW entry without contacting Panel or changing state."""
    source = load_guard_source(source_path)
    zone = load_ru_zone(zone_path)
    ipv6_path = Path(ipv6_zone_path)
    if ipv6_path.is_symlink():
        raise ServerGuardError(f"symlink in IPv6 RU-zone path: {ipv6_path}")
    ipv6_zone = load_ru_ipv6_zone(ipv6_path) if ipv6_path.exists() else None
    dns = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=resolver,
        ipv6_zone=ipv6_zone,
    )
    return {
        "mode": "READ_ONLY_SERVER_GUARD_ALLOWLIST",
        "source_file": str(Path(source_path)),
        "source_sha256": source.source_sha256,
        "manual_allow_count": len(source.allow_domains),
        "manual_allow_routing_policy": _manual_allow_routing_policy(),
        "allow_dns_preflight": {
            "result": _dns_result(dns),
            **_dns_report_fields(dns),
            "domains": dns.domain_count,
            "addresses": dns.address_count,
            "ipv4_addresses": dns.ipv4_address_count,
            "ipv6_addresses": dns.ipv6_address_count,
            "ru_zone_sha256": zone.sha256,
            "ru_ipv6_zone_sha256": ipv6_zone.sha256 if ipv6_zone is not None else None,
            "manual_allow_diagnostics": _manual_allow_diagnostic_rows(dns),
            "manual_allow_ru_overlaps": [
                {"domain": domain, "address": address, "network": network, "family": family}
                for domain, address, network, family in dns.ru_zone_overlaps
            ],
            "apex_without_addresses": list(dns.apex_without_addresses),
            "apex_not_found": list(dns.apex_not_found),
        },
        "live_config_profile_inspected": False,
        "panel_changed": False,
        "firewall_changed": False,
    }


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ServerGuardError(f"Config Profile config is not JSON serializable: {exc}") from exc


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _rule_domains(rule: dict[str, Any]) -> set[str]:
    value = rule.get("domain", [])
    return set(value) if isinstance(value, list) and all(isinstance(item, str) for item in value) else set()


def _rule_ips(rule: dict[str, Any]) -> set[str]:
    value = rule.get("ip", [])
    return set(value) if isinstance(value, list) and all(isinstance(item, str) for item in value) else set()


def is_legacy_or_managed_guard_rule(rule: dict[str, Any], source: GuardSource) -> bool:
    """Remove only exact source-generated signatures from old/new generations."""
    if set(rule) not in (
        {"type", "domain", "outboundTag"},
        {"type", "ip", "outboundTag"},
    ):
        return False
    if rule.get("type") != "field":
        return False
    outbound = rule.get("outboundTag")
    domains = _rule_domains(rule)
    ips = _rule_ips(rule)

    allow_sets = (
        set(source.allow_domains),
        set(source.base_allow_domains),
        {"domain:" + item for item in source.allow_domains},
        {"domain:" + item for item in source.base_allow_domains},
    )
    if outbound == "DIRECT" and domains in allow_sets:
        return True
    if outbound == "BLOCK" and domains == set(source.ru_domain_rules):
        return True
    if outbound == "BLOCK" and ips == set(source.block_ip_tags):
        return True
    return False


def build_xray_guard_config(
    config: dict[str, Any],
    source: GuardSource,
) -> dict[str, Any]:
    """Build RU allow/block rules while preserving every unowned Config Profile rule."""
    if not isinstance(config, dict):
        raise ServerGuardError("Config Profile config must be an object")
    result = copy.deepcopy(config)
    outbounds = result.get("outbounds")
    if not isinstance(outbounds, list):
        raise ServerGuardError("Config Profile has no outbounds array")
    tags: dict[str, dict[str, Any]] = {}
    for index, outbound in enumerate(outbounds):
        if not isinstance(outbound, dict):
            raise ServerGuardError(f"Config Profile outbounds[{index}] is not an object")
        tag = outbound.get("tag")
        if not isinstance(tag, str) or not tag:
            raise ServerGuardError(f"Config Profile outbounds[{index}] has no tag")
        if tag in tags:
            raise ServerGuardError(f"Config Profile has duplicate outbound tag {tag!r}")
        tags[tag] = outbound
    if "DIRECT" not in tags or tags["DIRECT"].get("protocol") != "freedom":
        raise ServerGuardError("Config Profile must contain DIRECT outbound with protocol freedom")
    if "BLOCK" not in tags or tags["BLOCK"].get("protocol") != "blackhole":
        raise ServerGuardError("Config Profile must contain BLOCK outbound with protocol blackhole")

    routing = result.setdefault("routing", {})
    if not isinstance(routing, dict):
        raise ServerGuardError("Config Profile routing must be an object")
    original_rules = routing.setdefault("rules", [])
    if not isinstance(original_rules, list):
        raise ServerGuardError("Config Profile routing.rules must be an array")
    kept: list[dict[str, Any]] = []
    for index, rule in enumerate(original_rules):
        if not isinstance(rule, dict):
            raise ServerGuardError(f"Config Profile routing.rules[{index}] is not an object")
        if not is_legacy_or_managed_guard_rule(rule, source):
            kept.append(copy.deepcopy(rule))

    allow_rule = {
        "type": "field",
        "domain": ["domain:" + domain for domain in source.allow_domains],
        "outboundTag": "DIRECT",
    }
    domain_block_rule = {
        "type": "field",
        "domain": list(source.ru_domain_rules),
        "outboundTag": "BLOCK",
    }
    ip_block_rule = {
        "type": "field",
        "ip": list(source.block_ip_tags),
        "outboundTag": "BLOCK",
    }
    routing["rules"] = [allow_rule, domain_block_rule, ip_block_rule] + kept
    result["routing"] = routing
    return result


_api_call = remnawave_api.dispatch_api_call


def _load_panel_credentials(
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    panel = remnawave_api.get_managed_config(state_file, api_call_fn=api_call_fn)
    if not isinstance(panel, dict) or not panel.get("token"):
        raise ServerGuardAPIError(
            "shared Remnawave API credentials are not configured; configure them from Manage server first"
        )
    return panel


def _validate_profile_name(value: str) -> str:
    """Validate an exact profile name or UUID selector without normalization."""
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ServerGuardAPIError("Config Profile selector must be an exact non-empty string")
    if _UUID_RE.fullmatch(value):
        if str(uuidlib.UUID(value)) != value.lower():
            raise ServerGuardAPIError("Config Profile UUID selector is not canonical")
    return value


def list_server_guard_profiles(
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    *,
    api_call_fn: Callable | None = None,
) -> list[dict[str, str]]:
    """Return a validated, read-only Config Profile list for numbered selection."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    response = _api_call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn)
    raw_profiles = response.get("configProfiles") if isinstance(response, dict) else None
    if not isinstance(raw_profiles, list):
        raise ServerGuardAPIError(
            "Panel Config Profile list response is incompatible; expected response.configProfiles"
        )

    profiles: list[dict[str, str]] = []
    seen_uuids: set[str] = set()
    for index, item in enumerate(raw_profiles):
        if not isinstance(item, dict):
            raise ServerGuardAPIError(
                f"Panel Config Profile list item {index} is not an object"
            )
        name = item.get("name")
        raw_uuid = item.get("uuid")
        if (
            not isinstance(name, str)
            or not name.strip()
            or name != name.strip()
            or any(ord(character) < 32 or ord(character) == 127 for character in name)
        ):
            raise ServerGuardAPIError(
                f"Panel Config Profile list item {index} has an invalid name"
            )
        if not isinstance(raw_uuid, str) or not _UUID_RE.fullmatch(raw_uuid):
            raise ServerGuardAPIError(
                f"Panel Config Profile list item {index} has an invalid UUID"
            )
        profile_uuid = str(uuidlib.UUID(raw_uuid))
        if profile_uuid != raw_uuid.lower():
            raise ServerGuardAPIError(
                f"Panel Config Profile list item {index} has a non-canonical UUID"
            )
        if profile_uuid in seen_uuids:
            raise ServerGuardAPIError(
                f"Panel Config Profile list contains duplicate UUID {profile_uuid}"
            )
        seen_uuids.add(profile_uuid)
        profiles.append({"name": name, "uuid": profile_uuid})
    return profiles


def select_server_guard_profile(
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    *,
    api_call_fn: Callable | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> dict[str, str] | None:
    """Select an exact Config Profile by number; UUID remains its stable identity."""
    profiles = list_server_guard_profiles(state_file, api_call_fn=api_call_fn)
    if not profiles:
        output_fn(_operator_text(
            "No Config Profiles were returned by Remnawave.",
            "Remnawave не вернул ни одного Config Profile.",
        ))
        return None

    output_fn(_operator_text("CONFIG PROFILES", "ПРОФИЛИ CONFIG"))
    for index, profile in enumerate(profiles, start=1):
        output_fn(f"  {index}. {profile['name']} [{profile['uuid']}]")
    try:
        selected = input_fn(_operator_text(
            "Select Config Profile number [0 to cancel]: ",
            "Выбери номер Config Profile [0 — отмена]: ",
        )).strip()
    except (EOFError, UnicodeDecodeError, KeyboardInterrupt):
        output_fn(_operator_text(
            "Config Profile selection cancelled: terminal input unavailable.",
            "Выбор Config Profile отменён: ввод терминала недоступен.",
        ))
        return None
    if selected == "0":
        return None
    maximum_digits = len(str(len(profiles)))
    if (
        not selected.isascii()
        or not selected.isdecimal()
        or len(selected) > maximum_digits
    ):
        raise ServerGuardAPIError("Invalid Config Profile selection")
    selected_index = int(selected)
    if not 1 <= selected_index <= len(profiles):
        raise ServerGuardAPIError("Invalid Config Profile selection")
    return profiles[selected_index - 1]


def _discover_profile(
    panel: dict[str, Any],
    profile_name: str,
    *,
    api_call_fn: Callable | None = None,
) -> tuple[str, str]:
    selector = _validate_profile_name(profile_name)
    selector_uuid = (
        str(uuidlib.UUID(selector)) if _UUID_RE.fullmatch(selector) else None
    )
    response = _api_call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn)
    if not isinstance(response, dict) or not isinstance(response.get("configProfiles"), list):
        raise ServerGuardAPIError(
            "Panel Config Profile list response is incompatible; expected response.configProfiles"
        )
    if selector_uuid is not None:
        matches = []
        for item in response["configProfiles"]:
            if not isinstance(item, dict):
                continue
            raw_candidate = item.get("uuid")
            if isinstance(raw_candidate, str) and _UUID_RE.fullmatch(raw_candidate):
                if str(uuidlib.UUID(raw_candidate)) == selector_uuid:
                    matches.append(item)
        selector_label = f"UUID {selector_uuid}"
    else:
        matches = [
            item for item in response["configProfiles"]
            if isinstance(item, dict) and item.get("name") == selector
        ]
        selector_label = f"name {selector!r}"
    if len(matches) != 1:
        raise ServerGuardAPIError(
            f"Config Profile {selector_label} matched {len(matches)} profiles; expected exactly one"
        )
    selected = matches[0]
    raw_uuid = selected.get("uuid")
    if not isinstance(raw_uuid, str) or not _UUID_RE.fullmatch(raw_uuid):
        raise ServerGuardAPIError("Panel returned an invalid Config Profile UUID")
    canonical_uuid = str(uuidlib.UUID(raw_uuid))
    if canonical_uuid != raw_uuid.lower():
        raise ServerGuardAPIError("Panel returned a non-canonical Config Profile UUID")
    if selector_uuid is not None and canonical_uuid != selector_uuid:
        raise ServerGuardAPIError("Panel returned a different Config Profile UUID")
    name = selected.get("name")
    if (
        not isinstance(name, str)
        or not name.strip()
        or name != name.strip()
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
    ):
        raise ServerGuardAPIError("Panel returned an invalid Config Profile name")
    return canonical_uuid, name


def _get_profile(
    panel: dict[str, Any],
    profile_uuid: str,
    profile_name: str,
    *,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    result = _api_call(
        panel,
        "GET",
        PROFILE_BY_UUID_PATH + profile_uuid,
        api_call_fn=api_call_fn,
    )
    if not isinstance(result, dict):
        raise ServerGuardAPIError("Panel returned an invalid Config Profile object")
    if result.get("uuid") != profile_uuid or result.get("name") != profile_name:
        raise ServerGuardAPIError("Config Profile UUID/name changed after discovery")
    if not isinstance(result.get("config"), dict):
        raise ServerGuardAPIError("Config Profile has no config object")
    return result




def _routing_references_for_outbound(
    config: dict[str, Any],
    outbound_tag: str,
) -> dict[str, int]:
    """Count direct routing references and balancer references resolving to an outbound."""
    routing = config.get("routing", {})
    if not isinstance(routing, dict):
        raise ServerGuardError("Config Profile routing must be an object")

    rules = routing.get("rules", [])
    if not isinstance(rules, list):
        raise ServerGuardError("Config Profile routing.rules must be an array")

    # Xray evaluates the first matching rule. A universal catch-all therefore
    # shadows any later direct/balancer references. A configured routing script
    # takes over rule selection, so static rule references cannot be trusted.
    match_fields = {
        "domain", "ip", "port", "sourcePort", "localPort", "user",
        "inboundTag", "protocol", "attrs", "process", "localIP",
        "sourceIP", "vlessRoute", "sourceGeoIP", "geoip",
        "networkInterface",
    }

    def is_universal_catch_all(rule: Any) -> bool:
        return (
            isinstance(rule, dict)
            and rule.get("type", "field") == "field"
            and all(rule.get(key) in (None, [], "", {}) for key in match_fields)
            and rule.get("network") in (
                None, "", [], "tcp,udp", "udp,tcp", ["tcp", "udp"], ["udp", "tcp"]
            )
        )

    catch_all_index = next(
        (index for index, rule in enumerate(rules) if is_universal_catch_all(rule)),
        None,
    )
    script_managed = routing.get("script") not in (None, "")
    reachable_rules = (
        [] if script_managed
        else rules if catch_all_index is None
        else rules[:catch_all_index + 1]
    )
    direct_references = sum(
        1 for rule in reachable_rules
        if isinstance(rule, dict) and rule.get("outboundTag") == outbound_tag
    )

    balancers = routing.get("balancers", [])
    if not isinstance(balancers, list):
        raise ServerGuardError("Config Profile routing.balancers must be an array")
    matching_balancer_tags: set[str] = set()
    for index, balancer in enumerate(balancers):
        if not isinstance(balancer, dict):
            raise ServerGuardError(f"Config Profile routing.balancers[{index}] must be an object")
        balancer_tag = balancer.get("tag")
        selector = balancer.get("selector", [])
        if not isinstance(selector, list) or any(not isinstance(item, str) for item in selector):
            raise ServerGuardError(
                f"Config Profile routing.balancers[{index}].selector must be an array of strings"
            )
        if (
            isinstance(balancer_tag, str)
            and balancer_tag
            and any(outbound_tag == prefix or outbound_tag.startswith(prefix) for prefix in selector)
        ):
            matching_balancer_tags.add(balancer_tag)

    balancer_references = sum(
        1 for rule in reachable_rules
        if isinstance(rule, dict)
        and not rule.get("outboundTag")
        and rule.get("balancerTag") in matching_balancer_tags
    )

    # Xray sends unmatched traffic through the first outbound by default.
    # This applies only without a routing script or an earlier universal rule.
    first_outbound_tag = None
    outbounds = config.get("outbounds", [])
    if isinstance(outbounds, list) and outbounds and isinstance(outbounds[0], dict):
        first_outbound_tag = outbounds[0].get("tag")
    default_references = int(
        not script_managed
        and catch_all_index is None
        and first_outbound_tag == outbound_tag
    )
    return {
        "outbound_tag": direct_references,
        "balancer_tag": balancer_references,
        "default_outbound": default_references,
        "total": direct_references + balancer_references + default_references,
    }


def inspect_server_xray_config(config: dict[str, Any]) -> dict[str, Any]:
    """Describe server-node outbounds without expecting a client-side proxy tag."""
    if not isinstance(config, dict):
        raise ServerGuardError("Config Profile config must be an object")
    outbounds = config.get("outbounds")
    if not isinstance(outbounds, list):
        raise ServerGuardError("Config Profile has no outbounds array")

    entries: list[dict[str, Any]] = []
    tags: dict[str, dict[str, Any]] = {}
    non_egress_protocols = {"freedom", "blackhole", "dns", "dokodemo-door"}
    for index, outbound in enumerate(outbounds):
        if not isinstance(outbound, dict):
            raise ServerGuardError(f"Config Profile outbounds[{index}] is not an object")
        tag = outbound.get("tag")
        if not isinstance(tag, str) or not tag:
            raise ServerGuardError(f"Config Profile outbounds[{index}] has no non-empty tag")
        if tag in tags:
            raise ServerGuardError(f"Config Profile has duplicate outbound tag {tag!r}")
        tags[tag] = outbound
        protocol = outbound.get("protocol")
        entries.append({
            "tag": tag,
            "protocol": protocol if isinstance(protocol, str) else None,
        })

    def required_outbound(tag: str, protocol: str) -> dict[str, Any]:
        outbound = tags.get(tag)
        actual = outbound.get("protocol") if outbound else None
        return {
            "tag": tag,
            "expected_protocol": protocol,
            "present": outbound is not None,
            "protocol": actual,
            "valid": outbound is not None and actual == protocol,
        }

    candidates = [
        item for item in entries
        if isinstance(item["protocol"], str)
        and item["protocol"] not in non_egress_protocols
        and item["tag"] not in {"DIRECT", "BLOCK", "direct", "block", "direct-out", "block-out"}
    ]
    for item in candidates:
        item["routing_references"] = _routing_references_for_outbound(
            config, item["tag"]
        )
    return {
        "role": "SERVER_NODE_CONFIG_PROFILE",
        "proxy_tag_required": False,
        "required_outbounds": {
            "DIRECT": required_outbound("DIRECT", "freedom"),
            "BLOCK": required_outbound("BLOCK", "blackhole"),
        },
        "outbounds": entries,
        "vps_a_egress": {
            "status": "NOT_SELECTED" if candidates else "NOT_FOUND",
            "selected_tag": None,
            "candidates": candidates,
            "suggested_tags": [
                item["tag"] for item in candidates
                if re.search(r"vps[-_ ]?a(?:$|[-_ ])", item["tag"], re.IGNORECASE)
            ],
            "routing_rule_references": None,
        },
    }


def _attach_vps_a_selection(
    report: dict[str, Any],
    *,
    profile_uuid: str,
    profile_name: str,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
) -> dict[str, Any]:
    selection = load_server_profile_selector(selector_file)
    if selection is None:
        return report
    result = copy.deepcopy(report)
    egress = result["vps_a_egress"]
    if (
        selection["profile_uuid"] != profile_uuid
        or selection["profile_name"] != profile_name
    ):
        egress["status"] = "PROFILE_MISMATCH"
        egress["selection_profile"] = {
            "name": selection["profile_name"],
            "uuid": selection["profile_uuid"],
        }
        return result

    selected_tag = selection["vps_a_outbound_tag"]
    candidates = {item["tag"]: item for item in egress["candidates"]}
    selected = candidates.get(selected_tag)
    if selected is None:
        egress["status"] = "SELECTED_OUTBOUND_UNAVAILABLE"
        egress["selected_tag"] = selected_tag
        return result

    references = selected.get("routing_references", {"total": 0})
    egress["status"] = "PASS" if references["total"] > 0 else "OUTBOUND_NOT_REFERENCED"
    egress["selected_tag"] = selected_tag
    egress["selected_protocol"] = selected["protocol"]
    egress["routing_rule_references"] = references
    return result


def load_server_profile_selector(
    path: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
) -> dict[str, str] | None:
    """Load the operator-confirmed VPS-A outbound selector from private local state."""
    target = Path(path)
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in Config Profile selector path: {component}")
    if not target.exists():
        return None
    try:
        info = target.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ServerGuardAPIError("Config Profile selector must be a regular file")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise ServerGuardAPIError("Config Profile selector must have mode 0600")
        if stat.S_IMODE(target.parent.stat().st_mode) & 0o077:
            raise ServerGuardAPIError("Config Profile selector directory must be private (0700)")
        document = json.loads(target.read_text(encoding="utf-8"))
    except ServerGuardAPIError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ServerGuardAPIError(f"cannot read Config Profile selector {target}: {exc}") from exc
    if not isinstance(document, dict) or set(document) != {
        "schema_version", "profile_uuid", "profile_name", "vps_a_outbound_tag"
    }:
        raise ServerGuardAPIError("Config Profile selector has unknown or missing keys")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise ServerGuardAPIError("unsupported Config Profile selector schema_version")
    profile_uuid = document["profile_uuid"]
    if not isinstance(profile_uuid, str) or not _UUID_RE.fullmatch(profile_uuid):
        raise ServerGuardAPIError("Config Profile selector has an invalid profile UUID")
    if str(uuidlib.UUID(profile_uuid)) != profile_uuid.lower():
        raise ServerGuardAPIError("Config Profile selector UUID is not canonical")
    profile_name = document["profile_name"]
    tag = document["vps_a_outbound_tag"]
    if not isinstance(profile_name, str) or not profile_name.strip() or profile_name != profile_name.strip():
        raise ServerGuardAPIError("Config Profile selector has an invalid profile name")
    if not isinstance(tag, str) or not tag.strip() or tag != tag.strip():
        raise ServerGuardAPIError("Config Profile selector has an invalid VPS-A outbound tag")
    return {
        "profile_uuid": profile_uuid.lower(),
        "profile_name": profile_name,
        "vps_a_outbound_tag": tag,
    }


def _write_server_profile_selector(
    path: str | Path,
    *,
    profile_uuid: str,
    profile_name: str,
    vps_a_outbound_tag: str,
) -> None:
    target = Path(path)
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in Config Profile selector path: {component}")
    parent = target.parent
    try:
        durable_fs.ensure_directory(parent, 0o700)
        os.chmod(parent, 0o700)
        if target.exists() and not target.is_file():
            raise ServerGuardAPIError("Config Profile selector destination is not a regular file")
        text = json.dumps({
            "schema_version": 1,
            "profile_uuid": profile_uuid,
            "profile_name": profile_name,
            "vps_a_outbound_tag": vps_a_outbound_tag,
        }, ensure_ascii=False, indent=2) + "\n"
        durable_fs.replace_bytes(target, text.encode("utf-8"))
    except ServerGuardAPIError:
        raise
    except OSError as exc:
        raise ServerGuardAPIError(f"cannot save Config Profile selector {target}: {exc}") from exc


def _server_profile_report(
    config: dict[str, Any],
    *,
    profile_uuid: str,
    profile_name: str,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
) -> dict[str, Any]:
    report = inspect_server_xray_config(config)
    return _attach_vps_a_selection(
        report,
        profile_uuid=profile_uuid,
        profile_name=profile_name,
        selector_file=selector_file,
    )


def inspect_server_xray_profile(
    profile_name: str,
    *,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
    loopback_host: str = "127.0.0.1",
    loopback_port: int = 1443,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Read-only inspection of a Node Config Profile, loopback inbound and VPS-A egress."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    profile_uuid, name = _discover_profile(
        panel,
        profile_name,
        api_call_fn=api_call_fn,
    )
    profile = _get_profile(
        panel,
        profile_uuid,
        name,
        api_call_fn=api_call_fn,
    )
    report = _server_profile_report(
        profile["config"],
        profile_uuid=profile_uuid,
        profile_name=name,
        selector_file=selector_file,
    )
    report["loopback_inbound"] = remnawave_config_inspector.inspect_profile(
        profile,
        loopback_host=loopback_host,
        loopback_port=loopback_port,
    )
    return {
        "mode": "READ_ONLY_SERVER_CONFIG_PROFILE",
        "profile": {"name": name, "uuid": profile_uuid},
        **report,
        "panel_changed": False,
    }

def select_vps_a_outbound(
    profile_name: str,
    *,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
    input_fn=input,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Let the operator identify which real server outbound connects to VPS-A."""
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    profile_uuid, name = _discover_profile(
        panel,
        profile_name,
        api_call_fn=api_call_fn,
    )
    profile = _get_profile(
        panel,
        profile_uuid,
        name,
        api_call_fn=api_call_fn,
    )
    report = inspect_server_xray_config(profile["config"])
    candidates = report["vps_a_egress"]["candidates"]
    if not candidates:
        raise ServerGuardAPIError(
            _operator_text(
                "Config Profile has no VLESS/VMess/Trojan/Shadowsocks/SOCKS/HTTP-style egress candidate. The server-side VPS-A outbound must exist before Extended+ can validate it.",
                "В Config Profile нет исходящего подключения типа VLESS/VMess/Trojan/Shadowsocks/SOCKS/HTTP. Для проверки Extended+ сначала требуется создать исходящий VPS-A на сервере."
            )
        )

    print(_operator_text(f"\nServer Config Profile: {name}", f"\nСерверный Config Profile: {name}"))
    print(_operator_text("Select the outbound that connects this server to VPS-A:", "Выбери outbound, который соединяет этот сервер с VPS-A:"))
    for index, item in enumerate(candidates, start=1):
        refs = item["routing_references"]
        print(
            f"  {index}. {item['tag']} ({item['protocol']}) "
            f"[direct rules: {refs['outbound_tag']}, balancer rules: {refs['balancer_tag']}, "
            f"default outbound: {refs['default_outbound']}]"
        )
    while True:
        raw = input_fn(_operator_text(f"VPS-A outbound number [1-{len(candidates)}]: ", f"Номер outbound для VPS-A [1-{len(candidates)}]: ")).strip()
        if raw.isdigit() and 1 <= int(raw) <= len(candidates):
            selected = candidates[int(raw) - 1]
            break
        print(_operator_text(f"Enter a number from 1 to {len(candidates)}.", f"Введи число от 1 до {len(candidates)}."))
    answer = input_fn(
        _operator_text(f"Confirm '{selected['tag']}' ({selected['protocol']}) connects to VPS-A. Type YES: ", f"Подтверди, что '{selected['tag']}' ({selected['protocol']}) соединяет сервер с VPS-A. Введи YES: ")
    ).strip()
    if answer != "YES":
        raise ServerGuardApplyCancelled(_operator_text("VPS-A outbound selection was not confirmed.", "Выбор outbound для VPS-A не подтверждён."))
    references = selected.get("routing_references", {"total": 0})
    if references["total"] == 0:
        raise ServerGuardAPIError(
            _operator_text(
                f"Selected outbound {selected['tag']!r} is not referenced by routing.rules directly or through a balancer; refusing to save it as VPS-A egress.",
                f"Выбранный outbound {selected['tag']!r} не используется в routing.rules напрямую или через balancer; сохранение его как VPS-A egress запрещено."
            )
        )

    _write_server_profile_selector(
        selector_file,
        profile_uuid=profile_uuid,
        profile_name=name,
        vps_a_outbound_tag=selected["tag"],
    )
    return {
        "mode": "SERVER_VPS_A_OUTBOUND_SELECTED",
        "profile": {"name": name, "uuid": profile_uuid},
        "vps_a_egress": {
            "status": (
                "PASS"
                if any(
                    isinstance(rule, dict) and rule.get("outboundTag") == selected["tag"]
                    for rule in profile["config"].get("routing", {}).get("rules", [])
                )
                else "OUTBOUND_NOT_REFERENCED"
            ),
            "selected_tag": selected["tag"],
            "selected_protocol": selected["protocol"],
            "routing_rule_references": references,
            "candidates": candidates,
        },
        "selector_file": str(Path(selector_file)),
        "selector_mode": "0600",
        "panel_changed": False,
    }


def build_guard_plan(
    panel: dict[str, Any],
    profile_name: str,
    zone_path: str | Path,
    *,
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
    ipv6_zone_path: str | Path = DEFAULT_IPV6_ZONE_FILE,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
    require_vps_a: bool = False,
    api_call_fn: Callable | None = None,
) -> GuardPlan:
    source = load_guard_source(source_path)
    zone = load_ru_zone(zone_path)
    ipv6_path = Path(ipv6_zone_path)
    if ipv6_path.is_symlink():
        raise ServerGuardError(f"symlink in IPv6 RU-zone path: {ipv6_path}")
    ipv6_zone = load_ru_ipv6_zone(ipv6_path) if ipv6_path.exists() else None
    dns = validate_allow_domains(
        source.allow_domains,
        zone,
        resolver=resolver,
        ipv6_zone=ipv6_zone,
    )
    profile_uuid, name = _discover_profile(
        panel,
        profile_name,
        api_call_fn=api_call_fn,
    )
    profile = _get_profile(
        panel,
        profile_uuid,
        name,
        api_call_fn=api_call_fn,
    )
    before = copy.deepcopy(profile["config"])
    server_egress = _server_profile_report(
        before,
        profile_uuid=profile_uuid,
        profile_name=name,
        selector_file=selector_file,
    )
    if require_vps_a and server_egress["vps_a_egress"]["status"] != "PASS":
        status = server_egress["vps_a_egress"]["status"]
        raise ServerGuardAPIError(
            f"VPS-A outbound validation is {status}. Select the real upstream outbound first: "
            f"python3 lib/routing/server_guard.py select-vps-a --profile-name {name!r}"
        )
    after = build_xray_guard_config(before, source)
    return GuardPlan(
        profile_uuid=profile_uuid,
        profile_name=name,
        before_config=before,
        after_config=after,
        before_sha256=_sha256(before),
        after_sha256=_sha256(after),
        source=source,
        zone=zone,
        ipv6_zone=ipv6_zone,
        allow_resolution=dns,
        server_egress=server_egress,
        require_vps_a=require_vps_a,
    )


def _write_private_backup(backup_dir: str | Path, plan: GuardPlan) -> Path:
    directory = Path(backup_dir)
    for component in (directory, *directory.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in backup path: {component}")
    try:
        durable_fs.ensure_directory(directory, 0o700)
        os.chmod(directory, 0o700)
    except OSError as exc:
        raise ServerGuardAPIError(f"cannot create Config Profile backup directory: {exc}") from exc
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"server-ru-guard-{timestamp}.json"
    suffix = 1
    while path.exists():
        path = directory / f"server-ru-guard-{timestamp}-{suffix}.json"
        suffix += 1
    document = {
        "schema_version": 1,
        "kind": "server-deployment-xray-ru-guard",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": {"uuid": plan.profile_uuid, "name": plan.profile_name},
        "before_config_sha256": plan.before_sha256,
        "after_config_sha256": plan.after_sha256,
        "config": plan.before_config,
        "source_sha256": plan.source.source_sha256,
        "ru_zone_sha256": plan.zone.sha256,
        "ru_ipv6_zone_sha256": plan.ipv6_zone.sha256 if plan.ipv6_zone is not None else None,
        "allow_dns_sha256": plan.allow_resolution.dns_sha256,
    }
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    durable_fs.replace_bytes(path, text.encode("utf-8"))
    return path



def _validate_private_backup_directory(directory: str | Path) -> Path:
    target = Path(directory)
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in Config Profile backup directory: {component}")
    if not target.exists():
        return target
    try:
        info = target.stat()
    except OSError as exc:
        raise ServerGuardAPIError(f"cannot inspect Config Profile backup directory {target}: {exc}") from exc
    if not stat.S_ISDIR(info.st_mode):
        raise ServerGuardAPIError(f"Config Profile backup path is not a directory: {target}")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise ServerGuardAPIError(
            f"Config Profile backup directory must be private (0700): {target}"
        )
    return target


def _load_private_server_guard_backup(
    backup_path: str | Path,
    *,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
) -> dict[str, Any]:
    directory = _validate_private_backup_directory(backup_dir)
    if not directory.is_dir():
        raise ServerGuardAPIError(f"Config Profile backup directory does not exist: {directory}")
    supplied = Path(backup_path)
    if not supplied.is_absolute():
        supplied = directory / supplied
    directory_abs = Path(os.path.abspath(directory))
    target = Path(os.path.abspath(supplied))
    if target.parent != directory_abs:
        raise ServerGuardAPIError(
            "Config Profile backup must be a direct child of the configured backup directory"
        )
    for component in (target, *target.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in Config Profile backup path: {component}")
    if not _BACKUP_FILENAME_RE.fullmatch(target.name):
        raise ServerGuardAPIError(
            "backup filename is not a recognized server-ru-guard backup"
        )
    try:
        info = target.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ServerGuardAPIError("Config Profile backup must be a regular file")
        if info.st_size <= 0 or info.st_size > _MAX_PROFILE_BACKUP_BYTES:
            raise ServerGuardAPIError("Config Profile backup is empty or exceeds 64 MiB")
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise ServerGuardAPIError("Config Profile backup must have mode 0600")
        document = json.loads(target.read_text(encoding="utf-8"))
    except ServerGuardAPIError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ServerGuardAPIError(f"cannot read Config Profile backup {target}: {exc}") from exc

    required_keys = {
        "schema_version",
        "kind",
        "created_at",
        "profile",
        "before_config_sha256",
        "after_config_sha256",
        "config",
        "source_sha256",
        "ru_zone_sha256",
        "allow_dns_sha256",
    }
    optional_keys = {"ru_ipv6_zone_sha256"}
    if (
        not isinstance(document, dict)
        or not required_keys.issubset(document)
        or set(document) - required_keys - optional_keys
    ):
        raise ServerGuardAPIError("Config Profile backup has unknown or missing fields")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise ServerGuardAPIError("unsupported Config Profile backup schema_version")
    if document["kind"] != "server-deployment-xray-ru-guard":
        raise ServerGuardAPIError("backup is not a Server Deployment Xray RU Guard backup")
    profile = document["profile"]
    if not isinstance(profile, dict) or set(profile) != {"uuid", "name"}:
        raise ServerGuardAPIError("Config Profile backup has invalid profile metadata")
    profile_uuid = profile["uuid"]
    if not isinstance(profile_uuid, str) or not _UUID_RE.fullmatch(profile_uuid):
        raise ServerGuardAPIError("Config Profile backup contains an invalid profile UUID")
    if str(uuidlib.UUID(profile_uuid)) != profile_uuid.lower():
        raise ServerGuardAPIError("Config Profile backup UUID is not canonical")
    profile_name = _validate_profile_name(profile["name"])
    config = document["config"]
    if not isinstance(config, dict):
        raise ServerGuardAPIError("Config Profile backup config must be an object")
    for field in (
        "before_config_sha256",
        "after_config_sha256",
        "source_sha256",
        "ru_zone_sha256",
        "allow_dns_sha256",
    ):
        value = document[field]
        if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            raise ServerGuardAPIError(f"Config Profile backup has invalid {field}")
    if "ru_ipv6_zone_sha256" in document:
        value = document["ru_ipv6_zone_sha256"]
        if value is not None and (
            not isinstance(value, str) or not _SHA256_RE.fullmatch(value)
        ):
            raise ServerGuardAPIError("Config Profile backup has invalid ru_ipv6_zone_sha256")
    if _sha256(config) != document["before_config_sha256"]:
        raise ServerGuardAPIError("Config Profile backup config checksum does not match its contents")
    created_at = document["created_at"]
    if not isinstance(created_at, str):
        raise ServerGuardAPIError("Config Profile backup created_at must be a timestamp")
    try:
        parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServerGuardAPIError("Config Profile backup created_at is invalid") from exc
    if parsed_created_at.tzinfo is None:
        raise ServerGuardAPIError("Config Profile backup created_at must include a timezone")
    return {
        **document,
        "profile": {"uuid": profile_uuid.lower(), "name": profile_name},
        "_path": str(target),
        "_created_at_sort": parsed_created_at.timestamp(),
    }


def list_server_guard_backups(
    profile_name: str | None = None,
    *,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
) -> dict[str, Any]:
    """List validated private Xray Server Guard backups without contacting the Panel."""
    directory = _validate_private_backup_directory(backup_dir)
    if not directory.exists():
        return {
            "mode": "READ_ONLY_SERVER_GUARD_BACKUPS",
            "backup_directory": str(directory),
            "backups": [],
            "panel_changed": False,
        }
    profile_selector_uuid = None
    if profile_name is not None:
        profile_name = _validate_profile_name(profile_name)
        if _UUID_RE.fullmatch(profile_name):
            profile_selector_uuid = str(uuidlib.UUID(profile_name))
    backups: list[dict[str, Any]] = []
    for candidate in directory.glob("server-ru-guard-*.json"):
        if not _BACKUP_FILENAME_RE.fullmatch(candidate.name):
            continue
        document = _load_private_server_guard_backup(candidate, backup_dir=directory)
        if profile_name is not None:
            if profile_selector_uuid is not None:
                if document["profile"]["uuid"] != profile_selector_uuid:
                    continue
            elif document["profile"]["name"] != profile_name:
                continue
        backups.append({
            "path": document["_path"],
            "created_at": document["created_at"],
            "profile": document["profile"],
            "before_config_sha256": document["before_config_sha256"],
            "after_config_sha256": document["after_config_sha256"],
        })
    backups.sort(key=lambda item: (item["created_at"], item["path"]), reverse=True)
    return {
        "mode": "READ_ONLY_SERVER_GUARD_BACKUPS",
        "backup_directory": str(directory),
        "backups": backups,
        "panel_changed": False,
    }


def _select_server_guard_backup(
    profile_uuid: str,
    profile_name: str,
    *,
    backup_path: str | Path | None,
    backup_dir: str | Path,
) -> dict[str, Any]:
    if backup_path is not None:
        selected = _load_private_server_guard_backup(backup_path, backup_dir=backup_dir)
    else:
        listing = list_server_guard_backups(profile_name, backup_dir=backup_dir)
        candidates = [
            item for item in listing["backups"]
            if item["profile"]["uuid"] == profile_uuid
        ]
        if not candidates:
            raise ServerGuardAPIError(
                f"no saved Xray Server Guard backup exists for Config Profile {profile_name!r}"
            )
        selected = _load_private_server_guard_backup(
            candidates[0]["path"],
            backup_dir=backup_dir,
        )
    if (
        selected["profile"]["uuid"] != profile_uuid
        or selected["profile"]["name"] != profile_name
    ):
        raise ServerGuardAPIError(
            "selected backup belongs to a different Config Profile; refusing cross-profile restore"
        )
    return selected


def _prepare_server_guard_rollback(
    profile_name: str,
    *,
    backup_path: str | Path | None,
    state_file: str | Path,
    backup_dir: str | Path,
    api_call_fn: Callable | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    profile_uuid, name = _discover_profile(
        panel,
        profile_name,
        api_call_fn=api_call_fn,
    )
    backup = _select_server_guard_backup(
        profile_uuid,
        name,
        backup_path=backup_path,
        backup_dir=backup_dir,
    )
    profile = _get_profile(
        panel,
        profile_uuid,
        name,
        api_call_fn=api_call_fn,
    )
    current_sha256 = _sha256(profile["config"])
    if current_sha256 == backup["before_config_sha256"]:
        state = "ALREADY_RESTORED"
    elif current_sha256 == backup["after_config_sha256"]:
        state = "READY_TO_ROLLBACK"
    else:
        raise ServerGuardAPIError(
            "current Config Profile does not match the saved post-Guard checksum; "
            "it may contain later operator changes, so rollback was refused"
        )
    return panel, backup, profile, state


def preview_server_ru_guard_rollback(
    profile_name: str,
    *,
    backup_path: str | Path | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Preview restoring a Config Profile from its exact pre-Guard backup."""
    _panel, backup, profile, state = _prepare_server_guard_rollback(
        profile_name,
        backup_path=backup_path,
        state_file=state_file,
        backup_dir=backup_dir,
        api_call_fn=api_call_fn,
    )
    return {
        "mode": "READ_ONLY_SERVER_GUARD_ROLLBACK_PREVIEW",
        "profile": backup["profile"],
        "backup": {
            "path": backup["_path"],
            "created_at": backup["created_at"],
            "before_config_sha256": backup["before_config_sha256"],
            "after_config_sha256": backup["after_config_sha256"],
        },
        "current_config_sha256": _sha256(profile["config"]),
        "restore_config_sha256": backup["before_config_sha256"],
        "state": state,
        "can_rollback": state == "READY_TO_ROLLBACK",
        "restart_required": state == "READY_TO_ROLLBACK",
        "panel_changed": False,
    }


def _write_rollback_recovery_backup(
    backup_dir: str | Path,
    *,
    profile_uuid: str,
    profile_name: str,
    current_config: dict[str, Any],
    restore_config: dict[str, Any],
    original_backup: dict[str, Any],
) -> Path:
    directory = _validate_private_backup_directory(backup_dir)
    durable_fs.ensure_directory(directory, 0o700)
    os.chmod(directory, 0o700)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"server-ru-guard-recovery-{timestamp}.json"
    suffix = 1
    while path.exists():
        path = directory / f"server-ru-guard-recovery-{timestamp}-{suffix}.json"
        suffix += 1
    document = {
        "schema_version": 1,
        "kind": "server-deployment-xray-ru-guard-recovery",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": {"uuid": profile_uuid, "name": profile_name},
        "current_config_sha256": _sha256(current_config),
        "restore_config_sha256": _sha256(restore_config),
        "config": current_config,
        "rollback_of": Path(original_backup["_path"]).name,
    }
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    durable_fs.replace_bytes(path, text.encode("utf-8"))
    return path


def rollback_server_ru_guard(
    profile_name: str,
    *,
    confirmed: bool = False,
    backup_path: str | Path | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    """Restore the selected Config Profile to the exact config saved before Guard apply."""
    if confirmed is not True:
        raise ServerGuardApplyCancelled(
            "Server RU Guard rollback requires explicit operator confirmation"
        )
    panel, backup, _preview_profile, state = _prepare_server_guard_rollback(
        profile_name,
        backup_path=backup_path,
        state_file=state_file,
        backup_dir=backup_dir,
        api_call_fn=api_call_fn,
    )
    if state == "ALREADY_RESTORED":
        return {
            "mode": "SERVER_XRAY_GUARD_ALREADY_ROLLED_BACK",
            "rolled_back": False,
            "profile": backup["profile"],
            "backup": backup["_path"],
            "restart_required": False,
            "panel_changed": False,
        }

    # Re-read immediately before PATCH so a concurrent operator edit is never overwritten.
    latest = _get_profile(
        panel,
        backup["profile"]["uuid"],
        backup["profile"]["name"],
        api_call_fn=api_call_fn,
    )
    latest_sha256 = _sha256(latest["config"])
    if latest_sha256 == backup["before_config_sha256"]:
        return {
            "mode": "SERVER_XRAY_GUARD_ALREADY_ROLLED_BACK",
            "rolled_back": False,
            "profile": backup["profile"],
            "backup": backup["_path"],
            "restart_required": False,
            "panel_changed": False,
        }
    if latest_sha256 != backup["after_config_sha256"]:
        raise ServerGuardAPIError(
            "Config Profile changed after rollback preview; no stale overwrite was attempted"
        )

    restore_config = backup["config"]
    recovery_backup = _write_rollback_recovery_backup(
        backup_dir,
        profile_uuid=backup["profile"]["uuid"],
        profile_name=backup["profile"]["name"],
        current_config=latest["config"],
        restore_config=restore_config,
        original_backup=backup,
    )
    body = {"uuid": backup["profile"]["uuid"], "config": restore_config}
    response_lost = False
    try:
        _api_call(
            panel,
            "PATCH",
            PROFILE_PATCH_PATH,
            body,
            api_call_fn=api_call_fn,
        )
    except Exception as original:  # noqa: BLE001 - response may be lost after Panel commit
        try:
            after_error = _get_profile(
                panel,
                backup["profile"]["uuid"],
                backup["profile"]["name"],
                api_call_fn=api_call_fn,
            )
        except Exception as read_error:  # noqa: BLE001
            raise ServerGuardAPIError(
                "rollback PATCH outcome is unknown because read-back failed; "
                f"recovery backup: {recovery_backup}; PATCH error: {original}; "
                f"read-back error: {read_error}"
            ) from original
        if after_error["config"] != restore_config:
            raise ServerGuardAPIError(
                "rollback PATCH failed and the saved Config Profile was not restored; "
                f"recovery backup: {recovery_backup}; cause: {original}"
            ) from original
        response_lost = True

    if not response_lost:
        try:
            restored = _get_profile(
                panel,
                backup["profile"]["uuid"],
                backup["profile"]["name"],
                api_call_fn=api_call_fn,
            )
        except Exception as exc:  # noqa: BLE001
            raise ServerGuardAPIError(
                "rollback PATCH was sent but read-back verification failed; "
                f"recovery backup: {recovery_backup}; cause: {exc}"
            ) from exc
        if restored["config"] != restore_config:
            raise ServerGuardAPIError(
                "rollback read-back mismatch; refusing to claim the profile was restored; "
                f"recovery backup: {recovery_backup}"
            )

    return {
        "mode": "SERVER_XRAY_GUARD_ROLLED_BACK",
        "rolled_back": True,
        "api_response_lost_but_restore_verified": response_lost,
        "profile": backup["profile"],
        "backup": backup["_path"],
        "recovery_backup": str(recovery_backup),
        "restored_config_sha256": backup["before_config_sha256"],
        "restart_required": True,
        "restart_note": (
            "Restart/redeploy the affected RemnaNode so its active Xray process loads "
            "the restored Config Profile."
        ),
        "panel_changed": True,
    }

def _rollback_profile(
    panel: dict[str, Any],
    plan: GuardPlan,
    *,
    api_call_fn: Callable | None,
) -> list[str]:
    errors: list[str] = []
    body = {"uuid": plan.profile_uuid, "config": plan.before_config}
    read_error: Exception | None = None
    try:
        current = _get_profile(
            panel,
            plan.profile_uuid,
            plan.profile_name,
            api_call_fn=api_call_fn,
        )
    except Exception as exc:  # noqa: BLE001 - attempt restore even after a read failure
        current = None
        read_error = exc
    if read_error is not None:
        errors.append(
            "Config Profile could not be read after the ambiguous Guard PATCH; "
            "refusing a rollback PATCH without a verified current state"
        )
        return errors
    if current is not None and current["config"] == plan.before_config:
        return errors
    if current is not None and current["config"] != plan.after_config:
        errors.append(
            "Config Profile changed again after Guard PATCH; refusing to overwrite newer operator state"
        )
        return errors
    try:
        _api_call(
            panel,
            "PATCH",
            PROFILE_PATCH_PATH,
            body,
            api_call_fn=api_call_fn,
        )
        restored = _get_profile(
            panel,
            plan.profile_uuid,
            plan.profile_name,
            api_call_fn=api_call_fn,
        )
        if restored["config"] != plan.before_config:
            raise ServerGuardAPIError("Config Profile restore read-back mismatch")
    except Exception as exc:  # noqa: BLE001
        detail = str(exc)
        if read_error is not None:
            detail = f"pre-restore read failed ({read_error}); restore failed ({exc})"
        errors.append(detail)
    return errors


def _apply_plan(
    panel: dict[str, Any],
    plan: GuardPlan,
    *,
    backup_dir: str | Path,
    api_call_fn: Callable | None,
    revalidate: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    if not plan.changed:
        return {**plan.summary(), "applied": False, "reason": "already_current"}
    backup = _write_private_backup(backup_dir, plan)
    attempted = False
    try:
        # Planning takes time; the Node binding may have moved since the first
        # check. This runs before the profile comparison, which must stay the
        # last read before PATCH.
        if revalidate is not None:
            revalidate()
        latest = _get_profile(
            panel,
            plan.profile_uuid,
            plan.profile_name,
            api_call_fn=api_call_fn,
        )
        if latest["config"] != plan.before_config:
            raise ServerGuardAPIError(
                "Config Profile changed after preview; no stale overwrite was attempted"
            )
        # Mark before the request because the Panel can commit and the client
        # can still see a timeout/reset before receiving the response.
        attempted = True
        _api_call(
            panel,
            "PATCH",
            PROFILE_PATCH_PATH,
            {"uuid": plan.profile_uuid, "config": plan.after_config},
            api_call_fn=api_call_fn,
        )
        read_back = _get_profile(
            panel,
            plan.profile_uuid,
            plan.profile_name,
            api_call_fn=api_call_fn,
        )
        if read_back["config"] != plan.after_config:
            raise ServerGuardAPIError("Config Profile read-back did not match generated Guard")
    except Exception as original:  # noqa: BLE001 - compensate any ambiguous update outcome
        if not attempted:
            raise ServerGuardAPIError(
                f"Server RU Guard apply stopped before PATCH; concurrent profile state was preserved. "
                f"Recovery backup: {backup}. Cause: {original}"
            ) from original
        rollback_errors = _rollback_profile(panel, plan, api_call_fn=api_call_fn)
        if rollback_errors:
            raise ServerGuardAPIError(
                f"Server RU Guard apply failed and rollback was incomplete: {'; '.join(rollback_errors)}. "
                f"Recovery backup: {backup}"
            ) from original
        raise ServerGuardAPIError(
            f"Server RU Guard apply failed; original Config Profile was restored. "
            f"Recovery backup: {backup}. Cause: {original}"
        ) from original
    return {
        **plan.summary(),
        "applied": True,
        "backup": str(backup),
        "restart_required": True,
        "restart_note": "Restart/redeploy the affected RemnaNode so its active Xray process loads the updated Config Profile.",
    }


def preview_server_ru_guard(
    profile_name: str,
    zone_path: str | Path,
    *,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
    ipv6_zone_path: str | Path = DEFAULT_IPV6_ZONE_FILE,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
    require_vps_a: bool = False,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    plan = build_guard_plan(
        panel,
        profile_name,
        zone_path,
        source_path=source_path,
        resolver=resolver,
        ipv6_zone_path=ipv6_zone_path,
        selector_file=selector_file,
        require_vps_a=require_vps_a,
        api_call_fn=api_call_fn,
    )
    return plan.summary()


def apply_server_ru_guard(
    profile_name: str,
    zone_path: str | Path,
    *,
    confirmed: bool = False,
    expected_fingerprint: str | None = None,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
    ipv6_zone_path: str | Path = DEFAULT_IPV6_ZONE_FILE,
    selector_file: str | Path = DEFAULT_PROFILE_SELECTOR_FILE,
    require_vps_a: bool = False,
    api_call_fn: Callable | None = None,
    revalidate: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ServerGuardApplyCancelled(
            "Server RU Guard apply requires explicit operator confirmation"
        )
    if not expected_fingerprint:
        raise ServerGuardApplyCancelled(
            "Server RU Guard apply requires the plan_fingerprint of the confirmed preview"
        )
    if revalidate is not None:
        revalidate()
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    plan = build_guard_plan(
        panel,
        profile_name,
        zone_path,
        source_path=source_path,
        resolver=resolver,
        ipv6_zone_path=ipv6_zone_path,
        selector_file=selector_file,
        require_vps_a=require_vps_a,
        api_call_fn=api_call_fn,
    )
    _require_verified_dns(plan.allow_resolution)
    if plan.fingerprint != expected_fingerprint:
        raise ServerGuardPlanChanged(_operator_text(
            "The Server Guard plan changed after it was confirmed; nothing was applied. Review it and confirm again.",
            "План Server Guard изменился после подтверждения; ничего не применялось. Проверь его и подтверди заново.",
        ))
    return _apply_plan(
        panel,
        plan,
        backup_dir=backup_dir,
        api_call_fn=api_call_fn,
        revalidate=revalidate,
    )


def _print_unverified_dns(report: dict[str, Any]) -> None:
    """Name every domain whose DNS check is incomplete, with its statuses."""
    for row in report.get("domain_reports", []):
        if row["complete"]:
            continue
        print(_operator_text(
            f"WARNING: DNS check UNVERIFIED for {row['domain']} (A: {row['a_status']}, AAAA: {row['aaaa_status']}). RU-zone overlap was not fully checked; apply is blocked until the check completes.",
            f"ВНИМАНИЕ: DNS-проверка UNVERIFIED для {row['domain']} (A: {row['a_status']}, AAAA: {row['aaaa_status']}). Пересечение с RU-zone проверено не полностью; применение заблокировано до полной проверки.",
        ))


def _local_binding_check(args: argparse.Namespace) -> Callable[[], Any] | None:
    """Re-run the selector's ``verify`` command; a process keeps imports one-way."""
    if not args.expected_profile_name:
        return None
    command = [
        sys.executable, str(Path(__file__).with_name("profile_selector.py")), "verify",
        "--state-file", args.state_file,
        "--uuid", args.profile_name,
        "--name", args.expected_profile_name,
        "--format", args.expected_profile_format or "",
        "--candidates", args.expected_candidates or "",
    ]

    def check() -> None:
        try:
            result = subprocess.run(command, check=False, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ServerGuardAPIError(f"could not revalidate the Config Profile selection: {exc}") from exc
        if result.returncode != 0:
            raise ServerGuardAPIError(_operator_text(
                "Config Profile selection could not be revalidated; nothing was applied.",
                "Не удалось повторно подтвердить выбор Config Profile; ничего не применялось.",
            ))

    return check


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Manage Xray Server RU Guard, DNS preflight and Config Profile rollback.",
        "Управление Xray Server RU Guard, предварительной DNS-проверкой и откатом Config Profile.",
    ))
    parser.add_argument("action", choices=("allowlist-status", "select-profile", "inspect", "select-vps-a", "preview", "apply", "list-backups", "rollback-preview", "rollback"))
    parser.add_argument("--profile-name", help=_operator_text("exact Remnawave Config Profile name or UUID selector", "точное имя Config Profile Remnawave или UUID"))
    parser.add_argument("--ru-zone", default=str(DEFAULT_ZONE_FILE))
    parser.add_argument(
        "--ru-zone-ipv6",
        default=str(DEFAULT_IPV6_ZONE_FILE),
        help=_operator_text("separate IPv6 RU-prefix file (required when an ALLOW apex has AAAA answers)", "отдельный файл IPv6-префиксов RU-zone (обязателен, если у ALLOW apex есть ответы AAAA)"),
    )
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_FILE))
    parser.add_argument("--state-file", default=str(remnawave_api.DEFAULT_STATE_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    parser.add_argument("--backup", help=_operator_text("exact saved Server Guard backup path or filename", "точный путь или имя сохранённой резервной копии Server Guard"))
    parser.add_argument("--selector-file", default=str(DEFAULT_PROFILE_SELECTOR_FILE))
    parser.add_argument(
        "--require-vps-a",
        action="store_true",
        help=_operator_text("require a validated upstream outbound to VPS-A (cascade topology only)", "требовать проверенный upstream outbound на VPS-A (только для каскадной схемы)"),
    )
    parser.add_argument("--require-verified-dns", action="store_true", help=_operator_text("make preview fail when the DNS check is UNVERIFIED", "завершить preview ошибкой, если DNS-проверка UNVERIFIED"))
    parser.add_argument("--expected-profile-name", help=_operator_text("revalidate the local Node binding of this discovered profile before apply", "перед apply повторно проверить привязку найденного профиля к локальной Node"))
    parser.add_argument("--expected-profile-format")
    parser.add_argument("--expected-candidates")
    args = parser.parse_args(argv)
    if args.action not in ("allowlist-status", "select-profile") and not args.profile_name:
        parser.error(_operator_text("--profile-name is required for this action", "для этого действия требуется параметр --profile-name"))
    try:
        if args.action == "select-profile":
            # The management menu captures stdout with command substitution:
            # stdin/stderr must stay interactive, while stdout is a JSON pipe.
            if not (sys.stdin.isatty() and sys.stderr.isatty()):
                print(_operator_text(
                    "Config Profile selection requires an interactive terminal.",
                    "Выбор Config Profile требует интерактивного терминала.",
                ), file=sys.stderr)
                return 10

            def _read_selection(prompt: str) -> str:
                print(prompt, file=sys.stderr, end="", flush=True)
                line = sys.stdin.readline()
                if line == "":
                    raise EOFError
                return line.rstrip("\r\n")

            selected = select_server_guard_profile(
                state_file=args.state_file,
                input_fn=_read_selection,
                output_fn=lambda line: print(line, file=sys.stderr),
            )
            if selected is None:
                return 10
            print(json.dumps(selected, ensure_ascii=False))
            return 0
        if args.action == "allowlist-status":
            result = inspect_manual_allowlist(
                source_path=args.source,
                zone_path=args.ru_zone,
                ipv6_zone_path=args.ru_zone_ipv6,
            )
        elif args.action == "inspect":
            result = inspect_server_xray_profile(
                args.profile_name,
                state_file=args.state_file,
                selector_file=args.selector_file,
            )
        elif args.action == "select-vps-a":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ServerGuardApplyCancelled(_operator_text("VPS-A outbound selection requires an interactive TTY", "выбор outbound для VPS-A требует интерактивного терминала"))
            result = select_vps_a_outbound(
                args.profile_name,
                state_file=args.state_file,
                selector_file=args.selector_file,
            )
        elif args.action == "preview":
            result = preview_server_ru_guard(
                args.profile_name,
                args.ru_zone,
                state_file=args.state_file,
                source_path=args.source,
                ipv6_zone_path=args.ru_zone_ipv6,
                selector_file=args.selector_file,
                require_vps_a=args.require_vps_a,
            )
            if args.require_verified_dns and result["allow_dns_preflight"]["result"] == "unverified":
                _print_unverified_dns(result["allow_dns_preflight"])
                return 1
        elif args.action == "list-backups":
            result = list_server_guard_backups(
                args.profile_name,
                backup_dir=args.backup_dir,
            )
        elif args.action == "rollback-preview":
            result = preview_server_ru_guard_rollback(
                args.profile_name,
                backup_path=args.backup,
                state_file=args.state_file,
                backup_dir=args.backup_dir,
            )
        elif args.action == "rollback":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ServerGuardApplyCancelled(_operator_text("rollback requires an interactive TTY.", "rollback требует интерактивного терминала."))
            preview = preview_server_ru_guard_rollback(
                args.profile_name,
                backup_path=args.backup,
                state_file=args.state_file,
                backup_dir=args.backup_dir,
            )
            print(_operator_text("This will restore the entire Config Profile from its saved pre-Guard backup.", "Весь Config Profile будет восстановлен из резервной копии, созданной до Guard."))
            print(_operator_text("The current profile must still match the exact post-Guard checksum; later edits are never overwritten.", "Текущий профиль должен совпадать с точной контрольной суммой после Guard; более поздние изменения не перезаписываются."))
            print(_operator_text("A private recovery backup of the current profile will be written before PATCH.", "Перед PATCH будет создана закрытая резервная копия текущего профиля."))
            print(json.dumps(preview, ensure_ascii=False, indent=2))
            if not preview["can_rollback"]:
                print(_operator_text("The selected backup is already restored; no changes are needed.", "Выбранная резервная копия уже восстановлена; изменения не требуются."))
                result = {
                    "mode": "SERVER_XRAY_GUARD_ALREADY_ROLLED_BACK",
                    "rolled_back": False,
                    "profile": preview["profile"],
                    "backup": preview["backup"]["path"],
                    "restart_required": False,
                    "panel_changed": False,
                }
            else:
                try:
                    confirmed = _read_ascii_confirmation(
                        _operator_text("Type ROLLBACK to restore the saved Config Profile: ", "Введи ROLLBACK, чтобы восстановить сохранённый Config Profile: "), "ROLLBACK"
                    )
                except KeyboardInterrupt:
                    print(file=sys.stderr)
                    print(_operator_text("Cancelled before confirmation; no changes were applied.", "Отменено до подтверждения; изменения не применялись."), file=sys.stderr)
                    return 130
                if not confirmed:
                    print(_operator_text("Cancelled before confirmation; no changes were applied.", "Отменено до подтверждения; изменения не применялись."))
                    return 130
                result = rollback_server_ru_guard(
                    args.profile_name,
                    confirmed=True,
                    backup_path=args.backup,
                    state_file=args.state_file,
                    backup_dir=args.backup_dir,
                )
        else:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ServerGuardApplyCancelled(_operator_text("apply requires an interactive TTY.", "apply требует интерактивного терминала."))
            print(_operator_text("This will PATCH the selected Remnawave Config Profile.", "Будет выполнен PATCH выбранного Config Profile Remnawave."))
            if args.require_vps_a:
                print(_operator_text("Cascade check: the VPS-A outbound is validated; this operation does not rewrite it.", "Проверка каскада: outbound для VPS-A проверен; эта операция его не изменяет."))
            else:
                print(_operator_text("Single-server mode: no VPS-A/upstream outbound is required.", "Режим одиночного сервера: исходящий VPS-A/upstream не требуется."))
            print(_operator_text("A private full-config backup, optimistic concurrency check and read-back will run.", "Будут выполнены закрытое резервное копирование полной конфигурации, проверка конкурентных изменений и чтение результата обратно."))
            print(_operator_text(
                "The plan starts from the latest Config Profile read from Panel. Non-Guard fields and custom routing rules are preserved; only exact Server Guard-owned rules are replaced.",
                "План строится на основе последней версии Config Profile из Panel. Поля и пользовательские routing rules сохраняются; заменяются только точные правила, принадлежащие Server Guard."
            ))
            print(_operator_text(
                "Server Guard ALLOW/RU-block rules are placed before custom rules by design; custom rules keep their relative order.",
                "Правила ALLOW/RU-block Server Guard намеренно размещаются перед пользовательскими правилами; взаимный порядок пользовательских правил сохраняется."
            ))
            print(_operator_text("ALLOW uses domain: suffix matching: apex names and all of their subdomains are allowed.", "ALLOW использует сопоставление domain: по суффиксу: разрешены apex-домены и все их поддомены."))
            print(_operator_text("DNS preflight checks the 16 listed apex names only; arbitrary subdomain DNS is not exhaustively enumerable.", "DNS preflight проверяет только 16 перечисленных apex-доменов; полный перебор произвольных поддоменов невозможен."))
            print(
                _operator_text(
                    "AAAA answers require a separate IPv6 RU-zone source: " + f"{args.ru_zone_ipv6}. IPv6 is not assumed to be outside RU.",
                    "Для ответов AAAA нужен отдельный IPv6-источник RU-zone: " + f"{args.ru_zone_ipv6}. IPv6 не считается автоматически находящимся вне RU."
                )
            )
            print(
                _operator_text(
                    "Explicit ALLOW domains that resolve into RU-zone are reported as warnings; ALLOW takes precedence over geoip:ru BLOCK.",
                    "Домены из явного ALLOW, разрешающиеся в RU-zone, выводятся как предупреждения; ALLOW имеет приоритет над geoip:ru BLOCK."
                )
            )
            print(_operator_text("The target RemnaNode/Xray must then be restarted/redeployed.", "После применения необходимо перезапустить или redeploy целевую RemnaNode/Xray."))
            for _round in range(CONFIRMATION_ROUNDS):
                preflight = preview_server_ru_guard(
                    args.profile_name,
                    args.ru_zone,
                    state_file=args.state_file,
                    source_path=args.source,
                    ipv6_zone_path=args.ru_zone_ipv6,
                    selector_file=args.selector_file,
                    require_vps_a=args.require_vps_a,
                )
                preflight_dns = preflight["allow_dns_preflight"]
                print(_operator_text("Read-only DNS preflight (no Panel changes):", "DNS preflight только для чтения (Panel не изменяется):"))
                print(json.dumps({
                    "profile": preflight.get("profile"),
                    "changed": preflight.get("changed"),
                    "plan_fingerprint": preflight["plan_fingerprint"],
                    "domains": preflight_dns["domains"],
                    "ipv4_addresses": preflight_dns["ipv4_addresses"],
                    "ipv6_addresses": preflight_dns["ipv6_addresses"],
                    "result": preflight_dns["result"],
                    "manual_allow_ru_overlaps": preflight_dns["manual_allow_ru_overlaps"],
                    "apex_without_addresses": preflight_dns["apex_without_addresses"],
                    "apex_not_found": preflight_dns["apex_not_found"],
                    "status_counts": preflight_dns.get("status_counts"),
                }, ensure_ascii=False, indent=2))
                _print_unverified_dns(preflight_dns)
                if preflight_dns["manual_allow_ru_overlap_count"]:
                    print(_operator_text("Warning: the listed manual ALLOW domains resolve to RU-zone IPs; they will still use DIRECT by explicit policy.", "ВНИМАНИЕ: перечисленные вручную домены ALLOW разрешаются в IP из RU-zone; согласно явной политике для них всё равно используется DIRECT."))
                if preflight_dns["apex_without_addresses_count"]:
                    print(_operator_text("Warning: these ALLOW apex names have no A/AAAA records; their subdomains remain covered by the domain-suffix rules.", "ВНИМАНИЕ: у этих apex-доменов ALLOW нет записей A/AAAA; их поддомены по-прежнему покрываются правилами по суффиксу."))
                if preflight_dns["apex_not_found_count"]:
                    print(_operator_text("Warning: these ALLOW apex names returned NXDOMAIN; review whether the manual suffix exceptions are still needed.", "ВНИМАНИЕ: для этих apex-доменов ALLOW получен NXDOMAIN; проверь, нужны ли по-прежнему ручные исключения по суффиксу."))
                if preflight_dns["result"] == "unverified":
                    raise ServerGuardError(_operator_text(
                        "DNS check is UNVERIFIED; Server Guard apply is blocked. Fix DNS access and retry.",
                        "DNS-проверка UNVERIFIED; применение Server Guard заблокировано. Восстанови доступ к DNS и повтори.",
                    ))
                try:
                    confirmed = _read_ascii_confirmation(_operator_text("Type APPLY to continue: ", "Введи APPLY, чтобы продолжить: "), "APPLY")
                except KeyboardInterrupt:
                    print(file=sys.stderr)
                    print(_operator_text("Cancelled before confirmation; no changes were applied.", "Отменено до подтверждения; изменения не применялись."), file=sys.stderr)
                    return 130
                try:
                    result = apply_server_ru_guard(
                        args.profile_name,
                        args.ru_zone,
                        confirmed=confirmed,
                        expected_fingerprint=preflight["plan_fingerprint"],
                        state_file=args.state_file,
                        source_path=args.source,
                        backup_dir=args.backup_dir,
                        ipv6_zone_path=args.ru_zone_ipv6,
                        selector_file=args.selector_file,
                        require_vps_a=args.require_vps_a,
                        revalidate=_local_binding_check(args),
                    )
                    break
                except ServerGuardPlanChanged as exc:
                    print(exc)
            else:
                raise ServerGuardPlanChanged(_operator_text(
                    "The plan kept changing between preview and apply; nothing was applied.",
                    "План продолжал меняться между preview и apply; ничего не применялось.",
                ))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (
        ServerGuardError,
        ServerGuardAPIError,
        ServerGuardApplyCancelled,
        remnawave_api.RemnawaveAPIError,
    ) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
