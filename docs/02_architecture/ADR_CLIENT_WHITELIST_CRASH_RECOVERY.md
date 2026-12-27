# ADR-CLW-001 — Durable Client Whitelist APPLYING/DISABLING Recovery

- Status: Implemented for fixture/CI acceptance; disposable VM and live test Panel acceptance pending
- Date: 2026-12-25
- Scope: Client Whitelist lifecycle transactions only
- Base: audit/pr83-self-review-20261225 @ c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba

## Context

The lifecycle previously persisted APPLYING/DISABLING as one checkpoint without recording each remote operation boundary. A process killed after a Panel PATCH could leave incomplete execution evidence. The current implementation now journals each APPLY template PATCH intent before the request and its verified result only after independent GET read-back; DISABLE records the same boundaries directly in the lifecycle transaction journal. The Panel API exposes GET /api/subscription-templates, GET /api/subscription-templates/{uuid}, and PATCH /api/subscription-templates; the inspected API client and published Python SDK do not establish an ETag/If-Match or revision-conditioned PATCH contract.

## Decision

Add a versioned transaction journal embedded in the checksummed private lifecycle state and persisted before the first external or sidecar mutation. It records:
- immutable transaction_id, operation (APPLY or DISABLE), start state and prior lifecycle snapshot needed to resume;
- exact target identity (format, template type, UUID, field);
- canonical full managed-field before/after payloads and SHA-256 fingerprints;
- sidecar before/after existence, payload and canonical fingerprints;
- operation phase, per-template PATCH/compensation intent and read-back result events, sidecar publication/restore events, resource classification observations, timestamps and diagnostic evidence.

The transaction identity is generated before entering APPLYING/DISABLING. Before each Panel PATCH, the lifecycle persists a step intent through the atomic private JSON writer; only after independent GET read-back matches the exact after-image is the step marked verified. Compensation uses the same intent/verified ordering. Sidecar publish/restore boundaries are journaled separately. The atomic writer creates a mode-0600 temporary file, fsyncs it, atomically replaces the target and fsyncs the containing directory. Sidecar unlink compensation also fsyncs the containing directory. A failed intent write aborts before its corresponding external mutation.

Recovery is an explicit serialized Action Registry operation (`routing.clientwhitelist.recover`, alias `client-recover-interrupted`) bound to the lifecycle state SHA and transaction ID. It validates the checksummed lifecycle state, journal schema/payload fingerprints and resource identities, then performs a complete read-only inventory of every target template and the sidecar. Every resource is classified as BEFORE, AFTER, BOTH (only when the recorded before/after images are identical), or THIRD/UNKNOWN; read errors are UNKNOWN. No mutation is attempted until all resources have been read and classified. Recovery may compensate only an exact AFTER image back to the transaction's BEFORE image, and only if every resource is classifiable and no third/unknown resource exists. A resource already at BEFORE or BOTH is a no-op; BOTH is accepted for COMMIT_INTENT only because the exact recorded after-image is also satisfied. Sidecar restoration is bound to PRESENT/ABSENT plus exact raw-byte SHA-256 and exact raw-byte backup (base64 inside the private checksummed journal/backup); canonical JSON payload fingerprints remain a separate schema/semantic check. Whitespace, key order, newline and UTF-8 byte changes therefore classify as THIRD even if parsed JSON is equal. The ABSENT sentinel is distinct from an empty JSON file. Existing sidecar before-images are never reconstructed from parsed JSON; callers must capture actual bytes. Publication/restoration uses Linux renameat2 compare/exchange: RENAME_EXCHANGE for an existing target with verification of the captured prior inode, RENAME_NOREPLACE for an absent target, file fsync, parent-directory fsync and exact raw-byte read-back. If renameat2 is unavailable the write fails closed; no unconditional replace fallback is permitted. Removal uses an atomically captured tombstone and retains mismatching bytes as evidence. Raw backup SHA, schema, resource UUID set, template before-images and sidecar raw before/after images are verified before recovery mutation. A failed compensation or failed read-back leaves RECOVERY_REQUIRED and retains the transaction journal and backup/evidence. On terminal COMMITTED/ROLLED_BACK, the full journal is archived under `<state-file>.transactions/<transaction-id>.json` (mode 0600, directory mode 0700); lifecycle state retains the archive path and SHA-256. Recovery is idempotent and repeatable.

For APPLY from OFF: the safe recovery target is OFF only after every Panel template and sidecar has been read back as the exact pre-transaction image. For APPLY while updating an existing ACTIVE lifecycle: safe compensation targets the recorded prior ACTIVE snapshot and its managed Panel/sidecar fingerprints; otherwise RECOVERY_REQUIRED remains. For DISABLE: safe compensation targets the prior ACTIVE managed images. Recovery never infers success from a PATCH response alone.

No recovery operation commits ACTIVE or OFF from a partial/ambiguous state. `COMMIT_INTENT` is written only after full all-resource read-back; after a restart, APPLY or DISABLE may be finalized only if every resource is independently read again as the exact transaction AFTER image, with BOTH permitted only for an identical before/after resource image. Normal compensation restores the prior lifecycle checkpoint only after full read-back, and archives the completed journal. Manual operator intervention is required when state cannot be proved.

## F-02 raw-byte journal and backup contract (schema v2)

For every APPLY/UPDATE and DISABLE transaction, the journal contains a complete sidecar image with:

- `existed`: a strict boolean; ABSENT is not an empty JSON object/file.
- `payload` + canonical `sha256`: parsed schema/semantic image.
- `raw_sha256` + `raw_bytes_b64`: exact bytes captured from the observed file; existing images cannot be synthesized from parsed JSON.

Before an APPLY journal is written, the lifecycle creates and fsyncs a private schema-v2 recovery backup containing all changed template BEFORE images and exact sidecar BEFORE bytes. The journal binds its path and raw SHA-256. DISABLE does the same for managed and baseline images before DISABLING intent. Recovery reads the backup bytes once, verifies raw SHA and schema, then checks the exact target UUID set and every template/sidecar image before Panel inventory or compensation. Corrupt/missing backup is UNKNOWN and causes no Panel PATCH.

Sidecar compare/exchange is a local filesystem CAS only; it is not Panel CAS. Existing target publication atomically exchanges the target with a durable temporary inode and verifies the captured previous bytes before discarding them. Absent target publication uses RENAME_NOREPLACE. Any mismatch is preserved/restored or retained as evidence; no blind overwrite or cleanup of third-party bytes is allowed.

## Transaction boundary map

### APPLY / enable_or_update

1. Read/validate previous lifecycle state.
2. Load artifact/provenance, credentials, discovered templates, build plan, read current sidecar.
3. Validate preview plan fingerprint and prior ACTIVE resources.
4. Construct transaction ID and full journal with every template's BEFORE/AFTER + sidecar BEFORE/AFTER.
5. Persist APPLYING journal atomically and durably. No Panel writes before this succeeds.
6. Revalidate artifact, delivery settings, sidecar, prior managed records.
7. For each changed template: GET + compare BEFORE -> PATCH AFTER -> GET + compare AFTER.
8. Publish sidecar via private temp write + fsync + replace + directory fsync; read back.
9. Read back all template resources and sidecar as a complete set.
10. Persist APPLY `COMMIT_INTENT`; archive the terminal journal; only then persist ACTIVE state with the immutable archive path/SHA receipt.

Crash windows and recovery observations:
- before boundary 5: no external mutation is authorized; previous state remains authoritative.
- after 5 / during local checks: all resources expected BEFORE; recover verifies, then restores prior state.
- between any two steps of 7: some templates may be BEFORE and some AFTER; recover reads all and compensates exact AFTERs only when all are BEFORE/AFTER and no UNKNOWN/THIRD values exist.
- after sidecar rename but before fsync return: sidecar can be BEFORE or AFTER; compare exact existence/payload fingerprints before any compensation.
- during final verification or before ACTIVE durable write: same all-resource classifier; never mark ACTIVE from inferred progress.
- after durable COMMIT_INTENT, recovery may finalize ACTIVE only if all resources still equal AFTER; after the ACTIVE checkpoint write, terminal archive remains available for audit.

### DISABLE

1. Read/validate ACTIVE state and expected state SHA.
2. Read and verify all current managed templates and sidecar.
3. Create durable private backup containing full managed state and intended restore payloads.
4. Construct DISABLING transaction journal with each template BEFORE=managed / AFTER=baseline, and sidecar BEFORE=managed / AFTER=baseline, plus prior ACTIVE checkpoint.
5. Persist DISABLING journal durably.
6. For each template: GET + compare managed BEFORE -> PATCH original AFTER -> GET + compare original AFTER.
7. Restore sidecar with exact precondition; fsync file and directory; read back.
8. Read back every template and sidecar as a full set.
9. Persist DISABLE `COMMIT_INTENT`; archive the terminal journal; only then persist OFF state with the immutable archive path/SHA receipt.

Crash windows:
- after backup but before journal: no mutation; ACTIVE remains.
- after journal before first PATCH: all resources BEFORE; recovery can verify and return to ACTIVE.
- after one or more template PATCHes: mixed BEFORE/AFTER set; recovery compensates only exact AFTER values to managed BEFORE.
- after sidecar publication / during fsync: exact pair classification required; no unconditional restore.
- during compensation: recovery reclassifies all resources; it does not trust a stale in-memory attempted list.
- after successful compensation but before ACTIVE checkpoint write: repeat recovery reads all resources, sees BEFORE images and finalizes prior ACTIVE checkpoint.
- after durable COMMIT_INTENT, recovery may finalize OFF only if all resources still equal AFTER; the terminal archive remains available for audit.

## Resource classifications

- BEFORE: canonical current managed field / sidecar existence and payload hash exactly equal the recorded transaction before-image.
- AFTER: exactly equals the recorded after-image.
- THIRD: valid readable payload matching neither.
- UNKNOWN: API read failure, missing/invalid field, malformed/unverifiable sidecar, journal mismatch, identity ambiguity, or malformed resource inventory.

A transaction can be automatically compensated only when every resource is BEFORE, AFTER, or BOTH (BOTH only where both recorded images are identical). THIRD or UNKNOWN anywhere blocks all automatic writes. This all-resource preflight prevents a known conflicting resource from being discovered only after some rollback writes have already happened.

## Compensation protocol

For each AFTER resource in reverse deterministic order:
1. Re-read immediately before compensation.
2. Require exact AFTER fingerprint and stable resource identity.
3. PATCH its recorded BEFORE image (Panel) or atomically restore recorded BEFORE sidecar bytes/existence.
4. Re-read and require exact BEFORE fingerprint.
5. Persist journal progress/evidence after each resource operation.

Because the Panel exposes no confirmed conditional PATCH primitive, another external administrator can race between the second GET and PATCH. Local flock serializes this project’s cooperating writers only. Do not describe this as atomic compare-and-swap. Residual F-05 remains open.

## Rejected options

1. Blind rollback of every saved BEFORE payload: can overwrite third-party updates.
2. Resume APPLY/DISABLE forward from an intermediate state: requires a new operator confirmation and exact replay semantics; not needed to solve safe crash cleanup.
3. Infer committed operation from the final Panel shape alone: cannot distinguish our AFTER image from another actor independently creating the same payload and does not prove sidecar durability.
4. Claim Panel CAS from GET/compare/PATCH: API contract evidence is absent.

## Consequences

- Intermediate states become recoverable when all resource values are provable.
- Ambiguous or third-party state remains RECOVERY_REQUIRED; no automatic overwrite.
- Recovery is compensating, not atomic. A crash during compensation is handled by re-running the same all-resource classifier.
- F-05 remains open until Remnawave exposes and the pinned Panel build proves a server-side revision/ETag conditional update or serializes resource mutations server-side.
- Live Panel acceptance and VM acceptance remain separate gates.

## Security / durability requirements

Journal and backup are private (directory 0700, files 0600), checksum-validated, no symlink paths, and no credentials. Keep operation identity and diagnostic records. Recovery never deletes provenance when classification is ambiguous. Evidence contains hashes and bounded errors, not tokens or authorization headers.

## P1 Sidecar TOCTOU review — 2026-12-26

Recovery classification uses one opened Sidecar file descriptor. Raw bytes,
raw SHA-256, parsed JSON and semantic SHA-256 are derived from the same buffer.
The snapshot helper validates no-follow path traversal, regular-file type,
owner, mode, link count, private parent, pre/post fstat metadata and pathname
identity against the opened descriptor. Acquisition-time inconsistency is
UNKNOWN and fails closed.

COMMIT_INTENT recovery repeats the full Panel participant inventory and
takes a fresh Sidecar snapshot immediately before terminal journal archival
and ACTIVE/OFF checkpoint publication. THIRD/UNKNOWN blocks terminalization.

Concurrency limitation: the lifecycle flock protects cooperating Server
Deployment writers only. A privileged independent writer may still mutate
or replace the file after the final check and before terminal state publication.
fstat and pathname checks are detection, not a filesystem CAS. A strict global
guarantee requires every supported writer to use the same enforced lock or a
storage primitive with kernel-enforced conditional update semantics.

Status on this checkpoint: PARTIALLY MITIGATED pending exact-head CI and
independent concurrency/security review.

## Agent 8 final adversarial verification and concurrency contract — 2026-12-26

The Agent 8 follow-up made two additional acquisition defects reproducible and fixed on the isolated remediation branch:

- The ABSENT path previously returned before validating the Sidecar parent directory. A missing file under a non-private directory (0755) was accepted as an empty Sidecar. The snapshot helper now requires an operator-owned private parent for both PRESENT and ABSENT results and checks the parent identity across the absence observation.
- Path identity was checked before JSON parsing but not after parsing. A deterministic replacement during JSON parsing could therefore leave the returned snapshot describing an inode no longer named by the Sidecar path. The helper now rechecks pathname device/inode after parsing and final descriptor validation.

The accepted snapshot properties are limited to acquisition: raw bytes, raw-byte SHA-256, parsed JSON and semantic SHA-256 derive from one opened descriptor and one byte buffer; duplicate JSON keys are rejected; file type, owner, mode 0600, single hardlink, private parent, no-follow path traversal, pre/post fstat metadata and pathname identity are checked. Acquisition failures are UNKNOWN and recovery fails closed.

### Adversarial evidence

The test-only commit 173cf8d708d3e3069187a730adac47648034008c intentionally failed Run #8974 on the newly added missing-file/private-parent test. That failure reproduced the defect, rather than indicating a regression in the prior accepted suite. The subsequent fix is 6dd619417dd33cf5107a502da6fea693e8089081; its Run #8975 passed Fast/static and Integration/filesystem, including the Agent 8 adversarial additions. A further test adds the case where a transaction expects a PRESENT Sidecar but the path is missing: it must classify THIRD and preserve absence. The exact test head is 4557e78eb4c7a8c59e8691ab0dd7c4ed2cf7d63d; Run #8976 is the acceptance run for that additional assertion.

### Terminal-boundary result

Recovery performs fresh complete Panel and Sidecar revalidation for both COMMIT_INTENT → ACTIVE (APPLY) and COMMIT_INTENT → OFF (DISABLE). A deterministic test replaces the Sidecar immediately after the final classifier has returned but before journal archival. Both paths can still publish ACTIVE/OFF while the pathname now contains third-party Sidecar bytes. This does not overwrite those bytes, but it does produce a terminal lifecycle checkpoint inconsistent with the Sidecar state. The terminal checks therefore protect changes visible before/during the snapshot, but do not close the post-check window.

### Writer model and guarantees

| Writer class | Code path / mechanism | Guarantee |
|---|---|---|
| Cooperative application writers | Public Action Registry operations enter enable_or_update, disable, recover_interrupted_lifecycle or reconcile_managed_state; mutators are decorated with _serialized_lifecycle and take .client-whitelist-lifecycle.lock through ordered_lock_lease / flock | Serialized only when using the same lifecycle state path and honoring the same lock |
| Sidecar publication/removal | _atomic_private_bytes, _remove_private_file_expected, _restore_sidecar_bytes use renameat2 exchange/no-replace or captured tombstone, expected raw SHA, fsync and read-back | Conditional protection for the Sidecar publication/removal operation; not a compound transaction with Panel and lifecycle-state publication |
| Independent application/direct low-level callers | Direct use of private filesystem helpers or alternate state-file locations can bypass the default lifecycle lock | Not globally serialized unless they deliberately acquire the same lock |
| Privileged/root or manual writers | A process able to write/rename the Sidecar and not honoring the lifecycle lock | Not protected by flock; can race after the last snapshot or replace the pathname |
| External/manual writers | Editors, maintenance scripts or another service process | Only serialized if operationally required to use the same lock and service ownership boundary |

Guaranteed under the cooperative model: supported lifecycle entrypoints sharing one state-file path serialize; snapshot acquisition rejects mixed inode/byte observations detected during the read; exact Sidecar publication uses raw-byte compare/exchange preconditions; THIRD/UNKNOWN blocks automatic recovery writes.

Not guaranteed: a global Sidecar lease across the terminal journal archive and ACTIVE/OFF write; atomicity across Panel, Sidecar and local lifecycle state; protection against root/manual writers that ignore the lock; server-side conditional Panel PATCH (tracked separately as F-05).

Residual windows: a writer may change or replace the Sidecar after the final fresh snapshot and before _archive_transaction_journal / terminal state write; an absent-path observation is still a point-in-time directory/path check, not an inode lease; an alternate lifecycle state path produces a different lock file. The deterministic post-revalidation APPLY and DISABLE tests demonstrate the first window.

Operational assumption for the limited guarantee: all supported Client Whitelist mutators use the same service identity, private state directory and same lifecycle lock path; do not edit the Sidecar or run out-of-band writers during a lifecycle transaction. Linux local-filesystem renameat2, file fsync and directory fsync behavior is assumed; disposable Ubuntu 24.04 runtime acceptance has not been performed.

**Disposition: P1 PARTIALLY MITIGATED, not CLOSED.** The acquisition-level defects are fixed and fixture CI is passing at the tested SHA, but the terminal state race against a privileged non-cooperating writer is explicitly reproduced. Do not represent the lifecycle flock as a global CAS.

## Agent 8 final source/test verification — 2026-12-26

The final snapshot hardening also uses O_NONBLOCK on descriptor opens so a FIFO cannot block before the regular-file check. A FIFO regression was added. This complements the earlier fixes for ABSENT-parent privacy and pathname replacement during JSON parsing.

Final source/test HEAD: 6289ce7ead0fe42a95efe4973bab751f6ba6150f. Exact GitHub Actions Run #8984 (51872939164) passed at that SHA: Fast/static job 160374553305 SUCCESS; Integration/filesystem job 160374553842 SUCCESS. Logs include the crash-recovery contract and Agent 8 adversarial pass markers.

This CI result does not change the concurrency disposition: deterministic post-final-snapshot replacement still allows terminal ACTIVE/OFF publication against changed Sidecar bytes. P1 remains PARTIALLY MITIGATED.

## Agent 9 terminal-state concurrency supersession — 2026-12-26

The earlier local file-lock discussion in this ADR is superseded for terminal-state serialization by ADR-CLW-002: docs/02_architecture/ADR_CLIENT_WHITELIST_TERMINAL_STATE_CONCURRENCY.md. The lifecycle no longer relies on the replaceable .client-whitelist-lifecycle.lock pathname. It holds flock on opened private state/Sidecar parent directory inodes across final revalidation, journal archive and ACTIVE/OFF state persistence, in stable device/inode order.

The guarantee covers supported lifecycle writers under one canonical state path and service UID. It does not stop host root or same-service-UID code that intentionally bypasses the lifecycle API. Run #9013 at source/test SHA 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 passed Fast/static job 160389601301 and Integration/filesystem job 160389601554. Runtime Acceptance remains NOT_RUN and F-05 remains OPEN.
