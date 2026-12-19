# Backup / Restore refactoring checkpoint

**Дата аудита:** 2026-12-17

**Статус:** RESTORE DISABLED — implementation gate NOT PASSED

**Тип изменения в этом checkpoint:** audit/design, descriptor-bound archive manifest and isolated staging executor; Restore apply remains unimplemented and disabled.

## 1. Git baseline and ownership

| Item | Value |
|---|---|
| Repository | `brusvv/server-deployment` |
| Integration branch | `feature/mtproxyl-haproxy-nginx-inspector` |
| Integration HEAD at audit | `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb` |
| Previous guide baseline | `35019f3c7c8357c6a4f9125b8e070811296accb1` |
| Earlier implementation baseline | `2ca41cc3addb35bbd9dc5502fbb79154839df163` |
| Work branch | `feature/backup-restore-transaction-lifecycle` |
| Work branch starting SHA | `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb` |

The integration branch is two commits ahead of the SHA recorded in the Execution Guide. Comparing those refs shows only documentation changes (`docs/07_repository_audit/README.md` and `REFACTORING_EXECUTION_GUIDE_2026-12-17.md`); the backup runtime files did not change in that interval. Comparing the implementation baseline `2ca41cc3...` to the current integration HEAD likewise reports documentation-only changes. The backup conclusions below were also checked directly against the current branch source blobs.

The working branch was created from the exact integration HEAD above. No force-push, history rewrite, merge, or PR merge was performed.

### Existing backup-related branches and PRs

- PR [#4 — Harden project backup, restore and bootstrap](https://github.com/brusvv/server-deployment/pull/4) is still open. It describes an older staged-file/pre-restore-backup approach, but does not demonstrate a complete multi-resource transactional rollback and recovery lifecycle.
- PR [#5 — Integrate hardened backup and restore workflow](https://github.com/brusvv/server-deployment/pull/5) is still open. It is an older selective integration and also explicitly leaves live restore drills to disposable VMs.
- Branch `feature/backup-restore-integration` is substantially behind the current integration branch (compare reports 3,286 commits behind, zero ahead); it is not a suitable implementation base.
- Branch `fix/backup-restore-bootstrap-clean-final` is heavily diverged (12 commits ahead and 3,378 behind at comparison time). Its historical diff contains the earlier backup/restore implementation; it must not be merged or rebased blindly.
- PR #18 was not edited, retargeted, reviewed, or merged. No existing backup PR or branch was changed.

## 2. Source inventory and current implementation

Current branch source blob identifiers:

| File | Blob SHA | Observed responsibility |
|---|---|---|
| `modules/07-backup.sh` | `ceb0f78ee388a1316603808435f5a99536ee2989` | Create/list/validate/restore command entry points; unchanged by this work |
| `lib/backup_operation_journal.py` | `f1336357f40292118c73b1e8fa50df5a921efed1` | Shared Backup/Restore append-only journal, strict Restore event/state validation, artifact parent/operation-root identity binding, shared lock and Backup reconcile isolation |
| `lib/backup_archive.py` | `081d385373fa9b79fffe5dcfcfcdf9d7e9f03016` | Descriptor-bound archive validation, canonical member manifest, archive/member digests and limits |
| `lib/backup_restore.py` | `b49ba37e52602039737b9c27f871d07ab83210ff` | Private descriptor-relative stage extraction only; no destination publication |
| `lib/backup_restore_plan.py` | `97f766418bf0d384eb500c6267b7b8860a9923d3` | Read-only Observe/Plan/Revalidate with target fingerprints and plan digest |
| `lib/backup_restore_snapshot.py` | `f1950fd477fa02195b6650fb5081a2090aa73f0c` | Private verified current-state snapshot, bound to operation ID/plan digest, returns operation-root identity |
| `lib/backup_restore_prepare.py` | `2b36787e91f079995758e0fa76e2806542cbd6ab` | Journaled preparation coordinator; pins/verifies parent and child artifact identities, stops at PREPARED |
| `lib/backup_restore_recovery.py` | `db4369f48843c7242272904bf97555c32575630f` | Read-only verification of journaled parents, operation roots, snapshot blobs and staged tree; no apply/recovery mutation |
| `tests/backup-restore-snapshot.py` | `e4a3de354cceb6e1f42eb4cf32f22c835fcbf58f` | Disposable snapshot/read-back/absence/write/fsync failure fixtures |
| `tests/backup-restore-prepare.py` | `10d76857e4541e11a46cedae4351f93bfd4a97e9` | Journaled prepare, parent/child path identity binding, symlink alias and parent/child substitution fixtures |
| `tests/backup-restore-recovery.py` | `e071a9a638651cbf96f5284e624a7fac622ae395` | Read-only recovery inspection: snapshot/stage verification, tampering, FIFO, root/parent replacement and journal drift |
| `tests/backup-restore-safety.sh` | `f5fbd052a466b5f3e588f4ecb86103136b411a7a` | Backup create/list regressions and explicit disabled-restore assertion |
| `tests/backup-operation-journal.py` | `b1cc4269cf096da0d4822ed50649c84995baeaf6` | Backup/Restore journal transitions, JSONL framing, artifact identity immutability and Backup reconcile isolation |
| `tests/backup-create-fault-injection.sh` | `ce628d8e2fc78b43abb1d28f6e394e416d292022` | Backup-create failure, publication and concurrency tests |
| `tests/backup-archive-validation.py` | `cbd9f8f39e62eff67004a4678802559f06a3a465` | Unified archive security suite; invokes staging, plan, snapshot, prepare and recovery fixtures |
| `tests/backup-restore-staging.py` | `24758cc08591b5e8658da651b174a691b8251fa3` | Descriptor-relative staging and injected write/fsync failures |
| `tests/backup-restore-plan.py` | `5000737dcc5d09d3d6d28b9a5da651a151ec0cb6` | Read-only plan, target drift, root replacement, hard-link and archive mutation tests |

The configured restore allowlist is built from:

- `REMNAWAVE_DIR`;
- `MTProxyL_DIR` (default `/opt/mtproxyl`);
- `HAPROXY_CONFIG`;
- `$SD_ROOT/config`.

The archive only covers configured application/configuration paths. It is not a VPS snapshot and does not include Docker volumes, PostgreSQL/Valkey data, TLS/ACME private state outside the configured paths, firewall state, arbitrary system paths, or unlisted runtime state.

## 3. Existing Backup creation lifecycle — preserved

The existing create path has a materially stronger lifecycle than Restore and should not be rewritten for cosmetic uniformity.

Observed sequence in `create_backup()`:

1. Validate configured backup/source directories and configured paths.
2. Collect configured paths and deduplicate nested roots.
3. Build a plan digest from the destination and selected relative source paths.
4. Require interactive TTY confirmation; `SD_ASSUME_YES` does not bypass this confirmation.
5. Re-validate the configured paths and recompute the plan digest after confirmation.
6. Prepare private operation state and acquire the existing exclusive `backup-create.lock`.
7. Reconcile unresolved backup-create operations before starting a new archive.
8. Generate a unique operation ID and non-overwriting archive name.
9. Record the operation and staging path in the append-only journal.
10. Create the archive in a private staging file, validate it, calculate its SHA-256 and record the staged state.
11. Publish without overwriting an existing archive using hard-link creation.
12. Record publication, then read the final archive path back and verify its SHA-256 and archive structure.
13. Remove the staging name and append the verified terminal event.

The operation journal uses schema 1 and create-oriented events: `started`, `staging`, `staged`, `published`, `verified`, `failed`, `interrupted`, and `ambiguous`. Its reconciliation checks the published archive digest and archive validator result, preserves ambiguous published artifacts, and removes only a registered owned staging artifact in the interrupted pre-publication case.

This journal is not yet a Restore journal. Its current event model does not record per-destination before/after fingerprints, ownership policy, applied-resource ordering, rollback state, or recovery material for partially restored destinations.

## 4. Restore fail-closed behavior — confirmed

`restore_backup()` currently:

1. Requires a non-empty existing regular archive path and rejects a symlink archive path.
2. Validates configured backup paths.
3. Calls `backup_archive.py` with the configured allowed roots.
4. Unconditionally exits with the message that staged, no-follow, journaled apply/rollback is not implemented.

The code comment explicitly explains that direct extraction into `/` is not transaction-safe. No extraction, target mutation, pre-restore backup, service restart, or reload is performed.

The existing `tests/backup-restore-safety.sh` asserts that a restore attempt fails with the disabled message, leaves a fixture target file unchanged, and does not create a `pre-restore-*.tar.gz` artifact. This fail-closed contract is correct and must remain until all acceptance gates in this document pass.

## 5. Archive security contract — current behavior and remaining gaps

### 5.1 Checks already implemented

`lib/backup_archive.py` currently:

- Opens the archive with `O_NOFOLLOW`, `O_NONBLOCK` and `O_CLOEXEC` where available, and requires a regular file. `O_NONBLOCK` ensures an attacker-supplied FIFO archive path is rejected promptly rather than blocking on open.
- Limits compressed archive size to 1 GiB.
- Parses gzip-compressed tar only (`r:gz`); unsupported formats fail validation.
- Limits member count to 20,000.
- Limits a single regular file to 1 GiB and aggregate regular-file payload to 4 GiB.
- Limits each member path to 4096 UTF-8 bytes.
- Rejects empty names, absolute names, NUL names, empty path components, `.` and `..` components. A final slash is tolerated only for a directory entry and is removed before duplicate checks.
- Requires every normalized member path to be equal to or below one of the configured allowlisted roots.
- Rejects symbolic links, hard links, FIFO, devices, unknown member types, GNU sparse entries and PAX `GNU.sparse.*` metadata; only regular files and directories are accepted.
- Rejects mode bits in `0o7000` (setuid, setgid and sticky).
- Rejects duplicate normalized names.
- Rejects a regular file that is an ancestor of another archive member.
- Inspects existing destination path components using `lstat`, rejects symlinked components, and requires existing intermediate components to be directories.
- Converts malformed/unreadable archive errors into a validation failure rather than authorizing extraction.

Current ceilings are constants in the validator:

| Limit | Value |
|---|---:|
| Compressed archive | 1 GiB |
| Members | 20,000 |
| Total regular-file payload | 4 GiB |
| One regular file | 1 GiB |
| Member path bytes | 4096 |
| Components in one member path | 128 |
| Total path components across archive | 40,000 |

### 5.2 Tests already present

`tests/backup-archive-validation.py` covers:
- traversal, absolute and out-of-scope paths;
- archive symlink, symlink members and symlink chains through existing destination parents;
- hard-link members and FIFO members;
- setuid mode rejection;
- exact duplicate names;
- regular-file ancestor/directory collision;
- malformed non-gzip input and empty archives;
- missing allowlist;
- compressed-size, member-count, per-file, total-size, path-length, path-depth and aggregate path-component ceilings;
- destination root symlink rejection.

The suite is a strong structural baseline, but it does not prove a safe extraction implementation. In particular, it does not provide complete coverage for valid-archive truncation at multiple offsets, every special tar node kind, all normalized-name collision forms, a changed archive after preview, destination-root replacement races, destination hard-link targets, or staged extraction under injected filesystem failures.

The work branch extends this suite to cover a generated per-member content manifest, SHA-256 bound to an already-open archive descriptor, preservation of descriptor offset, pathname replacement while retaining the original descriptor, truncated gzip trailer detection, non-canonical slash/dot/backslash paths, character-device/unknown tar entry rejection, PAX/GNU sparse metadata rejection, and prompt rejection of a FIFO used as the archive path. It invokes `tests/backup-restore-staging.py` for descriptor-relative staging/fault evidence and `tests/backup-restore-plan.py` for read-only Observe/Plan/Revalidate, target content/mode drift, symlink roots, hard-linked targets and absent-target blockers. The existing Fast/static runner already invokes this archive test file; no shared runner or manifest change was made.

### 5.3 Important boundary: validation is not destination pinning

The validator's archive file descriptor is protected against a final-component symlink at open time, but the restore caller does not retain a pinned archive descriptor or an archive identity token across preview, confirmation, staging, and apply.

Destination checks are pathname-based `lstat` walks. They are useful validation, but they do not prevent an ancestor directory from being replaced after the check. They also do not supply a stable destination root identity or a safe descriptor-relative writer for subsequent operations.

The current validator must not be weakened. Restore must add descriptor-relative destination handling and digest-bound revalidation around it.

### 5.4 Metadata policy is not implemented

The current validator rejects special permission bits, but it does not define a safe application policy for ordinary owner/group/mode metadata. The archive is produced using numeric-owner tar semantics, so the tar stream may carry UID/GID/mode metadata. A future Restore must not blindly apply those values.

No ownership subsystem changes are authorized by this task. If the correct owner/group for a new or replaced resource cannot be derived from an explicit supported policy, Restore must refuse that resource and preserve the fail-closed state.

### 5.5 Descriptor-bound inspection prerequisite added on the work branch

The work branch now exposes `inspect_archive_fd(fd, allowed_roots, filesystem_root="/")` while keeping the existing path-based CLI/API entry point compatible.

The new inspection path:

- Accepts an already-open descriptor; the caller retains ownership of that descriptor.
- Captures device, inode, size, mode, UID/GID, link count, mtime and ctime.
- Computes SHA-256 from the descriptor using `pread`, so hashing does not itself move the caller's file offset.
- Reads the full gzip stream to validate the compressed stream/trailer and enforces a separate expanded-stream ceiling (`MAX_EXPANDED_ARCHIVE_BYTES`) against trailing or metadata expansion.
- Parses only regular-file and directory entries. Symlinks, hard links, FIFO, devices, unknown types and sparse/special entry types are rejected.
- Returns a generated schema-1 manifest with normalized member paths, type, size and per-file SHA-256.
- Computes `manifest_sha256` over canonical JSON (sorted keys, compact separators, ASCII escaping), so a future Restore plan can bind to the exact archive/member inventory.
- Records archive owner/group/mode only as untrusted evidence. It does not apply metadata.
- Rechecks the opened descriptor identity and SHA-256 after inspection; a changed object/content is rejected.
- Preserves the caller's descriptor offset.

This manifest is generated from the archive and is not embedded, signed, or independently trusted. It is an input to a future immutable Restore plan, not an authorization to write any destination. The path-based destination `lstat` walk remains an early check only; it is not race-safe destination identity pinning.

### 5.6 Isolated staging extractor added on the work branch

`lib/backup_restore.py` adds `stage_archive_fd()`. This is a staging-only primitive and is not called by `restore_backup()`.

Contract implemented:

- Requires descriptor-relative `O_NOFOLLOW`, `O_DIRECTORY`, `O_NONBLOCK`, `O_EXCL`, `dir_fd`, `pread` and FD-based directory listing capabilities; unsupported platforms fail closed.
- Requires a caller-supplied staging-parent FD that is an owned private directory with mode 0700. It does not resolve or reopen the parent by pathname.
- Requires a 32-hex operation ID and creates exactly `.sd-restore-<operation_id>` with no-overwrite `mkdir(dir_fd=...)`. Existing names are never reused.
- Requires the confirmed canonical manifest digest; it re-inspects the same archive FD before extraction and again after extraction.
- Replays entries in archive order and compares normalized member path, type and size to the confirmed manifest. It never uses `extractall()`.
- Creates nested stage directories using descriptor-relative `mkdir/open` with no-follow semantics; checks directory type, owner, mode and filesystem device.
- Creates staged files with `O_EXCL|O_NOFOLLOW`, writes with partial-write handling, enforces declared size and per-file digest, fsyncs file and parent directory, and reads the file back through the pinned FD.
- Uses a fixed staging policy: directories mode 0700, files mode 0600, owner is the effective user. Archive UID/GID/mode are not applied.
- Walks the staged tree through directory FDs, compares the complete name inventory to the manifest (no extras or missing files), verifies file type/link count/owner/mode/device/size/digest, and fsyncs directories.
- Revalidates that the visible staging directory entry still refers to the pinned staging inode before returning.
- On any failure after stage creation, partial staging is deliberately retained. The caller must journal the expected staging name before invocation and decide recovery/cleanup from durable journal evidence.

The stage is under the supplied staging-parent filesystem. It is **not** guaranteed to be on the destination filesystem and therefore is not a publication-ready rename source. A future apply executor must create destination-local publication stages or use another reviewed same-filesystem strategy.

### 5.7 Read-only Observe / Plan / Revalidate added on the work branch

`lib/backup_restore_plan.py` adds `observe_restore_plan()` and `revalidate_restore_plan()`. These functions are read-only and are not connected to the Restore CLI/UI.

Root specification is explicit: each configured allowlisted path must be declared as `directory` or `file`. This is necessary because the configured HAProxy file root can be nested beneath the MTProxyL directory root. The planner selects the most-specific matching root, permits a file root only at its exact path, and rejects descendants below a configured file root.

Observe:

- Inspects the archive through the same already-open descriptor and binds the plan to archive identity, archive SHA-256 and canonical member-manifest SHA-256.
- Opens the supplied filesystem root and each configured directory/file-root parent with descriptor-relative no-follow traversal; captures device/inode/owner/group/mode/links/timestamps for the root and path chain.
- Rejects missing configured directory roots, symlinked root components, non-regular file roots, hard-linked file roots, unsafe writable directory components and unexpected filesystem-boundary crossings under a destination root.
- Captures every planned resource path from the archive manifest, with expected type, size and digest.
- For existing files, requires regular single-link files, captures content SHA-256 and complete relevant metadata, and records the explicit policy to preserve current UID/GID/mode rather than trust archive metadata.
- For existing directories, captures identity and metadata, and records a preserve-existing-directory policy.
- For absent targets or absent parent components, records the missing state and adds a blocker. It does not create directories or files.
- Computes a canonical SHA-256 over the complete immutable plan, including operation ID, roots, resource identities, before fingerprints, archive digest and member-manifest digest.

Revalidate re-runs Observe against the same archive FD and exact allowed-root specification. Any changed archive, root identity, parent identity, target content, target type, owner/group/mode, link count or relevant timestamps changes the plan digest and returns a stale-plan refusal. The caller must obtain and confirm a new plan; no implicit plan mutation is performed.

The current plan deliberately reports `apply_ready=false` even when all observations match. The verified current-state snapshot and shared Restore journal/prepare lifecycle are implemented in §§5.8–5.10, but this planner remains a read-only observation component and is not an authorization to mutate destinations. Destination publication/apply, rollback, idempotent crash recovery, interactive confirmation and ownership policy for newly created resources are still outstanding.

### 5.8 Private current-state snapshot added on the work branch

`lib/backup_restore_snapshot.py` adds `create_current_state_snapshot(archive_fd, allowed_roots, plan, snapshot_parent_fd)`. It is not called by `restore_backup()` and is not yet a complete transactional Restore operation.

The snapshot primitive:

- Requires the plan operation ID, the exact typed root specification and a caller-supplied snapshot-parent directory FD owned by the effective user with mode 0700.
- Revalidates the full archive-bound plan before creating any snapshot artifact.
- Pins the filesystem root and each configured target root/file-root parent through no-follow descriptor-relative opens, then compares them to the approved plan identities.
- Reopens each existing resource under pinned root/parent directory descriptors and compares exact identity, owner/group/mode, link count, size and timestamps with the plan.
- Copies only existing regular single-link files into operation-local blobs named by deterministic generated indices; blob files use O_EXCL/O_NOFOLLOW, effective owner and mode 0600.
- Hashes source bytes while copying, checks the source metadata again after the copy, compares the digest with the approved before fingerprint, fsyncs each blob and reads it back through its FD.
- Records existing directory metadata without copying directories recursively; only archive-listed resources can be snapshot resources.
- Records absent targets and absent-parent chains explicitly; it does not create missing targets or parent directories.
- Creates a canonical manifest bound to operation ID, plan SHA-256, archive SHA-256, archive member-manifest SHA-256, root identities, every resource's before state/metadata, and any blob names/digests.
- Writes the manifest with O_EXCL/O_NOFOLLOW at mode 0600, fsyncs it and read-backs its exact bytes/digest.
- Revalidates the entire approved plan again after copying all resources, before final manifest publication. Any content/metadata/root/archive drift aborts and leaves the operation directory as evidence.
- Never deletes partial snapshot artifacts. Errors after operation directory creation explicitly report that evidence was retained.

This is a before-state snapshot artifact, not itself a rollback mechanism. The supported preparation coordinator now writes the Restore start event before invoking this snapshot and records its verified manifest/snapshot digests afterward. The snapshot remains on a caller-supplied private filesystem and is not published to destination roots.

### 5.9 Journaled Restore preparation coordinator added on the work branch

`lib/backup_restore_prepare.py` adds `prepare_restore_operation()`. It is not connected to `restore_backup()`, the CLI or Management UI. It is the only supported composition of the current read-only plan, before-state snapshot, private stage and Restore journal.

The coordinator:

- Requires a schema-1 immutable plan with `apply_ready=false`, matching typed root specs and an operation ID.
- Requires snapshot/staging parent FDs to refer to effective-user-owned directories with mode 0700 and requires explicit canonical absolute paths for both.
- Resolves each parent path from `/` using descriptor-relative `O_DIRECTORY|O_NOFOLLOW` traversal and proves that the resolved path FD has the same device/inode/mode/UID/GID identity as the caller-supplied pinned FD. A symlink alias or pathname that resolves to another directory is rejected before journaling.
- Acquires the same exclusive `backup-create.lock` used by Backup creation, and holds it through plan revalidation, snapshot, staging and PREPARED publication.
- Revalidates the archive-bound plan before appending `restore_started`; a stale plan is refused before a Restore journal record or artifact is created.
- Appends `restore_started` with operation ID, plan/archive/member-manifest/root-identity digests, operation-scoped snapshot/staging names, canonical absolute parent paths and stable parent directory identities (device, inode, mode, UID, GID). The shared Restore journal validator requires these fields to remain identical on every event.
- Creates and verifies the before-state snapshot, then appends `restore_snapshot` with snapshot/manifest digests, resource count and byte count.
- Creates and verifies the private staged archive, then appends `restore_stage` with the staged manifest digest, file count and byte count.
- Appends `restore_phase=PREPARED` only after both artifacts are verified and journaled.
- Returns `prepared=true` but always `apply_ready=false`; it performs no destination writes, publication, chmod/chown, service operations or rollback.
- On snapshot/stage failure, appends `RECOVERY_REQUIRED` where the journal remains writable and preserves any created evidence. It never silently removes snapshot/staging directories.

Before writing `PREPARED`, the coordinator reopens both parent paths with no-follow descriptor-relative traversal and compares them with the original pinned FDs/identities. If either path was substituted after snapshot/staging creation, it appends `RECOVERY_REQUIRED` where possible and retains the original artifacts under their pinned parent directory; a replacement directory at the old pathname is never treated as the original parent.

The journal now preserves canonical absolute snapshot/staging parent paths and their directory identities across all Restore events, so a future recovery process has an explicit location to reopen and compare instead of guessing. However, an idempotent restart recovery executor is still not implemented: no code yet reopens those paths after process restart, revalidates snapshot/stage manifests and parent identities, classifies every crash window, resumes or rolls back resources, or performs safe orphan cleanup.

### 5.10 Restore journal state machine and Backup reconcile isolation

The existing schema-1 `backup-operations.jsonl` is reused with an explicit `operation_type=restore` namespace and distinct Restore event names:

- `restore_started` binds immutable operation, plan, archive, member-manifest and root identity digests, expected artifact names, canonical absolute snapshot/staging parent paths and each parent directory's device/inode/mode/UID/GID identity.
- `restore_snapshot` and `restore_stage` record verified artifact digests and size/count evidence.
- `restore_phase` validates transitions among PREPARED, APPLYING, RECOVERY_REQUIRED and terminal COMMITTED/ROLLED_BACK states.
- `restore_resource` has a strict per-resource before/after/step contract for future apply/rollback work; this prepare-only coordinator does not emit resource progress.
- Every JSONL event is newline-terminated, appended under the journal FD lock and fsynced.

State-machine gates reject APPLYING or resource progress before verified snapshot and staging. A recovery operation with those artifacts must explicitly re-enter APPLYING before it can become COMMITTED/ROLLED_BACK; RECOVERY_REQUIRED cannot jump directly to a terminal state.

Backup-only `reconcile` now validates and skips Restore event records rather than interpreting them as Backup archives or deleting Restore evidence. It reports `restore_pending=N`, returns non-zero while any Restore operation is non-terminal, and leaves pending Restore snapshot/stage artifacts and journal records untouched. This is a conservative visibility/refusal mechanism, not a Restore crash-recovery executor.

### 5.11 Read-only recovery artifact inspector added on the work branch

`lib/backup_restore_recovery.py` adds `inspect_restore_operation()`. It is a read-only evidence verifier; it does not resume apply, roll back resources, clean up, rename, chmod/chown or mutate destination paths.

Inputs are explicit: state directory, operation ID, already-open archive FD, typed allowed-root list and the immutable plan supplied/confirmed by the caller. The inspector does not guess an archive path or reconstruct a plan from untrusted journal text.

Verification performed:

- Loads the shared Restore journal and checks that the first event is `restore_started`, the operation ID matches, and the journaled plan/archive/member-manifest/root digests match the supplied immutable plan.
- Revalidates the archive through the same FD and re-runs read-only destination plan validation. A changed archive or changed destination plan fails closed.
- Reopens each journaled snapshot/staging parent path from `/` using descriptor-relative `O_DIRECTORY|O_NOFOLLOW` traversal; compares device/inode/mode/UID/GID with the durable journal identity.
- Reopens each operation-specific snapshot/staging child directory with `O_NOFOLLOW` and compares its identity with the `restore_snapshot`/`restore_stage` event identity.
- Reads the snapshot manifest as bounded canonical JSON, verifies the manifest-file digest and canonical snapshot digest, checks operation/plan/archive/member/root identities and the complete resource inventory.
- Verifies each snapshot blob with streaming SHA-256 using fixed-size `pread` chunks; checks file type, owner, mode, link count, size, before-state digest and exact snapshot directory inventory. It does not load large blobs wholly into memory.
- Verifies the staged tree through descriptor-relative directory FDs against the archive manifest: exact file/directory inventory, fixed owner/modes, size and digest for every file, and journaled counts/byte totals.
- Reopens the operation directories and parent paths after inspection, revalidates the destination plan again and rereads the journal. If the artifact tree, destination plan or journal changed during inspection, it refuses the result.
- Returns `recoverable_evidence_verified=true` only when both snapshot and stage events exist and verify for a PREPARED/RECOVERY_REQUIRED operation. It always returns `apply_ready=false`.

The test suite includes: verified PREPARED evidence; proof that inspection leaves the journal, snapshot, stage and destination bytes unchanged; snapshot blob tampering; staged file tampering; FIFO substituted for a staged regular file; operation-root inode replacement; parent symlink replacement; missing staging evidence after a snapshot-only RECOVERY_REQUIRED operation; and simulated journal drift between initial and final reads.

This is not yet a restart recovery executor. It does not discover the archive FD or immutable plan automatically after reboot, decide whether to resume/rollback resource changes, execute rollback, or clean up orphan artifacts. Terminal operations are summarized without re-verifying historical artifacts. The caller must explicitly supply the original archive FD and plan; until archive-source discovery and end-to-end recovery are reviewed, inspector output is diagnostic evidence only and must not authorize writes.

## 6. Required Restore architecture — design only, not implemented

The following is the minimum proposed contract. It is not a claim that the current code performs these stages.

### 6.1 Observe

- Open the selected archive once with no-follow semantics; retain the descriptor for the whole operation.
- Capture archive device/inode/size/mtime and SHA-256; require the same opened object and digest through validate, plan, confirm, revalidate and stage.
- Open each configured destination root as a directory descriptor with no-follow semantics; record device, inode, owner, mode and mount/filesystem identity.
- Enumerate the validated archive manifest and determine exact resources that would be written. Do not infer targets from arbitrary user-provided paths.
- For every existing target, capture type, device/inode, link count, UID/GID, mode, size, timestamps and content fingerprint. Reject unexpected types and hard-linked targets unless a separately reviewed safe policy exists.
- Record missing parents and all directory identities needed to safely reach each target.

### 6.2 Validate and Plan

Construct an immutable Restore plan containing at least:

- operation ID;
- exact archive identity, format/schema version and SHA-256;
- exact member manifest (normalized path, type, size, content digest);
- resolved destination root IDs and filesystem identities;
- exact destination paths and their existing/missing state;
- fingerprints and metadata for every existing destination;
- ownership/mode policy decisions per resource;
- expected post-restore digests and metadata;
- excluded entries, conflicts and limitations;
- current-state backup destination and retention requirements.

Canonicalize and digest the entire plan. Confirmation must identify this exact digest. A changed archive, root identity, destination inventory, ownership or permission state invalidates the plan.

A schema/version marker and explicit manifest are required before treating an archive as a long-lived Restore interchange format. The existing tar file alone does not provide the required trusted per-file manifest.

### 6.3 Confirm and revalidate

Confirmation must be interactive and bound to the exact plan digest; global assume-yes flags must not bypass it.

After confirmation and under the Restore/create serialization lock:

- Re-check the opened archive identity and SHA-256.
- Re-check every root descriptor and expected root pathname identity.
- Re-check all target types, inode/device/link counts, owners, modes and content fingerprints.
- Re-check parent directory identities and ensure no symlink traversal or unexpected path overlap.
- Re-check free-space and staging limits.
- Refuse stale plans. The operator must obtain and confirm a new plan; no implicit plan mutation is allowed.

A root or target mismatch before the first destination change is a clean fail-closed refusal. A mismatch after an apply step has begun requires journaled recovery analysis, not a generic failure.

### 6.4 Current-state backup

Before any target mutation:

- Build a restore-operation-specific backup of every resource that can be changed, including resources that currently do not exist (record absence explicitly).
- Capture the same target identities/fingerprints as the approved plan.
- Write the snapshot into a private, operation-specific, non-overwriting location.
- Fsync files and directories; calculate the snapshot digest; read the snapshot back and verify it.
- Record operation ID, exact resource inventory, before fingerprints, and backup identity/digest in the journal.
- Keep this material after every ambiguous result and until commit/rollback terminal state is durably verified.

Do not simply call the public `create_backup()` function as the rollback snapshot. That function backs up the configured broad source set, owns its own lock lifecycle and create-oriented journal semantics, and is not yet bound to the Restore operation's exact destination manifest. Reuse only extracted low-level code whose contract can be independently verified without weakening create behavior.

### 6.5 Stage extraction

Never extract directly into production destinations and do not use `tarfile.extractall()`.

- Create a private operation staging area with mode 0700, unique operation identity, strict owner/type/link-count checks and no-follow descriptor-relative traversal.
- Validate every member and all path components before creating any staged object.
- Create only regular files and directories using descriptor-relative operations (`openat`/equivalent, `O_NOFOLLOW`, `O_EXCL`, `O_DIRECTORY` as applicable).
- Apply bounded writes, enforce total/per-file/member count limits again, fsync each file and required directories, and read every staged file back.
- Verify staged manifest, sizes and content digests against the approved plan.
- Ensure publication material is on the same filesystem as its corresponding destination resource, or perform a separately verified same-filesystem staging copy before apply. A staging directory under `STATE_DIR` alone does not prove same-filesystem rename safety.
- Do not trust archive UID/GID/mode. Apply only the policy-approved staged metadata.

Staging must remain available until commit or rollback is terminal and verified. Failed cleanup must not erase the only recovery copy.

### 6.6 Apply and verify

- Use deterministic ordering of exact manifest resources.
- Never overwrite an unplanned or foreign resource.
- Use descriptor-relative operations only after root and parent descriptors are pinned.
- Re-check the expected old state immediately at the publication boundary. A pathname check followed by an ordinary rename is not sufficient against a concurrent target replacement.
- Journal the intent and result for each resource, including the before/after fingerprints and the durable last completed step.
- Fsync staged files and containing directories before publication, and fsync destination directories after publication.
- Read destinations back through pinned descriptors and verify exact expected content/type/metadata after each publication.
- Track resources that were absent before the operation separately from resources that existed. Do not delete unplanned files or files that appeared concurrently.
- Do not claim multi-file atomicity. A series of atomic single-file renames is still a multi-step operation with possible intermediate states.

The publication primitive must explicitly handle concurrent target replacement. If the implementation cannot prove that the displaced object is the exact object described by the plan, it must stop and enter recovery handling without overwriting the unknown object.

### 6.7 Journal and recovery

The existing journal is append-only, private and durable for Backup creation, but its current schema/events only describe archive creation. It must not be treated as a completed Restore transaction journal.

Before extending it, define a backward-compatible record contract that distinguishes create operations from restore operations. Old create records must remain readable and create reconciliation must never misinterpret restore events. A separate duplicate journal should not be introduced unless compatibility analysis shows the existing format cannot be safely extended.

Minimum Restore phases:

- `PREPARED`: archive/plan/current-state backup/staging validated; no destination changes.
- `APPLYING`: at least one resource may have changed; journal records per-resource progress.
- `COMMITTED`: all destinations read back and verified; terminal record durably published.
- `ROLLED_BACK`: all changed resources restored to before state and read back.
- `RECOVERY_REQUIRED`: state is ambiguous or rollback/read-back/fsync failed; preserve journal, current-state backup and staging.

Recovery must inspect actual destination state and compare it with recorded before/after fingerprints. It must tolerate the crash window after a rename but before the matching journal append. It must never blindly replay an apply step or overwrite a state that matches neither the expected before nor after fingerprint.

Rollback order is the reverse of apply order. Each rollback step is journaled and read back. If a target is already at its before fingerprint, the step is complete; if it is at its after fingerprint, restore from the verified current-state backup; if it matches neither, keep `RECOVERY_REQUIRED` and preserve evidence. Re-running recovery must be idempotent.

A failed fsync or failed journal append is an uncertain durability boundary. Re-open and inspect through pinned descriptors; never assume that the preceding rename did or did not persist. Preserve recovery material until a terminal state is proven.

### 6.8 Report

Return a result that distinguishes at least:

- validation/plan refusal before mutation;
- committed and verified Restore;
- rolled back and verified Restore;
- recovery required with operation ID and retained evidence locations.

Never translate `RECOVERY_REQUIRED` into an ordinary failed status. No service restart/reload or runtime health operation belongs in this Restore task.

## 7. Fault-injection and regression matrix

Legend: **EXISTING** = a related existing regression exists; **MISSING** = required Restore coverage does not exist; **NOT RUN** = not executed during this audit.

| Area | Required scenario | Current evidence/status |
|---|---|---|
| Archive | traversal, absolute, out-of-root | EXISTING |
| Archive | symlink and hard-link entries | EXISTING |
| Archive | FIFO and special entry rejection | FIFO EXISTING; device/socket coverage MISSING |
| Archive | special permission bits | setuid EXISTING; full mode-bit matrix MISSING |
| Archive | duplicate names and file/parent collision | exact duplicate and file ancestor EXISTING; normalized-name variants MISSING |
| Archive | compressed/per-file/total/count/path ceilings | EXISTING |
| Archive | malformed archive | malformed input EXISTING; valid-archive truncation offsets MISSING |
| Archive | in-place archive mutation after read-only preview | Tested through the retained archive FD; revalidation rejects the mutation |
| Plan | destination root replacement/symlink substitution | Symlink rejection and replacement by a distinct directory inode at the same path are tested |
| Plan | target content/owner/mode change after preview | Content and mode drift tested; UID/GID/parent-chain fault matrix incomplete |
| Plan | archive digest change after preview | In-place mutation of the already-open archive object is tested and fails revalidation |
| Plan | stale confirmation rejection | Read-only plan revalidation rejects stale digests; interactive confirmation flow MISSING |
| Plan | unapproved target outside allowlist | Validator allowlist plus plan-level file-root-descendant rejection |
| Journal | Restore event ordering and PREPARED/APPLYING/recovery/terminal transitions | Implemented and tested, including immutable artifact parent path/identity fields across events |
| Prepare | start → snapshot → stage → PREPARED ordering and failure evidence | Implemented and fixture-tested; apply_ready remains false |
| Prepare | symlink alias for artifact parent path | Rejected before journal start; fixture-tested |
| Prepare | artifact parent pathname replaced after stage creation | Revalidation refuses PREPARED, records RECOVERY_REQUIRED and retains the stage under the original pinned parent; fixture-tested |
| Recovery | reopen and verify recorded snapshot/staging parents after process restart | Parent paths/identities are now durable journal fields; recovery executor/reopen-and-verify behavior remains MISSING |
| Staging | stage write failure / ENOSPC | Injected write failure is tested and partial evidence retained; ENOSPC-specific simulation MISSING |
| Staging | stage fsync failure | Injected fsync failure is tested and partial evidence retained |
| Staging | stage path/parent substitution | Final staging directory entry identity is checked; concurrent substitution injection MISSING |
| Staging | staged manifest/read-back mismatch | Successful full manifest/read-back verification tested; injected post-write tampering MISSING |
| Publication | destination type/link-count/ownership revalidation | MISSING |
| Publication | failure before first publication | MISSING |
| Publication | failure after first publication | MISSING |
| Publication | failure between publication and journal update | MISSING |
| Publication | fsync uncertainty after rename | MISSING |
| Publication | preservation of unplanned/foreign files | disabled-restore test protects current fixture; apply behavior MISSING |
| Recovery | interruption before apply | MISSING |
| Recovery | interruption between resource changes | MISSING |
| Recovery | partial rollback and read-back failure | MISSING |
| Recovery | malformed/truncated shared JSONL journal | Existing reader fails closed on incomplete trailing records; Restore-specific crash/recovery matrix MISSING |
| Recovery | legal/illegal Restore phase transitions | Implemented and tested through PREPARED/APPLYING/RECOVERY_REQUIRED/terminal transitions |
| Recovery | Backup reconcile sees pending Restore operation | Implemented and tested: reports restore_pending and leaves Restore evidence unchanged |
| Recovery | artifact parent path/device/inode available after restart | Journal persists parent and operation-root identities; read-only inspector reopens/verifies them; restart recovery executor MISSING |
| Recovery | snapshot manifest/blob integrity after restart | Read-only inspector verifies canonical manifest and streaming per-blob SHA-256; tested |
| Recovery | staged tree inventory/digests after restart | Read-only inspector verifies exact staged tree against archive manifest; tamper/FIFO/root replacement tests |
| Recovery | journal/archive/plan drift during inspection | Final journal reread, archive/plan revalidation and second artifact pass; journal drift fixture tested |
| Recovery | repeated recovery from RECOVERY_REQUIRED | Inspector can verify evidence only; no recovery executor; MISSING |
| Recovery | cleanup only of confirmed owned orphan resources | No recovery cleanup; MISSING for Restore |
| Current-state backup | before-state blob/manifest digest and read-back | Implemented and tested for successful private snapshot fixtures |
| Current-state backup | write failure / fsync failure | Injected write and fsync failure tests verify partial evidence is retained |
| Current-state backup | target content/metadata drift during snapshot | Pre/post plan revalidation and per-file before-digest check implemented; concurrent race injection remains incomplete |
| Current-state backup | Restore start/snapshot journal linkage | Implemented and tested by journaled prepare coordinator; does not yet constitute crash recovery |
| VM acceptance | end-to-end multi-resource rollback on disposable VM | NOT RUN / required gate |

Existing Backup-create fault injections remain valuable and must not be deleted. They do not prove Restore safety.

## 8. Existing test runners and exact integration handoff

The integration branch currently runs:

- Fast/static: `python3 tests/backup-archive-validation.py` (also retains the compatibility shim).
- Integration/filesystem: `bash tests/backup-dry-run.sh`, `timeout 120s bash tests/backup-restore-safety.sh`, `python3 tests/backup-operation-journal.py`, and `bash tests/backup-create-fault-injection.sh`.

Current `tests/test-manifest.json` includes the archive validator, backup dry-run and backup-restore-safety entries. It does **not** currently have separate manifest entries for `tests/backup-operation-journal.py` and `tests/backup-create-fault-injection.sh`, although the integration runner already invokes both.

Do not edit shared runners or the manifest in this branch. When integrating the Restore implementation, the integrator should register these existing tests using unique IDs:

- `backup-operation-journal` → `tests/backup-operation-journal.py`, area `backup`, suite `integration`, evidence level `local_filesystem`, requires `python3`.
- `backup-create-fault-injection` → `tests/backup-create-fault-injection.sh`, area `backup`, suite `integration`, evidence level `local_filesystem`, requires `bash` and `sudo` (the test runs as root when already root, otherwise uses non-interactive sudo).

Add dedicated Restore tests for archive descriptor binding, plan/revalidation, stage extraction, publication, journal recovery and rollback. Register new tests in the common manifest/runners only in the integration branch after ownership coordination. Keep all existing tests.

Required commands after the code slice exists:

```bash
python3 tests/backup-archive-validation.py
bash tests/backup-dry-run.sh
timeout 120s bash tests/backup-restore-safety.sh
python3 tests/backup-operation-journal.py
bash tests/backup-create-fault-injection.sh
python3 -m py_compile lib/backup_archive.py lib/backup_operation_journal.py <new restore modules> <new restore tests>
bash -n modules/07-backup.sh
bash tests/ci-fast.sh
bash tests/ci-integration.sh
git diff --check
```

These commands were **not run locally**. The runtime container could not resolve GitHub to clone/fetch the repository; CI results for the latest branch HEAD are tracked separately and are not represented as local test execution.

## 9. Current CI evidence

### Baseline integration HEAD

The GitHub Actions runs associated with the source/base integration HEAD `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb` were:

- [Push shell checks #49908558217](https://github.com/brusvv/server-deployment/actions/runs/49908558217) — SUCCESS.
- [PR shell checks #49908572343](https://github.com/brusvv/server-deployment/actions/runs/49908572343) — SUCCESS.
- [PR migration/API fixtures #49908572361](https://github.com/brusvv/server-deployment/actions/runs/49908572361) — SUCCESS.

### Earlier code/test baseline

Code/test HEAD: `3b1d9de2a93bfd6fbe21f2062eea08cda91ba347`.

- [Push shell checks #49925323059](https://github.com/brusvv/server-deployment/actions/runs/49925323059) — Fast/static SUCCESS; Integration/filesystem SUCCESS.
- [PR shell checks #49925332148](https://github.com/brusvv/server-deployment/actions/runs/49925332148) — Fast/static SUCCESS; Integration/filesystem SUCCESS.

### Current artifact-parent-bound code/test HEAD

Code/test HEAD: `934b5b757606f2f995c185e48dc011bb94461c54`.

- [Push shell checks #49927742748](https://github.com/brusvv/server-deployment/actions/runs/49927742748) — Fast/static SUCCESS; Integration/filesystem SUCCESS.
- [PR shell checks #49927758548](https://github.com/brusvv/server-deployment/actions/runs/49927758548) — Fast/static SUCCESS; Integration/filesystem SUCCESS.

The Fast/static archive-validation suite invokes archive, staging, plan, snapshot and journaled-prepare fixtures, including parent path/inode binding and substitution rejection. Integration/filesystem passes the unchanged Backup create/fault-injection/disabled-Restore regressions and the expanded Backup/Restore operation-journal suite.

### Current read-only recovery-inspector code/test HEAD

Code/test HEAD: `55f6ff6f0b3372fe369733ebf9aa30641f870887`.

- [Push shell checks #49931392831](https://github.com/brusvv/server-deployment/actions/runs/49931392831) — Fast/static SUCCESS; Integration/filesystem SUCCESS.
- [PR shell checks #49931400001](https://github.com/brusvv/server-deployment/actions/runs/49931400001) — Fast/static SUCCESS; Integration/filesystem SUCCESS.

The Fast/static archive-validation suite now also invokes `tests/backup-restore-recovery.py`. The recovery suite verifies journaled before-state and staged archive evidence without modifying the destination, and fails closed on tampering, FIFO substitution, parent/operation-root replacement or journal drift.

These CI results prove only the currently registered local/fixture/filesystem regressions. They do not prove Restore apply, rollback, crash recovery or disposable-VM acceptance. No disposable VM acceptance is claimed.

## 10. Blockers and acceptance gates

Restore remains disabled until all of the following are completed and reviewed:

1. Formalize the canonical schema-1 archive/member manifest as a long-lived interchange contract and complete deterministic target mapping review; descriptor-bound manifest generation and target mapping tests exist.
2. Archive FD binding and digest revalidation are implemented and covered by fixture tests.
3. Read-only destination root/parent pinning and target fingerprint revalidation are implemented; add the remaining UID/GID/parent-chain race matrix before apply.
4. Complete and review ownership/mode policy for every target class. Existing targets are preserved; absent targets remain blocked until explicit create policy exists.
5. Descriptor-relative private staging is implemented and fixture-tested.
6. Verified private current-state snapshot is implemented and journal-linked through prepare; it is not yet a rollback/recovery executor.
7. Durable operation-scoped input bundle and restart rediscovery are implemented: `restore_started` binds the private input directory identity and archive/plan hashes; `rediscover_restore_operation()` reopens the input bundle without the prior archive FD or in-memory plan. The PREPARED restart case is fixture-tested. This is input/evidence rediscovery only; it does not yet classify or execute APPLYING crash windows.
8. A descriptor-relative, destination-local publication primitive exists for existing regular single-link files. It uses pinned directory descriptors, `O_NOFOLLOW`/`O_EXCL`, read-back checks and `renameat2(RENAME_EXCHANGE)`. Absent targets remain blocked. The primitive is not yet integrated with a journal-driven Restore executor; final-syscall external replacement is treated as `RECOVERY_REQUIRED` with evidence preserved and still requires end-to-end acceptance.
9. The shared journal has a per-resource event schema and validated intent/ready/applied/rollback/recovery transitions with immutable before/expected/observed/counterpart identities. No Restore apply coordinator currently emits these resource events or connects them to publication. Reverse-order transaction rollback and restart-safe recovery execution remain MISSING.
10. Fixture fault injection covers durable input rediscovery, archive/plan/snapshot/stage tampering, publication/read-back crash after atomic exchange, repeated primitive apply/rollback, absent target refusal, symlink/hardlink refusal, parent substitution and a controlled final-syscall race. The full crash matrix for every journal intent/result boundary and end-to-end partially applied recovery remains MISSING.
11. Push and PR Fast/static plus Integration/filesystem CI passed on exact source HEAD `9d4946a747077efc40e371644a13fa62eda1cef2` (run IDs and jobs are recorded in section 13). These checks do not prove transaction executor correctness or VM acceptance.
12. Disposable-VM interruption/recovery acceptance remains MISSING. Until that is complete, do not claim full Restore acceptance or enable Restore in any UI/production path.

### Safe current behavior

- Keep `restore_backup()` fail-closed.
- Keep Restore out of Management UI and action registry.
- Do not create a pre-restore backup by calling the existing generic Backup function as a substitute for a Restore transaction.
- Do not extract production backups or mutate a production VPS as part of testing.
- Preserve all backup-create code and current fault-injection tests unless a concrete regression requires a separate reviewed change.
- Do not restart or reload services as part of Restore.

## 11. Roadmap update recommendation for the integration agent

In the common Execution Guide / roadmap (maintained by the integration agent, not this branch):

- Keep Backup creation marked as an existing completed/maintained workflow, subject to its own regression suite.
- Keep Restore marked **disabled / not accepted**, not "implemented" or "ready".
- Split Restore into the gates listed in section 10: archive identity+manifest, pinned destination roots, ownership policy, staging, current-state snapshot, journal phases, apply/rollback/recovery, fault injection, disposable-VM acceptance.
- Add an explicit rule that green Fast/static and Integration/filesystem CI does not replace disposable-VM Restore acceptance.
- Preserve the instruction not to expose the Restore menu/action until every gate is accepted.
- Record this checkpoint as the Backup / Restore workstream evidence; do not broaden the general roadmap or edit shared indexes in the agent branch.

## 12. Historical checkpoint status — 2026-12-18 (superseded)

The preceding checkpoint was written before the journal-driven executor landed. Its description of Apply / Recovery / Rollback as wholly missing is historical and is superseded by the adversarial audit below. Earlier architecture inventory, safety decisions and test evidence remain part of the project history.

## 13. Adversarial audit checkpoint — 2026-12-19

### Git state and provenance

- Repository: \`brusvv/server-deployment\`.
- Work branch: \`feature/backup-restore-transaction-lifecycle\`.
- Exact source/test HEAD: \`417aa37dbf10e03dd171be92cf7f2f1f1d11a89c\`.
- Integration branch: \`feature/mtproxyl-haproxy-nginx-inspector\`.
- Integration HEAD: \`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36\`.
- Merge base: \`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36\`.
- Work branch comparison: 128 commits ahead, 0 behind integration.
- PR [#32](https://github.com/brusvv/server-deployment/pull/32): OPEN / DRAFT; not merged.
- No force push, branch reset or history rewrite was used.

### Exact-head CI

Both workflows ran against exact HEAD \`417aa37dbf10e03dd171be92cf7f2f1f1d11a89c\`:

| Workflow | Run | Fast/static job | Integration/filesystem job | Result |
|---|---:|---:|---:|---|
| Push | [50436297805](https://github.com/brusvv/server-deployment/actions/runs/50436297805) | \`155621728545\` | \`155621728767\` | SUCCESS / SUCCESS |
| PR | [50436302012](https://github.com/brusvv/server-deployment/actions/runs/50436302012) | \`155621780609\` | \`155621780874\` | SUCCESS / SUCCESS |

The Fast/static logs explicitly include:
- \`Journal-driven Restore Apply / Recovery / Rollback fault tests passed.\`
- \`Unified backup archive validation tests passed.\`
- \`Fast/static suite passed.\`

The Integration/filesystem jobs also completed successfully. These are CI fixture/filesystem checks, not disposable-VM acceptance.

### Executor review

The implementation is a journal-driven, rollback-to-before transaction executor. It does not blindly resume the forward Apply sequence after restart.

Relevant modules:
- \`lib/backup_restore_executor.py\` — \`run_restore_apply()\`, \`recover_restore_operation()\`, \`rollback_restore_operation()\`.
- \`lib/backup_operation_journal.py\` — Restore event validation, transitions and per-resource state projection.
- \`lib/backup_restore_publication.py\` — destination-local no-follow staging swap, atomic exchange, read-back classification and inverse exchange.
- \`lib/backup_restore_recovery.py\` — read-only snapshot/stage evidence verification and durable restart rediscovery.
- \`lib/backup_restore_inputs.py\` — persistent operation-scoped archive/plan bundle.

Apply requires explicit \`confirmed=True\`, acquires the shared Backup/Restore operation lock, reloads the durable archive and plan, verifies snapshot/staging, validates every target before the first destination mutation, appends \`APPLYING\`, and then emits per-resource \`apply_intent → apply_ready → applied\` records. A final independent pass verifies every resource before \`COMMITTED\`.

Recovery reloads the archive and immutable plan using only the durable state directory and operation ID, verifies the snapshot/staging evidence, binds every resource journal entry back to its exact planned index/path/type/before fingerprint/after digest/snapshot blob/swap name, and examines the actual destination/swap pair. It rolls back only states that match a known before/after exchange state, in reverse manifest order. It never resumes Apply automatically.

### Audit fixes landed and regression coverage

Two transaction/journal defects found during adversarial review were fixed and have dedicated regression coverage:

1. **Missing terminal result for a resource proven not to have been published.**
   - A crash before intent or after intent but before swap creation could be safely classified as \`not_applied\`, but previously the per-resource projection could remain at \`apply_intent\` even though the transaction was rolled back.
   - Added the explicit \`not_applied\` resource result, with independently read target identity and no inferred swap identity.
   - Added \`before_state_verified\` for the different case where the original before-state inode/content/metadata is present and the operation swap is absent after an Apply had a known expected replacement identity.
   - Recovery now emits these results before a \`ROLLED_BACK\` terminal transition. Unknown state is not converted into either result.

2. **Terminal phase could be recorded without a complete per-resource result set.**
   - Journal validation now requires the number of resource results to match the verified staged file count.
   - \`COMMITTED\` requires every staged file resource to have \`applied\`.
   - \`ROLLED_BACK\` requires every staged file resource to have \`rolled_back\`, \`not_applied\`, or \`before_state_verified\`.
   - A test proves that a durable \`apply_intent\` alone cannot close a transaction as either \`COMMITTED\` or \`ROLLED_BACK\`.

3. **Journal entries must remain bound to the immutable plan.**
   - Before Apply/Recovery proceeds, journal resource indices and all immutable resource fields are compared with the durable plan.
   - A regression mutates otherwise valid JSONL resource paths and proves that Recovery refuses before destination mutation.

The test suite also exposed a missing Recovery branch for \`before_state_verified\`; that branch was added and verified on the final exact HEAD. An intermediate Fast/static run failed on a non-hex test operation ID, which was corrected; a subsequent run exposed the missing branch, which was fixed. The final two exact-head runs above are green.

### Crash and fault-injection matrix

All listed cases below are local disposable-fixture tests, not VM power-loss tests.

| Boundary / adversarial condition | Expected outcome | Evidence |
|---|---|---|
| Apply without explicit confirmation | Refuse before phase or target change | Executor test |
| \`PREPARED → APPLYING\` and normal multi-file Apply | Intent, ready, applied per file; independent sweep; commit | Executor test |
| Crash before \`apply_intent\` | No resource intent inferred; Recovery records \`not_applied\` | Executor test |
| Crash after \`apply_intent\`, before swap creation | Classify actual target + missing swap; \`not_applied\` result | Executor test |
| Crash after swap creation/read-back, before \`apply_ready\` | Reconstruct readiness only from exact digest/size/metadata; otherwise keep ambiguous | Executor test |
| Truncated or damaged partial swap | \`RECOVERY_REQUIRED\`; preserve swap and target | Executor test |
| Crash after \`apply_ready\`, before exchange | Classify as prepared; no blind re-apply; rollback remains idempotent | Executor test |
| Crash after exchange syscall, before helper read-back | Rediscover target/swap pair as applied; rollback | Executor + publication tests |
| Crash after publication helper read-back, before \`applied\` event | Rediscover from filesystem, not intent; rollback | Executor test |
| Crash after multiple applied resources | Fresh Python process reopens durable bundle after original FDs close and original archive path is removed; reverse-order rollback | Executor test |
| Crash after \`rollback_intent\`, before exchange | Retry Recovery without duplicate exchange | Executor test |
| Crash after rollback exchange syscall | Re-read target/swap pair and complete rollback journal result | Executor test |
| Crash after rollback read-back, before \`rolled_back\` record | Record result from actual before/after pair without exchanging a second time | Executor test |
| Crash after \`rolled_back\`, before transaction terminal | Re-enter Recovery, skip already rolled-back resource, verify remaining state | Executor test |
| Crash before rollback terminal record | Re-verify all resources before writing \`ROLLED_BACK\` | Executor test |
| Second Recovery after terminal rollback | Return already-terminal result; no destination changes | Executor test |
| External target byte/metadata change | Preserve external object; mark \`RECOVERY_REQUIRED\`; rollback only independently proven other resources | Executor test |
| Target replaced by FIFO | Nonblocking no-follow inspection; preserve FIFO; \`RECOVERY_REQUIRED\` | Executor/publication tests |
| Symlink/hardlink destination or staged input | Refuse without following or mutating linked object | Publication/plan tests |
| Parent pathname replaced or symlinked | Refuse descriptor/path identity mismatch | Publication/recovery tests |
| Operation swap name already owned by another object | Refuse; do not overwrite collision | Executor/publication tests |
| Journal resource path rebound away from plan | Reject before destination mutation | Executor test |
| Durable staging input tampered | Refuse recovery; preserve targets/evidence | Executor/recovery tests |
| Durable archive/plan/snapshot tampered | Evidence verification fails closed | Recovery/input tests |
| Missing target / absent parent | Apply remains blocked; no creation | Plan/executor/publication tests |
| Target substitution at final exchange boundary | Post-read-back detects unexpected state; return \`RECOVERY_REQUIRED\`; preserve observed objects | Publication race fixture |

The executor suite is invoked by \`tests/backup-archive-validation.py\`, which is already the registered Fast/static entry point. No duplicate test registration was added. Existing archive, staging, plan, snapshot, prepare, publication, recovery and Backup creation/fault-injection tests remain present. \`tests/test-manifest.json\` and common CI runners were not modified.

### Transaction guarantees currently implemented

- Restart rediscovery uses the durable operation ID, JSONL journal and operation-scoped archive/plan bundle; it does not depend on the original archive FD or in-memory plan.
- Resource intent is durable before destination-local swap creation.
- \`apply_ready\` is written only after the swap has been created and verified.
- An \`applied\` result is written only after independent destination/swap read-back.
- Rollback uses reverse manifest order and the destination-local counterpart created by the atomic exchange.
- Recovery is retryable and idempotent for known exchange states. It retains snapshot, stage and swap evidence; no cleanup of unknown resources is performed.
- Journal terminal state is guarded by resource result completeness and exact staged file count.
- Existing directories are verified but not modified.
- Existing regular, single-link file targets only. Their owner/group/mode are preserved; archive metadata is not applied.
- Absent files, absent parents and directory creation remain unsupported and blocked.

### Unresolved guarantees and residual risks

1. **Final target substitution race is not eliminated.** Linux \`renameat2(RENAME_EXCHANGE)\` is descriptor-relative and atomic for the two names, but it does not provide a kernel compare-and-swap predicate for the expected target inode. A non-cooperating actor can replace the target after the final preflight and before the exchange syscall. Post-read-back detects the unexpected exchange pair and Recovery refuses to overwrite an unknown state; however, this is detection and evidence preservation, not a proof that external content can never be briefly displaced at that exact race boundary. The controlled publication fixture covers classification and preservation, not a kernel CAS guarantee. This remains a major production-acceptance blocker.

2. **Torn JSONL append fails closed.** A truncated/incomplete trailing journal record is retained and causes inspection/recovery to refuse. There is deliberately no automatic truncation or repair because the record boundary and mutation result may be ambiguous. A documented, separately reviewed journal repair procedure is still required for this failure mode.

3. **Recovery requires verified durable input, snapshot and staging evidence.** The current loader also verifies the staged tree before rollback. If staging evidence is damaged, recovery refuses even when a particular rollback may not need staged bytes. This is conservative and preserves safety, but it can require operator intervention where the before-state snapshot/swap pair otherwise exists.

4. **No true power-loss test has been executed.** CI and subprocess fixtures do not prove filesystem persistence after guest hard reset or host power loss. They do not prove every filesystem/mount implementation honours the expected fsync/rename durability contract under power failure.

5. **Mid-copy crash and low-level short-write/fsync crash windows are not exhaustive at transaction level.** Partial swap classification is tested by damaging the swap after its creation boundary; the current executor fault hook does not inject a hard process kill at every individual write/fsync inside the copy loop.

6. **Directory and absent-target creation are intentionally out of scope.** No new directory/file, ownership or permission policy is enabled.

### Disposable-VM acceptance

**STATUS: NOT RUN.**

The separate procedure is in:
\`docs/07_repository_audit/BACKUP_RESTORE_DISPOSABLE_VM_ACCEPTANCE.md\`.

It specifies an isolated disposable VM and dedicated throwaway virtual disk, fresh-process recovery after fault injection, a hard-reset/reboot pass, external-actor and substitution cases, evidence capture, and required acceptance outcomes. The runbook is a procedure, not evidence that acceptance was executed. VM acceptance must remain a separate required gate.

### Safety state and decision

- Restore remains **DISABLED** and fail-closed.
- No CLI, Management Menu, action registry or production workflow wiring was added.
- No production VPS, live service, production filesystem/disk, real backup, database, Docker volume, firewall or configuration was touched.
- No existing backup, snapshot, staging or ambiguous transaction artifact was deleted.
- Client Whitelist and Ownership files were not changed.
- No PR merge was performed.

**Decision: IMPLEMENTATION / FIXTURE AUDIT PASSED; RESTORE NOT ACCEPTED.** Exact-head Push and PR CI are green, but the final exchange TOCTOU, torn journal tail handling, staging dependency for Recovery and absence of disposable-VM power-loss acceptance remain blockers. Keep Restore disabled until these are resolved or explicitly accepted through the required review process and the VM gate passes.
