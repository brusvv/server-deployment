# Client Whitelist F-02 — Terminal-State Concurrency Acceptance Report

- Date: 2026-12-26
- Repository: brusvv/server-deployment
- Working branch: work/client-whitelist-terminal-state-race-20261226
- Starting base (Agent 8 remediation): 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1
- Final source/test SHA: 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58
- Exact source/test CI: Run #9013 (51877730608)

## A. Executive verdict

| Gate | Decision |
|---|---|
| Terminal-state race P1 | **CLOSED WITHIN DECLARED TRUST MODEL** |
| Arbitrary host-root protection | **NOT GUARANTEED**; if root is adversarial, P1 remains OPEN |
| F-02 | **READY FOR INDEPENDENT REVIEW**, not accepted/released |
| Runtime Acceptance | **NOT_RUN** |
| Exact source/test CI | **PASS** |
| Independent third-party sign-off | **PENDING** |
| F-05 Panel conditional update | **OPEN** |
| Canonical / main merge | **NOT_EXECUTED** |

The earlier race existed because final Sidecar revalidation and terminal journal/state persistence did not share an exclusion boundary. Agent 9 replaces the replaceable lock-file identity with a kernel flock on pinned private directory inodes. All supported lifecycle entrypoints hold that lease from before lifecycle work through the final journal archive and ACTIVE/OFF state fsync.

This closes the demonstrated race against supported in-repository writers using the canonical lifecycle state path, service UID, private 0700 directories and public lifecycle APIs. It does **not** prevent host root, DAC-bypass capabilities or same-service-UID code deliberately bypassing the protocol from changing the Sidecar. The repository test suite explicitly demonstrates this bypass and the ADR treats those principals as trusted.

## B. Root cause and corrected boundary

### Root cause

The previous implementation:
1. acquired flock on .client-whitelist-lifecycle.lock;
2. inventoried Panel and Sidecar;
3. repeated the final Sidecar snapshot for COMMIT_INTENT;
4. archived the transaction journal;
5. wrote ACTIVE or OFF;
6. released the lock-file flock.

The lock was attached to a replaceable regular-file inode. Replacing the lock pathname allowed another process to open and lock a different inode. Even when the original lock was held, the final check and terminal persistence were separate from all independent writers that ignored that lock.

### Corrected boundary

The new wrapper opens the actual lifecycle state and existing Sidecar parent directories with O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, validates each descriptor using fstat, and confirms pathname device/inode identity. It opens all participating directories before acquiring any lock, deduplicates identical inodes, acquires exclusive flock in stable (st_dev, st_ino) order, then revalidates path identities. The open FDs remain held for the complete lifecycle call, including final COMMIT_INTENT revalidation, journal archive and terminal state persistence.

Supported Sidecar writers that use the public lifecycle API therefore cannot publish, truncate, unlink or replace the Sidecar while terminal recovery is committing. Process death releases the lock when the last descriptor closes.

## C. Sidecar writer inventory

| Writer / operation | Code path | Atomicity / precondition | Lock protocol | Can bypass? |
|---|---|---|---|---|
| APPLY / UPDATE publication | Action Registry → client_whitelist_lifecycle.enable_or_update → whitelist_api._apply_plan → _atomic_private_bytes | Raw-byte PRESENT/ABSENT CAS, temp-file fsync, renameat2, directory fsync, read-back | New state/Sidecar directory-inode lease for whole lifecycle call | Root or direct same-UID private-helper caller |
| APPLY rollback | enable_or_update compensation → _restore_sidecar_bytes | Expected raw SHA; CAS publish/remove; read-back; unknown bytes preserved | Same lease | Same |
| DISABLE restore | client_whitelist_lifecycle.disable → _restore_sidecar_bytes | Exact managed raw before-image; baseline raw publication/removal; read-back | Same lease through OFF persistence | Same |
| RECOVER compensation | recover_interrupted_lifecycle → _restore_sidecar_bytes | Complete inventory; only exact AFTER is compensable; THIRD/UNKNOWN blocks | Same lease through journal archive and terminal state | Same |
| Terminal journal/state | _archive_transaction_journal, _write_state | Private atomic JSON, file and directory fsync, checksums | Same pinned directory FDs | Host root can replace directory infrastructure |
| Reconciliation | reconcile_managed_state | Reads/adopts observed Sidecar and writes lifecycle metadata; no independent Sidecar publication | Same lease | Root can mutate afterwards |
| Legacy helper | _restore_sidecar | Legacy JSON replace/unlink helper | No active call site found; not a supported writer | Direct private-module caller |
| Generated artifact/provenance pair | routing/whitelist/dlc.py transaction journal | Separate schema-versioned pair journal and per-file raw CAS | Existing candidate/resource locks | Separate resource; not the F-02 lifecycle Sidecar |
| CLI/menu/scheduled sync | client_protection, Action Registry, source_auto_update | Delegates to lifecycle API | Inherits the lifecycle directory lease; source/candidate locks are released before Panel sync | Old binaries/manual scripts can bypass |

A repository scan of lib/, modules/, installer/, scripts/, checks/ and service/menu entrypoints found no direct shell/systemd writer for the lifecycle-owned Sidecar. The generated client-whitelist.txt.manifest.json is a distinct provenance resource with its own journal; it is not the F-02 lifecycle Sidecar.

## D. Architecture decision

**Selected: writer exclusion on the containing directory inode**, supplemented by the existing raw-byte compare/exchange for the Sidecar content operation.

Rejected alternatives:
- **Immutable/versioned Sidecar publication:** would require a new version store, pointer publication, garbage collection, migration and reader compatibility. The pointer still needs a stable exclusion/ownership rule and can be altered by root. The additional mechanism is not justified for the current threat model.
- **Degraded state only:** can report drift after it is observed but cannot close an unseen write between final snapshot and terminal state persistence.
- **More stat/fstat/hash/GET checks:** observations are not exclusion and cannot provide an atomic terminal boundary.

### Trust boundary

Guaranteed:
- supported Client Whitelist lifecycle writers use the same canonical lifecycle state path and public lifecycle API;
- lifecycle state and existing Sidecar directories are service-owned and mode 0700;
- Sidecar files remain service-owned mode 0600, regular and single-link;
- lifecycle operations hold the directory-inode flock through terminal persistence;
- unrelated non-root UIDs are excluded by filesystem permissions.

Not guaranteed:
- host root, DAC-bypass capabilities or same-service-UID code deliberately bypassing the API;
- old and new binaries running concurrently (old code uses the old replaceable lock-file protocol);
- distributed/network filesystem semantics or power-loss durability not proven on the disposable target VM;
- Panel-side GET/PATCH atomicity (F-05).

Root is treated as the trusted host administrator. If arbitrary root must be defended against, this application-level design cannot close P1; the host administration/data ownership boundary must change.

## E. Implementation

| File | Change |
|---|---|
| lib/routing/client_whitelist_candidate.py | ordered_directory_lease: opens/pins all dirs, validates owner/mode/type and path identity, acquires by device/inode order, releases safely on exit/SIGKILL |
| lib/routing/client_whitelist_lifecycle.py | _serialized_lifecycle now leases state/Sidecar directory inodes through the complete public lifecycle mutation/recovery; no lifecycle lock-file use |
| tests/client-whitelist-crash-recovery.py | Multi-process lock contention, lock-file and directory replacement, symlink rejection, reverse-order multi-dir locking, lock-release SIGKILL, terminal persistence SIGKILL, Sidecar filesystem race matrix and explicit non-cooperating writer demonstration |
| docs/02_architecture/ADR_CLIENT_WHITELIST_TERMINAL_STATE_CONCURRENCY.md | Implemented concurrency contract, writer inventory, options, threat model, migration and residuals |
| docs/05_quality/CLIENT_WHITELIST_CRASH_RECOVERY_RUNBOOK.md | Operational lock and upgrade guidance |
| docs/05_quality/DEFECT_BACKLOG.md | P1 disposition and residual model |
| docs/07_repository_audit/CLIENT_WHITELIST_WRITER_PATH_AUDIT.md | Writer call graph and lock semantics |
| docs/07_repository_audit/DELIVERY_CONTROL.md | CI and delivery checkpoint |
| tests/test-manifest.json | Agent 9 source/test evidence and explicit trust boundary |
| docs/05_quality/CLIENT_WHITELIST_TERMINAL_CONCURRENCY_ACCEPTANCE.md | This acceptance report |

No Sidecar schema change was introduced. Existing schema-v2 raw-byte backups and lifecycle journals remain compatible. The old .client-whitelist-lifecycle.lock path is left untouched but is inert. Deployment must drain old lifecycle invocations before rollout.

## F. Adversarial tests

### Group A — terminal and filesystem writers

| Scenario | Evidence | Result |
|---|---|---|
| Cooperating writer after final snapshot before ACTIVE | Second process attempts directory flock at final classifier barrier; it blocks until ACTIVE is durable | PASS |
| Cooperating writer after final snapshot before OFF | Same barrier for DISABLE/COMMIT_INTENT | PASS |
| In-place truncate/write while lease held | Second process blocks; original bytes and inode remain until lease release | PASS |
| Atomic rename while lease held | Second process blocks; Sidecar inode/bytes unchanged until release | PASS |
| Unlink/recreate while lease held | Second process blocks; Sidecar remains unchanged until release | PASS |
| Symlink substitution while lease held | Cooperating writer blocks; post-release symlink is rejected by snapshot reader; symlink directory path is rejected by lease helper | PASS |
| Same-UID direct write that ignores flock | Separate child writes while parent holds lease; terminal recovery may still publish against changed bytes | PASS AS TRUST-BOUNDARY DEMONSTRATION; NOT a protection guarantee |
| Agent 8 same-semantic/different-raw bytes, path replacement, in-place mutation, missing/corrupt, FIFO, symlink/hardlink, wrong owner/mode and duplicate-key tests | Agent 8 crash-recovery adversarial block in Fast/static log | PASS |

### Group B — concurrent writers

| Scenario | Evidence | Result |
|---|---|---|
| Two cooperating processes on same directory inode | Nonblocking flock reports held; second waits, then proceeds | PASS |
| Reverse-order requests for multiple directories | Both callers open first and sort locks by (st_dev, st_ino) | PASS |
| Competing publication/file-operation processes | Directory lease contention plus four-operation race matrix | PASS |
| Recovery concurrently with full APPLY / DISABLE / rollback lifecycle calls | Shared decorator and common lock are verified; separate end-to-end race tests for each lifecycle pair were not added | PARTIAL |
| Recovery concurrently with non-cooperating same-UID writer | Child bypass test proves bypass remains possible | PASS AS TRUST-BOUNDARY DEMONSTRATION; excluded principal |
| Concurrent direct root writer | Not executed as root; same-UID bypass demonstrates advisory-lock limitation | NOT_RUN as root |

### Group C — crash boundaries

| Boundary | Test evidence | Result |
|---|---|---|
| Crash after acquiring directory lock | Child process takes lock then SIGKILL; next process acquires same directory inode | PASS |
| Crash after preparing Sidecar temp/stage but before publication | Existing raw Sidecar publication fault tests cover publication boundary; no separate SIGKILL exactly after temp preparation was added | NOT_RUN |
| Crash after Sidecar publication | APPLY rename publication and DISABLE restore exchange SIGKILL tests, fresh interpreter recovery | PASS |
| Crash before ACTIVE/OFF state write | Existing APPLY/DISABLE COMMIT_INTENT-before-terminal-state tests | PASS |
| Crash during terminal state persistence | SIGKILL after terminal JSON temp file fsync, immediately before atomic replace, for ACTIVE and OFF | PASS |
| Crash after terminal state persistence before cleanup/result | SIGKILL immediately after durable ACTIVE/OFF state and archive; terminal preview returns NOT_REQUIRED | PASS |
| Partial APPLY/UPDATE/DISABLE compensation and repeated recovery | Existing per-PATCH SIGKILL matrices and fresh-interpreter recovery | PASS |

### Group D — lock and filesystem integrity

| Scenario | Evidence | Result |
|---|---|---|
| Replace historical .client-whitelist-lifecycle.lock path | Directory inode lock remains held despite lock-file replacement | PASS |
| Replace directory pathname during acquisition | Deterministic hook swaps directory after flock; post-lock identity check refuses lease body | PASS |
| Symlink lock-directory path | O_NOFOLLOW and symlink component validation reject | PASS |
| FIFO Sidecar | Agent 8 O_NONBLOCK + regular-file invariant regression | PASS |
| Unsafe Sidecar parent | Agent 8 ABSENT/PRESENT parent privacy regression | PASS |
| Path/inode replacement | Path identity rechecks for directory lease and descriptor snapshot | PASS |
| In-place file modification | Pre/post fstat snapshot regression and Agent 9 process-level writer matrix | PASS |
| SIGKILL lock-holder process | Kernel closes descriptor and releases flock | PASS |

The scenario rows marked PARTIAL/NOT_RUN are not presented as completed end-to-end evidence. The common-lock design and targeted process tests prove the exclusion primitive; they do not replace every pairwise lifecycle orchestration test or VM acceptance.

## G. Crash-recovery evidence

Run #9011 on 482723f17425e592e2c10aa3ff995ab80ac62522 passed both CI jobs and explicitly logged:
- Client Whitelist crash-recovery contract tests passed;
- Agent 8 deterministic Sidecar adversarial additions passed;
- Agent 9 directory-inode concurrency tests passed;
- Agent 9 multi-directory ordering and SIGKILL lock-release tests passed;
- Agent 9 terminal-state persistence SIGKILL tests passed.

Run #9012 on 2571ca29bdc0fa23acdf25d72d7d058c60a8a8c8 passed both jobs and added the Sidecar in-place/rename/unlink/symlink race matrix.

Run #9013 on 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 passed both jobs and added the same-UID bypass trust-boundary subprocess. Recovery test fixtures use file-backed Panel state, durable journal/state/backup files and fresh interpreter processes for SIGKILL recovery cases.

## H. F-01 / F-03 / F-04 regression protection

| Requirement | Existing protection retained | Result in exact Fast/static CI |
|---|---|---|
| F-01 rollback protection | Panel GET/read-back, exact before/after fingerprints, Sidecar raw-byte CAS, compensation preconditions and backup verification | PASS |
| F-03 DISABLE operator drift | Full resource inventory, exact managed image before restore, late operator edit detection and rollback evidence preservation | PASS |
| F-04 Sidecar drift | PRESENT/ABSENT and raw-byte identity, THIRD/UNKNOWN fail-closed classification, no overwrite of foreign bytes | PASS |

No existing assertion was relaxed or removed as part of Agent 9.

## I. Exact-head CI evidence

| SHA | Run | Fast/static | Integration/filesystem | Relevant markers |
|---|---:|---|---|---|
| 88c13a6165a36eb19ffbbd3010416ff88ffa77d4 | #9004 / 51876618467 | SUCCESS 160386317917 | SUCCESS 160386317643 | API/lifecycle, Agent 8, Agent 9 directory lease, multi-directory and SIGKILL lock release |
| 482723f17425e592e2c10aa3ff995ab80ac62522 | #9011 / 51877202255 | SUCCESS 160388224128 | SUCCESS 160388224602 | Adds terminal state persistence SIGKILL matrix |
| 2571ca29bdc0fa23acdf25d72d7d058c60a8a8c8 | #9012 / 51877323839 | SUCCESS 160388831326 | SUCCESS 160388831596 | Adds in-place/atomic rename/unlink-recreate/symlink race matrix |
| 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 | #9013 / 51877730608 | SUCCESS 160389601301 | SUCCESS 160389601554 | Adds same-UID non-cooperating writer trust-boundary marker |

The #9013 Fast/static log explicitly contains:
- Client Whitelist API discovery, preview, apply, rollback and lifecycle tests passed.
- Client Whitelist crash-recovery contract tests passed.
- Agent 8 deterministic Sidecar adversarial additions passed.
- Agent 9 directory-inode concurrency tests passed.
- Agent 9 multi-directory ordering and SIGKILL lock-release tests passed.
- Agent 9 terminal-state persistence SIGKILL tests passed.
- Agent 9 Sidecar in-place/rename/unlink/symlink race matrix passed.
- Agent 9 same-UID lock-bypass trust-boundary demonstration passed.
- Client Whitelist immutable candidate regression tests passed.
- Fast/static suite passed.

The #9013 Integration/filesystem log includes Integration/local regression suite passed.

## J. Residual risks

1. **Host root:** can bypass advisory flock, write the Sidecar, or replace its directory. Root is a trusted host administrator here. If root is hostile, P1 remains OPEN and this design is not sufficient.
2. **Same-UID bypass:** a program running as the service UID that intentionally writes the path without calling the lifecycle API can bypass flock. The new subprocess test demonstrates this.
3. **Mixed versions:** old binaries use a different lock identity; drain old invocations before deploying the new code.
4. **Canonical path:** one canonical lifecycle state path per Sidecar is required. Multiple independent lifecycle state paths pointing at the same Sidecar are not a supported topology.
5. **Filesystem:** CI exercises Linux filesystem behavior, but durable/power-loss semantics on Ubuntu Server 24.04 with the target production filesystem remain unverified.
6. **F-05:** Remnawave Panel GET/PATCH lacks a verified server-side conditional update/ETag. This is separate from local Sidecar terminal concurrency.
7. **Runtime acceptance:** no disposable Ubuntu Server 24.04 VM with isolated filesystem and mock Panel was provisioned for this task.

## K. Git status

- Branch: work/client-whitelist-terminal-state-race-20261226
- Starting base: 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1
- Source/test SHA: 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58
- Canonical: d87d0604994d71f1f21bcc5ab03ce5015a40a248
- Authoritative Working: 06c1097234f1bf99844ca49312d8eaadc5b4d687
- Compare at source/test SHA: 191 commits ahead / 0 behind Canonical; 47 ahead / 0 behind Working; 21 ahead / 0 behind Agent 8 remediation.
- The branch inherits unrelated historical ancestry. Do not merge it wholesale. Prepare a clean F-02 dependency slice from Canonical only after independent dependency/path review.
- No changes were made to Canonical or main; no merge, force push, reset, rebase or branch deletion was performed.
- No change was made to config/domains.env.
- No PR was created. PR #70 and #83 remain Open/Draft and untouched.

## L. Branch disposition

All 15 current branches are retained. The two older recovery branches remain because they contain unique commits/ADR provenance; neither is safe to remove on the evidence available. The Agent 8 remediation branch and Authoritative Working remain intact. The Agent 9 branch is the current acceptance candidate. No branch was deleted or archived.

## Final acceptance matrix

| Definition of Done | Status | Notes |
|---|---|---|
| Sidecar lifecycle writer inventory | PASS within repository call graph | External/manual scripts outside the repository remain external |
| Concurrency model documented in ADR | PASS | ADR-CLW-002 |
| Implementation matches ADR | PASS | Directory-inode lease integrated into lifecycle mutators |
| ACTIVE terminal transition protected from supported writers | PASS | Shared lease spans final revalidation, archive and state fsync |
| OFF terminal transition protected from supported writers | PASS | Same lease spans final revalidation, archive and state fsync |
| Protection against arbitrary root/same-UID bypass | BLOCKED / OUTSIDE TRUST MODEL | Demonstrated bypass; no absolute claim |
| All adversarial scenarios requested | PARTIAL | Some pairwise lifecycle orchestration and temp-stage crash permutations were not individually executed |
| Crash recovery and terminal persistence SIGKILL | PASS for tested boundaries | Fresh-process file-backed fixtures and retained backup/journal |
| F-01 / F-03 / F-04 regressions | PASS | Existing assertions retained and Fast/static passed |
| Fast/static exact-head CI | PASS | Run #9013, exact source/test SHA |
| Integration/filesystem exact-head CI | PASS | Run #9013, same SHA |
| Exact SHA/job/log evidence | PASS | See Section I |
| Documentation and test manifest | PASS on this report commit | Must be covered by the final documentation-head CI |
| Disposable Ubuntu Server 24.04 Runtime Acceptance | NOT_RUN | No disposable VM used |
| Independent third-party acceptance | PENDING | Report is ready for independent review, not approval |
| F-05 Panel conditional PATCH | OPEN | Separate provider-side CAS gap |
| Canonical/main integration | NOT_EXECUTED | Deliberately not merged |

**Final recommendation:** accept the terminal-state race fix for independent review under the explicit trusted-host-administrator model. Do not advertise protection against a hostile root/same-UID bypass. Do not merge to Canonical until independent security review and disposable Ubuntu 24.04 Runtime Acceptance are complete.

## Addendum — Sidecar pre-publication temp-stage SIGKILL (2026-12-26)

A further crash boundary was added on commit 466a2d4ea0a616a94bae8d500454ac5c35b5127b: the child process is killed after the exact Sidecar candidate temp inode has been written and fsynced, immediately before renameat2 publishes it.

The test verifies:
- lifecycle remains durably APPLYING and the APPLY transaction journal is preserved;
- the Sidecar pathname remains ABSENT because publication has not occurred;
- the staged temp file is the exact journaled AFTER raw bytes, regular/non-symlink and mode 0600;
- already-patched Panel values are restored to the original before-image by recovery in a fresh interpreter;
- terminal state becomes OFF only after full recovery;
- the backup and orphan stage file remain as evidence; no uncommitted Sidecar is published or accepted.

Exact GitHub Actions Run #9027 (51878923841) on SHA 466a2d4ea0a616a94bae8d500454ac5c35b5127b passed:
- Fast/static job 160393873205 SUCCESS; log marker: Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed.
- Integration/filesystem job 160393872897 SUCCESS; log marker: Integration/local regression suite passed.

The earlier NOT_RUN entry for the SIGKILL-after-stage/before-publication boundary in Section C is superseded by this addendum and should now be read as PASS for this exact tested scenario. Other untested lifecycle pairwise races and disposable VM acceptance remain PARTIAL / NOT_RUN as specified in the main report.
