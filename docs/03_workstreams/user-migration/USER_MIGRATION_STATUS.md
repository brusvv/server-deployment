# Remnawave user migration — integrated status

## Integrated API path

The API-based users migration from `feature/remnawave-user-migration` is now
available in this branch.

- Exports user account fields from the source Panel's PostgreSQL database.
- Imports through the target Panel HTTPS API; never writes directly to the
  target database.
- Maps existing target Internal Squads by exact name.
- Performs source validation, duplicate checks, target conflict detection and
  exact reconciliation before Apply.
- Dry-run performs no POST and creates no journal.
- Apply requires a typed `yes` confirmation.
- The private temporary curl config is mode 0600 and deleted on exit.
- A per-target JSONL journal is stored under
  `/var/lib/server-deployment/migrations` (0700 directory / 0600 file).
- Partial Apply is recoverable: created records remain, failures are journaled,
  and a subsequent run reconciles exact matches while refusing mismatches.

## Not transferred

The integrated API path does **not** copy:

- `user_traffic` counters;
- `user_meta` rows;
- `hwid_user_devices` fingerprints/device history;
- node usage or subscription request history;
- External Squad definitions or source node IDs.

These are deliberately excluded from the API import. A future SQL Users-only
archive backend may cover counters, metadata and HWID devices, inspired by
`brusvv/server-manager-1` branch `feat/users-only-backup-restore`, but only
after capturing a versioned source/target schema fingerprint, validating
foreign keys, defining additive/merge policy and testing ID remapping in a
disposable PostgreSQL fixture. It must remain distinct from the project
`.tar.gz` filesystem archive and from a full Panel/stack restore.

## Safety boundary

The read-only related-data audit from the source branch is included as a separate CLI action. Do not copy DB rows or numeric IDs directly. HWID,
request history and network metadata require explicit operator awareness.
The current CLI tests use deterministic API/Docker fixtures. They do not prove
live compatibility with the deployed Remnawave Panel version.

## Current fault-injection status — 2026-12-27

The consolidated PR #84 candidate now carries the Remnawave Apply safeguards and fixture coverage from the migration workstream:

- A persistent per-target `flock` serializes Apply; the lock is held for the complete operation and is released by the kernel on process exit/SIGKILL.
- Target reconciliation is repeated after lock acquisition, before journal creation and before any CreateUser POST. A stale pre-confirmation snapshot is not reused.
- Existing JSONL journal records are validated before append. A missing final newline, empty record or malformed JSON object fails closed without truncating or rewriting the journal.
- Each `CREATED` and `RECONCILED` journal append is followed by `sync -d`. Failure to confirm durability stops further creation; if the remote user may already exist, the next run must reconcile rather than blindly POST again.
- HTTP transport failure is recorded as `AMBIGUOUS` and stops the batch. A 2xx response without a usable ID is recorded as `CREATED_UNMAPPED` and also stops the batch.
- The fixture suite covers lock contention, two-process concurrency, lock-owner SIGKILL/restart, stale preflight, lost POST response, malformed 2xx responses, journal append/fsync failure, short writes and malformed JSONL tails.

**Evidence boundary:** the full fixture suite passed in PR #84 Push run `52037031466` on source/test HEAD `281fde3bed0df3a264aed8615de8eba377791f0e` (Fast/static and Integration/filesystem SUCCESS). Later changes to the branch are documentation/status-only. Earlier successful runs on `feature/remnawave-user-migration` remain historical evidence for that source branch, not the basis for this result. Live Remnawave Panel acceptance and production migration remain NOT RUN. The `sync -d` durability check assumes GNU coreutils on the Ubuntu/Debian target.
