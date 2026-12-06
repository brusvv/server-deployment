#!/usr/bin/env python3
"""Routing Core unit tests for typed lists and Routing Profile safety."""
from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.common.models import (  # noqa: E402
    DomainRule,
    NetworkRule,
    RoutingDataError,
    normalize_domain,
    parse_rule_lines,
)
from routing.profiles import (  # noqa: E402
    RoutingProfileError,
    load_profile,
    validate_profile,
)


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


# Canonicalization and suffix/exact semantics.
assert normalize_domain("Example.COM.") == "example.com"
assert normalize_domain("пример.рф") == "xn--e1afmkfd.xn--p1ai"
assert parse_rule_lines(
    ["domain:Example.com", "full:login.example.net"]
) == [
    DomainRule("suffix", "example.com"),
    DomainRule("exact", "login.example.net"),
]
assert parse_rule_lines(
    ["domain:example.com", "full:login.example.com"]
) == [DomainRule("suffix", "example.com")]
assert parse_rule_lines(["full:login.example.com"]) == [
    DomainRule("exact", "login.example.com")
]
assert parse_rule_lines(
    ["192.0.2.3/24", "2001:db8::abcd/32"]
) == [
    NetworkRule(ipaddress.ip_network("192.0.2.0/24")),
    NetworkRule(ipaddress.ip_network("2001:db8::/32")),
]
assert parse_rule_lines(
    ["example.com"], default_domain_kind="suffix"
) == [DomainRule("suffix", "example.com")]
assert len(parse_rule_lines(["domain:example.com", "domain:example.com"])) == 1
assert parse_rule_lines(["# comment", "domain:example.com  # comment"]) == [
    DomainRule("suffix", "example.com")
]

for invalid in (
    "", "-bad.example", "bad..example", "https://example.com",
    "*.example.com", "host:443", "example.com.."
):
    raises(RoutingDataError, normalize_domain, invalid)
raises(RoutingDataError, parse_rule_lines, ["192.0.2.1"])
raises(RoutingDataError, parse_rule_lines, ["192.0.2.0/24"], expected="ipv6")
raises(RoutingDataError, parse_rule_lines, ["domain:example.com"], expected="cidr")
raises(RoutingDataError, parse_rule_lines, ["example.com"])  # Ambiguous bare domain.

# Strict list validation with temporary fixture data.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    lists = root / "lists"
    for folder in ("services", "geo", "custom", "router"):
        (lists / folder).mkdir(parents=True)

    def put(relative: str, contents: str) -> None:
        target = lists / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")

    put("services/google.txt", "domain:google.com\ndomain:googleapis.com\n")
    put("services/youtube.txt", "domain:youtube.com\ndomain:googlevideo.com\n")
    put("services/telegram.txt", "domain:telegram.org\n149.154.160.0/20\n")
    put("services/discord.txt", "domain:discord.com\n")
    put("services/openai.txt", "domain:openai.com\n")
    put("services/meta.txt", "domain:facebook.com\ndomain:instagram.com\n")
    put("geo/ru-domain-suffix.txt", "domain:ru\ndomain:su\ndomain:xn--p1ai\n")
    put("geo/ru-ipv4.txt", "198.51.100.0/24\n")
    put("geo/ru-ipv6.txt", "2001:db8:1::/48\n")
    put("custom/ru-hosts-outside-ru.txt", "full:google.ru\n")
    put("router/curated.txt", "domain:telegram.org\n149.154.160.0/20\n")

    profiles_dir = ROOT / "config" / "routing" / "profiles"
    foreign = load_profile(
        "foreign-single",
        profiles_dir=profiles_dir,
        install_profile="remnawave-extended-plus",
        lists_root=lists,
        validate_files=True,
    )
    assert foreign["id"] == "foreign-single"
    assert foreign["client_whitelist"]["default_route"] == "direct"

    exit_profile = load_profile(
        "foreign-exit",
        profiles_dir=profiles_dir,
        install_profile="remnawave-cascade-exit-panel",
        lists_root=lists,
        validate_files=True,
    )
    assert exit_profile["client_whitelist"]["enabled"] is False

    entry = load_profile(
        "ru-entry",
        profiles_dir=profiles_dir,
        install_profile="remnawave-cascade-entry",
        lists_root=lists,
        validate_files=True,
    )
    assert entry["geographic_routing"] == {"ru": "direct", "foreign": "bridge"}

    # All committed policy templates can be parsed independently of local data.
    for profile_id in ("foreign-single", "foreign-exit", "ru-entry", "custom"):
        loaded = load_profile(
            profile_id, profiles_dir=profiles_dir, validate_files=False
        )
        assert loaded["schema_version"] == 1

    raises(
        RoutingProfileError,
        load_profile,
        "ru-entry",
        profiles_dir=profiles_dir,
        install_profile="remnawave-cascade-exit-panel",
        validate_files=False,
    )
    raises(
        RoutingProfileError,
        load_profile,
        "foreign-single",
        profiles_dir=profiles_dir,
        server_role="entry",
        validate_files=False,
    )

    # Missing and empty required lists must fail closed.
    (lists / "services" / "discord.txt").unlink()
    raises(
        RoutingProfileError,
        load_profile,
        "foreign-single",
        profiles_dir=profiles_dir,
        lists_root=lists,
        validate_files=True,
    )
    put("services/discord.txt", "# no entries yet\n")
    raises(
        RoutingProfileError,
        load_profile,
        "foreign-single",
        profiles_dir=profiles_dir,
        lists_root=lists,
        validate_files=True,
    )

    # Path traversal and symlink escapes are rejected.
    malicious = json.loads(json.dumps(foreign))
    malicious["client_whitelist"]["proxy_lists"][0] = "../outside.txt"
    raises(RoutingProfileError, validate_profile, malicious, lists_root=lists)
    outside = root / "outside.txt"
    outside.write_text("domain:example.com\n", encoding="utf-8")
    (lists / "services" / "escape.txt").symlink_to(outside)
    malicious = json.loads(json.dumps(foreign))
    malicious["client_whitelist"]["proxy_lists"][0] = "services/escape.txt"
    raises(RoutingProfileError, validate_profile, malicious, lists_root=lists)

# Profile file symlinks, duplicate YAML keys, and filename/id mismatch fail.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    repo_profiles = ROOT / "config" / "routing" / "profiles"
    (root / "custom.yaml").symlink_to(repo_profiles / "custom.yaml")
    raises(
        RoutingProfileError,
        load_profile,
        "custom",
        profiles_dir=root,
        validate_files=False,
    )
    (root / "duplicate.yaml").write_text(
        "schema_version: 1\nid: duplicate\nid: custom\n",
        encoding="utf-8",
    )
    raises(
        RoutingProfileError,
        load_profile,
        "duplicate",
        profiles_dir=root,
        validate_files=False,
    )
    (root / "custom.yaml").unlink()
    (root / "custom.yaml").write_text(
        "schema_version: 1\nid: foreign-single\n",
        encoding="utf-8",
    )
    raises(
        RoutingProfileError,
        load_profile,
        "custom",
        profiles_dir=root,
        validate_files=False,
    )

print("Routing Core model and profile validation tests passed.")
