# Ownership VM Acceptance Test Runner

**Development status: implemented for local/CI validation; not executed on a disposable VM.**  
This document is operational guidance for a test tool. It does not accept Ownership lifecycle and does not authorize live execution.

## 1. Responsibility boundaries

| Component | File | Responsibility |
|---|---|---|
| Preflight and observer | tests/ownership-vm-preflight.py | Read-only disposable-VM gates, exact checkouts, preflight record and before/after observations. |
| Runner | tests/ownership-vm-acceptance.py | Per-case gates, real Ownership entrypoints, assertions and scenario evidence. |
| Shared support | tests/ownership_vm_acceptance_support.py | No-follow filesystem access, command allowlist, environment/VM checks, resource limits, evidence store and verifier. |
| Adversarial tests | tests/ownership-vm-runner-tests.py | Temporary filesystem fixtures and fake command adapters only. |
| Source under test | lib/ownership/systemd_lifecycle.py and lib/routing/source_auto_update.py | Existing Ownership lifecycle and existing fault_hook boundaries. |

The runner does not implement a second lifecycle. It imports the updater from the pinned acceptance checkout and injects faults only through the existing SystemdUnitLifecycle.fault_hook. It does not replace systemctl with a fake binary.

Live systemctl mutations are restricted to daemon-reload, enable --now for the exact pilot timer and disable --now for that timer. Read-only systemctl show is restricted to the two pilot units and the runner's unmanaged sentinel.

## 2. Read-only development commands

### Mandatory trusted launcher

Do not invoke the entrypoint files directly. Install `tests/ownership-vm-launcher.py` from the exact clean reviewed harness commit at `/usr/local/libexec/server-deployment/ownership-vm-launcher.py` using `sudo install -D -o root -g root -m 0755`. Keep the installed file root-owned, mode 0755 and non-writable by group/others. Use `/usr/bin/python3 -I -S -B` for every launcher invocation. The launcher validates the pinned harness checkout and both source files before compiling or executing any entrypoint code.

~~~bash
cd /opt/server-deployment-harness
  /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- list \  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
  /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- validate --source-repo /opt/server-deployment \  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
  /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- plan --case VM-01 \  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
  /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- plan --case VM-04 \  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
python3 tests/ownership-vm-runner-tests.py
~~~

list, validate and plan do not call systemctl or mutate the filesystem, but each still requires the reviewed harness commit/tree pins because all commands that import support use the same pre-import pinned-source bootstrap. The local test suite uses fake adapters and temporary directories. It is not live-systemd acceptance.

The report command is read-only for lifecycle/filesystem state but does inspect the guest, preflight, evidence and systemd state:

~~~bash
sudo /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  -- report \  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
~~~

## 3. VM prerequisites

Use a separate full Ubuntu Server 24.04 x86_64 VM. Install the pinned updater's Python dependency in the image during provisioning (for Ubuntu, package python3-yaml); the preflight blocks if it is absent. Preflight requires:

- systemd as PID 1 and a full VM virtualization result; container markers/cgroups are rejected;
- Ubuntu Server or Ubuntu Server Minimal package profile and multi-user.target;
- at least 2 effective vCPU after affinity/cgroup CPU quotas, 4 GiB effective memory after cgroup limits;
- at least 20 GiB root filesystem and 5 GiB free space;
- a working systemd manager and complete manager unit search path list;
- no pilot unit files, drop-ins, aliases, wants/requires references, ledger or scheduler config for pristine scenarios.

Hypervisor VM ID, image provenance, network isolation, no production material and powered-off snapshot/recreate capability are operator attestations. The guest cannot independently prove these facts.

Provision a separate evidence root, root-owned mode 0700:

~~~bash
sudo install -d -o root -g root -m 0700 \
  /var/lib/server-deployment/ownership-acceptance
~~~

Create the opt-in marker only inside the disposable VM:

~~~bash
printf '%s\n' 'DISPOSABLE OWNERSHIP ACCEPTANCE VM — DO NOT USE ON PRODUCTION' \
  | sudo install -o root -g root -m 0600 /dev/stdin \
    /etc/server-deployment-ownership-disposable-vm
~~~

The marker must be a root-owned, mode-0600, single-link regular file. Its hash, device, inode and timestamps are bound to preflight and rechecked for each live case. Each live command requires the environment acknowledgement:

OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM

## 4. Source checkout and harness checkout

Use two separate clean checkouts.

**Source under test:** detached at the immutable Ownership acceptance source commit a6b79e813a57595d2e225ec280e017d64d1857eb, tree 568e78f6d6b80ff4344c13cfde685b400fadaf5e.

- Direct parent: b86ba9b2267c0a0a55dfda28c8a198330bc04a89.
- Parent-to-Integration comparison: 183 ahead / 0 behind.
- Merge-base: 0ab33db0ecfb5f1e93c5fa43580cdeb688760b36.
- Exact source-to-Integration comparison: 167 ahead / 0 behind.

Use two distinct directories with separate immutable identities:

- Source under test: `a6b79e813a57595d2e225ec280e017d64d1857eb`, tree `568e78f6d6b80ff4344c13cfde685b400fadaf5e`.
- Harness/evidence checkout: `a5a300eb8635c8d5d3cd95594fce43f322bc35f4`, tree `d9fdf7050156ca4c50bf96db24d29abe4ced8695`.

The pinned harness is 83 commits after the source-under-test commit (66 ahead /
0 behind). The ancestry comparison shows the delta contains only the runner
entrypoints, support module, runner regression tests, test manifest and
Ownership acceptance/audit documents. No Ownership lifecycle implementation
file changed after the source-under-test commit.

The harness is a separate immutable checkout used only as the execution
home for the pinned runner/support tools. It must not be used as the lifecycle
source under test. `acceptance_commit` identifies the lifecycle source;
`harness_commit` identifies the separate directory from which runner/support
tools execute. The runner must import lifecycle modules only from
`source_repo`. Never allow the harness checkout or its Python path to replace
`source_repo`.

The source and harness origins must each be exactly the credential-free URL
https://github.com/brusvv/server-deployment.git. Both checkouts must be clean.
Preflight requires `--expected-harness-commit` and `--expected-harness-tree`
and compares them against the live harness checkout before writing evidence.
Snapshot, run and report require the same pins; each path revalidates the
current harness commit and tree against both the supplied pins and preflight
evidence. A wrong-but-clean revision or post-preflight checkout change fails
closed.

The installed root-owned launcher opens the two allowed entrypoints and the shared support module using no-follow filesystem access, checks their metadata and exact bytes against `git show` at the pinned harness commit, then compiles and executes the verified entrypoint bytes in the current process. The worktree scripts are never passed to Python's normal script loader. The support bootstrap separately compiles the verified support source bytes. Tests prove that dirty/copy substitutions are rejected before entrypoint execution.

The source-under-test loader also purges preloaded `routing`/`ownership` modules and imports the complete namespaces from verified pinned Git source bytes with a custom finder/loader. It does not read `.pyc` files. An adversarial fixture first demonstrates successful execution of a timestamp-valid poisoned cache under normal import, then confirms that the pinned loader executes only trusted source bytes and replaces a preloaded package.

## 5. Example preflight

The VM ID and powered-off snapshot ID are operator-supplied. The attestation flags do not independently verify the hypervisor.

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
    /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-preflight.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- preflight \  --acceptance-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  --evidence-root /var/lib/server-deployment/ownership-acceptance \
  --vm-id hypervisor-vm-ownership-01 \
  --snapshot-id clean-powered-off-snapshot-01 \
  --server-image-attested \
  --network-isolation-attested \
  --no-production-material-attested \
  --snapshot-restore-attested \
  --vm-identity-attested
~~~

A successful preflight writes preflight.json and its SHA-256 sidecar under a new UUID run directory. It records source commit/tree/parents, pinned harness commit/tree, marker identity, machine-id hash, boot ID, effective resources, systemd identity and pristine-state observations. It does not execute any scenario.

## 6. Dry run and live invocation

Dry run is read-only:

~~~bash
  /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- run \  --case VM-01 \
  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --snapshot-id clean-powered-off-snapshot-01 \
  --dry-run
~~~

A live run requires root, a clean pinned source and harness, exact preflight identity, current marker/environment acknowledgement, full VM/systemd gates, a controlling TTY, a separate per-case typed confirmation and any required snapshot restoration.

One live invocation, shown only as documentation (do not execute until separately authorized by the user):

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
  python3 /opt/server-deployment-harness/tests/ownership-vm-acceptance.py run \
  --case VM-01 \
  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --snapshot-id clean-powered-off-snapshot-01 \
  --confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM
~~~

The runner requires the literal typed confirmation RUN OWNERSHIP ACCEPTANCE LIVE TEST, then snapshot and side-effect confirmation for the specific case. It fails closed in a non-interactive shell. Do not pipe confirmations into it.

## 7. Scenario interface and sequencing

VM-01…VM-08 are invoked individually. VM-04/05/06 use subcases; without --subcase the runner selects the next incomplete boundary/variant.

VM-04/05 use a separate child process for each existing lifecycle fault_hook. The crash run records the child exit code and durable state, then returns BLOCKED while recovery is outstanding. Reboot the guest using the hypervisor/console, then resume the exact subcase:

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
    /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- run --case VM-04 \  --subcase after_planned --resume \
  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --snapshot-id clean-powered-off-snapshot-01 \
  --confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM
~~~

Resume requires a changed kernel boot ID and matching machine-id, VM, snapshot, source and harness identities. A boot ID change proves a guest reboot, not a particular hypervisor snapshot restore. Restore the documented clean snapshot before starting each new crash-boundary subcase.

VM-04 tests nine activation boundaries: after_planned, after_unit_create_0, after_unit_create_1, after_daemon_reload, after_pre_enable_readback, after_enable, after_config_persisted, after_readback and after_active_commit.

VM-05 tests five compensation boundaries: after_compensation_disable, after_compensation_config_persisted, after_compensation_config_readback, after_compensation_readback and after_compensation_recovery_commit.

VM-06 tests seven variants: content, inode, symlink, hardlink, owner_mode, dropin and stale. Restore the exact ACTIVE snapshot before every variant. Drift is left in place for evidence; the runner never repairs it automatically.

VM-07 tests refusal of automatic adoption, explicit ledger initialization and explicit adoption using separate existing typed confirmations. VM-08 creates an unmanaged sentinel and checks its bytes/hash/metadata/systemd state across disable, recovery and drift. The sentinel and deliberate drift are preserved; restore/destroy the disposable VM rather than deleting them manually.

## 8. Scenario contracts

| Case | Real lifecycle entrypoint/operation | Required independent proof |
|---|---|---|
| VM-01 | source_auto_update.configure(True, "weekly") | PLANNED observed; create-only fragments; exact Id/FragmentPath/NeedDaemonReload/DropInPaths; ExecStart, calendar and timer binding; root:root 0644 single-link files; shared operation ID; ACTIVE ledger and enabled config. |
| VM-02 | source_auto_update.configure(False) | Timer inactive and disabled; config enabled=false; pilot file hashes unchanged; ownership records remain ACTIVE. |
| VM-03 | configure(True) with one-call post-success lost-reply wrapper | Timer starts inactive/disabled; real enable succeeds; independent systemd show confirms active/enabled before injected error; compensation persists disabled config and proves inactive/disabled; RECOVERY_REQUIRED then explicit typed DISABLE recovery. |
| VM-04 | Separate process for every existing activation fault_hook | Exact child exit code; expected PLANNED/ACTIVE boundary state; actual guest reboot; explicit ENABLE recovery or ACTIVE verification. |
| VM-05 | Separate process for every existing compensation fault_hook | Expected ACTIVE/RECOVERY_REQUIRED boundary state; actual guest reboot; RECOVERY_REQUIRED verification/reconciliation and explicit typed DISABLE recovery. |
| VM-06 | Real SystemdUnitLifecycle.verify_active gate | Drift rejected, RECOVERY_REQUIRED persisted, no automatic repair, unmanaged sentinel file and manager state preserved. |
| VM-07 | configure, initialize_ownership_ledger, adopt_existing_units | No automatic adoption or ledger creation; separate typed confirmations; ADOPTED records; unit bytes and systemd state unchanged. |
| VM-08 | Real disable/recovery/verify paths | Sentinel exact bytes/hash/owner/mode/link count/inode and manager state unchanged. |

## 9. Evidence report and failed-run handling

After scenarios/subcases:

~~~bash
sudo /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  -- report \  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695
~~~

The report prints JSON to stdout and does not rewrite evidence. It requires valid SHA-256 sidecars, exact run/source/harness/VM/snapshot identities, correct phase/subcase, UTC timestamps, complete schema, all assertions and resolved recovery before PASS.

After the two per-run/per-case typed confirmations and the final preflight recheck, but before any lifecycle entrypoint is invoked, the runner publishes an immutable `started-<scenario-evidence>.json` marker with its own SHA-256 sidecar. A normal completion record references that exact marker. This is the invocation commit point.

If SIGTERM is delivered after that point, the runner converts it to a controlled BLOCKED result where it can still write evidence. SIGKILL, kernel panic or power loss cannot be caught; the start marker therefore remains without a final scenario record. The report classifies that marker as BLOCKED, and all later scenarios in that run directory are refused. Do not retry the same case in place. Preserve the evidence directory, restore the disposable VM snapshot, then provision a fresh preflight run ID. A marker without a matching final JSON+digest is never interpreted as NOT_RUN or PASS.

For VM-04/05, the intentional child crash is a different, expected boundary: the child process exits at a named lifecycle hook, the runner stores a complete crash-phase BLOCKED record, and only then may the operator reboot and resume the exact matching case. A failed child that did not reach its requested fault boundary is not resumable as a successful test.

## 10. Safety and review limitations

- The source under test is pinned to commit/tree/parents; the harness is separately pinned by its captured commit. Changes to either checkout invalidate the run.
- systemctl/journalctl subprocesses use the fixed executable allowlist, fixed environment, argv-only invocation, a pre-exec file-size limit on stdout/stderr and bounded read-back. Commands run in a dedicated process group; timeout, SIGTERM or another interruption sends TERM, waits for a bounded grace period, then sends KILL to the complete group and reaps the leader. Parent-death signals protect the live command and forked crash worker. SIGKILL to the runner or an already accepted systemd job can still leave uncertainty; the durable start marker records an incomplete invocation, which is BLOCKED and requires snapshot recovery, never automatic retry.
- All observations are bounded and pass through secret redaction. Evidence stores only a sanitized ledger summary, not raw ledger contents or environment values.
- SHA-256 sidecars detect corruption and incomplete publication; they are not digital signatures. Root can recompute a checksum after rewriting evidence. Independent review of the command trail and operator attestations remains required.
- Local fixture tests, Python compilation and GitHub CI never count as VM-01…VM-08 acceptance.
- The runner has **not** been run on a disposable VM. All eight live scenarios remain NOT_RUN until separate user authorization and actual VM execution.
