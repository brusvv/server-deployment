# Remnawave user migration

The API-based account migration is integrated in the current branch.

**Current TUI entrypoint:** Manage server → Data Transfer → Migrate Remnawave users.

**Target navigation direction:** Remnawave → Пользователи → Migrate users. This is the agreed working menu structure; it has not yet been implemented in the TUI.

Implementation: modules/09-remnawave-user-migration.sh and
lib/remnawave-users.sh. Fixture tests:
tests/remnawave-user-migration-api.py.

A read-only related-data audit is also available in the same management area. It checks user-to-Remnawave-node matching and related-table aggregates, but does not mutate the target.

This is intentionally separate from project filesystem archives and from
Remnawave PostgreSQL backups. See [status and limitations](USER_MIGRATION_STATUS.md)
and [operator guide](../../remnawave-user-migration.md).

Live acceptance remains **BLOCKED / NOT RUN** until isolated source and target Panels are available. Follow the [Remnawave User Migration live acceptance runbook](../../remnawave-user-migration-live-acceptance.md); mock fixtures do not replace the live gates.
