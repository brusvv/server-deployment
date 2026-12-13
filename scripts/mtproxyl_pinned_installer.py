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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=pathlib.Path)
    parser.add_argument("--destination", required=True, type=pathlib.Path)
    parser.add_argument("--expected-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        source = args.source.read_text(encoding="utf-8")
        patched = patch_installer(source, args.expected_sha256)
        args.destination.write_text(patched, encoding="utf-8")
    except (OSError, UnicodeError, InstallerPatchError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
