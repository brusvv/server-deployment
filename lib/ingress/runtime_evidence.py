#!/usr/bin/env python3
"""Strict adapter for MTProxyL runtime-inspector evidence.

Only maps checks explicitly emitted by mtproxyl.runtime.inspect. It does not
infer PROXY negotiation or client traffic acceptance from config/TCP checks.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

LEVELS = ("PASS", "WARN", "BLOCK")
EXPECTED_INSPECTOR = "mtproxyl.runtime.inspect"
MAX_REPORT_AGE = timedelta(minutes=15)
MAX_FUTURE_SKEW = timedelta(seconds=60)


def _unknown(evidence: str = "runtime report unavailable or invalid; no runtime capabilities inferred") -> dict[str, Any]:
    return {
        "valid": False,
        "applicable": False,
        "freshness": "UNKNOWN",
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
    if generated_at is None:
        return "UNKNOWN", "legacy report has no generated_at timestamp; capabilities are not applied"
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


def assess_mtproxyl_runtime_report(report: Any) -> dict[str, Any]:
    if not isinstance(report, dict) or report.get("inspector") != EXPECTED_INSPECTOR:
        return _unknown()
    if report.get("schema_version") != 1:
        return _unknown()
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
    if freshness != "FRESH":
        note = freshness_note or "runtime report freshness cannot be established"
        return {
            "valid": True,
            "applicable": False,
            "freshness": freshness,
            "capabilities": {
                "configuration_validity": "UNKNOWN",
                "backend_readiness": "UNKNOWN",
                "proxy_protocol_compatibility": "UNKNOWN",
                "traffic_acceptance": "UNKNOWN",
            },
            "evidence": [f"MTProxyL runtime report structurally validated: {expected_status}", note,
                         "runtime capabilities were not applied"],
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
        f"runtime report freshness: {freshness}",
        f"HAProxy syntax evidence: {config}",
        (f"backend TCP probes: {len(backend_levels)}; result={backend}"
         if backend_levels else "no backend TCP probe evidence"),
        "PROXY Protocol negotiation is not tested by this inspector",
        "client traffic acceptance is not tested by this inspector",
    ]
    return {
        "valid": True,
        "applicable": True,
        "freshness": freshness,
        "capabilities": {
            "configuration_validity": config,
            "backend_readiness": backend,
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        },
        "evidence": evidence,
    }
