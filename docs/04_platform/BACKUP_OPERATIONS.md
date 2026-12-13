# Backup operations

Project archives are managed by `modules/07-backup.sh`.


## Archive validation resource ceilings

Before any privileged restore path can be considered, archive validation enforces these ceilings: 1 GiB compressed archive size, 20,000 members, 1 GiB per regular file, 4 GiB total uncompressed regular-file size, and 4,096 UTF-8 bytes per member path. These limits reduce archive-bomb and pathological-metadata risk; they do not make extraction safe by themselves. Restore remains disabled until private staging, no-follow filesystem operations, durable journaling, rollback, and fault-injection coverage are complete.

## Configuration
- `BACKUP_DIR` — output for new project archives and pre-restore safety copies.
- `BACKUP_SOURCE_DIR` — directory scanned by list; defaults to `BACKUP_DIR`.

## Format
The current module creates `.tar.gz` filesystem archives for configured paths. These are not PostgreSQL SQL dumps or PostgreSQL custom-format backups.

## Commands

```bash
sudo ./install.sh backup create
sudo ./install.sh backup list
sudo ./install.sh backup validate /path/to/archive.tar.gz
```

The `restore` command is deliberately fail-closed and currently unavailable. It validates the selected archive and exits without modifying destination files.

## Safety boundary

- Validation checks archive structure/path safety, not application or database compatibility.
- Restore remains disabled until private staging, no-follow application, a durable operation journal, rollback and fault-injection tests are complete.
- The previous direct extraction approach was not transaction-safe; do not re-enable it as a shortcut.
- Docker named volumes, PostgreSQL and Valkey are not included.
- Old archives are not automatically cleaned.
- Maintain provider/off-server backups and test recovery on disposable systems.

## Remnawave users-only migration

A separate API-based account migration is available from the management menu:
**Data Transfer & Migration → Migrate Remnawave users**.

This is not a project archive or a database restore. It exports account fields
from the local source Panel and creates missing users through the target Panel
HTTPS API. It maps Internal Squads by exact name, never overwrites an existing
target record, requires Dry-run and typed Apply, and records partial results in
a private journal.

Traffic counters, user metadata, HWID device records and node/subscription
history are not transferred by this API path. Do not use the project `.tar.gz`
archive to transfer PostgreSQL data. A SQL Users-only archive backend is a
separate future increment and requires versioned schema/foreign-key fixtures.
