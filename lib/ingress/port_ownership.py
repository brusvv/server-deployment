"""Address-family-aware HAProxy bind ownership evaluation.

This module is pure policy: it does not inspect the host or change listeners.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Any


class PortPlanError(ValueError):
    """The candidate bind plan or listener evidence is malformed."""


def _parse_endpoint(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise PortPlanError(f"{label} endpoint must be an object")
    protocol = value.get("protocol", "tcp")
    if not isinstance(protocol, str) or protocol.lower() not in {"tcp", "udp"}:
        raise PortPlanError(f"{label} endpoint protocol must be tcp or udp")
    port = value.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise PortPlanError(f"{label} endpoint port must be an integer in 1..65535")
    raw_address = value.get("address", value.get("host"))
    if not isinstance(raw_address, str) or not raw_address.strip():
        raise PortPlanError(f"{label} endpoint address is required")
    raw_address = raw_address.strip()
    if raw_address == "*":
        address = None
        family = "any"
    else:
        try:
            address = ipaddress.ip_address(raw_address.split("%", 1)[0].strip("[]"))
        except ValueError as exc:
            raise PortPlanError(f"{label} endpoint address must be an IP literal or '*'") from exc
        family = "ipv4" if address.version == 4 else "ipv6"
    owner = value.get("owner")
    if owner is not None and (not isinstance(owner, str) or not owner.strip()):
        raise PortPlanError(f"{label} endpoint owner must be a non-empty string when supplied")
    return {"protocol": protocol.lower(), "port": port, "address": address,
            "address_text": raw_address, "family": family, "owner": owner}


def endpoints_overlap(left: Mapping[str, Any], right: Mapping[str, Any], *,
                      ipv6_v6only: bool | None = None) -> tuple[bool, str]:
    """Return whether two TCP/UDP endpoints may claim the same socket space.

    Unknown IPv6 dual-stack behavior is treated conservatively for an IPv6
    wildcard against an IPv4 endpoint.
    """
    if left["protocol"] != right["protocol"] or left["port"] != right["port"]:
        return False, "different_protocol_or_port"
    a, b = left["address"], right["address"]
    if a is None or b is None:
        return True, "wildcard_overlap"
    if a.version == b.version:
        if a.is_unspecified or b.is_unspecified:
            return True, "wildcard_overlap"
        if a == b:
            return True, "same_family_address_overlap"
        return False, "different_specific_addresses"
    v6, v4 = (a, b) if a.version == 6 else (b, a)
    if v6.ipv4_mapped is not None:
        if v6.ipv4_mapped.is_unspecified or v4.is_unspecified or v6.ipv4_mapped == v4:
            return True, "ipv4_mapped_ipv6_overlap"
        return False, "different_specific_addresses"
    if v6.is_unspecified:
        if ipv6_v6only is True:
            return False, "ipv6_v6only_separates_families"
        return True, "ipv6_dual_stack_overlap_unknown" if ipv6_v6only is None else "ipv6_dual_stack_overlap"
    return False, "different_address_families"


def assess_bind_plan(candidate_binds: Any, listeners: Any, *,
                     ipv6_v6only: bool | None = None,
                     allow_same_owner: bool = False) -> dict[str, Any]:
    """Compare proposed binds with observed listeners; unknown ownership fails closed."""
    if not isinstance(candidate_binds, list) or not candidate_binds:
        raise PortPlanError("candidate_binds must be a non-empty list")
    if not isinstance(listeners, list):
        raise PortPlanError("listeners must be a list")
    if ipv6_v6only not in (True, False, None):
        raise PortPlanError("ipv6_v6only must be true, false or null")
    if not isinstance(allow_same_owner, bool):
        raise PortPlanError("allow_same_owner must be a boolean")
    candidates = [_parse_endpoint(item, label=f"candidate[{i}]")
                  for i, item in enumerate(candidate_binds)]
    if any(item.get("owner") is None for item in candidates):
        raise PortPlanError("every candidate bind must declare its owner")
    observed = [_parse_endpoint(item, label=f"listener[{i}]")
                for i, item in enumerate(listeners)]
    conflicts: list[dict[str, Any]] = []
    for i, left in enumerate(candidates):
        for j in range(i + 1, len(candidates)):
            right = candidates[j]
            overlap, reason = endpoints_overlap(left, right, ipv6_v6only=ipv6_v6only)
            if not overlap:
                continue
            if allow_same_owner and left.get("owner") == right.get("owner"):
                continue
            conflicts.append({
                "candidate_index": i, "candidate_pair_index": j,
                "candidate": left["address_text"] + ":" + str(left["port"]),
                "listener": right["address_text"] + ":" + str(right["port"]),
                "candidate_owner": left.get("owner"),
                "listener_owner": right.get("owner"),
                "reason": "candidate_bind_overlap:" + reason,
                "ownership_state": "CANDIDATE_PLAN",
            })
    for i, candidate in enumerate(candidates):
        for j, existing in enumerate(observed):
            overlap, reason = endpoints_overlap(candidate, existing, ipv6_v6only=ipv6_v6only)
            if not overlap:
                continue
            existing_owners = existing.get("owner")
            if existing_owners is None:
                owners = listeners[j].get("owner_units")
                if isinstance(owners, list) and len(owners) == 1 and isinstance(owners[0], str):
                    existing_owners = owners[0]
            same_owner = bool(candidate.get("owner") and existing_owners == candidate["owner"])
            if same_owner and allow_same_owner:
                continue
            conflicts.append({
                "candidate_index": i, "listener_index": j,
                "candidate": candidate["address_text"] + ":" + str(candidate["port"]),
                "listener": existing["address_text"] + ":" + str(existing["port"]),
                "candidate_owner": candidate.get("owner"),
                "listener_owner": existing_owners,
                "reason": "same_owner_existing_listener" if same_owner else reason,
                "ownership_state": listeners[j].get("ownership_state", "UNKNOWN"),
            })
    status = "CONFLICT" if conflicts else "READY"
    return {"status": status, "candidate_count": len(candidates),
            "listener_count": len(observed), "conflicts": conflicts,
            "ipv6_v6only": ipv6_v6only,
            "evidence": "pure address-family-aware comparison; no host state was changed"}
