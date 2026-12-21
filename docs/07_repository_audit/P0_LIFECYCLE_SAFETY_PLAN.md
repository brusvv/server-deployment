# P0 lifecycle safety: implementation batch plan

**Baseline:** `c5c0fc580fc78c82b4b6386fec4ef601cd96fabb`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Implementation checkpoint:** `f497961d7df2d8b6f65149fabaa7bdada04f5572`  
**Status at source checkpoint `f61fa08107d8d865b66ab2ea0a8abd8fa034ab2d`:** Batch A is implemented as read-only fail-closed discovery; Batch B archive validation is implemented; Batch C staged transactional restore is not implemented. Component removal and restore remain disabled. No production VPS validation has been performed.

## Findings and current disposition

### AUD-001 — Uninstall must fail closed when ownership and service state cannot be proven

**Status: ownership risk mitigated by disabling component removal; full ownership implementation pending.**

The previous stop-state checks were insufficient: service names, configured paths and Compose file locations are discovery signals, not proof of ownership. The component-removal entrypoint now displays the discovered inventory and exits before confirmation or any mutation. It does not stop systemd units, run Compose down, remove unit files or delete component/state paths.

This intentionally makes component removal unavailable until the ownership ledger, resource-creation records and explicit adoption workflow exist. The old destructive implementation remains unreachable behind the fail-closed guard and must not be re-enabled by removing the guard alone.

The separate self-removal action is unchanged.

### AUD-002 — Docker cleanup must not destroy resources without exclusive ownership proof

**Status: component cleanup is disabled before any side effect; full ownership-aware cleanup deferred.**

At the current source checkpoint, `modules/09-uninstall-components.sh` inventories Compose files, service units and paths, labels the paths as not authorized for removal, then exits before confirmation or mutation. It does not execute `docker compose down`, stop systemd units or delete files. No optional Docker cleanup is implemented. Do not describe the current behavior as a conservative Compose teardown: it is read-only and fail-closed.

### AUD-007 / AUD-009 / AUD-011 — Backup/restore must resist malicious archives and partial application

**Status: partially mitigated; restore is not yet transaction-safe.**

Batch B changes in `lib/backup_archive.py`:

- Reject symbolic links, hard links, FIFO/device/other unsupported archive entries.
- Reject special permission bits, absolute/empty/traversal paths and duplicate entries.
- Reject regular-file ancestor collisions.
- Check existing destination path components with `lstat`, refusing symlink traversal and non-directory parents.
- Validate a newly created archive before publishing it, so the backup workflow does not knowingly publish archives that its own validator rejects.

The symlink policy is intentionally conservative. Existing backups containing symlink members are rejected; regenerate them from a source tree that does not contain symlinks. Existing symlinks anywhere along the checked destination path can also make validation fail closed.

**Critical limitation and mitigation:** direct extraction with `tar -xzf ... -C /` was removed from the active restore path. `restore_backup` now validates the selected archive and then fails closed with an explicit message; it performs no destination writes, does not create a pre-restore archive and does not create a temporary copy. Restore is intentionally unavailable until Batch C provides a staged, no-follow, journaled apply/rollback implementation. This is a temporary reduction in functionality, not a completed restore solution.

## Implementation batches

### Batch A — Fail-closed uninstall

**Temporary mitigation implemented; ownership-aware removal remains blocked.**

1. Component removal reports discovered resources, then exits before confirmation or side effects.
2. No discovered service is stopped and no Compose project or configured path is deleted.
3. The separate self-removal workflow remains independent.
4. PTY acceptance asserts that unknown resources remain untouched and no mocked systemctl/Docker mutation occurs.

### Batch B — Archive validation

**Implemented at the current checkpoint; CI passed on exact HEAD.**

1. Reject archive symlink members rather than attempting to preserve them.
2. Reject hardlinks and unsupported special entry types.
3. Reject unsafe paths, duplicates, permission special bits and file/directory collisions.
4. Inspect existing destination components without intentionally following symlinks.
5. Validate generated archives before publishing them.
6. Cover malicious archive and symlink fixtures in the regression suite.

### Batch C — Stage and apply restore safely

**Not implemented. Restore remains disabled until this batch is complete.**

1. Extract only into a private, root-owned staging directory with restrictive permissions. Do not extract an untrusted archive directly into `/`.
2. Validate the staged tree independently of the archive metadata: expected roots, file types, modes, ownership policy, path collisions and total resource limits.
3. Verify that a pre-restore backup exists, is readable, passes the same archive validation and is stored outside every target tree.
4. Apply staged content using a dedicated path-safe helper based on directory file descriptors and no-follow operations (for example `openat`/ `renameat` with `O_NOFOLLOW`); do not rely on a prior pathname check followed by ordinary path-based writes.
5. Define replacement semantics for files, directories, existing symlinks, permissions and absent paths. Never recursively follow a destination symlink.
6. Journal each replacement before mutation, including the original state needed for rollback. Persist and fsync journal updates so process termination does not erase recovery state.
7. On failure, roll back completed operations in reverse order. If rollback cannot be proven complete, stop further writes and leave a durable recovery journal with an explicit manual-recovery instruction.
8. Add fault injection before and after each apply/rename/journal boundary, including simulated process interruption, symlink replacement races, pre-existing files/directories and rollback failure.
9. Do not claim whole-filesystem atomicity. If a safe bounded transaction cannot be implemented for the configured roots, disable restore by default rather than retaining direct extraction.
10. Keep Docker volumes, database data, certificates, firewall state and full-disk restore explicitly out of scope unless separately designed and tested.

### Batch D — Disposable-VM lifecycle acceptance

1. Test create/list/validate/restore on a disposable VM with representative installation layouts.
2. Test uninstall stop failures, repeated execution and resource preservation.
3. Verify backup compatibility and document the symlink restriction.
4. Capture before/after service, filesystem and container state.
5. Do not use the production VPS for acceptance.

## CI evidence at checkpoint

For exact HEAD `ebde5f757b40ca4ba1302efbf7eae021df397792` (the last fully green CI checkpoint before the restore-disable code changes):

- Push Shell checks run [49113528124](https://github.com/brusvv/server-deployment/actions/runs/49113528124): Fast/static and Integration/filesystem jobs passed.
- Pull-request Shell checks run [49113532720](https://github.com/brusvv/server-deployment/actions/runs/49113532720): Fast/static and Integration/filesystem jobs passed.
- Remnawave migration fixtures run [49113532797](https://github.com/brusvv/server-deployment/actions/runs/49113532797): migration API fixture job passed.

These results establish CI coverage only. They do not establish transactional restore correctness or live runtime acceptance.

## Exit gates

- Failed service stop leaves associated files and directories untouched.
- Default uninstall does not delete Docker volumes, images or orphan resources.
- Malicious archive fixtures cannot write outside configured roots.
- Restore never extracts an untrusted archive directly into `/`.
- Until Batch C is complete, the restore command fails closed after validation and makes no filesystem changes.
- Mid-restore failure rolls back deterministically, or leaves a durable recovery journal and blocks further writes.
- Full Fast/static and Integration/filesystem CI pass on the exact resulting HEAD.
- Runtime acceptance is performed only on a disposable VM; no production VPS is used.

## Non-goals

- No JSON runtime-consumer migration in this batch.
- No external HAProxy provider implementation.
- No menu redesign.
- No production VPS changes.

## Restore-disable safety patch — current source status

The active restore path validates the archive and then stops with an explicit temporary-disable message. It does not copy the archive into the backup directory, create a pre-restore backup or extract into the live filesystem. The integration regression asserts that restore fails and the destination marker remains unchanged.

For source HEAD `f61fa08107d8d865b66ab2ea0a8abd8fa034ab2d`, the latest Fast/static and Integration/filesystem jobs passed in [run 49181267754](https://github.com/brusvv/server-deployment/actions/runs/49181267754); a second pair passed in [run 49181264061](https://github.com/brusvv/server-deployment/actions/runs/49181264061). This confirms the branch CI suites at that source HEAD, not transactional restore correctness or live runtime acceptance.

Restore remains disabled until Batch C provides staged no-follow apply, durable journaling, rollback and recovery tests on a disposable VM. The component remover likewise remains disabled until ownership can be proven.


---

## Historical checkpoint carried by documentation PR #45 (superseded by current status below)

## Post-merge status update — 2026-12-21

### Self-uninstall path boundary (PR #41)

PR #41 is CLOSED / MERGED at final head `1b7418f02d36f3a3b166b530f89df1595db2cf99`, merge commit `9d94b3dfb820ef47e011e4508e7dc8cacfd12303`. The merge commit is an ancestor of current integration HEAD `f86896a2bec9b007b677082a3578b5ee781ccdf5`. Final-head push and PR checks passed in runs 50708984111 and 50708988805.

The self-removal entrypoint now permits automatic deletion only for `/opt/server-deployment` and `/var/lib/server-deployment`; it blocks custom STATE_DIR, symlink and mount paths, requires mountpoint/findmnt, enumerates nested mounts below all recursive deletion roots, fails closed if mount inventory is unavailable or empty, requires interactive exact `DELETE`, and re-runs path/mount checks after confirmation. The action explicitly preserves backups and does not stop installed services or clean Docker resources. This is source-level and CI evidence only; live destructive uninstall has not been run.

The separate component-removal entrypoint remains disabled before any side effect because exclusive resource ownership cannot yet be proven. Therefore PR #41 closes the canonical self-removal path boundary item, not the broader Ownership P0 or all uninstall acceptance.

### Restore and runtime

Batch C (transactional staged restore) remains unimplemented; Restore Apply remains DISABLED. No disposable-VM restore, live uninstall, or production VPS mutation was performed. Do not remove the restore-disable guard until a bounded no-follow apply, durable journal, interruption/recovery tests and separate disposable-VM acceptance pass.

### P0 bootstrap follow-up — PR #47 — 2026-12-21

Adversarial review after PR #41 merge found a pre-source trust issue in `modules/10-uninstall-self.sh`: caller-controlled `SD_ROOT` selected `ROOT_DIR`, and `lib/common.sh` was sourced before root/canonical path validation. Draft PR #47 moves root and exact `/opt/server-deployment` checks ahead of any project-controlled source and rejects symlinked bootstrap components. New PTY fixture verifies malicious untrusted helper content is not executed and no `rm` command is reached, including a symlink at the canonical textual root.

Exact head `502713356d1c3c241a19fc40997d4e4d7c4dac7c`; push run 50748907564 and PR run 50748917226 are both green (Fast/static and Integration/filesystem). PR #47 is still OPEN / Draft / unmerged; the fix is not yet integrated. The P0 risk remains OPEN for the integration baseline until the separate PR decision. No real uninstall, VPS, or disposable VM was used.

### PR #47 latest exact-head correction — 2026-12-21

Latest source head `64ee7c390ca7e00e96ef78ae932dbdcaff21b5ba` allows Ubuntu's system-managed `/usr/bin/stat` symlink while preserving project-bootstrap owner/mode/link checks. The integration failure on the previous head was the guard's system-binary assumption. Push run 50751483960 is pending; this is not yet accepted. Keep the P0 open until full exact-head push and PR CI pass and the separate merge decision is made.

PR #48's seven Restore transaction fixture suites now pass exact-head push and PR Integration CI at `24b80ee3847194a3c3fb83cb832e5c67139e750c`; Restore Apply remains disabled and runtime acceptance is not implied.

### Latest PR #47 exact-head CI result — 2026-12-21

PR #47 exact head `c5636c488a534a891edb81c93466977256f01c30` passed push [50751712913](https://github.com/brusvv/server-deployment/actions/runs/50751712913) and PR [50751718257](https://github.com/brusvv/server-deployment/actions/runs/50751718257), both Fast/static and Integration/filesystem. The PTY uninstall safety suite passed. Hosted-runner fixture does not create a temporary installation under a non-root-owned `/opt`; it verifies the privileged entrypoint fails closed before loading project code.

PR #47 remains OPEN / Draft / unmerged. This source/fixture fix is not part of integration `f86896a2bec9b007b677082a3578b5ee781ccdf5`; keep the P0 open until the separate merge decision.

## Consolidation execution gate — 2026-12-21

PR #47 is the first proposed P0 merge in the branch-consolidation sequence. Its exact HEAD `c5636c488a534a891edb81c93466977256f01c30` passed push 50751712913 and PR 50751718257 (Fast/static and Integration/filesystem). It remains a separate unmerged PR at this planning snapshot; the P0 fix is not yet integrated.

Do not merge Ownership PR #35 as part of general cleanup. Its separate runbook prohibits merge and requires VM-01…VM-08 acceptance after runner development/fixture tests and a separate user decision. Component removal remains disabled until ownership is established.

Backup/Restore fixture CI in PR #48 is green, but this is not Batch C completion. Restore Apply stays DISABLED pending expected-inode CAS, a durable independent journal witness, interruption-safe rollback/recovery and separate disposable-VM hard-reset acceptance.

The serial merge and branch-retirement requirements are in `BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md`.

## Current P0 execution status — 2026-12-21

- PR #41 self-removal path boundary is already merged. It is source/CI evidence, not live uninstall acceptance.
- PR #47 is merged at 928ab3bf0b71b7210bff16c5f32622bc653a9f40. Exact source CI and canonical post-merge CI passed both Fast/static and Integration/filesystem. The trust boundary now validates root/canonical project path before loading project-controlled helper code.
- This closes the reviewed uninstall bootstrap boundary at source level, not broader Ownership or destructive removal acceptance.
- Component removal remains disabled because resource ownership/provenance is not yet demonstrated. PR #35 must stay unmerged pending VM-01…VM-08 acceptance and separate user authorization.
- Restore Apply remains DISABLED / NOT ACCEPTED. The seven Backup/Restore fixture suites and green CI do not satisfy expected-inode CAS, durable independent journal witness, descriptor-relative apply, rollback/recovery, or disposable-VM hard-reset gates.
- No production VPS or disposable VM was used for this execution. Do not equate exact-head CI with runtime acceptance.
