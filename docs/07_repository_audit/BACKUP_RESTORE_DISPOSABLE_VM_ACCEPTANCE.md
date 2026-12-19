# Backup / Restore disposable-VM acceptance procedure

**Overall status: NOT RUN.** This is a prepared procedure, not acceptance evidence.

## 1. Purpose and exact code revision

The objective is to validate restart rediscovery, transactional rollback, filesystem persistence and adversarial namespace behavior on a guest VM with a dedicated throwaway virtual disk. It must not be used to restore any real installation or production backup.

- Repository: brusvv/server-deployment
- Branch: feature/backup-restore-transaction-lifecycle
- Code/test HEAD for the prepared procedure: b9c5768dd015c694d3b6bbf984bb0d87e9d8399b
- Integration baseline: 0ab33db0ecfb5f1e93c5fa43580cdeb688760b36
- PR #32 remains OPEN / DRAFT; not merged.
- Restore remains DISABLED.

No suitable isolated VM, guest control channel and disposable persistent disk were available in the current execution environment. Do not treat GitHub Actions runners or ordinary subprocess restarts as VM acceptance.

## 2. Safety preconditions

1. Create a fresh disposable VM from a clean image and take a hypervisor snapshot before testing.
2. Attach a new virtual disk used only for this acceptance. Format and mount it at /mnt/restore-acceptance.
3. Prove that the disk is not a host bind mount, production LVM/LUKS volume, shared folder, NFS/SMB mount, database volume, Docker volume or device used by another VM.
4. Disable production network access and credentials. Do not connect real services.
5. Keep every synthetic filesystem destination, journal, archive, plan, snapshot, staging tree, swap and evidence file beneath the dedicated disk.
6. Do not pass real paths such as /etc, /opt or /var/lib as the test filesystem root. The harness must use a synthetic root below /mnt/restore-acceptance/fsroot.
7. Check out the exact code/test HEAD above, verify git rev-parse HEAD, ensure a clean worktree and run git diff --check.
8. Keep the guest network disabled after preparing test dependencies.

Record at minimum:

- uname -a
- cat /etc/os-release
- lsblk -f
- findmnt -T /mnt/restore-acceptance -o SOURCE,FSTYPE,OPTIONS,TARGET
- df -hT /mnt/restore-acceptance
- hypervisor/VM version, image identifier, kernel, architecture and filesystem mount options

## 3. Supported namespace and publication trust boundary

The current executor supports only:

- existing regular single-link file targets;
- existing directory targets that are verified but not modified;
- existing targets owned by the Restore effective user;
- target files and destination directory chain not writable by group/other;
- no symlink, hardlink, FIFO, device, special target, absent target or absent parent;
- owner/group/mode of an existing target are preserved; archive metadata is not applied.

The deployment must use a dedicated, non-login Restore effective user that is the exclusive unprivileged writer for the destination namespace. The UID must not be shared with unrelated service processes, scheduled jobs or operators. The Restore process must run with EUID other than 0 and CapEff, CapPrm and CapAmb all zero; the executor now checks and refuses root/capability-bearing processes. A failed/unavailable capability check is fail-closed. The application cannot prove that another process does not share the same UID, so this must be established by the host service manager, account inventory and operational controls.

The configured filesystem root, directories below it and immediate target parent must be owned by the Restore UID and not group/world writable. Every absolute path ancestor above that root must be owned by root or the Restore UID; a group/world-writable ancestor is permitted only with sticky-bit protection (e.g. root-owned /tmp). POSIX ACL write grants are constrained by the ACL mask, which maps to group mode bits on Linux POSIX ACL filesystems; an effective named-user/group write grant must be rejected. Default ACL inheritance must be checked on the swap after creation/fchmod. These assumptions are not generalized to NFS/SMB, FUSE, 9p, virtiofs or non-POSIX ACL implementations.

The current code relies on Linux renameat2(RENAME_EXCHANGE), descriptor-relative path access and fsync. No filesystem type is accepted yet. Overlay/union filesystems, tmpfs, network/shared, FUSE, 9p, virtiofs and unknown filesystems are unsupported pending explicit evidence. Local persistent ext4/XFS/Btrfs are candidate test targets only, not pre-approved support. The runtime does not currently enforce a mount-type allowlist. Record findmnt output and use the exact dedicated virtual disk in acceptance.

The atomic exchange operation has no expected-inode compare-and-swap predicate. RENAME_NOREPLACE only refuses when the destination name already exists; it is not CAS on an existing target. openat2 resolution flags constrain path traversal, not the later rename identity predicate. Post-read-back detects and classifies some unexpected states; it does not prove a no-displacement guarantee. Different-UID namespace replacement is reduced by the new absolute-ancestor owner/mode/sticky checks; same-UID, root and privileged external actors remain out of scope and block production acceptance.

## 4. Harness requirements

Prepare a persistent harness that reuses the repository's existing fixture builders and executor API, storing all durable evidence under the dedicated test disk. It must support separate process invocations:

1. prepare: create the synthetic filesystem root, test archive, private state directory, snapshot parent and staging parent; create and journal a PREPARED transaction.
2. apply-with-failpoint: call run_restore_apply using the operation ID and explicit confirmation. For abrupt cases, the worker must call os._exit(nonzero) at the named fault hook. It must not run Python finally blocks or cleanup.
3. recover: launch a new process and call recover_restore_operation using only state_dir and operation_id. Do not pass old FDs, old plan objects or session state.
4. inspect: read-only inventory of journal, target, swap, snapshot and staging identities, hashes, modes, owners and before/after tree digests. It must not clean up artifacts.

The durable archive pathname outside the operation-scoped input bundle may be removed after prepare for restart tests. The durable source.archive and plan.json bundle, journal, snapshot and swap evidence must remain.

## 5. Existing fault-injection boundaries

The current publication primitive exposes the following executor fault-hook points:

- publication_before_copy_write
- publication_after_copy_write
- publication_after_copy_chunk
- publication_after_copy_before_fsync
- publication_before_file_fsync
- publication_after_file_fsync
- publication_before_parent_fsync
- publication_after_parent_fsync

Existing fixture tests exercise:

- positive short write followed by completion and read-back;
- zero-byte write, preserving the incomplete swap and before-state target;
- destination file fsync failure, preserving target and swap evidence;
- abrupt subprocess os._exit after a deterministic partial chunk, before read-back; Recovery must preserve the partial swap and return RECOVERY_REQUIRED;
- abrupt subprocess os._exit after the complete swap has been created, fsynced and read back, but before apply_ready; Recovery must identify the verified swap and leave the destination in before-state;
- Apply/Recovery/Rollback journal boundaries, including after intent, ready, exchange, read-back, applied, rollback intent, inverse exchange, rollback read-back, rolled_back and before terminal result;
- partial multi-resource Apply, reverse-order rollback and repeated Recovery;
- staging corruption before Apply, after Apply, during partial multi-resource rollback and during mixed-resource conflict;
- external target bytes/metadata change, symlink, hardlink, FIFO, parent substitution, swap-name collision, journal/resource binding tamper and absent-target refusal.

These tests prove fixture behavior on CI filesystems only. The abrupt subprocess exits are not guest power-loss tests and do not prove disk persistence after hypervisor reset.

## 6. Required fresh-PREPARED VM matrix

Create a fresh PREPARED transaction for each case. Record operation ID, selected resource indices, fault point, child exit method/code, journal phase, per-resource last step, target/swap identities and hashes, snapshot/staging verification, and before/after tree digests.

| Case | Interruption | Required result after a fresh process |
|---|---|---|
| A1 | Before first apply_intent | No mutation; the resource is independently classified not_applied |
| A2 | Immediately after apply_intent | No success inferred from intent; target and swap determine the classification |
| A3 | During destination-local copy after a known chunk | If swap is partial, preserve it and remain RECOVERY_REQUIRED |
| A4 | Short write / zero write | Complete short write only if verified; zero write remains an ambiguous preserved swap |
| A5 | File or parent fsync error | No apply_ready/applied result inferred; preserve target and swap |
| A6 | After complete swap durability/read-back, before apply_ready | Fresh Recovery recognizes only an exact after digest/metadata/identity and rolls back safely |
| A7 | After apply_ready, before exchange | No blind forward re-apply; classify and rollback |
| A8 | After RENAME_EXCHANGE, before publication read-back/result | New process classifies the target/swap pair from filesystem evidence |
| A9 | After read-back, before applied event | Do not infer success from journal gap; classify the real pair |
| A10 | After the first of multiple resources has applied | Reverse-order rollback of every independently proven resource |
| A11 | After final applied result, before COMMITTED | Independent verification of every resource; no terminal inference from one event |
| R1 | After rollback_intent, before inverse exchange | Retry must not duplicate or skip a proven rollback |
| R2 | Immediately after inverse exchange, before read-back | New process classifies the actual before/after pair |
| R3 | After rollback read-back, before rolled_back result | New process completes the journal result without exchanging a second time |
| R4 | After one rolled_back result, then stage corruption and process death | Recovery resumes using snapshot + target/swap evidence only; it must not open staging |
| R5 | Before ROLLED_BACK terminal record | Final independent sweep is required |

At least one Apply case and one Rollback case must use os._exit or SIGKILL. A normal exception is not equivalent to abrupt process death.

## 7. Mandatory actual guest hard-reset subset

For the following three states, cause a real hypervisor-level guest hard reset or power-off, keep the same dedicated virtual disk attached, reboot, then run Recovery in a new guest process:

1. partially applied multi-resource transaction;
2. exchange syscall completed but read-back/result was not journaled;
3. partially completed multi-resource rollback.

A normal process restart does not satisfy this gate.

Pass only if the post-reboot independent filesystem and journal evidence proves either:

- all supported resources are returned to their exact before-state and the transaction is ROLLED_BACK; or
- the transaction remains RECOVERY_REQUIRED, every unknown/external object is preserved and no unproven mutation occurs.

Do not claim filesystem durability after hard reset unless these actual guest reset tests have been executed and the evidence retained.

## 8. Adversarial filesystem matrix

Use fresh fixtures and preserve evidence before each test.

| Condition | Required behavior |
|---|---|
| Target replaced with symlink | Refuse without following it |
| Target/staged file has a second hard link | Refuse |
| Target replaced with FIFO | Nonblocking inspection, preserve FIFO, RECOVERY_REQUIRED |
| Parent directory replaced at the same pathname | Refuse identity mismatch; never write into replacement parent |
| Absolute ancestor above filesystem_root is group/world writable without sticky bit | Refuse before publication; preserve target and swap evidence |
| Ancestor is root-owned sticky writable directory (e.g. /tmp) | Accept only if the child chain remains root/Restore-owned and all lower directories satisfy the private namespace policy |
| Access ACL grants named UID/group effective write on target or parent | Effective group-class mode bit reveals write; refuse |
| Default ACL inherits named-user write onto a new swap | Creation mode/fchmod must leave the effective ACL mask without write; inspect ACL and mode |
| Apply/Recovery invoked with EUID 0 or non-zero CapEff/CapPrm/CapAmb | Refuse before transaction state or destination mutation |
| Parent path replaced with symlink | Refuse without following symlink |
| External object appears at deterministic swap name | Refuse and preserve it |
| External actor changes target bytes or metadata | Preserve external object; RECOVERY_REQUIRED |
| External actor changes one of several resources | Roll back only independently proven other resources |
| Durable plan/archive input tampered | Fail input verification before destination mutation |
| Snapshot manifest/blob tampered | Refuse Recovery; preserve evidence |
| Staging tampered before Apply | Apply remains blocked |
| Staging tampered after or during partial Apply | Recovery must ignore staging only when target/swap + snapshot independently prove rollback; otherwise preserve ambiguity |
| Journal event/resource binding tampered | Refuse plan/journal mismatch before mutation |
| Journal missing or replaced | Refuse; do not reconstruct success from missing journal |
| Journal trailing line torn | Preserve exact bytes; no automatic truncation |
| Target or parent absent before Apply | Apply remains blocked; no creation |

The final-exchange race must be tested with an external actor that substitutes the target at the exchange syscall boundary. Expected behavior is post-read-back classification and RECOVERY_REQUIRED with the observed objects preserved. This demonstrates detection and retention, not a kernel CAS or a no-displacement guarantee. Run the existing deterministic fixture race and, in the VM, attempt an independently scheduled different-UID actor; keep a same-UID/root actor as a documented negative trust-boundary case (it is not expected to be blocked by DAC).

## 9. Torn journal operator procedure

The current JSONL journal format has no authenticated hash chain or independently authenticated append checkpoint. Therefore it is not safe to truncate a torn trailing line solely because preceding lines parse.

The available library-only procedure is:

1. Run diagnose_journal_tail(state_dir) read-only. Record total journal SHA-256, byte length, device/inode/owner/mode, JSONL prefix byte offset/count/hash, tail byte length/hash and schema/transition validation result.
2. With typed confirmation PRESERVE_AND_ESCALATE, run preserve_journal_forensics(state_dir, evidence_dir, confirmation=...). It creates a byte-exact O_EXCL forensic copy plus a durable evidence manifest, verifies read-back and leaves the original unchanged.
3. Independently inspect the durable plan/archive bundle, before-state snapshot, destination targets and deterministic swap names. Record file identities and hashes. Do not invoke Recovery against a torn journal.
4. Require a second operator/reviewer to review the retained evidence. Keep all artifacts.
5. The current repair_torn_journal_tail() API deliberately refuses truncation, even if an external_checkpoint argument is supplied, because no checkpoint verifier is implemented. Do not bypass it with shell truncate, sed, tail rewriting or JSONL reconstruction. Manual intervention is required.

This procedure diagnoses and preserves; it does not repair or make Recovery runnable.

## 10. Evidence report

For every case, record:

- case ID, fault point and exact source HEAD;
- VM image, hypervisor, guest kernel, architecture and filesystem/mount options;
- operation ID and resource indices;
- worker exit method and exit code;
- whether a real guest hard reset happened;
- journal phase and per-resource last step before Recovery;
- before/after target and swap device/inode/type/link count/mode/UID/GID/size/SHA-256;
- snapshot and staging verification results;
- Recovery result and blockers;
- before/after synthetic tree digest;
- any external object changed (must be none);
- evidence path, log digest, reviewer and timestamp;
- PASS / FAIL / NOT RUN for each case.

Acceptance summary:
- Fixture short-write/fsync/abrupt-copy tests: covered by exact-head CI when passing.
- Fixture staging-independent Recovery: covered by exact-head CI when passing.
- VM supported crash matrix: NOT RUN
- VM adversarial filesystem matrix: NOT RUN
- Actual guest hard-reset subset: NOT RUN
- Overall disposable-VM acceptance: **NOT RUN**

Any unexecuted or ambiguous case must be recorded NOT RUN / BLOCKED, never PASS.

## 11. Safety closeout

- Only use the dedicated disposable VM and its throwaway virtual disk.
- No actual service path, production backup, production credential, database, Docker volume, firewall or live service.
- Do not connect Apply/Recovery to CLI, Management Menu, action registry or production workflow.
- Do not enable Restore.
- Do not delete snapshots, staging trees, swaps, journals, forensic copies or ambiguous artifacts after testing.
- Stop at the first unexpected mutation or path escape; preserve the VM disk for forensic review.
