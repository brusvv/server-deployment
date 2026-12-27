#!/usr/bin/env python3
"""Unit tests for reviewed DLC update proposals; no upstream network access."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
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
  file: vpn-rebuild-guide.md
  sha256: ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff
dlc:
  repository: https://github.com/v2fly/domain-list-community.git
  release: '20261205032744'
  commit: 1111111111111111111111111111111111111111
"""
updated = module.update_manifest_text(
    manifest_text,
    commit="2222222222222222222222222222222222222222",
    release="20261207040506",
)
parsed = yaml.safe_load(updated)
assert parsed["dlc"]["commit"] == "2222222222222222222222222222222222222222"
assert parsed["dlc"]["release"] == "20261207040506"
assert parsed["guide"] == {
    "file": "vpn-rebuild-guide.md",
    "sha256": "f" * 64,
}
assert "target_counts" not in parsed["guide"]
assert "expected_expansion" not in parsed["guide"]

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

# The scheduled updater CLI and no-change report follow RU/EN language selection.
for language, expected, forbidden in (
    ("ru", "Подготовить предложение обновления закреплённого источника", "Prepare a reviewed update proposal"),
    ("ru_RU", "Подготовить предложение обновления закреплённого источника", "Prepare a reviewed update proposal"),
    ("en", "Prepare a reviewed update proposal", "Подготовить предложение обновления закреплённого источника"),
):
    env = os.environ.copy()
    env["SD_LANGUAGE"] = language
    help_result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "update-dlc-pin.py"), "--help"],
        text=True, capture_output=True, check=False, env=env,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert expected in help_result.stdout
    assert forbidden not in help_result.stdout

current_manifest_path = ROOT / "config" / "routing" / "sources" / "client-whitelist.yaml"
current_manifest = module.load_source_manifest(current_manifest_path, overrides_path=None)
current_commit = current_manifest["dlc"]["commit"]
for language, expected in (
    ("ru_RU", "DLC уже актуален"),
    ("en", "DLC is already current"),
):
    output = io.StringIO()
    with patch.dict(module.os.environ, {"SD_LANGUAGE": language}):
        module.os.environ.pop("GITHUB_OUTPUT", None)
        with patch.object(module, "resolve_remote_head", return_value=current_commit):
            with contextlib.redirect_stdout(output):
                updated = module.propose_update(
                    manifest_path=current_manifest_path,
                    report_path=ROOT / "docs" / "unused-dlc-update-report.md",
                )
    assert updated is False
    assert expected in output.getvalue(), output.getvalue()

# The workflow is report-only: no write scope, branch, commit, push or PR.
workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "dlc-update.yml").read_text(encoding="utf-8"))
assert workflow["permissions"] == {"contents": "read"}, workflow["permissions"]
assert all("permissions" not in job for job in workflow["jobs"].values())
steps = [step for job in workflow["jobs"].values() for step in job["steps"]]
scripts = "\n".join(step.get("run", "") for step in steps)
for forbidden in ("git commit", "git push", "git checkout -B", "gh pr", "gh api"):
    assert forbidden not in scripts, forbidden
assert any(step.get("uses", "").startswith("actions/upload-artifact@") for step in steps)

print("Reviewed DLC update proposal tests passed.")
