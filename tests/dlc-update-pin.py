#!/usr/bin/env python3
"""Unit tests for reviewed DLC update proposals; no upstream network access."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "update_dlc_pin", ROOT / "scripts" / "update-dlc-pin.py"
)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


# A DLC full host stays exact when a manual suffix covers it.
suffix, exact = module.merge_manual_rules(
    {"google.com", "youtube.com"},
    {"analytics.google.com", "api.youtube.com", "exact.example.net"},
    ["domain:google.com", "full:manual.google.com", "domain:youtube.com"],
)
assert suffix == {"google.com", "youtube.com"}
assert exact == {
    "analytics.google.com",
    "api.youtube.com",
    "exact.example.net",
    "manual.google.com",
}

counts = {
    "dlc_suffix_domains": 120,
    "combined_suffix_domains": 123,
    "exact_domains": 45,
    "total_domains": 168,
    "cidrs": 18,
}
manifest_text = """schema_version: 1
guide:
  expected_expansion:
    dlc_suffix_domains: 1
    combined_suffix_domains: 2
    exact_domains: 3
    total_domains: 4
    cidrs: 18
dlc:
  repository: https://github.com/v2fly/domain-list-community.git
  release: '20261205032744'
  commit: 1111111111111111111111111111111111111111
"""
updated = module.update_manifest_text(
    manifest_text,
    commit="2222222222222222222222222222222222222222",
    release="20261207040506",
    counts=counts,
    tag_count=35,
)
parsed = yaml.safe_load(updated)
assert parsed["dlc"]["commit"] == "2222222222222222222222222222222222222222"
assert parsed["dlc"]["release"] == "20261207040506"
assert parsed["guide"]["target_counts"]["dlc_tags"] == 35
assert len(parsed["dlc"]["tags"]) == 35
assert parsed["guide"]["expected_expansion"] == counts

report = module.render_report(
    old_commit="1111111111111111111111111111111111111111",
    new_commit="2222222222222222222222222222222222222222",
    release="20261207040506",
    old_suffix={"old.example.net"},
    old_exact={"old.full.example.net"},
    new_suffix={"new.example.net"},
    new_exact={"new.full.example.net"},
    counts=counts,
    generated_at="2026-12-07T04:05:06+00:00",
)
assert "DLC suffix changes" in report
assert "old.example.net" in report and "new.example.net" in report
assert "new.full.example.net" in report
assert "does not" in report and "change nftables" in report

print("Reviewed DLC update proposal tests passed.")
