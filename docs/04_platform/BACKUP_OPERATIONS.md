# Backup operations

Project archives are managed by `modules/07-backup.sh`.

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
sudo ./install.sh backup restore /path/to/archive.tar.gz
```

## Limits
- Validation checks archive structure/path safety, not application or database compatibility.
- Restore is explicit and may overwrite files under configured roots.
- Docker named volumes, PostgreSQL and Valkey are not restored.
- A failed extraction may leave a partially restored filesystem; preserve the pre-restore archive.
- Old archives are not automatically cleaned.
- Maintain provider/off-server backups and test restore on disposable systems.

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
