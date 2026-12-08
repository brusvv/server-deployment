# Remnawave user migration

The API-based account migration is integrated in the current branch.

Entry point: **Manage server → Data Transfer & Migration → Migrate Remnawave users**.

Implementation: `modules/09-remnawave-user-migration.sh` and
`lib/remnawave-users.sh`. Fixture tests:
`tests/remnawave-user-migration-api.py`.

A read-only related-data audit is also available in the same CLI. It checks user/node matching and related-table aggregates, but does not mutate the target.

This is intentionally separate from project filesystem archives and from
Remnawave PostgreSQL backups. See [status and limitations](USER_MIGRATION_STATUS.md)
and [operator guide](../../remnawave-user-migration.md). The remaining fault-injection work is tracked in [the fault-injection plan](../../06_history/USER_MIGRATION_FAULT_INJECTION_PLAN.md).
