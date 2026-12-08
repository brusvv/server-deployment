#!/usr/bin/env python3
"""Propose a reviewed update to the pinned v2fly/domain-list-community source.

This script never changes a live Panel, server firewall or generated production
artifact. It updates only the tracked pin/counts and writes a review report for
a GitHub Actions Pull Request.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.common.models import DomainRule, parse_rule_lines  # noqa: E402
from routing.whitelist.dlc import expand_dlc_tags, load_source_manifest  # noqa: E402

DEFAULT_REPOSITORY = "https://github.com/v2fly/domain-list-community.git"
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


class UpdateError(RuntimeError):
    """The upstream source could not be safely compared or proposed."""


def run_git(args: list[str], *, cwd: Path | None = None, timeout: int = 300) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"git {' '.join(args)} failed: {exc}") from exc
    return result.stdout.strip()


def resolve_remote_head(repository: str) -> str:
    output = run_git(["ls-remote", "--symref", repository, "HEAD"], timeout=60)
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) == 2 and fields[1] == "HEAD" and _COMMIT_RE.fullmatch(fields[0]):
            return fields[0]
    raise UpdateError("upstream did not advertise a valid HEAD commit")


def fetch_checkout(repository: str, old_commit: str, new_commit: str, directory: Path) -> None:
    run_git(
        ["clone", "--filter=blob:none", "--no-checkout", "--no-tags", repository, str(directory)],
        timeout=300,
    )
    for commit in (old_commit, new_commit):
        if not _COMMIT_RE.fullmatch(commit):
            raise UpdateError(f"invalid commit SHA: {commit!r}")
        run_git(["fetch", "--quiet", "origin", commit], cwd=directory, timeout=300)


def expand_at(directory: Path, commit: str, tags: list[str]) -> tuple[set[str], set[str]]:
    run_git(["checkout", "--quiet", "--detach", commit], cwd=directory, timeout=120)
    data_dir = directory / "data"
    if not data_dir.is_dir():
        raise UpdateError(f"upstream commit {commit} has no data/ directory")
    suffix, exact = expand_dlc_tags(tags, data_dir, reject_unsupported=False)
    return set(suffix), set(exact)


def merge_manual_rules(
    dlc_suffix: set[str],
    dlc_exact: set[str],
    manual_lines: list[str],
) -> tuple[set[str], set[str]]:
    """Merge by rule kind; only identical suffix/exact tokens are redundant."""
    manual = parse_rule_lines(
        manual_lines,
        expected="domains",
        default_domain_kind="suffix",
        drop_shadowed_exact=False,
    )
    suffix = set(dlc_suffix)
    exact = set(dlc_exact)
    for rule in manual:
        if isinstance(rule, DomainRule):
            if rule.kind == "suffix":
                suffix.add(rule.domain)
            else:
                exact.add(rule.domain)
    exact.difference_update(suffix)
    return suffix, exact


def calculate_counts(
    dlc_suffix: set[str],
    dlc_exact: set[str],
    manual_lines: list[str],
    cidr_count: int,
) -> dict[str, int]:
    suffix, exact = merge_manual_rules(dlc_suffix, dlc_exact, manual_lines)
    return {
        "dlc_suffix_domains": len(dlc_suffix),
        "combined_suffix_domains": len(suffix),
        "exact_domains": len(exact),
        "total_domains": len(suffix) + len(exact),
        "cidrs": cidr_count,
    }


def replace_unique_line(text: str, pattern: str, replacement: str, label: str) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise UpdateError(f"manifest update expected one {label} line, found {count}")
    return updated


def update_manifest_text(
    text: str,
    *,
    commit: str,
    release: str,
    counts: dict[str, int],
    tag_count: int,
) -> str:
    if not _COMMIT_RE.fullmatch(commit):
        raise UpdateError("new DLC commit is not a full SHA")
    if not re.fullmatch(r"[0-9]{14}", release):
        raise UpdateError("new DLC release timestamp must be YYYYMMDDHHMMSS")
    if type(tag_count) is not int or tag_count < 1:
        raise UpdateError("DLC tag count must be a positive integer")
    updated = replace_unique_line(
        text, r"^    dlc_tags: [0-9]+$",
        f"    dlc_tags: {tag_count}", "target_counts.dlc_tags",
    )
    updated = replace_unique_line(
        updated, r"^  release: '[0-9]{14}'$",
        f"  release: '{release}'", "DLC release",
    )
    updated = replace_unique_line(
        updated, r"^  commit: (?:'[0-9a-f]{40}'|[0-9a-f]{40})$",
        f"  commit: '{commit}'", "DLC commit",
    )
    for key in (
        "dlc_suffix_domains",
        "combined_suffix_domains",
        "exact_domains",
        "total_domains",
        "cidrs",
    ):
        updated = replace_unique_line(
            updated,
            rf"^    {re.escape(key)}: [0-9]+$",
            f"    {key}: {counts[key]}",
            f"expected_expansion.{key}",
        )
    try:
        parsed = yaml.safe_load(updated)
    except yaml.YAMLError as exc:
        raise UpdateError(f"updated manifest is invalid YAML: {exc}") from exc
    if parsed["dlc"]["commit"] != commit:
        raise UpdateError("updated manifest did not retain the requested DLC commit")
    if parsed["guide"]["target_counts"]["dlc_tags"] != tag_count:
        raise UpdateError("updated manifest tag count does not match the selected DLC tag list")
    if len(parsed["dlc"]["tags"]) != tag_count:
        raise UpdateError("updated manifest selected tag list does not match target_counts.dlc_tags")
    if parsed["guide"]["expected_expansion"] != counts:
        raise UpdateError("updated manifest counts do not match the calculated values")
    return updated


def render_report(
    *,
    old_commit: str,
    new_commit: str,
    release: str,
    old_suffix: set[str],
    old_exact: set[str],
    new_suffix: set[str],
    new_exact: set[str],
    counts: dict[str, int],
    generated_at: str,
    limit: int = 250,
) -> str:
    def section(title: str, added: set[str], removed: set[str]) -> list[str]:
        rows = [f"## {title}", "", f"- Added: **{len(added)}**", f"- Removed: **{len(removed)}**", ""]
        for label, values in (("Added", sorted(added)), ("Removed", sorted(removed))):
            if not values:
                continue
            rows.append(f"### {label}")
            rows.append("")
            rows.extend(f"- {value}" for value in values[:limit])
            if len(values) > limit:
                rows.append(f"- … and {len(values) - limit} more (see the pinned upstream commit)")
            rows.append("")
        return rows

    lines = [
        "# DLC update proposal",
        "",
        f"- Generated: {generated_at}",
        f"- Previous commit: {old_commit}",
        f"- Proposed commit: {new_commit}",
        f"- Proposed release marker: {release}",
        "",
        "This PR updates only the tracked DLC pin and derived count baselines. It does not",
        "apply Subscription Templates, patch a Config Profile, or change nftables.",
        "",
        "## Proposed expansion",
        "",
        f"- DLC suffix domains: **{counts['dlc_suffix_domains']}**",
        f"- Combined suffix domains: **{counts['combined_suffix_domains']}**",
        f"- Exact domains: **{counts['exact_domains']}**",
        f"- Total domain rules: **{counts['total_domains']}**",
        f"- Manual IPv4 CIDRs: **{counts['cidrs']}** (unchanged; RU-zone overlap must be rechecked on the VPS)",
        "",
    ]
    lines.extend(section("DLC suffix changes", new_suffix - old_suffix, old_suffix - new_suffix))
    lines.extend(section("DLC exact-host changes", new_exact - old_exact, old_exact - new_exact))
    lines.extend([
        "## Review checklist",
        "",
        "- [ ] Review newly added and removed suffix/exact entries.",
        "- [ ] Confirm no full-host entry was broadened into a suffix.",
        "- [ ] Merge this pin update only after CI passes.",
        "- [ ] On each VPS, refresh the clean pinned DLC checkout and regenerate the local artifact.",
        "- [ ] Re-run RU-zone overlap validation and the five-template preview before any live apply.",
        "",
    ])
    return "\n".join(lines)


def write_output_flag(updated: bool) -> None:
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"updated={'true' if updated else 'false'}\n")


def propose_update(
    *,
    manifest_path: Path,
    report_path: Path,
    repository: str = DEFAULT_REPOSITORY,
    generated_at: str | None = None,
) -> bool:
    manifest = load_source_manifest(manifest_path, overrides_path=None)
    if manifest["dlc"]["repository"] != repository:
        raise UpdateError(
            "scheduled DLC updater supports only the reviewed v2fly repository; "
            "custom providers require their own update policy"
        )
    old_commit = manifest["dlc"]["commit"]
    new_commit = resolve_remote_head(repository)
    if new_commit == old_commit:
        print(f"DLC is already current: {old_commit}")
        write_output_flag(False)
        return False

    manual_lines = list(manifest["client_whitelist"]["extra_domains"])
    cidr_count = len(manifest["client_whitelist"]["extra_cidrs"])
    tags = list(manifest["dlc"]["tags"])

    with tempfile.TemporaryDirectory(prefix="server-deployment-dlc-update-") as temp:
        checkout = Path(temp) / "dlc"
        fetch_checkout(repository, old_commit, new_commit, checkout)
        old_suffix, old_exact = expand_at(checkout, old_commit, tags)
        new_suffix, new_exact = expand_at(checkout, new_commit, tags)
        counts = calculate_counts(new_suffix, new_exact, manual_lines, cidr_count)
        timestamp = int(run_git(["show", "-s", "--format=%ct", new_commit], cwd=checkout))
        release = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y%m%d%H%M%S")

    original = manifest_path.read_text(encoding="utf-8")
    updated = update_manifest_text(
        original,
        commit=new_commit,
        release=release,
        counts=counts,
        tag_count=len(tags),
    )
    generated = generated_at or datetime.now(timezone.utc).isoformat()
    report = render_report(
        old_commit=old_commit,
        new_commit=new_commit,
        release=release,
        old_suffix=old_suffix,
        old_exact=old_exact,
        new_suffix=new_suffix,
        new_exact=new_exact,
        counts=counts,
        generated_at=generated,
    )

    manifest_path.write_text(updated, encoding="utf-8")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    print(f"DLC update proposed: {old_commit} -> {new_commit}")
    print(f"Expansion: {counts}")
    write_output_flag(True)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "config/routing/sources/client-whitelist.yaml")
    parser.add_argument("--report", type=Path, default=ROOT / "docs/dlc-update-report.md")
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    args = parser.parse_args()
    try:
        propose_update(
            manifest_path=args.manifest,
            report_path=args.report,
            repository=args.repository,
        )
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        write_output_flag(False)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
