# Ownership / Provenance / Lifecycle — Adversarial Audit

Date: 2026-12-17 (source audit); checkpoint refreshed: 2026-12-18
Repository: `brusvv/server-deployment`
Branch: `feature/ownership-provenance-lifecycle`
Audited implementation HEAD: `b9daa2200de627156c88521b6cf329cbd4706f60`
Current integration branch HEAD: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` (common merge base: `0d428205b37b871e3d1f9123e79a1e9f105a2596`)
PR: #35

## Scope

Independent adversarial review of the existing Routing Sources systemd pilot only:

- `server-deployment-routing-sources.service`
- `server-deployment-routing-sources.timer`
- creator path `lib/routing/source_auto_update.py::configure()`

No additional resource type was introduced. No Client Whitelist or Backup/Restore implementation was changed during this audit.

## Audit result

The pilot uses create-only unit publication, no-follow directory/file opens, root-owned non-writable path traversal, regular-file and single-link checks, exact mode/content checks, stable metadata read-back, systemd property read-back, CAS ledger updates, and an operation lock spanning each lifecycle operation.

### Invariants reviewed

1. **ACTIVE requires independent read-back.** Activation persists file/systemd observations while records remain PLANNED, then enables the timer and performs a second read-back before committing ACTIVE. Schema validation rejects ACTIVE records without evidence; runtime verification compares the complete stable-evidence set.
2. **Systemd command success is not accepted as state evidence.** Enable checks ActiveState=active and UnitFileState=enabled. Disable now checks ActiveState=inactive and UnitFileState=disabled.
3. **Fragment substitution.** Read-back opens the exact file without following symlinks, checks owner/mode/link count and metadata, reads exact expected bytes, checks systemd FragmentPath, and reopens the fragment after systemd read-back to detect replacement during the verification window.
4. **Parent path and file substitution.** Directory components are opened descriptor-relative with O_NOFOLLOW; writable path components are rejected. File reads reject symlinks, non-regular files and hardlinks.
5. **Service/timer consistency.** The service ExecStart is compared with the planned command; the timer calendar must contain exactly one expected expression and Unit must name the exact service.
6. **Stale manager state and drop-ins.** Both units require systemd NeedDaemonReload=no and DropInPaths to be present and empty. This prevents adopting a fragment whose on-disk bytes have been restored but whose effective manager state has not been reloaded.
7. **Partial create and restart.** PLANNED records precede side effects. A retry without explicit recovery is rejected. Missing files that have prior read-back evidence or ADOPTED provenance are not recreated implicitly.
8. **Process interruption.** Tests terminate a child process abruptly at each of nine lifecycle boundaries and verify the resulting ledger/recovery path.
9. **Drift after ACTIVE.** Scheduled admission re-reads both resources and compares stable evidence; mismatch is persisted as RECOVERY_REQUIRED and execution is blocked.
10. **Recovery.** Enable and disable recovery have separate exact typed confirmations. Recovery checks the journaled identity and does not delete resources.
11. **Adoption.** Adoption is never automatic; exact typed confirmation, canonical attestation UUID, exact expected fragment identity and independent systemd/file read-back are required. Provenance is written before ACTIVE. Existing ledger records prevent repeat adoption.
12. **Concurrency.** Lifecycle operations use a dedicated nonblocking flock held across each full lifecycle transition. Scheduled refresh jobs are serialized by the updater state lock. The scheduled ownership check is an admission gate; disabling a timer does not cancel a service process already started by systemd and already past that gate.

## Defect found and corrected in this audit

The original disable and disable-recovery paths treated `systemctl disable --now` plus `ActiveState=inactive|failed` as sufficient. They did not read back `UnitFileState`, so a successful command could have been reported as DISABLED while the timer remained enabled. The original read-back also omitted `NeedDaemonReload`, allowing a restored on-disk fragment to coexist with stale effective systemd manager state.

Correction:
- both disable paths now request `UnitFileState`;
- success requires exactly `ActiveState=inactive` and `UnitFileState=disabled`;
- any mismatch is treated as uncertain and persisted as RECOVERY_REQUIRED;
- a regression test simulates systemctl returning success while UnitFileState remains enabled, verifies both normal disable and disable recovery fail closed, then verifies explicit recovery succeeds after the read-back changes to disabled.

## Adoption review

- No discovery path adopts resources.
- `initialize-ownership-ledger` and `adopt-existing-units` are separate interactive commands.
- Adoption uses exact typed confirmation and a canonical UUID attestation.
- It does not create, overwrite, enable, disable or delete unit files.
- Existing records prevent repeat adoption.
- If interrupted after the PLANNED adoption journal write, the record remains recoverable only through explicit recovery.
- Recovery is only available for resources already recorded by the ownership operation; it does not turn an unrecorded resource into an owned resource.

## Test manifest review

The validator uses a closed `EVIDENCE_LEVELS` allowlist. The additional value `local_filesystem_and_fault_injection` is not a wildcard and exactly matches the existing GeoIP test entry `routing-geoip-provider` in the integration branch's manifest. The GeoIP suite exercises local filesystem fixtures and injected transaction/crash failures.

The existing `ownership-ledger-store` manifest entry remains `local_filesystem_and_permissions`; its manifest metadata was not changed. The new evidence value does not claim that the ownership suite has live-systemd evidence. No `tests/test-manifest.json` edit was made.

## Changes in source_auto_update.py attributable to Ownership

The Ownership integration in this shared file is limited to:
- importing the systemd lifecycle and ledger initialization/opening helpers;
- generating the exact service/timer specs used as typed resource identity;
- providing the lifecycle factory and injecting the existing `systemctl` adapter;
- adding explicit initialize-ledger, adopt-existing-units and recover-existing-units operator flows with TTY confirmation;
- routing `configure()` enable/disable through the lifecycle API and persisting the enabled config only through the lifecycle callback;
- calling `verify_active()` before a scheduled refresh.

Client Whitelist source generation, candidate preparation/promotion, Panel template synchronization and rollback logic were not rewritten as part of this audit. No additional edit to `source_auto_update.py` was made during this audit because it is shared with the Client Whitelist workstream.

## Remaining limitations

- No disposable-VM test against a real systemd daemon has been run. CI uses local filesystem fixtures and a controlled systemctl adapter.
- The pilot proves resource identity and scheduler state, not successful routing-source refresh or application-level health.
- The scheduled ownership check is a point-in-time admission gate. A service process already launched by systemd and past the gate is not cancelled by a concurrent timer disable; this matches systemd's in-flight service semantics.
- A schedule change for an owned timer is deliberately rejected until a dedicated transactional reconfiguration operation exists.
- No uninstall or resource deletion path exists.
- No other resource type or creator path is covered by this pilot.

## Safety confirmation

No production VPS, systemd daemon, Panel, firewall, Docker or live network state was changed. No unmanaged resource was deleted, overwritten or automatically adopted. `modules/09-uninstall-components.sh` remains unchanged and fail-closed. Client Whitelist and Backup/Restore were not modified.


## Follow-up P2 review findings — 2026-12-17

### Activation compensation

The activation path sets `timer_enable_attempted = True` immediately before `systemctl enable --now` and tracks enabled-config publication separately. Any exception after the timer-enable attempt—including a failed/ambiguous command result or an exception at `after_enable` before `persist_enabled()` is attempted—enters compensating systemd disable and disabled-config persistence. Compensation is not accepted from command exit status: independent checks require timer `ActiveState=inactive`, `UnitFileState=disabled`, the config verifier to confirm `enabled=false`, and a fresh full file/systemd read-back with unchanged service/timer fragment identities and stable evidence. Recovery observations are saved with `RECOVERY_REQUIRED`; the original activation error is retained, and any compensation error is appended. The creator and explicit ENABLE recovery supply disabled-config persistence and an independent config verifier. Explicit DISABLE recovery is the restart path for an interrupted activation; no resources are removed.

Fault injection covers post-publication failures, systemd read-back failure, ACTIVE-ledger commit failure, a successful disable exit code with the timer still enabled, secondary compensation failures, and process termination between publication, systemd disable, disabled-config persistence and independent read-back.

### ACTIVE menu schedule actions

The ACTIVE Routing Sources menu displays the current daily/weekly cadence as read-only and exposes only status, disable, run-now, report, approve and rollback. Its old schedule-change entries and handlers are absent. OFF retains its existing enable choices; UNKNOWN remains status/report only. PTY regressions exercise the old ACTIVE choice numbers and verify they map only to safe actions or invalid input, never to schedule reconfiguration.


## Checkpoint refresh — 2026-12-18

### Exact-head evidence

Implementation/source/test HEAD reviewed: `b9daa2200de627156c88521b6cf329cbd4706f60`.

Push shell workflow:
- Run `50185900661`
- Fast/static job `154770873160`: SUCCESS
- Integration/filesystem job `154770872387`: SUCCESS

PR #35 shell workflow:
- Run `50185911400`
- Fast/static job `154770807756`: SUCCESS
- Integration/filesystem job `154770807052`: SUCCESS

All three PR #35 review threads are resolved:
- `PRRT_kwDOVxCxgM7FV0E1` — resolved;
- `PRRT_kwDOVxCxgM7FV0E9` — resolved;
- `PRRT_kwDOVxCxgM7FXled` — resolved (outdated, but explicitly resolved after evidence reply).

The Fast/static CI correction on this HEAD keeps the trusted fixture root at `root:root 0700` under `/var/lib`, elevates only `tests/source-provider.py`, creates its isolated mock systemd directory, and returns complete systemctl property read-back from the test adapter. The ordinary suite remains runner-owned. No security assertion was removed or relaxed.

### Current integration comparison

Current integration branch ref: `feature/mtproxyl-haproxy-nginx-inspector` at `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.

Ownership branch comparison:
- common merge base: `0d428205b37b871e3d1f9123e79a1e9f105a2596`;
- Ownership: 112 commits ahead and 4 commits behind the live integration branch;
- the four integration-only commits are `88cfeb5715ee11b492db3ade0251b06ec45017bc`, `de386fd8536f4b2b0975f9f269bd52c0b4fb34ae`, `c62173c4e4ce70651a20fae749868cfa503e04c0` and `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`. They correct/index the test-manifest evidence-level mismatch and update its audit/roadmap documentation.
- PR #35 base branch name remains unchanged. The PR metadata still reports base snapshot `762ad4eff77e848574586807f0e0071542355ddf`, while the live integration branch ref has advanced to `0ab33db...`. No PR base change, merge, rebase or branch synchronization was performed in this checkpoint.

### Client Whitelist compatibility comparison

WL HEAD reviewed: `219fd0831afbeaf77cd25fc7e03a406a8db0f567`, PR #36, still open.

- WL is 211 commits ahead of, and 0 behind, current integration; its merge base is current integration HEAD `0ab33db...`.
- Ownership and WL share historical merge base `0d428205...` and are divergent.
- Blob comparison at the two exact heads:

| Path | Ownership HEAD | WL HEAD |
|---|---|---|
| `lib/ownership/schema.py` | `688ae6646e7d4625da624444389e34013c261b45` | `5b91c34cfcc1ef3a00da77a92d9315a2df49c859` |
| `lib/ownership/store.py` | `ff540cddd4d8799ff54772d4540a68283a303c59` | same blob |
| `lib/ownership/systemd_lifecycle.py` | `1668b3d2281e27155ebc22dd7b4782ac8a2daa2f` | absent |
| `tests/ownership-store.py` | `d61cab87f68c4b5239b48175c1bdc91033ea8970` | `72575dd709ee9930e0f65af479852e1d86aefe8c` |
| `lib/routing/source_auto_update.py` | `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e` | `93bda632c6fead7ca5971e81570e8d62e8d623de` |
| `tests/source-provider.py` | `a1c8b863d51cde828cf24f3cb36406e95daa7da7` | `1d96793ad52bc0d94ef76127a988bfad06dd52b5` |

The WL HEAD does not yet include `lib/ownership/systemd_lifecycle.py`. Its current `source_auto_update.py::configure()` directly publishes the service and timer with the generic `atomic()` writer and calls systemctl, rather than delegating to the Ownership lifecycle. Therefore branch-level CI success is not evidence that the current WL HEAD is compatible with Ownership. That implementation must be semantically reconciled after the Ownership integration baseline is available; neither full shared file is an acceptable merge winner.

Required Client Whitelist invariants are recorded in the architecture contract and in the integration checklist below. In particular, do not overwrite or delete the owned systemd fragments from WL source promotion, retain the scheduled ownership admission gate before updater mutation, keep Ownership state distinct from Client Whitelist state, and preserve the WL candidate/Panel journal and deterministic resource-lock protocol.

### Disposable-VM acceptance

A dedicated procedure is now available at [OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md](../05_quality/OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md).

Status: **PREPARED / NOT_RUN**. The existing `tests/ownership-store.py` suite already exercises the lifecycle's transaction/crash hooks using a controlled systemctl adapter. The runbook reuses those existing hook points with the real lifecycle factory and real systemd in an isolated VM; no duplicate repository test harness was added.

Ownership remains **implementation- and CI-verified, but not fully accepted** until the disposable-VM evidence package passes and is reviewed. No production host was touched.

## Current VM acceptance source/harness baseline refresh — 2026-12-20

This append-only refresh supersedes the older runbook baseline references for future separately authorized VM acceptance. It does not record VM execution.

### Immutable identities

| Role | Commit | Tree |
|---|---|---|
| Ownership source under test | `a6b79e813a57595d2e225ec280e017d64d1857eb` | `568e78f6d6b80ff4344c13cfde685b400fadaf5e` |
| Separate runner/harness checkout | `9c2ab602a79ed5f7b2279abdec33bf1bde29c887` | `d7b501f184e37a15e190d1ec0f000b673c65d4d1` |
| Current branch/documentation HEAD at this refresh | `fb388d33618fe96bf3cdd503ce2fa4443a9e3055` | `27d6effdda5add0b6db5e3c324465052201519b3` |

The source-under-test commit is a single-parent commit with direct parent
`b86ba9b2267c0a0a55dfda28c8a198330bc04a89`. Its parent is 166 commits ahead /
0 behind Integration, with merge-base `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
The source commit is 167 ahead / 0 behind Integration.

The harness is a separate clean checkout. The selected harness commit
`9c2ab602a79ed5f7b2279abdec33bf1bde29c887` is six commits after the immutable
source commit. The current branch/documentation HEAD is 12 commits after the
source commit. Across that 12-commit delta, only these files changed:
- `docs/05_quality/OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md`;
- `docs/05_quality/OWNERSHIP_VM_ACCEPTANCE_EVIDENCE_SCHEMA.md`;
- `docs/05_quality/OWNERSHIP_VM_ACCEPTANCE_RUNNER.md`;
- `docs/07_repository_audit/OWNERSHIP_PROVENANCE_LIFECYCLE_FINAL_AUDIT_2026-12-17.md`;
- `tests/ownership_vm_acceptance_support.py` (the expected source commit/tree
  constants and acceptance parent pin).

No Ownership lifecycle implementation file changed after the selected source
commit. The runner imports the lifecycle under test only from the detached
source checkout. The harness checkout supplies the runner/support tools.
The preflight collector records `harness_commit` but does not enforce a fixed
harness SHA; the runbook therefore requires a manual exact commit/tree check
before preflight and records those identities separately.

### Exact-head CI — current branch HEAD `b9b723c21a7352681456b38d8ac8e1aebefb09eb`

All four required jobs completed SUCCESS on this exact branch HEAD:

| Trigger | Run | Job | Result |
|---|---:|---|---|
| Push | 50588856814 | Fast/static 156098185568 | SUCCESS |
| Push | 50588856814 | Integration/filesystem 156098185779 | SUCCESS |
| Pull request | 50588861282 | Fast/static 156098156826 | SUCCESS |
| Pull request | 50588861282 | Integration/filesystem 156098156570 | SUCCESS |

The successful runs include the updated support constants and current source/
harness documentation. No local test run is claimed.

### Review and acceptance status

- PR #35 remains OPEN / UNMERGED, targeting Integration at
  `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Three inline review threads are resolved; one is outdated and explicitly
  resolved. Review submissions remain COMMENTED, not APPROVED.
- Ownership disposable-VM acceptance remains **PREPARED / NOT RUN**.
- The runbook's immutable source commit is the lifecycle under test; the
  harness commit is a separate runner checkout. Neither CI nor preflight is VM
  acceptance.
- No VM, production VPS, real systemd mutation, Panel, firewall, Docker or
  network operation was performed. No merge, branch deletion, force-push,
  rebase or base change was performed.


## Status refresh — harness provenance hardening (2026-12-20)

This section supersedes the earlier manual-only harness verification notes above.

### Immutable source and harness identities

| Role | Commit | Tree |
|---|---|---|
| Ownership source under test | `a6b79e813a57595d2e225ec280e017d64d1857eb` | `568e78f6d6b80ff4344c13cfde685b400fadaf5e` |
| Separate VM runner/harness checkout | `b993db3e441ece4129173a8a066e44f756f8f174` | `5275d82899ef65e57c1b8d62ed3b4b1a6615e375` |
| Ownership implementation/test HEAD | `00ef2c28ffcce266639e51514f521daa475b4cc1` | See exact branch ref; this HEAD includes the runner pinning code and its fixture tests. |

### P2 harness provenance finding — addressed in code

The runner no longer accepts any clean checkout merely because it comes from the expected repository. The CLI now requires both `--expected-harness-commit` and `--expected-harness-tree` at preflight, snapshot, run and report.

- Harness commit/tree arguments must be full lowercase 40-character Git SHAs.
- Harness checkout must be clean and use the exact canonical credential-free `https://github.com/brusvv/server-deployment.git` origin.
- Preflight evidence schema is now version 3 and stores both `harness_commit` and `harness_tree`.
- Snapshot, live run and report revalidate actual commit/tree against the supplied pins and preflight evidence; a clean-but-wrong revision or post-preflight change fails closed.
- The separate harness pin is explicit in the runbook and Runner Guide. The source-under-test remains a distinct pinned checkout; the runner does not substitute its own current branch for the source checkout.

Regression fixtures cover wrong clean harness commit, wrong clean harness tree, non-canonical origin, schema-v3 preflight evidence, and the required CLI/report pins. Existing preflight and VM scenario boundaries are unchanged.

### Test fixture correction and exact-head CI

The first CI attempt after making the harness pins mandatory failed in two pre-existing fixtures that had not been updated to schema v3: one report fixture omitted `harness_tree`, and one CLI test omitted the new required flags. Both fixtures were corrected; the CLI requirement and validation were not weakened.

Code/test HEAD `00ef2c28ffcce266639e51514f521daa475b4cc1`:

| Trigger | Run | Fast/static | Integration/filesystem |
|---|---:|---|---|
| Push | [50592643888](https://github.com/brusvv/server-deployment/actions/runs/50592643888) | SUCCESS (`156109992446`) | SUCCESS (`156109992237`) |
| Pull request | [50592649167](https://github.com/brusvv/server-deployment/actions/runs/50592649167) | SUCCESS (`156109955253`) | SUCCESS (`156109955561`) |

The CI runs are repository fixture/static and integration regressions only. No local runner or VM execution is inferred from them.

### Review and acceptance boundary

- PR #35 remains OPEN / UNMERGED and targets Integration baseline `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- The harness provenance code fix is not a VM acceptance result.
- VM-01…VM-08 remain **NOT RUN**.
- No disposable VM, VPS, production systemd, Panel, firewall, Docker or network operation was performed.
- No merge, branch deletion, force-push, rebase or base change was performed.


## Status refresh — executable-to-harness provenance binding P2 (2026-12-20)

### Finding and correction

A clean pinned harness checkout alone did not prove that the operator actually executed the preflight/runner entrypoint from that checkout or imported its support module from the same checkout. A copied script could previously be invoked while supplying the hash of an unrelated clean harness directory.

The runner now uses `validate_executed_harness_tools()` before evidence or live actions:

- `__file__` must resolve to one of the two allowed entrypoints inside the exact pinned harness checkout: `tests/ownership-vm-preflight.py` or `tests/ownership-vm-acceptance.py`.
- The imported `ownership_vm_acceptance_support` module must be present in `sys.modules`, and both its loaded `__file__` and the module's actual path must resolve to the single expected support file inside that checkout.
- Entry-point and support-file bytes are read through `safe_read_file()` with no-follow semantics, stable inode/path identity checks, current-operator ownership, no hardlinks and a 2 MiB bound.
- The raw bytes are compared with `git show <expected-harness-commit>:<relative-path>` from the exact clean pinned checkout.
- Preflight and snapshot perform the check before creating/accepting evidence. Live run and report perform it before the live runner or evidence/report path.
- Symlinked files, copied entrypoints, external support-module imports, wrong paths and content drift fail closed.

### Immutable harness pin

The separate harness checkout is pinned to commit `b993db3e441ece4129173a8a066e44f756f8f174`, tree `5275d82899ef65e57c1b8d62ed3b4b1a6615e375`.

The four relevant blobs were independently fetched at that commit and compared with current PR #35 branch; all are identical:

| File | Blob SHA |
|---|---|
| `tests/ownership-vm-preflight.py` | `378d729c9bb943ad8bdc953b188fa645ce801683` |
| `tests/ownership-vm-acceptance.py` | `701dfa5b16340c90ba663f3e967a9476500c053d` |
| `tests/ownership_vm_acceptance_support.py` | `84e108010470c01eddbc6c037be59fc8686d6b9a` |
| `tests/ownership-vm-runner-tests.py` | `b75d1011128b4451b075bffe8a9a6a5e3599507c` |

### Adversarial regressions

The registered `ownership-vm-runner-adversarial` suite now proves:
- exact pinned entrypoint and support-module paths are accepted;
- copied entrypoints outside the pinned harness are rejected;
- support modules outside the pinned harness are rejected;
- modified entrypoint bytes are rejected even when the expected Git identity is mocked as clean;
- modified support-module bytes are independently rejected;
- the existing no-follow, hardlink, owner, evidence and explicit live-run gates remain active.

The runtime implementation was not replaced. The immutable source-under-test remains commit `a6b79e813a57595d2e225ec280e017d64d1857eb` / tree `568e78f6d6b80ff4344c13cfde685b400fadaf5e`; harness checkout is only the execution home for runner/support tools and must not supply lifecycle modules.

### Exact-head CI — `ee12eb3ca46b97565b61fb4f413c8ff04d60cce3`

All four required jobs completed SUCCESS:

| Trigger | Run | Fast/static | Integration/filesystem |
|---|---:|---|---|
| Push | [50594436268](https://github.com/brusvv/server-deployment/actions/runs/50594436268) | SUCCESS (`156115344211`) | SUCCESS (`156115344482`) |
| Pull request | [50594440373](https://github.com/brusvv/server-deployment/actions/runs/50594440373) | SUCCESS (`156115227878`) | SUCCESS (`156115227614`) |

The adversarial tests run only in fixtures; no real systemctl, VM acceptance or production operation was executed.

### Review and acceptance boundary

- PR #35 remains OPEN / UNMERGED, targets Integration `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`, and is not approved by CI.
- The P2 review threads about manual harness pinning, invalid CLI documentation and entrypoint/support binding are addressed in code/docs and await independent review resolution.
- VM-01…VM-08 remain **NOT RUN**.
- No disposable VM, VPS, production systemd, Panel, firewall, Docker or network operation was performed.
- No merge, base change, rebase, force-push or branch deletion was performed.


## Status refresh — PYC-safe pinned harness and direct-execution guard (2026-12-20)

This section supersedes earlier harness pins and manually checked execution notes above.

### Immutable acceptance identities

| Role | Commit | Tree |
|---|---|---|
| Ownership source under test | `a6b79e813a57595d2e225ec280e017d64d1857eb` | `568e78f6d6b80ff4344c13cfde685b400fadaf5e` |
| Separate VM runner/harness checkout | `e629b00338f77e27dffd83b47947034865cf67ab` | `f7cc3d372c7d6a198b5e49d73a78d48f81667561` |
| Exact code/test HEAD with PYC regression | `5a66bcd2d35c745492cbdff87abe00c03088b41` (superseded by `e629b003...` bootstrap-guard correction) | See current PR ref |

The harness is 66 commits ahead / 0 behind the immutable source commit. The
compare reports only these changed files: the two runner entrypoints, support
module, adversarial runner tests, test manifest, and the four Ownership
acceptance/audit documents. No Ownership lifecycle implementation file under
test changed after the source-under-test commit.

### PYC bootstrap and direct-execution boundary

The prior review identified a timestamp-valid poisoned `.pyc` risk: CPython
could execute cached support-module bytecode even while the adjacent source file
matched the pinned harness. Both protected entrypoints now perform the pinned
bootstrap before importing the support module:

- Protected commands require direct execution as `__main__`; imported or
  cached entrypoint execution is rejected using the entrypoint's own globals.
- The bootstrap validates the absolute, private, clean harness checkout, exact
  commit/tree, canonical credential-free origin and trusted `/usr/bin/git`.
- It reads the executing entrypoint and support source through no-follow,
  inode-stable, current-owner, no-hardlink bounded reads and compares each byte
  with `git show <pinned-commit>:<path>`.
- It replaces any preloaded `sys.modules["ownership_vm_acceptance_support"]`
  object and executes only `compile(verified_source_bytes, ...)`; the import
  statement that follows resolves to that freshly compiled trusted module.
- There is no longer an optional caller-supplied `entrypoint_globals` override;
  the guard uses only `globals()` from the actual entrypoint.

The adversarial fixture creates malicious support source of the same byte
length as the pinned source, compiles a timestamp-based `.pyc`, restores the
trusted source while preserving its mtime, and confirms that ordinary import
executes the poisoned bytecode. It then leaves that malicious module registered
in `sys.modules`, calls the pinned bootstrap, and verifies that the module is
replaced with the trusted source implementation, with no cached bytecode path
and the exact pinned commit/tree/source digest recorded.

### Exact-head CI

Code/test HEAD `e629b00338f77e27dffd83b47947034865cf67ab` passed all four
required shell jobs:

| Trigger | Run | Fast/static | Integration/filesystem |
|---|---:|---|---|
| Push | [50596743270](https://github.com/brusvv/server-deployment/actions/runs/50596743270) | SUCCESS (`156122560031`) | SUCCESS (`156122559756`) |
| Pull request | [50596748045](https://github.com/brusvv/server-deployment/actions/runs/50596748045) | SUCCESS (`156122577437`) | SUCCESS (`156122577294`) |

The first PYC fixture attempt exposed an absent `__cached__` attribute in the
test's dynamically imported module; the fixture now patches it with
`create=True`. The current exact-head jobs above passed after that correction
and after removal of the optional namespace override. This is GitHub Actions
fixture/static and integration CI only; it is not VM acceptance.

### Acceptance boundary

- PR #35 remains OPEN / UNMERGED, targeting Integration
  `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- The VM harness pin is now `e629b00338f77e27dffd83b47947034865cf67ab` /
  tree `f7cc3d372c7d6a198b5e49d73a78d48f81667561`; the runbook and Runner
  Guide use this exact pair.
- VM-01…VM-08 remain **NOT RUN**.
- No disposable VM, VPS, production systemd, Panel, firewall, Docker or
  network operation was performed.
- No merge, branch deletion, force-push, rebase or base change was performed.

## Status refresh — all runner CLI verbs use the pinned-source bootstrap (2026-12-20)

This section supersedes the earlier harness pin e629b003... and records the
follow-up to the Codex P2 that identified ordinary .pyc loading for
read-only list, validate and plan commands.

### Current immutable identities

| Role | Commit | Tree |
|---|---|---|
| Ownership source under test | `a6b79e813a57595d2e225ec280e017d64d1857eb` | `568e78f6d6b80ff4344c13cfde685b400fadaf5e` |
| Separate runner/harness checkout | `1c540f2b853801126b8dc8f498fadf645fef21f8` | `660be0b15b8113a507f328ace538668b159e984e` |

The harness is 83 commits ahead / 0 behind the immutable source commit. The
source-to-harness compare changes only:
- the preflight and acceptance runner entrypoints;
- the shared acceptance support module;
- runner adversarial tests and the test manifest;
- the Fast CI caller that supplies exact checkout identity to read-only CLI
  commands;
- Ownership acceptance and audit documentation.

No Ownership lifecycle implementation file under test changed after the
source-under-test commit.

### Safe-command .pyc P2 — addressed

All supported runner verbs now pass through the pinned-source support bootstrap
before support import: list, validate, plan, run and report. The parser
requires explicit harness commit/tree pins for the three read-only verbs too.
The bootstrap rejects empty or unknown direct commands before support import;
top-level help emits a static usage line and imports no support module.
Imported entrypoint execution remains available only to fixture tests and
cannot use the direct CLI bootstrap.

The Fast CI script derives commit/tree from the exact checkout, sets its
ephemeral checkout origin to the canonical credential-free repository URL,
and passes those pins to list, validate and plan. This keeps strict origin
and clean-checkout checks enabled in CI without embedding a stale SHA.

The adversarial fixture demonstrates a timestamp-valid poisoned .pyc,
proves that ordinary import selects the poisoned module, then proves that the
pinned bootstrap replaces a preloaded module and compiles verified source
bytes. It now covers the five supported runner verbs, plus empty/unknown
invocation and top-level help without support import.

### Exact-head CI

Ownership code/test + CI caller HEAD
`1c540f2b853801126b8dc8f498fadf645fef21f8` passed all four shell jobs:

| Trigger | Run | Fast/static | Integration/filesystem |
|---|---:|---|---|
| Push | [50598592663](https://github.com/brusvv/server-deployment/actions/runs/50598592663) | SUCCESS (`156128178559`) | SUCCESS (`156128178730`) |
| Pull request | [50598597746](https://github.com/brusvv/server-deployment/actions/runs/50598597746) | SUCCESS (`156128193685`) | SUCCESS (`156128193848`) |

Fast/static includes the 72-test Ownership runner fixture suite and executes
all three documented read-only CLI commands with dynamically derived
commit/tree pins. Integration/filesystem passed on both triggers as well.

### Acceptance and merge boundary

- PR #35 remains OPEN / UNMERGED, targeting Integration baseline
  `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- VM-01…VM-08 remain **NOT RUN**.
- No disposable VM, VPS, production systemd, Panel, firewall, Docker or
  network operation was performed.
- No merge, branch deletion, force-push, rebase or base change was performed.



## Exact runner/source provenance refresh — 2026-12-21

This section supersedes earlier harness commit/count references above. It is a
documentation and Git-provenance refresh only; it does not authorize or record
VM execution.

### Immutable identities

| Role | Commit | Tree |
|---|---|---|
| Ownership source under test | `a6b79e813a57595d2e225ec280e017d64d1857eb` | `568e78f6d6b80ff4344c13cfde685b400fadaf5e` |
| Separate runner/harness checkout | `4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8` | `5f3f461eba96efd541d35b921a10354190103a12` |
| Integration branch at revalidation | `f86896a2bec9b007b677082a3578b5ee781ccdf5` | `b959c753f496bf8f4263bf8489b9291aa2f0caa7` |
| Ownership PR branch at revalidation | `bd4a8f5efcb1c0f6dfc15ad621721d3e31604bcb` | `f486565730f566a054e5dd73c84173f4d3822d4c` |

GitHub's exact source-to-harness compare is **98 ahead / 0 behind**. The
changed-file list is limited to the Ownership VM preflight and acceptance
entrypoints, trusted launcher, shared test support, runner tests, test
manifest, Fast CI wiring and Ownership acceptance/audit documentation. No
Ownership lifecycle implementation file changed after the pinned source
commit; lifecycle modules remain loaded only from the detached source checkout.

The source pin and current Integration branch are no longer a simple
ahead-only relationship. Against current Integration HEAD
`f86896a2bec9b007b677082a3578b5ee781ccdf5`, GitHub reports the source commit
as **DIVERGED: 235 ahead / 167 behind**, merge-base
`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`. The source's direct parent is
**235 ahead / 166 behind**. The original source-baseline comparison remains
relative to the historical Integration checkpoint at that merge-base; it
must not be represented as the current branch comparison.

### Acceptance state

- PR #35 remains OPEN and unmerged.
- Fast/static CI on the current PR head
  `bd4a8f5efcb1c0f6dfc15ad621721d3e31604bcb` passed, including all 75
  tests/ownership-vm-runner-tests.py adversarial tests.
- This is local/CI fixture evidence only. VM-01…VM-08 remain **NOT_RUN**.
- No production VPS, live systemd lifecycle, live Panel, firewall, Docker or
  network mutation was performed. A separate user authorization remains
  required before any disposable-VM execution.
