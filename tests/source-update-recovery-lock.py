#!/usr/bin/env python3
"""Bounded subprocess acceptance for source-update recovery and shared flock ordering."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


CHILD = r"""
import builtins
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import yaml

repo_root = Path(sys.argv[1]).resolve()
root = Path(sys.argv[2]).resolve()
os.chmod(root, 0o700)
sys.path.insert(0, str(repo_root / "lib"))

import routing.source_auto_update as updater
from routing import client_whitelist_lifecycle, protection_manager
from routing.whitelist import api as whitelist_api

state = root / "state"
routing = state / "routing"
for directory in (
    state,
    routing,
    routing / "sources",
    routing / "zones",
    routing / "generated",
    routing / "backups",
    routing / "pending",
    state / "ownership",
):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)

updater.STATE = state
updater.LOCK = routing / "auto-update.lock"
updater.CONFIG = routing / "auto-update.yaml"
updater.RESULT = routing / "auto-update-result.json"
updater.REPORT = routing / "auto-update-report.md"
updater.PENDING = routing / "pending" / "source-update"
updater.BACKUPS = routing / "backups" / "source-auto-update"
updater.BACKUPS.mkdir(mode=0o700)
updater.DEFAULT_PROVIDER_FILE = routing / "sources" / "domain-provider.yaml"
updater.ZONE = routing / "zones" / "ru.zone"
updater.IPV6_ZONE = routing / "zones" / "ru6.zone"
updater.GENERATED = routing / "generated" / "client-whitelist.txt"
client_whitelist_lifecycle.DEFAULT_STATE_FILE = routing / "client-whitelist-lifecycle.json"

repository = "https://github.com/v2fly/domain-list-community.git"
seed = root / "seed"
seed.mkdir()
subprocess.run(["git", "init", "-q", str(seed)], check=True)
subprocess.run(["git", "-C", str(seed), "config", "user.name", "Recovery Test"], check=True)
subprocess.run(["git", "-C", str(seed), "config", "user.email", "recovery-test@example.invalid"], check=True)
(seed / "README.md").write_text("sealed source snapshot\n", encoding="utf-8")
subprocess.run(["git", "-C", str(seed), "add", "README.md"], check=True)
subprocess.run(["git", "-C", str(seed), "commit", "-q", "-m", "fixture"], check=True)
subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", repository], check=True)
commit = subprocess.run(
    ["git", "-C", str(seed), "rev-parse", "--verify", "HEAD"],
    check=True, capture_output=True, text=True,
).stdout.strip()

def checkout_path(provider_id, revision, *, state_dir):
    return Path(state_dir) / "routing" / "sources" / "providers" / f"{provider_id}-{revision[:12]}"

updater.checkout_path = checkout_path
new_checkout = checkout_path("v2fly", commit, state_dir=state)
new_checkout.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
shutil.copytree(seed, new_checkout)

provider = {
    "schema_version": 1,
    "provider_id": "v2fly",
    "repository": repository,
    "ref": "refs/heads/master",
    "commit": commit,
    "tags": ["youtube", "google"],
}
provider_raw = yaml.safe_dump(provider, allow_unicode=True, sort_keys=False).encode("utf-8")
lifecycle_path = client_whitelist_lifecycle.DEFAULT_STATE_FILE
lifecycle_baseline = {
    "schema_version": 1,
    "kind": client_whitelist_lifecycle.STATE_KIND,
    "status": "ACTIVE",
    "created_at": "2026-12-19T00:00:00+00:00",
    "updated_at": "2026-12-19T01:00:00+00:00",
    "artifact_sha256": "a" * 64,
    "delivery_fingerprint": "e" * 64,
    "plan_sha256": "f" * 64,
    "scope_mode": "EXPLICIT_API_FORMAT_SCOPE",
    "formats": ["singbox", "xray"],
    "templates": [
        {
            "format": "singbox", "template_type": "singbox", "name": "Baseline Sing-box",
            "uuid": "11111111-1111-4111-8111-111111111111", "field": "json",
            "original_payload": {"route": {"rules": []}}, "original_sha256": "1" * 64,
            "managed_payload": {"route": {"rules": []}}, "managed_sha256": "2" * 64,
        },
        {
            "format": "xray", "template_type": "xray", "name": "Baseline Xray",
            "uuid": "22222222-2222-4222-8222-222222222222", "field": "json",
            "original_payload": {"routing": {"rules": []}}, "original_sha256": "3" * 64,
            "managed_payload": {"routing": {"rules": []}}, "managed_sha256": "4" * 64,
        },
    ],
    "baseline_sidecar": {"schema_version": 1, "templates": {}},
    "baseline_sidecar_existed": False,
    "managed_sidecar": {"schema_version": 1, "templates": {}},
    "managed_sidecar_existed": False,
}
def persist_lifecycle_state(document):
    unsigned = {key: value for key, value in document.items() if key != "state_sha256"}
    saved = {**unsigned, "state_sha256": whitelist_api._sha256(unsigned)}
    lifecycle_path.write_text(
        json.dumps(saved, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    os.chmod(lifecycle_path, 0o600)
    return saved
def reset_lifecycle_state():
    return persist_lifecycle_state(lifecycle_baseline)
initial_lifecycle = reset_lifecycle_state()
lifecycle_sha = hashlib.sha256(lifecycle_path.read_bytes()).hexdigest()
panel_binding = {
    "schema_version": 1,
    "lifecycle_status": "ACTIVE",
    "lifecycle_state_sha256": lifecycle_sha,
    "delivery_fingerprint": "e" * 64,
    "plan_sha256": "f" * 64,
    "formats": ["singbox", "xray"],
}

payloads = {
    "provider.yaml": provider_raw,
    "ru.zone": b"ipv4-zone-fixture\n",
    "ru6.zone": b"ipv6-zone-fixture\n",
    "client-whitelist.txt": b"domain:example.org\n",
    "client-whitelist.txt.manifest.json": b'{"artifact":"fixture"}\n',
}
targets = {
    "provider.yaml": updater.DEFAULT_PROVIDER_FILE,
    "ru.zone": updater.ZONE,
    "ru6.zone": updater.IPV6_ZONE,
    "client-whitelist.txt": updater.GENERATED,
    "client-whitelist.txt.manifest.json": Path(str(updater.GENERATED) + ".manifest.json"),
}
for name, raw in payloads.items():
    targets[name].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    targets[name].write_bytes(raw)
files = {name: hashlib.sha256(raw).hexdigest() for name, raw in payloads.items()}

manifest_payload = {
    "schema_version": 2,
    "kind": "server-deployment-routing-source-update-candidate",
    "checked_at": "2026-12-20T04:00:00+00:00",
    "provider_id": provider["provider_id"],
    "repository": provider["repository"],
    "ref": provider["ref"],
    "commit": commit,
    "files": files,
    "checkout_origin": repository,
    "checkout_head": commit,
    "checkout_clean": True,
    "panel_binding": panel_binding,
}
bundle_sha = hashlib.sha256(updater._canonical_bundle_bytes(manifest_payload)).hexdigest()
manifest = {**manifest_payload, "bundle_sha256": bundle_sha}
old_commit = "1" * 40
old_checkout = checkout_path("v2fly", old_commit, state_dir=state)

def write_panel_journal(name, phase="LOCAL_COMMITTED_PANEL_PENDING"):
    backup = updater.BACKUPS / name
    backup.mkdir(mode=0o700)
    (backup / updater.BUNDLE_MANIFEST_NAME).write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8"
    )
    (backup / "candidate-provider.yaml").write_bytes(provider_raw)
    index = {
        "schema_version": 5,
        "phase": phase,
        "created_at": "2026-12-20T04:00:00+00:00",
        "files_existed": {name: True for name in payloads},
        "previous_sha256": {name: "0" * 64 for name in payloads},
        "previous_modes": {name: 0o600 for name in payloads},
        "previous_checkout": str(old_checkout),
        "new_checkout": str(new_checkout),
        "previous_checkout_existed": False,
        "new_checkout_existed_before": False,
        "previous_checkout_moved": False,
        "new_checkout_installed": True,
        "previous_provider_id": "v2fly",
        "previous_commit": old_commit,
        "new_provider_id": "v2fly",
        "new_commit": commit,
        "promoted_sha256": dict(files),
        "candidate_bundle_sha256": bundle_sha,
        "candidate_artifact_sha256": files["client-whitelist.txt"],
        "candidate_sidecar_sha256": files["client-whitelist.txt.manifest.json"],
        "panel_binding": panel_binding,
        "panel_lifecycle_baseline_sha256": updater._lifecycle_disable_baseline_sha256(lifecycle_baseline),
        "candidate_directory": str(root / "candidate"),
        "published_targets": list(payloads),
    }
    (backup / "backup-index.json").write_text(json.dumps(index), encoding="utf-8")
    return backup

def read_index(backup):
    return json.loads((backup / "backup-index.json").read_text(encoding="utf-8"))

def fake_panel_sync(**kwargs):
    expected = {
        "expected_artifact_sha256": files["client-whitelist.txt"],
        "expected_sidecar_sha256": files["client-whitelist.txt.manifest.json"],
        "panel_binding": panel_binding,
    }
    assert kwargs == expected, kwargs
    # This models the real action/lifecycle layer acquiring the exact same
    # resource lock set. It must succeed because recovery has released it.
    with updater.ordered_lock_lease(
        updater._managed_resource_lock_paths(old_checkout, new_checkout)
    ):
        current = client_whitelist_lifecycle._load_state(lifecycle_path)
        updated = dict(current)
        updated["updated_at"] = "2026-12-20T04:30:00+00:00"
        updated["artifact_sha256"] = files["client-whitelist.txt"]
        updated["delivery_fingerprint"] = panel_binding["delivery_fingerprint"]
        updated["plan_sha256"] = panel_binding["plan_sha256"]
        updated["formats"] = list(panel_binding["formats"])
        persist_lifecycle_state(updated)
    return {
        "mode": "SYNCHRONIZED",
        "status": "ACTIVE",
        "panel_changed": True,
        "changed_templates": 2,
        "plan_sha256": panel_binding["plan_sha256"],
        "delivery_fingerprint": panel_binding["delivery_fingerprint"],
        "lifecycle_state_sha256": panel_binding["lifecycle_state_sha256"],
    }

updater.synchronize_active_client_templates = fake_panel_sync

def fake_preview_disable():
    current = client_whitelist_lifecycle._load_state(lifecycle_path)
    return {"status": "READY", "state_sha256": current["state_sha256"]}

client_whitelist_lifecycle.preview_disable = fake_preview_disable

# Simulate a process crash after enable_or_update durably wrote ACTIVE, but
# before _mark_promotion_panel_result() moved the source journal to COMMITTED.
# Recovery must verify the live Panel read-back and finalize without retrying
# the already-completed mutating lifecycle transaction.
reset_lifecycle_state()
post_sync_crash_backup = write_panel_journal("20261220T040000Z")
original_lifecycle_sha = panel_binding["lifecycle_state_sha256"]
fake_panel_sync(
    expected_artifact_sha256=files["client-whitelist.txt"],
    expected_sidecar_sha256=files["client-whitelist.txt.manifest.json"],
    panel_binding=panel_binding,
)
post_sync_state = client_whitelist_lifecycle._load_state(lifecycle_path)
assert post_sync_state["state_sha256"] != original_lifecycle_sha
repeated_panel_calls = []
def forbid_repeated_panel_mutation(**kwargs):
    repeated_panel_calls.append(kwargs)
    raise AssertionError("recovery repeated a completed Panel lifecycle mutation")
updater.synchronize_active_client_templates = forbid_repeated_panel_mutation
with updater.state_lock():
    post_sync_recovered = updater.recover_incomplete_promotions()
assert read_index(post_sync_crash_backup)["phase"] == "COMMITTED"
assert read_index(post_sync_crash_backup)["panel_result"]["reconciled_existing_checkpoint"] is True
assert repeated_panel_calls == []
assert {"backup": str(post_sync_crash_backup), "phase": "COMMITTED"} in post_sync_recovered["recovered"]

# A forged journal baseline must not authorize recovery, even when the
# lifecycle file itself is still the exact pre-sync state.
reset_lifecycle_state()
tampered_baseline_backup = write_panel_journal("20261220T040000B")
tampered_baseline_index = read_index(tampered_baseline_backup)
tampered_baseline_index["panel_lifecycle_baseline_sha256"] = "9" * 64
(tampered_baseline_backup / "backup-index.json").write_text(
    json.dumps(tampered_baseline_index), encoding="utf-8"
)
panel_readback_attempts = []
def track_preview_disable():
    panel_readback_attempts.append(True)
    return fake_preview_disable()
client_whitelist_lifecycle.preview_disable = track_preview_disable
try:
    with updater.state_lock():
        updater.recover_incomplete_promotions()
except updater.UpdateRecoveryRequired:
    pass
else:
    raise AssertionError("tampered immutable lifecycle baseline was accepted")
assert read_index(tampered_baseline_backup)["phase"] == "PANEL_RECOVERY_REQUIRED"
assert panel_readback_attempts == []
shutil.rmtree(tampered_baseline_backup)

# A matching local ACTIVE checkpoint is not enough: live read-only Panel
# verification must also pass before the source journal can become COMMITTED.
reset_lifecycle_state()
panel_conflict_backup = write_panel_journal("20261220T040000C")
fake_panel_sync(
    expected_artifact_sha256=files["client-whitelist.txt"],
    expected_sidecar_sha256=files["client-whitelist.txt.manifest.json"],
    panel_binding=panel_binding,
)
panel_conflict_state = client_whitelist_lifecycle._load_state(lifecycle_path)
panel_conflict_reads = []
def conflicting_panel_readback():
    panel_conflict_reads.append(True)
    return {"status": "CONFLICT", "state_sha256": panel_conflict_state["state_sha256"]}
client_whitelist_lifecycle.preview_disable = conflicting_panel_readback
try:
    with updater.state_lock():
        updater.recover_incomplete_promotions()
except updater.UpdateRecoveryRequired:
    pass
else:
    raise AssertionError("post-sync lifecycle checkpoint was committed despite Panel read-back conflict")
assert read_index(panel_conflict_backup)["phase"] == "PANEL_RECOVERY_REQUIRED"
assert panel_conflict_reads == [True]
shutil.rmtree(panel_conflict_backup)
client_whitelist_lifecycle.preview_disable = fake_preview_disable
updater.synchronize_active_client_templates = fake_panel_sync

# Opposite resource enumeration must resolve to one identical globally
# ordered lock set. Both workers then acquire the real resource flocks concurrently.
forward_paths = updater._managed_resource_lock_paths(old_checkout, new_checkout)
reverse_paths = updater._managed_resource_lock_paths(new_checkout, old_checkout)
assert forward_paths == reverse_paths

# The updater and Client Whitelist writer must name the same shared resources,
# not merely use independently sorted lock lists.
override_path = updater.DEFAULT_PROVIDER_FILE.parent / "client-whitelist-overrides.yaml"
client_context = {
    "source.provider_path": str(updater.DEFAULT_PROVIDER_FILE),
    "source.override_path": str(override_path),
    "dlc.checkout_path": str(new_checkout),
    "artifact.path": str(updater.GENERATED),
    "ru_zone.lock_path": str(routing / "locks" / ".ru-zone.lock"),
    "ru_zone.ipv6_lock_path": str(routing / "locks" / ".ru6-zone.lock"),
    "lifecycle.state_path": str(lifecycle_path),
}
client_locks = set(protection_manager._client_whitelist_lock_paths(client_context))
old_checkout_lock = old_checkout.parent / ("." + old_checkout.name + ".lock")
assert client_locks == set(forward_paths) - {old_checkout_lock}, (
    "Client Whitelist and source updater resource lock sets diverged",
    sorted(map(str, client_locks)),
    sorted(map(str, set(forward_paths) - {old_checkout_lock})),
)

with ThreadPoolExecutor(max_workers=2) as pool:
    barrier = threading.Barrier(2)
    def acquire_reverse(paths):
        barrier.wait()
        with updater.ordered_lock_lease(paths):
            time.sleep(0.03)
        return True
    first = pool.submit(acquire_reverse, forward_paths)
    second = pool.submit(acquire_reverse, reverse_paths)
    assert first.result(timeout=3) is True
    assert second.result(timeout=3) is True

# A payload changed after promotion must prevent any retrying Panel call.
tampered_backup = write_panel_journal("20261220T040001Z")
updater.ZONE.write_bytes(payloads["ru.zone"] + b"tampered")
try:
    with updater.state_lock():
        updater.recover_incomplete_promotions()
except updater.UpdateRecoveryRequired:
    pass
else:
    raise AssertionError("tampered source payload passed Panel recovery validation")
assert read_index(tampered_backup)["phase"] == "PANEL_RECOVERY_REQUIRED"
assert updater.ZONE.read_bytes() == payloads["ru.zone"] + b"tampered"

# Restore the exact bytes, then prove Panel recovery can reacquire the same
# resource flock set without a nested-flock deadlock.
updater.ZONE.write_bytes(payloads["ru.zone"])
with updater.state_lock():
    recovered = updater.recover_incomplete_promotions()
assert read_index(tampered_backup)["phase"] == "COMMITTED"
assert {"backup": str(tampered_backup), "phase": "COMMITTED"} in recovered["recovered"]

# If a resource changes while the Panel transaction runs, the post-sync
# reacquisition must refuse COMMITTED and retain a recovery marker.
reset_lifecycle_state()
drift_backup = write_panel_journal("20261220T040002Z")
def sync_then_drift(**kwargs):
    result = fake_panel_sync(**kwargs)
    updater.IPV6_ZONE.write_bytes(payloads["ru6.zone"] + b"drift")
    return result
updater.synchronize_active_client_templates = sync_then_drift
try:
    with updater.state_lock():
        updater.recover_incomplete_promotions()
except updater.UpdateRecoveryRequired:
    pass
else:
    raise AssertionError("post-Panel active source drift was incorrectly committed")
assert read_index(drift_backup)["phase"] == "PANEL_RECOVERY_REQUIRED"

# Restore the payload, then retry the exact sealed journal successfully.
updater.IPV6_ZONE.write_bytes(payloads["ru6.zone"])
updater.synchronize_active_client_templates = fake_panel_sync
reset_lifecycle_state()
with updater.state_lock():
    repaired = updater.recover_incomplete_promotions()
assert read_index(drift_backup)["phase"] == "COMMITTED"
assert {"backup": str(drift_backup), "phase": "COMMITTED"} in repaired["recovered"]

# An ambiguous/lost Panel response must leave the journal non-committed.
# A later retry is permitted only with the same manifest, bundle digest and
# artifact/sidecar hashes.
reset_lifecycle_state()
ambiguous_backup = write_panel_journal("20261220T040002A")
sealed_sha = read_index(ambiguous_backup)["candidate_bundle_sha256"]
def ambiguous_panel_sync(**kwargs):
    expected = {
        "expected_artifact_sha256": files["client-whitelist.txt"],
        "expected_sidecar_sha256": files["client-whitelist.txt.manifest.json"],
        "panel_binding": panel_binding,
    }
    assert kwargs == expected
    with updater.ordered_lock_lease(
        updater._managed_resource_lock_paths(old_checkout, new_checkout)
    ):
        pass
    return {
        "mode": "FAILED",
        "status": "UNKNOWN",
        "panel_changed": None,
        "error": "simulated lost Panel response after remote commit",
    }
updater.synchronize_active_client_templates = ambiguous_panel_sync
try:
    with updater.state_lock():
        updater.recover_incomplete_promotions()
except updater.UpdateRecoveryRequired:
    pass
else:
    raise AssertionError("ambiguous Panel response was reported as committed")
assert read_index(ambiguous_backup)["phase"] == "PANEL_RECOVERY_REQUIRED"
assert read_index(ambiguous_backup)["candidate_bundle_sha256"] == sealed_sha
updater.synchronize_active_client_templates = fake_panel_sync
with updater.state_lock():
    retried = updater.recover_incomplete_promotions()
assert read_index(ambiguous_backup)["phase"] == "COMMITTED"
assert read_index(ambiguous_backup)["candidate_bundle_sha256"] == sealed_sha
assert {"backup": str(ambiguous_backup), "phase": "COMMITTED"} in retried["recovered"]

# Exercise the real public scheduled entrypoint. Its ACTIVE ownership gate
# must run before recovery; a pending candidate then stops source/network IO.
class FakeOwnershipLifecycle:
    def __init__(self, store, systemd_dir=None):
        self.store = store
    def verify_active(self, specs):
        assert len(specs) == 2
        ownership_gate.append(True)
ownership_gate = []
updater.CONFIG.write_text(
    "schema_version: 1\nenabled: true\nschedule: weekly\nupdated_at: null\n",
    encoding="utf-8",
)
os.chmod(updater.CONFIG, 0o600)
updater.PENDING.mkdir(parents=True, mode=0o700)

# Missing/invalid Ownership must stop a scheduled invocation before journal
# recovery or Panel I/O, even when a pending Panel transaction exists.
reset_lifecycle_state()
blocked_backup = write_panel_journal("20261220T040003A")
panel_attempts = []
def forbidden_panel_sync(**kwargs):
    panel_attempts.append(kwargs)
    raise AssertionError("Panel sync bypassed the scheduled Ownership ACTIVE gate")
updater.synchronize_active_client_templates = forbidden_panel_sync
class RejectOwnershipLifecycle:
    def __init__(self, store, systemd_dir=None):
        pass
    def verify_active(self, specs):
        raise RuntimeError("simulated Ownership not ACTIVE")
updater.SystemdUnitLifecycle = RejectOwnershipLifecycle
try:
    updater.run_update(scheduled=True)
except RuntimeError as exc:
    assert "Ownership not ACTIVE" in str(exc)
else:
    raise AssertionError("scheduled updater bypassed failed Ownership ACTIVE verification")
assert read_index(blocked_backup)["phase"] == "LOCAL_COMMITTED_PANEL_PENDING"
assert panel_attempts == []
# Remove the still-pending fixture journal after proving the gate blocked it;
# its recovery is exercised separately below with ACTIVE ownership.
shutil.rmtree(blocked_backup)

# With verified ACTIVE ownership, scheduled recovery may proceed; pending
# candidate state then stops before downloading or preparing another update.
updater.synchronize_active_client_templates = fake_panel_sync
updater.SystemdUnitLifecycle = FakeOwnershipLifecycle
reset_lifecycle_state()
scheduled_backup = write_panel_journal("20261220T040003Z")
scheduled = updater.run_update(scheduled=True)
assert scheduled["mode"] == "REVIEW_ALREADY_PENDING", scheduled
assert ownership_gate == [True]
assert not blocked_backup.exists()
assert read_index(scheduled_backup)["phase"] == "COMMITTED"
shutil.rmtree(updater.PENDING)

class TTYProxy:
    def __init__(self, stream):
        self.stream = stream
    def isatty(self):
        return True
    def __getattr__(self, name):
        return getattr(self.stream, name)

# approve_pending must enter recovery under the admission lock before it
# refuses the deliberately absent pending candidate.
updater.PENDING = root / "missing-approve" / "source-update"
reset_lifecycle_state()
approve_backup = write_panel_journal("20261220T040004Z")
old_stdin, old_stdout = sys.stdin, sys.stdout
sys.stdin, sys.stdout = TTYProxy(sys.stdin), TTYProxy(sys.stdout)
try:
    try:
        updater.approve_pending()
    except updater.UpdateError as exc:
        assert "no safe pending source candidate" in str(exc)
    else:
        raise AssertionError("approve_pending accepted an absent candidate")
finally:
    sys.stdin, sys.stdout = old_stdin, old_stdout
assert read_index(approve_backup)["phase"] == "COMMITTED"

# rollback_latest must also release recovery resource locks before returning
# to its own TTY confirmation flow. Declining keeps the backup untouched.
reset_lifecycle_state()
rollback_backup = write_panel_journal("20991231T235959Z")
old_stdin, old_stdout = sys.stdin, sys.stdout
old_input = builtins.input
sys.stdin, sys.stdout = TTYProxy(sys.stdin), TTYProxy(sys.stdout)
builtins.input = lambda _prompt="": "NO"
try:
    rolled = updater.rollback_latest()
finally:
    builtins.input = old_input
    sys.stdin, sys.stdout = old_stdin, old_stdout
assert rolled["mode"] == "CANCELLED"
assert read_index(rollback_backup)["phase"] == "COMMITTED"

print("Source-update recovery bundle integrity, post-sync CAS, and public-entrypoint lock tests passed.")
"""


def main() -> int:
    if os.geteuid() != 0:
        print("Source-update recovery lock acceptance requires root; skipped outside the privileged CI fixture.")
        return 0
    with tempfile.TemporaryDirectory(prefix="source-update-recovery-") as directory:
        root = Path(directory)
        process = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(Path(__file__).resolve().parents[1]), str(root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=3)
            raise AssertionError(
                "source-update recovery child deadlocked or exceeded 15 seconds; "
                f"stdout={stdout!r}; stderr={stderr!r}"
            )
        if process.returncode != 0:
            raise AssertionError(
                f"source-update recovery child failed ({process.returncode}); "
                f"stdout={stdout!r}; stderr={stderr!r}"
            )
        print(stdout, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
