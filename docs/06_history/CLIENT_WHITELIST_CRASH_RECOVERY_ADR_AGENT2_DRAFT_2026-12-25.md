> **Historical archive notice:** Imported from `feature/client-whitelist-crash-recovery-agent2-20261225` during branch consolidation on 2026-12-27. This document preserves provenance and historical evidence only. It is not a statement of current implementation, CI, review, or runtime acceptance. Verify current source and exact-head evidence before relying on any procedure.

# ADR-CW-CRASH-RECOVERY — Durable Client Whitelist Transaction Journal

- Status: Proposed implementation contract
- Date: 2026-12-25
- Scope: Client Whitelist lifecycle APPLY/UPDATE and DISABLE
- Parent: `audit/pr83-self-review-20261225` at `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba`

## Context

The lifecycle persists APPLYING/DISABLING before external effects, but the operation's full ordered intent and per-resource outcomes are not independently journaled. APPLY delegates sequential remote PATCH operations and sidecar publication to `_apply_plan`; DISABLE performs sequential PATCH operations followed by sidecar restore. A process killed with SIGKILL cannot run the in-process compensation handlers. The existing lifecycle state alone is insufficient to know which remote effects were committed.

The current SDK contract registry exposes subscription-template GET list, GET by UUID, and PATCH list operations. The checked contract contains no ETag/If-Match, revision, or conditional-update operation. No server-side CAS is claimed.

## Transaction boundary map

### APPLY / UPDATE

1. Read source artifact, provenance, selector, Panel inventory and complete templates. No writes.
2. Build exact plan and before/after payloads. No writes.
3. Save private backup and durable transaction journal (`PREPARED`) containing operation UUID, direction, lifecycle state digest, template identity, before/after payload fingerprints, sidecar PRESENT/ABSENT fingerprints and backup path.
4. Persist lifecycle state `APPLYING` referencing transaction UUID and journal digest; fsync file and parent directory via private atomic writer.
5. For each changed template in deterministic plan order:
   a. GET full template and validate UUID/type/name and exact before-image.
   b. Persist journal step `PATCH_INTENT` and fsync before network call.
   c. PATCH template.
   d. GET full template; classify exact before / exact after / third / unavailable.
   e. Persist `PATCH_VERIFIED` after exact after-image read-back.
6. Verify sidecar still equals before-image. Persist sidecar intent.
7. Atomically publish sidecar; fsync file and directory; independently read bytes and verify exact after-image. Persist sidecar verified.
8. Read back every affected template and sidecar; verify exact final after-image.
9. Persist journal `COMMITTED`; write lifecycle `ACTIVE` referencing committed transaction and full read-back evidence.

Crash windows are possible between every adjacent step. In particular PATCH may commit before its result is journaled; recovery must GET and classify current state against exact before/after images. A state matching neither is third-party/unknown and must not be overwritten.

### DISABLE

1. Read and verify ACTIVE lifecycle records, every managed template and managed sidecar. No writes.
2. Save private recovery backup.
3. Persist journal `PREPARED` with exact managed before-images and original baseline after-images.
4. Persist lifecycle `DISABLING` referencing journal.
5. For each template in deterministic order:
   a. GET and verify exact managed before-image.
   b. Journal `PATCH_INTENT`, fsync.
   c. PATCH original payload.
   d. GET; exact original after-image required.
   e. Journal `PATCH_VERIFIED`, fsync.
6. Verify current sidecar is exact managed before-image; journal sidecar intent.
7. Restore baseline sidecar only if still exact managed before-image; fsync and read back exact PRESENT/ABSENT baseline.
8. Read back every template and sidecar against baseline after-images.
9. Journal `COMMITTED`; lifecycle `OFF` only after complete read-back.

### Common boundaries

- journal create/temp write/fsync/rename/parent-fsync;
- lifecycle state write/fsync/rename/parent-fsync;
- backup write/fsync/parent-fsync;
- before and after each PATCH, including uncertain timeout;
- sidecar atomic publication and directory fsync;
- compensation intent, each compensation PATCH, read-back and journal update;
- final ACTIVE/OFF state write and journal terminal phase.

## Recovery classification

For each resource, compare live state to journal before and after fingerprints:

- BEFORE: no transaction mutation visible.
- AFTER: exact transaction after-image visible.
- THIRD: neither; preserve and report conflict.
- UNKNOWN: API unavailable, malformed response, unreadable sidecar or malformed evidence.

Recovery never infers success from command return codes. `ACTIVE` and `OFF` require every target at the chosen complete image and verified read-back. If all resources are BEFORE, mark ROLLED_BACK; if all are AFTER for APPLY, commit ACTIVE only after full read-back; if mixed BEFORE/AFTER and every AFTER still exactly matches this journal, an operator-confirmed rollback may compensate only AFTER resources in reverse order. DISABLE mixed state may return to ACTIVE only after restoring every changed resource from exact baseline AFTER to exact managed BEFORE, with full read-back. Any THIRD/UNKNOWN blocks writes and persists RECOVERY_REQUIRED.

Legacy APPLYING/DISABLING state without a valid matching durable journal is diagnostic-only; recovery must not mutate remote resources.

## Sidecar contract

Record both existence and raw-byte SHA-256 for before and after. ABSENT is a distinct sentinel, not an empty JSON object. Sidecar restore/unlink is allowed only while its current raw fingerprint exactly equals the transaction after-image. Third, unreadable, missing-unexpected or symlink state is preserved and escalated. Re-read after publication/compensation.

## Concurrency contract and F-05

The local lifecycle flock serializes cooperating Server Deployment processes. All local journal/state/sidecar writes use no-follow paths, private files, atomic replace, fsync, exact byte digests and read-back. Re-read immediately before PATCH and before sidecar replace.

This does not provide an atomic remote Panel CAS. GET→compare→PATCH remains TOCTOU against independent Panel operators/clients. The SDK contract currently has no verified ETag, revision predicate, conditional PATCH or server lock. F-05 remains OPEN. Closure requires a documented Panel-side revision/ETag conditional update or a provider-enforced exclusive mutation lock, validated against the deployed Panel build. A local lock alone is insufficient.

## Recovery operation

A separate `recover` entrypoint is serialized by the same lifecycle lock. Default mode is read-only inspection. Mutating reconciliation requires explicit confirmation bound to operation UUID, chosen direction and current evidence digest. It does not silently select rollback/roll-forward. Repeated recovery must be idempotent and preserve the journal/evidence.

## Consequences

- Legacy interrupted transactions without journal cannot be safely auto-repaired.
- Panel + filesystem are not a distributed atomic transaction.
- No claim of global atomicity or elimination of external operator races.
- VM/live Panel acceptance is still required after fixture fault injection.


> Superseded for current implementation by [ADR_CLIENT_WHITELIST_CRASH_RECOVERY.md](../02_architecture/ADR_CLIENT_WHITELIST_CRASH_RECOVERY.md).