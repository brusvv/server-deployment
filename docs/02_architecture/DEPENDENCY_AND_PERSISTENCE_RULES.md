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

If the final directory fsync fails, `OSError` is raised although the new content
is already visible. Callers must not read the error as "nothing changed".

Used by: Subscription Settings backups, HAProxy/Xray inbound state and backups,
Server Guard selector and backups, Panel API state, staged provider config,
`services.env` and the RemnaNode Compose secret.

## Specialized writers that stay separate

Client Whitelist state and sidecar (`whitelist/api.py`), DLC publication
transaction, updater (`source_auto_update.atomic`), provider transaction,
Extended+ journal, ownership ledger, nftables, Backup/Restore. They add pinned
parent inodes, compare-and-exchange or journalled recovery.

## Known limitations

- If the directory fsync fails while the inbound manager writes its `PENDING`
  state, no `PATCH` is sent but `PENDING` stays, as after a crash at that point.
- A newly created parent directory is not itself fsynced into its parent.
- The updater's pending-candidate directory rename is not fsynced.
- `generation_source`, `domain_sources`, `geoip_provider`,
  `configuration.writer` and `warp_masque` keep equivalent local writers.
- Durability is tested by syscall ordering, not by real power loss.
- Panel `GET`, compare, `PATCH`, read-back is not compare-and-swap (F-05).
