# ADR-CLW-001 — Durable Client Whitelist APPLYING/DISABLING Recovery

- Status: Proposed for implementation on an isolated feature branch
- Date: 2026-12-25
- Scope: Client Whitelist lifecycle transactions only
- Base: audit/pr83-self-review-20261225 @ c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba

## Context

The lifecycle persists APPLYING before the Panel update and DISABLING before restoration, but the prior document does not contain a per-template durable progress record. A process killed after a Panel PATCH can therefore leave an intermediate lifecycle state without enough operation evidence to classify every target. Normal enable/disable rejects intermediate states. The Panel API exposes GET /api/subscription-templates, GET /api/subscription-templates/{uuid}, and PATCH /api/subscription-templates; the inspected API client and published Python SDK do not establish an ETag/If-Match or revision-conditioned PATCH contract.

## Decision

Add a versioned transaction journal embedded in the checksummed private lifecycle state and persisted before the first external or sidecar mutation. It records:
- immutable transaction_id, operation (APPLY or DISABLE), start state and prior lifecycle snapshot needed to resume;
- exact target identity (format, template type, UUID, field);
- canonical full managed-field before/after payloads and SHA-256 fingerprints;
- sidecar before/after existence, payload and canonical fingerprints;
- operation phase, resource classification observations, timestamps and diagnostic evidence.

The transaction identity is generated before entering APPLYING/DISABLING. Journal state uses the existing atomic private JSON writer (temporary file fsync, atomic replace, directory fsync), mode 0600 under mode 0700 directory. A failed state write aborts before any Panel write.

Recovery is an explicit serialized operator operation. It first validates the journal checksum/schema/identity and performs a complete read-only inventory of every target template and the sidecar. Every resource is classified as BEFORE, AFTER, or THIRD/UNKNOWN; read errors are UNKNOWN. No mutation is attempted until all resources have been read and classified. Recovery may compensate only an exact AFTER image back to the transaction's BEFORE image, and only if every resource is classifiable and no third/unknown resource exists. A resource already at BEFORE is a no-op. Sidecar restoration follows identical existence + exact-content checks. A failed compensation or failed read-back leaves RECOVERY_REQUIRED and retains the transaction journal and backup/evidence. Recovery is idempotent and repeatable.

For APPLY from OFF: the safe recovery target is OFF only after every Panel template and sidecar has been read back as the exact pre-transaction image. For APPLY while updating an existing ACTIVE lifecycle: safe compensation targets the recorded prior ACTIVE snapshot and its managed Panel/sidecar fingerprints; otherwise RECOVERY_REQUIRED remains. For DISABLE: safe compensation targets the prior ACTIVE managed images. Recovery never infers success from a PATCH response alone.

No recovery operation automatically commits ACTIVE or OFF from a partial/ambiguous state. After fully verified compensation, it restores the prior lifecycle checkpoint and records a completed recovery receipt; the original transaction evidence is retained in backup. It does not finalize the intended APPLY or DISABLE transaction. Manual operator intervention is required when the state cannot be proved.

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
10. Persist ACTIVE state and transaction completion receipt.

Crash windows and recovery observations:
- before boundary 5: no external mutation is authorized; previous state remains authoritative.
- after 5 / during local checks: all resources expected BEFORE; recover verifies, then restores prior state.
- between any two steps of 7: some templates may be BEFORE and some AFTER; recover reads all and compensates exact AFTERs only when all are BEFORE/AFTER and no UNKNOWN/THIRD values exist.
- after sidecar rename but before fsync return: sidecar can be BEFORE or AFTER; compare exact existence/payload fingerprints before any compensation.
- during final verification or before ACTIVE durable write: same all-resource classifier; never mark ACTIVE from inferred progress.
- after durable ACTIVE write: operation is complete; APPLYING recovery is no longer applicable.

### DISABLE

1. Read/validate ACTIVE state and expected state SHA.
2. Read and verify all current managed templates and sidecar.
3. Create durable private backup containing full managed state and intended restore payloads.
4. Construct DISABLING transaction journal with each template BEFORE=managed / AFTER=baseline, and sidecar BEFORE=managed / AFTER=baseline, plus prior ACTIVE checkpoint.
5. Persist DISABLING journal durably.
6. For each template: GET + compare managed BEFORE -> PATCH original AFTER -> GET + compare original AFTER.
7. Restore sidecar with exact precondition; fsync file and directory; read back.
8. Read back every template and sidecar as a full set.
9. Persist OFF state with transaction completion receipt.

Crash windows:
- after backup but before journal: no mutation; ACTIVE remains.
- after journal before first PATCH: all resources BEFORE; recovery can verify and return to ACTIVE.
- after one or more template PATCHes: mixed BEFORE/AFTER set; recovery compensates only exact AFTER values to managed BEFORE.
- after sidecar publication / during fsync: exact pair classification required; no unconditional restore.
- during compensation: recovery reclassifies all resources; it does not trust a stale in-memory attempted list.
- after successful compensation but before ACTIVE checkpoint write: repeat recovery reads all resources, sees BEFORE images and finalizes prior ACTIVE checkpoint.
- after durable OFF checkpoint: operation complete; recovery is no longer needed.

## Resource classifications

- BEFORE: canonical current managed field / sidecar existence and payload hash exactly equal the recorded transaction before-image.
- AFTER: exactly equals the recorded after-image.
- THIRD: valid readable payload matching neither.
- UNKNOWN: API read failure, missing/invalid field, malformed/unverifiable sidecar, journal mismatch, identity ambiguity, or malformed resource inventory.

A transaction can be automatically compensated only when every resource is BEFORE or AFTER and at least one is AFTER. THIRD or UNKNOWN anywhere blocks all automatic writes. This all-resource preflight prevents a known conflicting resource from being discovered only after some rollback writes have already happened.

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
