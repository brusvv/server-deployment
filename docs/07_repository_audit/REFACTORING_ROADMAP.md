# Refactoring roadmap

## 1. Execution policy

Work only on the feature branch. Do not modify production VPSs. Keep each batch small and reversible. Re-run relevant tests and both CI jobs after every batch. Do not start a later phase while a P0 safety defect in its dependency chain remains open.

## 2. Phases

### Phase 0 — Baseline and audit completion

- [x] Record exact branch HEAD and recursive file inventory.
- [x] Map current CI jobs and test scripts.
- [x] Identify first confirmed destructive uninstall findings.
- [ ] Inspect all 262 tracked paths by functional area.
- [ ] Reconcile defect backlog statuses against current HEAD.
- [ ] Capture completed CI run and inspect both job logs.
- [ ] Produce call/dependency maps for installer, Remnawave, MTProxyL/HAProxy, routing, backup, migration and uninstall.
- [ ] Record all findings with path, function, severity and evidence.

**Exit gate:** no critical subsystem is marked audited without source review and relevant tests identified.

### Phase 1 — P0 safety stabilization

1. Make uninstall abort on service stop/disable failure.
2. Split component uninstall from full data destruction.
3. Add Docker ownership checks for project containers, networks, volumes and image references.
4. Ensure backup verification gates destructive operations.
5. Verify error propagation for subprocesses and external installer hand-offs.
6. Add tests for stop failure, partial Docker failure, shared image, shared volume, missing Compose and symlink/path edge cases.

**Exit gate:** destructive tests prove no files/resources are removed after a failed precondition.

### Phase 2 — Contracts and shared primitives

- Define normalized configuration and precedence. The target is a strict single-document JSON contract with no legacy `.env` migration path; see [Configuration target architecture](CONFIGURATION_TARGET.md).
- Configuration foundation added on the feature branch: typed schema v1, secure JSON reader, atomic writer, validation/export CLI and non-evaluating Bash adapter. It is not yet wired into runtime consumers; legacy env files remain active until the all-consumer cutover.
- [x] Complete the tracked Bash/Python configuration key, reader, writer, override and test-fixture inventory; exclude four orphaned settings from the target schema.
- [ ] Freeze provider-specific schema details after external HAProxy ownership and backend-only Telemt prerequisites are verified.
- Define component/action IDs and lifecycle state vocabulary.
- Define structured inspection results.
- Define ownership records.
- Define workflow/transaction result contracts and exit codes.
- Define safe atomic file replacement and backup interfaces.
- Document external provider/version contracts.

**Exit gate:** contracts have unit tests and at least two existing components use them without behavior changes.

### Phase 3 — Python library architecture refactor

- Follow [Python library architecture refactor plan](PYTHON_LIBRARY_REFACTOR_PLAN.md).
- Map Python imports, CLI entry points, state schemas, external callers and test coverage.
- Extract pure models/transformations first; preserve existing import paths with compatibility facades.
- Separate integration adapters, persistence, runtime inspectors, workflows and CLI presentation.
- Prioritize Server Guard, Domain Route Inspector, Remnawave API and whitelist lifecycle modules.
- Refactor in small batches with characterization and fault-injection tests; no simultaneous behavior changes.

**Exit gate:** high-risk modules have explicit dependency boundaries, compatibility tests pass, no circular imports exist, and apply/rollback behavior is covered.

### Phase 4 — Read-only inspection layer

- Add shared systemd, socket, process, Docker, filesystem and API inspectors.
- Separate observed evidence from operator attestation and derived state.
- Reuse one immutable snapshot per operation.
- Keep inspect/preview genuinely read-only.
- Add fixtures for missing tools, permissions, timeouts, contradictory evidence and partial output.

**Exit gate:** existing menus can consume normalized state without changing their user-visible behavior.

### Phase 5 — Transactional lifecycle layer

- Add resource-scoped locks.
- Add durable journal and recovery discovery.
- Add verified backup and candidate staging.
- Add atomic apply/reload/post-check/rollback helpers.
- Add crash/fault injection at each boundary.
- Migrate HAProxy SNI bootstrap and one other representative lifecycle workflow first.

**Exit gate:** crash recovery and rollback pass on disposable VM; concurrent operations are serialized safely.

### Phase 6 — Domain provider and update workflows

- Implement Remnawave update inspector, plan, backup, versioned migration provider and transaction.
- Verify eGamesAPI/upstream update interface before implementation; do not assume the management script command is stable.
- Keep DB/config backup verification mandatory.
- Protect ingress/SNI/PROXY, API token and firewall state by default.
- Reuse the same provider/transaction concepts for MTProxyL release updates only where contracts match.

**Exit gate:** update failure, partial container recreation, schema migration failure and health timeout are recoverable in disposable VM.

### Phase 7 — Menu redesign

- Add stable action registry and localized labels.
- Add overview/state screen and domain-oriented management sections.
- Build menus from normalized state and action prerequisites.
- Separate update, backup/restore, ingress, routing/security and diagnostics.
- Make unknown/conflicting/recovery-required states block unsafe operations.
- Add RU/EN menu snapshots and PTY navigation/cancel/EOF/non-TTY tests.

**Exit gate:** every visible action dispatches to a tested workflow; no UI path directly performs unmanaged mutation.

### Phase 8 — Measured optimization and cleanup

- Profile representative workflows and CI.
- Consolidate duplicated parsers/helpers only where semantics are identical.
- Remove dead code after reference and compatibility checks.
- Generate documentation indexes and test inventory where stable.
- Compare before/after timings and subprocess/API counts.

**Exit gate:** reproducible improvement without safety or coverage regression.

### Phase 9 — Runtime acceptance

- Disposable Ubuntu install for Standard/Extended/Extended+.
- Real MTProxyL + HAProxy topology and SNI/PROXY protocol acceptance.
- ACME HTTP-01 and public :443 handoff.
- Remnawave update/restore rehearsal.
- Cascade A→B traffic acceptance.
- Firewall and routing fault injection.
- Full restore from consistent DB/config snapshot.

**Exit gate:** evidence recorded against exact commit, OS image, dependency versions and test environment.

## 3. Workstream dependencies

```text
Audit completion
      |
      v
P0 uninstall / backup / error propagation
      |
      v
Config + state + ownership contracts
      |
      v
Read-only inspectors
      |
      v
Transaction / journal / rollback
      |
      +------> Remnawave update workflow
      |
      +------> MTProxyL / HAProxy lifecycle
      |
      v
Action registry + menu redesign
      |
      v
Measured optimization + runtime acceptance
```

## 4. Change management

Each batch should include:
- exact baseline and target commit;
- touched files and reason;
- tests added/changed;
- commands run and result;
- rollback/revert instruction;
- operational impact classification;
- whether runtime acceptance is still required.

Avoid combining a behavior change, a large code move and menu redesign in one commit.

## 5. Immediate next batch

Continue Phase 0 with the remaining high-risk areas in this order:
1. backup/restore and archive path handling;
2. config parsing and precedence (source inventory and generic JSON foundation are complete; harden and validate the foundation, then migrate every reader/writer to it and remove legacy env files in the clean-install cutover);
3. Remnawave API and secret persistence;
4. MTProxyL release/pinned installer contracts;
5. HAProxy runtime transaction;
6. routing/firewall apply and rollback;
7. installer profile orchestration and all management-menu branches;
8. migration, WARP/MASQUE and cascade;
9. test manifest, docs drift and stale defect backlog.

Do not implement menu changes yet.


## 6. Additional ingress topology workstream

The operator wants a future choice between MTProxyL-managed HAProxy and a standalone external HAProxy. This is an architecture option, not an implemented feature. The current branch supports only the MTProxyL-managed topology.

Before external mode implementation:
1. Introduce a provider identity/ownership contract while preserving the current behavior.
2. Prove in a disposable VM whether MTProxyL/Telemt can run without the bundled HAProxy.
3. Define independent WEB/Selfmask and ACME :80 ownership.
4. Implement standalone HAProxy provider only if those prerequisites pass.
5. Add staged high-port validation, :443 cutover, rollback, reboot, upgrade and uninstall acceptance.

Detailed contract and gates: [Ingress topology options](INGRESS_TOPOLOGY_OPTIONS.md).


## 7. MTProxyL admission and adoption workstream

The operator wants to remove the verified-only admission restriction. Separate discovery/adoption from certification and privileged mutation:

1. Inventory existing/custom installations read-only, without requiring registry membership.
2. Keep the compatibility registry as a certification source, not a discovery allowlist.
3. Build capability-level inspection for Telemt, HAProxy, WEB, Selfmask, ACME and PROXY Protocol.
4. Permit isolated experimental install only with mandatory archive integrity checks.
5. Keep public cutover, update and uninstall behind capability and ownership gates.

Detailed policy and operation matrix: [MTProxyL installation admission](MTPROXYL_INSTALLATION_ADMISSION.md).


## 8. P0 lifecycle safety implementation gate

The detailed implementation sequence is in [P0_LIFECYCLE_SAFETY_PLAN.md](P0_LIFECYCLE_SAFETY_PLAN.md). Current source review confirms AUD-001 and AUD-002 remain present on the audit baseline, and restore findings AUD-007, AUD-009 and AUD-011 remain open. Do not start broad runtime configuration cutover or destructive menu work before the relevant P0 lifecycle gates are satisfied.
