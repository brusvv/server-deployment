#!/usr/bin/env python3
"""Validate the test manifest and keep suite membership in sync with CI runners."""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "test-manifest.json"
RUNNERS = {
    "fast": ROOT / "tests" / "ci-fast.sh",
    "integration": ROOT / "tests" / "ci-integration.sh",
}
LIFECYCLES = {"active", "required", "completed", "needs_update"}
EVIDENCE_LEVELS = {
    "static_and_source_contract",
    "pseudo_terminal",
    "pseudo_terminal_and_fake_commands",
    "local_filesystem",
    "local_filesystem_and_permissions",
    "local_fixture",
    "local_fixture_and_fault_injection",
    "local_filesystem_and_fault_injection",
    "local_fixture_and_subprocess",
    "local_config_fixture",
    "local_validation",
    "mocked_commands",
    "mocked_docker",
    "mocked_docker_and_filesystem",
    "unit",
    "local_git_fixture",
    "real_haproxy_wire_protocol",
    "real_xray_proxy_protocol_receiver",
}


def fail(message: str) -> None:
    print(f"TEST MANIFEST ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def main() -> int:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"cannot read valid JSON from {MANIFEST}: {exc}")

    if data.get("schema_version") != 1:
        fail("unsupported schema_version")

    tests = data.get("tests")
    if not isinstance(tests, list) or not tests:
        fail("tests must be a non-empty array")

    seen_ids: set[str] = set()
    seen_paths: set[str] = set()

    for item in tests:
        if not isinstance(item, dict):
            fail("each test entry must be an object")

        test_id = item.get("id")
        path = item.get("path")
        lifecycle = item.get("lifecycle")
        suite = item.get("suite")
        evidence = item.get("evidence_level")

        if not isinstance(test_id, str) or not test_id:
            fail("test entry has an empty id")
        if test_id in seen_ids:
            fail(f"duplicate test id: {test_id}")
        seen_ids.add(test_id)

        if not isinstance(path, str) or not path.startswith("tests/"):
            fail(f"{test_id}: path must be repository-relative under tests/")
        if path in seen_paths:
            fail(f"duplicate test path: {path}")
        seen_paths.add(path)

        target = ROOT / path
        if not target.is_file():
            fail(f"{test_id}: listed test file does not exist: {path}")

        if lifecycle not in LIFECYCLES:
            fail(f"{test_id}: invalid lifecycle {lifecycle!r}")
        if suite not in RUNNERS:
            fail(f"{test_id}: unsupported suite {suite!r}")
        if evidence not in EVIDENCE_LEVELS:
            fail(f"{test_id}: unknown evidence_level {evidence!r}")

        runner_text = RUNNERS[suite].read_text(encoding="utf-8")
        if path not in runner_text:
            fail(f"{test_id}: {path} is not referenced by {RUNNERS[suite].relative_to(ROOT)}")

    required = data.get("required_coverage", [])
    required_ids: set[str] = set()
    for item in required:
        required_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(required_id, str) or not required_id:
            fail("required_coverage entry has an empty id")
        if required_id in seen_ids or required_id in required_ids:
            fail(f"duplicate required coverage id: {required_id}")
        required_ids.add(required_id)
        if item.get("priority") not in {"P0", "P1", "P2"}:
            fail(f"{required_id}: invalid priority")

    print(f"Test manifest valid: {len(tests)} tests, {len(required)} required coverage items.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
