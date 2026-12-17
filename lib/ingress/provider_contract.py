#!/usr/bin/env python3
"""Provider-neutral, read-only ingress provider assessment contract.

This module evaluates discovery evidence only. It never adopts a provider,
changes a service, validates a live backend, or claims traffic acceptance.
"""
from __future__ import annotations

from typing import Any

from lib.ingress.runtime_evidence import assess_mtproxyl_runtime_report

PROVIDER_IDS = ("MTPROXYL_MANAGED", "EXTERNAL_HAPROXY")


class IngressProvider:
    """Base adapter that maps generic discovery evidence to a stable contract."""

    provider_id = ""

    def candidate_kind(self) -> str:
        return f"{self.provider_id}_CANDIDATE"

    def inspect(
        self,
        selected_provider: dict[str, str],
        candidates: list[dict[str, Any]],
        listeners: list[dict[str, Any]],
        warnings: list[str],
        runtime_report: Any = None,
        runtime_config_binding: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        matches = [row for row in candidates if row.get("provider_candidate") == self.candidate_kind()]
        units = {row.get("unit") for row in matches}
        owned_listeners = [
            row for row in listeners
            if units.intersection(row.get("owner_units", []))
        ]
        selection_source = selected_provider.get("source", "not_configured")
        if selection_source.startswith("invalid_value:"):
            selection_state = "INVALID_SELECTION"
        elif selection_source == "unreadable":
            selection_state = "CONFIG_UNREADABLE"
        elif selected_provider.get("value") not in PROVIDER_IDS:
            selection_state = "UNCONFIGURED"
        else:
            selection_state = "CONFIGURED"
        configured = selection_state == "CONFIGURED" and selected_provider.get("value") == self.provider_id
        detected = bool(matches)
        active = [row for row in matches if row.get("active_state") == "active"]

        if len(matches) > 1:
            status = "AMBIGUOUS_CANDIDATES"
        elif not matches:
            status = "NOT_DETECTED"
        elif not active:
            status = "INACTIVE_CANDIDATE"
        elif selection_state in {"INVALID_SELECTION", "CONFIG_UNREADABLE"}:
            status = selection_state
        elif not configured:
            status = "DETECTED_NOT_SELECTED"
        else:
            status = "CANDIDATE_PRESENT_NOT_ADOPTED"

        if not owned_listeners:
            ownership = "UNKNOWN"
        elif all(row.get("ownership_state") == "VERIFIED_SYSTEMD_CGROUP" for row in owned_listeners):
            ownership = "VERIFIED_SYSTEMD_CGROUP"
        elif any(row.get("ownership_state") == "CONFLICT" for row in owned_listeners):
            ownership = "CONFLICT"
        else:
            ownership = "UNVERIFIED"

        listener_probe_ok = not any(item.startswith("listener_discovery_") for item in warnings)
        unit_probe_ok = not any(item.startswith(("systemd_unit_discovery_", "systemd_unit_show_")) for item in warnings)
        cgroup_evidence = (
            "PASS" if ownership == "VERIFIED_SYSTEMD_CGROUP"
            else "WARN" if ownership in {"CONFLICT", "UNVERIFIED"}
            else "UNKNOWN"
        )
        capabilities = {
            "process_discovery": "PASS" if unit_probe_ok else "UNKNOWN",
            "listener_discovery": "PASS" if listener_probe_ok else "UNKNOWN",
            "systemd_cgroup_ownership": cgroup_evidence,
            # Discovery alone cannot prove these end-to-end properties.
            "configuration_validity": "UNKNOWN",
            "backend_readiness": "UNKNOWN",
            "proxy_protocol_compatibility": "UNKNOWN",
            "traffic_acceptance": "UNKNOWN",
        }
        runtime_evidence = None
        if self.provider_id == "MTPROXYL_MANAGED" and runtime_report is not None:
            runtime_evidence = assess_mtproxyl_runtime_report(
                runtime_report, expected_config_binding=runtime_config_binding
            )
            if runtime_evidence["applicable"]:
                capabilities.update(runtime_evidence["capabilities"])

        evidence = []
        if runtime_evidence is not None:
            evidence.extend(runtime_evidence["evidence"])
        for candidate in matches:
            evidence.extend(candidate.get("evidence", []))
        if owned_listeners:
            evidence.extend(
                f"listener {row.get('host')}:{row.get('port')} ownership={row.get('ownership_state')}"
                for row in owned_listeners
            )
        if not detected:
            evidence.append("no matching provider candidate was discovered")
        if not listener_probe_ok or not unit_probe_ok:
            evidence.extend(item for item in warnings if item.startswith(("listener_discovery_", "systemd_unit_discovery_", "systemd_unit_show_")))
        evidence.append("configuration, backend, PROXY Protocol and traffic acceptance are not inferred")

        return {
            "provider_id": self.provider_id,
            "configured": configured,
            "selection_state": selection_state,
            "detected": detected,
            "ownership": ownership,
            "capabilities": capabilities,
            "evidence": sorted(set(evidence)),
            "status": status,
            "adoption": "NOT_PERFORMED",
            "candidate_units": sorted(units),
            "runtime_evidence_valid": bool(runtime_evidence and runtime_evidence["valid"]),
            "runtime_evidence_freshness": runtime_evidence["freshness"] if runtime_evidence else "NOT_SUPPLIED",
            "runtime_evidence_applied": bool(runtime_evidence and runtime_evidence["applicable"]),
            "runtime_config_binding_status": runtime_evidence["config_binding_status"] if runtime_evidence else "NOT_SUPPLIED",
        }


class MtproxylManagedIngressProvider(IngressProvider):
    provider_id = "MTPROXYL_MANAGED"


class ExternalHaproxyProvider(IngressProvider):
    provider_id = "EXTERNAL_HAPROXY"


def assess_providers(
    selected_provider: dict[str, str],
    candidates: list[dict[str, Any]],
    listeners: list[dict[str, Any]],
    warnings: list[str],
    runtime_report: Any = None,
    runtime_config_binding: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    adapters = (MtproxylManagedIngressProvider(), ExternalHaproxyProvider())
    return [
        adapter.inspect(selected_provider, candidates, listeners, warnings,
                        runtime_report, runtime_config_binding)
        for adapter in adapters
    ]
