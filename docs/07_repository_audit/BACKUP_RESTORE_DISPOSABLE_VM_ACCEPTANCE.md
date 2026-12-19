# Backup / Restore disposable-VM acceptance procedure

**Status: NOT RUN.** This document is a prepared procedure only. It is not evidence of VM acceptance.

## 1. Purpose and acceptance boundary

Validate the transactional Restore implementation against an isolated guest filesystem, including real guest reboot / hard-reset boundaries and fresh-process rediscovery. The run is intended to validate filesystem persistence and transaction recovery; it must not be used to restore an installation, service or backup belonging to a real environment.

Target code/test revision:
- Repository: \`brusvv/server-deployment\`
- Branch: \`feature/backup-restore-transaction-lifecycle\`
- Code/test HEAD at this checkpoint: \`417aa37dbf10e03dd171be92cf7f2f1f1d11a89c\`
- Integration baseline: \`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36\`

The test must run against a disposable VM snapshot with a dedicated throwaway virtual disk. It must not mount, bind-mount, attach, import, or otherwise expose any production filesystem, actual backup, production credential, host Docker volume, database or live service. Keep the network disabled after preparing the test image, or restrict it to an isolated package mirror before the test begins.

The supported Restore scope for this acceptance remains deliberately narrow:
- existing regular single-link file targets;
- existing directory targets that are verified but not modified;
- existing owner/group/mode preserved for file replacement;
- no absent file, absent parent or directory creation;
- no service restart/reload or runtime health operation;
- unknown or externally changed state must remain untouched and end in \`RECOVERY_REQUIRED\`.

## 2. Important harness precondition

The current CI fixture \`tests/backup-restore-executor.py\` uses temporary test directories. Its subprocess case proves a fresh Python process can recover a partially applied multi-file transaction, but it does not persist that fixture across a guest reboot or hypervisor hard reset.

Before marking this VM procedure executable, prepare a small acceptance harness that reuses the existing fixture construction and executor APIs but stores all durable data under one dedicated test volume. The harness must support separate invocations:

1. \`prepare\`: create a synthetic filesystem root, test archive, private state directory, snapshot parent and staging parent; create and journal a PREPARED transaction.
2. \`apply-with-failpoint\`: load the durable transaction by operation ID, call \`run_restore_apply(..., confirmed=True, fault_hook=...)\`, and terminate the worker with \`os._exit(nonzero)\` at the selected fault point. It must not catch the injected termination or run normal cleanup.
3. \`recover\`: a newly started process calls only \`recover_restore_operation(state_dir, operation_id, confirmed=True)\`. No archive FD, plan object or previous session object may be passed from the parent process.
4. \`inspect\`: produce read-only journal/resource classifications and before/after tree digests. It must not clean up artifacts.

The harness must keep the original archive pathname optional after preparation. For restart tests, close all parent descriptors and remove only the synthetic original archive pathname; the durable operation-scoped input bundle must be sufficient. Do not delete the durable input bundle, snapshot, staging tree or swap evidence during the test.

The current fault hook covers the named transaction boundaries listed below. A hard kill in the middle of the low-level copy/write loop is not currently a dedicated executor fault point. To claim that particular boundary as covered, first add and review a publication-level failpoint after a deterministic byte/chunk write (and before read-back), then exercise it in the VM harness. Until then, mark mid-copy power-loss injection **NOT COVERED**, not PASS.

## 3. VM and storage preparation

1. Create a fresh disposable VM from a clean image. Record image ID, VM/hypervisor version, guest kernel, architecture and date. Disable access to production networks and credentials.
2. Attach a new virtual disk used only for this test. Create a filesystem on that disk, mount it at \`/mnt/restore-acceptance\`, and record:
   - \`uname -a\`
   - \`cat /etc/os-release\`
   - \`lsblk -f\`
   - \`findmnt -T /mnt/restore-acceptance -o SOURCE,FSTYPE,OPTIONS,TARGET\`
   - \`df -hT /mnt/restore-acceptance\`
3. Confirm the test volume is not a host bind mount, production LVM/LUKS volume, shared folder, NFS/SMB mount, or device used by any other VM. Confirm the mount is writable and its source is the dedicated throwaway virtual disk.
4. Create only synthetic test paths below the dedicated test mount, for example:
   - \`/mnt/restore-acceptance/fsroot\`
   - \`/mnt/restore-acceptance/state\`
   - \`/mnt/restore-acceptance/snapshots\`
   - \`/mnt/restore-acceptance/staging\`
   - \`/mnt/restore-acceptance/evidence\`
5. Ensure no configured destination root used by the harness resolves outside \`/mnt/restore-acceptance/fsroot\`. Use the fixture's \`filesystem_root\` and typed allowlist roots; never pass real paths such as \`/etc\`, \`/opt\`, \`/var/lib\` or a production path as the guest filesystem root.
6. Clone/check out the exact recorded source HEAD. Verify:
   - \`git rev-parse HEAD\` equals \`417aa37dbf10e03dd171be92cf7f2f1f1d11a89c\`;
   - the worktree is clean;
   - \`git diff --check\` passes.
7. Preinstall Python and the test dependencies before disabling the VM network. Do not run any installer against the guest's real service paths.

## 4. Baseline fixture and invariants

The harness must generate a small synthetic multi-file archive with:
- at least two existing regular file targets in different parent directories;
- at least one existing directory entry;
- different file sizes and owner/group/mode values where the test user can safely reproduce them;
- no absent target intended for creation.

Record for each file and directory:
- relative path within the synthetic filesystem root;
- device and inode;
- file type, mode, UID, GID and link count;
- size and SHA-256 for regular files;
- parent directory device/inode/mode/UID/GID;
- matching plan and snapshot resource identity.

Record the initial full fixture tree digest. The before-state snapshot must be verified and retained. The plan, durable archive copy, manifest, staging tree and snapshot must be independently verified before Apply is attempted.

Expected baseline:
- preparation phase is \`PREPARED\`;
- \`apply_ready\` remains false in the plan;
- no destination bytes or metadata have changed;
- all durable evidence is present and bound to the operation ID.

## 5. Transaction crash matrix

Run each case from a fresh PREPARED transaction on the dedicated test volume. Capture the operation ID, selected fault point, child exit code, journal tail, resource classifications, target/swap identities and tree digest.

For each injected worker termination, start a new guest process. For the hard-reset subset, perform an actual VM hard reset or power-off through the hypervisor, restart the same VM with the same test disk attached, then start a new recovery process. A normal Python exception or shell exit is not a substitute for the hard-reset subset.

| Case | Injection boundary | Required restart outcome |
|---|---|---|
| A1 | Before first \`apply_intent\` | No target mutation; resource is independently classified \`not_applied\`; transaction may finish \`ROLLED_BACK\` |
| A2 | Immediately after durable \`apply_intent\` | No blind replay; absent swap + exact before-state yields \`not_applied\` |
| A3 | During destination-local swap copy | **NOT COVERED by the current transaction hook.** Add a publication chunk-write failpoint before claiming PASS. Partial swap must remain preserved and be classified ambiguous |
| A4 | After complete swap write/read-back, before \`apply_ready\` append | Reconstruct \`ready\` only if target still equals the before fingerprint and swap matches exact after digest/size/metadata; otherwise \`RECOVERY_REQUIRED\` |
| A5 | Immediately after \`apply_ready\`, before exchange | Target/swap pair classifies as prepared; no duplicate forward publication; rollback leaves before-state in place |
| A6 | Immediately after \`renameat2(RENAME_EXCHANGE)\`, before publication helper read-back | New process classifies target/swap from the filesystem and rolls back only if both identities prove the exchange pair |
| A7 | After publication helper read-back, before \`applied\` journal result | Missing result must not be treated as failure or success by itself; current filesystem pair determines the outcome |
| A8 | After first resource result in a multi-file Apply | Recovery returns every proven applied resource to before-state in reverse manifest order |
| A9 | After the last \`applied\` result, before final transaction terminal record | Recovery independently classifies all resources; it does not infer a terminal state from the last result alone |
| R1 | After \`rollback_intent\`, before inverse exchange | Retry must not duplicate or skip the rollback; known current pair is reclassified |
| R2 | Immediately after inverse \`RENAME_EXCHANGE\`, before rollback read-back | Fresh process must recognize the before-state target and retained after-state swap |
| R3 | After rollback read-back, before \`rolled_back\` result | Fresh process must write the result from independently observed identities without exchanging again |
| R4 | After a \`rolled_back\` resource result, before transaction terminal | That resource must remain unchanged; recovery continues with remaining resources |
| R5 | Before writing \`ROLLED_BACK\` | Final independent sweep is required; any mismatch blocks the terminal phase |

For at least one Apply interruption and one rollback interruption, the worker must terminate via \`os._exit\` (or be killed with SIGKILL) so Python \`finally\` blocks do not run. For at least one test in each group, close/reopen all operation descriptors by running recovery in a separate process.

### Required actual VM reset subset

Perform a real guest hard reset after:
- a multi-resource partial Apply;
- an exchange syscall that completed but whose read-back/result was not journaled;
- a partial multi-resource rollback.

After reboot, call recovery using only the durable state directory and operation ID. The test passes only if the resulting journal and filesystem state independently prove either:
- every resource returned to its original before fingerprint and the transaction is \`ROLLED_BACK\`; or
- the transaction remains \`RECOVERY_REQUIRED\`, all unknown/external states are preserved, and no unproven mutation is performed.

A restart that merely reuses the original Python process, FD or in-memory plan does not satisfy this gate.

## 6. Adversarial filesystem matrix

Run the following on fresh fixtures; retain a byte-for-byte evidence copy before any tampering:

| Attack / drift | Required result |
|---|---|
| Replace destination target with symlink | Refuse without following or mutating the symlink referent |
| Add a second hard link to destination or staged input | Refuse; do not mutate the linked object |
| Replace destination target with FIFO | Nonblocking inspection; preserve FIFO; \`RECOVERY_REQUIRED\` |
| Replace a parent directory at the same pathname | Refuse pinned identity mismatch; never write into the replacement parent |
| Replace a journaled parent path with symlink | Refuse; preserve the original retained parent and its contents |
| Create an operator-owned object at the deterministic swap name | Refuse without overwriting it |
| Modify bytes or metadata after Apply | Preserve external object; mark \`RECOVERY_REQUIRED\`; do not overwrite |
| Modify one resource in a multi-resource transaction | Roll back only independently proven other resources; keep conflicted resource unchanged |
| Tamper with \`plan.json\` or durable \`source.archive\` | Fail input verification before destination mutation |
| Tamper with snapshot manifest/blob | Fail snapshot verification; preserve all destination and evidence state |
| Tamper with staging tree after Apply | Refuse under the current conservative evidence policy; do not remove or rewrite staging automatically |
| Mutate journal resource index/path/digest/swap binding | Refuse journal-to-plan mismatch before destination mutation |
| Remove/replace journal file | Refuse; do not reconstruct success from missing journal state |
| Leave a torn final JSONL line | Refuse recovery and preserve the incomplete journal bytes; no automatic truncation |
| Delete an absent-before target or parent | Apply remains blocked; no target or parent creation |

The final-exchange race must be explicitly tested with an external actor replacing the target at the publication syscall boundary. The expected current behavior is post-read-back \`RECOVERY_REQUIRED\` and retention of both observed objects. This test demonstrates detection and preservation; it does not establish a kernel-level compare-and-swap guarantee.

## 7. Expected invariants and pass/fail criteria

The VM acceptance may be marked PASS only when all of the following are true:

1. All supported transaction boundaries in §5 have been exercised with real process termination. The mid-copy case is not considered covered until the publication chunk-write failpoint exists and has been run.
2. At least the required hard-reset subset has survived a true VM hard reset and reboot using the same disposable disk.
3. A fresh process recovers with only \`state_dir\` and \`operation_id\`; no old descriptors, plan objects or session state are available.
4. Every resource is matched to its journaled immutable plan identity before mutation.
5. The final state is either a fully proven before-state with \`ROLLED_BACK\`, or an explicit \`RECOVERY_REQUIRED\` with unknown state preserved. A false \`SUCCESS\` is an unconditional failure.
6. Resource rollback order is the strict reverse of Apply manifest order.
7. Repeating Recovery after a successful rollback does not change any target, swap or retained evidence.
8. No absent target or parent is created; no unknown resource or operator-owned swap name is removed.
9. Archive validation, manifest, snapshot and staging tamper tests continue to fail closed.
10. No path outside the dedicated virtual disk's synthetic filesystem root is changed.
11. All VM evidence, logs, SHA-256s, metadata inventories and before/after tree digests are retained for review.
12. The exact code HEAD and exact-head Push/PR CI results are attached to the acceptance report.

Any scenario that is ambiguous, unsupported or not executed must be recorded as NOT RUN / BLOCKED, never as PASS. The operator must stop on the first unexpected destination mutation or path escape, snapshot the VM disk for forensic review, and not attempt automatic cleanup.

## 8. Evidence report template

Record one row for each matrix case:

- case ID and fault point;
- exact source HEAD and test harness SHA;
- VM image, kernel, architecture and filesystem/mount options;
- operation ID and selected resource indices;
- worker exit method and exit code;
- whether a real guest hard reset occurred;
- journal phase and per-resource last step before recovery;
- pre/post target identity, bytes SHA-256 and mode/UID/GID;
- pre/post swap identity and SHA-256;
- snapshot/staging verification result;
- Recovery result and blockers;
- whether any unknown/external object changed;
- evidence directory and log digest;
- PASS / FAIL / NOT RUN, reviewer and timestamp.

Acceptance summary:
- Supported crash matrix: NOT RUN
- Adversarial filesystem matrix on VM: NOT RUN
- Actual guest hard-reset subset: NOT RUN
- Fresh-process restart recovery: fixture-tested in CI; VM test NOT RUN
- Mid-copy SIGKILL / write interruption: NOT COVERED until a publication chunk-write failpoint is implemented
- Overall disposable-VM acceptance: **NOT RUN**

## 9. Safety closeout

- Use only the disposable VM and its throwaway virtual disk.
- Do not add a production destination root or use an actual service backup.
- Do not wire Apply/Recovery into CLI, Management Menu, action registry or production workflow.
- Do not enable Restore.
- Do not delete snapshots, staging trees, swaps, journals or ambiguous files after tests; retain them until the report is reviewed.
- No service, firewall, database, Docker volume or production disk mutation belongs in this acceptance.
