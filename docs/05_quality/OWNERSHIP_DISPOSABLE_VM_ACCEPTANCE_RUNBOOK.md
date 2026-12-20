# Ownership disposable-VM acceptance runbook

## Status and immutable baseline

- **Status:** PREPARED — VM execution NOT_RUN
- **Acceptance execution commit:** `a6b79e813a57595d2e225ec280e017d64d1857eb`
- **Acceptance source tree:** `568e78f6d6b80ff4344c13cfde685b400fadaf5e`
- **Direct parent:** `b86ba9b2267c0a0a55dfda28c8a198330bc04a89`
- **Integration merge-base:** `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
- **Ownership source commit:** `a6b79e813a57595d2e225ec280e017d64d1857eb`
- **Harness/evidence commit:** `10c28d3dda79dbf309ac93e0094ebf31d17253a9`
- **Harness/evidence tree:** `22f66fdf384df8079dd1e68a1e9a80ef8376a836`
- **Historical implementation checkpoint (superseded):** `b9daa2200de627156c88521b6cf329cbd4706f60`
- **Source branch:** `feature/ownership-provenance-lifecycle`
- **Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`
- **PR #35:** OPEN / not merged
- **Scope:** exact Routing Sources systemd service/timer pilot only


## 0. Immutable acceptance baseline and provenance

The only valid source/test checkout for this acceptance is detached at
`a6b79e813a57595d2e225ec280e017d64d1857eb`. Its Git tree is
`568e78f6d6b80ff4344c13cfde685b400fadaf5e`.

This is a single-parent commit on the Ownership branch:

- Direct parent: `b86ba9b2267c0a0a55dfda28c8a198330bc04a89`.
- The direct parent compares to Integration as 166 commits ahead / 0 behind.
- Its merge-base with Integration is exactly `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- The exact acceptance commit is 167 commits ahead / 0 behind Integration.
- PR #35 remains OPEN and unmerged. Recheck all refs immediately before any
  separately authorized VM execution; do not silently continue if refs move.

The previous acceptance source baseline
`992a9514e4a8bf771670d9f1e06cb8b8891bcc19` (tree
`e3ab4e63a759bf0f20603b39c2224752c70f7013`) is historical only. It was a
two-parent merge commit with parents
`e1c76d3971e952237676d6980b893cc24f9267d9` and
`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`. It is superseded because current Ownership implementation
and test files changed after that source snapshot. Never use it in current
clone/fetch/checkout or preflight commands.

The earlier implementation checkpoint
`b9daa2200de627156c88521b6cf329cbd4706f60` remains historical provenance;
it is not the acceptance source commit and must not be used for execution.

Keep three identities distinct in all records:

- **Acceptance execution commit:** exact commit checked out in the VM:
  `a6b79e813a57595d2e225ec280e017d64d1857eb`.
- **Acceptance source tree:** Git tree SHA:
  `568e78f6d6b80ff4344c13cfde685b400fadaf5e`.
- **Harness/evidence commit:** use the separate clean harness checkout
  `10c28d3dda79dbf309ac93e0094ebf31d17253a9`, tree
  `22f66fdf384df8079dd1e68a1e9a80ef8376a836`. This commit contains the runner,
  support, collector and adversarial tests. Its runner documentation is
  historical; the current source/harness pins and execution instructions are
  maintained in the branch's current runbook and runner guide. It is 83 commits after the source-under-test commit (83 ahead / 0 behind);
  the compare shows that the delta changes only the runner entrypoints, support
  module, runner regression tests, test manifest and Ownership acceptance/audit
  documents. No Ownership lifecycle implementation file changes after the
  source-under-test commit; the
  lifecycle source itself is still imported only from the detached
  source checkout at `a6b79e813a57595d2e225ec280e017d64d1857eb`. Record
  `harness_commit` independently and never import the lifecycle under test
  from the harness directory.

The current acceptance source is a single-parent commit, not a merge commit.
Record its direct parent and tree independently. The parent-to-Integration
comparison and exact merge-base above prove the Integration ancestry; do not
infer a source tree or parent list from a branch name. If the harness changes
after this baseline review, re-pin and validate the harness identity separately
without changing the source-under-test commit.

## 1. Purpose and acceptance boundary

This runbook exercises the actual systemd manager in a disposable Linux VM.
It complements, but does not replace, the existing schema, ledger and local
fault-injection tests.

The only managed resources in scope are:

- `server-deployment-routing-sources.service`
- `server-deployment-routing-sources.timer`

The run must establish independent filesystem and systemd read-back,
activation and disable semantics, compensation after an uncertain enable
result, process-crash recovery, drift rejection, explicit-only adoption and
preservation of unmanaged resources.

A completed CI run is not live-systemd evidence. Ownership is not fully
accepted until this runbook is executed against a real systemd PID 1 in a
disposable VM and its evidence is reviewed.

## 2. Mandatory safety rules

1. Use a disposable VM created specifically for this test. Never run this
   procedure on a production VPS, a personal workstation deployment, or a
   host that contains resources that must be preserved.
2. Take a powered-off clean snapshot before starting. Restore that snapshot
   before every scenario marked as requiring a clean baseline.
3. Use a host-only or isolated NAT network. Do not provide production Panel
   credentials, API tokens, private keys, client subscriptions, or production
   source state.
4. Do not attach production disks, host system directories, Docker sockets, or
   production shared folders to the guest.
5. Do not run uninstall, purge, recursive cleanup, or any command that removes
   systemd resources. The expected cleanup is to power off and destroy/revert
   the VM, not to delete units from a host.
6. If either pilot unit, its drop-in directory, an alias, or an ownership
   ledger already exists in the guest, stop and restore the clean snapshot.
   Do not attempt to repair, overwrite, disable, or automatically adopt an
   unknown starting state.
7. Keep a second unrelated sentinel unit in the VM and verify its bytes remain
   unchanged. This provides explicit evidence that the pilot does not remove
   or rewrite an unmanaged resource.
8. The unit creator deliberately targets `/etc/systemd/system`. `STATE_DIR`
   isolates the ledger/configuration data only; it does not sandbox systemd
   unit files. Therefore the VM itself is the mandatory isolation boundary.
   A container, host namespace, or alternate state directory is not a
   substitute for a separate disposable guest.
9. Never execute the lifecycle commands on the hypervisor host. Never mount
   host `/etc`, `/var/lib`, `/run`, Docker sockets or production folders
   inside the guest.
10. Evidence is written outside the repository checkout. Do not store tokens,
    credentials, private keys, production addresses, full environment dumps,
    or unsanitized configuration in evidence.

## 3. VM requirements and baseline

Use an Ubuntu Server 24.04 x86_64 guest with systemd running as PID 1, at
least 2 vCPU, 4 GiB RAM and 20 GiB disk. Use a hypervisor that supports
powered-off snapshots or full VM recreate. Configure host-only networking or
isolated NAT with no production routes. No public inbound SSH is required;
prefer the hypervisor console or a private host-only management path.

The guest must have:

- its own virtual disk and filesystem;
- its own systemd manager as PID 1;
- working `systemctl` talking to that manager;
- reboot and controlled process interruption capability;
- a powered-off clean snapshot that can be restored repeatedly;
- a separate evidence export path that does not expose host secrets.

Install only the needed tools:

~~~bash
sudo apt-get update
sudo apt-get install -y git python3 python3-yaml util-linux
test "$(ps -p 1 -o comm= | tr -d ' ')" = systemd
systemd-detect-virt --vm
systemctl --version
systemctl is-system-running
command -v systemctl
~~~

If PID 1 is not systemd, virtualization is not detected, or systemd is not
operational, do not proceed. Investigate the VM image rather than weakening
checks.

Create a visible opt-in marker and record the hypervisor VM ID in the evidence
log. The marker is only an operator guard; it is not proof of isolation:

~~~bash
printf '%s\n' 'DISPOSABLE OWNERSHIP ACCEPTANCE VM — DO NOT USE ON PRODUCTION' | sudo tee /etc/server-deployment-ownership-disposable-vm >/dev/null
sudo chmod 0600 /etc/server-deployment-ownership-disposable-vm
~~~

Record VM identity and systemd version:

~~~bash
date -u --iso-8601=seconds
hostnamectl
uname -a
systemd-detect-virt --vm
systemctl --version
ps -p 1 -o pid=,comm=,args=
~~~

Create a powered-off snapshot named `ownership-pristine` after the opt-in
marker, OS tooling, and preflight below are complete. Record the snapshot ID,
not just its display name. Restore this snapshot before every scenario that
requires a pristine baseline. Use a new snapshot/VM per scenario if the
hypervisor cannot guarantee a complete restore.

## 3A. Infrastructure options and manual provisioning

No VM is provisioned automatically by this repository or by the acceptance
collector. Select one of the following real-VM options. Do not incur cloud
charges or change account/billing settings without the repository owner's
explicit approval.

### Preferred: local Linux/KVM

Use a dedicated Linux host with hardware virtualization enabled and KVM
available. Create a full Ubuntu Server 24.04 x86_64 guest with:

- 2 vCPU minimum (4 recommended);
- 4 GiB RAM minimum;
- 20 GiB virtual disk minimum (25 GiB recommended);
- UEFI boot and a supported Ubuntu Server image;
- an isolated libvirt network or host-only bridge with no production routes;
- no shared host directories, host `/etc`, `/var/lib`, `/run`, Docker socket,
  production disk, credentials or endpoint access.

Use the official Ubuntu Server 24.04 ISO or official Ubuntu cloud image. Verify
the download using the checksum/signature metadata published by Ubuntu before
creating the guest. Keep the guest disk separate from host data. Use the
hypervisor console for administration; do not install production SSH keys.

After installing system updates and the minimal prerequisites in section 3,
create a powered-off snapshot named `ownership-pristine`. Export the snapshot
ID and VM UUID to the evidence record. Verify that revert restores the guest
disk and the systemd manager, not just an application-level container state.
If the hypervisor cannot guarantee a complete snapshot restore, create a
fresh VM from the pristine image for every independent case.

### Windows host: Hyper-V

A full Generation 2 Hyper-V guest is acceptable when it meets all requirements
above. Use a private virtual switch or isolated NAT, a dedicated virtual disk,
at least 2 vCPU / 4 GiB RAM / 20 GiB disk, and a powered-off checkpoint or
recreate-from-image workflow. Do not enable host folder sharing or attach
production disks. Confirm inside the guest that PID 1 is systemd and
`systemd-detect-virt --vm` reports a VM. A WSL distribution is not an
acceptable substitute for this full guest.

### Other local hypervisors

VMware, VirtualBox, UTM or another hypervisor is acceptable only if it creates
a separate full Linux guest with its own virtual disk and systemd PID 1, and
supports a reliable powered-off snapshot/recreate cycle. Do not weaken the
requirements for convenience.

### Separate cloud VM

A separately provisioned cloud VM is also acceptable, using a supported
Ubuntu Server 24.04 image and the same vCPU/RAM/disk minimums. Use an isolated
private network/security group with no route to production endpoints, no
production credentials, and a temporary access method. Snapshot the powered-
off guest or create a fresh instance from a verified base image for each
scenario. Download evidence before destroying both the instance and any
temporary snapshots. Cloud resources can incur charges; do not provision
them until the user/account owner explicitly approves the cost and provider.

### GitHub Actions nested virtualization

Do not treat a regular GitHub-hosted runner as a confirmed VM provider.
GitHub documents nested virtualization as technically possible but
unsupported/experimental, without stability, performance or compatibility
guarantees. To qualify, a concrete validation must prove all of the following
on the selected runner image:

1. `/dev/kvm` exists and is usable by the runner job;
2. a hardware-accelerated Ubuntu Server 24.04 guest boots under QEMU/KVM;
3. the guest has systemd PID 1 and independent filesystems;
4. powered-off snapshot/recreate works across each required scenario;
5. evidence survives job teardown through an explicit artifact export;
6. no host runner production resources or secrets are exposed.

Until that proof exists, GitHub-hosted nested virtualization is not an
accepted infrastructure route. Docker/systemd imitation and QEMU TCG
emulation do not satisfy this runbook.

### Manual provisioning checklist

Before running the collector, the operator must record and attest:

- hypervisor/provider and guest VM UUID/ID;
- exact Ubuntu Server 24.04 image reference and verified image checksum;
- guest vCPU, RAM and virtual disk size;
- isolated network type and confirmation that production routes/endpoints
  are unavailable;
- confirmation that no production credentials, disks, keys or host sockets
  are attached;
- powered-off pristine snapshot ID or reproducible base-image identifier;
- console/reboot access and an evidence export destination.

The preflight collector requires these values and attestations. It does not
create the VM or independently prove cloud-account/network isolation; those
facts must be verified by the operator in the hypervisor/provider console.

Infrastructure references: [GitHub-hosted runner virtualization limits]
(https://docs.github.com/en/actions/concepts/runners/github-hosted-runners),
[Ubuntu cloud image releases]
(https://cloud-images.ubuntu.com/releases/server/24.04/release/),
[Ubuntu on Hyper-V]
(https://ubuntu.com/server/docs/how-to/virtualisation/ubuntu-on-hyper-v/),
and [GitHub self-hosted runner requirements]
(https://docs.github.com/en/actions/reference/runners/self-hosted-runners).

## 4. Checkout and pristine-state preflight

### Mandatory trusted launcher

Do not invoke either Python entrypoint directly. Python executes module-level code before an entrypoint can validate itself. Install the separately reviewed launcher from the clean pinned harness checkout with root ownership and mode 0755, then use the isolated interpreter shown below:

~~~bash
cd /opt/server-deployment-harness
git status --porcelain
test "$(git rev-parse HEAD)" = 10c28d3dda79dbf309ac93e0094ebf31d17253a9
test "$(git rev-parse HEAD^{tree})" = 22f66fdf384df8079dd1e68a1e9a80ef8376a836
sudo install -D -o root -g root -m 0755 tests/ownership-vm-launcher.py /usr/local/libexec/server-deployment/ownership-vm-launcher.py
sudo stat -c '%U:%G %a %n' /usr/local/libexec/server-deployment/ownership-vm-launcher.py
~~~

The launcher must remain at `/usr/local/libexec/server-deployment/ownership-vm-launcher.py`, root-owned and non-writable by group/others. Invoke with `/usr/bin/python3 -I -S -B`. It verifies the clean harness commit/tree and canonical origin, reads entrypoint and support source without following symlinks, compares both byte-for-byte with the pinned Git objects, and only then compiles/executes the entrypoint bytes. The runner also installs a pinned-source importer for `routing` and `ownership`, removing preloaded modules and ignoring `.pyc` caches while loading dependencies of `source_auto_update.py`.

The VM must checkout the exact immutable acceptance execution commit, not
the later harness commit:

~~~bash
sudo git clone https://github.com/brusvv/server-deployment.git /opt/server-deployment
cd /opt/server-deployment
sudo git fetch --no-tags origin a6b79e813a57595d2e225ec280e017d64d1857eb
sudo git checkout --detach a6b79e813a57595d2e225ec280e017d64d1857eb
test "$(git rev-parse HEAD)" = a6b79e813a57595d2e225ec280e017d64d1857eb
test "$(git rev-parse HEAD^{tree})" = 568e78f6d6b80ff4344c13cfde685b400fadaf5e
test -z "$(git status --porcelain)"
~~~

Create a second checkout of the same repository at the exact reviewed
harness commit. Keep it separate from the acceptance source checkout:

~~~bash
sudo git clone https://github.com/brusvv/server-deployment.git /opt/server-deployment-harness
cd /opt/server-deployment-harness
sudo git fetch --no-tags origin 10c28d3dda79dbf309ac93e0094ebf31d17253a9
sudo git checkout --detach 10c28d3dda79dbf309ac93e0094ebf31d17253a9
test "$(git rev-parse HEAD)" = 10c28d3dda79dbf309ac93e0094ebf31d17253a9
test "$(git rev-parse HEAD^{tree})" = 22f66fdf384df8079dd1e68a1e9a80ef8376a836
test -z "$(git status --porcelain)"
test -f tests/ownership-vm-preflight.py
~~~

The preflight collector requires both `--expected-harness-commit` and
`--expected-harness-tree`. It compares the live harness checkout's HEAD and
tree to those exact values before creating evidence, and records both values in
preflight.json (schema version 3). Snapshot, live run and report require the
same pins and revalidate the checkout against them; a clean but different
commit/tree, or a checkout changed after preflight, is rejected.

The trusted launcher only accepts the two named entrypoints below the exact pinned harness checkout. It opens both source files without following symlinks, checks ownership/link-count/size and stable file identity, compares each byte sequence with `git show <pinned-commit>:<path>`, and executes only the verified entrypoint bytes. Copied entrypoints, external support modules, dirty source, wrong pins and path substitution are rejected before evidence creation or lifecycle operations. The entrypoint then recompiles the verified support bytes rather than importing a `.pyc` file.

For the source-under-test, `_load_updater()` installs a dedicated importer for all modules in the `routing` and `ownership` namespaces. It purges preloaded namespace modules, precedes the default path finder, verifies each worktree file against the pinned Git object and uses `compile()` directly. It does not import tested modules through timestamp- or hash-based bytecode caches. Ubuntu's root-owned apt package directory is added only for the declared `python3-yaml` dependency.

Run the collector from the harness checkout, but pass the immutable
acceptance checkout explicitly:

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-preflight.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- preflight \
  --acceptance-repo /opt/server-deployment \
  --evidence-root /var/lib/server-deployment/ownership-acceptance \
  --vm-id <HYPERVISOR-VM-ID> \
  --snapshot-id <POWERED-OFF-SNAPSHOT-ID> \
  --server-image-attested \
  --network-isolation-attested \
  --no-production-material-attested \
  --snapshot-restore-attested \
  --vm-identity-attested
~~~

The collector only inspects the acceptance checkout and VM. It does not
execute lifecycle operations. Do not import lifecycle files from the harness
checkout; `/opt/server-deployment` is the only source/test checkout used for
test execution. Replace `<HARNESS_EVIDENCE_COMMIT_SHA>` with the exact commit
that contains the collector, recorded separately from the acceptance commit.

Confirm that the exact pilot resources and ownership state are absent. Any
hit is a hard stop:

~~~bash
for unit in server-deployment-routing-sources.service server-deployment-routing-sources.timer; do
  state="$(systemctl show "$unit" --property=LoadState --value 2>/dev/null || true)"
  printf '%s LoadState=%s\n' "$unit" "$state"
  test "$state" = not-found
  for root in /etc/systemd/system /run/systemd/system /usr/lib/systemd/system; do
    test ! -e "$root/$unit"
    test ! -L "$root/$unit"
  done
  test ! -e "/etc/systemd/system/$unit.d"
  test ! -L "/etc/systemd/system/$unit.d"
done
test ! -e /var/lib/server-deployment/ownership
test ! -e /var/lib/server-deployment/routing/auto-update.yaml
~~~

Also inspect systemd wants directories and aliases for references to either
pilot unit. Do not remove any conflict discovered during preflight. If the
collector or operator cannot positively establish a clean baseline, stop.

Prepare trusted state root and an unrelated sentinel:

~~~bash
sudo install -d -o root -g root -m 0700 /var/lib/server-deployment
sudo sh -c 'printf "[Unit]\nDescription=Unmanaged Ownership VM sentinel\n" > /etc/systemd/system/ownership-vm-unmanaged-sentinel.service'
sudo chown root:root /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo chmod 0644 /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo sha256sum /etc/systemd/system/ownership-vm-unmanaged-sentinel.service | sudo tee /root/ownership-vm-sentinel.before.sha256
sudo systemctl daemon-reload
~~~

The sentinel is deliberately not enabled or started. Record its hash and
verify it remains present and byte-identical after every scenario.

After every scenario, collect before/after observations with the harness
from the separate harness checkout. For each scenario, capture a baseline
before execution and an observation after execution/reboot/recovery:

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-preflight.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- snapshot \
  --scenario VM-01 --phase before --case primary \
  --acceptance-repo /opt/server-deployment \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --vm-id <HYPERVISOR-VM-ID> \
  --snapshot-id <POWERED-OFF-SNAPSHOT-ID>

# Run the scenario manually exactly as specified below. Retain the command
# transcript and exit codes using the VM console/session recorder.

sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-preflight.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- snapshot \
  --scenario VM-01 --phase after --case primary \
  --acceptance-repo /opt/server-deployment \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --vm-id <HYPERVISOR-VM-ID> \
  --snapshot-id <POWERED-OFF-SNAPSHOT-ID>
~~~

Snapshot files record systemctl observations, timer state, sanitized journal
excerpts, unit-file SHA-256 and metadata, scheduler-config hash and a
sanitized ledger summary. These are observation records only; the operator
and reviewer must separately record the scenario's PASS / FAIL / BLOCKED /
NOT_RUN result using the evidence template. The collector does not infer a
PASS or execute lifecycle operations.

## 5. Existing regression suite (not live-daemon evidence)

Run the already-registered tests on the exact acceptance checkout before the
real-daemon scenarios:

~~~bash
cd /opt/server-deployment
sudo python3 tests/ownership-schema.py
sudo python3 tests/ownership-store.py
sudo install -d -o root -g root -m 0700 /var/tmp/ownership-test-fixtures
sudo env OWNERSHIP_TEST_ROOT=/var/tmp/ownership-test-fixtures python3 tests/source-provider.py
python3 tests/routing-source-updates-menu.py
~~~

For `source-provider.py`, use a VM-local temporary root owned by root with
mode 0700, prepare it explicitly, and pass `OWNERSHIP_TEST_ROOT`. Do not
reuse a CI runner path or a production state directory. Record each command,
stdout/stderr, and exit code. These tests are regression prerequisites only;
they do not prove actual systemd state transitions.

The tests are already included in the repository's fast/integration CI
membership. Do not change the test manifest or skip tests if one fails.


## 6. VM-01…VM-08 — trusted automated execution only

**All state-changing scenarios MUST run through the Ownership VM Acceptance Runner.**
Do not execute the historical manual commands from older audit notes, including
direct python3 lib/routing/source_auto_update.py invocations or Python heredocs
that import routing/ownership from the acceptance checkout. Those paths bypass
the runner's pinned-source importer and are not an accepted procedure.

The runner's _load_updater() installs a custom importer that removes preloaded
routing/ownership modules, validates each source file against the exact
source-under-test Git object, compiles those bytes directly and does not load
.pyc. The separately installed launcher authenticates the runner entrypoint
and support source before execution. The only approved mutation entrypoint
for VM-01…VM-08 is therefore run through that launcher.

Set the same identities that were recorded by preflight. Replace the evidence
run ID and VM snapshot ID with the actual values created by the operator:

~~~bash
HARNESS=/opt/server-deployment-harness
HARNESS_COMMIT=10c28d3dda79dbf309ac93e0094ebf31d17253a9
HARNESS_TREE=22f66fdf384df8079dd1e68a1e9a80ef8376a836
SOURCE_REPO=/opt/server-deployment
EVIDENCE_DIR=/var/lib/server-deployment/ownership-acceptance/RUN_UUID
SNAPSHOT_ID=clean-powered-off-snapshot-01
LAUNCHER=/usr/local/libexec/server-deployment/ownership-vm-launcher.py

run_case() {
  local case_id="$1"
  shift
  sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
    /usr/bin/python3 -I -S -B "$LAUNCHER" \
      --entrypoint ownership-vm-acceptance.py \
      --harness-repo "$HARNESS" \
      --expected-harness-commit "$HARNESS_COMMIT" \
      --expected-harness-tree "$HARNESS_TREE" \
      -- \
      run --case "$case_id" \
        --source-repo "$SOURCE_REPO" \
        --evidence-dir "$EVIDENCE_DIR" \
        --snapshot-id "$SNAPSHOT_ID" \
        --confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM \
        "$@"
}
~~~

run_case is a shell convenience wrapper around the exact trusted launcher.
It does not bypass the launcher's pin checks, the preflight record, host/VM
gates, interactive TTY requirement, per-case typed confirmation or snapshot
attestation. The runner requires the literal global confirmation
RUN OWNERSHIP ACCEPTANCE LIVE TEST, then asks for the case-specific
snapshot/side-effect confirmation. Never pipe confirmations into it.

### VM-01 — create and verify ACTIVE ownership

Prerequisites: pristine preflight, both pilot units absent, ownership ledger
absent, and a powered-off snapshot ID recorded in preflight.

~~~bash
run_case VM-01
~~~

The runner uses the actual pinned source_auto_update.configure(True, "weekly")
path through the pinned-source importer. It records PLANNED, creates the two
pilot unit fragments, reloads systemd, enables the timer, persists configuration
and ledger state, and independently reads systemd properties and file identity
back. It requires ACTIVE ledger records and enabled scheduler configuration.

### VM-02 — disable without deleting resources

Prerequisites: VM-01 PASS or the exact ACTIVE owned state, with both pilot
records ACTIVE.

~~~bash
run_case VM-02
~~~

The runner must prove the timer is inactive and disabled, scheduler
configuration is disabled, both unit files and their hashes are preserved,
and ownership records remain ACTIVE. It must not delete either unit file.

### VM-03 — uncertain enable result and compensation

Prerequisites: complete ACTIVE ownership records and a clean independent unit
identity read-back. Restore the exact ACTIVE baseline snapshot before running.

~~~bash
run_case VM-03
~~~

The runner intercepts one real systemctl enable --now result after the real
enable has succeeded, injects the lost-reply failure, then verifies that the
compensation path persists disabled configuration and independently proves
the timer inactive/disabled. It then executes the explicit DISABLE recovery
path and verifies the final state. A mocked command result is not accepted as
proof that the real systemd change occurred.

### VM-04 — activation crash boundaries

Restore the pristine powered-off snapshot before starting each new boundary.
The runner automatically chooses the next incomplete activation boundary
when --subcase is omitted.

~~~bash
run_case VM-04
~~~

A crash-phase invocation intentionally returns BLOCKED after recording the
child exit code and durable state. Reboot the guest from the hypervisor or VM
console, then resume the same run:

~~~bash
run_case VM-04 --resume
~~~

Repeat until the runner reports every boundary. The nine boundaries are:
after_planned, after_unit_create_0, after_unit_create_1, after_daemon_reload,
after_pre_enable_readback, after_enable, after_config_persisted,
after_readback and after_active_commit. A resume without a changed guest boot
ID is rejected. Do not manually call configure, recover_existing_units or
systemctl mutation commands.

### VM-05 — compensation crash boundaries

Restore the exact ACTIVE baseline snapshot before the first boundary. The
runner automatically selects the next incomplete compensation boundary.

~~~bash
run_case VM-05
~~~

After the expected crash, reboot the guest and resume:

~~~bash
run_case VM-05 --resume
~~~

Repeat through all five boundaries:
after_compensation_disable, after_compensation_config_persisted,
after_compensation_config_readback, after_compensation_readback and
after_compensation_recovery_commit. The runner independently verifies
RECOVERY_REQUIRED, explicit DISABLE recovery and the final disabled state.
Do not manually execute the recovery path.

### VM-06 — adversarial drift rejection

Restore the exact ACTIVE baseline snapshot before each variant. The runner
automatically selects the next incomplete drift variant.

~~~bash
run_case VM-06
~~~

The seven variants are content, inode, symlink, hardlink, owner_mode,
dropin and stale. The runner creates each controlled drift, runs the real
SystemdUnitLifecycle.verify_active gate and proves rejection,
RECOVERY_REQUIRED persistence, no automatic repair and preservation of the
unmanaged sentinel. Drift is intentionally preserved for evidence; do not
repair or delete it manually between observations. Restore the snapshot before
the next variant.

### VM-07 — refuse automatic adoption; require explicit adoption

Prerequisites: pristine baseline, no pilot unit files and no ownership ledger.

~~~bash
run_case VM-07
~~~

The runner creates only the two exact test unit files, proves ordinary
configuration refuses automatic ledger initialization/adoption, then performs
the separately confirmed explicit ledger initialization and adoption. It
proves unit bytes and systemd state remain unchanged.

### VM-08 — unmanaged sentinel preservation

Prerequisites: exact ACTIVE pilot baseline and no existing sentinel.

~~~bash
run_case VM-08
~~~

The runner creates an unmanaged sentinel and exercises disable, recovery and
drift rejection. It compares sentinel bytes, hash, inode, owner, mode,
link-count and systemd properties before/after. The sentinel and deliberate
drift are preserved; restore/destroy the disposable VM rather than deleting
them manually.

### Independent observation boundary

The runner's evidence includes bounded systemctl/journal observations and
file identities. Reviewer commands such as systemctl show, systemctl is-active
and systemctl is-enabled may be run independently for read-back, but must
remain read-only. Do not use manual source entrypoints, Python heredocs or
direct systemctl enable/disable commands as substitutes for the runner.

## 14. Evidence package and pass criteria

Store a separate evidence directory for this VM run. Include:

- UTC start/end time, hypervisor VM ID, snapshot IDs and guest identity;
- exact acceptance execution commit and tree SHA;
- harness/evidence commit SHA separately;
- clean checkout status;
- kernel, Ubuntu release, systemd version and PID 1 evidence;
- complete command transcripts and exit codes for every scenario;
- systemctl show output for both pilot units before and after each transition;
- stat metadata and SHA-256 for both fragments, ledger and unmanaged sentinel;
- a sanitized ledger snapshot showing operation ID, resource identity,
  ownership method and lifecycle;
- reboot/recovery observations;
- explicit PASS / FAIL / BLOCKED / NOT_RUN per scenario;
- deviations and any recovery state left behind.

Use the repository's generic ACCEPTANCE_EVIDENCE_TEMPLATE.md for each
scenario. Do not include production secrets or credentials.

The live-systemd acceptance passes only if all eight required scenarios pass
on disposable VM, exact independent file/systemd observations agree, all
recovery transitions behave as recorded, and unmanaged sentinel remains
unchanged. A successful VM-01 happy path alone is insufficient.

## 15. Current execution status

The procedures are prepared but NOT_RUN. The previous checkpoint's
implementation SHA `b9daa2200de627156c88521b6cf329cbd4706f60` is superseded
by the exact acceptance execution commit documented in section 0. No VM
acceptance is claimed until the harness preflight and all VM-01…VM-08
scenarios have been executed and independently reviewed.



## 16. Automated VM Acceptance Test Runner

The automated runner and usage contract are documented in
OWNERSHIP_VM_ACCEPTANCE_RUNNER.md. The machine-readable scenario evidence
contract is documented in OWNERSHIP_VM_ACCEPTANCE_EVIDENCE_SCHEMA.md.

Keep these phases separate:

1. **Runner development:** modify and statically validate collector, runner,
   shared support and docs on the Ownership branch. Do not execute live cases.
2. **Local fixture tests:** run tests/ownership-vm-runner-tests.py. It uses
   temporary directories and fake adapters only; it is not live systemd proof.
3. **VM preflight:** only after a separately approved disposable VM exists,
   execute the collector preflight command and preserve preflight.json.
4. **Live VM acceptance:** only after separate user authorization, use the
   runner run command for VM-01…VM-08. Every scenario run has its own typed
   confirmation; VM-04/05 require actual guest reboot and resume.
5. **Reviewer verification:** validate source/harness/VM/snapshot identities,
   evidence hashes, all assertion sets, recovery records and operator
   attestations independently. CI success and runner development do not
   constitute Ownership acceptance.

The safe development commands are:

~~~bash
sudo \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- list
sudo \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- validate --source-repo /opt/server-deployment
sudo \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- plan --case VM-01
python3 tests/ownership-vm-runner-tests.py
~~~

The three first commands are read-only planning/static checks, but they still use the same pinned-source bootstrap because they import the support module. Each therefore requires the reviewed harness commit/tree pins. The final command is a local fixture suite and does not invoke real systemctl.

The live execution interface is shown for documentation only:

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
/usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
  --entrypoint ownership-vm-acceptance.py \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit 10c28d3dda79dbf309ac93e0094ebf31d17253a9 \
  --expected-harness-tree 22f66fdf384df8079dd1e68a1e9a80ef8376a836 \
  -- run --case VM-01 \
  --source-repo /opt/server-deployment \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --snapshot-id clean-powered-off-snapshot-01 \
  --confirm-disposable-vm I_CONFIRM_DISPOSABLE_VM
~~~

Do not execute that example until the user separately authorizes live
disposable-VM acceptance. The runner requires root, the current root-owned
marker and its exact recorded identity, environment and CLI acknowledgements,
interactive TTY confirmation, matching preflight/source/harness identities
and the exact per-case starting state.

VM-04/05 are not one command that silently runs all crash transitions. Each
fault boundary is a separate process and evidence record. The guest must be
rebooted between crash and recovery phases; snapshot restoration remains an
operator-controlled hypervisor action. A boot ID change proves a guest reboot,
not a particular hypervisor snapshot restore.

The current state of this runbook and runner development is:

- Runner developed and registered in Fast/static CI.
- Local tests use fixtures/fake adapters only.
- No live run command has been executed.
- VM-01…VM-08 remain NOT_RUN.
- No disposable VM has been created or used by this development task.
- This work does not accept Ownership, merge PR #35 or authorize production use.



## 17. Runtime dependency for the automated runner

The pinned source updater imports PyYAML. The disposable Ubuntu Server image
must therefore include the python3-yaml package before preflight:

~~~bash
sudo apt-get update
sudo apt-get install --yes python3-yaml
~~~

This is a VM image provisioning step only and must be completed before the
preflight snapshot is taken. Do not install packages as part of a live
scenario. The preflight checks that python3-yaml is installed.



## 18. Runner development evidence and safety boundary

The current development path uses the separate tests/ownership-vm-acceptance.py
runner. Use the runner guide
[OWNERSHIP_VM_ACCEPTANCE_RUNNER.md](OWNERSHIP_VM_ACCEPTANCE_RUNNER.md) for the
CLI, per-case typed confirmation, subcase sequencing and post-reboot resume
commands. The older case-by-case command recipes in sections 8–13 describe the
underlying lifecycle expectations; do not execute them as an alternative to the
runner during an automated acceptance session.

Runner evidence deliberately stores a bounded journal summary (exit code,
line/byte counts and SHA-256), not raw journal text. The exact systemd properties
required for the assertions are collected separately and sanitized before
publication. Evidence SHA-256 sidecars detect corruption/incomplete publication,
but are not digital signatures.

The runner-development phase remains separate from VM acceptance. The runner
has not been executed on a disposable VM, VM-01…VM-08 remain NOT_RUN, and no
Ownership acceptance or production-use approval is implied.


## 19. Evidence output and process interruption guarantees

The preflight collector and live runner persist bounded command metadata and
SHA-256 digests, not raw systemctl or journalctl stdout/stderr. Commands run
through the fixed executable allowlist and receive a pre-exec file-size limit;
the parent reads at most the configured output bound. Each command runs in a
dedicated process group; timeout or handled interruption sends TERM, waits a
bounded grace period, then sends KILL to the full group and reaps the leader.
Secret-bearing environment
variables, interpreter injection variables and explicit production/live
environment markers are rejected before live work.

Before the first lifecycle entrypoint, each live invocation commits a separate
root-owned start-marker JSON/SHA-256 pair. The final scenario evidence binds to
that marker. SIGTERM is converted to a controlled BLOCKED outcome where possible.
SIGKILL and power loss leave an orphan marker; the report marks that invocation
BLOCKED, and the runner refuses further cases in that evidence directory. Keep
the original evidence, restore the disposable VM snapshot, and start a fresh
preflight run ID. Never retry a case by deleting its marker or evidence.
