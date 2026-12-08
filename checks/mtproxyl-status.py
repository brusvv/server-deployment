#!/usr/bin/env python3
"""Read MTProxyL runtime state through its upstream read-only mode --json command."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True)
    args = parser.parse_args()
    try:
        result = subprocess.run(
            [args.cli, "mode", "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Runtime state: UNKNOWN ({exc})")
        return 0
    if result.returncode != 0:
        print("Runtime state: UNKNOWN (MTProxyL CLI status command is unavailable)")
        return 0
    try:
        payload = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        print("Runtime state: UNKNOWN (MTProxyL returned invalid status JSON)")
        return 0
    if not isinstance(payload, dict):
        print("Runtime state: UNKNOWN (MTProxyL status JSON is not an object)")
        return 0

    running = payload.get("running")
    if running is True:
        state = "RUNNING"
    elif running is False:
        state = "STOPPED"
    else:
        state = "UNKNOWN"
    print(f"Runtime state: {state}")
    for key, label in (
        ("mode", "MTProxyL mode"),
        ("engine", "Engine backend"),
        ("engine_service", "Engine service"),
        ("log_kind", "Log source"),
        ("log_target", "Log target"),
    ):
        value = payload.get(key)
        if isinstance(value, str) and value:
            print(f"{label}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
