#!/usr/bin/env python3
"""Read-only validation of a Remnawave Config Profile's Xray loopback inbound."""
from __future__ import annotations

import ipaddress
from typing import Any


def inspect_profile(
    profile: dict[str, Any],
    *,
    loopback_host: str = "127.0.0.1",
    loopback_port: int = 1443,
) -> dict[str, Any]:
    """Inspect one fetched profile without exposing or mutating its full config."""
    name = profile.get("name") if isinstance(profile, dict) else None
    uuid = profile.get("uuid") if isinstance(profile, dict) else None
    config = profile.get("config") if isinstance(profile, dict) else None
    raw_nodes = profile.get("nodes", []) if isinstance(profile, dict) else []
    nodes = [
        {"name": item.get("name"), "countryCode": item.get("countryCode")}
        for item in raw_nodes
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ] if isinstance(raw_nodes, list) else []
    profile_summary = {"name": name, "uuid": uuid, "nodes": nodes}
    try:
        expected_loopback = ipaddress.ip_address(loopback_host).is_loopback
    except (TypeError, ValueError):
        expected_loopback = False
    if not expected_loopback:
        return {
            "status": "NOT_READY",
            "profile": profile_summary,
            "detail": "Configured Xray listen host is not a loopback IP address.",
            "inbound": None,
        }
    if (
        not isinstance(loopback_port, int)
        or isinstance(loopback_port, bool)
        or not 1 <= loopback_port <= 65535
    ):
        return {
            "status": "NOT_READY",
            "profile": profile_summary,
            "detail": "Configured Xray loopback port is outside the valid TCP range.",
            "inbound": None,
        }
    if not isinstance(config, dict):
        return {
            "status": "NOT_READY",
            "profile": profile_summary,
            "detail": "Config Profile response has no config object; refusing to infer settings.",
            "inbound": None,
        }

    inbounds = config.get("inbounds")
    if not isinstance(inbounds, list):
        return {
            "status": "NOT_READY",
            "profile": profile_summary,
            "detail": "Config Profile config has no inbounds array; response shape is unsupported.",
            "inbound": None,
        }

    matches = [
        item for item in inbounds
        if isinstance(item, dict)
        and isinstance(item.get("port"), (int, float))
        and not isinstance(item.get("port"), bool)
        and item.get("port") == loopback_port
    ]
    if len(matches) != 1:
        return {
            "status": "NOT_READY",
            "profile": profile_summary,
            "detail": (
                f"Expected exactly one Xray inbound on port {loopback_port}; "
                f"found {len(matches)}."
            ),
            "inbound": None,
        }

    inbound = matches[0]
    listen = inbound.get("listen")
    stream = inbound.get("streamSettings")
    sockopt = stream.get("sockopt") if isinstance(stream, dict) else None
    proxy_protocol = sockopt.get("acceptProxyProtocol") if isinstance(sockopt, dict) else None
    checks = {
        "listen": {
            "status": "PASS" if listen == loopback_host else "NOT_READY",
            "expected": loopback_host,
            "actual": listen,
        },
        "acceptProxyProtocol": {
            "status": "PASS" if proxy_protocol is True else "NOT_READY",
            "expected": True,
            "actual": proxy_protocol,
        },
    }
    passed = all(item["status"] == "PASS" for item in checks.values())
    return {
        "status": "PASS" if passed else "NOT_READY",
        "profile": profile_summary,
        "detail": (
            "Loopback inbound configuration matches the required host and PROXY protocol."
            if passed else
            "Loopback inbound exists, but one or more required settings do not match."
        ),
        "inbound": {
            "tag": inbound.get("tag"),
            "protocol": inbound.get("protocol"),
            "port": inbound.get("port"),
            "checks": checks,
        },
    }
