# Dependency and persistence rules

Describes what is implemented and enforced today.

## Dependency rules (`tests/architecture-rules.py`)

1. Module-level imports in `lib/` are acyclic.
2. Cycles hidden in function bodies are limited to the listed edges between
   `client_protection`, `client_whitelist_actions`,
   `client_whitelist_lifecycle`, `whitelist.api` and `protection_manager`.
3. `durable_fs` imports only the standard library.
4. Only the listed adapter modules import `urllib.request` or `http`. Panel requests go
   through `remnawave_api`; each caller keeps its own token.

The allowlists only record current state. Fixing an entry means removing it.
The publisher rule sees `os.replace`, `os.rename` and `os.link` in plain
functions only, not `Path.replace`, `shutil.move` or module-level code.

## Durable publication (`lib/durable_fs.py`)

`replace_bytes` and `create_bytes` stage in the target directory, fsync the
file, rename (or link without overwriting), then fsync the directory. Callers
own path validation, locking, schema and error types.

`ensure_directory` creates missing directories and syncs each new entry into
its parent. It also syncs the deepest directory that already existed, because an
interrupted or concurrent creator may not have done so. Every open or `fsync`
error propagates, permission errors included: success means no required sync was
skipped. It does not set or check permissions on existing directories, and it
follows symlinked ancestors.
`publish_directory` syncs every file and directory of a finished tree, renames
it into place, then syncs the target and source parents. The updater publishes
its pending source candidate this way.

If the final directory fsync fails, `OSError` is raised although the new content
is already visible. Callers must not read the error as "nothing changed".

Used by: Subscription Settings backups, HAProxy/Xray inbound state and backups,
Server Guard selector and backups, Panel API state, staged provider config,
`services.env`, the RemnaNode Compose secret and the pending source candidate.

## Specialized writers that stay separate

Client Whitelist state and sidecar (`whitelist/api.py`), DLC publication
transaction, updater (`source_auto_update.atomic`), provider transaction,
Extended+ journal, ownership ledger, nftables, Backup/Restore. They add pinned
parent inodes, compare-and-exchange or journalled recovery.

## Failure behavior of the callers

- HAProxy/Xray inbound: a `PENDING` record that cannot be made durable is
  withdrawn and no `PATCH` is sent. If withdrawing also fails, `PENDING` may
  remain and the error says to check the state file. After a `PATCH` was sent,
  `PENDING` stays unless the result is verified and recorded.
- HAProxy guard flags: a failed enable restores the previous flags. A failed
  disable does not restore them. A restore that leaves changed flags behind
  names the backup in its error.

## Known limitations

- If the state write after a verified `PATCH` fails, the Panel is changed but
  the local record may still read `PENDING`; `apply` then finds an untracked
  inbound and `remove` finds no `ACTIVE` record, so recovery is manual.
- Power loss while preparing a source candidate can leave a
  `.routing-refresh-*` directory under the state directory. It is never read as
  a candidate.
- Removal of a promoted candidate (`shutil.rmtree`) is not synced. A leftover or
  partial `pending/source-update` is rejected by bundle verification but blocks
  the next update until an operator removes it.
- `ensure_directory` cleanup after a failed parent `fsync` can race with a concurrent caller that already synchronized and returned success. The cleanup may remove the now-empty directory; that caller's next write then fails with `ENOENT` (fail closed). Retaining the cleanup is deliberate: a later successful `fsync` does not prove that the earlier failed directory entry became durable.
- Retrying `ensure_directory` for an already-existing directory after an `fsync` failure does not prove durability of the earlier failed sync; it only reports the outcome of the retry.
- `ensure_directory` does not sync ancestors above the deepest existing one. A
  tree created without syncing (`mkdir -p`, `Path.mkdir(parents=True)`) may
  still have unsynced higher entries. For a symlinked anchor it syncs the parent
  of the link, not of the link target.
- `publish_directory` replaces an existing empty target directory, and publishes
  the link itself if `source` is a symlink. Callers pass a real private
  directory.
- `generation_source`, `domain_sources`, `geoip_provider`,
  `configuration.writer` and `warp_masque` keep equivalent local writers.
- Durability is tested by syscall ordering, not by real power loss.
- Panel `GET`, compare, `PATCH`, read-back is not compare-and-swap (F-05).
