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
