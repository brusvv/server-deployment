# ADR-CLW-002 — Client Whitelist Sidecar Terminal-State Concurrency

- Status: Agent 11 remediation implemented; exact source/test CI passed at 197427741621008d0458e21a98da153989c51dc2 (Run #9066); independent Agent 12 re-audit pending; disposable VM Runtime Acceptance NOT_RUN
- Date: 2026-12-26
- Scope: the lifecycle-owned Sing-box Sidecar at `DEFAULT_SIDECAR_FILE`, Client Whitelist APPLY/UPDATE/DISABLE/RECOVER/RECONCILE
- Implementation branch: `work/f02-state-identity-fork-safe-remediation`
- Starting point: Agent 9 implementation HEAD `2f9486ae57bd919b7af9be4b04500896d7de1d4d`

## 1. Problem statement

The previous implementation performed a fresh descriptor-backed Sidecar snapshot and full Panel inventory in COMMIT_INTENT recovery, then wrote the terminal journal archive and `ACTIVE`/`OFF` lifecycle checkpoint. The final Sidecar snapshot and terminal state write were not one exclusion interval. A writer that ignored the lifecycle's replaceable lock file could replace the Sidecar after the final snapshot and before the terminal state publication.

The resulting state could report APPLY recovery as `ACTIVE` or DISABLE recovery as `OFF` while the Sidecar pathname already named third-party bytes. The external bytes were preserved, but the terminal receipt was no longer a valid statement about the Sidecar at commit time.

Repeated `stat()`, `fstat()`, SHA-256 or GET checks cannot close that interval. A check is an observation, not an exclusion primitive.

## 2. Previous and new operation sequence

### Previous sequence

1. Read lifecycle journal and validate backup.
2. Inventory all Panel participants and classify Sidecar.
3. For COMMIT_INTENT, repeat Panel inventory and take a fresh Sidecar snapshot.
4. Archive the transaction journal.
5. Write the terminal lifecycle state.
6. Release the lifecycle lock-file flock.

The previous flock was attached to `.client-whitelist-lifecycle.lock`. Another process could replace that lock pathname and acquire a lock on a different inode while the original process continued holding the old inode.

### Implemented sequence

1. Bind the actual Python call signature (positional and keyword arguments) and normalize the canonical lifecycle `state_file` and Sidecar path.
2. Derive a stable per-Sidecar resource key as SHA-256 of the normalized absolute Sidecar pathname. This identity does not depend on whether the Sidecar parent exists.
3. Resolve the nearest existing Sidecar ancestor, reject symlink components, open it with `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`, and verify owner/mode and pathname identity.
4. Prepare the persistent private resource-lock root and per-resource directory (service-owned, exact mode `0700`); the directory is independent of the Sidecar parent.
5. Open all participating directories: lifecycle state parent, per-Sidecar resource-lock directory, nearest existing Sidecar ancestor, and the actual Sidecar parent when present.
6. Validate directory type, owner, mode and pathname identity; pin the directory inodes and deduplicate inode aliases.
7. Acquire exclusive directory `flock` in deterministic `(st_dev, st_ino)` order.
8. Revalidate all pathnames after acquisition, then read/create the private resource registry through a no-follow descriptor. The registry durably binds exactly one canonical Sidecar path to exactly one canonical lifecycle state path.
9. Reject a different `state_file` for the same Sidecar resource before the wrapped function can issue any Panel mutation.
10. Execute the complete lifecycle operation while retaining all directory descriptors and locks.
11. For COMMIT_INTENT recovery, inventory all Panel resources again and take the final descriptor-backed Sidecar snapshot.
12. Archive the terminal journal and durably publish `ACTIVE`/`OFF` while the resource and directory leases are still held.

The same outer wrapper protects the public lifecycle mutation/recovery entrypoints:
- `enable_or_update` (therefore UPDATE and install-time `enable_all_formats`);
- `disable`;
- `recover_interrupted_lifecycle`;
- `reconcile_managed_state`.

`preview_recovery` also uses the lease so its displayed state is observed within the same writer exclusion protocol. Read-only status/preview methods do not publish Sidecar or lifecycle state.

## 3. Writer inventory

The lifecycle ownership Sidecar and generated-artifact provenance sidecar are different resources. The generated pair `generated/client-whitelist.txt` + `.manifest.json` has its own journal in `routing/whitelist/dlc.py`; it is not the Sidecar whose existence/raw-byte identity is recorded in the Client Whitelist lifecycle journal.

| Writer / operation | Code path | Atomicity / precondition | Lock protocol | Ownership | Can bypass? |
|---|---|---|---|---|---|
| APPLY / UPDATE Sidecar publish | Action Registry → `client_whitelist_lifecycle.enable_or_update` → `whitelist_api._apply_plan` → `_atomic_private_bytes` | Exact raw SHA + PRESENT/ABSENT CAS; temp inode fsync; `renameat2(RENAME_EXCHANGE / RENAME_NOREPLACE)`; directory fsync; raw read-back | New directory-inode lease on lifecycle and Sidecar parent | Service-owned file 0600, parent 0700 | Only root/same trusted UID code that deliberately skips lifecycle API |
| APPLY rollback / compensation | `enable_or_update` exception path → `_restore_sidecar_bytes` | Journaled raw bytes, expected current raw SHA, CAS publication/removal, read-back; unknown bytes are preserved | Same lease remains held for entire operation | Same as above | Same trust-boundary limitation |
| DISABLE restore | `client_whitelist_lifecycle.disable` → `_restore_sidecar_bytes` | Expected managed-sidecar existence and raw SHA; baseline raw-byte publication/removal; read-back | Same lease remains held through OFF state fsync | Same as above | Same trust-boundary limitation |
| Recovery compensation | `recover_interrupted_lifecycle` → `_restore_sidecar_bytes` | Fresh all-resource inventory; only exact transaction AFTER image may be compensated; THIRD/UNKNOWN blocks | Same lease remains held through journal archive and restored terminal state | Same as above | Same trust-boundary limitation |
| Terminal journal/state publication | `_archive_transaction_journal`, `_write_state` in lifecycle | Atomic private JSON, temp-file fsync, atomic replace, parent fsync; checksum/read-back | Same open directory inode lease, not a replaceable lock-file pathname | State and archive files private under 0700 directory | Root can rename/replace the directory infrastructure |
| Reconciliation | `client_whitelist_lifecycle.reconcile_managed_state` | Explicit digest-bound adoption of currently observed state; does not rewrite the Sidecar | Same directory-inode lease | Sidecar is read and fingerprinted | Root can mutate after observation; next operation detects drift |
| Read / inspect / preview | `load_singbox_sidecar`, `_read_sidecar_raw`, `_read_sidecar_snapshot`, preview/status functions | No mutation; recovery snapshot binds raw and parsed identity to one FD | Preview recovery takes lease; simple read-only inspections do not write | Existing owner/mode/no-symlink rules | A read can be stale immediately after it returns; it is not a commit barrier |
| Dormant legacy helper | `whitelist_api._restore_sidecar` | Legacy JSON replace/unlink helper; no active call site found in the repository call graph at this checkpoint | No independent public entrypoint; active lifecycle paths use `_restore_sidecar_bytes` | Private internal helper | Direct private-module caller could bypass; keep unused and do not use for lifecycle transactions |
| Generated artifact/provenance pair (not F-02 Sidecar) | `routing.whitelist.dlc.publish_expansion_candidate`, `_tx_restore`, `_tx_recover_locked`; called by Protection Manager | Separate schema-versioned pair journal, per-file raw digest CAS, stage/backup, atomic publication/read-back/rollback | Existing `ordered_lock_lease` on artifact resource paths | Private generated output and journal paths | Not a writer of lifecycle-owned Sing-box Sidecar |
| CLI and menus | `client_protection.main`, API CLI, management Action Registry, installer menu scripts | Delegate to Action Registry and lifecycle public methods; no direct Sidecar file writes found | Inherit lifecycle directory lease when a mutation is dispatched | Run under configured service/operator identity | Manually editing the file bypasses it |
| Scheduled/local source update | `source_auto_update.synchronize_active_client_templates` → `client_protection.sync_active_client_whitelist` → lifecycle | Uses sealed candidate and revalidated plan; Sidecar lifecycle write occurs in `enable_or_update` | Source/artifact resource locks end before the lifecycle call; lifecycle then acquires directory lease | Service process | A manually invoked old binary or direct private helper is outside protocol |
| Shell/systemd writer | Repository scan of `modules/`, `installer/management/`, `scripts/`, `checks/`, service/timer definitions found no direct writer of the lifecycle Sidecar | N/A | N/A | N/A | Out-of-repository admin scripts remain external writers |

All active in-repository lifecycle Sidecar creation, replacement, removal and restoration paths converge on the decorated lifecycle mutators. The low-level Sidecar byte helpers are private implementation primitives and are not an alternate supported writer API. No active call site was found for the older `_restore_sidecar` JSON/unlink helper.

## 4. Options considered

### A. Writer exclusion on the containing directory inode — selected

Use the actual private directory inode as the lock identity. It is not replaced when a file named `.lock` is renamed or replaced. All supported lifecycle writers take the same exclusive directory flock for the full lifecycle interval. Directory permissions exclude unrelated non-root UIDs from creating/replacing entries. Multiple participating directories are acquired in one device/inode order.

Advantages:
- minimal change to the Sidecar format and publication implementation;
- covers APPLY, UPDATE, DISABLE, rollback, recovery and terminal state with one outer boundary;
- process death releases kernel locks without a stale lock-file cleanup protocol;
- a replaced legacy lock file does not create a second lock identity;
- existing raw-byte CAS remains as a second line of defense for the actual Sidecar publication/removal.

Limitations:
- `flock` is advisory; the protocol does not constrain a process that deliberately ignores it;
- root or a same-service-UID malicious/buggy direct writer can bypass it;
- a mixed deployment where old binaries still use the old lock-file protocol is not serialized with new binaries.

### B. Immutable/versioned Sidecar publication — considered, not selected

A versioned store could write immutable Sidecar blobs named by content digest and make lifecycle state point to a specific version. This would reduce ambiguity between a pathname and a historical byte image, but an active pointer still needs atomic replacement/exclusion, garbage collection needs a separate lifetime protocol, and root could replace the pointer or version files. It would also require migration for existing raw Sidecar files, rollback rules, cleanup of orphan versions and every reader/writer to adopt the reference model. It does not improve the stated trust boundary enough to justify a second publication architecture.

### C. Explicit degraded-state contract without writer exclusion — retained as failure behavior, not primary model

A degraded state can prevent an operation from reporting success after drift has been observed. It does not close an unseen write between the final check and terminal state persistence. The implementation therefore continues to fail closed on THIRD/UNKNOWN or failed lock acquisition, but does not rely on degraded-state reporting as a substitute for writer exclusion.

## 5. Chosen model and trust boundary

The chosen model is **A: writer exclusion for all supported application writers**, with raw-byte compare/exchange still used for the file publication itself.

Trusted principals:
- the configured Server Deployment service/operator UID;
- supported lifecycle entrypoints running under that UID;
- the host administrator/root, who is the security administrator of the VM and is not treated as an adversary.

Excluded adversaries:
- unrelated non-root UIDs (blocked by service-owned 0700 state/Sidecar directories);
- accidental or concurrent supported application writers (serialized by the same directory inode flock).

Explicitly outside the guarantee:
- host root, processes with equivalent DAC-bypass privileges, or same-service-UID code deliberately writing the Sidecar without the lease;
- manual editors/scripts that change Sidecar files or parent directories during a lifecycle operation;
- old application versions still running the replaceable lock-file protocol.

**This ADR does not claim that Python, flock, mode 0700 or directory descriptors can prevent an arbitrary host-root administrator from changing files.** Root can write the file, rename the parent directory, replace the pathname, or bypass the lock protocol. If arbitrary root is part of the threat model, P1 cannot be closed with an in-process application lock; the host administrator must be moved outside the adversary model or the data must be moved to a separately administered boundary. No claim of absolute root protection is made.

A deployment must use one canonical lifecycle state path for a given lifecycle Sidecar, and this is now enforced by code. A persistent per-Sidecar resource-lock directory is derived from SHA-256 of the normalized absolute Sidecar pathname and exists independently of the Sidecar parent. Its private registry binds that Sidecar path to one canonical lifecycle state path. A second state path for the same Sidecar is rejected under the resource lease before entering the wrapped lifecycle function or making Panel mutations. The lock-directory identity remains the same before and after the Sidecar parent is created; C-09 verifies the path, hash and directory inode across ABSENT-to-PRESENT.

## 6. Lock ownership and lifetime

- Lock owner is the service UID whose private state/Sidecar directories are opened.
- Lock objects are the lifecycle state parent, persistent per-Sidecar resource-lock directory, nearest existing Sidecar ancestor, and existing Sidecar parent, each opened read-only with `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`.
- Opened directory descriptors remain live until the decorated lifecycle operation returns.
- The state parent, resource-lock root/directory and nearest existing Sidecar ancestor are checked as service-owned exact-mode 0700 directories. Existing Sidecar parents not meeting the rule fail closed; the code does not silently chmod a separate Sidecar directory. The private resource registry is a no-follow, single-link regular file owned by the service UID and mode 0600.
- Directory path components are checked for symlinks before open; `fstat()` validates the opened inode; pathname device/inode is checked immediately after opening and again after all locks have been acquired.
- Multi-directory locks are acquired in ascending `(st_dev, st_ino)` order after all descriptors are opened; duplicate inode aliases are acquired once.
- No second Sidecar lock was added. The previous `.client-whitelist-lifecycle.lock` pathname is no longer used for lifecycle serialization and is left untouched; any stale file is inert.
- No cleanup path calls `LOCK_UN`; lease cleanup closes only the lease-owned descriptors. This avoids an explicit unlock of the shared open-file-description lock through a duplicated/inherited reference. `O_CLOEXEC` prevents lease descriptors from surviving exec. A Python fork during lease acquisition or ownership is explicitly prohibited by an `os.register_at_fork` child hook that exits with code 125 before child user code can continue. Do not use `multiprocessing` with the fork start method, `preexec_fn`, or native fork APIs that bypass Python at-fork hooks while a lease is active. Exec-only subprocess launches without a Python pre-exec callback are safe because the child immediately execs and close-on-exec releases inherited descriptors.

## 7. Deadlock and lock-order analysis

Directory descriptors are opened first, then sorted by stable device/inode identity. All supported lifecycle operations use this helper with the same ordering. The candidate artifact/provenance publisher uses its separate existing ordered resource lock; the audited call graph releases those resource locks before it dispatches the active Panel lifecycle synchronization. No lifecycle path acquires the candidate resource locks after taking the directory lease, so there is no reverse lock-order edge in the supported flows reviewed here.

The directory lease is blocking by design. A queued process proceeds only after the current lifecycle operation exits or its descriptors are closed. If directory ownership, mode, type, symlink checks, inode checks, open or flock fail, the operation aborts before lifecycle mutation. No unsafe non-locking fallback exists.

## 8. Crash and recovery semantics

- Crash before the lease is acquired: no protected lifecycle work has started.
- Crash after lease acquisition but before journal mutation: the existing lifecycle state remains authoritative; kernel releases the lock on process exit.
- Crash after durable APPLYING/DISABLING or during Sidecar preparation/publication: journal and raw-byte CAS evidence remain; a new process acquires the same directory inode lease and reclassifies Panel and Sidecar before any compensation.
- Crash after COMMIT_INTENT but before journal archive: a fresh recovery process takes the lease, re-inventories every Panel resource and Sidecar, then may finalize only while all participants still prove the exact AFTER/BOTH image.
- Crash after journal archive but before ACTIVE/OFF persistence: journal archive and transitional lifecycle state remain; a fresh recovery takes the same lease and revalidates before terminalization.
- Crash after terminal state persistence but before function cleanup: terminal state and archive are durable; process exit releases the lease. Backups and archives are retained.
- SIGKILL does not execute Python `finally`, but kernel descriptor teardown releases the flock; no stale lock file must be deleted.

## 9. External Sidecar change and degraded behavior

- A Sidecar changed before lifecycle entry or before the transaction's exact precondition is checked is classified as drift/conflict; no overwrite is attempted.
- During recovery, a Sidecar snapshot that is missing when PRESENT is expected, corrupt, unreadable, symlinked, hard-linked, owned/mode-invalid, non-regular or not exactly BEFORE/AFTER becomes THIRD/UNKNOWN; automatic compensation and terminalization are blocked, and recovery evidence/journal are retained.
- A cooperating internal writer cannot publish/remove Sidecar after the final revalidation until the terminal journal and state writes are complete, because it must obtain the same directory-inode lease.
- If the lease cannot be acquired or its path identity changes before the operation starts, the lifecycle call fails without entering the mutating function.
- A host-root or same-service-UID writer that ignores the lease can still change Sidecar inside the interval. That is explicitly outside the trust boundary; do not describe the implementation as preventing that action. Root changes made after a completed operation are subsequent administrative changes, and later ACTIVE preflight/disable/reconcile checks must detect drift before a new lifecycle mutation.

## 10. Filesystem assumptions

- Linux with directory descriptors, `O_DIRECTORY`, `O_NOFOLLOW`, `O_CLOEXEC`, `flock()`, `renameat2()`, atomic same-filesystem rename and working file/directory `fsync()`.
- Local Linux filesystem semantics are assumed (the deployment target is Ubuntu Server 24.04 on a local filesystem). NFS/distributed filesystems, overlay behavior on a production host and power-loss durability require separate runtime acceptance.
- Sidecar files remain regular single-link files owned by the service UID with mode 0600; parent directories are service-owned mode 0700.
- The existing Agent 8 single-descriptor snapshot protections (`O_NONBLOCK`, `O_NOFOLLOW`, pre/post `fstat`, same-inode pathname validation, exact raw/semantic hash from one buffer, JSON duplicate-key checks and FIFO/hardlink/symlink rejection) are retained unchanged.

## 11. Compatibility and migration

- No Sidecar content schema or raw-byte format change is introduced. New lifecycle journals use schema v3 with a canonical sidecar_path; schema-v2 journals remain readable only where an existing one-way Sidecar registry proves the exact historical binding, otherwise ambiguous legacy recovery fails closed.
- Existing APPLY/DISABLE backups, lifecycle journals and sidecar bytes remain readable.
- The old lock-file path is left in place but is no longer the authoritative lifecycle lock. It must not be deleted as a migration step; stale contents are harmless.
- A safe rollout must drain/stop old Server Deployment lifecycle invocations before starting the new code. Old and new processes do not coordinate because the old version locks the lock-file inode while the new version locks the directory inode. Do not mix versions concurrently.
- All new CLI/Action Registry calls continue to use existing APIs and ActionPlan confirmation. No production config, Sidecar or service was changed by this branch.

## 12. Regression impact

F-01 rollback protection and F-03 DISABLE operator-drift protection remain on the existing exact raw-byte CAS/read-back path. F-04 Sidecar drift remains fail-closed: a third raw-byte fingerprint is not overwritten. The new lease surrounds these existing protections and does not relax any assertions. Remnawave Panel GET/PATCH remains a separate distributed-concurrency boundary (F-05): the Panel API has no verified server-side conditional PATCH/ETag in the reviewed contract, and this ADR does not claim to solve it.

## 13. Evidence and acceptance criteria

The new deterministic tests must prove:
- two processes opening the same directory inode contend even if the historical lock-file pathname is replaced;
- directory symlink and pathname/inode replacement are rejected before the lease body;
- multi-directory callers passed in reverse path order use one stable device/inode lock order;
- SIGKILL of the lock holder releases the directory flock;
- an APPLY recovery and a DISABLE recovery retain the directory lease after final Sidecar classification until ACTIVE/OFF is durably published; a second cooperating process remains blocked and can publish only after terminalization;
- the existing Agent 8 root-bypass test continues to demonstrate the stated excluded adversary, rather than being misreported as a supported-writer pass;
- all existing F-01/F-03/F-04, raw-byte schema-v2, backup, APPLY/UPDATE/DISABLE and crash-recovery tests remain enabled.

Exact-head Fast/static and Integration/filesystem CI are required on one SHA. Runtime Acceptance is separate and must use a disposable Ubuntu Server 24.04 VM with at least 2 GB RAM, isolated filesystem, mock Panel and no production credentials. If no such VM is provisioned, Runtime Acceptance is `NOT_RUN`; CI does not substitute for it.

## 14. Residual risk and decision

**Decision:** remove the terminal Sidecar race for the declared trust model of one service UID, private 0700 directories, all supported writers honoring the shared directory-inode lease, and a trusted host administrator. No absolute protection against arbitrary host root is claimed. A process with root-equivalent privilege can always bypass filesystem permissions and advisory locks.

The remaining independent Panel API GET/PATCH race is F-05. Disposable VM behavior, power-loss behavior and mixed-version rollout have not been accepted by Runtime Acceptance. The branch is not merged into Canonical and is not an accepted release until independent review and required runtime gates are completed.

## Agent 9 final exact-head evidence — 2026-12-26

This implementation and threat model were verified by Run #9013 on source/test SHA 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58:
- Fast/static job 160389601301 SUCCESS.
- Integration/filesystem job 160389601554 SUCCESS.
- Fast log markers include directory-inode concurrency, multi-directory ordering/SIGKILL release, terminal-state persistence SIGKILL, in-place/rename/unlink/symlink race matrix and same-UID lock-bypass trust-boundary demonstration.

The P1 decision is CLOSED only for supported writers using the canonical lifecycle state path, service UID, private 0700 directories and public lifecycle API. Host root and same-UID programs intentionally bypassing the protocol remain trusted principals. If host root must be defended against, this application-level guarantee does not apply and P1 stays OPEN.

Runtime Acceptance remains NOT_RUN; F-05 remains OPEN; independent review/approval remains pending.

## Agent 9 pre-publication temp-stage crash proof — 2026-12-26

Commit 466a2d4ea0a616a94bae8d500454ac5c35b5127b adds a child-process SIGKILL precisely after the Sidecar candidate temp file is written and fsynced, before renameat2 publication. The test verifies the Sidecar path remains ABSENT, the temp file equals the journaled exact raw AFTER bytes, the APPLY journal and backup remain durable, and fresh-process recovery restores all Panel before-images and reaches OFF without publishing the staged Sidecar. The orphan stage remains as operator evidence.

Run #9027 (51878923841) passed on that exact SHA: Fast/static job 160393873205 SUCCESS with marker “Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed”; Integration/filesystem job 160393872897 SUCCESS with “Integration/local regression suite passed”. This closes the previously unrun pre-publication temp-stage crash boundary for this fixture.


## 15. Agent 11 remediation — A10-01 through A10-04 (2026-12-26)

Implementation branch: `work/f02-state-identity-fork-safe-remediation`
Agent 9 base: `2f9486ae57bd919b7af9be4b04500896d7de1d4d`
Exact source/test HEAD: `197427741621008d0458e21a98da153989c51dc2`

### Stable Sidecar resource identity

The resource key is SHA-256 of the normalized absolute Sidecar pathname, not the Sidecar parent inode. A private persistent resource directory is created under `SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT` (CI) or the service state directory (runtime). The resource directory is stable when the Sidecar parent is absent and after it is created. A pair of private registries binds sidecar_path to one state_file and, in reverse, one state_file to one sidecar_path; mismatches fail closed before the wrapped lifecycle function can issue any Panel mutation. The nearest existing private Sidecar ancestor is independently pinned and included in the deterministic directory lease. Registry reads use no-follow/nonblocking descriptor semantics, bounded full reads, owner/mode/hardlink checks, duplicate-key rejection and pathname identity revalidation.

The wrapper uses `inspect.signature().bind()` before resolving resources, so positional and keyword `state_file`/`sidecar_file` arguments are subject to the same binding and cannot silently fall back to default paths.

### Fork and descriptor semantics

The directory lease does not call `LOCK_UN`. The process closes only its own lease descriptors. A child created by Python `fork()` while a lease is being acquired or held exits with status 125 from the registered child hook; it cannot continue the copied critical section. `O_CLOEXEC` protects exec-only subprocess launches. Python pre-exec callbacks, multiprocessing fork start method and native fork APIs bypassing Python's at-fork hook are unsupported while the lease is active. Root, DAC-bypass privileges and same-service-UID code deliberately bypassing the lifecycle API remain trusted principals.

### Acceptance evidence

GitHub Actions Push Run #9066 (`51899825228`) on exact source/test SHA `197427741621008d0458e21a98da153989c51dc2`:
- Fast/static job `160460540404` — SUCCESS.
- Integration/filesystem job `160460540516` — SUCCESS.

The Fast/static log confirms A10-01 and A10-02, C-01 through C-14 (C-09 is the stable identity/parent-creation regression), Agent 8 Sidecar adversarial tests, Agent 9 directory-inode/SIGKILL tests, candidate tests and the existing Client Whitelist API/transaction/protection regression coverage. C-10 kills DISABLE after staging write/fsync and before Sidecar publication, then verifies fresh-interpreter recovery and retained evidence. C-14 exercised distinct filesystem devices on the runner rather than being skipped.

F-01, F-03 and F-04 regression assertions remain in the existing API, transaction and protection suites and were not weakened. F-05 remains OPEN: the local lease does not provide Panel-side conditional GET/PATCH or revision CAS. Runtime Acceptance remains NOT_RUN; GitHub-hosted CI is not a disposable Ubuntu Server 24.04 VM. Independent Agent 12 review remains pending.

## 16. Agent 11 final Claude N-1…N-7 remediation — 2026-12-26

This is the final implementation checkpoint for the Claude F-02 reproduction archive and supersedes the earlier Agent 11 A10-only source/test evidence above.

Exact source/test SHA: 662fe050d98c3ea7c5f445baae428bf3f18e302a
Exact Actions: Push Run #9081 (51905195675)
Fast/static: 160477793002 SUCCESS
Integration/filesystem: 160477792532 SUCCESS
Run URL: https://github.com/brusvv/server-deployment/actions/runs/51905195675

### N-1 — DISABLE compensation after committed Panel/Sidecar operations

DISABLE preserves the transaction ID before removing the journal. Both last_transaction and last_recovery use that same ID as the ROLLED_BACK archive. GitHub subprocess regressions inject a lost response after each of the five file-backed Panel PATCH commits and after the actual Sidecar RENAME_EXCHANGE. Each case verifies ACTIVE terminal state, exact managed Panel/Sidecar restoration, matching transaction/archive identity and repeat Recovery = NOT_REQUIRED.

### N-2 — Terminal archive retry

_archive_transaction_journal() compares transaction ID, phase, immutable BEFORE/AFTER images, backup references and all non-evidence fields. Retry accepts only append-only recovery_evidence growth for which the existing archived list is an exact prefix of the current list. It does not rewrite the durable archive. An end-to-end R2 test crashes Recovery after durable ROLLED_BACK archive publication and before OFF state persistence, then repeats Recovery and verifies identical archive bytes and terminal OFF. Mutated immutable images are rejected.

### N-3 — RECOVERY_REQUIRED and terminal APPLY persistence

APPLY creates a terminal ACTIVE candidate from a deep copy and does not remove the durable COMMIT_INTENT journal from the retained in-memory state before terminal persistence succeeds. The exception path leaves RECOVERY_REQUIRED with the journal when terminal state persistence fails after a COMMITTED archive. Five one-shot fault points are executed: pre-write exception, JSON payload write, state-file fsync, atomic replace, and parent-directory fsync after replacement. A fresh interpreter recovers to ACTIVE and a subsequent Recovery is NOT_REQUIRED.

### N-4 — Bidirectional canonical resource identity

A persistent Sidecar resource lock is keyed by SHA-256 of the normalized absolute Sidecar path and exists independently of Sidecar parent creation. A separate state resource lock serializes the reverse state identity. The two private registries enforce both Sidecar → state_file and state_file → Sidecar. Concurrent registration of two Sidecar paths for one state path has exactly one winner. Corrupt or duplicate-key registry data fails closed. Migration from an existing Agent 11 one-way registry is permitted only when that record proves the exact path; an unbound schema-v2 interrupted journal without a prior canonical registry fails closed.

### N-5 — Recovery bound to the exact Sidecar path

New journals use schema v3 and record the normalized absolute sidecar_path. Preview and Recovery reject absent/alternate Sidecar paths before Panel GET/PATCH. The shared recovery inventory revalidates the same exact path. Schema-v2 interrupted journals require a pre-existing, unambiguous canonical registry binding.

### N-6 — Existing directory permissions are immutable

Read-only preview, generic private JSON writing and backup preparation do not chmod an existing parent directory. Existing directory owner/mode must already satisfy the private service-owned 0700 requirement; otherwise the operation fails closed without changing permissions. Only application-created missing directory components may receive the private mode. Tests cover an existing 0755 state parent, generic JSON destination parent and backup directory.

### N-7 — Path replacement and declared trust boundary

C-13 proves replacement between directory acquisition and lifecycle entry is rejected before the decorated body. Historical R8 proves that, after one supported writer enters and the original parent is renamed/recreated, a second supported writer using the same canonical resource still blocks on the stable resource lock and enters only after the first lease ends. A same-UID process that bypasses the lifecycle API and directly mutates/replaces filesystem paths after entry remains outside the advisory-lock trust model; no stronger claim is made.

### A10-02 final process model

The lease uses close-only cleanup and does not call LOCK_UN. The process module tracks _LEASE_PROCESS_PID. A supported Python fork child while acquisition/lease ownership is active exits with code 125. A fork outside an active lease resets the module owner PID in the child; the next lease validates PID ownership and rejects stale/inherited coordination state. Exec-only subprocesses without a Python pre-exec callback remain supported through O_CLOEXEC. Native fork mechanisms bypassing Python at-fork hooks, preexec_fn and multiprocessing fork while a lease is active remain unsupported.

### Acceptance boundary

A10-01, A10-02, A10-03 and metadata synchronization are evidenced on this final source/test SHA. C-01…C-14 all executed and passed. Existing F-01, F-03 and F-04 assertions remain enabled. F-05 remains OPEN. Runtime Acceptance remains NOT_RUN because no disposable Ubuntu Server 24.04 VM was used.