# P0 lifecycle safety: implementation batch plan

**Baseline:** `c5c0fc580fc78c82b4b6386fec4ef601cd96fabb`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Status:** implementation plan only; no runtime behavior changed in this audit pass.

## Findings confirmed on current HEAD

### AUD-001 — Uninstall continues after service stop failure
`modules/09-uninstall-components.sh` currently downgrades `systemctl disable --now` errors to warnings and proceeds to remove unit files and component directories. Required behavior: stop/disable must be successful, `systemctl is-active` must confirm inactivity, and any uncertainty blocks deletion.

### AUD-002 — Docker cleanup lacks per-resource exclusive ownership proof
The current Compose operation uses `down --rmi all --volumes --remove-orphans`. Compose project membership alone does not establish that an image tag or volume is exclusively owned. Required behavior: separate component removal from data destruction; preserve volumes and images by default; inspect labels and all references before any optional deletion. Never globally prune.

### AUD-007 / AUD-009 / AUD-011 — Restore is not transaction-safe
`modules/07-backup.sh` copies an archive to a temporary file, validates it and then extracts directly into `/`. The validation checks paths and symlinks before extraction but does not pin destination directories against replacement. `lib/backup_archive.py` performs lexical symlink target checks and can accept a link whose target traverses an already existing symlink to an outside path.

## Implementation batches

### Batch A — Make uninstall fail closed
1. Replace warning-only service stop handling with a blocking failure.
2. Confirm inactive state after stop; inability to inspect state is a blocker.
3. Do not remove any unit file or managed path until all services relevant to that path are confirmed inactive.
4. Split Docker teardown from filesystem component removal.
5. Default to preserving named volumes and images; destructive data purge is a separately scoped workflow.
6. Verify container, network and volume ownership via Compose project labels and exact resource IDs. Check shared image references before removing any image.
7. Add mocked-systemctl and fake-Docker tests for stop failure, active-after-stop, unknown state, shared image, foreign volume/network and partial Docker command failure.
8. Update `tests/uninstall-contracts.py`: it must assert safe semantics rather than assert the current destructive command exists.

### Batch B — Harden archive validation
1. Reject archive symlink members initially unless there is a concrete compatibility requirement to preserve them.
2. If symlinks remain supported, resolve targets with no-follow component walking against the destination filesystem; reject links traversing existing symlinks and all dangling/ambiguous targets.
3. Add fixtures for existing in-root symlink -> outside root, nested symlink chains, dangling targets and path collisions.

### Batch C — Stage and apply restore safely
1. Extract only into a private, root-owned staging directory on the same filesystem as the target roots.
2. Validate the staged tree, including file types, modes, links, ownership policy and allowed roots.
3. Verify a pre-restore backup exists and passes archive validation before apply.
4. Apply via a dedicated path-safe helper using directory file descriptors and no-follow operations; do not call `tar -xzf ... -C /`.
5. Journal each applied path and retain a deterministic recovery/rollback path. If full transaction guarantees are impossible, report the partial semantics and block default restore.
6. Add failure injection after each apply boundary, destination replacement/symlink race tests and interruption tests.

## Exit gates
- Failed service stop leaves all associated files and directories untouched.
- No image, volume or network is deleted without exact verified ownership and explicit scope.
- Malicious archive fixtures cannot write outside configured roots.
- Mid-restore failure either rolls back deterministically or leaves a durable recovery journal and blocks further writes.
- Full Fast/static and Integration/filesystem CI pass on the exact resulting HEAD.
- No production VPS is used for these tests; runtime acceptance is only on a disposable VM.

## Non-goals of this batch
- No JSON runtime-consumer migration.
- No external HAProxy provider implementation.
- No menu redesign.
- No production VPS changes.
