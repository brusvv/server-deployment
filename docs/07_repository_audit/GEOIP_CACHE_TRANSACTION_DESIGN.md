# GeoIP cache publication transaction

Status: isolated backend transaction implemented; CLI/dispatcher exposure and runtime activation remain disabled.

Date: 2026-12-15

## Scope and non-goals

This contract covers publication of a verified Xray `geoip.dat` binary into a **project-managed cache** together with its matching `routing/sources/geoip-provider.yaml` selection.

It does not activate the cache in Xray and does not resolve or modify the RemnaNode Resource Directory. It does not update GeoSite, Client Whitelist, Config Profiles, subscription templates, firewall rules, containers or services.

The existing `domain-provider.yaml` remains the independent GeoSite provider state. A GeoIP transaction must never read-modify-write it, include it in a journal, or restore it during rollback.

## Why this is a separate transaction

The Client Whitelist transaction in `lib/routing/whitelist/dlc.py` is intentionally specialized:
- it owns an artifact plus a generated provenance sidecar;
- its journal schema and recovery routine validate those exact two resource roles;
- its lock identity is derived from the whitelist output path;
- it enforces Client Whitelist-specific provenance and output policy.

GeoIP has a different pair: a provider selection document and a binary cache artifact. Importing private `_tx_*` helpers or disguising the GeoIP config as a whitelist sidecar would couple independent domains and weaken the journal's semantic validation. GeoIP therefore gets its own transaction module and schema.

## Resource layout

The implementation must use an explicit managed cache path, not infer an Xray runtime path. The default cache location should be a dedicated path below the application's private state directory, separate from the active Xray Resource Directory. The existing provider config remains at `routing/sources/geoip-provider.yaml` for compatibility.

The transaction receives both absolute target paths from a validated plan. It must reject:
- symlinks in any target, lock, journal, backup or staging path component;
- non-regular existing targets;
- targets that alias one another or overlap with the GeoSite provider path;
- paths inside the tracked repository;
- paths outside the allowed private state/cache roots.

The lock and journal live in a dedicated GeoIP transaction state directory. Stages and backups are created adjacent to their respective target files so each final replacement is an atomic same-filesystem rename. Directory fsync is required for every affected parent after rename/unlink.

## Preview/apply contract

The preview plan already binds:
- provider ID, repository, release tag, edition and exact asset;
- official asset and checksum URLs;
- downloaded binary SHA-256, byte length, parsed entry count and actual available tags;
- selected tags;
- exact provider config and cache target paths;
- before-state digests, including explicit absent states;
- candidate provider-config digest and canonical plan digest.

Apply must not trust the plan digest as an authorization token. It must independently:
1. validate plan schema, canonical digest, operation and exact allowed paths;
2. validate the supplied release discovery metadata and asset/checksum URL identities;
3. re-inspect the supplied raw bytes as Xray GeoIPList protobuf and verify size, SHA-256, available tags and selected tags against the plan;
4. regenerate the candidate provider document and compare its serialized digest with the plan;
5. acquire the GeoIP resource lock and keep it for recovery, revalidation, staging, publication and read-back;
6. revalidate both before-state fingerprints while holding the lock;
7. publish only the verified bytes and matching provider config.

The plan must be rejected if either target changed after preview. A config change or cache change must not be silently overwritten.

## Journal schema and phases

Use a versioned, strict journal with at least:
- `schema_version`, fixed `kind`, random operation ID and phase;
- exact absolute provider-config and cache-artifact paths;
- before/after SHA-256 (or explicit absent marker) for each target;
- adjacent backup and stage basenames for each target;
- candidate binary SHA-256 and candidate config SHA-256.

Allowed phases:
- `PREPARED`: verified backups and staged candidate files exist; no target replacement is assumed.
- `APPLYING`: journal is durable before the first target replacement.
- `COMMITTED`: both targets have been replaced and independently read back against their candidate digests.
- `ROLLED_BACK`: both targets match their recorded before-state.
- `RECOVERY_REQUIRED`: automated recovery could not prove either complete commit or complete rollback.

Write journal updates through a private staged file, fsync it, atomically replace the journal, and fsync the journal directory. Journal parsing must reject unknown schema/kind/phase, malformed digests, unsafe basenames, mismatched paths, symlinks and oversized content.

## Recovery policy

Recovery runs under the same exclusive GeoIP lock before any new apply.

- If phase is `COMMITTED` and both targets match their after-digests, cleanup is safe.
- If both targets match their before-digests, cleanup is safe only after recording/confirming `ROLLED_BACK`.
- Otherwise restore both targets from verified backups (or remove targets whose before-state was absent), then read back both before-digests.
- If a required backup is absent/corrupt, a target is a symlink/non-regular file, or either read-back fails, retain the journal and all remaining recovery material, mark `RECOVERY_REQUIRED` where safely possible, and fail closed.
- Never delete the only valid backup before both target states are proven.
- A later apply must refuse to proceed while recovery is required.

The transaction must distinguish a committed pair with cleanup pending from a failed publication. It must not report ordinary success if durable cleanup/recovery state is unresolved.

## Required fault-injection coverage

Tests must cover:
1. initial publication when both targets are absent;
2. replacement of both existing targets;
3. config target unchanged while cache changes, and vice versa;
4. stale config/cache state between preview and apply;
5. wrong binary, wrong checksum, wrong asset/release, unknown selected tag;
6. failure before journal, after PREPARED, after APPLYING, after first target replacement, after second replacement, after COMMITTED and during cleanup;
7. process interruption/recovery at every durable phase;
8. missing/corrupt backup, stage tampering, journal tampering and malformed phase;
9. symlink/non-regular targets, lock and journal paths, and path aliasing;
10. lock contention and concurrent apply attempts;
11. byte-for-byte unchanged GeoSite config and unrelated Client Whitelist state on success, rollback and recovery.

## Completion gates

Do not expose a CLI action until:
- transaction implementation and recovery tests pass;
- exact-head Fast/static and Integration/filesystem CI pass;
- cache path ownership, mode and persistence policy are documented;
- status/preview can distinguish cached from runtime-active data.

Do not claim runtime activation until the actual RemnaNode/Xray Resource Directory, mount persistence, ownership and restart/reload contract have been verified independently and explicitly approved.

## Implementation checkpoint (2026-12-15)

The first isolated transaction implementation now exists in `lib/routing/geoip_cache.py`.

Implemented:
- Dedicated GeoIP lock and journal, independent from Client Whitelist transaction files.
- Strict target layout under one private state root:
  - `routing/sources/geoip-provider.yaml`
  - `routing/cache/geoip.dat`
  - `routing/geoip-transactions/geoip-cache.transaction.json`
- Private directory/file modes, no-follow regular-file reads, symlink rejection and hard-link alias rejection for the two targets.
- Revalidation of the preview plan while holding the exclusive lock.
- Independent validation of release identity, approved upstream asset/checksum URL identities, binary size, protobuf inventory, SHA-256, selected tags and candidate config digest.
- Adjacent staged files/backups, durable journal phases, atomic per-file replacement, directory fsync, read-back verification, rollback and crash recovery.
- Recovery refuses unsafe journal targets and preserves recovery material when rollback cannot be proven.
- Result explicitly returns `runtime_active: false`; this is cache publication only.

Offline regression coverage now exercises successful publication, stale-plan rejection, simulated process interruption after the first replacement, recovery to the original absent state, rollback after failure following the second replacement, committed-pair cleanup failure and later cleanup recovery, symlink/hard-link rejection, a target changed during staging, and byte-for-byte preservation of GeoSite and Client Whitelist state.

Validation at source HEAD `59e6612400e216c6f2596d7814cdecf2678a9480`:
- Both `shell checks` runs completed successfully: Fast/static and Integration/filesystem jobs passed in each run.
- `Remnawave user migration fixtures` completed successfully.
- The Integration suite also passed its real HAProxy/Xray PROXY v1/v2 acceptance tests; these validate the isolated test receiver and do not establish full VLESS/REALITY, Nginx client-IP or production-node acceptance.

Remaining before CLI/dispatcher exposure:
- Add bounded, ownership-checked cleanup for orphan stage/backup files left by a process crash before the durable journal is created, or document a deliberate retention policy.
- Expand fault injection at journal-write, rename, fsync and lock-contention boundaries.
- Review transaction implementation for path-component race resistance and journal-state invariants.
- Do not expose a CLI/dispatcher action until transaction and recovery semantics are fully tested.

 
## 2026-12-15 hardening follow-up — orphan cleanup and crash recovery

The GeoIP cache publication transaction now includes the orphan-temp cleanup and durable crash matrix described in the implementation checkpoint below. The earlier section's first remaining gate (orphan policy) is therefore implemented, but the cleanup is intentionally narrow.

### Orphan cleanup policy now implemented

`recover_geoip_cache_transaction()` invokes cleanup only after journal reconciliation and while holding the dedicated GeoIP transaction lock. It considers exact transaction-generated basenames for the provider config and cache target; candidates must be regular files, owned by the effective UID, have one hard link, have no group/other permission bits and be older than the 24-hour grace period. It removes no arbitrary `.tmp` files and fsyncs the affected parent directory.

The implementation caps matching candidate files at 128 per target directory and total directory entries examined at 4096 per target directory. The Fast/static regression uses a fake scanner with 4096 unrelated entries followed by a matching candidate and verifies that the candidate beyond the total-entry budget is not inspected or removed; scanner handles are closed on every path. This resolves the earlier unbounded-traversal finding.

### Additional crash-matrix coverage

The Fast/static suite now exercises interrupted execution after each durable pre-commit state: `PREPARED`, `APPLYING`, provider-config publication and artifact publication. Recovery must restore the exact prior pair and remove the resolved journal. The test suite also covers the prior first-replacement crash, second-publication rollback, committed-pair cleanup failure and later cleanup recovery.

### Current status and remaining gates

- Current exact branch HEAD `f6835ee21bd868cb2c7264a677b6224fb7a3090a`: push shell, PR shell and Remnawave migration/API workflows all **PASS** (runs [49447902834](https://github.com/brusvv/server-deployment/actions/runs/49447902834), [49447911453](https://github.com/brusvv/server-deployment/actions/runs/49447911453), [49447911545](https://github.com/brusvv/server-deployment/actions/runs/49447911545)).
- Backend transaction remains offline/private-cache-only. No action/CLI/dispatcher exposure, no Xray runtime activation and no Panel/service mutation.
- Remaining GeoIP work: total-entry scan cap; broader journal-write/rename/fsync and lock-contention fault injection; component path-race and adversarial journal-state review; action-layer inspect/preview/apply/recover integration; a separate ownership and persistence design for the effective Xray Resource Directory.

Do not merge the backend/cache status with runtime activation. Do not mark the overall GeoIP feature complete.


## 40. GeoIP journal hardening and exact-head CI acceptance (2026-12-15)

### Strict journal contract

- _journal_read() now requires an exact top-level key set and exact key sets for the config and artifact entries. Unknown extension fields fail closed until the journal schema is deliberately versioned.
- Backup names are derived exactly from the target basename and operation ID. A target whose before-state is absent must have no backup name; a present before-state must use the exact .backup name.
- Stage names must match the exact target basename, operation ID, .stage. marker and the eight-character suffix emitted by Python tempfile.mkstemp(). Arbitrary suffixes, path traversal and prefix-only lookalikes are rejected.
- Adversarial recovery fixtures cover extra top-level and entry keys, unsafe backup suffixes, traversal stage names, a backup attached to an absent before-state and a mismatched backup suffix. Each fixture verifies recovery refuses the journal, preserves it and leaves both target files byte-for-byte unchanged.

### CI correction and acceptance

- An initial strict-stage-name implementation expected a six-character suffix. Fast/static exposed that the actual tempfile.mkstemp() generator uses eight characters. The validator was corrected to the actual generated alphabet and length without weakening path/basename validation.
- Exact source HEAD: 48174d70e7dcec51768318eecd87480ab6e82122.
- Push shell checks: PASS, run [49453614208](https://github.com/brusvv/server-deployment/actions/runs/49453614208).
- PR shell checks: PASS, run [49453620878](https://github.com/brusvv/server-deployment/actions/runs/49453620878).
- Remnawave user migration/API fixtures: PASS, run [49453620841](https://github.com/brusvv/server-deployment/actions/runs/49453620841).

### Current bounded cleanup policy

- Orphan cleanup remains under the dedicated GeoIP lock and only runs after journal reconciliation.
- It accepts only strict transaction-generated temp names, regular files owned by the effective UID, one hard link, private permissions and age of at least 24 hours.
- It limits matching candidates to 128 and total scanned directory entries to 4096 per target directory, then fsyncs changed directories.
- This remains a private-cache maintenance operation; no Xray runtime activation, CLI/dispatcher exposure, Panel mutation or service reload is implied.

### Remaining backend gates

1. Add fault injection around journal replacement/write, each target rename, file and directory fsync, cleanup unlink and lock contention.
2. Review path-component race resistance and journal phase invariants, including adversarial but syntactically valid combinations of stage/backup presence and transaction phase.
3. After backend acceptance, design typed ActionPlan/ActionResult integration with separate inspect, preview, apply and recover operations.
4. Keep CLI/TUI exposure deferred until action-layer contracts and recovery semantics are independently tested.
5. Keep Xray Resource Directory ownership/persistence, RemnaNode/Config Profile mutation, runtime activation and service restart out of scope until separately audited and explicitly approved.

The cache publication result remains runtime_active: false. Do not mark the overall GeoIP feature or repository refactor complete.


## 41. Journal-publication fault handling and phase invariants (2026-12-15)

### Exact-head validation

Source implementation HEAD: `35602e38965806182489222ea577a7c98a25cc49`.

- Push shell checks: **PASS**, run [49519528399](https://github.com/brusvv/server-deployment/actions/runs/49519528399).
- PR shell checks: **PASS**, run [49519543404](https://github.com/brusvv/server-deployment/actions/runs/49519543404).
- Remnawave user migration/API fixtures: **PASS**, run [49519543391](https://github.com/brusvv/server-deployment/actions/runs/49519543391).
- PR #18 remains open and Draft; GitHub reports mergeable. CI acceptance is for the exact source HEAD above, not for later documentation commits until their checks complete.

### Journal publication failure semantics

The transaction now distinguishes failures at the two durable journal boundaries:

- If initial `PREPARED` publication fails and no journal can be read back, the transaction removes its known unjournaled stage and backup files, verifies that target files remain unchanged, and returns a typed transaction failure.
- If the journal is visible after a `PREPARED` publication error, or journal state cannot be safely inspected, the transaction preserves all recovery material and reports `GeoIPRecoveryRequired`. It never guesses whether the journal rename reached durable storage.
- If the `APPLYING` update fails, target publication has not started. The transaction reconciles the already-visible `PREPARED` or `APPLYING` journal under the same lock. Successful reconciliation restores/retains the original pair and removes the journal; failed reconciliation preserves recovery material and fails closed.

Regression coverage injects failures before journal replacement and after replacement but before directory fsync for both `PREPARED` and `APPLYING`. Tests assert exact original target bytes, journal disposition and cleanup/recovery behavior.

### Journal phase invariants

The strict parser now enforces the two phase-specific invariants that are unambiguous across all crash windows:

- `PREPARED` must retain both stage names: no target replacement is allowed before a durable `APPLYING` record.
- `COMMITTED` must have no remaining stage names: both staged candidates must have been consumed and their per-target journal updates completed before the commit record is written.

The parser deliberately does not require every `APPLYING` stage file to exist. A process can stop after `os.replace(stage, target)` but before the journal update clears that stage name; recovery must accept that legitimate window and decide from target digests and verified backups. `ROLLED_BACK` and `RECOVERY_REQUIRED` likewise retain broader combinations because cleanup or restoration can be interrupted.

Adversarial fixtures mutate otherwise well-formed journals to create a `PREPARED` record missing a stage name and a `COMMITTED` record retaining a stage name. Recovery rejects both before changing either target and preserves the journal.

### Lock and filesystem fault coverage

Additional deterministic regressions now cover:
- both target-stage rename failures;
- target-file fsync failure after publication;
- backup-directory fsync failure after backup rename, including removal of the tracked unjournaled backup;
- actual backup unlink failure after commit, preserving the committed pair and journal for later cleanup;
- exclusive-lock contention between concurrent recovery callers;
- journal replacement and journal-directory fsync failures at both initial and APPLYING boundaries.

### Remaining backend gates

1. Continue the path-component race review. Current `lstat` and `O_NOFOLLOW` checks reduce symlink exposure but are not a complete descriptor-relative, race-proof traversal.
2. Expand phase-invariant tests only where a state can be shown impossible under the real write/rename ordering; do not reject legitimate crash windows such as a missing stage after its rename but before the journal update.
3. After the backend contract is accepted, design typed ActionPlan/ActionResult integration with separate inspect, preview, apply and recover operations.
4. Keep CLI/TUI exposure deferred until action-layer contracts and recovery semantics are independently tested.
5. Keep Xray Resource Directory ownership/persistence, RemnaNode/Config Profile mutation, runtime activation and service restart out of scope until separately audited and explicitly approved.

The result remains `runtime_active: false`. This is a private cache transaction only; it does not mark GeoIP runtime activation or the repository refactor complete.


## 42. Hard-link protection for transaction metadata (2026-12-15)

### Exact-head validation

Source implementation HEAD: `72b3116cf3fa60071d9498692d6e34fa61c8a6d3`.

- Push shell checks: **PASS**, run [49520695162](https://github.com/brusvv/server-deployment/actions/runs/49520695162).
- PR shell checks: **PASS**, run [49520705731](https://github.com/brusvv/server-deployment/actions/runs/49520705731).
- Remnawave Migration/API fixtures: **PASS**, run [49520705723](https://github.com/brusvv/server-deployment/actions/runs/49520705723).

### Ownership and link-count validation

- The lock file is checked through its opened descriptor before `fchmod`: it must be a regular file owned by the effective UID, have exactly one hard link and have no group/other permission bits. This prevents tightening permissions through a hard-link alias to an unrelated file.
- Journal reads use `fstat` on the opened descriptor and require the same owner/single-link/private properties. A hard-linked journal is rejected as recovery-required before its contents are parsed.
- Rollback backup reads apply the same private owner/single-link validation. A hard-linked backup is never used to overwrite a changed target.
- Regressions create hard-link aliases for the lock, journal and rollback backup. They verify the lock check does not change the peer file's mode, the journal remains untouched, and recovery fails closed without consuming an aliased backup.

### Remaining path-race boundary

These checks validate the object actually opened and reduce hard-link abuse, but they do not close every parent-component time-of-check/time-of-use race. The current `lstat` walk plus final-component `O_NOFOLLOW` must not be described as descriptor-relative or fully race-proof. A later hardening pass must evaluate directory-FD traversal (`openat`/equivalent), descriptor-relative rename/unlink and directory ownership checks as one coherent design rather than adding isolated checks and overstating the guarantee.

### Next gates

1. Review parent-component races across directory creation/chmod, target staging, rename, journal and cleanup operations.
2. Decide whether to implement a descriptor-relative filesystem layer or explicitly retain a documented trusted-private-state-directory assumption.
3. Keep the existing backend transaction isolated until that review is complete; do not expose CLI/TUI actions or activate the cache in Xray.
4. Keep RemnaNode/Config Profile, service lifecycle and VPS mutation outside this work.

The transaction result remains `runtime_active: false`.


## Descriptor-relative journal staging increment — exact HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

The current PR branch advances the reusable GeoIP filesystem layer and adds the first descriptor-relative stage/journal writer helpers. This is an implementation increment, **not acceptance of the complete transaction migration**.

### Implemented at this HEAD

- `GeoIPTransactionFS` pins the private state, routing, sources, cache and transaction directories through no-follow directory descriptors. The helper is fail-closed when required dirfd primitives are unavailable.
- Resource names are restricted to one basename and reject both POSIX and Windows separators.
- Descriptor-relative operations include bounded regular-file reads, exclusive file creation, regular-file stat without following symlinks, rename, unlink, locking, directory listing and file/directory fsync.
- Lock acquisition checks regular-file type, effective-UID ownership, single-link identity and private mode before taking an exclusive flock.
- `geoip_cache.py` now defines `_tx_write_stage(fs, ...)` and `_tx_write_journal(fs, ...)`. The helper creates private files through the pinned directory FD, fsyncs the staged file and directory entry, publishes by descriptor-relative rename, then fsyncs the published journal and its directory.
- Tests exercise pinned-directory substitution, FIFO/nonblocking behavior, lock safety and contention, bounded reads, exclusive creation, descriptor-relative rename/fsync, stage naming, journal read-back and injected journal-rename failure.

### Critical integration boundary — still open

The active apply/recovery path is **not yet using this filesystem context end-to-end**. At this HEAD, `apply_geoip_preview_plan()`, `recover_geoip_cache_transaction()`, `_recover_locked()`, `_lock()`, `_restore()`, `_cleanup_orphaned_stages()` and the target/journal helpers continue to resolve `Path` objects and use pathname operations such as `os.replace`, path-based `os.open`, `chmod`, `unlink` and path-based fsync. The new `_tx_write_stage` / `_tx_write_journal` functions are tested as helpers but are not the publication path used by the active lifecycle.

Therefore:

- Do **not** claim that the GeoIP transaction is now descriptor-relative or that the parent-component TOCTOU boundary is closed.
- Do **not** mix the new helper into only part of the current lifecycle. The next migration must move lock, journal read/write, target observation, backup/stage creation, publication, rollback, recovery and orphan cleanup together under one retained `GeoIPTransactionFS` context.
- Preserve the existing journal phase semantics, digest/CAS checks, owner/single-link/private checks, file and directory durability ordering, fault-injection behavior, crash recovery and bounded orphan cleanup.
- If any required dirfd capability is unavailable, the transaction must fail closed rather than fall back to pathname operations after it has started.

### Exact-HEAD CI

The code/test HEAD above has completed all currently relevant repository workflows:

- Push shell checks, including Fast/static and Integration/filesystem: **PASS**, [run 49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721).
- PR shell checks, including Fast/static and Integration/filesystem: **PASS**, [run 49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857).
- Remnawave user migration fixtures: **PASS**, [run 49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881).

These runs validate the tested helper slice and the configured local/mock integration suite. They do not prove disposable-VM behavior, a live Panel, a live Xray Resource Directory, runtime GeoIP activation or production VPS safety. GeoIP continues to report `runtime_active: false`; there is no GeoIP management action, menu or CLI exposure.

Related evidence: [GeoIP path-race audit](GEOIP_PATH_RACE_AUDIT.md) and [routing-control-plane GeoIP hardening notes](../03_workstreams/routing-control-plane/GEOIP_TRANSACTION_HARDENING.md).


## Descriptor-relative lifecycle acceptance — exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

The earlier implementation checkpoint below described an intermediate state where only descriptor-relative primitives and stage/journal helpers existed. That limitation is superseded by this acceptance update.

Both public transaction entry points now operate through one pinned GeoIPTransactionFS context and one descriptor-relative lock:

- apply_geoip_preview_plan(): plan/path validation, pending recovery, orphan cleanup, provider-release and binary revalidation, target-state reads, backups/stages, PREPARED/APPLYING/COMMITTED journal updates, target publication, read-back, rollback and cleanup.
- recover_geoip_cache_transaction(): lock, target validation, journal recovery, rollback/cleanup and orphan cleanup through the same pinned context.

All transaction filesystem operations use descriptor-relative helpers. The old pathname transaction helper implementations were removed. Test tripwires reject accidental reintroduction/use of the old helper names; public-entrypoint tests also reject pathname-based scandir and Path.lstat fallback.

The orphan cleaner enumerates at most 4,096 names in each managed target directory and inspects at most 128 matching candidates. Only transaction-generated basenames that are regular, effective-UID-owned, single-link, private and older than 24 hours are eligible. Cleanup runs after journal reconciliation while the transaction lock is held.

### Accepted tests and CI

Fault/regression coverage includes path substitution after root/child directories are pinned, target/lock directory substitution, descriptor closure after success/failure, lock contention, bounded FD listing, FIFO/symlink/hard-link rejection, stale plan and concurrent writer rejection, uncertain journal rename/file-fsync/directory-fsync, backup/restore publication and cleanup failures, process interruption at PREPARED/APPLYING/target publication phases, partial rollback followed by retry, committed cleanup retry and byte-for-byte unchanged GeoSite/Client Whitelist counterparts.

Exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf:
- Push Fast/static + Integration/filesystem: PASS, [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104).
- PR Fast/static + Integration/filesystem: PASS, [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529).
- Migration/API fixtures: PASS, [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

### Remaining boundary

This acceptance closes the audited parent-component substitution gap for the active GeoIP transaction under its documented trust model. It does not defend against a hostile process sharing the same effective UID. It does not approve any runtime resource directory, container mount, RemnaNode data path, Panel mutation or service reload. The committed result continues to return runtime_active=false.

No production/runtime activation was performed.
