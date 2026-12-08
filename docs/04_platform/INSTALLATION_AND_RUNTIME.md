# Installation and runtime entry points

## Profiles
See [profile sequence and boundaries](../03_workstreams/remnawave/INSTALLATION_PROFILES.md).

## Backup commands
```bash
sudo ./install.sh backup create
sudo ./install.sh backup list
sudo ./install.sh backup validate /path/to/archive.tar.gz
sudo ./install.sh backup restore /path/to/archive.tar.gz
```
Use the actual checkout path and `sudo ./manage.sh` for interactive management.

## Stage execution
Use stage names shown by current `./install.sh --help` and profile arrays. Do not copy stage lists from older branches without comparing dispatcher and profile definitions.

## Safety
Check-only/dry-run must remain non-mutating. Required/optional stage semantics are described in the architecture document. Never run mutating failure injection or restore against production.
