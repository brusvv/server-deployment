# GeoIP Transaction Filesystem Hardening

> Status: both public entry points use one pinned `GeoIPTransactionFS` and descriptor-relative lock. The pathname-based transaction implementations have been removed. Exact code/test HEAD `e7ae040635843b688d41a8f7fcb454209912a5ba` passed both push and PR Fast/static + Integration/filesystem workflows (`49917789754`, `49917804615`). Fast/static includes the GeoIP fault matrix and Remnawave migration/API fixtures. Directory enumeration is bounded through `os.scandir()` on pinned FDs. No live VPS/runtime acceptance is claimed.

## Scope

Harden only the managed GeoIP provider/cache transaction in:

- `lib/routing/geoip_fs.py`
- `lib/routing/geoip_cache.py`
- `tests/geoip-provider.py`

Do not activate GeoIP in Xray, change GeoSite or Client Whitelist, mutate Remnawave profiles, or change CLI/TUI behavior as part of this work.

## Current implementation state

At code/test HEAD `e7ae040635843b688d41a8f7fcb454209912a5ba`:

- `GeoIPTransactionFS` pins the state, routing, sources, cache and geoip-transactions directory FDs.
- Its resource operations use descriptor-relative opens, stats, renames, unlinks, directory listing and fsync.
- File opens use no-follow and nonblocking flags; regular-file checks reject FIFOs and other special files.
- Lock acquisition validates owner, link count and private mode, then takes an exclusive flock relative to the pinned transaction directory.
- Tests cover lock exclusion, symlink/hard-link/FIFO rejection, and continued use of the pinned transaction directory after its pathname is replaced.
- The exact code/test HEAD passed push and PR shell-check workflows: push run `49917789754` and PR run `49917804615`, both with Fast/static SUCCESS and Integration/filesystem SUCCESS. The Fast/static suite includes `tests/remnawave-user-migration-api.py`.
- The branch contains descriptor-relative helpers for journal reads/writes, target digest matching, backup publication, restore, cleanup and recovery phase reconciliation.
- `recover_geoip_cache_transaction()` uses one pinned context and descriptor-relative lock, target validation, journal recovery and bounded orphan cleanup.
- `apply_geoip_preview_plan()` now uses the same pinned context and lock for recovery, orphan cleanup, plan CAS reads, backup/stage creation, PREPARED/APPLYING/COMMITTED journal publication, target replacement/read-back, rollback and terminal cleanup.
- The legacy pathname transaction helpers have been removed from `geoip_cache.py`. Both public entry points, orphan cleanup and lock-contention tests use the descriptor-relative API; `create=True` legacy-path tripwires remain in the public-entrypoint regressions to detect accidental reintroduction.
- Public apply tests cover root-path substitution after the root FD is pinned and verify all directory/lock FDs close after a failure.
- `GeoIPTransactionFS.list_names()` supports bounded enumeration through a pinned directory FD; transaction cleanup fails closed if a cleanup directory exceeds the scan budget, while orphan cleanup stops at its configured budget without loading all names.

## Non-negotiable transaction invariants

1. One `GeoIPTransactionFS` instance owns all directory FDs for one apply or recovery attempt.
2. Acquire `fs.acquire_lock("geoip-transactions", "geoip-cache.lock")` before journal, stage, backup, target or cleanup operations.
3. Once the pinned filesystem context is active, do not mix pathname-based and descriptor-relative I/O.
4. Resolve all managed resources by fixed directory key plus validated basename. Journal-provided names must pass strict basename and expected-name validation before use.
5. Reject symlinks, non-regular files, foreign ownership, hard-link aliases and group/other-accessible private resources.
6. Durability order for publication is write complete bytes, fsync the file, rename relative to pinned directory FDs, then fsync the containing directory.
7. Preserve the existing journal schema and phases: `PREPARED`, `APPLYING`, `COMMITTED`, `ROLLED_BACK`, `RECOVERY_REQUIRED`.
8. A committed pair is never rolled back merely because post-commit cleanup failed.
9. Recovery must be idempotent and preserve journal/backups whenever publication or rollback state is uncertain.

## Required operation mapping

| Current pathname operation | Required transaction-FS operation |
| --- | --- |
| `_read_regular(path)` | `fs.read_regular(directory, name, ...)` |
| `_write_stage(path, bytes)` | exclusive descriptor-relative create/write/fsync |
| `_write_journal(path, doc)` | stage in `geoip-transactions`, fsync, relative replace, fsync tx directory |
| `_journal_read(path)` | `fs.read_regular("geoip-transactions", journal_name, ...)` |
| `_matches(path, digest)` | descriptor-relative bounded read and digest |
| `_restore(target, entry)` | read verified backup, create restore stage in target directory, relative replace, fsync |
| `_discard_unjournaled()` / `_cleanup()` | validated names, relative unlink, fsync each changed directory |
| `_cleanup_orphaned_stages()` | `fs.list_names`, `fs.stat`, relative unlink; retain age/count bounds |
| `_recover_locked()` | operate exclusively on the same `fs` instance |
| `_lock(path)` | remove after both public entry points use `fs.acquire_lock` |

Target layout validation must be split into a pure lexical/plan validation stage and descriptor-relative filesystem validation. Do not retain `Path.mkdir`, `Path.chmod`, `Path.exists`, `Path.lstat`, `os.scandir(path)`, `os.replace(path, path)`, or `Path.unlink` inside the transaction lifecycle.

## Migration sequence

### 0. Keep the baseline green

- Confirm branch HEAD and all required CI workflows before editing.
- Preserve the existing fault-injection tests; do not replace them with only happy-path tests.

### 1. Add missing descriptor primitives and focused tests

- [x] Verify constructor traversal remains anchored to the pinned state-root FD if its pathname is replaced before opening `routing`; verify a failed partial `GeoIPTransactionFS` initialization closes every acquired child descriptor.
- [x] Apply the private-directory owner/mode policy when the requested path is `/` itself; the empty component walk must not bypass final-component validation. Add a regression test for `open_directory('/', private=True)`.
Only add primitives that the transaction implementation needs (for example safe mode validation or a bounded regular-file metadata helper). Each primitive must have tests for symlink, FIFO, hard-link and pathname replacement behavior where applicable.

### 2. Introduce descriptor-relative journal/stage helpers

Implement helpers that accept the single `fs` context and logical directory keys. Keep serialization/schema validation separate from I/O. Preserve journal publication uncertainty handling: after a failed PREPARED publication, inspect through the same pinned tx directory; if uncertain, preserve all candidate stages and backups.

### 3. Build and validate an isolated recovery path

- [x] Add descriptor-relative journal read/write, target matching, backup publication, restore and safe resource cleanup primitives.
- [x] Add an isolated `_tx_recover_locked(fs, config, artifact)` phase reconciler; it accepts one already-pinned filesystem context and does not acquire another lock.
- [x] Cover `PREPARED` cleanup, `APPLYING` rollback, `COMMITTED` mismatch preservation and retry after terminal cleanup failure.
- [x] Cover partial rollback where the first target is restored and the second restore publication fails; retry from `RECOVERY_REQUIRED` restores the complete pair while preserving recovery material.
- [x] Cover journal replace that publishes and then reports failure, journal file-fsync failure after rename, and cleanup unlink followed by directory-fsync failure with idempotent retry.
- [x] Cover the full terminal-recovery path when backup unlink succeeds but directory fsync fails: keep the `ROLLED_BACK` journal and complete cleanup on retry.
- [x] Complete cleanup-boundary coverage for stage and restore unlink/fsync uncertainty, backup cleanup in both target directories, and final journal unlink/fsync uncertainty. Confirm retries are idempotent and journal removal occurs only after all transaction resources have been processed.
- [x] Exercise full recovery decisions after uncertain PREPARED and APPLYING journal publication where rename succeeded but the writer reported failure: PREPARED discards uncommitted resources; APPLYING restores both original targets from backups.
- [x] Extend uncertain PREPARED/APPLYING publication coverage to journal file-fsync and transaction-directory fsync failures; reopen `GeoIPTransactionFS` before recovery to model process restart and verify both targets plus journal cleanup.
- [x] Add APPLYING interruption coverage before the first target replacement, after the first target replacement but before its journal update, and after the first target's cleared stage reference is journaled. Each case reopens the pinned filesystem context and verifies rollback of the complete pair.
- [x] Integrate the descriptor-relative recovery path into `recover_geoip_cache_transaction()` with one pinned context and lock; migrate orphan cleanup to the same context.
- [x] Integrate the recovery path into `apply_geoip_preview_plan()` and migrate the complete apply/rollback lifecycle to the same pinned context and lock.
- [x] Complete fault-injection retargeting and add public apply root-path substitution plus FD-closure regressions.
- [x] Run Fast/static, Integration/filesystem and migration/API fixtures on the exact code/test HEAD after legacy helper removal.

`recover_geoip_cache_transaction()` and `apply_geoip_preview_plan()` call `_tx_recover_locked(fs, ...)` and `_tx_cleanup_orphaned_stages(fs)` under their single descriptor-relative lock. Apply also uses the same context for all transaction resources. The automated repository acceptance criteria pass on the exact code/test HEAD; live VPS/runtime acceptance remains intentionally out of scope.

### 4. Migrate apply

- [x] Reorder both public entry points so the pinned filesystem context and lock are established before transaction side effects.
- [x] Migrate backup creation, stage creation, PREPARED/APPLYING/COMMITTED journal publication, target publication, read-back verification, commit, rollback and cleanup as one descriptor-relative flow.
- [x] Preserve COMMITTED publication uncertainty: when the COMMITTED journal rename is visible but a later fsync fails, verify the pair and complete cleanup without incorrectly reporting rollback.

### 5. Retire pathname transaction code

- [x] Remove obsolete pathname transaction helpers and imports after migrating orphan cleanup and lock-contention tests.
- [x] Retain only test tripwires for removed helper names; no production compatibility wrapper remains because no external caller was found.

### 6. Fault and crash regression matrix

Retain and adapt tests for:

- failure after the first target is published;
- backup-directory fsync failure;
- PREPARED journal directory fsync failure and uncertain publication;
- APPLYING journal update failure before target publication;
- cleanup unlink failure after COMMITTED;
- concurrent apply/recovery lock exclusion;
- hard-linked journal and rollback backup rejection;
- recovery retry after partial rollback, including a failure after the first target has already been restored;
- journal publication uncertainty when replace reports failure after publishing, when file fsync fails after rename, and when transaction-directory fsync fails after rename;
- full PREPARED/APPLYING recovery after post-rename journal file-fsync and directory-fsync uncertainty, using a fresh pinned filesystem context;\n- process-restart recovery after APPLYING publication at each first-target mutation boundary (before replace, after replace/before journal update, after journal update);\n- full descriptor-relative PREPARED/APPLYING recovery after replace-after-publication uncertainty;
- cleanup unlink followed by directory-fsync failure for stage, restore and backup resources (retry must be idempotent);\n- backup cleanup fsync uncertainty independently in both `sources` and `cache`;\n- final journal unlink followed by transaction-directory fsync failure, proving journal removal is the final cleanup boundary;
- full `ROLLED_BACK` recovery retry after a backup was unlinked but its directory fsync reported failure;
- terminal cleanup failure after durable `ROLLED_BACK` (must retain that phase and retry cleanup only);
- symlink/FIFO/directory substitution of each managed resource directory;
- process interruption at every durable boundary.

## Acceptance criteria

- No pathname-based filesystem operation remains in the apply/recovery transaction path.
- Exactly one pinned `GeoIPTransactionFS` and one lock are used per public operation.
- All existing transaction state semantics and public result shapes remain compatible.
- Every transaction write follows the durability order above.
- The complete fast/static and integration/filesystem suites pass on the same exact HEAD; migration fixtures also remain green.
- No production host or runtime resource is modified.


## Descriptor-relative GeoIP transaction — integrated acceptance (2026-12-17)

The full GeoIP transaction hardening described in this workstream has been merged into feature/mtproxyl-haproxy-nginx-inspector. At branch HEAD 762ad4eff77e848574586807f0e0071542355ddf, the public apply and recovery entry points use one pinned descriptor context and lock for the complete lifecycle. All former pathname transaction helpers have been removed.

Final acceptance:
- Push Fast/static + Integration/filesystem: [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104) — both jobs SUCCESS.
- PR Fast/static + Integration/filesystem: [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529) — both jobs SUCCESS.
- Migration/API fixtures: [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484) — SUCCESS.

Public entry-point regressions prove descriptor-relative lock, target and journal operations; root/child path substitution; FD cleanup; bounded orphan listing; and fault recovery across journal, replace, file/directory fsync and cleanup boundaries. The test runner includes tests/geoip-provider.py in Fast/static.

GEOIP-01/02 are COMPLETE. The next repository workstream is Client Whitelist all-input planning and lock/lifecycle integration. No GeoIP action, CLI exposure, runtime Resource Directory update, Panel mutation or service reload was introduced. runtime_active remains false.

The trust model assumes other processes under the same effective UID are trusted; pinned directory FDs do not provide isolation against a hostile same-UID process.
