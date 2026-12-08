# Branch audit — documentation baseline 2026-12-03

## Refs at audit time
- `feature/remnawave-cascade-bridge`: `455ec8058e3890008e9aaeb0d56040c552b1a10d`.
- `feature/remnawave-user-migration`: `ef586b1afbb64c78a2085c9c330c125f65849e51`.
- `feature/remnawave-fingerprint-hardening`: `8f42937b75534109db790ac8cad50553035adf22`.
- `feature/backup-restore-integration`: `8701b8c0fdc3278863834f1184bf4d8b8bd9c215`.

The user-migration branch is based on the earlier cascade branch and diverges from the later backup-integrated branch. It contains migration code absent in backup integration. Backup integration contains later installer hardening and archive-safety code absent in user migration.

## Discrepancies
- README on user-migration branch still names the cascade branch and duplicates the migration feature bullet.
- Validation plan is present in fingerprint/backup branches but absent from user-migration.
- Backup-integrated README documents archive operations more fully.
- User-migration documentation correctly states related counters/HWID/node/subscription histories are not transferred.
- Project archive is `.tar.gz`; it is not a PostgreSQL dump and excludes Docker volumes.
- Documentation convergence does not mean source-code integration.

## Selective integration
Before importing user migration:
1. Compare exact source files and dependencies.
2. Port only required changes.
3. Add tests for target branch backup/installer contracts.
4. Update module index after integration.
5. Run CI and disposable Panel/API test.
6. Keep related-data transfer unimplemented until remapping, transactions, conflict handling and backup are designed.


## Current audit update — 2026-12-04

The documentation branch has continued to receive audit-only commits since the original 2026-12-03 snapshot; use the live `docs/structured-documentation` ref for its current HEAD. The repository still has 15 refs.

The detailed source-by-source findings, ancestry comparisons, CI evidence and integration recommendations are maintained in [DOCUMENTATION_AUDIT.md](DOCUMENTATION_AUDIT.md). The consolidation sequence and phase status are maintained in [BRANCH_CONSOLIDATION_PLAN.md](BRANCH_CONSOLIDATION_PLAN.md).

Summary:
- `docs/structured-documentation` is a direct descendant of `feature/backup-restore-integration`, 69 commits ahead / 0 behind. The diff adds documentation and updates the root README; it does not change source or tests.
- 40 Markdown files were checked for relative links; none were broken. 50 of 52 indexed source paths exist in the baseline; the two migration-only paths are explicitly identified as external to it.
- WARP contains functional improvements worth selectively porting, but its branch is 88 commits behind the current baseline and should not be merged wholesale.
- The four Backup/Restore fix refs should not be merged; the current baseline already contains their bootstrap work and has stronger backup management/extraction safeguards.
- User migration remains a separate feature pending dedicated API/schema tests and disposable Panel acceptance.
- The two commits unique to `main` have equivalent bootstrap behavior in the current baseline; do not merge old `main` into the feature line.
- No branches have been merged, force-pushed, closed or deleted. The docs branch CI has not yet been confirmed for its current HEAD.
