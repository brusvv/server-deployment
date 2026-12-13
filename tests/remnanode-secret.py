#!/usr/bin/env python3
"""Regression tests for the Remnawave Node SECRET_KEY provisioner."""
from __future__ import annotations

import base64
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


def compose_fixture(path: pathlib.Path) -> None:
    path.write_text(
        "services:\\n  remnanode:\\n    environment:\\n"
        '      - NODE_PORT=2222\\n'
        '      - SECRET_KEY="PUBLIC KEY FROM REMNAWAVE-PANEL"\\n',
        encoding="utf-8",
    )


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        compose = root / "docker-compose.yml"
        compose_fixture(compose)

        payload = {"ca": "certificate", "cert": "node-cert", "key": "node-key"}
        key = base64.b64encode(json.dumps(payload).encode()).decode()
        result = run(compose, key)
        assert result.returncode == 0, result.stderr
        updated = compose.read_text(encoding="utf-8")
        assert "PUBLIC KEY FROM REMNAWAVE-PANEL" not in updated
        assert json.dumps("SECRET_KEY=" + key) in updated
        backups = list(root.glob("docker-compose.yml.before-secret-key.*"))
        assert len(backups) == 1

        # The encoded value is preserved byte-for-byte, not decoded/re-encoded.
        assert key in updated

        invalid_cases = (
            ("not-base64!", "valid Base64"),
            (base64.b64encode(b"not-json").decode(), "valid UTF-8 JSON"),
            (base64.b64encode(json.dumps(["not", "an", "object"]).encode()).decode(), "must be an object"),
        )
        for index, (invalid_key, expected_error) in enumerate(invalid_cases):
            invalid = root / f"invalid-{index}.yml"
            compose_fixture(invalid)
            before = invalid.read_text(encoding="utf-8")
            result = run(invalid, invalid_key)
            assert result.returncode != 0
            assert expected_error in result.stderr
            assert invalid.read_text(encoding="utf-8") == before
            assert not list(root.glob(invalid.name + ".before-secret-key.*"))

    print("Remnawave Node SECRET_KEY provisioner tests passed.")


if __name__ == "__main__":
    main()
