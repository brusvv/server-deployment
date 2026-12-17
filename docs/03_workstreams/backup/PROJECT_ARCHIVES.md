# Project filesystem archives

## Scope and directories

The project archive is a filesystem archive of configured application/configuration paths. It is not a full VPS, database or Docker-volume backup.

- BACKUP_DIR — destination for newly created project archives.
- BACKUP_SOURCE_DIR — directory scanned by the list operation; defaults to BACKUP_DIR.
- STATE_DIR — private state directory for the backup-create operation journal and reconciliation metadata.

The builder collects configured Remnawave, MTProxyL/HAProxy and repository configuration paths. Nested paths are deduplicated. Archives are created with restricted permissions and unique names.

## Available entrypoints

The Backups TUI exposes Create and List:

- Create calls the TUI-only mutating action backup.create through the shared management dispatcher.
- List calls the read-only backup.list action.

Maintenance commands:

    sudo ./install.sh backup create
    sudo ./install.sh backup list
    sudo ./install.sh backup validate /path/to/archive.tar.gz

The command install.sh backup create remains a separate backend entrypoint, not a manage.sh CLI command. Its backend independently enforces root and explicit confirmation through a real /dev/tty. There is no manage.sh backup create route.

The read-only management CLI also supports:

    sudo ./manage.sh backup list

## Backup creation safety

The create operation presents a plan containing the destination, included source roots, exclusions and plan digest. It requires explicit y/yes confirmation on /dev/tty; confirmation is not bypassed by SD_ASSUME_YES.

After confirmation, the backend recomputes the plan and rejects stale state before staging. It validates configured paths, prepares private state, takes an exclusive lock, reconciles unfinished operations, stages the archive in the destination filesystem, validates archive members, publishes without overwriting an existing archive, and verifies the final path using SHA-256 plus the archive validator.

The private append-only JSONL journal records the operation lifecycle and supports conservative recovery after interruption. Recovery removes only a registered unpublished staging artifact. A published archive is revalidated by its final path and digest; ambiguous results are preserved rather than deleted.

Fault-injection/concurrency coverage includes tar failure, validator failure, publication collision, process interruption before publication, interruption immediately after publication and concurrent creation.

## Validation and restore

Archive validation rejects traversal, absolute/out-of-scope paths, duplicate entries, unsafe symlinks/hardlinks, special files, privileged permission bits and unsafe existing destination symlinks. Resource ceilings are documented in BACKUP_OPERATIONS.md.

**Restore is disabled.** The install.sh backup restore entrypoint validates the archive and then exits without modifying destination files. It does not extract the archive, create a pre-restore copy or restart services. Do not rely on older descriptions of a partially transactional extract sequence.

Restore does not currently restore Docker volumes/databases, restart services, restore provider firewall state or verify application health. A future restore workflow needs a separate staged, no-follow, journaled and rollback-capable design; the backup-create journal is not a restore journal.

## Database backup is separate

This feature does not create/restore PostgreSQL dumps. PostgreSQL and Valkey data in Docker named volumes are excluded. Do not pass project tar archives to pg_restore or treat a PostgreSQL dump as a project archive.

## Safety

Never auto-delete old backups. Keep an off-server/provider snapshot for critical data. Perform restore drills only after a dedicated restore implementation exists, on disposable VMs.
