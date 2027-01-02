# Extended+ Clean Install Acceptance — Disposable Ubuntu 24.04

## 1. Purpose

This runbook covers the **first installation** of the `remnawave-extended-plus`
profile on a disposable Ubuntu Server 24.04 VM. It complements
[`EXTENDED_PLUS_RUNTIME_ACCEPTANCE_RUNBOOK.md`](EXTENDED_PLUS_RUNTIME_ACCEPTANCE_RUNBOOK.md),
which is explicitly for an **already-installed** deployment and is not an
installation guide.

The acceptance claims are separate: clean host/preflight, profile orchestration,
Panel + local Node installation, Extended+ component installation, post-install
runtime/traffic, and reboot/recovery. CI PASS and installer exit code do not
prove runtime health or policy effectiveness. No overall MUP PASS is permitted
while a required claim is NOT_RUN, BLOCKED, NOT_READY or FAIL.

## 2. Safety and isolation gates

Use a **new disposable VM**, never the production VPS.

Mandatory prerequisites:
- Fresh Ubuntu Server 24.04 LTS. Record provider image ID, VM ID, region,
  architecture, kernel and `/etc/os-release`.
- Dedicated test-only public IPv4 and test DNS zone. Include IPv6 only when
  explicitly in the acceptance scope.
- Separate test Remnawave Panel/Node, users and clients. Never reuse production
  API tokens, profiles, hosts, UUIDs, subscription links, keys, domains or
  client configurations.
- Independent provider console and pre-install snapshot. Verify snapshot
  restoration before installation.
- SSH restricted to the test operator; keep provider console open during
  firewall and routing tests.
- Record CPU, RAM, swap and disk. If resource exhaustion or OOM occurs, stop
  and mark BLOCKED; do not misclassify it as an application defect.
- No production DNS, Panel, Node, Host, firewall or subscription dependency.

Do not start if isolation, test credentials, snapshot restoration, console
access or SSH recovery cannot be demonstrated.

## 3. Pin code and capture clean baseline

Use the current reviewed branch HEAD `16c59df06a3394dc853cbe731ed01e58f262a33d`.
Its code/test parent `3920c745604be7fa09610c4dad8abc2b046a71e4` passed Fast/static,
Integration/filesystem and the Ubuntu 24.04 worker crash acceptance in run
[#9653](https://github.com/brusvv/server-deployment/actions/runs/53315724138).
The documentation-only current HEAD passed all three jobs in run
[#9654](https://github.com/brusvv/server-deployment/actions/runs/53316332018).
Pin the exact detached SHA and record a clean Git status before beginning.

~~~bash
sudo install -d -m 0755 /opt
sudo git clone --filter=blob:none https://github.com/brusvv/server-deployment.git /opt/server-deployment
sudo git -C /opt/server-deployment fetch origin 88902477a7cb2bd4a901804aa2cead2bbcbe6aa1
sudo git -C /opt/server-deployment checkout --detach 88902477a7cb2bd4a901804aa2cead2bbcbe6aa1
test "$(sudo git -C /opt/server-deployment rev-parse HEAD)" = "88902477a7cb2bd4a901804aa2cead2bbcbe6aa1"
test -z "$(sudo git -C /opt/server-deployment status --porcelain)"
~~~

Before installation, capture OS/kernel/architecture/resources, package and
service inventory, listeners/routes/DNS/firewall, Docker/systemd baseline,
relevant directories/units/containers/volumes, exact source SHA and test
manifest status. Evidence must be sanitized and checksummed. Never capture
environment values, tokens, passwords, private keys or full client URLs.

## 4. Profile and stage contract

Launch only the interactive profile runner:

~~~bash
cd /opt/server-deployment
sudo bash installer/main.sh
~~~

Select **Remnawave Extended+ — foreign single-host with protection** and verify
profile ID `remnawave-extended-plus`.

| Order | Stage | Required / optional |
|---:|---|---|
| 1 | `preflight` | Required |
| 2 | `backup` | Optional |
| 3 | `system` | Required |
| 4 | `remnawave` | Required |
| 5 | `api` | Required |
| 6 | `proxy-stack` | Optional |
| 7 | `validate` | Required |
| 8 | `routing-protection` | Required |
| 9 | `warp-masque` | Optional |

The Installer Journal must begin before the Domain Wizard. Record the run ID,
stage transitions and final run status. Do not substitute direct
`install.sh --run` for the profile runner: direct CLI behavior is tested
separately and does not reproduce the complete profile-menu lifecycle.

For base MUP, use only the supported MTProxyL-managed ingress mode if the
optional proxy stack is selected. Otherwise record it SKIPPED. Variant B
(independent HAProxy) is a separate workstream and is not accepted by this
runbook.

## 5. Installation execution

Complete the Domain Wizard with test-owned domains and credentials. Use only
test API credentials and narrowly scoped test DNS tokens.

During installation:
- Capture stage start/end, exit code and safe journal status.
- Do not enable shell xtrace or pipe credential-bearing interactive output to
  `tee`.
- Never expose eGamesAPI admin credentials, Panel API tokens, private keys,
  subscription UUIDs or full client configs.
- Record optional stages as SKIPPED only when deliberately not selected.
- An uncertain optional mutating stage is not safe to retry.
- On a required failure or uncertain effect, preserve the outer Installer
  Journal and specialized journals. Do not rerun the profile/stage until
  effects are inspected and evidence-based recovery is complete.
- Never reconcile a stale run while a child/worker may still execute. Inspect
  the process tree and linked child journals, stop/contain survivors, verify
  effects, then use `--confirm-workers-stopped` with evidence-backed decisions.

The `routing-protection` stage is not a cross-system transaction. A later
component failure does not imply earlier successful components were rolled
back. Preserve each component's own backup and journal.

Stop and mark BLOCKED if SSH/console access is lost, public Xray `*:443`
ownership is ambiguous, Panel/Node identity is ambiguous, firewall ownership
is unclear, the host is resource constrained, or rollback could overwrite
operator/third-party changes.

## 6. Post-install runtime acceptance

After installation, continue with
[`EXTENDED_PLUS_RUNTIME_ACCEPTANCE_RUNBOOK.md`](EXTENDED_PLUS_RUNTIME_ACCEPTANCE_RUNBOOK.md)
from Phase 0 — read-only baseline. That runbook proves Panel/Node/Nginx/Xray
health, API scopes and object identity, source provenance, RU-zone and
Client Whitelist reproducibility, component ownership/Preview/approved Apply/
read-back, real client sessions and traffic controls, IPv4/IPv6 behavior, and
separately approved reboot/recovery.

Do not apply any component or reboot without separate explicit owner approval.
Keep the existing public Xray `*:443` listener unchanged throughout unless a
later, separately approved topology test explicitly requires a change.

## 7. Required evidence and verdict

Capture a private checksummed bundle containing:
1. VM/image/OS/kernel/architecture/resources and snapshot/console verification.
2. Exact checkout SHA and clean Git status.
3. Installer profile ID and exact stage order.
4. Installer Journal run ID, sanitized stage/run status, timestamps and exit codes.
5. Panel/Node image IDs/digests, health and restart counts.
6. Config Profile/Node identity and read-back without credentials.
7. Specialized journal summaries and backup fingerprints, without raw secrets.
8. Post-install runtime bundle and real traffic evidence.
9. Test commands, exit codes, logs, SHA256SUMS and all BLOCKED/NOT_RUN reasons.

| Domain | Required verdict |
|---|---|
| Clean VM / preflight | PASS / FAIL / BLOCKED |
| Installer profile orchestration | PASS / FAIL / BLOCKED |
| Installer Journal lifecycle/recovery | PASS / FAIL / BLOCKED / NOT_RUN |
| Panel + local Node installation | PASS / FAIL / BLOCKED |
| Extended+ component installation | PASS / FAIL / BLOCKED |
| Post-install runtime and real traffic | PASS / FAIL / BLOCKED / NOT_RUN |
| Reboot and recovery | PASS / FAIL / BLOCKED / NOT_RUN |
| Overall Extended+ MUP | PASS only when every required domain is PASS |

CI and isolated unit tests are supporting evidence only. They do not replace
clean-VM installation, runtime, real-traffic or reboot/recovery acceptance.
