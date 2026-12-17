# GeoIP transaction path-race audit

Date: 2026-12-15

## Scope and baseline

Audited `lib/routing/geoip_cache.py` (697 lines; blob `0b2dc761fa30eb5757fa6307b84f01d1908d4954`) and `tests/geoip-provider.py` (1196 lines; blob `ceb4e9fb39d817eef65b8b3eba1f1fb271f49650`) at branch checkpoint `f78190f92974420afb5ad80c223091027e36cf1a`.

That checkpoint is a documentation HEAD. The last source implementation baseline recorded by the project is `72b3116cf3fa60071d9498692d6e34fa61c8a6d3`.

Existing tests cover final-component symlink/hard-link attacks, journal corruption, lock contention, publication/fsync failures and recovery. They do not yet test parent-directory substitution between validation and use.

## Operation inventory

| Area | Current operations | Finding |
|---|---|---|
| Validation | `Path.lstat()`, `Path.exists()`, `_check_path()` | Validation and use resolve the pathname separately. `exists()` follows symlinks and reports dangling symlinks as absent. |
| Directory preparation | `Path.mkdir(parents=True)`, `os.chmod(path)` | Used by `_validate_layout()` and `_lock()` before lock acquisition. A raced parent replacement can redirect mkdir/chmod. |
| Lock | `os.open(lock_path, O_NOFOLLOW)`, `fchmod`, `flock` | `O_NOFOLLOW` protects only the final component. Parent replacement can make callers lock different lock inodes and bypass serialization. |
| Reads/fsync | `os.open(path, O_NOFOLLOW)`, `os.open(dir_path, O_DIRECTORY)` | `fstat` validates the opened object, but parent components are still re-resolved by pathname. |
| Staging/publication | `tempfile.mkstemp(dir=...)`, `os.replace(path, path)`, `os.chmod(path)` | Stage, backup, journal and target operations are path-based. A parent swap can redirect them; chmod after replace re-resolves the published name. |
| Cleanup/recovery | `Path.unlink()`, `os.unlink(entry.path)`, `os.scandir(path)`, `entry.stat(follow_symlinks=False)` | Orphan cleanup has a stat-to-unlink race. Rollback and cleanup re-resolve parent components. |

## Conclusion

The final-component no-follow and descriptor metadata checks are valuable, but the implementation is not resistant to concurrent parent-component substitution. The most serious boundary is lock identity: replacing the transaction directory after validation can cause two callers to lock different lock inodes. Directory creation and chmod also occur before the lock is held.

Current guarantee must be described narrowly: safe only when the state-directory ancestry and private transaction directories cannot be renamed or modified by an untrusted principal during the operation. Do not call the current implementation race-proof.

A process running under the same effective UID is the same discretionary-access-control principal and can generally mutate mode-0700 directories. Directory FDs do not protect against a hostile same-UID process; document this threat-model limit.

## Decision: implement a cohesive dirfd layer

Do not add isolated `lstat` checks as a substitute.

1. Anchor traversal at an opened root directory FD. Walk each absolute component using `os.open(name, O_DIRECTORY | O_NOFOLLOW, dir_fd=parent_fd)`; validate each opened object with `fstat`. Create missing components using `os.mkdir(name, dir_fd=parent_fd)`, then reopen relative to the held parent.
2. Define ancestry trust: ancestors must not be writable by untrusted principals. Permit only explicitly understood sticky, root-owned shared ancestors (for example `/tmp` in isolated tests). Require the managed state root and its `routing`, `sources`, `cache`, and `geoip-transactions` directories to have expected ownership and private permissions.
3. Keep FDs for the state root and all transaction directories for the full locked operation. Open the lock relative to the held transaction-directory FD. Compare `fstat(lock_fd)` with `os.stat(lock_name, dir_fd=transactions_fd, follow_symlinks=False)` before relying on its identity.
4. Create random stages with `O_CREAT | O_EXCL | O_NOFOLLOW` relative to the held target-directory FD. Use `os.replace(src, dst, src_dir_fd=..., dst_dir_fd=...)`, `os.unlink(name, dir_fd=...)`, `os.stat(name, dir_fd=...)`, and `os.open(name, dir_fd=...)` for every transaction resource.
5. Apply permissions with `fchmod` on opened file descriptors, never by resolving a published pathname. Fsync the exact file and directory FDs used for publication.
6. Make orphan scanning descriptor-relative: scan the already-open directory, inspect without following symlinks, then unlink by basename relative to that same FD. Preserve current filename, age, owner, link-count, mode and scan-budget constraints.
7. Do not mix path-based and dirfd-relative operations within one transaction. If a required primitive is unavailable, fail closed or explicitly document the reduced guarantee.

## Required regressions

- Replace `routing`, `sources`, `cache`, and `geoip-transactions` after opening their parent FDs but before later operations. No outside/sibling target may be read, chmodded, overwritten or unlinked.
- Replace the lock directory entry after opening its directory FD. The transaction must not proceed under a different lock inode or publish into a substituted directory.
- Replace a staged basename between inspection and cleanup. Descriptor-relative unlink must not follow a symlink or affect a file in another directory.
- Substitute journal/target parent components at publication and recovery boundaries. Either operate only through the pinned directory under the documented trust rule or fail closed with recovery material preserved.
- Verify FD closure on success, injected failure, recovery-required and lock-contention paths.
- Retain all current transaction fault-injection, phase, hard-link, symlink, backup, orphan-budget and unchanged-GeoSite/Client-Whitelist regressions.

## Acceptance gate

Implement the dirfd layer and substitution tests before ActionPlan/ActionResult integration. Then run Fast/static, Integration/filesystem and Migration/API fixtures on the exact new HEAD.

No production mutation, CLI/TUI exposure, Xray activation, RemnaNode/Config Profile change or service lifecycle action is authorized by this audit. GeoIP remains isolated and `runtime_active: false`.


## Implementation slice 1 — pinned directory descriptors

Commit: `05852a3e48a72a9c6aa70520e5d24ec422156d65` (filesystem primitive) and `05e0555f8dd5244951f3192e430b7f2fcb4a3072` (regressions).

Added `lib/routing/geoip_fs.py` with:

- component-by-component absolute path traversal from an opened root FD;
- `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC` on each component;
- descriptor-based directory type, owner and permission checks;
- descriptor-relative creation of missing child directories;
- a child-directory helper that accepts only a single basename;
- explicit caller ownership of returned FDs; no implicit chmod of existing directories.

Added deterministic tests proving that after opening a directory FD, renaming that directory and placing a symlink at its former pathname does not redirect a subsequent `openat`-style file creation. Added symlink-parent rejection and private child-directory checks.

**Integration status:** this is a foundational primitive only. `geoip_cache.py` still uses path-based operations for lock, journal, target publication, recovery and cleanup. The transaction is not yet descriptor-relative and must not be described as race-resistant. The next slice must pin all required directory FDs before acquiring the lock and then convert lock/journal operations without mixing pathname and dirfd operations in a transaction.

**Follow-up validation:** the helper was subsequently hardened to fail closed when the platform lacks the required dirfd/no-follow primitives (commit `5cf765eee60b5e1b2b82334f819fecf5895384e4`). Exact-HEAD CI for that commit passed: Push Fast/static and Integration/filesystem (run `49645426668`); PR Fast/static and Integration/filesystem (run `49645441460`); PR Migration/API fixtures (run `49645441482`). The PR remains Draft and mergeable.

**Remaining limitation:** these checks validate the preparatory helper only. `geoip_cache.py` still performs transaction lock, journal, staging, publication, rollback, recovery and orphan cleanup through pathnames. No transaction-level TOCTOU closure is claimed.


## Implementation slice 2 — transaction-scoped directory context

Commits: `44eb5707d84af6eee018a47e1fd549e04048fd33` (context and initial regressions), `b1b945987f4f37412f7829e8c1292bad7b1af547` (capability checks), `aebd8586ebd09013d9359ad54ede9cf12127fc35` (fail-closed regression), and `81353ddeb6783e6aeeaf960afc3c8abfd39f928e` (use the checked `os.rename` primitive).

Added `GeoIPTransactionFS`, which pins descriptors for the private state root, routing directory, sources, cache and transaction directory. It exposes basename-only descriptor-relative open/create/stat/rename/unlink/list/fsync operations and owns descriptor cleanup. Tests replace routing/cache/transaction directory entries with symlinks after context creation and verify operations remain anchored to the originally opened directories; they also verify context closure and fail-closed behavior when the platform capability guard is disabled.

The capability guard now checks the dirfd support actually required by the context, including FD-based directory listing. The rename wrapper calls `os.rename(..., src_dir_fd=..., dst_dir_fd=...)`, matching the checked primitive.

**Integration status:** this is still a filesystem abstraction and regression slice. `geoip_cache.py` has not yet been migrated and continues to use pathname-based transaction operations. No transaction-level TOCTOU closure is claimed. The next implementation must migrate the full apply/recovery lifecycle to one context, including lock, journal, target reads, stages/backups, publication, rollback and orphan cleanup; do not activate the context around the existing pathname transaction.

**Validation:** slice 1 exact-HEAD CI passed on `5cf765eee60b5e1b2b82334f819fecf5895384e4`. Slice 2 initial context exact-HEAD CI passed on `aebd8586ebd09013d9359ad54ede9cf12127fc35`. The corrective `os.rename` commit `81353ddeb6783e6aeeaf960afc3c8abfd39f928e` requires its own exact-HEAD CI before acceptance.


## Implementation slice 3 — bounded descriptor-relative file I/O

Commits: `81af0c5b52f3c3ed8b26377766204821abba3ee5` (basename separator validation), `68e8c362f78a1df4ce79d9873541c4ac49dd0fc9` (bounded read and exclusive write primitives), and `6f4df304fadd7be6047c40f911fc8d6285810426` (I/O regressions).

- Tightened `GeoIPTransactionFS._basename()` to reject either POSIX or Windows path separators. The regression explicitly covers a single backslash.
- Added `read_regular()`: opens relative to the pinned directory FD with no-follow semantics, verifies regular-file type and size, optionally enforces effective-UID ownership, single-link and private mode, reads with a hard byte limit, and checks the byte count against the opened file's initial size.
- Added `write_exclusive()`: creates with `O_CREAT | O_EXCL | O_NOFOLLOW` through the pinned directory FD, applies mode using `fchmod`, handles partial writes, fsyncs the opened file, and removes the newly created entry on write failure.
- Added tests for bounded reads, missing files, oversize rejection, exclusive-create collision and unchanged existing contents.

**Integration status:** these are reusable transaction primitives only. `geoip_cache.py` still uses pathname operations and has not been migrated. No transaction-level TOCTOU closure is claimed. Next is the cohesive migration of the complete apply/recovery lifecycle; the new helpers must be used consistently for lock, journal, targets, staging, backup, publication, rollback and orphan cleanup.

The exact commit `064188b65974a2b8d7c16f235213295f992c4011` passed Push shell checks, PR shell checks and PR Migration/API fixtures (runs `49658952678`, `49658965491`, `49658965547`). The subsequent slice-3 commits require their own exact-HEAD CI.


## Slice 3 acceptance — exact HEAD 288d9ef (2026-12-16)

The bounded descriptor-relative file-I/O slice is accepted at exact branch HEAD
`288d9ef52c571339fab907411604d86e9146b246`:

- Push `shell checks`: **SUCCESS**, run [49660321364](https://github.com/brusvv/server-deployment/actions/runs/49660321364).
- PR `shell checks`: **SUCCESS**, run [49660331335](https://github.com/brusvv/server-deployment/actions/runs/49660331335).
- PR `Remnawave user migration fixtures`: **SUCCESS**, run [49660331321](https://github.com/brusvv/server-deployment/actions/runs/49660331321).
- PR #18 remains open, Draft and mergeable. No production VPS, Panel, node, firewall, Xray or service mutation was performed.

This acceptance covers the reusable descriptor-relative primitives and their
regressions only. The transaction implementation in `geoip_cache.py` remains
pathname-based; no transaction-level TOCTOU closure is claimed. The next code
slice is a single cohesive migration of lock, journal, target reads, backup and
stage creation, publication, rollback/recovery and bounded orphan cleanup to
one `GeoIPTransactionFS` context. Do not mix pathname and dirfd operations in
a live transaction. Preserve all existing journal-phase, fsync, fault-injection,
hard-link, backup and recovery tests. GeoIP remains isolated and
`runtime_active: false`.


## Descriptor-relative journal staging helpers — checked source HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

The current source adds two helper functions to `geoip_cache.py`: `_tx_write_stage(fs, ...)` and `_tx_write_journal(fs, ...)`. The helper tests prove stage creation and journal publication through a `GeoIPTransactionFS` instance, including private mode, file/directory fsync, read-back and an injected rename failure that leaves the previous journal intact.

The filesystem context now has the required primitives for a cohesive migration: pinned no-follow directory FDs, basename-only operations, bounded regular-file reads, exclusive writes, descriptor-relative rename/unlink/stat, flock, directory listing and fsync. Tests additionally cover path replacement after pinning, FIFO rejection/nonblocking behavior and lock-file owner/link/mode checks.

**The transaction remains path-based.** A source inspection of the current lifecycle shows that the active `apply_geoip_preview_plan()` and `recover_geoip_cache_transaction()` still use the existing `Path` helpers for lock, journal read, backup, target staging/publication, rollback, recovery and orphan cleanup. The new `_tx_write_stage` and `_tx_write_journal` functions are not called from those active paths. Consequently, this increment does not close the parent-component race documented above and must not be used as evidence of transaction-level TOCTOU safety.

### Required next slice

Migrate the complete lifecycle in one bounded change, with one retained `GeoIPTransactionFS` context from before lock acquisition until all success/recovery paths exit:

1. Pin all required state/routing/sources/cache/transaction directory descriptors and acquire the lock through the pinned transaction directory.
2. Convert every resource observation, journal read/write, backup/stage creation, publication, rollback, recovery and orphan scan/unlink to descriptor-relative operations. Do not mix pathname and dirfd operations within one operation.
3. Preserve existing digest revalidation, journal phase windows, hard-link and owner checks, lock lifetime, exact fsync order, read-back and bounded cleanup policy.
4. Add substitution tests at lock, journal, target publication, rollback, recovery and orphan-cleanup boundaries, plus FD-closure assertions for success, failure, contention and recovery-required results.
5. Run exact-HEAD Fast/static, Integration/filesystem and Migration/API workflows before designing the GeoIP management action. Keep GeoIP `runtime_active: false`, with no CLI/TUI, Xray, Panel or service activation.

Exact-HEAD CI for source/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163`: Push [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721), PR [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857) and Migration/API fixtures [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881) all **PASS**. This acceptance covers the implemented helper and configured repository suite, not a live resource directory or production environment.


## Completed transaction-wide descriptor-relative migration — exact HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

The earlier slices above are historical checkpoints. The full migration is now complete:

- GeoIPTransactionFS pins the state root and managed child directories with no-follow directory descriptors.
- Both public apply and recovery retain one context and one lock for the full operation.
- Every active transaction operation — lock, target reads, metadata checks, backup/stage creation, journal I/O, rename, unlink, fsync, read-back, rollback, reconciliation and orphan enumeration — is descriptor-relative.
- Pathname-based transaction helper implementations have been removed; tests include tripwires against use/reintroduction.
- Root/child directory substitution, lock contention, FD closure, bounded listing, FIFO/symlink/hard-link, publication/fsync uncertainty, rollback retry and interruption regressions pass.

The final directory-scan policy limits enumeration to 4,096 names and matching-candidate inspection to 128 per target directory. Eligible orphan files must be transaction-generated names, regular, owned by the effective UID, single-link, private and at least 24 hours old. Cleanup runs under the transaction lock after journal reconciliation.

Exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf passed Push Fast/static + Integration/filesystem [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104), PR Fast/static + Integration/filesystem [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529), and Migration/API fixtures [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

Threat-model limit: pinned descriptors prevent pathname/parent-entry substitution after opening. They do not provide isolation against a hostile process with the same effective UID. Keep the effective-UID trust assumption explicit.

GeoIP is still a private cache backend with runtime_active=false; no CLI/TUI/dispatcher action or live Xray Resource Directory activation is included.
