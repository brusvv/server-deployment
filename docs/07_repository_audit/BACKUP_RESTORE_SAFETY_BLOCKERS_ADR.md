# Backup / Restore safety blockers — architecture decision record

**Status:** PROPOSED — no implementation selected  
**Updated:** 2026-12-20  
**Repository:** `brusvv/server-deployment`  
**Work branch:** `feature/backup-restore-transaction-lifecycle`  
**PR:** [#32](https://github.com/brusvv/server-deployment/pull/32), OPEN / DRAFT / unmerged  
**Branch HEAD reviewed:** `416c512cdb715ad768ac25a69daa022c73ccbd0d`  
**Code/test HEAD recorded by PR #32:** `b9c5768dd015c694d3b6bbf984bb0d87e9d8399b`  
**Integration baseline:** `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`

> This ADR is an analysis and decision gate. It does not change Restore behavior, enable Apply/Recovery, register a mutating action, or authorize VM/production execution. Restore remains **DISABLED / NOT ACCEPTED**.

## 1. Decision summary

The current implementation provides a carefully constrained, destination-local publication primitive and rollback-oriented recovery for existing regular single-link file targets. It is not yet possible to claim all of the following at once:

1. an existing destination entry can never be displaced by a non-cooperating actor at the final exchange boundary;
2. a torn JSONL journal can be authenticated and safely resumed or repaired;
3. no second process shares the Restore effective UID;
4. filesystem durability survives guest/host power loss on any currently claimed filesystem.

The current code detects and preserves several uncertain states, but detection after an atomic namespace operation is not the same as preventing an unauthorized exchange. A local journal hash chain would improve corruption detection but would not create an independent trust anchor when the journal and chain are writable by the same principal.

**Decision for the current release:** retain the existing fail-closed behavior. Do not truncate or reconstruct a torn journal. Do not claim kernel expected-inode CAS. Do not publish a supported filesystem list. Keep Restore inaccessible from CLI, menu, action registry and production workflows.

A later implementation proposal must first choose and approve a narrower threat model or introduce an independently protected witness/namespace broker. Any implementation must then pass the disposable-VM matrix in §8.

## 2. Reviewed evidence and exact artifacts

The following files were read on the branch HEAD above. The blob SHAs identify the reviewed contents.

| Artifact | Blob SHA | Relevant evidence |
|---|---|---|
| `lib/backup_restore_publication.py` | `29062c399ebb2e84e0644221cf478d0fab81c2c9` | Descriptor-relative preparation, destination-local swap, `renameat2(RENAME_EXCHANGE)`, pre/post classification and rollback |
| `lib/backup_restore_executor.py` | `be19b40f660dcdf9239acd66bf847744b4e5892e` | Journal-driven Apply and rollback-to-before Recovery; rejects EUID 0 and non-zero capability sets |
| `lib/backup_operation_journal.py` | `f1c3a7244af28fb31cd427057b147b131f69cbda` | Schema-1 append-only JSONL records, flock, write-all loop, file fsync and state-directory fsync |
| `lib/backup_journal_repair.py` | `f982ed9d998b902ea9358dc9678dc7ebab1a09a9` | Read-only torn-tail diagnosis and byte-exact forensic preservation; no truncation implementation |
| `docs/07_repository_audit/BACKUP_RESTORE_REFACTORING_CHECKPOINT.md` | `74c05ef7511fb5af5c937204b22ebc97c902a2ba` | Current trust boundary, CAS limitation, journal disposition and VM status |
| `docs/07_repository_audit/BACKUP_RESTORE_DISPOSABLE_VM_ACCEPTANCE.md` | `ec14820b0d38569a934ef4a6435e2f5a5a4e931e` | Prepared filesystem/crash matrix and guest hard-reset requirements |

The checkpoint records the following evidence boundary: fixture, subprocess-exit and GitHub CI tests are not guest power-loss tests. No filesystem type has passed disposable-VM durability acceptance.

## 3. Threat model and invariants

### 3.1 Protected assets

- Existing destination file bytes and metadata.
- Destination namespace entries, including the original target and transaction swap.
- Immutable archive/plan inputs and before-state snapshot.
- Journal ordering and per-resource intent/result evidence.
- Recovery evidence needed after process or guest interruption.

### 3.2 Actors and trust boundaries

| Actor | Current treatment | What the application can prove |
|---|---|---|
| Different unprivileged UID | Constrained by ancestor ownership/sticky checks and private destination permissions | Several ordinary replacement/write paths are rejected; this is not a universal hostile-kernel guarantee |
| Restore process | Expected to use a dedicated non-login UID with no Linux capabilities | Current process EUID and CapEff/CapPrm/CapAmb are checked; root or capability-bearing execution is refused |
| Other process sharing Restore UID | **Not excluded by the application** | Same-UID processes can pass DAC checks and mutate the same namespace |
| Root or equivalent privileged process | Outside the protection of DAC checks | A privileged actor can bypass ordinary file permissions and race namespace operations |
| Hypervisor/storage failure | Not established by fixture CI | Requires actual guest hard-reset evidence on a dedicated persistent virtual disk |

The implementation must not claim protection against an actor that can bypass the operating system's access-control boundary unless a separate trust mechanism actually provides that guarantee.

### 3.3 Invariants that remain mandatory

- Unknown or ambiguous target/swap states are preserved and classified `RECOVERY_REQUIRED`.
- Recovery never infers success from a journal intent/result gap alone.
- Rollback is performed only when the observed target/swap pair matches a journaled and independently verified before/after state.
- Multi-resource rollback is reverse-order and per-resource.
- No cleanup of uncertain stage, swap, snapshot or journal evidence.
- A successful command exit code is not state evidence; read-back is mandatory.
- Restore stays unavailable to operator-facing mutation surfaces until all required gates pass.

## 4. Existing-target publication: expected-inode CAS is not provided

### 4.1 What the code currently does

The current publication path:

1. Opens the destination parent through descriptor-relative, no-follow traversal.
2. Verifies the pinned parent identity and private ownership/mode.
3. Reads and hashes the existing regular single-link target.
4. Copies verified staged bytes into a destination-local swap created with `O_CREAT | O_EXCL | O_NOFOLLOW`.
5. Verifies the swap bytes and metadata, then performs file and parent durability steps.
6. Classifies the target/swap pair twice immediately before publication.
7. Calls `renameat2(parent_fd, target_name, parent_fd, temporary_name, RENAME_EXCHANGE)`.
8. Fsyncs the parent and independently classifies the resulting target/swap pair.
9. Returns `RECOVERY_REQUIRED` and preserves observed objects when post-exchange classification is unexpected.

The same primitive is used for the inverse exchange during rollback. This is a conservative publication/recovery design, but it does not close the final name-identity race against a process that can mutate the same directory.

### 4.2 Why this is not CAS

`RENAME_EXCHANGE` atomically swaps two existing directory entries. The syscall accepts names and directory descriptors; it does not accept an expected target device/inode/content predicate.

The two preflight observations reduce the interval in which a cooperative or ordinary external change can go unnoticed. They do not make the preflight and exchange one indivisible conditional operation. A same-UID or privileged actor can replace the target name after the last preflight and before the exchange syscall. The exchange may then move the actor's entry to the swap name and publish the prepared file at the target name.

Post-read-back can detect and classify some such outcomes and the implementation retains unexpected evidence. That is detection and forensic retention, not a guarantee that the actor's entry was never displaced.

`RENAME_NOREPLACE` does not solve this existing-target case: it refuses an already occupied destination name; it is not an expected-inode predicate for replacing an existing target. `openat2()` resolution constraints protect path traversal at open time; they do not add an identity condition to a later rename.

**Required wording:** the current code performs an atomic exchange and post-operation classification. It does **not** provide kernel expected-inode compare-and-swap or a general no-displacement guarantee against same-UID/root/privileged writers.

### 4.3 Options

| Option | Guarantee and limitation | Assessment |
|---|---|---|
| A. Keep current exchange and explicitly narrow the threat model | Can be viable when all unprivileged writes are restricted to one exclusive Restore UID, no other process can use that UID, and privileged root is trusted. Still no kernel CAS. | Viable only after an explicit threat-model decision and VM acceptance; does not satisfy protection against hostile same-UID/root actors. |
| B. Introduce a single-writer namespace broker | A separately managed broker owns the destination namespace and performs all publication. Unprivileged callers submit immutable plans; they cannot directly write or rename destination entries. Root remains outside the OS-level guarantee unless separately trusted. | Most practical option for a bounded deployment threat model. Requires a new service contract, IPC authorization, ownership transfer design and its own crash/recovery tests. |
| C. Move to versioned immutable generations plus a controlled active pointer | Reduces multi-file partial publication and allows the application to retain immutable prior generations. The pointer/name switch still needs a defined writer-exclusion and crash model; it does not magically supply expected-inode CAS. | Worth evaluating as a future architecture, not a drop-in syscall fix. |
| D. Claim that descriptor-relative paths or another local check provides CAS | No expected-target predicate is added to the final exchange operation. | Rejected. It would overstate the guarantee. |

### 4.4 Recommended disposition

Do not change the current exchange primitive merely to make the review finding appear closed. First decide whether the supported Restore threat model explicitly excludes hostile same-UID and privileged root writers.

If it does not, evaluate a single-writer namespace broker or another independently enforceable publication boundary. Any proposed design must explain who owns the destination namespace, which principals can write/rename entries, how the broker survives interruption, and how recovery proves each observed object.

## 5. Torn journal: a local hash chain is not an independent witness

### 5.1 Current behavior

The journal is schema-1 JSONL. Append opens the file with append semantics, obtains an exclusive `flock`, writes a complete serialized record using a write-all loop, fsyncs the journal file and fsyncs the state directory.

This protects cooperating appends and improves durability for completed writes. It does not authenticate the last complete record against a writer that can replace or roll back the journal under the same trust domain. A process/guest interruption during a record write may leave a torn trailing line.

The existing repair module:

- reads the journal without modifying it;
- reports byte length, hash, identity, parseable-prefix and tail evidence;
- can create a non-overwriting byte-exact forensic copy and evidence sidecar;
- deliberately refuses journal truncation, including when an unverified external-checkpoint argument is supplied.

A parseable JSONL prefix alone cannot establish that the missing tail was not a post-mutation result or transaction phase/result event. Recovery against a torn or unauthenticated journal remains blocked.

### 5.2 Why a local hash chain is insufficient

A sequence number and per-record SHA-256 chain can detect accidental corruption, record deletion in the middle, or reordering when the previous digest is known. But if the journal and chain are writable or replaceable by the same UID, that actor can rewrite the records and recompute the chain.

A local sidecar checkpoint in the same directory or principal trust domain has the same problem. It can be replaced, rolled back or made inconsistent with the journal. It does not establish an independent append history.

### 5.3 Options

| Option | What it provides | Limitation |
|---|---|---|
| A. Preserve and escalate; do not repair | Retains the exact original bytes and evidence, avoids inventing transaction history. | Recovery remains blocked until an operator has independently resolved the state. This is the current behavior. |
| B. Add only a local sequence/hash chain | Detects some accidental corruption and reordering. | Does not authenticate the latest durable event against same-UID/root modification or replay. It is not enough to authorize truncation or Recovery. |
| C. Add an independently protected monotonic witness | Can authenticate operation ordering and durable intents/results if the witness is outside the Restore UID's write authority and resists rollback/replay. | Requires separate service/key custody, availability semantics, a crash-consistent protocol and independent acceptance. It is a new security dependency, not a local refactor. |

### 5.4 Requirements for any future witness protocol

A future design must, at minimum:

1. Use a witness outside the Restore process's and Restore UID's write authority. A second JSON file in the same state directory is not sufficient.
2. Authenticate operation ID, monotonic sequence, plan digest, resource index, canonical target identity, before-state identity/hash, expected after hash and transaction phase.
3. Durably anchor an intent **before** the corresponding filesystem mutation.
4. Fsync the destination-local swap, perform the exchange, fsync the parent and independently read back target/swap identity and content.
5. Anchor the result only after independent read-back. The witness must detect replay, sequence rollback and reuse of an old operation history.
6. Define every crash window: intent anchored / mutation absent; mutation possibly completed / result not anchored; result anchored / local journal append incomplete; rollback intent anchored / inverse exchange uncertain.
7. Fail closed if an intent cannot be durably anchored before mutation. If the witness becomes unavailable after a mutation may have happened, preserve the namespace and require Recovery to wait for independent evidence; do not infer COMMITTED.
8. Keep the existing before-state snapshot and immutable plan checks. A witness is not a replacement for target/swap classification.

**Recommendation:** retain Option A now. Do not implement Option B and call it a torn-journal repair. Consider Option C only if automatic recovery from a torn journal is a product requirement and the external witness can be operated and tested independently.

## 6. Restore UID exclusivity is an operational prerequisite

The application can inspect its own effective UID and capability sets. It cannot reliably prove that no second process, now or later, shares that UID. Process enumeration is inherently a point-in-time observation and cannot prevent a new same-UID process from starting after the check.

Before any production-like acceptance, deployment must provide evidence of an exclusive Restore principal:

- a dedicated non-login system account used only by the Restore service;
- no interactive shell, SSH key, sudo rule, cron job, unrelated systemd unit or unrelated application using that UID;
- a service definition with explicit `User=` and `Group=`, no supplementary privileged groups, `NoNewPrivileges=yes`, empty capability sets and a narrowly scoped writable path policy;
- exclusive ownership of Restore state, journals, snapshots, staging and destination namespace;
- account, service and process inventory retained as acceptance evidence;
- a controlled lifecycle for starting/stopping the broker/service so no unrelated process can inherit or reuse the identity.

The executor's EUID/capability checks remain necessary defense in depth. They are not proof of UID exclusivity.

If the deployment cannot establish and maintain this operational invariant, the current publication model is not accepted for automatic Restore. If the threat model includes malicious root, the host OS itself is part of the trusted computing base; ordinary DAC and a dedicated UID cannot provide protection from root.

## 7. Filesystem durability and support policy

The current code relies on Linux `renameat2(RENAME_EXCHANGE)`, descriptor-relative operations, regular-file reads/writes, file fsync and parent-directory fsync. Successful fixture execution proves that a CI filesystem accepted those operations; it does not prove ordering or persistence after a hypervisor-level guest hard reset.

### 7.1 Candidate and explicitly unsupported targets

- Local persistent ext4, XFS and Btrfs may be selected as **candidate test filesystems**, not accepted support.
- Overlay/union, tmpfs, NFS/SMB, FUSE, 9p, virtiofs, other network/shared filesystems and unknown filesystem types remain unsupported pending explicit evidence.
- No runtime filesystem/mount-type allowlist currently enforces an accepted set. Do not imply that one exists.

### 7.2 Required filesystem evidence

For every candidate filesystem, record:

- guest kernel, distribution/image, architecture and hypervisor version;
- backing virtual disk identity, virtual controller and snapshot/hard-reset mechanism;
- `findmnt` source, filesystem type, mount options and target;
- `statfs`/mount facts observed by the runner;
- file and parent-directory fsync results;
- target/swap device, inode, link count, ownership, mode and SHA-256 before/after;
- evidence that the disk is dedicated to the disposable test and is not a host bind mount/shared production volume.

A supported filesystem statement is only valid for the exact tested environment and documented mount options. It must not be generalized to another filesystem, kernel, hypervisor or storage stack without additional evidence.

## 8. Required disposable-VM acceptance

The existing procedure in `BACKUP_RESTORE_DISPOSABLE_VM_ACCEPTANCE.md` is the authoritative execution matrix. This ADR makes the decision criteria explicit.

### 8.1 Mandatory environment

- Fresh disposable Linux VM and a new dedicated persistent virtual disk.
- Synthetic filesystem root, state, archive, plan, snapshot, staging, swap and evidence kept below that disk.
- Guest network disabled after preparing dependencies; no production credentials or real destination paths.
- A controllable hypervisor-level power-off/hard-reset facility.
- Exact source commit, clean worktree, VM image, kernel, filesystem and mount options bound into the evidence.
- No Restore CLI/menu/action exposure and no production services.

### 8.2 Required crash and recovery cases

Each case starts from a fresh PREPARED transaction unless the case explicitly tests continuation:

| Group | Required boundary | Acceptance question |
|---|---|---|
| Apply | Before intent; after intent; partial swap write; after swap fsync; before/after exchange; after read-back but before journal result | Does a fresh process classify the real target/swap pair without inferring success from a journal gap? |
| Multi-resource | After first resource applied; before terminal COMMITTED | Are independently proven resources rolled back in reverse order while unknown/external resources are preserved? |
| Rollback | Before inverse exchange; after inverse exchange; after read-back but before result; before terminal ROLLED_BACK | Is rollback idempotent and free of a second exchange when already at before-state? |
| Journal | Torn final line, malformed event, missing/replaced journal, replayed or mismatched resource binding | Does the system preserve the journal and refuse unauthorized Recovery? |
| Namespace | Different-UID replacement, same-UID actor, root actor, symlink/hardlink/FIFO, parent replacement and deterministic swap collision | Are claimed protections distinguished from documented negative trust-boundary cases? |
| ACL/capability | Effective named-user/group write ACL, inherited default ACL, root/capability-bearing executor | Does execution fail closed before mutation where policy requires? |

### 8.3 Mandatory actual guest hard-reset subset

At least these states must be created and then interrupted by a real hypervisor-level guest hard reset (not a process restart):

1. partially applied multi-resource transaction;
2. exchange completed but independent read-back/result was not durably recorded;
3. partially completed reverse-order rollback.

After reboot, Recovery runs in a new guest process using only durable operation ID/state. It must either prove exact before-state and complete ROLLED_BACK, or preserve all unknown objects and remain RECOVERY_REQUIRED. No unproven mutation may occur.

### 8.4 Pass/fail rules

- Every executed case is PASS, FAIL or BLOCKED with complete, digest-bound evidence.
- Every unexecuted case is NOT RUN; it is never counted as PASS.
- An ambiguous or missing record cannot be repaired by rewriting the local journal.
- Failure to control a guest hard reset means the corresponding durability criterion is NOT RUN.
- A candidate filesystem does not become supported until its complete required matrix passes and an independent reviewer accepts the evidence.

## 9. Final recommendation and reopening criteria

**Current disposition: no implementation change is authorized by this ADR.**

1. Keep schema-1 journal behavior and the existing forensic-preservation path.
2. Keep torn-tail truncation and automatic Recovery against a torn journal disabled.
3. Keep Restore disabled and absent from CLI/menu/action registry.
4. Do not claim expected-inode CAS.
5. Do not claim ext4/XFS/Btrfs support before disposable-VM evidence.
6. Require the dedicated Restore UID operational invariant before any VM acceptance that exercises Apply/Recovery.
7. Reopen this ADR only when the operator chooses one of:
   - an explicitly narrowed threat model that trusts root and excludes non-cooperating same-UID writers; or
   - a separately designed namespace broker / independent witness architecture with its own acceptance plan.

Any subsequent implementation must have a separate reviewed design, fault-injection tests, exact-head Push and PR CI, and disposable-VM hard-reset evidence. Even successful completion does not itself authorize a production deployment or enable Restore; those remain separate decisions.

## 10. Explicit non-claims

- No expected-inode CAS exists in the current publication primitive.
- No independent authenticated journal witness is deployed.
- Same-UID exclusivity is not proven by the application.
- No filesystem type has passed disposable-VM hard-reset acceptance.
- GitHub CI and subprocess `os._exit` tests are not equivalent to guest power-loss acceptance.
- This ADR does not enable Restore, modify a live Panel, start production services, alter a firewall, or access production data.
