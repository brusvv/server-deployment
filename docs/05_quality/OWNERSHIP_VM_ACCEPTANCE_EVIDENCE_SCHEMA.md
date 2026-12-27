# Ownership VM Acceptance Evidence Schema

Current immutable source-under-test pin: PR #84 snapshot `3ce02bdbb9d865514d593b4546a0e734b14af4b1` / tree `34c485b85da60eb4cc280a824d63c3f241198af4` (2026-12-27). Current trusted harness pin: `29e9165aea34404fcc3370e1ae270fea25ab326a` / tree `589a384ff668fbcc3d973147721ea9a792c803ac`. Runtime acceptance remains NOT_RUN.

**Schema version: 1.** A JSON file by itself is never PASS evidence.

## 1. Scenario document

Each completed scenario/subcase is written as an individual root-owned mode-0600 JSON file and a matching .sha256 sidecar. Example only; values are placeholders, not actual acceptance results.

~~~json
{
  "schema_version": 1,
  "scenario_id": "VM-01",
  "subcase": null,
  "phase": "complete",
  "run_id": "UUID-EXAMPLE",
  "started_at_utc": "2026-12-19T10:00:00+00:00",
  "completed_at_utc": "2026-12-19T10:04:00+00:00",
  "acceptance_commit": "3ce02bdbb9d865514d593b4546a0e734b14af4b1",
  "acceptance_tree": "34c485b85da60eb4cc280a824d63c3f241198af4",
  "harness_commit": "actual-clean-harness-commit",
  "vm_id": "operator-supplied-hypervisor-vm-id",
  "snapshot_id": "operator-supplied-powered-off-snapshot-id",
  "environment": {},
  "prerequisites": [],
  "operations": [],
  "observations_before": {},
  "observations_after": {},
  "assertions": [
    {
      "id": "unit_file_metadata",
      "expected": true,
      "actual": true,
      "observed": "root:root 0644 single-link regular files",
      "expectation": "root:root 0644 single-link regular files",
      "passed": true
    }
  ],
  "exit_codes": [0],
  "evidence_files": ["vm01.json", "vm01.json.sha256"],
  "result": "NOT_RUN",
  "recovery_pending": false,
  "requires_snapshot_restore": false
}
~~~

environment and observations_before/after are structured records, not narrative-only claims. operations identifies real source entrypoints, fixed systemctl argv/exit codes and any fault-hook phase. Secret-like fields and command output values are redacted before persistence. Raw ledger JSON, environment values and credentials are not copied into evidence.

## 2. Result semantics

| Result | Meaning | Aggregate PASS permitted? |
|---|---|---|
| PASS | Full required verifier assertion set passed, evidence complete, exact run/source/harness/VM/snapshot identity and phase match, recovery resolved. | Yes, for this scenario/subcase. |
| FAIL | One or more tested assertions failed. Evidence is retained. | No. |
| BLOCKED | Test could not proceed or recovery/reboot/snapshot prerequisite is outstanding. | No. |
| NOT_RUN | No valid completed evidence exists. | No. |

Crash-boundary evidence for VM-04/05 is initially BLOCKED. Only after a real guest reboot, identity check, explicit recovery/verification and a new resume document can that subcase become PASS. The crash document remains as historical proof.

## 3. PASS verifier contract

The verifier checks:

1. Schema version and scenario ID.
2. Current run_id; old-run evidence is stale.
3. Exact acceptance execution commit/tree.
4. Captured harness commit, VM ID and snapshot ID.
5. Correct phase (complete, crash or resume as applicable) and exact subcase.
6. Required ISO-8601 timestamps in UTC, with completion not before start.
7. All mandatory schema fields and non-empty structured environment/before/after observations.
8. Explicit recovery_pending=false for PASS.
9. Exact required assertion ID set, with no missing or duplicate IDs.
10. Each PASS assertion has expected=true, boolean actual and boolean passed; passed must equal the boolean observation.
11. A PASS operation record and exit-code record.
12. The JSON file and SHA-256 sidecar are readable, root-owned, mode 0600, single-link regular files and hash-consistent.

A status-only change from NOT_RUN to PASS is rejected. Missing assertions, stale IDs, wrong baseline, incorrect phase/subcase, non-UTC timestamps and unresolved recovery all prevent PASS. Non-PASS evidence may explicitly retain recovery_pending=true and is reported as FAIL/BLOCKED, never as PASS.

## 4. File publication and integrity

EvidenceStore publishes each JSON/sidecar pair without overwriting existing names:

1. Encode sanitized JSON and calculate SHA-256.
2. Create temporary JSON and sidecar with O_EXCL|O_NOFOLLOW, mode 0600.
3. Verify their type, owner, link count and mode; write and fsync both.
4. Publish the digest sidecar first with a create-only hard link.
5. fsync the evidence directory.
6. Publish the JSON hard link as the commit point.
7. fsync the directory again; remove temporary files and fsync the directory.

An interruption before step 6 may leave an orphan digest sidecar, but never a complete-looking JSON without its digest. Existing evidence filenames cannot be overwritten; every new run gets a UUID directory.

The evidence directory must already exist, be a real root-owned directory mode 0700 and have stable device/inode identity. Every path component is opened with O_NOFOLLOW; untrusted owners are rejected. Regular-file reads compare lstat, fstat and final pathname stat to detect symlink or inode substitution.

## 5. Preflight record

preflight.json uses schema version 3. It binds:

- unique run ID;
- operator-supplied VM ID and snapshot ID;
- SHA-256 of machine-id and current kernel boot ID;
- exact acceptance commit/tree/parents;
- exact harness commit and tree, both required as explicit CLI pins and revalidated by preflight, snapshot, live run and report;
- Ubuntu Server release/profile and systemd PID1/virtualization/version;
- effective CPU/memory constraints and filesystem total/available space;
- opt-in marker SHA-256, owner/mode/link count/device/inode/timestamps;
- pilot resources/pristine-state observations;
- operator attestations for image provenance, network isolation, no production material, VM identity and powered-off snapshot/recreate capability;
- VM-01…VM-08 initialized as NOT_RUN.

A preflight pass is not live acceptance. Snapshot IDs and hypervisor claims remain operator attestations. The required `--expected-harness-commit` and `--expected-harness-tree` values must match the clean harness checkout; a later runner invocation that supplies different pins or observes changed HEAD/tree is rejected. Before preflight/snapshot, live run and report, the executing entrypoint and imported support module must resolve to the exact expected files under that checkout; their bytes are compared with `git show` at the pinned commit using no-follow file reads. Copied entrypoints, external support imports, symlinks and byte drift are rejected before evidence creation or live side effects. Protected commands bootstrap before importing the support module: they verify the pinned entrypoint/support source bytes, replace any preloaded `sys.modules` entry and execute `compile()` on the verified bytes. Timestamp/hash-based `.pyc` loading is bypassed; imported or cached entrypoint execution is rejected.

## 6. Report aggregation

ownership-vm-acceptance.py report reads evidence and prints an aggregate JSON report to stdout. It does not write or repair scenario evidence.

Only hash-valid evidence with matching run/source/harness/VM/snapshot identity, correct phase/subcase, full schema and complete verifier assertions can count as PASS. Missing cases remain NOT_RUN, unresolved crash recovery remains BLOCKED, invalid/corrupt/stale files appear in invalid_evidence.

VM-04/05 require both a crash document and a matching resume document per boundary. VM-06 requires PASS for all seven drift variants. Any missing, invalid, failed or blocked subcase prevents an overall PASS.

## 7. Security limitation

SHA-256 is an integrity checksum, not a signature. A root user who can rewrite the evidence JSON can also recompute its sidecar. The runner prevents casual status-only conversion and makes accidental/torn writes detectable; it does not claim cryptographic authenticity against malicious root. Independent reviewers must inspect the evidence trail and operator attestations. Hypervisor snapshot/network/image attestations must be checked outside the guest.

## 8. Current status

Runner and schema development do not imply Ownership acceptance. The runner has **not** been executed on a disposable VM; VM-01…VM-08 remain NOT_RUN until separate user authorization and actual live execution.
