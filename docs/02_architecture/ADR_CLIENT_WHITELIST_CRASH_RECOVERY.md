# ADR-CLW-001 — Durable Client Whitelist APPLYING/DISABLING Recovery

- Status: Fixture/CI implementation in progress; F-02 remains OPEN pending raw-byte sidecar provenance, complete fault-injection coverage, disposable VM and live Panel acceptance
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
- sidecar before/after existence, payload and canonical fingerprints (raw-byte provenance remains an explicit residual blocker);
- operation phase, per-template PATCH/compensation intent and read-back result events, sidecar publication/restore events, resource classification observations, timestamps and diagnostic evidence.

The transaction identity is generated before entering APPLYING/DISABLING. Before each Panel PATCH, the lifecycle persists a step intent through the atomic private JSON writer; only after independent GET read-back matches the exact after-image is the step marked verified. Compensation uses the same intent/verified ordering. Sidecar publish/restore boundaries are journaled separately. The atomic writer creates a mode-0600 temporary file, fsyncs it, atomically replaces the target and fsyncs the containing directory. Sidecar unlink compensation also fsyncs the containing directory. A failed intent write aborts before its corresponding external mutation.

Recovery is an explicit serialized Action Registry operation (`routing.clientwhitelist.recover`, alias `client-recover-interrupted`) bound to the lifecycle state SHA and transaction ID. It validates the checksummed lifecycle state, journal schema/payload fingerprints and resource identities, then performs a complete read-only inventory of every target template and the sidecar. Every resource is classified as BEFORE, AFTER, BOTH, THIRD or UNKNOWN; BOTH means the exact before- and after-images are identical. Read errors are UNKNOWN. No mutation is attempted until all resources have been read and classified. Recovery may compensate only an exact AFTER image back to the transaction's BEFORE image, and only if every resource is classifiable and no third/unknown resource exists. A resource already at BEFORE is a no-op. Sidecar restoration follows existence + canonical JSON payload fingerprints. Whitespace-only changes that parse to the same JSON object are not distinguished by the current semantic fingerprint; byte-for-byte sidecar provenance remains a BLOCKING F-02 item. Current sidecar reads also require operator ownership, mode 0600, a private operator-owned parent, and a single-link regular file; symlink and hardlink targets are rejected. A failed compensation or failed read-back leaves RECOVERY_REQUIRED and retains the transaction journal and backup/evidence. On terminal COMMITTED/ROLLED_BACK, the full journal is archived under `<state-file>.transactions/<transaction-id>.json` (mode 0600, directory mode 0700); lifecycle state retains the archive path and SHA-256. Recovery is idempotent and repeatable.

For APPLY from OFF: the safe recovery target is OFF only after every Panel template and sidecar has been read back as the exact pre-transaction image. For APPLY while updating an existing ACTIVE lifecycle: safe compensation targets the recorded prior ACTIVE snapshot and its managed Panel/sidecar fingerprints; otherwise RECOVERY_REQUIRED remains. For DISABLE: safe compensation targets the prior ACTIVE managed images. Recovery never infers success from a PATCH response alone.

Malformed journal recovery is diagnostic-only: original lifecycle/journal bytes remain unchanged and a create-only adjacent evidence record is written. DISABLE performs a final all-template plus sidecar read-back after per-resource restores and before COMMIT_INTENT. No recovery operation commits ACTIVE or OFF from a partial/ambiguous state. `COMMIT_INTENT` is written only after full all-resource read-back; after a restart, APPLY or DISABLE may be finalized only if every resource is independently read again as the exact transaction AFTER image. Normal compensation restores the prior lifecycle checkpoint only after full read-back, and archives the completed journal. Manual operator intervention is required when state cannot be proved.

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

A transaction can be automatically compensated only when every resource is BEFORE, AFTER or BOTH and at least one resource requires a change. BOTH is a no-op image and is accepted as the exact AFTER image for COMMIT_INTENT. THIRD or UNKNOWN anywhere blocks all automatic writes. THIRD or UNKNOWN anywhere blocks all automatic writes. This all-resource preflight prevents a known conflicting resource from being discovered only after some rollback writes have already happened.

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
