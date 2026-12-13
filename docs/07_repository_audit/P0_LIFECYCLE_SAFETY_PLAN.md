# P0 lifecycle safety: implementation batch plan

**Baseline:** `c5c0fc580fc78c82b4b6386fec4ef601cd96fabb`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Implementation checkpoint:** `f497961d7df2d8b6f65149fabaa7bdada04f5572`  
**Status:** Batch A implemented; Batch B implemented with CI evidence; unsafe restore application disabled pending Batch C. No production VPS validation has been performed.

## Findings and current disposition

### AUD-001 — Uninstall must fail closed when ownership and service state cannot be proven

**Status: ownership risk mitigated by disabling component removal; full ownership implementation pending.**

The previous stop-state checks were insufficient: service names, configured paths and Compose file locations are discovery signals, not proof of ownership. The component-removal entrypoint now displays the discovered inventory and exits before confirmation or any mutation. It does not stop systemd units, run Compose down, remove unit files or delete component/state paths.

This intentionally makes component removal unavailable until the ownership ledger, resource-creation records and explicit adoption workflow exist. The old destructive implementation remains unreachable behind the fail-closed guard and must not be re-enabled by removing the guard alone.

The separate self-removal action is unchanged.

### AUD-002 — Docker cleanup must not destroy resources without exclusive ownership proof

**Status: destructive behavior removed from the default uninstall path; full ownership-aware cleanup deferred.**

The default path uses conservative `docker compose down` and does not pass `--rmi`, `--volumes` or `--remove-orphans`. No optional destructive resource cleanup is implemented in this batch.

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

## Restore-disable safety patch (pending CI)

The active restore path was changed to validate the archive and then stop with an explicit temporary-disable message. It no longer copies the archive into the backup directory, creates a pre-restore backup, or extracts into the live filesystem. The integration test now asserts that restore fails and the destination marker remains unchanged. This patch is pending CI on the exact new HEAD; do not treat it as green until both Shell checks jobs pass.
