#!/usr/bin/env python3
"""Safely inject the Remnawave-generated Node SECRET_KEY into eGamesAPI Compose."""
from __future__ import annotations

import base64
import binascii
import json
import os
import pathlib
import re
import shutil
import sys
from datetime import datetime, timezone

_LIB = str(pathlib.Path(__file__).resolve().parent)
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import durable_fs  # noqa: E402


PLACEHOLDER = 'PUBLIC KEY FROM REMNAWAVE-PANEL'


def validate_secret_key(secret: str) -> None:
    """Remnawave returns SECRET_KEY as base64-encoded JSON, not raw JSON."""
    try:
        decoded = base64.b64decode(secret, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("SECRET_KEY must be valid Base64.") from exc

    try:
        payload = json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("SECRET_KEY Base64 payload must contain valid UTF-8 JSON.") from exc

    if not isinstance(payload, dict):
        raise ValueError("SECRET_KEY decoded JSON must be an object.")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: remnanode-secret.py <docker-compose.yml>", file=sys.stderr)
        return 2

    compose = pathlib.Path(sys.argv[1])
    if not compose.is_file():
        print(f"Compose file not found: {compose}", file=sys.stderr)
        return 2

    secret = sys.stdin.read().strip()
    if not secret:
        print("SECRET_KEY input is empty.", file=sys.stderr)
        return 2
    try:
        validate_secret_key(secret)
    except ValueError as exc:
        print(f"{exc}", file=sys.stderr)
        return 2

    original = compose.read_text(encoding="utf-8")
    lines = original.splitlines()
    matches = [
        i for i, line in enumerate(lines)
        if re.match(r"^\s*-\s*SECRET_KEY\s*=", line)
    ]
    if len(matches) != 1:
        print(f"Expected exactly one SECRET_KEY environment entry; found {len(matches)}.", file=sys.stderr)
        return 2

    index = matches[0]
    if PLACEHOLDER not in lines[index]:
        print("Existing SECRET_KEY entry is not the expected eGamesAPI placeholder.", file=sys.stderr)
        return 2

    # Preserve the exact Base64 string returned by Remnawave. JSON quoting
    # also produces a YAML-safe double-quoted scalar for the Compose list item.
    lines[index] = re.match(r"^(\s*-\s*)", lines[index]).group(1) + json.dumps(
        "SECRET_KEY=" + secret, ensure_ascii=False
    )
    updated = "\n".join(lines) + ("\n" if original.endswith("\n") else "")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = compose.with_name(compose.name + f".before-secret-key.{stamp}")
    shutil.copy2(compose, backup)
    os.chmod(backup, 0o600)
    durable_fs.sync_file(backup)
    durable_fs.sync_directory(backup.parent)

    durable_fs.replace_bytes(compose, updated.encode("utf-8"))

    print(f"SECRET_KEY validated and installed in {compose}.")
    print(f"Previous Compose file backed up to {backup}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
