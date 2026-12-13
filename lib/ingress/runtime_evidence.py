#!/usr/bin/env python3
"""Strict adapter for MTProxyL runtime-inspector evidence.

Only maps checks explicitly emitted by mtproxyl.runtime.inspect. It does not
infer PROXY negotiation or client traffic acceptance from config/TCP checks.
"""
from __future__ import annotations

from typing import Any

LEVELS = ("PASS", "WARN", "BLOCK")
EXPECTED_INSPECTOR = "mtproxyl.runtime.inspect"


def assess_mtproxyl_runtime_report(report: Any) -> dict[str, Any]:
    unknown = {
        "valid": False,
        "capabilities": {
            "configuration_validity": "UNKNOWN",
            "backend_readiness": "UNKNOWN",
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        },
        "evidence": ["runtime report unavailable or invalid; no runtime capabilities inferred"],
    }
    if not isinstance(report, dict) or report.get("inspector") != EXPECTED_INSPECTOR:
        return unknown
    if report.get("schema_version") != 1:
        return unknown
    checks = report.get("checks")
    counts = report.get("counts")
    if not isinstance(checks, list) or not isinstance(counts, dict):
        return unknown

    actual = {level: 0 for level in LEVELS}
    for check in checks:
        if not isinstance(check, dict):
            return unknown
        level, label, detail = check.get("level"), check.get("label"), check.get("detail")
        if level not in LEVELS or not isinstance(label, str) or not label or not isinstance(detail, str):
            return unknown
        actual[level] += 1
    for level in LEVELS:
        value = counts.get(level)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value != actual[level]:
            return unknown
    if set(counts) != set(LEVELS):
        return unknown
    expected_status = ("BLOCKED" if actual["BLOCK"] else
                       "READY WITH WARNINGS" if actual["WARN"] else "READY")
    if report.get("status") != expected_status:
        return unknown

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
        f"HAProxy syntax evidence: {config}",
        (f"backend TCP probes: {len(backend_levels)}; result={backend}"
         if backend_levels else "no backend TCP probe evidence"),
        "PROXY Protocol negotiation is not tested by this inspector",
        "client traffic acceptance is not tested by this inspector",
    ]
    return {
        "valid": True,
        "capabilities": {
            "configuration_validity": config,
            "backend_readiness": backend,
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        },
        "evidence": evidence,
    }
