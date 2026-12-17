#!/usr/bin/env python3
"""Strict adapter for MTProxyL runtime-inspector evidence."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any

LEVELS = ("PASS", "WARN", "BLOCK")
EXPECTED_INSPECTOR = "mtproxyl.runtime.inspect"
EXPECTED_SCHEMA_VERSION = 2
MAX_REPORT_AGE = timedelta(minutes=15)
MAX_FUTURE_SKEW = timedelta(seconds=60)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _unknown(evidence: str = "runtime report unavailable or invalid; no runtime capabilities inferred") -> dict[str, Any]:
    return {
        "valid": False,
        "applicable": False,
        "freshness": "UNKNOWN",
        "config_binding_status": "UNKNOWN",
        "capabilities": {
            "configuration_validity": "UNKNOWN",
            "backend_readiness": "UNKNOWN",
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        },
        "evidence": [evidence],
    }


def _freshness(report: dict[str, Any]) -> tuple[str, str | None]:
    generated_at = report.get("generated_at")
    if not isinstance(generated_at, str) or not generated_at:
        return "INVALID", "generated_at must be a non-empty UTC timestamp"
    try:
        parsed = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError:
        return "INVALID", "generated_at is not a valid ISO-8601 timestamp"
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return "INVALID", "generated_at must include a timezone"
    age = datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)
    if age < -MAX_FUTURE_SKEW:
        return "INVALID", "generated_at is too far in the future"
    if age > MAX_REPORT_AGE:
        return "STALE", f"runtime report is stale ({int(age.total_seconds())} seconds old)"
    return "FRESH", None


def _valid_binding(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("path"), str)
        and bool(value["path"])
        and PurePosixPath(value["path"]).is_absolute()
        and isinstance(value.get("sha256"), str)
        and SHA256_RE.fullmatch(value["sha256"]) is not None
    )


def _binding_status(report_binding: dict[str, str],
                    expected_binding: dict[str, str] | None) -> str:
    if expected_binding is None or not _valid_binding(expected_binding):
        return "UNVERIFIED"
    if (report_binding["path"] != expected_binding["path"]
            or report_binding["sha256"] != expected_binding["sha256"]):
        return "CONFIG_MISMATCH"
    return "MATCH"


def assess_mtproxyl_runtime_report(
    report: Any,
    expected_config_binding: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not isinstance(report, dict) or report.get("inspector") != EXPECTED_INSPECTOR:
        return _unknown()
    if report.get("schema_version") != EXPECTED_SCHEMA_VERSION:
        return _unknown("unsupported MTProxyL runtime report schema")
    if not _valid_binding(report.get("config_binding")):
        return _unknown("runtime report has no valid HAProxy config fingerprint")
    checks = report.get("checks")
    counts = report.get("counts")
    if not isinstance(checks, list) or not isinstance(counts, dict):
        return _unknown()

    actual = {level: 0 for level in LEVELS}
    for check in checks:
        if not isinstance(check, dict):
            return _unknown()
        level, label, detail = check.get("level"), check.get("label"), check.get("detail")
        if level not in LEVELS or not isinstance(label, str) or not label or not isinstance(detail, str):
            return _unknown()
        actual[level] += 1
    for level in LEVELS:
        value = counts.get(level)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value != actual[level]:
            return _unknown()
    if set(counts) != set(LEVELS):
        return _unknown()
    expected_status = ("BLOCKED" if actual["BLOCK"] else
                       "READY WITH WARNINGS" if actual["WARN"] else "READY")
    if report.get("status") != expected_status:
        return _unknown()

    freshness, freshness_note = _freshness(report)
    if freshness == "INVALID":
        return _unknown(f"runtime report timestamp invalid: {freshness_note}")
    binding_status = _binding_status(report["config_binding"], expected_config_binding)
    if freshness != "FRESH" or binding_status != "MATCH":
        notes = [f"MTProxyL runtime report structurally validated: {expected_status}"]
        if freshness_note:
            notes.append(freshness_note)
        if binding_status == "CONFIG_MISMATCH":
            notes.append("runtime report fingerprint does not match the current selected MTProxyL config")
        elif binding_status == "UNVERIFIED":
            notes.append("current selected MTProxyL config fingerprint could not be verified")
        notes.append("runtime capabilities were not applied")
        return {
            "valid": True,
            "applicable": False,
            "freshness": freshness,
            "config_binding_status": binding_status,
            "capabilities": {
                "configuration_validity": "UNKNOWN",
                "backend_readiness": "UNKNOWN",
                "proxy_protocol_compatibility": "UNKNOWN",
                "traffic_acceptance": "UNKNOWN",
            },
            "evidence": notes,
        }

    syntax = [c["level"] for c in checks if c["label"] == "HAProxy syntax"]
    if len(syntax) == 1 and syntax[0] == "PASS":
        config = "PASS"
    elif len(syntax) == 1 and syntax[0] == "BLOCK":
        config = "BLOCK"
    else:
        config = "UNKNOWN"

    backend_levels = [c["level"] for c in checks if c["label"].startswith("backend TCP ")]
    if "BLOCK" in backend_levels:
        backend = "BLOCK"
    elif not backend_levels or "WARN" in backend_levels:
        backend = "UNKNOWN"
    else:
        backend = "PASS"

    evidence = [
        f"MTProxyL runtime report validated: {expected_status}",
        "runtime report freshness: FRESH",
        "HAProxy config fingerprint matches current selected MTProxyL config",
        f"HAProxy syntax evidence: {config}",
        (f"backend TCP probes: {len(backend_levels)}; result={backend}"
         if backend_levels else "no backend TCP probe evidence"),
        "PROXY Protocol negotiation is not tested by this inspector",
        "client traffic acceptance is not tested by this inspector",
    ]
    return {
        "valid": True,
        "applicable": True,
        "freshness": "FRESH",
        "config_binding_status": "MATCH",
        "capabilities": {
            "configuration_validity": config,
            "backend_readiness": backend,
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        },
        "evidence": evidence,
    }
