# GeoIP transaction lifecycle — implementation checkpoint

## Branch and scope

- Repository: `brusvv/server-deployment`
- Working branch: `feature/geoip-transaction-lifecycle`
- Base: `feature/geoip-transaction-fs-hardening` at `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`
- Task source: `docs/07_repository_audit/REFACTORING_EXECUTION_GUIDE_2026-12-17.md`, GEOIP-01 / GEOIP-02
- Related PR: [#30](https://github.com/brusvv/server-deployment/pull/30), still OPEN and Draft; not modified or merged.
- PR #18 and its branch are not modified.

## Verified implementation state

Both public entry points have now been migrated to descriptor-relative filesystem operations.

In `lib/routing/geoip_cache.py`:

- `recover_geoip_cache_transaction()` creates one `GeoIPTransactionFS`, acquires one descriptor-relative lock, validates targets through pinned FDs, performs journal recovery and bounded orphan cleanup through the same context.
- `apply_geoip_preview_plan()` now uses one pinned context and lock for recovery, orphan cleanup, plan CAS reads, backup/stage creation, journal publication, target replacement, read-back verification, rollback and terminal cleanup.
- Apply no longer calls pathname-based `revalidate_geoip_preview_plan()`; its plan schema/digest and current target digests are validated using the pinned target reads. Existing provider config bytes are parsed and validated before replacement.
- Both public entry points use `_tx_recover_locked(fs, ...)` and `_tx_cleanup_orphaned_stages(fs)`; no second context or lock is opened during automatic reconciliation.
- Legacy pathname transaction helpers have now been removed from `geoip_cache.py`; public apply/recovery and orphan-cleaner tests use only the descriptor-relative API. Public-entrypoint tests retain `create=True` tripwires for removed helper names, so accidental reintroduction and use will fail the suite.
- Apply fault-injection tests are retargeted from pathname operations (`os.replace`, `_fsync_file`, `_fsync_dir`, `os.unlink`) to the descriptor-relative `GeoIPTransactionFS` methods.
- Orphan-cleanup and lock-contention tests now exercise pinned `GeoIPTransactionFS` contexts; public apply also has root-path substitution and FD-closure regressions.

The descriptor-relative lifecycle is accepted by the configured repository CI on exact code/test HEAD `e7ae040635843b688d41a8f7fcb454209912a5ba`: push run `49917789754` and PR run `49917804615` both passed Fast/static and Integration/filesystem. Fast/static includes `tests/geoip-provider.py`, `tests/remnawave-user-migration-api.py`, compilation and ShellCheck. No live VPS/runtime acceptance is claimed.

## CI evidence observed

- GeoIP feature branch push run [49896511226](https://github.com/brusvv/server-deployment/actions/runs/49896511226): Fast/static SUCCESS; Integration/filesystem SUCCESS, on code/test commit `50a6d31d271e3c2e9b27ca112a18fd40bef86639`.
- GeoIP feature branch push run [49896528427](https://github.com/brusvv/server-deployment/actions/runs/49896528427): Fast/static SUCCESS; Integration/filesystem SUCCESS, on documentation commit `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`.
- GeoIP feature branch PR run [49896537132](https://github.com/brusvv/server-deployment/actions/runs/49896537132): Fast/static SUCCESS; Integration/filesystem SUCCESS, on documentation commit `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`.
- Descriptor-only lifecycle push run [49916994236](https://github.com/brusvv/server-deployment/actions/runs/49916994236): Fast/static SUCCESS; Integration/filesystem SUCCESS, exact code/test HEAD `529eb564680dd9a02c006ccb081ceea3469c5926`.
- Descriptor-only lifecycle PR run [49917012188](https://github.com/brusvv/server-deployment/actions/runs/49917012188): Fast/static SUCCESS; Integration/filesystem SUCCESS, same exact code/test HEAD.
- Bounded FD-relative directory enumeration push run [49917789754](https://github.com/brusvv/server-deployment/actions/runs/49917789754): Fast/static SUCCESS; Integration/filesystem SUCCESS, exact code/test HEAD `e7ae040635843b688d41a8f7fcb454209912a5ba`.
- Bounded FD-relative directory enumeration PR run [49917804615](https://github.com/brusvv/server-deployment/actions/runs/49917804615): Fast/static SUCCESS; Integration/filesystem SUCCESS, same exact code/test HEAD.
- Final documentation push run [49918201491](https://github.com/brusvv/server-deployment/actions/runs/49918201491): Fast/static SUCCESS; Integration/filesystem SUCCESS, docs-only HEAD `60c0ba0d8fd5e84eea722291e947c02a5b106466`.
- Final documentation PR run [49918209128](https://github.com/brusvv/server-deployment/actions/runs/49918209128): Fast/static SUCCESS; Integration/filesystem SUCCESS, same docs-only HEAD.
- The exact-HEAD Fast/static suite includes `tests/remnawave-user-migration-api.py`; its `Remnawave user-migration API fixture tests passed` output is present in run [49917789754](https://github.com/brusvv/server-deployment/actions/runs/49917789754). The same fixture also passed on the docs-only PR HEAD in run [49918209128](https://github.com/brusvv/server-deployment/actions/runs/49918209128).
- Main PR #18 baseline: [#18](https://github.com/brusvv/server-deployment/pull/18), OPEN, Draft, mergeable; HEAD `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb`.
- PR #30: [#30](https://github.com/brusvv/server-deployment/pull/30), OPEN, Draft, mergeable at last read; HEAD `9e3d8e8bb87858fe0a3b344a934d84735954ecd8`. Its body was not changed in this checkpoint.

CI above proves configured repository tests only. No live VPS/runtime acceptance is claimed.

## Implemented in this branch

- Added pure lexical path/layout validation shared by both public entry points.
- Migrated public recovery to one pinned context and descriptor-relative lock, target validation, journal recovery and bounded orphan cleanup.
- Migrated public apply to one pinned context and lock for plan validation, target CAS reads, backup/stage publication, PREPARED/APPLYING/COMMITTED journaling, target replacement, read-back verification, rollback and cleanup.
- Removed the apply path's pathname-based plan revalidation; existing provider config parsing and digest checks now operate on bytes read through pinned FDs.
- Retargeted the existing apply fault-injection tests from pathname operations to `GeoIPTransactionFS.replace`, `fsync_file`, `fsync_directory` and `unlink`.
- Added public apply regressions for root-path substitution after the root FD is pinned and closure of every directory/lock FD after an injected failure.
- Removed all pathname-based transaction helper implementations and migrated orphan-cleanup/lock-contention tests to pinned filesystem contexts; legacy-path tripwires use `create=True`.
- Updated fixture directory modes to explicitly satisfy the private state-directory policy.

## Next implementation order

1. Keep the exact code/test HEAD and its CI evidence attached to the workstream report; any subsequent code change must rerun both workflows.
2. Continue the broader server-deployment refactor outside the GeoIP transaction lifecycle, keeping this branch isolated and unmerged until its parent/base decision is made.

## Safety constraints

- No Xray activation, GeoSite/Client Whitelist changes, management action/menu/CLI wiring, Panel mutation or production host access.
- Do not merge any PR.
- Do not weaken or remove existing fault tests.
- Never mix pathname and descriptor-relative I/O after pinned context setup.
- A failed/uncertain publication or rollback must preserve journal/backups/stages and report recovery required.
- COMMITTED cleanup failure must not roll back a verified commit.
- [x] Run targeted GeoIP tests, full Fast/static, Integration/filesystem and Remnawave migration/API fixtures on exact code/test HEAD `e7ae040635843b688d41a8f7fcb454209912a5ba`.


## Integration update — PR #30 merged into the working branch (2026-12-17)

The implementation checkpoint above described PR #30 as open at its then-current source HEAD. That PR has since been CLOSED / MERGED into base branch feature/mtproxyl-haproxy-nginx-inspector on 2026-12-16. The merged implementation is present in exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf.

The final branch includes later fixes and regressions beyond the feature PR's original e7ae040635843b688d41a8f7fcb454209912a5ba code/test HEAD. Both public GeoIP entry points now use the descriptor-relative transaction lifecycle; old pathname helper implementations are removed.

Exact integrated branch CI:
- Push Fast/static + Integration/filesystem: PASS, run [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104).
- PR Fast/static + Integration/filesystem: PASS, run [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529).
- Migration/API fixtures: PASS, run [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

PR #18 remains open, Draft and unmerged. The GeoIP branch merge did not authorize runtime activation or production changes.
