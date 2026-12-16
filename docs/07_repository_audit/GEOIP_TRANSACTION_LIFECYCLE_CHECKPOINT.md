# GeoIP transaction lifecycle — implementation checkpoint

## Branch and scope

- Repository: `brusvv/server-deployment`
- Working branch: `feature/geoip-transaction-lifecycle`
- Base: `feature/geoip-transaction-fs-hardening` at `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`
- Task source: `docs/07_repository_audit/REFACTORING_EXECUTION_GUIDE_2026-12-17.md`, GEOIP-01 / GEOIP-02
- Related PR: [#30](https://github.com/brusvv/server-deployment/pull/30), still OPEN and Draft; not modified or merged.
- PR #18 and its branch are not modified.

## Verified baseline

The public entry points are **not migrated** at this checkpoint.

In `lib/routing/geoip_cache.py`:

- `apply_geoip_preview_plan()` still calls pathname-based `_targets()`, `_lock()`, `_recover_locked()`, `_cleanup_orphaned_stages()`, `_read_regular()`, `_write_stage()`, `_write_journal()`, `_matches()`, `_restore()` and `_cleanup()`.
- `recover_geoip_cache_transaction()` still calls pathname-based `_validate_layout()`, `_check_path()`, `_lock()`, `_recover_locked()` and orphan cleanup.
- `_tx_recover_locked(fs, ...)` and the other `_tx_*` helpers are isolated. They are not yet the active transaction path.
- `_cleanup_orphaned_stages()` uses `os.scandir(path)`, `entry.stat()` and `os.unlink(entry.path)`.
- Legacy journal schema validation compares the absolute target strings. Preserve this identity check while moving all resource I/O to pinned directory descriptors.

The helper layer currently pins state/routing/sources/cache/geoip-transactions directories, provides descriptor-relative lock/read/write/stat/rename/unlink/fsync/list operations, and has substantial recovery fault-injection tests. Do not equate helper tests with public workflow acceptance.

## CI evidence observed

- GeoIP feature branch push run [49896511226](https://github.com/brusvv/server-deployment/actions/runs/49896511226): Fast/static SUCCESS; Integration/filesystem SUCCESS, on code/test commit `50a6d31d271e3c2e9b27ca112a18fd40bef86639`.
- GeoIP feature branch push run [49896528427](https://github.com/brusvv/server-deployment/actions/runs/49896528427): Fast/static SUCCESS; Integration/filesystem SUCCESS, on documentation commit `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`.
- GeoIP feature branch PR run [49896537132](https://github.com/brusvv/server-deployment/actions/runs/49896537132): Fast/static SUCCESS; Integration/filesystem SUCCESS, on documentation commit `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`.
- Migration/API fixtures were confirmed on main workstream HEAD `35019f3c7c8357c6a4f9125b8e070811296accb1` in run [49722414986](https://github.com/brusvv/server-deployment/actions/runs/49722414986). This is not a migration-fixture run for this GeoIP implementation branch.
- Main PR #18 baseline: [#18](https://github.com/brusvv/server-deployment/pull/18), OPEN, Draft, mergeable; HEAD `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb`.
- PR #30: [#30](https://github.com/brusvv/server-deployment/pull/30), OPEN, Draft, mergeable at last read; HEAD `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`. Its body was not changed in this checkpoint.

CI above proves configured repository tests only. No live VPS/runtime acceptance is claimed.

## Implemented in this branch

- Added pure lexical path/layout validation for the public recovery entry point.
- Migrated `recover_geoip_cache_transaction()` to one `GeoIPTransactionFS`, one descriptor-relative lock, descriptor-relative target type/hard-link validation, `_tx_recover_locked()` and descriptor-relative bounded orphan cleanup.
- Added a public recovery regression that disables legacy pathname lock/recovery/orphan-scan helpers and `Path.lstat`/`os.scandir`, verifies the exact pinned lock is acquired and an old orphan is removed.
- Added public recovery rejection coverage for a symlink target.

This is a partial lifecycle migration only. `apply_geoip_preview_plan()` still uses the legacy pathname transaction flow and remains the next implementation target. The latest CI state must be checked before treating this slice as accepted.

## Next implementation order

1. **Apply context setup:** reuse the same lexical layout validation and establish one pinned `GeoIPTransactionFS` plus one lock before any transaction side effects.
2. **Apply input/CAS reads:** read current config/cache targets through pinned FDs and preserve preview-plan digest comparison, release validation and result shape.
3. **Apply publication:** port stage/backup creation, PREPARED/APPLYING/COMMITTED journaling, target replacement/read-back, rollback and cleanup to the same context. Preserve publication uncertainty behavior and fault-hook boundaries.
4. **Apply failure reconciliation:** all automatic recovery must call `_tx_recover_locked(fs, ...)` using the already-held context and lock; never open a second context or use pathname helpers.
5. **Regression acceptance:** preserve every existing fault test; add apply public-path tests that fail if pathname I/O is used, test lock contention and descriptor substitution across sources/cache/transaction dirs, and assert FD closure on all failures.
6. Remove legacy pathname transaction helpers only after call-graph/tests prove no active transaction path uses them.

## Safety constraints

- No Xray activation, GeoSite/Client Whitelist changes, management action/menu/CLI wiring, Panel mutation or production host access.
- Do not merge any PR.
- Do not weaken or remove existing fault tests.
- Never mix pathname and descriptor-relative I/O after pinned context setup.
- A failed/uncertain publication or rollback must preserve journal/backups/stages and report recovery required.
- COMMITTED cleanup failure must not roll back a verified commit.
- Run targeted GeoIP test, full Fast/static and Integration/filesystem CI, and migration fixtures on the exact final implementation SHA before claiming acceptance.
