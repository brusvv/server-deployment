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
