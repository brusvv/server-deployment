# GeoIP Transaction Filesystem Hardening

> Status: isolated descriptor-relative journal, matching, backup, restore, cleanup and recovery helpers are implemented with focused regression coverage. The public GeoIP cache transaction lifecycle is **not yet migrated**; locking, layout validation, apply, orphan cleanup and public recovery remain pathname-based. This document is an implementation guardrail, not a claim that the transaction is currently descriptor-safe.

## Scope

Harden only the managed GeoIP provider/cache transaction in:

- `lib/routing/geoip_fs.py`
- `lib/routing/geoip_cache.py`
- `tests/geoip-provider.py`

Do not activate GeoIP in Xray, change GeoSite or Client Whitelist, mutate Remnawave profiles, or change CLI/TUI behavior as part of this work.

## Verified baseline

At baseline commit `b455c02c5fd0cbcf160a4398a4e9d349481395d7`:

- `GeoIPTransactionFS` pins the state, routing, sources, cache and geoip-transactions directory FDs.
- Its resource operations use descriptor-relative opens, stats, renames, unlinks, directory listing and fsync.
- File opens use no-follow and nonblocking flags; regular-file checks reject FIFOs and other special files.
- Lock acquisition validates owner, link count and private mode, then takes an exclusive flock relative to the pinned transaction directory.
- Tests cover lock exclusion, symlink/hard-link/FIFO rejection, and continued use of the pinned transaction directory after its pathname is replaced.
- The CI workflows for this exact baseline completed successfully: push shell checks, PR shell checks, and Remnawave migration fixtures.
- The branch now contains isolated descriptor-relative helpers for journal reads/writes, target digest matching, backup publication, restore, cleanup and recovery phase reconciliation. They are intentionally not called by the public transaction entry points.
- **Critical gap:** `geoip_cache.py` still uses pathname-based filesystem operations throughout public apply/recovery. The new helpers have not yet been integrated into the transaction lifecycle, and locking migration remains pending.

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
- [ ] Integrate the recovery path only after the remaining crash matrix is green.

The helper is not connected to `recover_geoip_cache_transaction()` or `apply_geoip_preview_plan()`. Orphan cleanup and locking are still pathname-based.

### 4. Migrate apply

Reorder both public entry points so the pinned filesystem context and lock are established before transaction side effects. Migrate backup creation, stage creation, PREPARED/APPLYING journal publication, target publication, read-back verification, commit, rollback and cleanup as one coherent descriptor-relative flow.

### 5. Retire pathname transaction code

Remove obsolete pathname helpers and imports only after no transaction path uses them. Keep compatibility wrappers only if a real external caller exists and is covered by tests.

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


## Current implementation check — exact source/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

The current source extends the helper layer but does not change the lifecycle integration status:

- `GeoIPTransactionFS` provides pinned state/routing/sources/cache/transaction directory FDs and descriptor-relative lock, bounded read, exclusive write, stat, rename, unlink, listing and fsync operations.
- `geoip_cache.py` adds `_tx_write_stage(fs, ...)` and `_tx_write_journal(fs, ...)`. They stage private data in a selected pinned directory, fsync staged file and directory entry, publish the journal with descriptor-relative rename and fsync the published file and transaction directory.
- `tests/geoip-provider.py` tests these helper paths, including read-back and injected rename failure while verifying the prior journal remains unchanged. It also covers path substitution after descriptor pinning, FIFO/nonblocking, lock ownership/link/mode, contention and descriptor-relative I/O.

**The active transaction still does not call these helpers.** `apply_geoip_preview_plan()`, `recover_geoip_cache_transaction()`, `_recover_locked()`, `_lock()`, `_restore()`, stage/backup publication and orphan cleanup still use path-based `Path` and `os.replace` / path-based open, chmod, unlink and fsync. The new `GeoIPTransactionFS` is not yet a cohesive transaction context around those operations. No parent-component TOCTOU closure is accepted.

### Next implementation gate

Migrate the entire apply and recovery lifecycle in a single resource-specific change. Establish one `GeoIPTransactionFS` context before lock acquisition and retain it across journal parsing, target observation, backup/stage creation, PREPARED/APPLYING/COMMITTED publication, verification, rollback, recovery and bounded cleanup. No part of the active transaction may fall back to pathname resolution after the pinned context is established. Preserve all existing journal phase/fault semantics, exact fsync order, digest verification, owner/single-link/private checks, lock lifetime and evidence preservation.

Required acceptance includes deterministic parent-directory replacement at lock/journal/target/backup/rollback/recovery/cleanup boundaries; read-back and fsync faults; concurrent apply/recovery exclusion; recovery idempotence; orphan-scan budget; and FD closure on every exit path. Run exact-HEAD Fast/static, Integration/filesystem and Migration/API workflows before designing a GeoIP action contract.

Exact source/test HEAD CI: Push [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721), PR [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857) and Migration/API [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881) all **PASS**. The tests validate the helper slice, not live Xray, Panel, Resource Directory or production. Keep `runtime_active: false`, with no GeoIP action, menu, CLI or production activation.

See also the [current branch checkpoint](../../07_repository_audit/BRANCH_CHECKPOINT_2026-12-14.md), [transaction design](../../07_repository_audit/GEOIP_CACHE_TRANSACTION_DESIGN.md) and [path-race operation audit](../../07_repository_audit/GEOIP_PATH_RACE_AUDIT.md).
