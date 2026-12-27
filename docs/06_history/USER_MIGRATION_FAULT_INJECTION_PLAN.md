> **Historical archive notice:** Imported from `feature/remnawave-user-migration` during branch consolidation on 2026-12-27. This document preserves provenance and historical evidence only. It is not a statement of current implementation, CI, review, or runtime acceptance. Verify current source and exact-head evidence before relying on any procedure.

# User Migration fault-injection plan

**Repository:** `brusvv/server-deployment`  
**Working branch:** `test/user-migration-fault-injection`  
**Created from:** `test/ci-suite-separation`  
**Base commit SHA:** `2e474a83158a6b4b3fc6f590952eb107f437374f`  
**Created:** 2026-12-04  
**Scope:** regression tests and narrowly scoped safety fixes for the separate User Migration feature. This branch is not a merge of `feature/remnawave-user-migration`.

> Provenance is intentional: this branch starts from the current installer/CI candidate, not from the older migration feature branch. Migration implementation and its existing API fixture tests must be inspected and ported selectively. Do not replace the candidate's bilingual manager or installer architecture with the legacy migration branch's `manage.sh`.

## 1. Goal

Close the fault-injection gaps identified during review of `feature/remnawave-user-migration` before considering any integration with the current installer candidate.

The work must establish that Apply remains safe under:
- two concurrent migration processes;
- successful remote user creation followed by local journal-write failure;
- server-side creation followed by a lost/ambiguous HTTP response;
- a successful HTTP response whose body is malformed or lacks a usable created-user ID.

This is a test-first branch. Do not claim production readiness or live Remnawave compatibility from mock fixtures alone.

## 2. Baseline and constraints

- Installer/CI base: `test/ci-suite-separation` at `2e474a83158a6b4b3fc6f590952eb107f437374f`.
- Existing migration source to inspect selectively: `feature/remnawave-user-migration` at `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2`.
- Existing migration fixture baseline: `tests/remnawave-user-migration-api.py` and its dedicated workflow on the migration branch.
- Preserve the current candidate's `installer/manage.sh`, language selection, profile menu and stage orchestration.
- Never run tests against a production Panel or production user database. Use fake Docker/curl and isolated API fixtures.
- Do not silently convert a partial Apply into a rollback claim. User creation is remote and may be irreversible; recovery must be reconciliation-first.
- Keep tokens and protocol credentials out of logs, fixtures, assertions and journals.

## 3. Test matrix

| ID | Failure mode | Fixture behavior | Required result |
|---|---|---|---|
| MIG-FI-01 | Concurrent Apply | Start two real migration processes against the same isolated journal/target; synchronize them immediately before Apply | At most one POST per source user. The second process must wait or fail closed with a clear lock message. No duplicate journal records or corrupted JSONL. |
| MIG-FI-02 | Journal write fails after successful POST | API fixture persists the user and returns success; inject failure on journal append/flush/fsync | Process exits non-zero, reports that remote creation may have succeeded, preserves prior journal bytes and does not claim rollback. A subsequent run reconciles the exact existing target user without a second POST. |
| MIG-FI-03 | POST response lost after server-side creation | Fixture stores the new user, then closes/resets the connection before returning a response | Client treats result as ambiguous; next run lists target users, exact-reconciles the created user and does not issue a duplicate POST. |
| MIG-FI-04 | HTTP 2xx with malformed body / missing ID | Return 2xx with invalid JSON, empty body, or JSON without the expected ID | Stop safely and record/report an unmapped creation state. Do not mark the source user as fully migrated; retry must reconcile by exact fields before any new POST. |
| MIG-FI-05 | Reconciliation mismatch after ambiguous result | Target username exists but one or more CreateUser fields or squad membership differ | Stop with conflict; do not POST a replacement and do not silently adopt the target record. |
| MIG-FI-06 | Lock lifecycle | Kill a process while it owns the lock; start a second process | Lock cleanup/recovery is deterministic. Never break a lock solely because its PID is absent without validating ownership and host/process identity. Document any manual stale-lock recovery. |
| MIG-FI-07 | Journal integrity | Inject short write, append failure and malformed trailing JSONL record | Existing valid entries remain readable; incomplete tail is detected and handled explicitly. Never truncate or rewrite a valid journal silently. |

## 4. Implementation sequence

### Phase A — inspect and characterize
1. Re-read the migration function, module, API fixture tests and workflow from the migration branch at the exact SHA above.
2. Identify the Apply critical section, POST response parsing, reconciliation path and journal append/flush behavior.
3. Add failing fixture tests for MIG-FI-01 through MIG-FI-05 before changing runtime code.
4. Record current behavior and exact reproduction output in the test report.

### Phase B — concurrency protection
1. Choose a lock scope that prevents two processes from applying the same migration to the same target/journal.
2. Prefer an OS-managed advisory lock (for example `flock`) over PID-file-only locking where supported.
3. Keep lock files and journal directory private; do not put credentials in lock metadata.
4. Define behavior for unsupported `flock`, lock contention, interrupted processes and stale lock artifacts.
5. Verify Dry-run remains read-only and does not hold an Apply lock longer than necessary.

### Phase C — ambiguous remote outcome and journal recovery
1. Model the POST as a distributed operation: a client-side timeout does not prove the server did not create the user.
2. After an ambiguous outcome, query target state and reconcile exact user fields plus Internal Squad membership before retrying POST.
3. Make journal states explicit enough to distinguish pending, confirmed, ambiguous/unmapped and reconciled records.
4. Ensure a journal append failure after remote success produces a clear non-zero result and a safe next-run reconciliation path.
5. Do not claim atomicity or automatic rollback unless an actual compensating API operation is implemented and tested.

### Phase D — verification
1. Run the dedicated migration fixture tests repeatedly to detect timing/race flakiness.
2. Run the full candidate fast/static and integration/filesystem CI suites on the new branch.
3. Run ShellCheck and Bash syntax checks on every changed shell file.
4. Inspect generated journals and captured logs for secrets and malformed records.
5. Review the diff against the base branch and confirm no unrelated installer, WARP, Backup/Restore or manager changes.

## 5. Acceptance criteria

The branch is ready for a code-review decision only when:
- MIG-FI-01 through MIG-FI-07 have deterministic automated tests;
- concurrency tests prove no duplicate POST for the same source user;
- ambiguous POST recovery reconciles exact remote state before retry;
- journal failure does not produce a false success or false rollback claim;
- malformed 2xx responses remain visibly unresolved until reconciliation;
- tests assert restrictive journal/lock/temp-file permissions and secret absence;
- candidate CI is green on the exact final branch HEAD;
- provenance remains documented and no migration feature is silently merged.

Even after these criteria pass, the following remain separate acceptance work:
- versioned Remnawave API/schema fixtures for a specific supported Panel release;
- disposable Panel end-to-end migration and post-migration user validation;
- explicit review of API uniqueness constraints for username, short UUID, VLESS UUID, Trojan and Shadowsocks credentials;
- manager integration into the current bilingual UI;
- any related-data ID remapping or migration (traffic, HWID, node usage, subscription history), which is outside this branch unless separately designed.

## 6. Out of scope

- Merging `feature/remnawave-user-migration` wholesale.
- Replacing the current `manage.sh` or installer menu.
- Live or production Panel access.
- Automatic rollback of already-created remote users.
- Migration of related tables or historical traffic.
- Branch cleanup, PR closure, merge to `main`, or deletion of source branches.

## 7. Work log

| Date | Change | Evidence |
|---|---|---|
| 2026-12-04 | Created `test/user-migration-fault-injection` from `test/ci-suite-separation` at `2e474a83158a6b4b3fc6f590952eb107f437374f`. | Branch creation confirmed by GitHub. |

## 8. Integration status — 2026-12-08

The integration candidate was merged into `feature/remnawave-user-migration` while retaining both Git histories. The current bilingual installer manager and menu remain authoritative; the legacy standalone `manage.sh` from the feature branch was not restored.

The migration implementation and baseline API fixture test already had identical Git blob contents on both branches. The integration keeps the candidate's newer migration module and operator guide, and updates the dedicated workflow to run on `feature/remnawave-user-migration`.

**Integration note:** merging the branch did not implement the fault-injection matrix. The subsequent work in sections 9–18 adds deterministic mock-fixture coverage for MIG-FI-01 through MIG-FI-07. All seven fault-injection scenarios now have automated fixture coverage, and the dedicated migration workflow plus fast/static and integration/filesystem CI passed on code commit `92c8209e3ba63a0d40e5c61bcb044a9f2ca30300`, including the stale-preflight race regression. These results establish the scripted acceptance cases only; they do not establish live Remnawave compatibility or production readiness.

| Date | Change | Evidence |
|---|---|---|
| 2026-12-08 | Integrated `test/user-migration-fault-injection` into `feature/remnawave-user-migration`; retained both parent histories and current installer architecture. | Merge candidate and CI are recorded in the branch integration PR/commit. |


## 9. Fault-injection implementation progress — 2026-12-08

### MIG-FI-06 — initial lock guard

- Added a per-target lock file beside the migration journal: `<journal>.lock`.
- Apply acquires a non-blocking advisory lock with `flock` after explicit operator confirmation and before opening the journal for writes.
- Lock file permissions are restricted to `0600`; the journal directory remains `0700`.
- Lock contention fails closed with a clear operator message and no user-creation POST.
- The kernel releases the advisory lock when the process exits, including abnormal termination; the lock file itself is intentionally persistent and is not treated as a PID/stale-lock marker.
- Dry-run and cancellation do not acquire or create the Apply lock.

**Coverage added:** the API fixture holds the lock from a separate process, invokes Apply, and asserts non-zero exit, the contention message, and an unchanged POST count.

**Status:** the two-process race and kill/restart lifecycle tests are documented in sections 15 and 16; journal failure, lost response, malformed 2xx and JSONL integrity coverage are documented in sections 10–14 and 17.


## 10. MIG-FI-03 — lost POST response

- The API fixture now persists the created user, records the POST, and then exits with a simulated transport failure before returning an HTTP response.
- The migration records the result as `AMBIGUOUS`, reports that remote creation may have succeeded, and stops issuing further POST requests in that run.
- A subsequent Apply performs the existing full preflight reconciliation. It verifies all CreateUser fields and Internal Squad membership before treating the remote user as migrated.
- The fixture asserts that the retry does not POST the ambiguous user again, while a different not-yet-created user can proceed after reconciliation.

**Coverage:** deterministic fixture test passed in GitHub Actions on commit `475423329a831ce85019caaf21a92dd3d9ea4141`.

**Limitations:** this covers a lost response after fixture-side persistence. It does not simulate all real network failure modes, API version differences, or concurrent requests against a live Panel.


## 11. MIG-FI-04 — malformed successful responses

- Added fixture modes for a 2xx response with invalid JSON, an empty body, and valid JSON without `response.id`.
- The fixture persists the target user before returning the malformed 2xx response, so the test exercises the dangerous case where creation may already have happened.
- The runtime records `CREATED_UNMAPPED`, emits a warning, and stops the current batch rather than treating the response as confirmed or continuing with more POSTs.
- On the next run, the existing preflight checks the target user by username, compares all fields sent to CreateUser and Internal Squad membership, and records `RECONCILED` without issuing a duplicate POST.

**Coverage added:** all three malformed-response modes are asserted independently, including no duplicate POST and successful continuation for the next source user after reconciliation. The dedicated fixture workflow passed on commit `7073c7949c7a22b58c3aae3175da24a04464bd06`.

**Safety note:** `CREATED_UNMAPPED` means the API claimed success but did not provide a usable ID. It is not a success state and must remain visible in the journal until exact target reconciliation succeeds.


## 12. MIG-FI-02 — journal append failure after remote creation

- Added a fixture-only `jq` wrapper that fails the journal-record generation command after the API fixture has already persisted the remote user and returned a valid 2xx response.
- The runtime exits non-zero, stops the batch, and explicitly reports that the remote user was created but local journal confirmation failed.
- The next run performs exact target reconciliation before any POST. The fixture asserts that the previously created user is not posted again and that remaining users can continue after the journal append recovers.
- The test asserts the first failed append leaves the journal bytes unchanged (empty in this isolated case), and the subsequent run records `RECONCILED` followed by the next `CREATED` record.

**Coverage added:** deterministic append-command failure and recovery fixture. Dedicated fixture workflow passed on commit `e2381d62cbb22c791dfc50d94fe43ef9fd112dfa`.

**Limitations:** this simulates failure of the local record-generation/write process before bytes are emitted. Short writes and malformed trailing JSONL are covered separately under MIG-FI-07; fsync failure is covered in section 17.


## 13. MIG-FI-07 — short writes and malformed JSONL tails

- Before any Apply journal append, the runtime now validates the existing journal under the exclusive target lock.
- Every non-empty journal must end with a newline. Each line must contain exactly one valid JSON object.
- A missing final newline, empty line, malformed JSON object, or multiple JSON values on one line causes a fail-closed error.
- The runtime never truncates, rewrites or silently repairs a damaged journal. The error tells the operator that manual inspection is required.
- Added a short-write fixture: the fake `jq` writes an incomplete JSON fragment and exits non-zero after the remote user was created. The next Apply detects the incomplete tail and refuses to append or issue another POST.
- Added a malformed trailing-record fixture and asserts that the original journal bytes remain unchanged and no POST is issued.

**Coverage added:** short write, incomplete tail and syntactically malformed JSONL fixtures passed in the dedicated workflow on commit `a2c96f1331f01924964f362e2f2fd23268802baa`.

**Operational implication:** automatic recovery from a damaged journal is intentionally not attempted. Preserve the file, inspect the last complete record, reconcile target state, and repair from a backup under an explicit operator procedure before resuming.


## 14. MIG-FI-05 — mismatch after an ambiguous result

- The fixture first creates a target user and simulates loss of the POST response, producing an `AMBIGUOUS` journal state.
- It then changes a field on the target record before the next Apply.
- The next run discovers the username, compares all fields sent to CreateUser and Internal Squad membership, and fails with a conflict.
- The fixture asserts that the record is not silently adopted and that no replacement POST is sent.

**Coverage added:** deterministic ambiguous-result mismatch fixture. The dedicated fixture workflow passed on commit `fc5b92c25b720daa8c209a1adde5731cb1fa0b0c`.


## 15. MIG-FI-01 — two concurrent Apply processes

- Added a fixture mode that pauses the first process inside its first POST, after the Apply lock has been acquired but before the fake API persists the user.
- The test starts a second real migration process against the same target and journal while the first process remains paused.
- The second process completes preflight and operator confirmation, then fails closed on the same per-target lock.
- The test asserts that the second process emits no POST, the first process resumes and creates both users, and the journal contains exactly one `CREATED` record per source user.

**Coverage added:** deterministic two-process concurrency fixture passed on commit `fc5b92c25b720daa8c209a1adde5731cb1fa0b0c`.

**MIG-FI-06 coverage complete:** the fixture kills the lock-owning process group while paused in POST, waits for process termination, and starts a fresh Apply. The fresh process acquires the same persistent lock file and completes without manual lock-file deletion.


## 16. MIG-FI-06 — lock lifecycle after process termination

- The fixture starts a real migration process and pauses its fake API POST after the process has acquired the target lock.
- It kills the migration process group, including the child curl fixture, to ensure no inherited descriptor can keep the advisory lock alive.
- It does not delete or replace the persistent lock file.
- A fresh Apply process then acquires the same lock file, creates both users, and writes exactly one journal record per user.

**Coverage added:** kill/restart lifecycle fixture passed on commit `451c357d4b1b1f77a7c3ae065138fc38db8c7963`.

**MIG-FI-06 acceptance:** lock contention, process termination and subsequent lock acquisition are covered. The lock file is a persistent inode used only for kernel advisory locking; no PID-based stale-lock recovery is required.


## 17. MIG-FI-02 — fsync failure after journal append

- Apply now runs `sync -d <journal>` after each `CREATED` and `RECONCILED` append, so a successful append is not reported as confirmed until the file-data sync succeeds.
- If the append command or the sync fails, Apply stops non-zero. For a remote `CREATED` result, the operator is explicitly told that the remote user exists but local journal confirmation/durability was not confirmed.
- The fixture injects a one-shot `sync -d` failure after the record has been appended, verifies the failure is surfaced, then allows sync to recover.
- The next Apply exact-reconciles the remote user and continues without issuing a duplicate POST. The existing journal record is retained and followed by a `RECONCILED` record.

**Coverage added:** deterministic post-append fsync failure and reconciliation fixture passed in the dedicated migration workflow on commit `03ad87c2656f6daa1ee007ac2ed2e92c0c39f9a0`.

**Platform assumption:** this uses GNU coreutils `sync -d`, available on the Ubuntu/Debian target systems used by this installer. If `sync` is unavailable or does not support `-d`, Apply fails closed rather than claiming journal durability.


## 18. Apply revalidation after lock acquisition — stale preflight race

- The initial target reconciliation remains read-only and is used for Dry-run and the operator's Apply preview.
- After the operator confirms Apply and the process acquires the per-target `flock`, the runtime rebuilds the complete target reconciliation snapshot before creating the journal or issuing any POST.
- This closes the stale-preflight race where two operators could both complete preflight, one could finish migration first, and the other could later acquire the released lock while still holding an obsolete empty `target_matches` snapshot.
- The regression fixture starts two real migration processes and holds both at the Apply confirmation prompt after their initial preflight. The first process is allowed to migrate both users and release the lock; only then is the second process confirmed. The second must refresh target state under the lock, record both users as `RECONCILED`, and issue no additional POST.
- The test asserts exactly two POSTs total and journal order `CREATED, CREATED, RECONCILED, RECONCILED`.

**Coverage added:** deterministic stale-preflight-after-lock-wait fixture passed in the migration API workflow and shell/integration CI on commit `92c8209e3ba63a0d40e5c61bcb044a9f2ca30300`.

**Operational invariant:** Apply never creates users from a target reconciliation snapshot taken before it acquired the target's exclusive lock. Dry-run remains read-only and does not create a lock or journal.
