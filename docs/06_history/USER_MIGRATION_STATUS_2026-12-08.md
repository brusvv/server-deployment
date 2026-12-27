> **Historical archive notice:** Imported from `feature/remnawave-user-migration` during branch consolidation on 2026-12-27. This document preserves provenance and historical evidence only. It is not a statement of current implementation, CI, review, or runtime acceptance. Verify current source and exact-head evidence before relying on any procedure.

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

## Fault-injection follow-up

The fault-injection plan is tracked in [USER_MIGRATION_FAULT_INJECTION_PLAN.md](USER_MIGRATION_FAULT_INJECTION_PLAN.md). Its MIG-FI-01 through MIG-FI-07 matrix is **not yet implemented**. The current passing API fixtures are baseline coverage only and must not be interpreted as proof of concurrency safety, lost-response recovery, malformed-2xx handling or journal-write fault recovery.
