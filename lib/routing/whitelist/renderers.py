#!/usr/bin/env python3
"""Pure renderers for Remnawave Client Whitelist subscription templates.

This module never calls Remnawave and never writes live templates. API
orchestration, ownership state, previews and apply/rollback belong elsewhere.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json
import re
from typing import Any, Literal

import yaml
from yaml.nodes import MappingNode

from routing.whitelist.dlc import ExpandedClientList


class RendererError(ValueError):
    """A subscription template cannot be safely rendered."""


_XRAY_RULE_PREFIX = "server-deployment:client-whitelist:v1:"
_YAML_MARKERS = {
    "# rw-whitelist-start": "# rw-whitelist-end",
    "# rw-ru-direct-start": "# rw-ru-direct-end",
}
_YAML_END_MARKERS = set(_YAML_MARKERS.values())
_ROOT_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:")
_TOP_RULES = re.compile(r"^rules\s*:\s*(?:#.*)?$")
_TOP_MODE = re.compile(r"^mode\s*:")
_MATCH_RULE = re.compile(r"^\s*-\s*(MATCH|FINAL)\s*,", re.IGNORECASE)


class _UniqueSafeLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader: _UniqueSafeLoader, node: MappingNode, deep: bool = False):
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            if key in mapping:
                raise RendererError(f"duplicate YAML key: {key!r}")
        except TypeError as exc:
            raise RendererError("YAML mapping keys must be scalar/hashable") from exc
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping
)


@dataclass(frozen=True, slots=True)
class RenderedSingbox:
    template: dict[str, Any]
    managed_rules: tuple[dict[str, Any], ...]


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RendererError(f"{label} must be an object")
    return value


def _array(value: Any, label: str) -> list:
    if not isinstance(value, list):
        raise RendererError(f"{label} must be an array")
    return value


def _outbound_map(value: Any, label: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for index, outbound in enumerate(_array(value, label)):
        if not isinstance(outbound, dict):
            raise RendererError(f"{label}[{index}] must be an object")
        tag = outbound.get("tag")
        if not isinstance(tag, str) or not tag:
            raise RendererError(f"{label}[{index}] has no non-empty tag")
        if tag in result:
            raise RendererError(f"{label} contains duplicate outbound tag: {tag}")
        result[tag] = outbound
    return result


def _split_networks(data: ExpandedClientList) -> tuple[list[str], list[str]]:
    ipv4: list[str] = []
    ipv6: list[str] = []
    for value in data.networks:
        address = value.split("/", 1)[0]
        if ":" in address:
            ipv6.append(value)
        else:
            ipv4.append(value)
    return sorted(set(ipv4)), sorted(set(ipv6))


def _ensure_nonempty(data: ExpandedClientList) -> None:
    if not data.suffix_domains and not data.exact_domains and not data.networks:
        raise RendererError("Client Whitelist expansion is empty")


def render_xray_template(
    template: dict[str, Any],
    data: ExpandedClientList,
    *,
    proxy_tag: str = "proxy",
    direct_tag: str = "direct",
    block_tag: str = "block",
    auto_detect_proxy: bool = True,
) -> dict[str, Any]:
    """Render a managed Xray rule block without replacing user rules/outbounds.

    Xray's ruleTag is an informational field with no routing effect and is
    suitable for identifying only rules owned by this renderer.
    """
    _ensure_nonempty(data)
    result = deepcopy(_mapping(template, "Xray template"))
    routing = _mapping(result.setdefault("routing", {}), "Xray routing")
    original_rules = _array(routing.get("rules", []), "Xray routing.rules")
    outbounds = deepcopy(_array(result.get("outbounds", []), "Xray outbounds"))
    existing = _outbound_map(outbounds, "Xray outbounds")
    if len({proxy_tag, direct_tag, block_tag}) != 3:
        raise RendererError("Xray proxy/direct/block outbound tags must be distinct")

    remnawave_directives = result.get("remnawave")
    dynamic_proxy = False
    if proxy_tag == "proxy" and isinstance(remnawave_directives, dict):
        dynamic_proxy = remnawave_directives.get("addVirtualHostAsOutbound") is True
        inject_hosts = remnawave_directives.get("injectHosts")
        if isinstance(inject_hosts, list):
            dynamic_proxy = dynamic_proxy or any(
                isinstance(group, dict) and group.get("tagPrefix") == "proxy"
                for group in inject_hosts
            )
    if proxy_tag not in existing and not dynamic_proxy:
        candidates = [
            (tag, outbound.get("protocol"))
            for tag, outbound in existing.items()
            if tag not in {direct_tag, block_tag}
            and isinstance(outbound.get("protocol"), str)
            and outbound.get("protocol") not in {"freedom", "blackhole", "dns", "dokodemo-door"}
        ]
        if auto_detect_proxy and len(candidates) == 1:
            proxy_tag = candidates[0][0]
        else:
            available = ", ".join(f"{tag} ({protocol})" for tag, protocol in candidates) or "none"
            hint = (
                ' Add root-level `remnawave: {"addVirtualHostAsOutbound": true}` and assign this template to an enabled, visible Host.'
                if not candidates else
                " Set the exact xray_proxy_tag in the private template-selectors.json file."
            )
            raise RendererError(
                f"Xray template has no proxy outbound tagged {proxy_tag!r}. "
                f"Available proxy candidates: {available}.{hint}"
            )
    if direct_tag in existing and existing[direct_tag].get("protocol") not in {"freedom", None}:
        raise RendererError(f"Xray outbound {direct_tag!r} exists but is not freedom")
    if direct_tag not in existing:
        outbounds.append({"tag": direct_tag, "protocol": "freedom", "settings": {}})
    if block_tag in existing and existing[block_tag].get("protocol") not in {"blackhole", None}:
        raise RendererError(f"Xray outbound {block_tag!r} exists but is not blackhole")
    if block_tag not in existing:
        outbounds.append({"tag": block_tag, "protocol": "blackhole", "settings": {}})

    generated: list[dict[str, Any]] = []
    domains = [f"domain:{name}" for name in sorted(set(data.suffix_domains))]
    domains.extend(f"full:{name}" for name in sorted(set(data.exact_domains)))
    if domains:
        generated.append({
            "type": "field",
            "domain": domains,
            "outboundTag": proxy_tag,
            "ruleTag": _XRAY_RULE_PREFIX + "domains",
        })
    if data.networks:
        generated.append({
            "type": "field",
            "ip": sorted(set(data.networks)),
            "outboundTag": proxy_tag,
            "ruleTag": _XRAY_RULE_PREFIX + "cidrs",
        })

    kept: list[dict[str, Any]] = []
    for index, rule in enumerate(original_rules):
        if not isinstance(rule, dict):
            raise RendererError(f"Xray routing.rules[{index}] must be an object")
        rule_tag = rule.get("ruleTag")
        if isinstance(rule_tag, str) and rule_tag.startswith(_XRAY_RULE_PREFIX):
            continue
        kept.append(deepcopy(rule))

    match_keys = {
        "domain", "ip", "port", "sourcePort", "localPort", "user", "inboundTag",
        "protocol", "attrs", "process", "localIP", "sourceIP", "vlessRoute",
        "sourceGeoIP", "geoip", "networkInterface",
    }

    def is_catch_all(rule: dict[str, Any]) -> bool:
        if rule.get("type", "field") != "field":
            return False
        for key in match_keys:
            value = rule.get(key)
            if value not in (None, [], "", {}):
                return False
        network = rule.get("network")
        if network in (None, "", [], "tcp,udp", "udp,tcp", ["tcp", "udp"], ["udp", "tcp"]):
            return True
        return False

    catchall_positions = [
        index for index, rule in enumerate(kept) if is_catch_all(rule)
    ]
    if catchall_positions:
        if len(catchall_positions) != 1 or catchall_positions[0] != len(kept) - 1:
            raise RendererError(
                "Xray template has multiple or non-final catch-all rules"
            )
        catchall = kept[catchall_positions[0]]
        if catchall.get("outboundTag") != direct_tag:
            if catchall.get("outboundTag") != proxy_tag:
                raise RendererError(
                    "Xray template has a catch-all targeting an outbound other than the "
                    "selected proxy or DIRECT; refusing to change an unknown routing policy"
                )
            # Whitelist-only is an explicit proxy-to-DIRECT policy transition.
            # The lifecycle manager snapshots the original template before apply.
            direct_catchall = deepcopy(catchall)
            direct_catchall["outboundTag"] = direct_tag
            kept[catchall_positions[0]] = direct_catchall
    else:
        kept.append({
            "type": "field",
            "network": "tcp,udp",
            "outboundTag": direct_tag,
        })

    routing["domainStrategy"] = "IPOnDemand"
    routing["domainMatcher"] = "hybrid"
    routing["rules"] = generated + kept
    result["routing"] = routing
    result["outbounds"] = outbounds
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def render_singbox_template(
    template: dict[str, Any],
    data: ExpandedClientList,
    *,
    proxy_tag: str = "→ Remnawave",
    direct_tag: str = "direct",
    previous_managed_rules: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> RenderedSingbox:
    """Render sing-box 1.11+ route actions and preserve user-owned rules.

    As sing-box has no Xray-like informational ruleTag, the caller persists
    the exact managed_rules tuple in root-only state. During the next render,
    exactly that number of matching rules is removed; identical extra
    user-owned rules are retained.
    """
    _ensure_nonempty(data)
    result = deepcopy(_mapping(template, "sing-box template"))
    outbounds = deepcopy(_array(result.get("outbounds", []), "sing-box outbounds"))
    outbound_map = _outbound_map(outbounds, "sing-box outbounds")
    if proxy_tag not in outbound_map:
        raise RendererError(f"sing-box template has no proxy outbound {proxy_tag!r}")
    if direct_tag in outbound_map:
        if outbound_map[direct_tag].get("type") != "direct":
            raise RendererError(f"sing-box outbound {direct_tag!r} is not a direct outbound")
    else:
        outbounds.append({"type": "direct", "tag": direct_tag})
    result["outbounds"] = outbounds

    route = _mapping(result.setdefault("route", {}), "sing-box route")
    original_rules = _array(route.get("rules", []), "sing-box route.rules")

    if any(not isinstance(rule, dict) for rule in previous_managed_rules):
        raise RendererError("saved sing-box whitelist ownership state is invalid")
    ownership = Counter(_canonical_json(rule) for rule in previous_managed_rules)
    kept: list[dict[str, Any]] = []
    for index, rule in enumerate(original_rules):
        if not isinstance(rule, dict):
            raise RendererError(f"sing-box route.rules[{index}] must be an object")
        if rule.get("rw-whitelist") is True:
            # Explicit marker from the original client whitelist implementation.
            continue
        signature = _canonical_json(rule)
        if ownership[signature] > 0:
            ownership[signature] -= 1
            continue
        kept.append(deepcopy(rule))
    if any(ownership.values()):
        raise RendererError(
            "saved sing-box whitelist ownership state does not match the current template"
        )

    rule_sets = route.get("rule_set", [])
    clean_rule_sets: list[dict[str, Any]] = []
    for index, rule_set in enumerate(_array(rule_sets, "sing-box route.rule_set")):
        if not isinstance(rule_set, dict):
            raise RendererError(f"sing-box route.rule_set[{index}] must be an object")
        tag = rule_set.get("tag", "")
        if isinstance(tag, str) and (
            tag == "rw-whitelist"
            or tag.startswith("rw-whitelist-")
            or tag.startswith("wl-")
            or tag in {"geosite-ru", "geoip-ru"}
        ):
            continue
        clean_rule_sets.append(rule_set)
    if clean_rule_sets:
        route["rule_set"] = clean_rule_sets
    else:
        route.pop("rule_set", None)

    final = route.get("final", direct_tag)
    if final != direct_tag:
        final_outbound = outbound_map.get(final) if isinstance(final, str) else None
        if not isinstance(final_outbound, dict) or final_outbound.get("type") in {"direct", "block", "dns"}:
            raise RendererError(
                "sing-box route.final targets an unknown or non-proxy outbound; "
                "refusing to change an existing default route"
            )
        # Whitelist-only explicitly changes an existing proxy default to DIRECT.
        # The lifecycle manager keeps the full pre-enable template for restoration.
    route["final"] = direct_tag
    route.setdefault("auto_detect_interface", True)
    route.setdefault("default_domain_resolver", "local")

    generated: list[dict[str, Any]] = []
    domains = sorted(set(data.suffix_domains))
    exact = sorted(set(data.exact_domains))
    if domains or exact:
        domain_rule: dict[str, Any] = {
            "action": "route",
            "outbound": proxy_tag,
        }
        if domains:
            domain_rule["domain_suffix"] = domains
        if exact:
            domain_rule["domain"] = exact
        generated.append(domain_rule)
    if data.networks:
        generated.append({
            "ip_cidr": sorted(set(data.networks)),
            "action": "route",
            "outbound": proxy_tag,
        })
    route["rules"] = generated + kept
    result["route"] = route
    return RenderedSingbox(template=result, managed_rules=tuple(deepcopy(generated)))


def _load_yaml_mapping(raw_yaml: str, kind: str) -> dict[str, Any]:
    try:
        document = yaml.load(raw_yaml, Loader=_UniqueSafeLoader)
    except RendererError:
        raise
    except yaml.YAMLError as exc:
        raise RendererError(f"{kind} template contains invalid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise RendererError(f"{kind} template root must be a mapping")
    if not isinstance(document.get("rules"), list):
        raise RendererError(f"{kind} template must contain a top-level rules array")
    if not isinstance(document.get("proxy-groups"), list):
        raise RendererError(f"{kind} template must contain proxy-groups")
    if not any(
        isinstance(group, dict) and group.get("name") == "→ Remnawave"
        for group in document["proxy-groups"]
    ):
        raise RendererError(f"{kind} template has no proxy group named '→ Remnawave'")
    if any(not isinstance(rule, str) for rule in document["rules"]):
        raise RendererError(f"{kind} template must use scalar string rules")
    return document


def _strip_managed_yaml_blocks(lines: list[str]) -> list[str]:
    cleaned: list[str] = []
    active_end: str | None = None
    for line in lines:
        marker = line.strip()
        if marker in _YAML_MARKERS:
            if active_end is not None:
                raise RendererError("nested Client Whitelist YAML markers")
            active_end = _YAML_MARKERS[marker]
            continue
        if marker in _YAML_END_MARKERS:
            if active_end is None or marker != active_end:
                raise RendererError("unbalanced Client Whitelist YAML markers")
            active_end = None
            continue
        if active_end is None:
            cleaned.append(line)
    if active_end is not None:
        raise RendererError("unterminated Client Whitelist YAML marker block")
    return cleaned


def render_yaml_template(
    raw_yaml: str,
    data: ExpandedClientList,
    *,
    kind: Literal["mihomo", "stash", "clash"],
    proxy_group: str = "→ Remnawave",
    direct_group: str = "DIRECT",
) -> str:
    """Render Mihomo, Stash or Clash without re-serializing user YAML."""
    _ensure_nonempty(data)
    if kind not in {"mihomo", "stash", "clash"}:
        raise RendererError(f"unsupported YAML subscription format: {kind!r}")
    if proxy_group != "→ Remnawave":
        raise RendererError("managed proxy group must be named '→ Remnawave'")

    _load_yaml_mapping(raw_yaml, kind)
    lines = raw_yaml.splitlines()
    rules_indices = [i for i, line in enumerate(lines) if _TOP_RULES.match(line)]
    if len(rules_indices) != 1:
        raise RendererError(f"{kind} template must have exactly one block-style rules key")
    rules_index = rules_indices[0]

    mode_indices = [i for i, line in enumerate(lines) if _TOP_MODE.match(line)]
    if len(mode_indices) > 1:
        raise RendererError(f"{kind} template has duplicate mode keys")
    if mode_indices:
        lines[mode_indices[0]] = "mode: rule"
    else:
        lines.insert(rules_index, "mode: rule")
        rules_index += 1

    end_index = len(lines)
    for index in range(rules_index + 1, len(lines)):
        line = lines[index]
        if line and not line[0].isspace() and not line.lstrip().startswith("#"):
            if _ROOT_KEY.match(line):
                end_index = index
                break

    unowned_lines = _strip_managed_yaml_blocks(lines[rules_index + 1:end_index])
    unowned_yaml = "\n".join(
        lines[:rules_index] + ["rules:"] + unowned_lines + lines[end_index:]
    ) + "\n"
    unowned_doc = _load_yaml_mapping(unowned_yaml, kind)
    rules = unowned_doc["rules"]

    catchalls = [
        index for index, rule in enumerate(rules)
        if rule.split(",", 1)[0].strip().upper() in {"MATCH", "FINAL"}
    ]
    match_line_indices = [
        index for index, line in enumerate(unowned_lines)
        if _MATCH_RULE.match(line)
    ]
    insertion_index = len(unowned_lines)
    if catchalls:
        if len(catchalls) != 1 or catchalls[0] != len(rules) - 1:
            raise RendererError(
                f"{kind} template has multiple or non-final catch-all rules"
            )
        catchall = rules[catchalls[0]]
        fields = [part.strip() for part in catchall.split(",")]
        target = fields[1] if len(fields) >= 2 else "<missing>"
        if target.upper() != direct_group.upper():
            if target != proxy_group:
                raise RendererError(
                    f"{kind} template catch-all {catchall!r} targets {target!r}, not the "
                    f"known Remnawave proxy group {proxy_group!r}; refusing to change an unknown policy"
                )
        if len(match_line_indices) != 1:
            raise RendererError("could not identify the exact raw catch-all rule line")
        insertion_index = match_line_indices[0]
        if target.upper() != direct_group.upper():
            # Convert only the known Full Tunnel catch-all. The lifecycle state
            # stores the original YAML for exact restoration when Whitelist is disabled.
            raw_line = unowned_lines[insertion_index]
            match = re.match(r"^(\s*-\s*(?:MATCH|FINAL)\s*,)(.*)$", raw_line, re.IGNORECASE)
            if not match:
                raise RendererError("could not rewrite the exact YAML catch-all line")
            parts = [part.strip() for part in match.group(2).split(",")]
            if not parts or parts[0] != proxy_group:
                raise RendererError("YAML catch-all target changed during policy conversion")
            parts[0] = direct_group
            unowned_lines[insertion_index] = match.group(1) + ",".join(parts)
    elif match_line_indices:
        raise RendererError("raw YAML catch-all line does not match the parsed rules array")

    generated = ["# rw-whitelist-start"]
    generated.extend(
        f"  - DOMAIN-SUFFIX,{domain},{proxy_group}"
        for domain in sorted(set(data.suffix_domains))
    )
    generated.extend(
        f"  - DOMAIN,{domain},{proxy_group}"
        for domain in sorted(set(data.exact_domains))
    )
    ipv4, ipv6 = _split_networks(data)
    generated.extend(
        f"  - IP-CIDR,{network},{proxy_group},no-resolve"
        for network in ipv4
    )
    generated.extend(
        f"  - IP-CIDR6,{network},{proxy_group},no-resolve"
        for network in ipv6
    )
    if not catchalls:
        generated.append(f"  - MATCH,{direct_group}")
    generated.append("# rw-whitelist-end")

    rendered_lines = (
        lines[:rules_index]
        + ["rules:"]
        + unowned_lines[:insertion_index]
        + generated
        + unowned_lines[insertion_index:]
        + lines[end_index:]
    )
    rendered = "\n".join(rendered_lines) + "\n"
    final_doc = _load_yaml_mapping(rendered, kind)
    if final_doc.get("mode") != "rule":
        raise RendererError(f"{kind} renderer did not set mode: rule")
    final_catchalls = [
        index for index, rule in enumerate(final_doc["rules"])
        if rule.split(",", 1)[0].strip().upper() in {"MATCH", "FINAL"}
    ]
    if len(final_catchalls) != 1 or final_catchalls[0] != len(final_doc["rules"]) - 1:
        raise RendererError(f"{kind} rendered rules do not end in a single catch-all")
    return rendered


def render_mihomo_template(raw_yaml: str, data: ExpandedClientList) -> str:
    return render_yaml_template(raw_yaml, data, kind="mihomo")


def render_stash_template(raw_yaml: str, data: ExpandedClientList) -> str:
    return render_yaml_template(raw_yaml, data, kind="stash")


def render_clash_template(raw_yaml: str, data: ExpandedClientList) -> str:
    return render_yaml_template(raw_yaml, data, kind="clash")


__all__ = [
    "RendererError",
    "RenderedSingbox",
    "render_xray_template",
    "render_singbox_template",
    "render_yaml_template",
    "render_mihomo_template",
    "render_stash_template",
    "render_clash_template",
]
