# User migration — branch status

## Source branch
- Ref: `feature/remnawave-user-migration`
- Audited HEAD: `ef586b1afbb64c78a2085c9c330c125f65849e51`
- Files: `modules/09-remnawave-user-migration.sh`, `lib/remnawave-users.sh`, `docs/remnawave-user-migration.md`.

## Implemented in that branch
- API-based user account import from an existing source Panel to an existing target Panel.
- HTTPS target API; token hidden from interactive input and passed via temporary curl config.
- Export and validation before first POST.
- Exact-name mapping for Internal Squads.
- Conservative reconciliation: existing records skip only when all sent CreateUser fields match; mismatches abort rather than overwrite.
- Dry-run does not POST or create journal.
- Apply requires typed confirmation and writes restrictive JSONL journal.
- Related-data audit is read-only; it checks users, nodes, traffic, HWID and history table references and does not output raw IP/HWID values.

## Not implemented in source branch
- Copy/merge of `user_traffic` counters.
- HWID device history transfer.
- `nodes_user_usage_history` transfer.
- Subscription request history transfer.
- Automatic remapping of source user IDs and node IDs in related tables.
- Target-side conflict detection for all related rows prior to migration.
- PostgreSQL backup management specifically for history migration.
- Full target/restore workflow tied to a migration transaction.

## Safety constraints
The read-only audit is not authorization to write. Direct table copy without remapping IDs is unsafe. A future related-data migration must define ID mapping, merge policy for counters, conflict strategy, transaction boundaries, backup/restore plan and row-count/aggregate validation. HWID and request history include device/network metadata and require explicit operator awareness before transfer.

This document records another branch's source behavior; it is not evidence that those features are available in this branch.
