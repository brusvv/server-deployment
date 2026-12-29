#!/usr/bin/env python3
"""Read-only selection of the Xray Config Profile run by this server's Node.

Identity chain, all from GET requests: a local interface address equals a Panel
Node address, and that Node's ``configProfile.activeConfigProfileUuid`` names
the profile. A profile name or list position is never evidence.

Config Profiles carry no format field in the Panel API, so the format is
established from the profile's own config structure. Subscription Template
UUIDs (``Host.xrayJsonTemplateUuid``) are a different namespace and are only
reported, never used to select a profile.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import socket
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import remnawave_api  # noqa: E402
from routing import server_guard  # noqa: E402

NODES_PATH = "/api/nodes"
HOSTS_PATH = "/api/hosts"
CONSUMERS = ("config-profiles", "route-inspector", "client-host-inspector")
XRAY_JSON = "XRAY_JSON"
NODE_OVERRIDE_ENV = "SD_LOCAL_NODE_UUID"


class ProfileSelectionError(RuntimeError):
    """The local Node's Config Profile cannot be proven."""


def _text(english: str, russian: str) -> str:
    return server_guard._operator_text(english, russian)


def classify_config_format(config: Any) -> str:
    """Return XRAY_JSON only for a structurally unambiguous Xray core config."""
    if not isinstance(config, dict):
        return "UNKNOWN"
    if "proxies" in config or "proxy-groups" in config:
        return "MIHOMO_OR_CLASH"
    inbounds, outbounds = config.get("inbounds"), config.get("outbounds")
    if not isinstance(inbounds, list) or not isinstance(outbounds, list):
        return "UNKNOWN"
    entries = inbounds + outbounds
    if not inbounds or not outbounds or not all(isinstance(item, dict) for item in entries):
        return "UNKNOWN"
    if "route" in config or any("type" in item and "protocol" not in item for item in entries):
        return "SINGBOX"
    if all(isinstance(item.get("protocol"), str) and item["protocol"] for item in entries):
        return XRAY_JSON
    return "UNKNOWN"


def local_interface_addresses() -> set[str]:
    try:
        result = subprocess.run(
            ["ip", "-j", "address", "show"], capture_output=True, text=True,
            check=True, timeout=10,
        )
        links = json.loads(result.stdout)
        return {
            str(ipaddress.ip_address(info["local"]))
            for link in links for info in link.get("addr_info", [])
            if info.get("local")
        }
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ProfileSelectionError(f"cannot read local interface addresses: {exc}") from exc


def _host_addresses(value: str) -> set[str]:
    try:
        return {str(ipaddress.ip_address(value.strip("[]")))}
    except ValueError:
        pass
    try:
        return {
            str(ipaddress.ip_address(item[4][0].split("%", 1)[0]))
            for item in socket.getaddrinfo(value, None, type=socket.SOCK_STREAM)
        }
    except (OSError, UnicodeError, ValueError):
        return set()


def _panel_is_local(url: str, local: set[str], resolve: Callable[[str], set[str]]) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    if host == "localhost":
        return True
    addresses = resolve(host)
    return bool(addresses) and all(
        ipaddress.ip_address(item).is_loopback or item in local for item in addresses
    )


def _address_is_local(
    address: str, local: set[str], panel_local: bool, resolve: Callable[[str], set[str]],
) -> bool:
    addresses = resolve(address)
    if not addresses:
        return False
    for item in addresses:
        parsed = ipaddress.ip_address(item)
        if item not in local and not parsed.is_loopback:
            return False
        # Loopback, docker-bridge and private addresses exist on many machines:
        # they identify this server only when the Panel itself runs here.
        if not parsed.is_global and not panel_local:
            return False
    return True


def _canonical_uuid(value: Any, label: str) -> str:
    if not isinstance(value, str) or not server_guard._UUID_RE.fullmatch(value):
        raise ProfileSelectionError(f"Panel returned an invalid {label} UUID")
    return value.lower()


def discover_candidates(
    *,
    state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
    api_call_fn: Callable | None = None,
    local_addresses: set[str] | None = None,
    resolve: Callable[[str], set[str]] = _host_addresses,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return (proven candidates, reasons for everything rejected)."""
    panel = remnawave_api.get_managed_config(
        state_file, consumers=CONSUMERS, api_call_fn=api_call_fn,
    )
    if not isinstance(panel, dict) or not panel.get("token"):
        raise ProfileSelectionError("shared Remnawave API credentials are not configured")

    def get(path: str) -> Any:
        return server_guard._api_call(panel, "GET", path, api_call_fn=api_call_fn)

    profiles = {
        item["uuid"]: item["name"]
        for item in server_guard.list_server_guard_profiles(state_file, api_call_fn=api_call_fn)
    }
    nodes = get(NODES_PATH)
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes")
    if not isinstance(nodes, list) or any(not isinstance(item, dict) for item in nodes):
        raise ProfileSelectionError("Panel API response is incompatible; expected Node list")

    override = os.environ.get(NODE_OVERRIDE_ENV, "").strip().lower()
    local = local_interface_addresses() if local_addresses is None else set(local_addresses)
    panel_local = _panel_is_local(str(panel.get("url") or ""), local, resolve)
    reasons: list[str] = []
    assigned: dict[str, list[dict[str, str]]] = {}
    for node in nodes:
        node_uuid = _canonical_uuid(node.get("uuid"), "Node")
        label = f"Node {node.get('name')!r} [{node_uuid}]"
        address = str(node.get("address") or "")
        if override:
            if node_uuid != override:
                continue
            basis = f"operator-declared {NODE_OVERRIDE_ENV}"
        elif _address_is_local(address, local, panel_local, resolve):
            basis = f"Node address {address} is assigned to this server"
        else:
            reasons.append(f"{label}: address {address!r} is not proven to be this server")
            continue
        if node.get("isDisabled") is not False:
            reasons.append(f"{label}: disabled or status unknown")
            continue
        assignment = node.get("configProfile")
        active = assignment.get("activeConfigProfileUuid") if isinstance(assignment, dict) else None
        if not active:
            reasons.append(f"{label}: no active Config Profile")
            continue
        assigned.setdefault(_canonical_uuid(active, "active Config Profile"), []).append(
            {"uuid": node_uuid, "name": str(node.get("name") or ""), "basis": basis}
        )

    if not assigned:
        return [], reasons

    hosts = get(HOSTS_PATH)
    if not isinstance(hosts, list) or any(not isinstance(item, dict) for item in hosts):
        raise ProfileSelectionError("Panel API response is incompatible; expected Host list")

    candidates = []
    for profile_uuid, local_nodes in sorted(assigned.items()):
        if profile_uuid not in profiles:
            reasons.append(f"Config Profile {profile_uuid}: not present in the profile list")
            continue
        name = profiles[profile_uuid]
        detail = server_guard._get_profile(panel, profile_uuid, name, api_call_fn=api_call_fn)
        config = detail["config"]
        config_format = classify_config_format(config)
        label = f"Config Profile {name!r} [{profile_uuid}]"
        if config_format != XRAY_JSON:
            reasons.append(f"{label}: format {config_format}, not {XRAY_JSON}")
            continue
        outbounds = server_guard.inspect_server_xray_config(config)["required_outbounds"]
        invalid = sorted(tag for tag, item in outbounds.items() if not item["valid"])
        if invalid:
            reasons.append(f"{label}: required outbound missing or wrong protocol: {', '.join(invalid)}")
            continue
        listed = detail.get("nodes")
        if isinstance(listed, list) and listed:
            listed_uuids = {str(item.get("uuid", "")).lower() for item in listed if isinstance(item, dict)}
            if not listed_uuids.issuperset(node["uuid"] for node in local_nodes):
                reasons.append(f"{label}: Node assignment differs between /api/nodes and the profile")
                continue
        bound = [
            host for host in hosts
            if host.get("isDisabled") is False and host.get("isHidden") is False
            and isinstance(host.get("inbound"), dict)
            and str(host["inbound"].get("configProfileUuid") or "").lower() == profile_uuid
        ]
        candidates.append({
            "uuid": profile_uuid,
            "name": name,
            "format": config_format,
            "nodes": local_nodes,
            "enabled_visible_hosts": len(bound),
            "host_template_uuids": sorted({
                str(host["xrayJsonTemplateUuid"]) for host in bound
                if host.get("xrayJsonTemplateUuid")
            }),
        })
    return candidates, reasons


def describe(candidate: dict[str, Any]) -> str:
    nodes = "; ".join(
        f"{node['name']!r} [{node['uuid']}] — {node['basis']}" for node in candidate["nodes"]
    )
    return (
        f"{candidate['name']} [{candidate['uuid']}] format={candidate['format']}\n"
        f"     local Node: {nodes}\n"
        f"     enabled visible Hosts bound to this profile: {candidate['enabled_visible_hosts']}"
    )


def select(
    *, input_fn: Callable[[str], str], output_fn: Callable[[str], None] = print, **discovery: Any,
) -> dict[str, Any] | None:
    """Pick the only proven candidate; ask when several; fail closed when none."""
    candidates, reasons = discover_candidates(**discovery)
    if not candidates:
        detail = "\n".join(f"  - {item}" for item in reasons) or "  - Panel returned no Nodes"
        raise ProfileSelectionError(_text(
            "No Config Profile can be tied to a Node on this server:\n" + detail
            + f"\nIf this server's Node is behind NAT, set {NODE_OVERRIDE_ENV} to its exact UUID.",
            "Ни один Config Profile не удалось связать с Node на этом сервере:\n" + detail
            + f"\nЕсли Node этого сервера находится за NAT, задай {NODE_OVERRIDE_ENV} с её точным UUID.",
        ))
    if len(candidates) == 1:
        chosen = candidates[0]
        output_fn(_text("Config Profile selected automatically:", "Config Profile выбран автоматически:"))
        output_fn("  " + describe(chosen))
    else:
        output_fn(_text(
            "Several Config Profiles are proven for this server; choose one:",
            "Для этого сервера подтверждено несколько Config Profile; выбери один:",
        ))
        for index, candidate in enumerate(candidates, start=1):
            output_fn(f"  {index}. {describe(candidate)}")
        answer = input_fn(_text("Number [0 to cancel]: ", "Номер [0 — отмена]: ")).strip()
        if not answer.isdecimal() or not 1 <= int(answer) <= len(candidates):
            return None
        chosen = candidates[int(answer) - 1]
    return {
        **chosen,
        "candidate_uuids": [item["uuid"] for item in candidates],
        "candidate_bindings": [_binding(item) for item in candidates],
    }


def _binding(candidate: dict[str, Any]) -> str:
    """A profile together with the local Nodes that prove it."""
    nodes = "+".join(sorted(node["uuid"] for node in candidate["nodes"]))
    return f"{candidate['uuid']}@{nodes}"


def verify(
    *, profile_uuid: str, name: str, config_format: str, candidate_bindings: list[str],
    **discovery: Any,
) -> dict[str, Any]:
    """Re-run discovery and reject a selection whose evidence has changed."""
    candidates, _reasons = discover_candidates(**discovery)
    current = {item["uuid"]: item for item in candidates}
    chosen = current.get(profile_uuid)
    if (
        chosen is None
        or chosen["name"] != name
        or chosen["format"] != config_format
        or sorted(map(_binding, current.values())) != sorted(candidate_bindings)
    ):
        raise ProfileSelectionError(_text(
            "The Config Profile selection is stale (name, format or Node assignment changed). Run the stage again.",
            "Выбор Config Profile устарел (изменились имя, формат или назначение Node). Запусти этап повторно.",
        ))
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("select", "verify"))
    parser.add_argument("--state-file", default=str(remnawave_api.DEFAULT_STATE_FILE))
    parser.add_argument("--result-file")
    parser.add_argument("--uuid")
    parser.add_argument("--name")
    parser.add_argument("--format")
    parser.add_argument("--candidates")
    args = parser.parse_args(argv)
    try:
        if args.action == "verify":
            if not (args.uuid and args.name and args.format and args.candidates):
                parser.error("verify requires --uuid, --name, --format and --candidates")
            verify(
                profile_uuid=args.uuid, name=args.name, config_format=args.format,
                candidate_bindings=args.candidates.split(","), state_file=args.state_file,
            )
            return 0
        if not args.result_file:
            parser.error("select requires --result-file")
        result = select(input_fn=input, state_file=args.state_file)
        if result is None:
            return 10
        # Four lines: names are validated to contain no control characters.
        Path(args.result_file).write_text("".join(f"{line}\n" for line in (
            result["uuid"], result["name"], result["format"],
            ",".join(result["candidate_bindings"]),
        )), encoding="utf-8")
        return 0
    except (EOFError, KeyboardInterrupt):
        return 10
    except (
        ProfileSelectionError, server_guard.ServerGuardError,
        server_guard.ServerGuardAPIError, remnawave_api.RemnawaveAPIError,
    ) as exc:
        print(f"{_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
