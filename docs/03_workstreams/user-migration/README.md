# Remnawave user migration

The API-based account migration is integrated in the current branch.

Entry point: **Manage server → Data Transfer & Migration → Migrate Remnawave users**.

Implementation: `modules/09-remnawave-user-migration.sh` and
`lib/remnawave-users.sh`. Fixture tests:
`tests/remnawave-user-migration-api.py`.

This is intentionally separate from project filesystem archives and from
Remnawave PostgreSQL backups. See [status and limitations](USER_MIGRATION_STATUS.md)
and [operator guide](../../remnawave-user-migration.md).
