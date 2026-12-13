#!/usr/bin/env python3
"""Regression tests for the Remnawave Node SECRET_KEY provisioner."""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib/remnanode-secret.py"


def run(compose: pathlib.Path, secret: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HELPER), str(compose)],
        input=secret,
        text=True,
        capture_output=True,
        check=False,
    )


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        compose = pathlib.Path(tmp) / "docker-compose.yml"
        compose.write_text(
            "services:\n  remnanode:\n    environment:\n"
            '      - NODE_PORT=2222\n'
            '      - SECRET_KEY="PUBLIC KEY FROM REMNAWAVE-PANEL"\n',
            encoding="utf-8",
        )
        key = json.dumps({"ca": "certificate", "cert": "node-cert", "key": "node-key"})
        result = run(compose, key)
        assert result.returncode == 0, result.stderr
        updated = compose.read_text(encoding="utf-8")
        assert "PUBLIC KEY FROM REMNAWAVE-PANEL" not in updated
        assert json.dumps("SECRET_KEY=" + key) in updated
        assert list(pathlib.Path(tmp).glob("docker-compose.yml.before-secret-key.*"))

        invalid = pathlib.Path(tmp) / "invalid.yml"
        invalid.write_text(
            'services:\n  remnanode:\n    environment:\n      - SECRET_KEY="bad"\n',
            encoding="utf-8",
        )
        result = run(invalid, "not-json")
        assert result.returncode != 0
        assert "valid JSON" in result.stderr
        assert "SECRET_KEY=\"bad\"" in invalid.read_text(encoding="utf-8")

        non_object = run(invalid, json.dumps(["not", "an", "object"]))
        assert non_object.returncode != 0
        assert "must be an object" in non_object.stderr

    print("Remnawave Node SECRET_KEY provisioner tests passed.")


if __name__ == "__main__":
    main()
