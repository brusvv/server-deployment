#!/usr/bin/env python3
"""Source-data parity, RU-zone preflight and pinned DLC expansion regressions."""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.common.models import (
    DomainRule, NetworkRule, parse_list_file, parse_rule_lines,
)  # noqa: E402
from routing.whitelist.dlc import (  # noqa: E402
    DLCExpansionError,
    ExpandedClientList,
    expand_client_whitelist,
    expand_dlc_tags,
    load_generated_expansion,
    load_source_manifest,
    validate_ru_zone_overlap,
    write_expansion,
)
import routing.whitelist.dlc as dlc_module  # noqa: E402


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


# Exact provenance: the archive is an older baseline; the guide is the
# canonical target for the current client whitelist.
client_manifest_path = ROOT / "config/routing/sources/client-whitelist.yaml"
server_manifest_path = ROOT / "config/routing/sources/server-guard.yaml"
TEST_PROVIDER_CONFIG_PATH = ROOT / "tests" / ".missing-domain-provider.yaml"
if TEST_PROVIDER_CONFIG_PATH.exists():
    raise AssertionError(f"test provider fixture path must remain absent: {TEST_PROVIDER_CONFIG_PATH}")
manifest = load_source_manifest(
    client_manifest_path,
    overrides_path=None,
    provider_config_path=TEST_PROVIDER_CONFIG_PATH,
)
assert manifest["source"]["archive_sha256"] == (
    "428a2282e735a18c920ea9aee482b2e373c2e2053c8f486bbdb27c79fece5797"
)
# The previous external rebuild guide is not tracked in this repository anymore.
# Keep the guide metadata opaque here; assert live source structure instead.
assert manifest["guide"]["file"] == "vpn-rebuild-guide.md"
assert len(manifest["guide"]["sha256"]) == 64
assert manifest["archive_baseline"] == {
    "dlc_tags": 33,
    "extra_domains": 35,
    "extra_cidrs": 9,
}
assert "tiktok" in manifest["dlc"]["tags"]
assert manifest["dlc"]["tags"][0:3] == ["youtube", "google", "tiktok"]
assert manifest["dlc"]["release"] == "20261205032744"
assert manifest["dlc"]["commit"] == "3b638b55da25c985a89e9e00fe124030dea87eab"
assert len(manifest["client_whitelist"]["extra_domains"]) == 99
assert len(manifest["client_whitelist"]["extra_cidrs"]) == 18
assert manifest["client_whitelist"]["geoip_proxy_tags"] == []
assert manifest["client_whitelist"]["legacy_geoip_cleanup_tags"] == [
    "telegram", "google", "facebook", "twitter", "netflix"
]
assert manifest["validation"] == {
    "require_ru_zone_overlap_check": True,
    "minimum_ru_zone_records": 1000,
}
assert manifest["source"]["files"] == {
    "whitelist.py": "4960e5e7bbb2b68282d545232a4850001f0848786ad8800eb5a970a7f2d05217",
    "server_bh.py": "5ec811db7fd41203969c970672f21267a947dba7fcbe266a930c48c24ada0ecb",
    "gen_ru_guard.py": "6e52f473c4851edf4a6324af618c37a69bb7711e514c9bd9f53e65deb673f6f5",
    "router_list.py": "4d30c866ab68d7317638af38bbbd47b074dfdbab105e8a96cb24126fcc252122",
    "router-curated.txt": "d638a2e480b21a1767e9adf3be9d7724d07e103fe97684a5e8d7d30ef9b98608",
}

server_manifest = yaml.safe_load(server_manifest_path.read_text(encoding="utf-8"))
assert server_manifest["schema_version"] == 1
assert server_manifest["source"]["file"] == "server_bh.py"
assert server_manifest["source"]["sha256"] == manifest["source"]["files"]["server_bh.py"]
ru_rules = server_manifest["xray_ru_guard"]["ru_domain_rules"]
allow_domains = server_manifest["xray_ru_guard"]["allow_domains"]
assert len(ru_rules) == 9
assert len(allow_domains) == 16

custom = ROOT / "config/routing/lists/custom"
extra_domains = parse_list_file(custom / "client-extra-domains.txt", expected="suffix")
extra_exact_domains = parse_list_file(
    custom / "client-extra-exact-domains.txt", expected="exact"
)
extra_cidrs = parse_list_file(custom / "client-extra-cidrs.txt", expected="ipv4")
allow_list = parse_list_file(custom / "ru-hosts-outside-ru.txt", expected="suffix")
ru_suffixes = parse_list_file(
    ROOT / "config/routing/lists/geo/ru-domain-suffix.txt",
    expected="suffix",
)
assert len(extra_domains) == 99
assert len(extra_exact_domains) == 0
manual_domain_tokens = {
    item.token()
    for item in (*extra_domains, *extra_exact_domains)
    if isinstance(item, DomainRule)
}
manifest_domain_tokens = {
    item.token()
    for item in parse_rule_lines(
        manifest["client_whitelist"]["extra_domains"],
        expected="domains",
        drop_shadowed_exact=False,
    )
    if isinstance(item, DomainRule)
}
assert manual_domain_tokens == manifest_domain_tokens
assert len(extra_cidrs) == 18
assert {str(item.network) for item in extra_cidrs if isinstance(item, NetworkRule)} == set(
    manifest["client_whitelist"]["extra_cidrs"]
)
assert len(allow_list) == 16
assert {item.domain for item in allow_list if isinstance(item, DomainRule)} == set(allow_domains)
assert len(ru_suffixes) == 8
assert {item.token() for item in ru_suffixes if isinstance(item, DomainRule)} == {
    item for item in ru_rules if item.startswith("domain:")
}

curated_path = ROOT / "config/routing/lists/router/curated.txt"
curated_bytes = curated_path.read_bytes()
assert hashlib.sha256(curated_bytes).hexdigest() == (
    "d638a2e480b21a1767e9adf3be9d7724d07e103fe97684a5e8d7d30ef9b98608"
)
curated_lines = curated_bytes.decode("utf-8").splitlines()
assert len(curated_lines) == 188
assert sum(bool(line.strip()) and not line.lstrip().startswith("#") for line in curated_lines) == 170


def write_ru_zone(path: Path, count: int = 1100) -> None:
    # RFC6598 shared address space, deliberately disjoint from all client proxy CIDRs.
    rows = [
        f"100.64.{index // 256}.{index % 256}/32"
        for index in range(1, count + 1)
    ]
    path.write_text("# test RU-zone fixture\n" + "\n".join(rows) + "\n", encoding="utf-8")


# Construct a local DLC fixture for recursion, include deduplication and DSL semantics.
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    data = root / "data"
    data.mkdir()

    tags = manifest["dlc"]["tags"]
    for tag in tags:
        safe = tag.replace("!", "x")
        (data / tag).write_text(
            f"domain:{safe}.fixture.invalid\n", encoding="utf-8"
        )

    (data / "google").write_text(
        "domain:google.fixture.invalid\ninclude:google-extra\n",
        encoding="utf-8",
    )
    (data / "google-extra").write_text(
        "full:accounts.google.fixture.invalid\n",
        encoding="utf-8",
    )
    (data / "youtube").write_text(
        "include:google\ndomain:youtube.fixture.invalid\n"
        "full:api.youtube.fixture.invalid\n"
        "full:login.youtube.example\n"
        "regexp:^ignored\\\\.fixture$\nkeyword:ignored\n",
        encoding="utf-8",
    )

    suffix, exact = expand_dlc_tags(["youtube"], data)
    assert "google.fixture.invalid" in suffix
    assert "youtube.fixture.invalid" in suffix
    assert "api.youtube.fixture.invalid" in exact
    assert "login.youtube.example" in exact
    assert "accounts.google.fixture.invalid" in exact

    # A missing ru.zone must block whitelist generation; source data is not enough.
    raises(DLCExpansionError, expand_client_whitelist, manifest, data)

    ru_zone = root / "ru.zone"
    write_ru_zone(ru_zone, 1100)
    ru_metadata = validate_ru_zone_overlap(
        [
            NetworkRule(ipaddress.ip_network(token))
            for token in manifest["client_whitelist"]["extra_cidrs"]
        ],
        ru_zone,
        minimum_records=1000,
    )
    assert ru_metadata["raw_record_count"] == 1100
    assert ru_metadata["checked_proxy_cidr_count"] == 18
    assert ru_metadata["overlap_check"] == "passed"

    fixture_manifest = copy.deepcopy(manifest)
    # Expansion cardinalities are measured from this fixture, not asserted
    # against static guide counts.
    expanded = expand_client_whitelist(
        fixture_manifest,
        data,
        ru_zone_path=ru_zone,
    )
    assert len(expanded.suffix_domains) == len(tags) + len(extra_domains)
    assert len(expanded.exact_domains) == 3
    assert len(expanded.networks) == 18
    assert "domain:google.com" in expanded.render()
    assert "domain:bosch-home.ru" in expanded.render()
    assert "full:login.youtube.example" in expanded.render()
    assert "149.154.160.0/20" in expanded.render()
    assert "108.177.0.0/17" in expanded.render()

    # Each candidate CIDR must be disjoint from every RU network.
    conflicting_ru_zone = root / "ru-zone-overlap.txt"
    write_ru_zone(conflicting_ru_zone, 1000)
    with conflicting_ru_zone.open("a", encoding="utf-8") as handle:
        handle.write("74.125.0.0/16\n")
    raises(
        DLCExpansionError,
        validate_ru_zone_overlap,
        [NetworkRule(ipaddress.ip_network("74.125.0.0/16"))],
        conflicting_ru_zone,
        minimum_records=1000,
    )
    short_ru_zone = root / "short-ru.zone"
    write_ru_zone(short_ru_zone, 20)
    raises(
        DLCExpansionError,
        validate_ru_zone_overlap,
        [NetworkRule(ipaddress.ip_network("74.125.0.0/16"))],
        short_ru_zone,
        minimum_records=1000,
    )

    # Missing tags, include cycles and traversal are fatal (not partial output).
    raises(DLCExpansionError, expand_dlc_tags, ["missing-tag"], data)
    (data / "cycle-a").write_text("include:cycle-b\n", encoding="utf-8")
    (data / "cycle-b").write_text("include:cycle-a\n", encoding="utf-8")
    raises(DLCExpansionError, expand_dlc_tags, ["cycle-a"], data)
    raises(DLCExpansionError, expand_dlc_tags, ["../outside"], data)

    # Generated lists are deterministic, carry verified provenance, and are private.
    # Reuse measured fixture counts so tests do not depend on a guide baseline.
    expected = expanded.source_metadata["expected_expansion"]
    trusted_source = {
        "archive_sha256": manifest["source"]["archive_sha256"],
        "guide_sha256": manifest["guide"]["sha256"],
        "dlc_release": manifest["dlc"]["release"],
        "dlc_commit": manifest["dlc"]["commit"],
        "dlc_checkout_verified": True,
        "dlc_tags_sha256": expanded.source_metadata["dlc_tags_sha256"],
        "manual_sources": manifest["client_whitelist"]["_manual_sources"],
"renderer_tags": {
    "xray_proxy": manifest["client_whitelist"]["proxy_tag"],
    "xray_direct": manifest["client_whitelist"]["direct_tag"],
},
        "source_overrides_sha256": manifest.get("_source_overrides_sha256"),
        "dlc_expansion": {
            "suffix_domains": expected["dlc_suffix_domains"],
            "exact_domains": expected["exact_domains"],
        },
        "expected_expansion": expected,
        "ru_zone": ru_metadata,
    }
    trusted_artifact = ExpandedClientList(
        suffix_domains=tuple(
            f"suffix-{index:04d}.domain.invalid"
            for index in range(expected["combined_suffix_domains"])
        ),
        exact_domains=tuple(
            f"exact-{index:04d}.exact.invalid"
            for index in range(expected["exact_domains"])
        ),
        networks=tuple(sorted(
            str(ipaddress.ip_network(f"198.18.{index}.0/24"))
            for index in range(expected["cidrs"])
        )),
        source_metadata=trusted_source,
    )
    output = root / "state" / "client-whitelist.txt"
    digest = write_expansion(
        output,
        trusted_artifact,
        overrides_path=None,
        expected_manifest=manifest,
    )
    assert output.read_text(encoding="utf-8") == trusted_artifact.render()
    assert hashlib.sha256(output.read_bytes()).hexdigest() == digest
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    sidecar = Path(str(output) + ".manifest.json")
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    assert stat.S_IMODE(output.parent.stat().st_mode) == 0o700
    loaded = load_generated_expansion(
        output,
        overrides_path=None,
        provider_config_path=TEST_PROVIDER_CONFIG_PATH,
    )
    assert loaded.suffix_domains == trusted_artifact.suffix_domains
    assert loaded.exact_domains == trusted_artifact.exact_domains
    assert loaded.networks == trusted_artifact.networks
    assert loaded.source_metadata["ru_zone"]["sha256"] == ru_metadata["sha256"]

    # Renderer-tag policy was added after earlier local artifacts may have
    # been generated. Such artifacts must fail closed with an actionable hint.
    stale_renderer_source = {
        **trusted_source,
        "renderer_tags": {
            "xray_proxy": "old-proxy",
            "xray_direct": "old-direct",
        },
    }
    stale_renderer_artifact = ExpandedClientList(
        trusted_artifact.suffix_domains,
        trusted_artifact.exact_domains,
        trusted_artifact.networks,
        source_metadata=stale_renderer_source,
    )
    try:
        write_expansion(
            root / "state" / "stale-renderer.txt",
            stale_renderer_artifact,
            expected_manifest=manifest,
        )
    except DLCExpansionError as exc:
        assert "renderer_tags" in str(exc)
    else:
        raise AssertionError("stale Xray renderer tags must invalidate the generated whitelist")

    # Changing the selected DLC categories invalidates an existing artifact,
    # even though no fixed domain-count baseline is used.
    changed_tags_manifest = copy.deepcopy(manifest)
    changed_tags_manifest["dlc"]["tags"].append("new-reviewed-category")
    try:
        write_expansion(
            root / "state" / "stale-dlc-tags.txt",
            trusted_artifact,
            expected_manifest=changed_tags_manifest,
        )
    except DLCExpansionError as exc:
        assert "selected DLC tags changed" in str(exc)
    else:
        raise AssertionError("changing selected DLC tags must invalidate the generated whitelist")

    first = output.read_bytes()
    write_expansion(
        output,
        trusted_artifact,
        overrides_path=None,
        expected_manifest=manifest,
    )
    assert output.read_bytes() == first

    # A fixture expansion without proof that its DLC checkout was pinned and verified
    # must not pass the production artifact gate.
    raises(DLCExpansionError, write_expansion, root / "state" / "unverified-fixture.txt", expanded)
    no_metadata = ExpandedClientList(("example.com",), (), ())
    raises(DLCExpansionError, write_expansion, root / "state" / "untrusted.txt", no_metadata)

    # Any post-generation edit invalidates the provenance sidecar.
    output.write_text(
        output.read_text(encoding="utf-8") + "domain:tampered.invalid\\n",
        encoding="utf-8",
    )
    raises(DLCExpansionError, load_generated_expansion, output)

    outside = root / "outside"
    outside.write_text("domain:escape.invalid\n", encoding="utf-8")
    (data / "symlink-tag").symlink_to(outside)
    raises(DLCExpansionError, expand_dlc_tags, ["symlink-tag"], data)

# Direct DLC helper messages and CLI help must recognize regional Russian locales.
_saved_env = {
    key: dlc_module.os.environ.get(key)
    for key in ("SD_LANGUAGE", "SD_CLIENT_WHITELIST_STALE_DLC_TAGS_TEMPLATE",
                "SD_CLIENT_WHITELIST_STALE_RENDERER_TAGS_TEMPLATE",
                "SD_CLIENT_WHITELIST_REBUILD_MENU_PATH")
}
try:
    for key in _saved_env:
        dlc_module.os.environ.pop(key, None)
    dlc_module.os.environ["SD_LANGUAGE"] = "ru_RU"
    regional_stale = dlc_module._stale_generated_whitelist_message("dlc_tags_sha256")
    assert "Сгенерированный Client Whitelist устарел" in regional_stale
    assert "Generated Client Whitelist is stale" not in regional_stale
    dlc_module.os.environ["SD_LANGUAGE"] = "en"
    english_stale = dlc_module._stale_generated_whitelist_message("dlc_tags_sha256")
    assert "Generated Client Whitelist is stale" in english_stale
finally:
    for key, value in _saved_env.items():
        if value is None:
            dlc_module.os.environ.pop(key, None)
        else:
            dlc_module.os.environ[key] = value

for language, expected, forbidden in (
    ("ru", "Расширение Client Whitelist по закреплённым категориям DLC", "Pinned DLC expansion for Client Whitelist"),
    ("ru_RU", "Расширение Client Whitelist по закреплённым категориям DLC", "Pinned DLC expansion for Client Whitelist"),
    ("en", "Pinned DLC expansion for Client Whitelist", "Расширение Client Whitelist по закреплённым категориям DLC"),
):
    env = dlc_module.os.environ.copy()
    env["SD_LANGUAGE"] = language
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "routing" / "whitelist" / "dlc.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

print("Routing source-data parity, RU-zone preflight and pinned DLC tests passed.")
