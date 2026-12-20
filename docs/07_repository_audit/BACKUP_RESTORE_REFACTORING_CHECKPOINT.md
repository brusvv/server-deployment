# Backup / Restore transaction hardening checkpoint

**Updated:** 2026-12-19  
**Decision:** fixture-level implementation and CI evidence only. Restore remains **DISABLED / NOT ACCEPTED**. Disposable-VM acceptance is **NOT RUN**.

## 1. Repository and exact revisions

- Repository: brusvv/server-deployment
- Work branch: feature/backup-restore-transaction-lifecycle
- Code/test HEAD: b9c5768dd015c694d3b6bbf984bb0d87e9d8399b
- This checkpoint is the documentation commit immediately following that code/test commit; see PR #32 metadata for the exact branch tip.
- Integration branch: feature/mtproxyl-haproxy-nginx-inspector
- Integration baseline / merge base: 0ab33db0ecfb5f1e93c5fa43580cdeb688760b36
- PR: [#32](https://github.com/brusvv/server-deployment/pull/32), OPEN / DRAFT, not merged.
- No force push, branch reset, rebase or history rewrite was used.
- The code/test commit is a fast-forward descendant of the prior branch tip. The final branch comparison is recorded in PR #32 after the documentation commit.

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

## 5. Destination namespace, ACL and privilege trust boundary

The publication contract has been narrowed further after the ancestor-path audit.

- Every directory component from `/` through the target parent is opened descriptor-relative with `O_NOFOLLOW` and checked.
- Each absolute-path ancestor must be owned by root or the Restore effective UID. A group/other-writable ancestor is allowed only when the sticky bit is set (for example, root-owned `/tmp`); this protects child entries owned by root/Restore from ordinary different-UID rename/unlink.
- The configured `filesystem_root`, each destination directory below it, and the final publication parent must additionally be owned by the Restore effective UID and not group/world writable.
- Existing target files must be owned by the Restore effective UID, regular, single-link and not group/world writable.
- Apply and Recovery now refuse EUID 0 and refuse any non-zero CapEff, CapPrm or CapAmb capability set. The capability gate fails closed if `/proc/self/status` cannot be read or parsed.
- Deployment must use a dedicated non-login Restore principal with no Linux capabilities and no unrelated writers sharing that UID. The process cannot prove that no second process shares the same UID; this is an operational isolation requirement, not an in-process guarantee.

### POSIX ACL interpretation

On Linux POSIX ACL filesystems, the ACL mask constrains named-user and group-class effective permissions and is reflected in the traditional group mode bits. Consequently an effective named-user/group write grant on an access ACL sets group-write in the mode, which the existing target/parent check rejects. Default ACL inheritance is covered by a fixture test: the temporary swap is created with restrictive permissions and then fchmod'd to the intended target mode; the inherited named-user write entry must remain masked off. These checks rely on the filesystem's Linux POSIX ACL implementation and mode-bit semantics; they are not a claim about arbitrary network, FUSE or non-POSIX ACL filesystems.

Dedicated publication tests now cover an effective named-user write access ACL, a default ACL on the destination parent, and a group-writable ancestor above the pinned destination root. Ancestor validation allows root-owned sticky ancestors but rejects a non-sticky group/world-writable ancestor.

### Filesystem support boundary

No filesystem type has passed disposable-VM durability acceptance. The implementation currently relies on Linux `renameat2(RENAME_EXCHANGE)`, descriptor-relative operations and file/parent `fsync`; support must not be inferred merely because these calls work in a CI fixture. Overlay/union, tmpfs, NFS/SMB, FUSE, 9p, virtiofs, other network/shared filesystems and unknown filesystems are unsupported pending explicit evidence. Local persistent ext4/XFS/Btrfs may be considered candidate test targets only; none is accepted before the hard-reset matrix passes. The VM runbook requires recording filesystem type, mount options and backing virtual disk evidence. There is no runtime mount-type allowlist or proof of power-loss durability yet.

### CAS / arbitrary-writer conclusion

The previous audit's TOCTOU warning remains material.

- `renameat2(RENAME_EXCHANGE)` atomically exchanges two existing directory entries; it does not accept an expected target inode/device/content predicate.
- `RENAME_NOREPLACE` only refuses when the new name already exists and cannot be combined with `RENAME_EXCHANGE`; it does not provide compare-and-swap on an existing target.
- `openat2()` resolution flags constrain path traversal, not the identity condition of a later rename.

The injected final-syscall-boundary race test substitutes an external target just before the real exchange, then verifies post-read-back classification as `RECOVERY_REQUIRED` and retention of the observed actor object and original before-state evidence. This demonstrates detection and retention in that deterministic fixture, not a simultaneous-kernel no-displacement guarantee. Preflight + `RENAME_EXCHANGE` + post-read-back is **not kernel CAS**.

Ordinary different-UID writers are constrained by ancestor ownership/sticky rules and private destination mode/ACL checks. Same-UID writers can still mutate/rename entries, and root or a process with equivalent privilege can bypass DAC and race the name exchange. The runtime gate excludes root and current process capability sets, but cannot exclude another same-UID process or a privileged actor operating outside the Restore process.

**Disposition:** production Restore remains blocked for a threat model that includes same-UID or privileged non-cooperating writers. The dedicated Restore UID must be genuinely exclusive, and the VM adversarial race tests must pass; even then the kernel exchange still does not become expected-inode CAS.

## 6. Journal tail diagnosis and repair disposition

lib/backup_journal_repair.py provides a separate operator-authorized, fail-closed forensic path:

- diagnose_journal_tail(state_dir) reads the source journal without modifying it. It reports exact journal length/hash/identity, JSONL prefix length/count/hash, tail length/hash, per-record schema validation and whole-prefix Restore transition validation.
- preserve_journal_forensics(..., confirmation="PRESERVE_AND_ESCALATE") creates a non-overwriting byte-exact forensic copy, fsyncs and reads it back, and writes a durable .evidence.json sidecar with source identity, hashes, prefix offset/count, tail hash, typed confirmation and repair_performed=false.
- repair_torn_journal_tail(..., confirmation="TRUNCATE_VERIFIED_JSONL_PREFIX", forensic_sha256=...) deliberately refuses to truncate. The current JSONL format has no authenticated hash chain or independently authenticated append checkpoint. A parseable prefix therefore cannot prove that the torn record was not a post-mutation result or transaction phase/result event.

**Disposition: no automatic or manual truncation is currently implemented.** The operator workflow is read-only diagnosis, byte-exact forensic preservation, independent inspection of destination/swap/snapshot evidence, then out-of-band escalation/manual intervention. The module refuses repair even when an external_checkpoint argument is supplied because there is no verifier for such a checkpoint in this journal version. Recovery against a torn journal remains blocked: the journal parser cannot safely append a RECOVERY_REQUIRED event to a malformed stream, and a parseable prefix cannot authorize Recovery.

### Journal v2 design assessment — no implementation selected

A version number, per-record sequence number and SHA-256 hash chain would detect accidental corruption and reordering, but would not independently authenticate the last committed record if the journal and chain are writable by the same UID. A local sidecar checkpoint in the same trust domain is subject to the same replacement/rollback and persistence ambiguity.

A potentially defensible future protocol would require an independently protected monotonic anchor (for example, a remote append-only witness or hardware-backed monotonic service with a separately protected signing key), not merely another local file. Every filesystem mutation would have to be preceded by an authenticated durable intent in that anchor; then the destination-local object and containing directory would be fsync'd; only after independent read-back would the corresponding result be anchored. A crash between any of these steps must leave the witness state sufficient to prove whether a mutation was permitted and whether it could have occurred. The anchor must also detect rollback/replay of old journal bytes and remain available for independent recovery.

No such independent witness, key custody, monotonic sequence service or crash-tested ordering implementation exists in this repository/deployment. Implementing a local-only "v2" would create false assurance. Therefore schema 1 remains in place, truncation remains disabled, the original journal must be preserved byte-for-byte with its forensic sidecar, and Recovery against a torn/unauthenticated journal remains blocked.

## 7. Exact-head CI

The code/test HEAD is b9c5768dd015c694d3b6bbf984bb0d87e9d8399b. Earlier workflow results are not reusable for this revision. Validate both Push and PR workflows on the final branch HEAD, including Fast/static and Integration/filesystem jobs. Record exact workflow and job IDs in the PR body after they complete. The fixture suites do not prove guest power-loss durability.

## 8. Changed code/test files and blob SHAs

| File | Blob SHA |
|---|---|
| lib/backup_restore_publication.py | 29062c399ebb2e84e0644221cf478d0fab81c2c9 |
| lib/backup_restore_executor.py | be19b40f660dcdf9239acd66bf847744b4e5892e |
| tests/backup-restore-publication.py | 331f1e85dccd51958cec4fe579ee21bd4acea373 |
| tests/backup-restore-executor.py | f2975d99ef744cf3b50e4d7a8f3246c97b8c5f94 |
| lib/backup_restore_recovery.py | a6df944a65e9de9fafa0ce69d8395be5ca315f9f |
| lib/backup_journal_repair.py | f982ed9d998b902ea9358dc9678dc7ebab1a09a9 |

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

**Decision: code-level hardening and fixture CI are not equivalent to acceptance. Restore is NOT ACCEPTED.** Remaining blockers: same-UID/root/privileged name-exchange races (no expected-inode CAS), no independent authenticated journal witness so torn-tail Recovery remains blocked, no accepted filesystem/mount-type support contract backed by power-loss evidence, and unrun disposable-VM adversarial/hard-reset acceptance. The process now refuses root and non-zero Linux capabilities, but exclusive same-UID service identity remains an external deployment requirement. Keep Restore disabled until every mandatory safety and VM gate passes.

## 11. Safety blockers ADR — 2026-12-20

A focused architecture decision record has been added:

- `docs/07_repository_audit/BACKUP_RESTORE_SAFETY_BLOCKERS_ADR.md`
- The ADR is **PROPOSED**; no implementation option has been selected.
- It is grounded in the exact publication/executor/journal/repair artifacts listed in its evidence table.
- It explicitly distinguishes atomic `RENAME_EXCHANGE` plus post-read-back classification from expected-inode CAS.
- It rejects a local-only hash chain as an independent authentication anchor for torn-journal repair.
- It records the operational requirement for a genuinely exclusive Restore UID and the current application's inability to prove that exclusivity.
- It retains ext4/XFS/Btrfs only as candidate VM test filesystems, not supported filesystems.
- It enumerates the guest hard-reset and adversarial namespace evidence required before any later acceptance decision.

**Decision:** no code behavior changed. Restore remains **DISABLED / NOT ACCEPTED**; torn-journal truncation and Recovery remain fail-closed; no CLI/menu/action registry route was added. The ADR does not authorize VM or production execution.
