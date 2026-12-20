#!/usr/bin/env python3
"""Focused regression tests for immutable Client Whitelist candidates."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from routing.client_whitelist_candidate import (  # noqa: E402
    CandidateError,
    ClientWhitelistCandidate,
    FileFingerprint,
    load_candidate,
    observe_file,
    ordered_lock_lease,
    persist_candidate,
    revalidate_observations,
)


def raises(error_type, function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except error_type:
        return
    raise AssertionError(f"expected {error_type.__name__}")


with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    os.chmod(root, 0o700)

    # Special files must fail promptly rather than blocking on a read-only open.
    fifo_path = root / "input.fifo"
    os.mkfifo(fifo_path, 0o600)
    candidate_fifo_dir = root / "candidate-fifo"
    candidate_fifo_dir.mkdir(mode=0o700)
    fifo_candidate = candidate_fifo_dir / "candidate.json"
    os.mkfifo(fifo_candidate, 0o600)
    fifo_code = (
        "import sys; "
        + f"sys.path.insert(0, {str(ROOT / 'lib')!r}); "
        + "from routing.client_whitelist_candidate import CandidateError, observe_file, load_candidate; "
        + f"observe = lambda: observe_file('source.fifo', {str(fifo_path)!r}); "
        + f"candidate = lambda: load_candidate({str(fifo_candidate)!r}); "
        + "[(fn()) for fn in (observe, candidate)]"
    )
    try:
        fifo_result = subprocess.run(
            [sys.executable, "-c", fifo_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=2,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AssertionError("FIFO input/candidate open blocked instead of failing closed") from exc
    assert fifo_result.returncode != 0, (fifo_result.stdout, fifo_result.stderr)
    assert "CandidateError" in fifo_result.stderr, (fifo_result.stdout, fifo_result.stderr)

    # Every multi-resource lease uses the same lexicographic lock order.
    lock_dir = root / "locks"
    lock_dir.mkdir(mode=0o700)
    lock_a = lock_dir / ".a.lock"
    lock_b = lock_dir / ".b.lock"
    try:
        with ordered_lock_lease((lock_b, lock_a)):
            raise AssertionError("reverse lock order was accepted")
    except CandidateError as exc:
        assert "sorted lexicographically" in str(exc)

    # A second process cannot pass a lock held by the preview/apply lease.
    ready_file = root / "child.ready"
    acquired_file = root / "child.acquired"
    child_code = (
        "import pathlib,sys; "
        f"sys.path.insert(0,{str(ROOT / 'lib')!r}); "
        f"pathlib.Path({str(ready_file)!r}).write_text('ready'); "
        "from routing.client_whitelist_candidate import ordered_lock_lease; "
        f"with_lock=({str(lock_a)!r},{str(lock_b)!r}); "
        "lease=ordered_lock_lease(with_lock); "
        "lease.__enter__(); "
        f"pathlib.Path({str(acquired_file)!r}).write_text('acquired'); "
        "lease.__exit__(None,None,None)"
    )
    child = None
    with ordered_lock_lease((lock_a, lock_b)):
        child = subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 3
        while not ready_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready_file.is_file(), "lock-contention child did not reach the lock acquisition point"
        time.sleep(0.1)
        assert not acquired_file.exists(), "second process passed a lock still held by the first"
    stdout, stderr = child.communicate(timeout=5)
    assert child.returncode == 0, (stdout, stderr)
    assert acquired_file.read_text() == "acquired"

    generation = root / "generation.yaml"
    provider = root / "provider.yaml"
    overrides = root / "overrides.yaml"
    ru_zone = root / "ru.zone"
    generation.write_bytes(b"schema_version: 1\n")
    provider.write_bytes(b"repository: https://github.com/example/dlc\n")
    overrides.write_bytes(b"schema_version: 1\n")
    ru_zone.write_bytes(b"198.51.100.0/24\n")
    for path in (generation, provider, overrides, ru_zone):
        os.chmod(path, 0o600)

    observations = []
    for resource_id, path in (
        ("generation.manifest", generation),
        ("provider.config", provider),
        ("domain.overrides", overrides),
        ("ru_zone.ipv4", ru_zone),
    ):
        fingerprint, raw = observe_file(resource_id, path)
        assert raw == path.read_bytes()
        assert fingerprint.sha256 is not None
        observations.append(fingerprint)

    # ABSENT is a first-class observation; creating the file invalidates the plan.
    absent_path = root / "optional-input.yaml"
    absent, absent_raw = observe_file("generation.optional", absent_path)
    assert absent.state == "absent" and absent_raw is None
    observations.append(absent)

    artifact = b"domain:example.org\nfull:login.example.org\n"
    sidecar = b'{"schema_version":1,"output_sha256":"candidate"}\n'
    candidate = ClientWhitelistCandidate.build(
        observations,
        artifact,
        sidecar,
        operation_id="a" * 32,
        created_at="2026-12-17T00:00:00+00:00",
    )
    assert candidate.verify_digest()
    assert candidate.artifact_bytes == artifact
    assert candidate.sidecar_bytes == sidecar
    assert candidate.plan_sha256 != candidate.artifact_sha256
    revalidate_observations(candidate)

    # Exact plan is stable across JSON serialization and deserialization.
    restored = ClientWhitelistCandidate.from_dict(
        json.loads(json.dumps(candidate.to_dict()))
    )
    assert restored == candidate
    assert restored.verify_digest()

    # Non-file observations bind checkout identity/ref/dirty state and renderer inputs.
    context = {
        "dlc.checkout": "origin=https://github.com/v2fly/domain-list-community.git;head=" + "a" * 40 + ";clean=true",
        "renderer.source": "sha256:" + "b" * 64,
    }
    context_candidate = ClientWhitelistCandidate.build(
        observations,
        artifact,
        sidecar,
        operation_id="c" * 32,
        created_at="2026-12-17T00:00:00+00:00",
        context=context,
    )
    revalidate_observations(context_candidate, current_context=context)
    raises(CandidateError, revalidate_observations, context_candidate)
    drifted_context = dict(context)
    drifted_context["dlc.checkout"] = "origin=https://github.com/v2fly/domain-list-community.git;head=" + "d" * 40 + ";clean=false"
    raises(
        CandidateError,
        revalidate_observations,
        context_candidate,
        current_context=drifted_context,
    )
    context_round_trip = ClientWhitelistCandidate.from_dict(
        json.loads(json.dumps(context_candidate.to_dict()))
    )
    assert context_round_trip == context_candidate
    assert context_round_trip.verify_digest()

    # ABA mutation: the bytes are restored, but the file changed during the
    # confirmation interval. ctime identity must still invalidate the plan.
    aba_path = root / "aba-input.yaml"
    aba_original = b"reviewed-content"
    aba_path.write_bytes(aba_original)
    os.chmod(aba_path, 0o600)
    aba_fingerprint, _ = observe_file("source.aba", aba_path)
    aba_candidate = ClientWhitelistCandidate.build(
        (aba_fingerprint,),
        b"artifact",
        b"sidecar",
        operation_id="d" * 32,
        created_at="2026-12-17T00:00:00+00:00",
    )
    aba_path.write_bytes(b"temporary-different-content")
    time.sleep(0.01)
    aba_path.write_bytes(aba_original)
    restored_fingerprint, _ = observe_file("source.aba", aba_path)
    assert restored_fingerprint.sha256 == aba_fingerprint.sha256
    assert restored_fingerprint.inode == aba_fingerprint.inode
    assert restored_fingerprint.ctime_ns != aba_fingerprint.ctime_ns
    raises(CandidateError, revalidate_observations, aba_candidate)

    # Persist is exclusive, private, durable and reloadable.
    candidate_dir = root / "candidates"
    candidate_dir.mkdir(mode=0o700)
    candidate_path = persist_candidate(candidate_dir / "operation.json", candidate)
    assert stat.S_IMODE(candidate_path.stat().st_mode) == 0o600
    assert load_candidate(candidate_path) == candidate
    raises(CandidateError, persist_candidate, candidate_path, candidate)

    # Candidate deserialization rejects malformed types with the public error.
    malformed = candidate.to_dict()
    malformed["artifact_sha256"] = 123
    raises(CandidateError, ClientWhitelistCandidate.from_dict, malformed)
    malformed = candidate.to_dict()
    malformed["observations"][0]["state"] = []
    raises(CandidateError, ClientWhitelistCandidate.from_dict, malformed)
    raises(
        CandidateError,
        ClientWhitelistCandidate.build,
        (object(),),
        artifact,
        sidecar,
    )

    # The containing directory must remain private when loading a candidate.
    os.chmod(candidate_dir, 0o755)
    raises(CandidateError, load_candidate, candidate_path)
    os.chmod(candidate_dir, 0o700)

    # A same-path content update invalidates the confirmed candidate.
    generation.write_bytes(b"schema_version: 2\n")
    raises(CandidateError, revalidate_observations, candidate)

    # A resource absent at preview becoming present is also stale.
    absent_path.write_bytes(b"new")
    os.chmod(absent_path, 0o600)
    raises(CandidateError, revalidate_observations, candidate)

    # Candidate contents are digest-bound; changing either exact output fails.
    tampered = candidate.to_dict()
    tampered["artifact_b64"] = "eA=="
    raises(CandidateError, ClientWhitelistCandidate.from_dict, tampered)
    tampered = candidate.to_dict()
    tampered["sidecar_sha256"] = "0" * 64
    raises(CandidateError, ClientWhitelistCandidate.from_dict, tampered)

    # Symlink input paths are rejected rather than followed.
    real_input = root / "real.yaml"
    link_input = root / "linked.yaml"
    real_input.write_bytes(b"data")
    link_input.symlink_to(real_input)
    raises(CandidateError, observe_file, "generation.link", link_input)

    # Existing unknown candidate content cannot be overwritten.
    candidate_path.write_text("{}")
    raises(CandidateError, load_candidate, candidate_path)

print("Client Whitelist immutable candidate regression tests passed.")
