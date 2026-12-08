#!/usr/bin/env python3
"""Regression tests for the read-only MTProxyL runtime status adapter."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHECK = ROOT / "checks" / "mtproxyl-status.py"


def run(payload: str, exit_code: int = 0) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="mtproxyl-status-") as tmp:
        cli = pathlib.Path(tmp) / "mtproxyl"
        cli.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' " + repr(payload) + "\n"
            f"exit {exit_code}\n",
            encoding="utf-8",
        )
        cli.chmod(0o700)
        return subprocess.run(
            [sys.executable, str(CHECK), "--cli", str(cli)],
            text=True, capture_output=True, check=False,
        )


def main() -> None:
    running = run('{"running":true,"mode":"manager","engine":"binary","engine_service":"coreflowd","log_kind":"service","log_target":"coreflowd"}')
    assert running.returncode == 0, running.stderr
    assert "Runtime state: RUNNING" in running.stdout
    assert "Engine backend: binary" in running.stdout
    assert "Engine service: coreflowd" in running.stdout

    stopped = run('{"running":false,"mode":"manager","engine":"docker"}')
    assert stopped.returncode == 0, stopped.stderr
    assert "Runtime state: STOPPED" in stopped.stdout

    invalid = run("not-json")
    assert invalid.returncode == 0
    assert "Runtime state: UNKNOWN" in invalid.stdout

    unavailable = run("", exit_code=2)
    assert unavailable.returncode == 0
    assert "Runtime state: UNKNOWN" in unavailable.stdout

    print("MTProxyL runtime status adapter tests passed.")


if __name__ == "__main__":
    main()
