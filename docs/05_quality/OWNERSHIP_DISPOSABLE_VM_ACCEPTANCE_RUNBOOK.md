# Ownership disposable-VM acceptance runbook

Status: PREPARED — VM execution NOT_RUN  
Acceptance execution baseline (immutable source commit selected for this VM run): `a6b79e813a57595d2e225ec280e017d64d1857eb`  
Acceptance source tree: `568e78f6d6b80ff4344c13cfde685b400fadaf5e`  
Direct parent: `b86ba9b2267c0a0a55dfda28c8a198330bc04a89`  
Integration merge-base: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`  
Ownership source commit selected at baseline review: `a6b79e813a57595d2e225ec280e017d64d1857eb`  
Harness/evidence commit: `a5a300eb8635c8d5d3cd95594fce43f322bc35f4`  
Harness/evidence tree: `d9fdf7050156ca4c50bf96db24d29abe4ced8695`  
Historical implementation checkpoint (superseded): `b9daa2200de627156c88521b6cf329cbd4706f60`  
Branch: `feature/ownership-provenance-lifecycle`  
Integration: `feature/mtproxyl-haproxy-nginx-inspector`  
PR: #35 — OPEN / not merged  
Scope: the exact Routing Sources systemd service/timer pilot only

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
  `a5a300eb8635c8d5d3cd95594fce43f322bc35f4`, tree
  `d9fdf7050156ca4c50bf96db24d29abe4ced8695`. This commit contains the runner,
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
test "$(git rev-parse HEAD)" = a5a300eb8635c8d5d3cd95594fce43f322bc35f4
test "$(git rev-parse HEAD^{tree})" = d9fdf7050156ca4c50bf96db24d29abe4ced8695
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
sudo git fetch --no-tags origin a5a300eb8635c8d5d3cd95594fce43f322bc35f4
sudo git checkout --detach a5a300eb8635c8d5d3cd95594fce43f322bc35f4
test "$(git rev-parse HEAD)" = a5a300eb8635c8d5d3cd95594fce43f322bc35f4
test "$(git rev-parse HEAD^{tree})" = d9fdf7050156ca4c50bf96db24d29abe4ced8695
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
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- preflight \  --acceptance-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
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
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- snapshot \  --scenario VM-01 --phase before --case primary \
  --acceptance-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
  --evidence-dir /var/lib/server-deployment/ownership-acceptance/RUN_UUID \
  --vm-id <HYPERVISOR-VM-ID> \
  --snapshot-id <POWERED-OFF-SNAPSHOT-ID>

# Run the scenario manually exactly as specified below. Retain the command
# transcript and exit codes using the VM console/session recorder.

sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
    /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-preflight.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- snapshot \  --scenario VM-01 --phase after --case primary \
  --acceptance-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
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

## 6. VM-01 — create, independent read-back and ACTIVE

On a pristine snapshot, configure the exact pilot:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
~~~

Expected result: AUTO_UPDATE_ENABLED, ownership lifecycle ACTIVE, scheduler
state ENABLED, and exactly the service/timer pair listed as resources.

Collect independent systemd observations. Do not infer success from the CLI
result alone:

~~~bash
sudo systemctl show server-deployment-routing-sources.service --no-pager \
  --property=Id --property=LoadState --property=FragmentPath --property=NeedDaemonReload \
  --property=ActiveState --property=UnitFileState --property=ExecStart --property=DropInPaths

sudo systemctl show server-deployment-routing-sources.timer --no-pager \
  --property=Id --property=LoadState --property=FragmentPath --property=NeedDaemonReload \
  --property=ActiveState --property=UnitFileState --property=TimersCalendar --property=Unit --property=DropInPaths

sudo systemctl list-timers --all server-deployment-routing-sources.timer
~~~

Expected properties:

| Resource | Required read-back |
|---|---|
| Service | Exact Id; LoadState=loaded; FragmentPath=/etc/systemd/system/server-deployment-routing-sources.service; NeedDaemonReload=no; expected ExecStart; empty DropInPaths |
| Timer | Exact Id; LoadState=loaded; FragmentPath=/etc/systemd/system/server-deployment-routing-sources.timer; NeedDaemonReload=no; ActiveState=active; UnitFileState=enabled; exactly the expected OnCalendar expression; Unit=server-deployment-routing-sources.service; empty DropInPaths |

Verify files independently:

~~~bash
sudo stat -c '%U:%G %a %h %F %n' \
  /etc/systemd/system/server-deployment-routing-sources.service \
  /etc/systemd/system/server-deployment-routing-sources.timer

sudo sha256sum \
  /etc/systemd/system/server-deployment-routing-sources.service \
  /etc/systemd/system/server-deployment-routing-sources.timer
~~~

Both fragments must be root:root, mode 0644, single-link regular files.
Compare bytes against the exact generated specs from
`_systemd_unit_specs("weekly")`; compare service ExecStart, timer OnCalendar
and timer Unit binding. Confirm ledger directory root:root 0700,
`ledger.json` root:root 0600, both resource records share one operation ID,
and both lifecycle values are ACTIVE.

A valid ACTIVE result requires both file and systemd observations. A
successful daemon-reload or enable command alone is insufficient.

## 7. VM-02 — disable without deleting owned resources

Capture SHA-256 values of the two unit fragments, then disable scheduling:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --disable
~~~

Expected output: AUTO_UPDATE_DISABLED, ownership lifecycle ACTIVE, scheduler
state DISABLED.

Verify:

~~~bash
sudo systemctl show server-deployment-routing-sources.timer \
  --property=ActiveState --property=UnitFileState
sudo systemctl is-active server-deployment-routing-sources.timer || true
sudo systemctl is-enabled server-deployment-routing-sources.timer || true
sudo test -f /etc/systemd/system/server-deployment-routing-sources.service
sudo test -f /etc/systemd/system/server-deployment-routing-sources.timer
sudo sha256sum /etc/systemd/system/server-deployment-routing-sources.service /etc/systemd/system/server-deployment-routing-sources.timer
~~~

Required: ActiveState=inactive and UnitFileState=disabled; both unit
fragments remain present with identical hashes; the ownership records remain
ACTIVE because the resources are still owned even though the scheduler is
disabled; scheduler config reads enabled=false. The unrelated sentinel hash
must also remain unchanged.

## 8. VM-03 — uncertain enable result and compensation

Restore ownership-pristine. This scenario uses a temporary systemctl wrapper
that executes the real systemctl enable --now against the real daemon, then
deliberately returns an error to the caller. It simulates a lost/ambiguous
command response after systemd has applied the enable operation. The wrapper
is confined to this disposable VM.

~~~bash
sudo install -d -o root -g root -m 0755 /run/ownership-vm-bin
sudo tee /run/ownership-vm-bin/systemctl >/dev/null <<'SH'
#!/bin/sh
REAL=/usr/bin/systemctl
MARKER=/run/ownership-vm-enable-failure-consumed
if [ "$1" = "enable" ] && [ "$2" = "--now" ] \
   && [ "$3" = "server-deployment-routing-sources.timer" ] && [ ! -e "$MARKER" ]; then
  : > "$MARKER"
  "$REAL" "$@"
  result=$?
  if [ "$result" -eq 0 ]; then
    exit 75
  fi
  exit "$result"
fi
exec "$REAL" "$@"
SH
sudo chmod 0755 /run/ownership-vm-bin/systemctl
~~~

Run activation with wrapper first in PATH:

~~~bash
set +e
sudo env PATH="/run/ownership-vm-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  STATE_DIR=/var/lib/server-deployment \
  python3 /opt/server-deployment/lib/routing/source_auto_update.py configure --enable --schedule weekly
rc=$?
set -e
test "$rc" -ne 0
~~~

Required assertions after expected failure:

- systemd was actually enabled by the real binary before wrapper returned 75;
- lifecycle entered compensation because timer_enable_attempted was set before enable --now;
- config is independently readable as enabled=false;
- timer reads back inactive and disabled;
- both exact fragment files remain present and unchanged;
- ledger resources are RECOVERY_REQUIRED;
- error reports original enable failure and whether compensation was confirmed;
- no unmanaged resource was changed.

Then run explicit DISABLE recovery in an interactive terminal:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py recover-existing-units --disable
~~~

Type exactly: `RECOVER server-deployment-routing-sources.timer DISABLE`.

Expected: recovery proves inactive + disabled, config remains false,
records return to ACTIVE ownership, and both unit files remain.

## 9. VM-04 — real-daemon process interruption at transaction boundaries

The lifecycle exposes fault_hook boundaries and the local suite exercises
them with a fake systemctl adapter. Do not create a second lifecycle
implementation. The following temporary harness instantiates the same
`_systemd_lifecycle` factory used by source_auto_update, so all systemctl
calls go to the real daemon. It changes only in-memory fault_hook for this
test process and exits without Python cleanup at the selected boundary.

Restore ownership-pristine before each stage. Capture a unique harness
snapshot pair with `--scenario VM-04 --case <stage> --phase before/after`
for each matrix row. Run the existing helper from the repository root,
setting OWNERSHIP_VM_CRASH_AT to that stage. The helper is an operator
procedure, not a simulator:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment OWNERSHIP_VM_CRASH_AT=after_enable python3 - <<'PY'
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto

target = os.environ["OWNERSHIP_VM_CRASH_AT"]
schedule = "weekly"
disabled = {
    "schema_version": 1,
    "enabled": False,
    "schedule": schedule,
    "updated_at": datetime.now(timezone.utc).isoformat(),
}
enabled = {**disabled, "enabled": True}
specs = auto._systemd_unit_specs(schedule)
auto.atomic(auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode())
lifecycle = auto._systemd_lifecycle(specs)

def crash(stage):
    if stage == target:
        os._exit(86)

lifecycle.fault_hook = crash
lifecycle.activate(
    specs,
    persist_enabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(enabled, sort_keys=False).encode()
    ),
    persist_disabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode()
    ),
    verify_disabled=lambda: (
        auto.read_config()["enabled"] is False
        and auto.read_config()["schedule"] == schedule
    ),
)
raise SystemExit("fault hook was not reached")
PY
~~~

Expected process exit code is 86. Exit code 0 means the selected hook was
not reached and the case is NOT a pass.

Run each stage from a clean snapshot:

| Stage | Transaction boundary |
|---|---|
| after_planned | Durable PLANNED ledger written before unit side effects |
| after_unit_create_0 | First unit fragment published |
| after_unit_create_1 | Second unit fragment published |
| after_daemon_reload | Real manager reload returned |
| after_pre_enable_readback | Both file/systemd observations persisted while PLANNED |
| after_enable | Real timer enable --now returned, before enabled config publication |
| after_config_persisted | enabled config callback completed |
| after_readback | Post-enable file/systemd read-back completed |
| after_active_commit | ACTIVE ledger commit completed |

After each crash, reboot the VM before recovery. Record ledger, config and
systemd state after restart. For every stage except after_active_commit, use
explicit ENABLE recovery:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 /opt/server-deployment/lib/routing/source_auto_update.py recover-existing-units --enable
~~~

Type exactly: `RECOVER server-deployment-routing-sources.timer ENABLE`.

For after_active_commit, the ledger has already reached ACTIVE; run the
normal idempotent configure --enable --schedule weekly operation instead of
explicit recovery.

Every case must end with two exact ACTIVE records, enabled=true, timer
ActiveState=active and UnitFileState=enabled, fresh exact fragment/systemd
read-back, and unchanged unmanaged sentinel. No case may silently retry
through ordinary activation while ledger is PLANNED or RECOVERY_REQUIRED.

## 10. VM-05 — interruption inside compensation and DISABLE recovery

The local suite also covers process death during compensation. Exercise those
same hooks against the real daemon using a second temporary harness. Restore
ownership-pristine for each stage.

The helper deliberately raises at after_config_persisted to enter normal
compensation path, then exits at the selected compensation boundary:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment OWNERSHIP_VM_COMPENSATION_CRASH_AT=after_compensation_disable python3 - <<'PY'
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto

target = os.environ["OWNERSHIP_VM_COMPENSATION_CRASH_AT"]
schedule = "weekly"
disabled = {
    "schema_version": 1,
    "enabled": False,
    "schedule": schedule,
    "updated_at": datetime.now(timezone.utc).isoformat(),
}
enabled = {**disabled, "enabled": True}
specs = auto._systemd_unit_specs(schedule)
auto.atomic(auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode())
lifecycle = auto._systemd_lifecycle(specs)

def crash(stage):
    if stage == "after_config_persisted":
        raise RuntimeError("VM acceptance: force compensation")
    if stage == target:
        os._exit(87)

lifecycle.fault_hook = crash
lifecycle.activate(
    specs,
    persist_enabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(enabled, sort_keys=False).encode()
    ),
    persist_disabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode()
    ),
    verify_disabled=lambda: (
        auto.read_config()["enabled"] is False
        and auto.read_config()["schedule"] == schedule
    ),
)
raise SystemExit("compensation fault hook was not reached")
PY
~~~

Expected process exit code: 87. Exercise every stage:

- after_compensation_disable
- after_compensation_config_persisted
- after_compensation_config_readback
- after_compensation_readback
- after_compensation_recovery_commit

Reboot after each crash. For early compensation boundaries the ledger may
remain PLANNED; invoke configure --disable once to persist enabled=false and
have the ordinary lifecycle path mark interrupted operation RECOVERY_REQUIRED.
Its non-zero result is expected and must be recorded. If ledger already is
RECOVERY_REQUIRED, do not repeat conversion.

Then invoke explicit DISABLE recovery and type exactly:
`RECOVER server-deployment-routing-sources.timer DISABLE`.

Expected final state: enabled=false, timer inactive and disabled, exact files
preserved, durable RECOVERY_REQUIRED evidence reconciled, ownership still
recorded as ACTIVE, and sentinel unchanged. A compensation crash must never
be treated as proof of successful disable.

## 11. VM-06 — drift rejection

Restore a snapshot with pilot successfully ACTIVE. Save original unit hashes,
then introduce deliberate content drift in one pilot fragment:

~~~bash
printf '\n# intentional disposable-VM drift\n' | sudo tee -a /etc/systemd/system/server-deployment-routing-sources.service >/dev/null
~~~

Call the live ownership admission gate directly, without invoking updater or
Panel:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto
specs = auto._systemd_unit_specs("weekly")
auto._systemd_lifecycle(specs).verify_active(specs)
PY
~~~

The call must fail closed, persist RECOVERY_REQUIRED and leave drifted
fragment present. It must not rewrite the unit, reload over the change,
remove file, delete ledger record, run a source promotion, or call Panel.
Record before/after SHA-256, ledger state and complete exception. Do not
attempt automatic repair or reactivation in this drift case; discard the VM
after collecting evidence.

## 12. VM-07 — refusal of automatic adoption and explicit adoption

Restore ownership-pristine. Create exact expected service/timer fragment pair
as pre-existing unmanaged files, using current source spec generator. This is
a disposable-VM setup fixture, not permission to overwrite an existing
resource. Check absence and create with exclusive creation; if anything
exists, stop and restore snapshot.

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 - <<'PY'
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto
for spec in auto._systemd_unit_specs("weekly"):
    path = auto.SYSTEMD / spec["name"]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        os.fchown(fd, 0, 0)
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8", closefd=False) as handle:
            handle.write(spec["content"])
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        os.close(fd)
PY
sudo systemctl daemon-reload
sudo systemctl enable --now server-deployment-routing-sources.timer
~~~

Record both hashes and systemd state. Attempt ordinary configuration:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
~~~

Expected: non-zero result stating pre-existing units require explicit
initialization/adoption. The ownership ledger directory must not be
auto-created; both files and systemd state must remain unchanged.

Only after recording refusal, execute two separate typed operator operations:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py initialize-ownership-ledger
~~~

Type exactly: `INITIALIZE SERVER DEPLOYMENT OWNERSHIP LEDGER`.

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py adopt-existing-units
~~~

Type exactly: `ADOPT server-deployment-routing-sources.timer`.

Expected: records use ownership method ADOPTED and canonical attestation
UUID; existing files are byte-identical; systemd active/enabled state is
unchanged from pre-adoption observation. Adoption records ownership only;
it must not create, replace, enable, disable, stop or delete unit files.

## 13. VM-08 — unmanaged-resource preservation

At end of each non-drift scenario, verify unrelated sentinel unit:

~~~bash
sudo sha256sum -c /root/ownership-vm-sentinel.before.sha256
sudo test -f /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo stat -c '%U:%G %a %h %F %n' /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
~~~

Also verify pilot unit files remain after disable and recovery. No test should
invoke uninstall or remove a unit fragment. The pilot has no resource
deletion path; the VM is discarded or reverted at the end.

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
python3 tests/ownership-vm-runner-tests.py
~~~

The three first commands are read-only planning/static checks, but they still use the same pinned-source bootstrap because they import the support module. Each therefore requires the reviewed harness commit/tree pins. The final command is a local fixture suite and does not invoke real systemctl.

The live execution interface is shown for documentation only:

~~~bash
sudo env OWNERSHIP_DISPOSABLE_VM_ACK=I_CONFIRM_DISPOSABLE_VM \
    /usr/bin/python3 -I -S -B /usr/local/libexec/server-deployment/ownership-vm-launcher.py \
    --entrypoint ownership-vm-acceptance.py \
    --harness-repo /opt/server-deployment-harness \
    --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
    --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
    -- run --case VM-01 \  --source-repo /opt/server-deployment \
  --harness-repo /opt/server-deployment-harness \
  --expected-harness-commit a5a300eb8635c8d5d3cd95594fce43f322bc35f4 \
  --expected-harness-tree d9fdf7050156ca4c50bf96db24d29abe4ced8695 \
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
