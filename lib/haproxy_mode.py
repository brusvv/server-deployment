"""Fail-closed HAProxy mode resolution; this module never changes host state."""
from collections.abc import Mapping
from typing import Any

VALID_PROVIDERS = frozenset({"MTPROXYL_MANAGED", "EXTERNAL_HAPROXY"})
LEGACY_UNIT = "mtproxyl-haproxy.service"


def _legacy_proven(runtime: Any) -> tuple[bool, str]:
    if not isinstance(runtime, Mapping) or not isinstance(runtime.get("units"), list):
        return False, "runtime inventory is missing or malformed"
    units = runtime["units"]
    matches = [u for u in units if isinstance(u, Mapping) and u.get("unit") == LEGACY_UNIT]
    if len(matches) != 1:
        return False, "MTProxyL HAProxy unit is not uniquely identified"
    unit = matches[0]
    if unit.get("status") != "ACTIVE" or unit.get("binary_binding") != "MATCH":
        return False, "MTProxyL unit or executable identity is not verified"
    if unit.get("config_binding") != "PROCESS":
        return False, "running process configuration is not verified"
    process = unit.get("process")
    if not isinstance(process, Mapping) or process.get("available") is not True:
        return False, "active MTProxyL process identity is unavailable"
    executable = process.get("executable")
    if not isinstance(executable, str) or not executable.startswith("/opt/mtproxyl-haproxy/"):
        return False, "running executable is not in the MTProxyL-owned directory"
    paths = unit.get("effective_config_paths")
    if (not isinstance(paths, list) or len(paths) != 1 or not isinstance(paths[0], str)
            or not paths[0].startswith(("/opt/mtproxyl/", "/opt/mtproxyl-haproxy/"))):
        return False, "running configuration is not in an MTProxyL-owned directory"
    unit_paths = unit.get("unit_config_paths")
    if not isinstance(unit_paths, list) or unit_paths != paths:
        return False, "systemd unit and running process config paths do not match"
    if not isinstance(unit.get("listeners"), list) or not unit["listeners"]:
        return False, "no listener is attributed to the MTProxyL unit"
    if any(isinstance(u, Mapping) and u is not unit and u.get("status") == "ACTIVE"
           and u.get("listeners") for u in units):
        return False, "another active HAProxy unit also owns listeners"
    return True, "MTProxyL unit, process, config and listener ownership verified"


def resolve_ingress_provider(config: Any, runtime: Any = None, *, new_install: bool = False) -> dict[str, Any]:
    """Resolve explicit INGRESS_PROVIDER; default only for new installs; never infer EXTERNAL_HAPROXY."""
    if not isinstance(config, Mapping):
        return {"status": "INVALID_CONFIG", "provider": None, "source": "CONFIG"}
    value = config.get("INGRESS_PROVIDER", "")
    if value is not None and not isinstance(value, str):
        return {"status": "INVALID_CONFIG", "provider": None, "source": "CONFIG"}
    value = value.strip() if isinstance(value, str) else ""
    if value:
        if value not in VALID_PROVIDERS:
            return {"status": "INVALID_CONFIG", "provider": None, "source": "CONFIG"}
        conflict = _provider_conflict(runtime, value)
        if conflict:
            return {"status": "RUNTIME_CONFLICT", "provider": None, "source": "RUNTIME",
                    "requested_provider": value, "reason": conflict}
        return {"status": "RESOLVED", "provider": value, "source": "CONFIG"}
    if new_install:
        return {"status": "RESOLVED", "provider": "MTPROXYL_MANAGED", "source": "NEW_INSTALL_DEFAULT"}
    proven, reason = _legacy_proven(runtime)
    if proven:
        return {"status": "RESOLVED", "provider": "MTPROXYL_MANAGED", "source": "VERIFIED_LEGACY_RUNTIME",
                "reason": reason}
    return {"status": "AMBIGUOUS_LEGACY", "provider": None, "source": "RUNTIME", "reason": reason}



def is_new_install(runtime: Any, *, mtproxyl_footprint: bool) -> bool:
    """Only treat a host as new when discovery succeeded and no known HAProxy unit exists."""
    if mtproxyl_footprint or not isinstance(runtime, Mapping):
        return False
    if runtime.get("read_only") is not True or runtime.get("listener_inventory_status") != "OBSERVED":
        return False
    units = runtime.get("units")
    if not isinstance(units, list) or not units:
        return False
    return all(
        isinstance(unit, Mapping) and unit.get("status") == "NOT_FOUND"
        for unit in units
    )



def _provider_conflict(runtime: Any, provider: str) -> str:
    """Reject explicit mode choices that contradict observed active listener ownership."""
    if not isinstance(runtime, Mapping) or not isinstance(runtime.get("units"), list):
        return ""
    for unit in runtime["units"]:
        if not isinstance(unit, Mapping):
            return "runtime inventory contains a malformed unit record"
        status = unit.get("status")
        name = unit.get("unit", "unnamed")
        if status not in {"ACTIVE", "INACTIVE", "FAILED", "NOT_FOUND"}:
            return f"runtime ownership is not conclusive for unit: {name}"
        if status != "ACTIVE":
            continue
        if provider == "MTPROXYL_MANAGED" and name != LEGACY_UNIT:
            listeners = unit.get("listeners")
            if not isinstance(listeners, list):
                return f"listener ownership is unavailable for active HAProxy unit: {name}"
            if listeners:
                return f"another active HAProxy unit owns listeners: {name}"
            # An active but listener-free unit (for example, an installed distro
            # haproxy.service with an empty config) does not own an ingress socket.
            # Do not block the MTProxyL-managed mode on service state alone.
        if provider == "MTPROXYL_MANAGED" and name == LEGACY_UNIT:
            proven, reason = _legacy_proven(runtime)
            if not proven:
                return f"active MTProxyL unit identity is not verified: {reason}"
        if provider == "EXTERNAL_HAPROXY" and name == LEGACY_UNIT:
            return "the MTProxyL-managed HAProxy unit is still active"
    return ""
