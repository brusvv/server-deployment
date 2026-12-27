# Client Whitelist Crash Recovery Runbook

## Purpose and safety

This runbook covers recovery of an interrupted Client Whitelist APPLYING or DISABLING transaction. It is not a production Apply authorization and does not permit Restore Apply, Xray Guard, nftables, SSH, Nginx or service changes.

Recovery is serialized against cooperating Server Deployment lifecycle writers using the Client Whitelist state lock. The Action Registry exposes `routing.clientwhitelist.recover` (alias `client-recover-interrupted`) and binds confirmation to the lifecycle state SHA plus transaction ID. The alias is not yet surfaced in the interactive shell management menu. This is not a server-side Panel CAS: independent Panel administrators can still race a GET/compare/PATCH window.

## States

- APPLYING: an APPLY transaction has durable intent and may have applied zero, some or all Panel templates and sidecar.
- DISABLING: a DISABLE transaction has durable intent and may have restored zero, some or all resources.
- RECOVERY_REQUIRED: a prior recovery could not prove an unambiguous safe classification or completed compensation.

## Operator flow

1. Stop other Server Deployment Client Whitelist lifecycle commands.
2. Invoke the read-only recovery preview through the Client Whitelist Action Registry. Confirm transaction ID, operation, lifecycle state SHA, every template UUID/name/format, before/after SHA-256 classifications, sidecar PRESENT/ABSENT state and any diagnostic errors. Do not bypass the preview-bound ActionPlan.
3. If any target is THIRD or UNKNOWN, do not approve automated compensation. Preserve the journal and evidence; use a separately reviewed manual remediation plan.
4. For PREPARED/APPLYING/COMPENSATING transactions, if every target is BEFORE, AFTER, or BOTH (BOTH is permitted only when the exact recorded before/after images are identical), run the explicitly confirmed recovery operation. It compensates only exact AFTER values back to their recorded BEFORE values; BEFORE and BOTH are no-ops. Before writing DISABLE COMMIT_INTENT, the implementation performs a final complete read-back of every restored Panel template and the sidecar after sidecar restoration. For COMMIT_INTENT (APPLY or DISABLE), every Panel template and sidecar must classify as AFTER or BOTH; BOTH proves that the exact after-image is also the before-image. Recovery finalizes ACTIVE or OFF respectively without issuing PATCH. Any THIRD/UNKNOWN or drift blocks finalization.
5. Verify the terminal lifecycle status and archive receipt. A repeated read-only preview must report NOT_REQUIRED after successful terminalization; repeating recovery must not issue another Panel PATCH.
6. Retain the recovery backup, diagnostic evidence and terminal journal archive for audit. Terminal journals are stored under `<state-file>.transactions/<transaction-id>.json`; lifecycle state stores the archive path and SHA-256. Do not delete the journal archive or sidecar manually.

## Classification and transaction journal

Panel BEFORE/AFTER/BOTH require exact managed-field payload fingerprints and stable template UUID/type/name/field identity. BOTH is accepted only when the exact transaction before and after images are identical; it is a compensation no-op and a COMMIT_INTENT proof only for that exact identity. Sidecar BEFORE/AFTER/BOTH requires existence plus both canonical JSON payload SHA and exact raw-byte SHA. Whitespace, key-order, newline or UTF-8 byte changes are THIRD even when parsed JSON is equal. ABSENT is a distinct sentinel. Never reconstruct an existing sidecar before-image from parsed JSON; use only the captured raw-byte backup/journal image.

The schema-v2 journal stores `raw_sha256` and base64 `raw_bytes_b64` for each existing sidecar before/after image. APPLY and DISABLE create a private schema-v2 backup before writing transaction intent; the journal binds backup path and raw SHA. Recovery verifies the backup bytes, schema, complete template UUID set, exact template BEFORE payloads and sidecar BEFORE/AFTER raw images before Panel inventory or mutation. Missing, malformed or hash-mismatched backup is UNKNOWN: preserve it and the journal, write adjacent diagnostic evidence, and perform no Panel PATCH.

Sidecar publication/restoration uses `renameat2` compare/exchange: RENAME_EXCHANGE for an existing target, RENAME_NOREPLACE for an absent target, temp-file fsync, parent-directory fsync and exact raw-byte read-back. Existing-target exchange verifies the captured previous inode/raw SHA before discard. Sidecar removal uses an atomically captured tombstone; mismatching bytes are restored where safe or retained as evidence. If `renameat2` is unavailable, the operation fails closed; never fall back to an unconditional `os.replace`. A directory-fsync failure after exchange can leave the exact after-image visible while reporting a durability failure; recovery must classify it from journal intent and current raw SHA. Hardlinks, symlinks, wrong owner/mode and non-private parents are rejected.

Every Panel PATCH/compensation and sidecar publish/restore has a durable intent before the effect and a verified event only after exact read-back. The lifecycle state writer fsyncs the temporary file, atomically publishes state and fsyncs the containing directory. Read errors, corrupt backup/journal/sidecar, missing resources, identity mismatch and any THIRD/UNKNOWN block automatic writes.

## Expected results

- Successful APPLY compensation from OFF returns to OFF only after full read-back of all before-images.
- Successful APPLY update compensation returns to its prior ACTIVE checkpoint only after full read-back of the prior managed images.
- Successful DISABLE compensation returns to prior ACTIVE state only after full read-back of every managed image.
- Any ambiguous result remains RECOVERY_REQUIRED with durable evidence. A late Panel edit discovered during the final DISABLE inventory blocks COMMIT_INTENT; compensation preserves the third-party value rather than writing OFF.
- Repeating successful recovery is a no-op and must not issue another Panel PATCH. Terminal COMMITTED/ROLLED_BACK journal content is archived and retained.

## F-05

Do not claim atomic Panel CAS. The current official API reference lists Subscription Template GET and PATCH operations, but the reviewed public contract does not establish an If-Match/ETag/revision precondition or server-side transaction lock. Independent external writers may race between the recovery preflight GET and compensating PATCH. F-05 remains OPEN until a pinned supported Panel build and server-side behavior prove a conditional update or server-enforced lock.
## Schema-v2 raw-byte recovery checklist

Before approving recovery, verify that the transaction journal is schema version 2, the backup path is a private single-link regular file owned by the operator/service user, its raw SHA matches the journal, and its template UUID set plus template/sidecar before-images match the journal. For every existing sidecar image, verify the captured bytes and raw SHA; do not infer them from parsed JSON. If the current sidecar is THIRD/UNKNOWN, or atomic compare/exchange support is unavailable, stop and preserve all files for manual reconciliation.

The CI fixture suite now includes raw formatting/key-order/newline/UTF-8 variants, exact byte restoration, corrupt APPLY/DISABLE backup, file/directory fsync failure, renameat2 unavailable, concurrent replacement/creation, and subprocess SIGKILL after raw sidecar exchange with a fresh process resuming from persisted journal/files. These fixtures do not substitute for disposable Ubuntu 24.04 runtime acceptance or independent review.

## Sidecar snapshot and COMMIT_INTENT revalidation — 2026-12-26

The recovery classifier reads Sidecar exactly once through an opened descriptor.
Raw bytes, raw SHA-256, parsed JSON and semantic SHA-256 are derived from that
same buffer. The helper validates file type, owner, mode 0600, one hardlink,
private parent, no-follow path handling, pre/post fstat metadata and that the
path still identifies the opened device/inode. Any failure is UNKNOWN.

Before COMMIT_INTENT recovery archives the journal or writes ACTIVE/OFF, it
re-inventories every Panel participant and obtains a fresh Sidecar snapshot.
THIRD/UNKNOWN or a missing expected PRESENT Sidecar leaves the journal in
RECOVERY_REQUIRED and does not overwrite external bytes.

The local lifecycle lock only serializes cooperating Server Deployment
writers. A privileged non-cooperating process can still write after final
revalidation and before terminal publication. This remains a residual race;
do not claim a global CAS guarantee.

## Agent 8 adversarial result and operational concurrency boundary — 2026-12-26

The snapshot helper now validates the private parent for both PRESENT and ABSENT Sidecar observations and rechecks pathname device/inode after JSON parsing. Raw bytes, raw SHA-256, parsed JSON and semantic SHA-256 still come from one descriptor-backed buffer. Missing expected Sidecar, corrupt JSON, symlink, hardlink, wrong owner/mode, non-regular file, duplicate JSON keys, in-place mutation and pathname replacement are fail-closed cases.

The test-only run #8974 reproduced the ABSENT-parent defect; the fix followed in 6dd619417dd33cf5107a502da6fea693e8089081. Run #8975 passed both CI jobs and explicitly logged the Agent 8 deterministic adversarial additions. Commit 4557e78eb4c7a8c59e8691ab0dd7c4ed2cf7d63d adds a separate test for a missing file when the transaction expects PRESENT; Run #8976 verifies that test.

**Important concurrency limit:** the lifecycle flock serializes only cooperative writers using the same state file and lock path. It does not stop an independent privileged process from replacing the Sidecar. The final Sidecar revalidation occurs before terminal archive/state publication, not atomically with it. A deterministic test for both APPLY → ACTIVE and DISABLE → OFF replaces the Sidecar after the final classifier returns; current code can then finalize the lifecycle while the Sidecar contains third-party bytes. Preserve this as a residual P1. Do not manually edit the Sidecar or run independent writers during APPLY/UPDATE/DISABLE/RECOVER. If a third-party Sidecar value is observed, keep the journal/evidence and do not force a terminal state.

The limited guarantee is conditional on all supported writers honoring the same lock and service ownership boundary. Sidecar renameat2 raw-byte compare/exchange protects its own publication/removal operation; it does not make Panel state, Sidecar and lifecycle journal one atomic transaction. Disposable Ubuntu 24.04 Runtime Acceptance remains NOT_RUN; F-05 Panel-side conditional PATCH remains OPEN.

## Final Agent 8 verified source/test checkpoint — 2026-12-26

The final acquisition guard includes O_NONBLOCK and a FIFO fail-closed regression in addition to private-parent validation for PRESENT/ABSENT and post-parse pathname identity revalidation.

Exact source/test SHA 6289ce7ead0fe42a95efe4973bab751f6ba6150f passed Run #8984 (51872939164): Fast/static job 160374553305 SUCCESS and Integration/filesystem job 160374553842 SUCCESS. The Fast log includes both the Client Whitelist crash-recovery and Agent 8 deterministic adversarial pass markers.

Do not interpret CI success as proof of the terminal concurrency contract: the post-final-check root-writer race remains reproducible for ACTIVE and OFF. Keep P1 PARTIALLY MITIGATED and follow the operational no-out-of-band-writer assumption until a kernel-enforced terminal CAS/lease exists.

## Agent 9 — terminal-state directory-inode lease (2026-12-26)

**The active lifecycle serialization primitive is now the Sidecar/state parent directory inode, not .client-whitelist-lifecycle.lock.** Public enable_or_update (including UPDATE and install-time enable_all_formats), disable, recover_interrupted_lifecycle and reconcile_managed_state acquire an exclusive flock(LOCK_EX) on open directory descriptors. The lifecycle state parent and an existing distinct Sidecar parent are acquired in one device/inode order. The lease remains held until journal archive and terminal state persistence finish.

The descriptors are opened with O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC; the helper validates service ownership and exact mode 0700, checks the opened inode with fstat(), checks the pathname's device/inode before and after acquisition, deduplicates identical inode aliases and holds the FDs until function return. It does not create a second Sidecar lock. The old .client-whitelist-lifecycle.lock file is inert and deliberately left untouched.

**Concurrency guarantee:** a supported in-repository lifecycle writer using the same lifecycle state path and API cannot replace, truncate, unlink or recreate the Sidecar between final recovery revalidation and ACTIVE/OFF persistence, because it blocks on the same directory inode. This does not claim protection against host root or a same-service-UID program that deliberately bypasses the protocol. Such a process can bypass advisory flock, write the file or replace the directory. Host root is the trusted machine administrator in this model; if root is an adversary, P1 remains OPEN and this application-level change is insufficient.

The generated client-whitelist.txt.manifest.json provenance sidecar is a separate artifact-pair resource with its own journal in routing/whitelist/dlc.py; it is not the lifecycle-owned Sing-box Sidecar. The active lifecycle writers are _apply_plan → _atomic_private_bytes, APPLY compensation, DISABLE restore and recovery restore → _restore_sidecar_bytes; their public call graph enters through the decorated lifecycle methods. The legacy _restore_sidecar has no active call site and is not an allowed lifecycle writer.

### Upgrade and operator rules

- Drain old-version Server Deployment lifecycle invocations before deploying this implementation. Old binaries use the replaceable lock-file protocol and do not coordinate with new directory-inode locks; do not run old and new binaries concurrently.
- Keep one canonical lifecycle state path for a given Sidecar. This is enforced by a path-derived Sidecar resource registry and a reverse state-path registry; a different state path or alternate Sidecar is rejected before Panel mutation. New journals use schema v3 with the exact canonical Sidecar path. Schema-v2 interrupted journals require a pre-existing historical Sidecar registry binding.
- Use the Action Registry / supported lifecycle APIs for all changes. Do not edit the Sidecar or parent directory manually during APPLY/UPDATE/DISABLE/RECOVER.
- A lock/path/owner/mode failure is a hard failure before mutation; there is no non-locking fallback. A THIRD/UNKNOWN Sidecar remains RECOVERY_REQUIRED and its bytes, backup and journal are preserved.
- SIGKILL closes the lock descriptors and the kernel releases the lock when the last descriptor is gone. Journal/backup recovery is then performed by a fresh process.

### Evidence

Source/test SHA 88c13a6165a36eb19ffbbd3010416ff88ffa77d4 passed Run #9004 (51876618467): Fast/static job 160386317917 SUCCESS; Integration/filesystem job 160386317643 SUCCESS. The Fast/static log explicitly reports the Client Whitelist crash-recovery, Agent 8 Sidecar adversarial, Agent 9 directory-inode concurrency and Agent 9 multi-directory/SIGKILL lock-release markers. This is GitHub Linux CI evidence, not disposable Ubuntu Server 24.04 Runtime Acceptance.

**Runtime Acceptance = NOT_RUN. F-05 remains OPEN** for the separate Remnawave Panel GET/PATCH concurrency limitation.

## Final Agent 9 verification — 2026-12-26

Final source/test SHA 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 passed Run #9013 (51877730608):
- Fast/static 160389601301 SUCCESS.
- Integration/filesystem 160389601554 SUCCESS.

The Fast/static log explicitly reports the Agent 8 Sidecar adversarial suite and Agent 9 directory-inode lease, multi-directory/SIGKILL, terminal-state persistence SIGKILL, Sidecar in-place/rename/unlink/symlink matrix and same-UID bypass trust-boundary demonstration.

All supported Sidecar lifecycle writers acquire the same private directory-inode flock through terminal persistence. The old lock-file pathname is inert. Drain old application invocations before deploying the new version. Host root and same-service-UID code that bypasses the API are trusted principals; advisory flock does not stop them. Do not claim root protection.

Runtime Acceptance remains NOT_RUN (no disposable Ubuntu Server 24.04 VM). F-05 remains OPEN. Independent acceptance remains pending.

### Pre-publication Sidecar staging crash evidence

Run #9027 also tests SIGKILL after the exact Sidecar candidate temp inode has been written and fsynced but before renameat2 publishes it. A new interpreter reloads the durable journal and file-backed Panel, restores the exact Panel before-images, leaves the live Sidecar path ABSENT, retains the backup, and preserves the orphan staged bytes for operator-controlled cleanup. Run #9027 / SHA 466a2d4ea0a616a94bae8d500454ac5c35b5127b passed Fast/static 160393873205 and Integration/filesystem 160393872897. Marker: Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed.

Do not delete the staged orphan automatically during ambiguous recovery. Preserve it until the journal and terminal checkpoint have been independently reviewed.


## Agent 11 stable resource lease and process model — 2026-12-26

Before the mutating lifecycle function starts, the implementation now binds one canonical `state_file` to one normalized absolute Sidecar pathname. It derives a persistent per-Sidecar lock directory from SHA-256 of that pathname; this key does not change while the Sidecar parent is absent or after it is created. A private, service-owned registry file makes a conflicting state path fail closed before Panel mutation. Do not remove, rename or recreate the resource-lock root, per-resource directory or registry file during service operation.

The ordered directory lease includes the lifecycle state parent, resource-lock directory, nearest existing private Sidecar ancestor and the Sidecar parent when present. Every participating directory is pinned and revalidated; ownership/mode/symlink checks remain mandatory. If the registry is missing or malformed, the resource path cannot be proven, a state path conflicts, or a lease cannot be acquired, do not continue with Panel mutation.

The directory lease does not call `LOCK_UN`; cleanup closes lease-owned descriptors. A Python fork child during lease acquisition/ownership exits with code 125 before it can continue the copied critical section. Do not use raw native fork APIs, multiprocessing fork start method or `preexec_fn` while a lease is active. An exec-only subprocess without a Python pre-exec callback is supported because it immediately execs and lease descriptors are close-on-exec.

This remains an advisory local-filesystem protocol. Host root, DAC-bypass privileges and same-service-UID code deliberately bypassing the public lifecycle API are trusted principals. Drain old binaries using the historical lock-file protocol before rollout. Network/distributed filesystems and power-loss durability need separate runtime acceptance. F-05 Panel GET/PATCH CAS remains OPEN.

## 16. Final F-02 recovery and identity protocol — 2026-12-26

Before the mutating lifecycle function starts, the implementation binds the actual call signature (positional and keyword forms), then resolves the normalized absolute state_file and Sidecar path. It acquires a persistent per-Sidecar resource lock and a persistent per-state resource lock, plus the nearest existing private Sidecar ancestor and lifecycle state parent. The stable Sidecar lock key is SHA-256 of the normalized absolute Sidecar pathname; it does not change while the Sidecar parent is absent or after creation.

Two private registries enforce both directions:
- Sidecar registry: one canonical Sidecar path → one canonical state_file.
- State registry: one canonical state_file → one canonical Sidecar path.

Concurrent registration is serialized by the state-resource lock. Corrupt registries, duplicate keys, wrong mode/owner, noncanonical paths and identity conflicts fail closed. New transaction journals are schema v3 and contain sidecar_path. Recovery/preview reject a mismatched or absent requested Sidecar path before Panel API calls. Schema-v2 interrupted journals can be recovered only where a pre-existing one-way Sidecar registry proves the exact path; unbound historical state fails closed.

### Archive and terminal-state recovery

A terminal archive is immutable for transaction ID, phase, backup identity and BEFORE/AFTER images. Retry is idempotent only where previously archived recovery evidence is an exact prefix of the new evidence (append-only evidence growth). If archive publication succeeded but terminal ACTIVE/OFF state persistence failed, the transitional journal remains available with recovery evidence; do not remove it or manually delete the archive. Run Recovery with the exact state SHA, transaction ID and Sidecar path, then verify archive, backup, Panel and Sidecar before accepting ACTIVE/OFF.

New schema-v3 journals must be path-bound. Do not copy a journal to a different Sidecar path or edit the registry manually. For schema-v2 legacy interrupted journals, do not infer a Sidecar path if the original canonical registry is absent.

### Directory permissions

Existing state/resource/backup directories must already be service-owned exact-mode 0700. Preview, generic JSON state writes and backup preparation do not chmod existing directories. Only application-created missing path components may receive the private mode. A permission mismatch is a hard failure; correct the directory under a controlled administrative procedure, then retry after verifying no lifecycle operation is active.

### Fork and process ownership

The lease never issues LOCK_UN; it closes lease-owned descriptors. A Python fork child during lease acquisition/ownership exits with code 125. A Python fork outside an active lease resets the child module's PID owner; every subsequent lease entry checks PID ownership and fails closed if inherited coordination state is detected. Exec-only subprocesses without a Python pre-exec callback are supported by O_CLOEXEC. Native fork mechanisms that bypass Python at-fork hooks, preexec_fn, multiprocessing fork during an active lease and same-UID code that deliberately bypasses the supported API are outside the guarantee.

Exact source/test CI: Run #9081 (51905195675), SHA 662fe050d98c3ea7c5f445baae428bf3f18e302a, Fast/static 160477793002 SUCCESS, Integration/filesystem 160477792532 SUCCESS. Runtime Acceptance remains NOT_RUN; F-05 remains OPEN.