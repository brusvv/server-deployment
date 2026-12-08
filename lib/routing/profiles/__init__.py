#!/usr/bin/env python3
"""Safe loader and validator for versioned Routing Profiles."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import re
from typing import Any, Literal

import yaml
from yaml.nodes import MappingNode

from routing.common.models import RoutingDataError, parse_list_file


class RoutingProfileError(ValueError):
    """A Routing Profile is malformed, incompatible or unsafe."""


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader: _UniqueKeyLoader, node: MappingNode, deep: bool = False):
    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            if key in mapping:
                raise RoutingProfileError(f"duplicate YAML key: {key!r}")
        except TypeError as exc:
            raise RoutingProfileError("YAML mapping keys must be scalar/hashable") from exc
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping
)

_INSTALL_PROFILES = {
    "remnawave-standard",
    "remnawave-extended",
    "remnawave-extended-plus",
    "remnawave-cascade-entry",
    "remnawave-cascade-exit-panel",
}
_INSTALL_ROLES = {
    "remnawave-standard": "single-foreign",
    "remnawave-extended": "single-foreign",
    "remnawave-extended-plus": "single-foreign",
    "remnawave-cascade-entry": "entry",
    "remnawave-cascade-exit-panel": "exit",
}
_PROFILE_COMPAT = {
    "foreign-single": {
        "remnawave-standard", "remnawave-extended", "remnawave-extended-plus"
    },
    "ru-entry": {"remnawave-cascade-entry"},
    "foreign-exit": {"remnawave-cascade-exit-panel"},
    "custom": set(_INSTALL_PROFILES),
}
_ID = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


def _map(value: Any, label: str, allowed: set[str], required: set[str]) -> dict:
    if not isinstance(value, dict):
        raise RoutingProfileError(f"{label} must be a mapping")
    unknown = set(value) - allowed
    missing = required - set(value)
    if unknown:
        raise RoutingProfileError(f"{label} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
    if missing:
        raise RoutingProfileError(f"{label} is missing keys: {', '.join(sorted(missing))}")
    return value


def _bool(value: Any, label: str) -> bool:
    if type(value) is not bool:
        raise RoutingProfileError(f"{label} must be a boolean")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RoutingProfileError(f"{label} must be a non-empty string")
    return value.strip()


def _strings(value: Any, label: str, *, empty: bool) -> list[str]:
    if not isinstance(value, list):
        raise RoutingProfileError(f"{label} must be a list")
    result = [_text(item, f"{label}[{i}]") for i, item in enumerate(value)]
    if not empty and not result:
        raise RoutingProfileError(f"{label} must not be empty")
    if len(result) != len(set(result)):
        raise RoutingProfileError(f"{label} contains duplicates")
    return result


def _is_enabled(section: dict, label: str) -> bool:
    return _bool(section["enabled"], f"{label}.enabled")


def _refs(profile: dict) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    client = profile["client_whitelist"]
    if client["enabled"]:
        refs.extend((name, "any") for name in client["proxy_lists"])
    guard = profile["server_ru_guard"]
    if guard["xray"]["enabled"]:
        refs.extend([
            (guard["xray"]["ru_domain_list"], "domains"),
            (guard["xray"]["ru_ipv4_list"], "ipv4"),
        ])
        refs.extend((name, "domains") for name in guard["xray"]["allow_lists"])
    if guard["nftables"]["enabled"]:
        refs.extend([
            (guard["nftables"]["ipv4_list"], "ipv4"),
            (guard["nftables"]["ipv6_list"], "ipv6"),
        ])
    if profile["router_export"]["enabled"]:
        refs.extend(
            (name, "any")
            for name in profile["router_export"]["include"]
            if name != "client_whitelist"
        )
    return refs


def _safe_list_file(root: Path, relative: str) -> Path:
    if not relative or "\\" in relative:
        raise RoutingProfileError(f"invalid routing-list path: {relative!r}")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise RoutingProfileError(f"routing-list path must stay inside lists/: {relative!r}")
    if ":" in pure.parts[0]:
        raise RoutingProfileError(f"invalid routing-list path: {relative!r}")
    if root.is_symlink():
        raise RoutingProfileError("routing lists root must not be a symlink")
    try:
        root_real = root.resolve(strict=True)
        if not root_real.is_dir():
            raise RoutingProfileError("routing lists root is not a directory")
        candidate = root
        for part in pure.parts:
            candidate = candidate / part
            if candidate.is_symlink():
                raise RoutingProfileError(f"symlink in routing-list path: {relative}")
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root_real)
    except RoutingProfileError:
        raise
    except (OSError, ValueError) as exc:
        raise RoutingProfileError(f"missing or escaping routing-list path: {relative}") from exc
    if not resolved.is_file():
        raise RoutingProfileError(f"routing-list path is not a regular file: {relative}")
    return resolved


def validate_list_files(profile: dict, lists_root: str | Path) -> None:
    root = Path(lists_root)
    for relative, expected in _refs(profile):
        path = _safe_list_file(root, relative)
        try:
            entries = parse_list_file(path, expected=expected, default_domain_kind="suffix")
        except RoutingDataError as exc:
            raise RoutingProfileError(f"invalid list {relative}: {exc}") from exc
        if not entries:
            raise RoutingProfileError(f"required list is empty: {relative}")


def validate_profile(
    data: Any,
    *,
    install_profile: str | None = None,
    server_role: Literal["single-foreign", "entry", "exit"] | None = None,
    lists_root: str | Path | None = None,
    validate_files: bool = True,
) -> dict:
    profile = _map(
        data, "profile",
        {"schema_version", "id", "compatible_install_profiles", "client_whitelist",
         "server_ru_guard", "router_export", "geographic_routing", "bridge"},
        {"schema_version", "id", "compatible_install_profiles", "client_whitelist",
         "server_ru_guard", "router_export"},
    )
    if type(profile["schema_version"]) is not int or profile["schema_version"] != 1:
        raise RoutingProfileError("unsupported schema_version; expected integer 1")
    profile_id = _text(profile["id"], "profile.id")
    if not _ID.fullmatch(profile_id) or profile_id not in _PROFILE_COMPAT:
        raise RoutingProfileError(f"unknown or invalid Routing Profile id: {profile_id!r}")

    compatible = _strings(
        profile["compatible_install_profiles"], "compatible_install_profiles", empty=False
    )
    unknown = set(compatible) - _INSTALL_PROFILES
    unsupported = set(compatible) - _PROFILE_COMPAT[profile_id]
    if unknown or unsupported:
        bad = sorted(unknown | unsupported)
        raise RoutingProfileError(
            f"{profile_id} is incompatible with install profiles: {', '.join(bad)}"
        )
    if install_profile is not None:
        if install_profile not in _INSTALL_PROFILES:
            raise RoutingProfileError(f"unknown install profile: {install_profile}")
        if install_profile not in compatible:
            raise RoutingProfileError(f"{profile_id} is not compatible with {install_profile}")
        mapped_role = _INSTALL_ROLES[install_profile]
        if server_role is not None and server_role != mapped_role:
            raise RoutingProfileError(f"{install_profile} requires server role {mapped_role}")
        server_role = mapped_role
    if server_role is not None and server_role not in {"single-foreign", "entry", "exit"}:
        raise RoutingProfileError(f"unknown server role: {server_role}")

    client = _map(
        profile["client_whitelist"], "client_whitelist",
        {"enabled", "default_route", "proxy_lists"}, {"enabled"}
    )
    client_enabled = _is_enabled(client, "client_whitelist")
    client_lists = _strings(client.get("proxy_lists", []), "client_whitelist.proxy_lists", empty=not client_enabled)
    if client_enabled and client.get("default_route") != "direct":
        raise RoutingProfileError("enabled Client Whitelist must use default_route: direct")
    if not client_enabled and "default_route" in client and client["default_route"] not in {"direct", "proxy"}:
        raise RoutingProfileError("client_whitelist.default_route is invalid")
    client["proxy_lists"] = client_lists

    guard = _map(profile["server_ru_guard"], "server_ru_guard", {"xray", "nftables"}, {"xray", "nftables"})
    xray = _map(
        guard["xray"], "server_ru_guard.xray",
        {"enabled", "ru_domain_list", "ru_ipv4_list", "allow_lists"}, {"enabled"}
    )
    xray_enabled = _is_enabled(xray, "server_ru_guard.xray")
    nft = _map(
        guard["nftables"], "server_ru_guard.nftables",
        {"enabled", "ipv4_list", "ipv6_list", "hooks"}, {"enabled"}
    )
    nft_enabled = _is_enabled(nft, "server_ru_guard.nftables")
    if xray_enabled:
        xray["ru_domain_list"] = _text(xray.get("ru_domain_list"), "xray.ru_domain_list")
        xray["ru_ipv4_list"] = _text(xray.get("ru_ipv4_list"), "xray.ru_ipv4_list")
        xray["allow_lists"] = _strings(xray.get("allow_lists", []), "xray.allow_lists", empty=True)
    elif any(key in xray for key in ("ru_domain_list", "ru_ipv4_list", "allow_lists")):
        raise RoutingProfileError("disabled Xray RU Guard must not declare active list paths")
    else:
        xray["allow_lists"] = []

    if nft_enabled:
        nft["ipv4_list"] = _text(nft.get("ipv4_list"), "nftables.ipv4_list")
        nft["ipv6_list"] = _text(nft.get("ipv6_list"), "nftables.ipv6_list")
        hooks = _strings(nft.get("hooks"), "nftables.hooks", empty=False)
        if set(hooks) - {"output", "forward"}:
            raise RoutingProfileError("nftables hooks may contain only output and forward")
        nft["hooks"] = hooks
    elif any(key in nft for key in ("ipv4_list", "ipv6_list", "hooks")):
        raise RoutingProfileError("disabled nftables RU Guard must not declare active list paths")
    else:
        nft["hooks"] = []

    router = _map(profile["router_export"], "router_export", {"enabled", "include"}, {"enabled"})
    router_enabled = _is_enabled(router, "router_export")
    router["include"] = _strings(
        router.get("include", []), "router_export.include", empty=not router_enabled
    )
    if router_enabled and "client_whitelist" in router["include"] and not client_enabled:
        raise RoutingProfileError("router export references disabled Client Whitelist")

    if profile_id == "ru-entry":
        if server_role not in (None, "entry"):
            raise RoutingProfileError("ru-entry requires Cascade A / Entry")
        if client_enabled or xray_enabled or nft_enabled:
            raise RoutingProfileError("ru-entry must not enable Client Whitelist or RU Guard")
        geo = _map(profile.get("geographic_routing"), "geographic_routing", {"ru", "foreign"}, {"ru", "foreign"})
        if geo != {"ru": "direct", "foreign": "bridge"}:
            raise RoutingProfileError("ru-entry requires RU direct and foreign via bridge")
        bridge = _map(profile.get("bridge"), "bridge", {"enabled", "type"}, {"enabled", "type"})
        if not _bool(bridge["enabled"], "bridge.enabled") or bridge["type"] != "shadowsocks":
            raise RoutingProfileError("ru-entry requires an enabled Shadowsocks bridge declaration")
    elif profile_id == "foreign-exit":
        if server_role not in (None, "exit"):
            raise RoutingProfileError("foreign-exit requires Cascade B / Exit")
        if client_enabled or not (xray_enabled and nft_enabled):
            raise RoutingProfileError("foreign-exit requires Client Whitelist off and both RU Guard layers on")
        if "geographic_routing" in profile or "bridge" in profile:
            raise RoutingProfileError("foreign-exit must not redefine A→B bridge routing")
    elif profile_id == "foreign-single":
        if server_role not in (None, "single-foreign"):
            raise RoutingProfileError("foreign-single requires a single foreign VPS")
        if not (client_enabled and xray_enabled and nft_enabled):
            raise RoutingProfileError("foreign-single requires Client Whitelist and both RU Guard layers")
        if "geographic_routing" in profile or "bridge" in profile:
            raise RoutingProfileError("foreign-single must not define cascade geographic routing")
    elif profile_id == "custom":
        if server_role == "entry" and (client_enabled or xray_enabled or nft_enabled):
            raise RoutingProfileError("custom profile cannot enable Client Whitelist or RU Guard on Entry")
        if "geographic_routing" in profile or "bridge" in profile:
            raise RoutingProfileError("custom profile cannot override A→B routing in schema v1")

    if validate_files:
        references = _refs(profile)
        if references and lists_root is None:
            raise RoutingProfileError("lists_root is required to validate referenced routing data")
        if references:
            validate_list_files(profile, lists_root)
    return profile


def load_profile(
    profile_id: str,
    *,
    profiles_dir: str | Path,
    install_profile: str | None = None,
    server_role: Literal["single-foreign", "entry", "exit"] | None = None,
    lists_root: str | Path | None = None,
    validate_files: bool = True,
) -> dict:
    if not _ID.fullmatch(profile_id):
        raise RoutingProfileError(f"invalid profile id: {profile_id!r}")
    root = Path(profiles_dir)
    if root.is_symlink():
        raise RoutingProfileError("Routing Profiles directory must not be a symlink")
    path = root / f"{profile_id}.yaml"
    if path.is_symlink():
        raise RoutingProfileError("Routing Profile file must not be a symlink")
    try:
        root_real = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        resolved.relative_to(root_real)
        if not resolved.is_file():
            raise RoutingProfileError("Routing Profile must be a regular file")
        if resolved.stat().st_size > 1024 * 1024:
            raise RoutingProfileError("Routing Profile exceeds the 1 MiB size limit")
        content = resolved.read_text(encoding="utf-8")
    except RoutingProfileError:
        raise
    except (OSError, UnicodeError, ValueError) as exc:
        raise RoutingProfileError(f"cannot read Routing Profile {profile_id}: {exc}") from exc
    try:
        data = yaml.load(content, Loader=_UniqueKeyLoader)
    except RoutingProfileError:
        raise
    except yaml.YAMLError as exc:
        raise RoutingProfileError(f"invalid YAML in Routing Profile {profile_id}: {exc}") from exc
    if not isinstance(data, dict):
        raise RoutingProfileError("Routing Profile document must be a mapping")
    if data.get("id") != profile_id:
        raise RoutingProfileError("Routing Profile file name and id do not match")
    return validate_profile(
        data,
        install_profile=install_profile,
        server_role=server_role,
        lists_root=lists_root,
        validate_files=validate_files,
    )


__all__ = ["RoutingProfileError", "load_profile", "validate_list_files", "validate_profile"]
