#!/usr/bin/env python3
"""Create a temporary copy of the pinned upstream installer with a hard archive digest check."""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ANCHOR = """    got=$(sha256sum "${tmp}/a.tar.gz" | awk '{print $1}')"""
PIN_CHECK = """    [[ "${MTPROXYL_EXPECTED_ARCHIVE_SHA256:-}" =~ ^[0-9a-f]{64}$ ]] || {
        echo "  ERROR: missing pinned MTProxyL archive SHA-256" >&2
        rm -rf "$tmp"
        return 2
    }
    [ "$got" = "$MTPROXYL_EXPECTED_ARCHIVE_SHA256" ] || {
        echo "  ERROR: archive does not match the reviewed MTProxyL SHA-256 pin" >&2
        rm -rf "$tmp"
        return 2
    }"""


class InstallerPatchError(ValueError):
    """Raised when the expected upstream installer anchor is absent or ambiguous."""


def patch_installer(source: str, expected_sha256: str) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None:
        raise InstallerPatchError("expected archive digest must be 64 lowercase hexadecimal characters")
    count = source.count(ANCHOR)
    if count != 1:
        raise InstallerPatchError(f"expected exactly one archive checksum anchor, found {count}")
    return source.replace(ANCHOR, ANCHOR + "\n" + PIN_CHECK, 1)


ENGINE_HOOK_ANCHOR = "done\n_bot_files=$(sed -n"
ENGINE_HOOK = """done
if [[ -n "${MTPROXYL_BINENGINE_PATCHER:-}" ]]; then
    python3 "${MTPROXYL_BINENGINE_PATCHER}" --patch-binengine "${_INSTALL_ROOT}/lib/binengine.sh" || {
        echo "  ERROR: could not patch Telemt latest-version resolver" >&2
        exit 1
    }
fi
_bot_files=$(sed -n"""

LATEST_FUNCTION_RE = re.compile(
    r"^binengine_latest_version\\(\\) \\{.*?^\\}",
    re.MULTILINE | re.DOTALL,
)
LATEST_FUNCTION = """binengine_latest_version() {
    local _repo="${TELEMT_GITHUB:-telemt/telemt}" _tag=""
    # GitHub Atom is independent of the REST API rate limit.
    _tag=$(curl -fsSL --connect-timeout 10 --max-time 25 \
        "https://github.com/${_repo}/releases.atom" 2>/dev/null | python3 -c '
import re, sys, xml.etree.ElementTree as ET
try:
    root = ET.fromstring(sys.stdin.buffer.read())
    for link in root.iter():
        href = link.attrib.get("href", "")
        match = re.search(r"/releases/tag/([^/?#]+)", href)
        if match:
            print(match.group(1))
            break
except Exception:
    pass
' 2>/dev/null) || true
    if [[ -n "$_tag" ]]; then
        printf '%s\\n' "$_tag"
        return 0
    fi

    # Last fallback: resolve tags directly from Git, without GitHub REST.
    if command -v git >/dev/null 2>&1; then
        _tag=$(git -c versionsort.suffix=- ls-remote --tags --refs --sort=-v:refname \
            "https://github.com/${_repo}.git" 'refs/tags/*' 2>/dev/null \
            | awk 'NR == 1 { sub(/^.*refs\\/tags\\//, ""); print; exit }') || true
    fi
    [[ -n "$_tag" ]] || return 1
    printf '%s\\n' "$_tag"
}"""


class InstallerPatchError(ValueError):
    """Raised when an expected upstream installer anchor is absent or ambiguous."""


def patch_binengine(source: str) -> str:
    matches = list(LATEST_FUNCTION_RE.finditer(source))
    if len(matches) != 1:
        raise InstallerPatchError(
            f"expected exactly one Telemt latest-version function, found {len(matches)}"
        )
    return source[:matches[0].start()] + LATEST_FUNCTION + source[matches[0].end():]


def patch_bootstrap_installer(source: str, expected_sha256: str) -> str:
    patched = patch_installer(source, expected_sha256)
    if patched.count(ENGINE_HOOK_ANCHOR) != 1:
        raise InstallerPatchError("expected exactly one upstream library-download hook")
    return patched.replace(ENGINE_HOOK_ANCHOR, ENGINE_HOOK, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=pathlib.Path)
    parser.add_argument("--destination", required=True, type=pathlib.Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--bootstrap", action="store_true",
                      help="also patch the downloaded Telemt latest-version resolver")
    mode.add_argument("--patch-binengine", type=pathlib.Path,
                      help="patch an already-downloaded lib/binengine.sh in place")
    parser.add_argument("--source", type=pathlib.Path)
    parser.add_argument("--destination", type=pathlib.Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args(argv)
    try:
        if args.patch_binengine is not None:
            original = args.patch_binengine.read_text(encoding="utf-8")
            args.patch_binengine.write_text(patch_binengine(original), encoding="utf-8")
            return 0
        if args.source is None or args.destination is None or args.expected_sha256 is None:
            parser.error("--source, --destination and --expected-sha256 are required")
        source = args.source.read_text(encoding="utf-8")
        patched = (patch_bootstrap_installer(source, args.expected_sha256)
                   if args.bootstrap else patch_installer(source, args.expected_sha256))
        args.destination.write_text(patched, encoding="utf-8")
    except (OSError, UnicodeError, InstallerPatchError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
