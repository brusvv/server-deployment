#!/usr/bin/env python3
"""Source-data parity and pinned DLC expansion regression tests."""
from __future__ import annotations

import hashlib
import ipaddress
from pathlib import Path
import stat
import sys
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.common.models import DomainRule, NetworkRule, parse_list_file  # noqa: E402
from routing.whitelist.dlc import (  # noqa: E402
    DLCExpansionError,
    expand_client_whitelist,
    expand_dlc_tags,
    load_source_manifest,
    write_expansion,
)


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__} from {function.__name__}")


# Exact source archive provenance and literal inventory.
client_manifest_path = ROOT / "config/routing/sources/client-whitelist.yaml"
server_manifest_path = ROOT / "config/routing/sources/server-guard.yaml"
manifest = load_source_manifest(client_manifest_path)
assert manifest["source"]["archive_sha256"] == (
    "428a2282e735a18c920ea9aee482b2e373c2e2053c8f486bbdb27c79fece5797"
)
assert len(manifest["dlc"]["tags"]) == 33
assert manifest["dlc"]["release"] == "20261205032744"
assert manifest["dlc"]["commit"] == "3b638b55da25c985a89e9e00fe124030dea87eab"
assert len(manifest["client_whitelist"]["extra_domains"]) == 35
assert len(manifest["client_whitelist"]["extra_cidrs"]) == 9
assert manifest["client_whitelist"]["geoip_proxy_tags"] == []
assert manifest["client_whitelist"]["legacy_geoip_cleanup_tags"] == [
    "telegram", "google", "facebook", "twitter", "netflix"
]
assert manifest["source"]["files"] == {
    "whitelist.py": "4960e5e7bbb2b68282d545232a4850001f0848786ad8800eb5a970a7f2d05217",
    "server_bh.py": "5ec811db7fd41203969c970672f21267a947dba7fcbe266a930c48c24ada0ecb",
    "gen_ru_guard.py": "6e52f473c4851edf4a6324af618c37a69bb7711e514c9bd9f53e65deb673f6f5",
    "router_list.py": "4d30c866ab68d7317638af38bbbd47b074dfdbab105e8a96cb24126fcc252122",
    "router-curated.txt": "6e4a059f8d39a40d94e20088c41a4b726f5b071ae29876714e061fdba745dc96",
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
extra_cidrs = parse_list_file(custom / "client-extra-cidrs.txt", expected="ipv4")
allow_list = parse_list_file(custom / "ru-hosts-outside-ru.txt", expected="suffix")
ru_suffixes = parse_list_file(
    ROOT / "config/routing/lists/geo/ru-domain-suffix.txt",
    expected="suffix",
)
assert len(extra_domains) == 35
assert {item.domain for item in extra_domains if isinstance(item, DomainRule)} == set(
    manifest["client_whitelist"]["extra_domains"]
)
assert len(extra_cidrs) == 9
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
    "6e4a059f8d39a40d94e20088c41a4b726f5b071ae29876714e061fdba745dc96"
)
curated_lines = curated_bytes.decode("utf-8").splitlines()
assert len(curated_lines) == 187
assert sum(bool(line.strip()) and not line.lstrip().startswith("#") for line in curated_lines) == 169

# Construct a local DLC fixture for recursion, include deduplication and DSL semantics.
with tempfile.TemporaryDirectory() as temp:
    data = Path(temp) / "data"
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
    assert "api.youtube.fixture.invalid" not in exact
    assert "login.youtube.example" in exact
    assert "accounts.google.fixture.invalid" not in exact

    expanded = expand_client_whitelist(manifest, data)
    assert len(expanded.suffix_domains) == len(tags) + 1 + 35  # recursive google include
    assert len(expanded.exact_domains) == 1
    assert len(expanded.networks) == 9
    assert "domain:gemini.google.com" in expanded.render()
    assert "full:login.youtube.example" in expanded.render()
    assert "149.154.160.0/20" in expanded.render()

    # Missing tags, include cycles and traversal are fatal (not partial output).
    raises(DLCExpansionError, expand_dlc_tags, ["missing-tag"], data)
    (data / "cycle-a").write_text("include:cycle-b\n", encoding="utf-8")
    (data / "cycle-b").write_text("include:cycle-a\n", encoding="utf-8")
    raises(DLCExpansionError, expand_dlc_tags, ["cycle-a"], data)
    raises(DLCExpansionError, expand_dlc_tags, ["../outside"], data)

    # Generated lists are deterministic, atomically written and private.
    output = Path(temp) / "state" / "client-whitelist.txt"
    digest = write_expansion(output, expanded)
    assert output.read_text(encoding="utf-8") == expanded.render()
    assert hashlib.sha256(output.read_bytes()).hexdigest() == digest
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    first = output.read_bytes()
    write_expansion(output, expanded)
    assert output.read_bytes() == first

    outside = Path(temp) / "outside"
    outside.write_text("domain:escape.invalid\n", encoding="utf-8")
    (data / "symlink-tag").symlink_to(outside)
    raises(DLCExpansionError, expand_dlc_tags, ["symlink-tag"], data)

print("Routing source-data parity and pinned DLC expansion tests passed.")
