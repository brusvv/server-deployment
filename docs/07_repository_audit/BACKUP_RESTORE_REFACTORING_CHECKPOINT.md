# Backup / Restore transaction hardening checkpoint

**Updated:** 2026-12-19  
**Decision:** fixture-level implementation and CI evidence only. Restore remains **DISABLED / NOT ACCEPTED**. Disposable-VM acceptance is **NOT RUN**.

## 1. Repository and exact revisions

- Repository: brusvv/server-deployment
- Work branch: feature/backup-restore-transaction-lifecycle
- Code/test HEAD: e5205ce2b4a53df05ebe7b39c1fbeb021de42553
- This checkpoint is a documentation-only layer over the code/test HEAD above; the branch HEAD is tracked by PR #32 and is updated by this documentation commit.
- Integration branch: feature/mtproxyl-haproxy-nginx-inspector
- Integration baseline / merge base: 0ab33db0ecfb5f1e93c5fa43580cdeb688760b36
- PR: [#32](https://github.com/brusvv/server-deployment/pull/32), OPEN / DRAFT, not merged.
- No force push, branch reset, rebase or history rewrite was used.
- Current comparison before this documentation commit: 138 commits ahead / 0 behind integration (the merge base remains the exact integration baseline above).

## 2. Implemented executor and recovery behavior

The executor is implemented; older statements that Apply/restart Recovery are missing are historical and superseded.

- lib/backup_restore_executor.py
  - run_restore_apply() requires explicit confirmation, reopens operation-scoped durable archive/plan inputs, validates snapshot and staging, validates every destination before mutation, journals per-resource intent/ready/applied results and performs a final independent verification before COMMITTED.
  - recover_restore_operation() is rollback-to-before only. It does not resume forward Apply. It rediscovers the operation from the durable operation ID, journal, archive/plan bundle and verified before-state snapshot, then classifies target/swap state and rolls back only proven resources in reverse manifest order.
  - rollback_restore_operation() delegates to the same recovery policy.
- lib/backup_operation_journal.py
  - not_applied and before_state_verified outcomes are explicit.
  - Terminal phases require complete per-resource results: COMMITTED requires applied; ROLLED_BACK requires rolled_back, not_applied or before_state_verified.
  - Journal resource identity is bound to the immutable durable plan.
- lib/backup_restore_publication.py
  - Destination-local, descriptor-relative preparation/exchange/rollback for existing regular single-link files.
  - No symlink following; swap is created with O_EXCL; parent and target identities are checked; content/metadata read-back is performed.
  - Unknown or unexpected swaps/targets are preserved.
- lib/backup_restore_recovery.py
  - Full read-only inspection continues to require verified snapshot and staging for Apply.
  - A separate inspect_restore_recovery_evidence() path verifies the durable archive/plan and the before-state snapshot without opening or trusting staging. It is rollback-only and does not make Apply ready.
- lib/backup_restore_inputs.py
  - Durable source archive and canonical plan bundle are verified on restart without old FDs or in-memory plan state.

## 3. Recovery with damaged staging

The Apply and Recovery evidence contracts are deliberately different.

**Apply:** the full archive/plan/snapshot/staging evidence must verify before Apply. Staging tampering before Apply leaves the operation PREPARED and destination files unchanged.

**Recovery:** staging is not needed to restore the before-state. Recovery verifies the durable archive/plan identity and snapshot, then independently classifies each target/swap pair. It does not read staged replacement bytes. It can reverse an independently proven exchange even if staging is damaged. It does not use a journal result alone as proof.

Regression coverage includes:
- staging corruption before Apply — Apply refuses without destination mutation;
- staging corruption after partial Apply — proven resources roll back and damaged stage is preserved;
- multi-resource Recovery with one externally changed target and damaged staging — independently proven resource rolls back, external target is preserved, transaction remains RECOVERY_REQUIRED;
- fully proven multi-resource partial Apply with damaged staging — Recovery completes reverse-order rollback;
- staging corruption during an interrupted multi-resource rollback — a new Recovery process completes remaining proven rollbacks without reopening staging.

If target/swap classification is partial, unexpected, externally changed or otherwise ambiguous, Recovery leaves the object and evidence untouched and remains RECOVERY_REQUIRED.

## 4. Publication fault injection and filesystem tests

prepare_destination_file() now has deterministic publication-level fault hooks, surfaced through the executor test hook:

- publication_before_copy_write
- publication_after_copy_write
- publication_after_copy_chunk
- publication_after_copy_before_fsync
- publication_before_file_fsync
- publication_after_file_fsync
- publication_before_parent_fsync
- publication_after_parent_fsync

The dedicated fixture suites cover:
- positive short writes (the remainder is written and verified);
- zero-byte write (fails closed, leaves the partial swap and target intact);
- file fsync failure (leaves target and swap evidence; no publication is reported);
- abrupt subprocess termination with os._exit after a deterministic partial chunk, before read-back (the target remains in before-state; partial swap is preserved and Recovery reports RECOVERY_REQUIRED);
- abrupt subprocess termination after the complete swap has been written, fsynced and read back, but before apply_ready (fresh Recovery recognizes the complete swap and safely leaves the destination at before-state);
- existing Apply, exchange, read-back, rollback-intent, rollback-exchange, rollback-read-back, rolled-back-result and terminal-record crash windows;
- external target changes, symlink/hardlink/FIFO, parent substitution, swap collision, damaged journal/staging inputs and absent-target refusal.

These are real subprocess-exit tests where stated, not ordinary exceptions standing in for process death. They are still fixture tests on CI filesystems, not guest power-loss tests.

The executor tests remain invoked through tests/backup-archive-validation.py. No duplicate test registration was added. tests/test-manifest.json, shared CI runners and generic test manifests were not changed.

## 5. Destination namespace trust boundary and CAS conclusion

The previous audit's TOCTOU warning remains material. The new code narrows the supported namespace with DAC checks:

- every destination path component and publication parent must be owned by the Restore effective user and not group/world writable;
- the existing target file must be owned by the Restore effective user, must not be group/world writable, and must be a regular single-link file;
- the Restore effective user must be the exclusive writer for that namespace under the deployment's DAC policy.

This is an enforceable boundary against ordinary different-UID writers when filesystem ownership, mode bits and ACL masks match the policy. It is **not** protection against another process running as the same effective UID, root, or a process with CAP_DAC_OVERRIDE/equivalent privilege. A dedicated Restore principal must not be shared with unrelated writers. If a same-UID or privileged non-cooperating actor is in scope, the current publication contract is insufficient and Restore must remain blocked.

Linux primitive review:

- renameat2(RENAME_EXCHANGE) atomically exchanges two existing directory entries; it does not accept an expected target inode/device/content predicate.
- RENAME_NOREPLACE only refuses when the new name already exists and cannot be combined with RENAME_EXCHANGE; it does not provide compare-and-swap on an existing target.
- openat2() resolution flags such as RESOLVE_BENEATH and RESOLVE_NO_SYMLINKS constrain path traversal, not the identity condition of a later rename.

Therefore preflight + RENAME_EXCHANGE + post-read-back is **detection and classification**, not a kernel CAS and not a no-displacement guarantee against an arbitrary writer. The code does not claim otherwise. A stronger publication architecture or an explicit acceptance of the same-UID/root trust boundary is still required before production acceptance.

## 6. Journal tail diagnosis and repair disposition

lib/backup_journal_repair.py provides a separate operator-authorized, fail-closed forensic path:

- diagnose_journal_tail(state_dir) reads the source journal without modifying it. It reports exact journal length/hash/identity, JSONL prefix length/count/hash, tail length/hash, per-record schema validation and whole-prefix Restore transition validation.
- preserve_journal_forensics(..., confirmation="PRESERVE_AND_ESCALATE") creates a non-overwriting byte-exact forensic copy, fsyncs and reads it back, and writes a durable .evidence.json sidecar with source identity, hashes, prefix offset/count, tail hash, typed confirmation and repair_performed=false.
- repair_torn_journal_tail(..., confirmation="TRUNCATE_VERIFIED_JSONL_PREFIX", forensic_sha256=...) deliberately refuses to truncate. The current JSONL format has no authenticated hash chain or independently authenticated append checkpoint. A parseable prefix therefore cannot prove that the torn record was not a post-mutation result or transaction phase/result event.

**Disposition: no automatic or manual truncation is currently implemented.** The operator workflow is read-only diagnosis, byte-exact forensic preservation, independent inspection of destination/swap/snapshot evidence, then manual intervention. The module refuses repair even when an external_checkpoint argument is supplied because there is no verifier for such a checkpoint in this journal version. Recovery against a torn journal remains blocked; do not infer success or repair the tail by line truncation.

## 7. Exact-head CI

The code/test HEAD is e5205ce2b4a53df05ebe7b39c1fbeb021de42553.

- Push workflow: [50448164588](https://github.com/brusvv/server-deployment/actions/runs/50448164588)
  - Fast/static: 155659958572
  - Integration/filesystem: 155659958228
- PR workflow: [50448169104](https://github.com/brusvv/server-deployment/actions/runs/50448169104)
  - Fast/static: 155659973466
  - Integration/filesystem: 155659973185

Record the final conclusion of each job only after it has completed. These workflows exercise the repository's static and disposable fixture/filesystem suites; they do not prove guest power-loss durability.

## 8. Changed code/test files and blob SHAs

| File | Blob SHA |
|---|---|
| lib/backup_restore_publication.py | ca303c4969eab2aef504173c2e40d30692d80110 |
| lib/backup_restore_executor.py | 567f46cd8cf6689c9b20b6e2d3d838fc3552d4bd |
| lib/backup_restore_recovery.py | a6df944a65e9de9fafa0ce69d8395be5ca315f9f |
| lib/backup_journal_repair.py | f982ed9d998b902ea9358dc9678dc7ebab1a09a9 |
| tests/backup-restore-publication.py | fb3b15b93a6290e2656c3d9eb76edcc9c91c361e |
| tests/backup-restore-executor.py | 74b2a6ffc85d52c5e987d512be72cd60803d84cb |

The repository's pre-existing Backup/Restore source, archive validation and test entrypoint remain intact. This hardening did not modify Ownership, Client Whitelist, CLI, Management Menu, action registry, shared runners or tests/test-manifest.json.

## 9. Disposable-VM acceptance

**STATUS: NOT RUN.**

No isolated disposable VM with a dedicated throwaway virtual disk and controllable guest hard-reset facility was available in this execution environment. GitHub Actions runners and subprocess os._exit tests are not substitutes for guest hard-reset acceptance. See BACKUP_RESTORE_DISPOSABLE_VM_ACCEPTANCE.md for the required VM procedure.

## 10. Safety and acceptance decision

- Restore remains **DISABLED** and fail-closed.
- No Apply/Recovery wiring was added to CLI, Management Menu, action registry or production workflow.
- No production VPS, live service, database, Docker volume, firewall, filesystem, actual backup or production disk was accessed or changed.
- No backups, snapshots, stages, swaps, journals or ambiguous artifacts were deleted.
- No PR merge or base change was performed.

**Decision: code-level hardening and fixture CI are not equivalent to acceptance. Restore is NOT ACCEPTED.** The remaining blockers are the lack of kernel-level inode CAS/no-displacement against a same-UID or privileged writer, absence of an authenticated journal tail checkpoint/repair mechanism, and unrun disposable-VM hard-reset acceptance. Keep Restore disabled until these are resolved or explicitly accepted and the VM gate passes.
