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
import socket
import stat
import sys
import tempfile
from typing import Any, Callable, Iterable
import uuid as uuidlib

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_LIB = _ROOT / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api  # noqa: E402
from routing.common.models import normalize_domain  # noqa: E402

DEFAULT_SOURCE_FILE = _ROOT / "config/routing/sources/server-guard.yaml"
DEFAULT_ZONE_FILE = Path("/etc/nftables.d/ru.zone")
DEFAULT_BACKUP_DIR = remnawave_api.DEFAULT_STATE_DIR / "routing" / "backups"
PROFILE_LIST_PATH = "/api/config-profiles"
PROFILE_BY_UUID_PATH = "/api/config-profiles/"
PROFILE_PATCH_PATH = "/api/config-profiles"
_MIN_ZONE_RECORDS = 1000
_MAX_ZONE_BYTES = 32 * 1024 * 1024
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class ServerGuardError(ValueError):
    """Server RU Guard source data, DNS preflight, or policy error."""


class ServerGuardAPIError(RuntimeError):
    """Server RU Guard Panel API operation failed."""


class ServerGuardApplyCancelled(ServerGuardAPIError):
    """The operator did not explicitly approve the live Config Profile update."""


@dataclass(frozen=True, slots=True)
class ZoneSnapshot:
    path: str
    sha256: str
    raw_record_count: int
    unique_network_count: int
    networks: tuple[ipaddress.IPv4Network, ...]


@dataclass(frozen=True, slots=True)
class AllowResolution:
    domain_count: int
    address_count: int
    ipv4_address_count: int
    dns_sha256: str


@dataclass(frozen=True, slots=True)
class GuardSource:
    source_sha256: str
    ru_domain_rules: tuple[str, ...]
    allow_domains: tuple[str, ...]
    block_ip_tags: tuple[str, ...]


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
    allow_resolution: AllowResolution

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
            "allow_match": {
                "mode": "domain suffix",
                "scope": "each of the 16 apex names and all of their subdomains",
            },
            "allow_dns_preflight": {
                "domains": self.allow_resolution.domain_count,
                "addresses": self.allow_resolution.address_count,
                "ipv4_addresses": self.allow_resolution.ipv4_address_count,
                "sha256": self.allow_resolution.dns_sha256,
                "result": "passed",
                "scope": "the 16 listed apex names only; arbitrary subdomain DNS is not exhaustively enumerable",
                "ipv6_policy": "AAAA results rejected until a verified IPv6 RU-zone source exists",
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


def load_guard_source(path: str | Path = DEFAULT_SOURCE_FILE) -> GuardSource:
    """Load the migrated server_bh.py source manifest, validating all entries."""
    source_path = Path(path)
    for component in (source_path, *source_path.parents):
        if component.is_symlink():
            raise ServerGuardError(f"symlink in Server Guard source path: {component}")
    try:
        if source_path.stat().st_size > 256 * 1024:
            raise ServerGuardError("Server Guard source manifest exceeds 256 KiB")
        document = yaml.safe_load(source_path.read_text(encoding="utf-8"))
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
    if not isinstance(allow_values, list) or len(allow_values) != 16:
        raise ServerGuardError("Server Guard source must contain exactly 16 ALLOW domains")
    allow_domains = [normalize_domain(value) for value in allow_values]
    if len(allow_domains) != len(set(allow_domains)):
        raise ServerGuardError("Server Guard ALLOW list contains duplicate domains")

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


def _default_resolver(domain: str) -> Iterable[str]:
    try:
        results = socket.getaddrinfo(
            domain,
            None,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ServerGuardError(f"DNS resolution failed for ALLOW domain {domain}: {exc}") from exc
    return {entry[4][0] for entry in results}


def validate_allow_domains(
    domains: Iterable[str],
    zone: ZoneSnapshot,
    *,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
) -> AllowResolution:
    """Require every allow hostname to resolve only to addresses verifiably outside RU.

    The migrated source only contains IPv4 ru.zone. Any AAAA answer therefore
    blocks this preflight rather than being silently assumed to be non-RU.
    """
    domain_list = tuple(domains)
    digest_rows: list[str] = []
    address_count = 0
    ipv4_count = 0
    for domain in domain_list:
        answers = sorted(set(resolver(domain)))
        if not answers:
            raise ServerGuardError(f"ALLOW domain {domain} has no A/AAAA answers")
        for raw_address in answers:
            try:
                address = ipaddress.ip_address(raw_address)
            except ValueError as exc:
                raise ServerGuardError(
                    f"DNS resolver returned an invalid address for {domain}: {raw_address!r}"
                ) from exc
            if address.version == 6:
                raise ServerGuardError(
                    f"ALLOW domain {domain} has AAAA address {address}; "
                    "IPv6 RU-zone data is unavailable, so its location cannot be verified"
                )
            overlaps = [network for network in zone.networks if address in network]
            if overlaps:
                raise ServerGuardError(
                    f"ALLOW domain {domain} resolves into RU-zone network {overlaps[0]}"
                )
            address_count += 1
            ipv4_count += 1
            digest_rows.append(f"{domain} {address}")
    digest_rows.sort()
    canonical = ("\n".join(digest_rows) + "\n").encode("utf-8")
    return AllowResolution(
        domain_count=len(domain_list),
        address_count=address_count,
        ipv4_address_count=ipv4_count,
        dns_sha256=hashlib.sha256(canonical).hexdigest(),
    )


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

    allow_raw = set(source.allow_domains)
    allow_suffix = {"domain:" + item for item in source.allow_domains}
    if outbound == "DIRECT" and domains in (allow_raw, allow_suffix):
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


def _api_call(
    panel: dict[str, Any],
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    api_call_fn: Callable | None = None,
) -> Any:
    if api_call_fn is not None:
        if body is None:
            return api_call_fn(panel, method, path)
        return api_call_fn(panel, method, path, body)
    if body is None:
        return remnawave_api.api_call(panel, method, path)
    return remnawave_api.api_call(panel, method, path, body)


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
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ServerGuardAPIError("Config Profile name must be an exact non-empty string")
    return value


def _discover_profile(
    panel: dict[str, Any],
    profile_name: str,
    *,
    api_call_fn: Callable | None = None,
) -> tuple[str, str]:
    name = _validate_profile_name(profile_name)
    response = _api_call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn)
    if not isinstance(response, dict) or not isinstance(response.get("configProfiles"), list):
        raise ServerGuardAPIError(
            "Panel Config Profile list response is incompatible; expected response.configProfiles"
        )
    matches = [
        item for item in response["configProfiles"]
        if isinstance(item, dict) and item.get("name") == name
    ]
    if len(matches) != 1:
        raise ServerGuardAPIError(
            f"Config Profile name {name!r} matched {len(matches)} profiles; expected exactly one"
        )
    raw_uuid = matches[0].get("uuid")
    if not isinstance(raw_uuid, str) or not _UUID_RE.fullmatch(raw_uuid):
        raise ServerGuardAPIError("Panel returned an invalid Config Profile UUID")
    canonical_uuid = str(uuidlib.UUID(raw_uuid))
    if canonical_uuid != raw_uuid.lower():
        raise ServerGuardAPIError("Panel returned a non-canonical Config Profile UUID")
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


def build_guard_plan(
    panel: dict[str, Any],
    profile_name: str,
    zone_path: str | Path,
    *,
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
    api_call_fn: Callable | None = None,
) -> GuardPlan:
    source = load_guard_source(source_path)
    zone = load_ru_zone(zone_path)
    dns = validate_allow_domains(source.allow_domains, zone, resolver=resolver)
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
        allow_resolution=dns,
    )


def _write_private_backup(backup_dir: str | Path, plan: GuardPlan) -> Path:
    directory = Path(backup_dir)
    for component in (directory, *directory.parents):
        if component.is_symlink():
            raise ServerGuardAPIError(f"symlink in backup path: {component}")
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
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
        "allow_dns_sha256": plan.allow_resolution.dns_sha256,
    }
    descriptor, temporary = tempfile.mkstemp(prefix=".server-ru-guard.", dir=str(directory))
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(document, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        directory_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path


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
) -> dict[str, Any]:
    if not plan.changed:
        return {**plan.summary(), "applied": False, "reason": "already_current"}
    backup = _write_private_backup(backup_dir, plan)
    attempted = False
    try:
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
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    plan = build_guard_plan(
        panel,
        profile_name,
        zone_path,
        source_path=source_path,
        resolver=resolver,
        api_call_fn=api_call_fn,
    )
    return plan.summary()


def apply_server_ru_guard(
    profile_name: str,
    zone_path: str | Path,
    *,
    confirmed: bool = False,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    source_path: str | Path = DEFAULT_SOURCE_FILE,
    backup_dir: str | Path = DEFAULT_BACKUP_DIR,
    resolver: Callable[[str], Iterable[str]] = _default_resolver,
    api_call_fn: Callable | None = None,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ServerGuardApplyCancelled(
            "Server RU Guard apply requires explicit operator confirmation"
        )
    panel = _load_panel_credentials(state_file, api_call_fn=api_call_fn)
    plan = build_guard_plan(
        panel,
        profile_name,
        zone_path,
        source_path=source_path,
        resolver=resolver,
        api_call_fn=api_call_fn,
    )
    return _apply_plan(
        panel,
        plan,
        backup_dir=backup_dir,
        api_call_fn=api_call_fn,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preview", "apply"))
    parser.add_argument("--profile-name", required=True, help="exact Remnawave Config Profile name")
    parser.add_argument("--ru-zone", default=str(DEFAULT_ZONE_FILE))
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_FILE))
    parser.add_argument("--state-file", default=str(remnawave_api.DEFAULT_STATE_FILE))
    parser.add_argument("--backup-dir", default=str(DEFAULT_STATE_DIR / "routing" / "backups"))
    args = parser.parse_args(argv)
    try:
        if args.action == "preview":
            result = preview_server_ru_guard(
                args.profile_name,
                args.ru_zone,
                state_file=args.state_file,
                source_path=args.source,
            )
        else:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise ServerGuardApplyCancelled("apply requires an interactive TTY")
            print("This will PATCH the selected Remnawave Config Profile.")
            print("A private full-config backup, optimistic concurrency check and read-back will run.")
            print("ALLOW uses domain: suffix matching: apex names and all subdomains are allowed.")
            print("DNS preflight checks the 16 listed apex names only; arbitrary subdomain DNS is not exhaustively enumerable.")
            print("The target RemnaNode/Xray must then be restarted/redeployed.")
            answer = input("Type APPLY to continue: ").strip()
            result = apply_server_ru_guard(
                args.profile_name,
                args.ru_zone,
                confirmed=(answer == "APPLY"),
                state_file=args.state_file,
                source_path=args.source,
                backup_dir=args.backup_dir,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (
        ServerGuardError,
        ServerGuardAPIError,
        ServerGuardApplyCancelled,
        remnawave_api.RemnawaveAPIError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
