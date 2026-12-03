# Project filesystem archives

## Directories

- `BACKUP_DIR` — target for newly created project archives and pre-restore safety copies.
- `BACKUP_SOURCE_DIR` — browse/list source; defaults to `BACKUP_DIR`.

## CLI

```bash
sudo ./install.sh backup create
sudo ./install.sh backup list
sudo ./install.sh backup validate /path/to/archive.tar.gz
sudo ./install.sh backup restore /path/to/archive.tar.gz
```

Interactive management is available via `sudo ./manage.sh`.

## What is archived

The archive builder collects the configured Remnawave, MTProxyL/HAProxy and repository config paths. It deduplicates nested paths, creates unique timestamped archives and restricts permissions.

## Validation and restore

Before restore, the archive validator rejects traversal, absolute/out-of-scope paths, duplicate entries, unsafe symlinks/hardlinks, special files, privileged permission bits and unsafe existing destination symlinks.

Restore:
1. Copies the selected archive to a protected temporary file.
2. Validates the copied archive against the allowed restore roots.
3. Requires explicit confirmation.
4. Creates a pre-restore safety archive.
5. Extracts files without restoring archived ownership or privileged mode bits.

Restore does not restore Docker volumes/databases, restart services, restore provider firewall state or verify application health. Failure may leave a partially restored filesystem; preserve the pre-restore copy for recovery.

## Database backup is separate

This feature does not create/restore PostgreSQL dumps. PostgreSQL and Valkey data in Docker named volumes are excluded. Do not pass project tar archives to `pg_restore` or treat a PostgreSQL dump as a project archive.

## Safety

Never auto-delete old backups. Keep an off-server/provider snapshot for critical data. Do restore drills on disposable VMs.
