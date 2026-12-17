# Backup operations

Project filesystem archives are managed by modules/07-backup.sh. Backup creation is available through the Backups TUI and through a separate install.sh maintenance command.

## Archive validation resource ceilings

The archive validator enforces the following limits: 1 GiB compressed archive size, 20,000 members, 1 GiB per regular file, 4 GiB total uncompressed regular-file size, and 4,096 UTF-8 bytes per member path. These limits reduce archive-bomb and pathological-metadata risk; they do not make extraction safe by themselves.

## Configuration

- BACKUP_DIR — output directory for new project archives.
- BACKUP_SOURCE_DIR — directory scanned by list; defaults to BACKUP_DIR.
- STATE_DIR — private state directory for backup-create operation journal/reconciliation.

## Format and scope

The module creates .tar.gz filesystem archives for configured application/configuration paths. These are not PostgreSQL SQL dumps or PostgreSQL custom-format backups.

The archives do not include PostgreSQL/Valkey database data in Docker volumes, the full VPS disk, provider firewall state or a full system snapshot. Maintain an independent provider/off-server backup.

## Create workflow

Available entrypoints:

- Management TUI: Backups → Create. This invokes the mutating TUI-only action backup.create through the allow-listed management dispatcher.
- Maintenance command: sudo ./install.sh backup create. This remains a separate direct command path to modules/07-backup.sh and is not a manage.sh CLI route.
- There is no manage.sh backup create command.

The backend independently enforces root and explicit confirmation through a real /dev/tty. The plan includes destination, source roots, exclusions and a digest. After approval, the backend revalidates the plan, takes an exclusive lock, prepares private state and reconciles prior unfinished operations.

The create path uses same-filesystem staging, a private append-only JSONL journal, archive validation, no-overwrite publication, SHA-256 verification through the final path and final archive validation. Confirmation cannot be bypassed with SD_ASSUME_YES. Fault-injection/concurrency tests cover tar and validator failure, publication collision, interruption before publication, interruption after publication but before its journal event, and a competing creator.

This backup-specific journal is not a generic management journal and does not prove that other mutating actions are safe to migrate.

## Commands

Supported maintenance commands:

    sudo ./install.sh backup create
    sudo ./install.sh backup list
    sudo ./install.sh backup validate /path/to/archive.tar.gz

Read-only management CLI listing:

    sudo ./manage.sh backup list

The install.sh backup restore command still exists as a fail-closed compatibility entrypoint: it validates the archive, then exits without writing destination files. Restore must not be treated as available.

## Restore gate

Restore remains disabled until its own workflow implements and tests:

- private staging and safe destination resolution;
- no-follow filesystem application and symlink/race protection at the write boundary;
- a restore-specific durable operation journal and interruption/reconciliation behavior;
- verified pre-restore safety copy;
- explicit approval after a complete impact plan;
- post-restore validation and bounded rollback/recovery;
- fault injection for every write, failure and interruption boundary.

The backup-create journal is not sufficient for restore. Do not re-enable direct tar extraction or imply whole-filesystem atomicity.

## Safety boundary

- Validation checks archive structure/path safety, not application/database compatibility.
- Restore does not currently write any destination file.
- Old archives are not automatically cleaned.
- Maintain provider/off-server backups and test recovery only after a dedicated restore implementation exists, on disposable systems.

## Remnawave users-only migration

A separate API-based account migration is available in the current TUI under Data Transfer. The agreed target navigation is Remnawave → Пользователи; that target menu move has not yet been implemented.

This is not a project archive or database restore. The API path exports account fields from the local source Panel and creates missing users through the target Panel HTTPS API. It maps Internal Squads by exact name, never overwrites an existing target record, requires Dry-run and typed Apply, and records partial results in a private journal.

Traffic counters, user metadata, HWID device records and node/subscription history are not transferred by this API path. Do not use the project .tar.gz archive to transfer PostgreSQL data. A SQL Users-only archive backend is a separate future increment and requires versioned schema/foreign-key fixtures.
