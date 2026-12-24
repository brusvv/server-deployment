# Refactoring roadmap

**Latest source implementation/test baseline:** `72b3116cf3fa60071d9498692d6e34fa61c8a6d3` (2026-12-15; push + PR Fast/static and Integration/filesystem, plus Remnawave Migration/API fixtures all PASS). Documentation updates are tracked separately and require their own exact-head CI verification.  
**Scope:** selected management UI/CLI, ingress discovery/evidence, configuration and lifecycle source paths; this is not a completed file-by-file audit.  
**Current disposition:** component uninstall and restore remain fail-closed/disabled rather than fully implemented; configuration foundation is not yet wired into all runtime consumers; all read-only menu actions and five mutating TUI-only actions (`backup.create`, `routing.generation.source.select`, `routing.sources.edit`, `routing.dlc.prepare`, `routing.sources.provider.select`) use the shared dispatcher. The DLC and provider workflows now exercise typed plan/result lifecycles with separate resource and recovery semantics. See §29, [Routing DLC prepare design](ROUTING_DLC_PREPARE_ACTION_DESIGN.md) and [Source Provider Transaction Design](SOURCE_PROVIDER_TRANSACTION_DESIGN.md).

## 1. Execution policy

Work only on the feature branch. Do not modify production VPSs. Keep each batch small and reversible. Re-run relevant tests and both CI jobs after every batch. Do not start a later phase while a P0 safety defect in its dependency chain remains open.

## 2. Phases

### Phase 0 — Baseline and audit completion

- [x] Record exact branch HEAD and recursive file inventory.
- [x] Map current CI jobs and test scripts.
- [x] Identify first confirmed destructive uninstall findings.
- [ ] Complete the file-by-file audit of the 313 tracked file blobs at source baseline `f61fa08`; update the count only when a new source baseline is recorded.
- [ ] Reconcile defect backlog statuses against current HEAD.
- [ ] Capture completed CI run and inspect both job logs.
- [ ] Produce call/dependency maps for installer, Remnawave, MTProxyL/HAProxy, routing, backup, migration and uninstall.
- [ ] Record all findings with path, function, severity and evidence.

**Exit gate:** no critical subsystem is marked audited without source review and relevant tests identified.

### Phase 1 — P0 safety stabilization

Current mitigation is intentionally fail-closed, not a finished uninstall/restore implementation.

1. Keep component removal blocked: `modules/09-uninstall-components.sh` performs read-only inventory and exits before confirmation or mutation. Do not re-enable legacy removal.
2. Implement durable ownership records, resource-creation records and explicit adoption before any component stop, Compose teardown or filesystem deletion is restored.
3. Keep Docker volumes, shared images, networks and orphan resources preserved unless exclusive ownership can be proven resource by resource.
4. Keep restore disabled: archive validation exists, but staged no-follow apply, durable journaling, rollback and recovery are not implemented.
5. Complete archive resource limits and path/symlink race analysis before a restore implementation is enabled.
6. Preserve subprocess failure propagation and test every destructive boundary with stop failure, partial Docker failure, shared resources, missing Compose, symlinks and interrupted execution.

**Exit gate:** component removal and restore remain unavailable until their ownership/transaction contracts and fault-injection tests pass on a disposable VM. A fail-closed command is a safety mitigation, not evidence that the feature is complete.

### Phase 2 — Contracts and shared primitives

- Define normalized configuration and precedence. The target is a strict single-document JSON contract with no legacy `.env` migration path; see [Configuration target architecture](CONFIGURATION_TARGET.md).
- Configuration foundation added on the feature branch: typed schema v1, secure JSON reader, atomic writer, validation/export CLI and non-evaluating Bash adapter. It is not yet wired into runtime consumers; legacy env files remain active until the all-consumer cutover.
- [x] Complete the tracked Bash/Python configuration key, reader, writer, override and test-fixture inventory; exclude four orphaned settings from the target schema.
- [ ] Freeze provider-specific schema details after external HAProxy ownership and backend-only Telemt prerequisites are verified.
- `config/management-actions.json` currently contains 26 actions (25 read-only, one TUI-only mutating backup action). A first typed `ActionPlan`/`ActionResult` contract now exists as a pure model; argument schemas, capability checks, structured errors and workflow integration remain incomplete.
- Reconcile `management-actions.json`, `management-menu-actions.json`, the Bash dispatcher and CLI parser so they cannot drift.
- Define component/resource/capability IDs and lifecycle state vocabulary.
- Define structured inspection/evidence results, ownership records and workflow/transaction result contracts.
- Define safe atomic file replacement and backup interfaces.
- Document external provider and MTProxyL capability/version contracts.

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

Read-only inspectors already exist for several areas, including ingress provider discovery, MTProxyL runtime inspection, domain routing and routing protection. The gap is their incomplete normalization and reuse.

- Define a shared immutable inventory/evidence contract and collectors for systemd, sockets, processes, Docker, filesystem and APIs.
- Adapt existing inspectors rather than creating duplicate collectors.
- Separate observed evidence from operator attestation and policy-derived state.
- Reuse one immutable snapshot per operation and revalidate volatile facts before apply.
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

### Phase 7 — Menu and CLI convergence

The first screen extraction has already happened: `installer/manage.sh` is now a 173-line entrypoint/home-menu module and task-area screens live under `installer/management/menus/`. This is not yet a presentation-only UI.

- Complete the action registry contract and eliminate parallel hand-maintained mappings.
- Route all screen actions through the shared application boundary; current catalog has 60 entries, with 35 still marked `legacy_direct` (34 mutating, 1 destructive). All read-only actions and `backup.create` are migrated.
- Move domain-state calculation and visibility policy out of screen files into normalized inspectors/policies.
- Keep the overview as a consumer of shared snapshots, not a separate source of state.
- Separate update, backup/recovery, ingress, routing/security and diagnostics by operator task.
- Make unknown/conflicting/recovery-required states block unsafe actions.
- Add RU/EN menu snapshots and PTY navigation/cancel/EOF/Ctrl+C/non-TTY tests.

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

Do not broaden the menu redesign or expose mutating CLI actions before P0 lifecycle and action/workflow contracts are satisfied. Behavior-preserving fixes and focused screen extraction may continue, but they must not introduce new direct action paths or alter operational behavior.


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

The detailed sequence is in [P0_LIFECYCLE_SAFETY_PLAN.md](P0_LIFECYCLE_SAFETY_PLAN.md).

- AUD-001/AUD-002 were confirmed on the historical audit baseline. On the current source baseline, component removal is disabled before confirmation and has no destructive side effects. This mitigates the risk but does not implement ownership-aware removal.
- AUD-007/AUD-009/AUD-011 remain open as a transactional restore problem. Archive validation is present; restore is disabled and performs no destination writes.
- Latest exact-HEAD CI evidence is recorded in [the branch checkpoint](BRANCH_CHECKPOINT_2026-12-14.md). CI success does not replace disposable-VM lifecycle acceptance.
- Do not enable uninstall/restore, broad runtime configuration cutover or destructive menu actions until the relevant P0 gates pass.


## 10. Management UI/CLI continuation — verified at `64484a7`

The detailed action counts and remaining read-only list are maintained in
[Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md).
The current facts at this exact source head are:

- 12 registered read-only actions in `config/management-actions.json`;
- 60 menu catalog entries / 57 distinct action IDs;
- 11 shared-dispatcher entries and 49 `legacy_direct` entries;
- legacy safety breakdown: 13 read-only, 35 mutating, 1 destructive.

The CLI and action dispatcher remain separate handwritten maps. The JSON
registry is validated against them but does not yet execute them. The TUI
screen split is not presentation-only: state calculations and some direct
backend invocations remain in screen modules. Do not equate the catalog's
`manage_run` coverage with a complete subprocess/navigation graph.

### Ordered next slice

1. Preserve all mutating/destructive legacy paths as TUI-only; do not expose
   apply, update, disable, rollback, restore, uninstall or API mutation as
   generic CLI actions.
2. Finish the remaining safe read-only action migration, using the exact list
   in `MANAGEMENT_UI_INVENTORY.md`. The Server Guard inspect and preview actions are complete; continue with its
   rollback-preview/backup-list/allowlist operations and nftables preview. Keep typed `--profile-name`
   input mandatory for CLI, preserve the current TUI default
   `StealConfig` at the TUI adapter only, and allow optional backup selector
   only for rollback-preview. Never give dispatcher defaults that make a CLI
   request target an implicit profile.
3. For each migrated action, test empty/missing/repeated/unknown arguments,
   output/exit-code behavior, API or filesystem failure, and parity with the
   previous argument vector. Add negative assertions that the screen no
   longer calls the backend directly for that action.
4. Only after safe read-only coverage is materially complete, introduce a
   shared structured result model and move CLI/TUI rendering to adapters.
5. Make the action schema the canonical command metadata source. Generate or
   derive CLI grammar and dispatcher adapter invocation from it; eliminate
   duplicated route tables, but do not use `eval` or construct arbitrary
   function names from input.
6. Reconcile navigation graph, visibility predicates and nested external
   tool hand-offs separately from the executable action catalog.
7. Begin mutating workflow support only after plan, typed confirmation,
   capability/ownership gates, revalidation, journal, apply, verify and
   recovery contracts are implemented and fault-tested.

This is a work order, not a completion claim. Server Guard inspect/preview
are migrated; other Server Guard and nftables read-only actions remain.


## 11. Management UI/CLI continuation — source HEAD `89fcaf0`

Latest counts are maintained in [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md):

- 15 registered read-only actions;
- 60 menu catalog entries / 57 distinct action IDs;
- 14 shared-dispatcher entries / 46 legacy-direct entries;
- legacy safety breakdown: 10 read-only, 35 mutating, 1 destructive.

All five Server Guard read-only operations (inspect, preview, rollback-preview, backup listing, allowlist inspection) now use the shared dispatcher from the TUI and have explicit CLI routes. The optional rollback backup selector is validated separately; the profile remains mandatory for CLI. Apply, update and rollback remain outside this read-only registry migration.

The first integration run for the code batch found an outdated PTY test assertion that still expected a direct allowlist backend invocation. The assertion has been changed to require dispatcher usage and prohibit the old call. The rerun for the corrected source is pending; do not mark this batch green until Fast/static and Integration/filesystem jobs both pass on the same HEAD.

Next: migrate nftables Guard preview, then the Client Whitelist read-only actions. Preserve backend behavior and avoid introducing a second preview implementation. Update counts and the checkpoint after each verified batch.


## 12. nftables Guard preview migration — 2026-12-14

Implementation baseline before this documentation update: `4844c0369cb131bfb72b7cc034b6b80c01e7ecea`.

The nftables Guard preview is now a registered read-only action, `protection.nftablesguard.preview`. TUI status detection and the explicit Preview menu item share the same dispatcher/backend path; CLI exposes `routing protection nftables-guard preview`. The registry, menu catalog, dispatcher, CLI and PTY/contract assertions have been updated together.

Current inventory: 16 registered actions, 15 shared-dispatcher menu entries, 45 legacy-direct entries (9 read-only, 35 mutating, 1 destructive). See [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md) for the remaining read-only actions.

CI on code HEAD `4844c03`: Remnawave migration/API fixtures passed; Fast/static and Integration/filesystem remain in progress at the time of this update. The migration is not accepted until both complete.

Next bounded slice: migrate Client Whitelist read-only inspection and preview actions, starting with the status path. Preserve the existing lifecycle state semantics and keep mutating enable/disable/reconcile actions out of this read-only batch.


## 13. Client Whitelist read-only migration — 2026-12-14

Implementation HEAD: `957664d9bfaba8b763235118ae2e7aab72557b82`.

The following Client Whitelist read-only operations now use the shared Action Registry/dispatcher from the TUI and CLI:

- lifecycle inspection: `routing.clientwhitelist.inspect`;
- Response Rules/template preview: `routing.clientprotection.preview`;
- safe-disable preview: `routing.clientwhitelist.disablepreview`;
- source-set preview: `routing.clientwhitelist.sourcespreview`.

The source preview is exposed as `routing sources client-whitelist-preview`. It retains the existing `source_preview()` behavior and does not build or write the generated artifact. Enable, disable, update, and reconcile remain outside this read-only migration.

Current inventory: 20 registered actions; 19 shared-dispatcher and 41 legacy-direct menu entries; 5 read-only, 35 mutating, and 1 destructive legacy entries. Five read-only legacy actions remain.

Acceptance: Fast/static, Integration/filesystem, and migration/API fixtures must all pass on the same resulting HEAD. Next bounded candidates: backup listing and cascade audit. After the read-only migration, continue with structured action results and registry-derived CLI routing before designing mutating workflow orchestration.


## 14. Cascade audit action migration — 2026-12-14

Implementation HEAD: `bc89fea235fddc7ee3e8781eaf93f16c989e4785`.

The read-only cascade audit is now registered as `diagnostics.cascade.audit` and dispatched through the common boundary from both TUI and CLI. Role selection is explicit and validated as A/B; the existing audit script and output are preserved. No service/firewall mutation or secret inspection was introduced.

Current menu/action counts: 21 registered actions; 60 menu entries / 57 distinct IDs; 20 shared-dispatcher / 40 legacy-direct entries. Legacy-direct safety classes: 4 read-only, 35 mutating and 1 destructive. Four read-only legacy entries remain: backup listing, client-template inspection, routing source-update report and Remnawave users audit.

A first fast/static run exposed a missing test-fixture environment variable; after fixing it, the next run exposed a stale menu-catalog action ID. Both were test/catalog integration issues, not audit backend failures. The catalog ID is now aligned with the registry. CI for the resulting exact HEAD is pending and must pass before this slice is accepted.

Next: migrate backup listing only after preserving its root-only access and full archive-validation behavior. The list operation validates each archive and may be expensive for large archives; do not change this semantic to a metadata-only listing as part of the dispatcher migration. Backup create and restore remain outside the read-only action.


## 15. Backup listing action migration — 2026-12-14

Implementation HEAD: `13b66133ce971caeb02a1cc35007d87c791c9e23` (CI validation pending).

The existing `backup.list` TUI call now goes through the shared dispatcher, with a matching CLI route `manage.sh backup list`. The action registry marks it read-only and `requires_root: true`; the underlying backup module still calls `require_root`, so the privileged access boundary is enforced by the backend rather than trusting UI metadata.

The archive listing behavior was intentionally left unchanged: every `.tar.gz` archive is passed to `lib/backup_archive.py` and displayed as VALID/INVALID. This preserves the full structural and safety validation semantics; it may be CPU/IO-intensive for large archives. No metadata-only shortcut was introduced. Backup creation and restore are not exposed through this read-only action.

Current catalog counts: 22 registered actions; 60 menu entries / 57 distinct IDs; 21 shared-dispatcher / 39 legacy-direct entries. Legacy-direct safety classes: 3 read-only, 35 mutating and 1 destructive. Three read-only legacy entries remain: client-template inspection, routing source-update report and Remnawave users audit.

CLI and contract tests now check dispatch, argument rejection, root metadata/backend enforcement and archive-validator invocation. CI for the implementation HEAD is pending. Do not mark the slice accepted until Fast/static, Integration/filesystem and Migration/API fixtures all pass on the same HEAD.

Next bounded slice: inspect `remnawave.clienttemplates.inspect` for secret-safe output and explicit API permission handling before migrating it.


### CI follow-up for section 15

Final code HEAD: `0c5aa453d188a4f80ff9e46165dfa2f901270881`. Fast/static and Migration/API fixtures passed. Integration/filesystem failed during prerequisite setup because the official Xray GitHub Releases endpoint repeatedly returned HTTP 500 for the `.dgst` download; the integration test suite was skipped. Treat this as an infrastructure/external dependency blocker, not as a successful integration validation. Retry CI on the next branch HEAD; do not remove or weaken official Xray SHA-256 verification to get a green result.


## 16. Xray template inspection action migration — 2026-12-14

Implementation HEAD: `61ca13e4314b6da41d13c90455c10027b203f522` (CI validation pending).

The read-only `remnawave.clienttemplates.inspect` call now uses the shared dispatcher in both the Client Subscriptions TUI screen and CLI. The public CLI route is `manage.sh routing subscriptions inspect-xray-template`; missing and extra arguments fail with usage exit code 2.

The existing `lib/routing/whitelist/api.py inspect-client-xray` backend is retained. It uses the unified Server Deployment credential file and validates the `subscription-templates` consumer. Its optional Host-binding check validates `client-host-inspector` against that same shared token. The inspection does not create tokens, update templates, write state, or call PATCH.

The inspection reports template outbound tags/protocols, Remnawave dynamic outbound directives, and Panel-level Host binding. It deliberately does not claim that a user can access the Host through a Squad or that the generated subscription contains a working proxy outbound; both remain `NOT_VERIFIED`. API credentials and authorization headers are excluded from the result, with a fixture regression assertion.

Catalog after this slice: 23 registered actions; 60 menu entries / 57 distinct IDs; 22 shared-dispatcher / 38 legacy-direct entries. Legacy-direct safety classes: 2 read-only, 35 mutating and 1 destructive. Remaining read-only legacy actions: routing source-update report and Remnawave users audit.

CLI fixture, registry-contract and API secret-output tests were added. Exact-HEAD CI is pending; do not mark the slice accepted until Fast/static, Integration/filesystem and Migration/API fixtures all pass on the same HEAD.

Next bounded slice: migrate `routing.source_updates.report` as a read-only report. Do not include source refresh, schedule configuration or any mutating update operation.


### CI follow-up — Xray template inspection action

Validated PR head `30612e91426744d480e9c62cfbc3045674e184c6`:

- Fast/static regressions: **PASS** (run [49288554253](https://github.com/brusvv/server-deployment/actions/runs/49288554253)).
- Integration/filesystem regressions: **PASS** in the same run; HAProxy setup and latest official Xray installation plus published SHA-256 verification also passed.
- Migration/API fixtures: **PASS** (run [49288554199](https://github.com/brusvv/server-deployment/actions/runs/49288554199)).

The first fast/static attempt on the earlier implementation head caught the action-ID naming contract; the identifier was normalized to `remnawave.clienttemplates.inspect` and the complete three-check set passed on the head above. The implementation slice is accepted. No live Panel or VPS validation is claimed.


## Source refresh — read-only routing update report migration (2026-12-14)

Implementation HEAD: `675ed692346a6cb5a4a71d6bd69a36fd52d1d5b1` (all required CI checks passed).

- Registered `routing.sourceupdates.report` as a read-only action and moved the source-update report menu entry to the shared dispatcher.
- CLI: `manage.sh routing updates report`; missing and extra arguments are rejected. The existing `routing updates status --json` route remains unchanged.
- The backend still reads the existing Markdown report from the same state path. No source refresh, candidate approval, rollback or scheduler operation is invoked.
- Review found that the old generic exception handler persisted a FAILED result even when the `report` read failed. That would have violated the read-only contract. The report path now has a dedicated read-only branch: missing report returns `NO_REPORT`; existing report is displayed; unsafe symlink/non-regular paths or read failures return an error without calling `persist()` or writing state.
- Added regression coverage for missing, existing and symlinked report paths, asserting that no state persistence occurs. Added CLI argument/dispatch and action-contract checks.
- Catalog: **24** registered actions; **60** menu entries / **57** distinct action IDs; **23** shared-dispatcher / **37** legacy-direct entries. Legacy-direct safety classes: **1** read-only, **35** mutating and **1** destructive.
- The sole remaining read-only legacy menu action is `remnawave.users.audit` (`manage_users_audit`).

### CI follow-up — source-update report action

Validated PR head `675ed692346a6cb5a4a71d6bd69a36fd52d1d5b1`:

- Fast/static regressions: **PASS** (run [49289229286](https://github.com/brusvv/server-deployment/actions/runs/49289229286)).
- Integration/filesystem regressions: **PASS** in the same run; HAProxy setup and latest official Xray installation plus published SHA-256 verification passed.
- Migration/API fixtures: **PASS** (run [49289229148](https://github.com/brusvv/server-deployment/actions/runs/49289229148)).

No live VPS/source refresh was performed. No scheduler, Panel template or firewall changes were made.

Next bounded slice: inspect `remnawave.users.audit` for read-only behavior and secret-safe output before migrating its TUI callsite and CLI route. Do not include user creation, modification or deletion.


## Source refresh — final read-only menu action migration (2026-12-14)

Implementation HEAD: `7dbee48368568166885a9dd72819f027d3dca955` (all required CI checks passed).

- Migrated `remnawave.users.audit` to the shared Action Dispatcher. The Data Transfer TUI no longer invokes the user-migration module directly.
- Added `manage.sh remnawave users audit`. The CLI requires an interactive TTY; the action also declares `requires_root: true`, and the existing module enforces root before running.
- The action is intentionally interactive because it asks for the target Panel URL and a target Panel API token through `/dev/tty`. The token is not passed in CLI arguments, printed or persisted.
- Hardened the audit's transient data handling: `umask 077`, private temporary directory, mode-0600 auth file, token unset after writing the auth config, and automatic temp-directory cleanup. Source user credentials are no longer passed to `jq` through process arguments; one protected per-user temp file is used instead, avoiding repeated parsing of the full user export.
- Kept the audit read-only: the source database queries are SELECT-only, target API calls are GET-only, and the audit does not create, update or delete users or Panel objects. Existing warnings and limitations remain visible: no target-side HWID/history reconciliation and no accumulated-counter equivalence guarantee.
- Added TTY dispatch fixtures, root/TTY/action contract assertions and secret-handling regression checks.
- Catalog: **25** registered actions; **60** menu entries / **57** distinct action IDs; **24** shared-dispatcher / **36** legacy-direct entries. Legacy-direct safety classes: **0** read-only, **35** mutating and **1** destructive. All read-only menu actions now use the shared dispatcher.

### CI follow-up — final read-only action

Validated PR head `7dbee48368568166885a9dd72819f027d3dca955`:

- Fast/static regressions: **PASS** (run [49290736921](https://github.com/brusvv/server-deployment/actions/runs/49290736921)).
- Integration/filesystem regressions: **PASS** in the same run; HAProxy setup and latest official Xray installation plus published SHA-256 verification passed.
- Migration/API fixtures: **PASS** (run [49290743347](https://github.com/brusvv/server-deployment/actions/runs/49290743347)).

No live source database or target Panel audit was run. No VPS, Panel, scheduler, subscription or firewall state was changed.

## Next phase — mutation lifecycle and CLI/TUI UX

The read-only migration batch is complete. Do not move the remaining 35 mutating or one destructive legacy menu entries into the generic dispatcher until the shared mutation lifecycle is implemented and tested:

1. Build a typed plan with exact target resources, preconditions, diffs and expected side effects.
2. Show the plan and require explicit confirmation appropriate to the risk.
3. Revalidate state and ownership immediately before applying.
4. Apply through one backend operation with an operation journal and idempotency/retry contract.
5. Verify the resulting state and expose partial/ambiguous outcomes.
6. Provide a bounded recovery/rollback path where technically safe; destructive operations must remain separately gated.

Next implementation step: audit the remaining mutating action catalog and group it by resource lifecycle, then choose one bounded workflow to implement the plan/confirm/apply/verify contract end to end. Preserve the current menu as a stable interface until that lifecycle is proven.


## Mutation inventory and first vertical slice — 2026-12-14

The remaining legacy mutations have been grouped by resource family in [Mutating Action Inventory](MUTATING_ACTION_INVENTORY.md). This is an evidence-based implementation order, not a claim that the listed actions already satisfy a shared workflow.

The first vertical slice is `backup.create`: it is local-only, has an existing archive validator, stages and publishes without overwriting, and has focused filesystem fixtures. Its plan/confirm/revalidate/apply/journal/verify/recovery contract is specified in the inventory. Restore remains disabled and no mutating CLI route is authorized by this decision.

Do not start by wrapping every legacy call in a generic dispatcher. First prove the lifecycle end to end for backup creation, including interrupted-operation and ambiguous-result tests. Then extract only the reusable typed plan/result/journal primitives that the next config-only workflow actually needs.


## Backup lifecycle implementation checkpoint — 2026-12-14

Implementation HEAD: `0c04e4e9f90428f791ffb5de6a78e8af3d40b19a`.

- Added a backup-specific plan display and mandatory TTY approval; this deliberately bypasses the generic `SD_ASSUME_YES` shortcut.
- The displayed plan includes destination, included source roots, excluded system/data classes and a SHA-256 digest.
- The source-root set and destination digest are recomputed after approval; stale plans fail before staging.
- Updated the filesystem test to use a PTY and prove that decline creates no archive even when `SD_ASSUME_YES=1`.
- Fixed the initial filesystem fixture failure: archive counting now handles a destination that does not exist yet, and the decline case explicitly asserts that the directory remains absent. Added a ShellCheck-clean failure diagnostic.
- Corrected plan digest and TTY rendering newline delimiters.
- Existing archive format, archive validator semantics, staging and no-overwrite publication are unchanged.
- This is only the first lifecycle increment. Journal, crash reconciliation, final-path verification and fault-injection remain open. The action remains legacy-direct and no mutating CLI route was added.
- CI for code HEAD `0c04e4e9f90428f791ffb5de6a78e8af3d40b19a`: push Fast/static **PASS** and Integration/filesystem **PASS** in run [49315213760](https://github.com/brusvv/server-deployment/actions/runs/49315213760); migration/API fixtures **PASS** in run [49315225404](https://github.com/brusvv/server-deployment/actions/runs/49315225404). The matching PR workflow was queued at the last status read and still requires confirmation.

Next: implement the private append-only journal and interrupted-operation reconciliation under the existing `STATE_DIR`; validate the archive again at its final published path; add fault-injection coverage before dispatcher migration.


## Backup lifecycle — journaled apply and reconciliation

Implementation HEAD: `de5b0f685713dbf623d33b6f3251a24b02f19569`.

The first backup lifecycle increment has been extended beyond plan/confirm/revalidate:

- Added a private append-only JSONL operation journal and a persistent exclusive lock under the configured `STATE_DIR`.
- The backup create path records the operation before staging, records the owned temporary path, stores the validated staging digest, and records publication and final verification.
- A reconciliation pass runs under the same lock before every new create. It cleans only a registered unpublished staging artifact. A published archive is revalidated at its final path and compared with its recorded digest; an unprovable result is retained as ambiguous and blocks another create.
- The create operation validates the archive twice: before publication and again through its final pathname after publication.
- Push and PR Fast/static plus Integration/filesystem suites and the Migration/API fixtures passed on the same implementation HEAD. See [Mutating Action Inventory](MUTATING_ACTION_INVENTORY.md) for run IDs and detailed acceptance evidence.

Next bounded step: fault-injection and concurrency acceptance. Exercise tar and validator errors, no-overwrite publication collision, process termination during staging, process termination after publication but before the journal's `published` event, and ambiguous final-path verification. Verify recovery is idempotent and preserves every ambiguous published archive. Only after these tests pass should `backup.create` move into the Action Dispatcher. Keep restore disabled and do not expose a mutating CLI route.


## Backup lifecycle acceptance — 2026-12-14

Implementation HEAD: `e83988106915e657ddcf65096576613649d6ccf5`.

Fault-injection acceptance is now implemented and green:

- tar and archive-validator failures;
- no-overwrite publication collision;
- process death after staging and before publication;
- process death immediately after publication and before its journal event;
- concurrent second creator while the first holds the exclusive lock.

Recovery was verified to remove only the operation-owned unpublished temporary file, and to retain and validate the final archive after an ambiguous publication boundary. Push and PR Fast/static + Integration/filesystem and Migration/API fixtures all passed on this exact HEAD. Detailed evidence is in [Mutating Action Inventory](MUTATING_ACTION_INVENTORY.md).

The backup creation lifecycle has passed its current acceptance gates. Next, introduce an explicit mutation-specific action contract and register `backup.create` as a TUI-only dispatcher action. Keep CLI exposure disabled. The backend must continue enforcing root, real TTY approval, plan revalidation, exclusive locking, journal/recovery and final-path verification; the dispatcher is not allowed to bypass these safeguards. Do not migrate any other mutating action in this increment.


## TUI-only mutation registration — 2026-12-14

Implementation HEAD: `cd869095264d568e1159cca5a95eca2573a2c4b1`.

The fully fault-tested `backup.create` operation is now the first mutating action registered in the shared allow-listed dispatcher, but only for the TUI. The registry declares the plan/confirmation/revalidation/journal/recovery/verification requirements; the dispatcher adds a TTY boundary; the existing backend remains the enforcement point for root, explicit confirmation and filesystem safety. The CLI has no create route.

The Backups menu no longer invokes `modules/07-backup.sh create` directly. Its existing label and menu structure are unchanged. Registry and menu-catalog tests now accept a mutating TUI-only action while continuing to require read-only actions to use their existing contracts.

Exact-HEAD push and PR Fast/static + Integration/filesystem checks passed, as did Migration/API fixtures. See [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md) and [Mutating Action Inventory](MUTATING_ACTION_INVENTORY.md).

Next: define a small typed plan/result contract for normalized success, cancellation, failure, recovery-required and verified outcomes. Do not build a generic rollback framework or expose mutating CLI routes. Then apply the contract to one config-only workflow, keeping its preconditions and file-ownership rules in the backend.


## 17. Typed management action contracts — 2026-12-14

Implementation HEAD: `917377a1ccd73f2fa6e2ca9bb758d5d57da900fa` (CI validation pending).

Added `lib/management/action_contracts.py` with immutable, versioned-by-serialization models:

- `PlanTarget`: explicit resource identity, ownership classification and optional expected-state SHA-256.
- `ActionPlan`: stable action/operation identity, UTC creation time, explicit targets, preconditions, expected effects, confirmation requirement and deterministic SHA-256 digest.
- `ActionResult`: normalized `succeeded`, `verified`, `cancelled`, `failed` and `recovery_required` outcomes, stable message code, changed flag, verification checks, recovery reference and normalized process exit code.

The contract rejects malformed identities, duplicate targets, non-UTC timestamps, mismatched plan digests, control characters and secret-like text. Direct construction is validated as well as factory construction.

This is deliberately a data contract only. It does not execute commands, persist plans/results, perform confirmation, authorize capabilities, inspect ownership, apply changes, or implement generic rollback. Those remain backend/workflow responsibilities. The existing backup journal remains backup-specific and is not being replaced by a generic journal.

Tests are registered in the fast suite and test manifest. The test matrix covers deterministic plan digests, changed-state digest drift, forged-plan rejection, normalized terminal outcomes and invalid/unsafe inputs.

### Next bounded step

The first config-only vertical slice is implemented and push CI passed on `4d9643bab9279ec14aecfe8054c1a86889c4ec26`. The matching PR Fast/static job also passed; PR Integration/filesystem was still running when this checkpoint was written.

The next candidate has been source-audited: `routing.sources.edit` in `installer/management/menus/routing-domain-sources.sh`. It is a local override-file workflow with an existing editor diff and explicit `SAVE` confirmation, but its save path needs a compare-and-swap lock, hardened backup publication, read-back and typed outcomes before migration. Keep this as the next vertical slice; do not combine it with provider switching or Client Whitelist generation/update.

No restore path or mutating CLI route is enabled. The source-selection action is TUI-only.


## 18. Generation source selection — typed config-only vertical slice

Implementation HEAD: `4d9643bab9279ec14aecfe8054c1a86889c4ec26`.

The existing local/GitHub generation-source choices now share one stable action ID, `routing.generation.source.select`, and route through the allow-listed TUI Dispatcher. The action accepts only `--source local|github`; it is TUI-only, root-required and TTY-required. No CLI route was added.

Backend lifecycle in `lib/routing/generation_source.py`:

1. Build immutable `ActionPlan` with a SHA-256 fingerprint of the exact current config bytes (or a stable missing-file marker).
2. Display the plan and require explicit `y/yes` confirmation on a real TTY.
3. Acquire an exclusive `flock` on a private 0600 lock file.
4. Re-read the current fingerprint under the lock and reject stale plans before writing.
5. Write a same-directory 0600 temporary file, fsync it, atomically replace the config and fsync the parent directory.
6. Read back the source value and file mode; return typed `verified`.
7. If replacement occurred but final verification cannot be established, return `recovery_required` with a stable recovery reference. A failure before replacement is `failed`; operator decline is `cancelled`.

The operation changes only `STATE_DIR/routing/generation-source.yaml`. Selecting GitHub does not fetch or update the snapshot; synchronization remains a later, separate operation in `prepare_generation_source()`.

Acceptance tests cover successful read-back, lock permissions, stale-plan rejection, two concurrent plans (exactly one succeeds), injected pre-publication replace failure, and post-publication read-back failure mapped to recovery-required. The management action contract test checks the TUI-only registry entry, dispatcher callsite and no-TTY refusal.

Push CI on the implementation HEAD passed Fast/static and Integration/filesystem (run `49330869928`). Matching PR Fast/static passed; PR Integration/filesystem was in progress at the time of this documentation update. Migration/API fixtures passed (run `49330885837`).

No other mutating action was migrated in this increment.


## 19. Domain source override lifecycle — migrated to shared dispatcher (2026-12-14)

> Historical implementation checkpoint. The migration is complete; current inventory and continuation order are in the verified-progress section and §27.

The second config-only mutation slice is being hardened before it is registered with the shared Dispatcher.

Implementation HEAD: `e0ac5b78d02e4820503f19dae5d95c6ad33bb8d8`.

Implemented:

- The original editor workflow remains intact: private staging file, strict YAML validation, unified diff and exact `SAVE`.
- A typed `ActionPlan` now binds the original override SHA-256 through `PlanTarget.expected_state_sha256` and the candidate document SHA-256 through the plan preconditions.
- The candidate digest is recomputed by the save backend and must match the confirmed plan.
- The save backend holds an exclusive `flock` across stale-state recheck, backup publication and override replacement.
- The old fingerprint is compared under lock; stale editor sessions are rejected before backup or write.
- Backup publication uses an atomic no-overwrite hard link, fsyncs the backup directory, and verifies bytes, SHA-256 and mode 0600.
- Override publication remains same-directory atomic replace and now fsyncs the parent directory and verifies final bytes, regular-file type and mode 0600.
- Successful plan-driven saves return a typed `ActionResult(VERIFIED)`; decline returns `CANCELLED`; precondition/validation failures return `FAILED`.
- If publication may have happened but final file/effective-manifest verification fails, the result is `RECOVERY_REQUIRED`; its recovery reference now identifies the exact override file path. The potentially changed file and backup are preserved. The operator message explicitly directs inspection of that file and the timestamped backup directory before retrying; no automatic rollback is attempted.
- Saving changes only the local override and marks the generated artifact stale. It does not rebuild the artifact, PATCH Panel templates or change firewall state.

Acceptance coverage added:

- Typed plan success and verified result.
- Post-replacement effective-manifest failure mapped to recovery-required, with the new file and backup preserved.
- Stale editor compare-and-swap.
- Two concurrent editor sessions sharing one original fingerprint: exactly one can publish and the other is rejected.
- Backup name collision: retries a distinct no-overwrite name.
- Backup fsync failure: no published backup or staging file is left behind.
- Backup read-back failure: the published backup is preserved for inspection rather than silently removed.
- Override replace failure: the previous document remains byte-for-byte unchanged.
- Post-replace read-back I/O failure: classified as `recovery_required`, and the possibly published document is preserved.

Exact implementation-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49342501717](https://github.com/brusvv/server-deployment/actions/runs/49342501717).
- PR Fast/static + Integration/filesystem: **PASS**, run [49342526062](https://github.com/brusvv/server-deployment/actions/runs/49342526062).
- PR Migration/API fixtures: **PASS**, run [49342525879](https://github.com/brusvv/server-deployment/actions/runs/49342525879).

Dispatcher registration completed:

- Registered `routing.sources.edit` as a mutating, root-required, TTY-required, TUI-only action.
- The allow-listed Dispatcher rejects extra arguments, non-TTY invocation and non-root invocation before calling the backend.
- The backend independently enforces TTY and root requirements.
- The existing `manage_routing_sources_edit` menu item now calls `management_action routing.sources.edit`; labels and menu layout are unchanged.
- The CLI has no route for this action. The registry explicitly records CLI exposure as disabled.
- The action contract records exact `SAVE` confirmation, compare-and-swap lock, no-overwrite verified backup, read-back checks and manual inspection guidance for recovery-required outcomes.
- The action result contract includes exit code 2 for `recovery_required`; the registry reflects this non-success outcome.
- The menu catalog marks this callsite as `shared_dispatcher`.

Historical inventory at this checkpoint: **28** registered actions (25 read-only, three mutating); **60** menu entries / **56** distinct action IDs; **30** shared-dispatcher / **30** legacy-direct entries. Current counts are recorded in §27.

Exact implementation-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49343597593](https://github.com/brusvv/server-deployment/actions/runs/49343597593).
- PR Fast/static + Integration/filesystem: **PASS**, run [49343613745](https://github.com/brusvv/server-deployment/actions/runs/49343613745).
- PR Migration/API fixtures: **PASS**, run [49343613856](https://github.com/brusvv/server-deployment/actions/runs/49343613856).

Keep provider selection, artifact generation/update, Panel synchronization and firewall operations separate. The next refactoring step is to re-audit the remaining mutating legacy-direct actions by resource lifecycle and select one bounded workflow; do not bulk-migrate them.

No VPS or production state was touched. PR #18 remains Draft and unmerged.


## 20. Next mutating candidate audit — pinned DLC preparation


> **Superseded audit snapshot:** the findings below describe the state before the independent checkout locks and fault handling were implemented. For the current implementation and remaining work, see §27 and [the routing prepare design](ROUTING_DLC_PREPARE_ACTION_DESIGN.md).

The next audit candidate is `routing.dlc.prepare`, currently invoked directly by the Domain Sources menu.

Call graph:

`manage_domain_sources_menu` → `protection_manager.py prepare-dlc` → `_load_generation_manifest()` → `prepare_generation_source()` (when GitHub is selected) → `ensure_pinned_dlc_checkout()`.

Observed effects:

- Resolves the active generation manifest.
- If the generation source is GitHub, `prepare_generation_source()` also synchronizes the separate generation-source snapshot through `_sync_snapshot()`; that path currently has no exclusive lock around fetch/checkout.
- Creates the pinned DLC checkout when missing, or fetches and advances an existing checkout to the exact pinned commit.
- Uses a detached checkout at the pinned commit.
- Does not PATCH Panel templates or change firewall state.

Existing safeguards in `ensure_pinned_dlc_checkout()`:

- Rejects symlinked checkout paths and requires Git.
- Existing checkout must be a directory with the expected origin.
- Local modifications and untracked files block updates.
- Existing checkout advances only when the target commit is a fast-forward from the current commit.
- The fetched object is checked against the exact manifest commit.
- If checkout verification fails after advancing, the previous commit is restored; a newly cloned checkout is removed on failure.

Gaps and design concerns:

1. No typed `ActionPlan` or explicit confirmation binds the selected provider, repository, pinned commit, target path and current checkout state.
2. Neither `_sync_snapshot()` nor `ensure_pinned_dlc_checkout()` currently holds an exclusive lock across its Git fetch/checkout sequence; concurrent preparation can race on either checkout.
3. Rollback failure is surfaced as a generic `ProtectionManagerError`, not a typed `recovery_required` outcome with a concrete checkout reference.
4. The action mixes two potentially independent resources: generation-source snapshot synchronization and DLC checkout preparation. A GitHub-selected source may cause the former before the latter begins.
5. The current menu action has no shared Dispatcher registration and no CLI route in the management CLI.

Recommendation: do not migrate this as one opaque action. First define separate resource boundaries for generation-source snapshot synchronization and DLC checkout preparation. Then add a checkout plan that binds provider/repository/commit/target/current HEAD, an exclusive per-checkout lock, clean-tree/origin/fast-forward revalidation under lock, typed rollback/recovery outcomes and concurrency/fault tests. Keep Panel synchronization and firewall operations out of scope.

The current implementation is only an audit candidate; no code migration has been made for `routing.dlc.prepare`.


## 21. Pinned DLC and generation-source checkout lifecycle — 2026-12-14

> Historical backend-hardening checkpoint; superseded by the full plan/apply/orchestrator and dispatcher implementation in §27.

Implementation HEAD: `9dfa3aacf6c7ad225d274fca4b46906a6b81545b`.

The two Git checkouts have been given separate resource-scoped locks. This is a backend-hardening increment; it is **not** yet the complete typed prepare workflow or Dispatcher migration.

### Generation-source snapshot

- `lib/routing/generation_source.py::_sync_snapshot()` acquires an exclusive lock at a sibling lock path outside the worktree.
- The lock spans checkout validation, fetch/clone, checkout and final commit/manifest verification.
- Existing checkout updates resolve `FETCH_HEAD^{commit}` once, validate the full SHA and checkout by that immutable SHA rather than referring to the mutable `FETCH_HEAD` name after fetch.
- The installed repository checkout remains read-only; only the separate state-directory snapshot is synchronized.

### Pinned DLC checkout

- `lib/routing/protection_manager.py::ensure_pinned_dlc_checkout()` acquires a different sibling lock for the DLC target and holds it through validation, fetch, ancestry check, checkout, verification and recovery.
- Origin, clean-tree and current HEAD checks now take place under the lock.
- The target commit is fetched and verified **before** `merge-base --is-ancestor`; checkout is done by the exact manifest SHA.
- Failed update attempts restore the previous detached commit and read back its SHA. If restore/read-back fails, `DLCCheckoutRecoveryRequired` includes the exact checkout path. Failure to clean an unverified newly cloned checkout is also recovery-required.
- The locks are independent because the two checkouts are separate mutable resources.

### Tests added

- Real local bare-Git fixture verifies fetch-before-ancestry order, exact pinned checkout, and private 0600 sibling lock file.
- Dirty/untracked existing checkout is refused without overwriting operator data.
- Fault injection verifies that a failed checkout plus failed restore raises the typed recovery-required exception with a concrete checkout reference.
- The existing `routing-protection-manager` test is already included in `tests/ci-fast.sh` and `tests/test-manifest.json`; no new runner entry was necessary.

### Validation status at checkpoint

- Commit: `9dfa3aacf6c7ad225d274fca4b46906a6b81545b`.
- Remnawave user migration fixtures: **PASS**, PR workflow run [49349835577](https://github.com/brusvv/server-deployment/actions/runs/49349835577).
- Push shell checks [49349823629](https://github.com/brusvv/server-deployment/actions/runs/49349823629): **pending** at checkpoint.
- PR shell checks [49349835540](https://github.com/brusvv/server-deployment/actions/runs/49349835540): **pending** at checkpoint.
- Do not mark the lifecycle batch accepted until both Fast/static and Integration/filesystem complete on this exact HEAD and the new local-Git/fault-injection scenarios are included in those successful runs.

### Remaining work before Dispatcher migration

1. Add immutable `ActionPlan` targets for each checkout resource, binding provider/repository/ref/commit/target path and the observed current HEAD (or explicit absent-state marker).
2. Keep the two actions/resources separate: generation snapshot synchronization must not be hidden inside a DLC checkout transaction. Define the operator-visible orchestration and partial outcome when the first resource succeeds but the second fails.
3. Normalize success, cancellation, failure and recovery-required as `ActionResult`; make CLI exit status and recovery reference unambiguous. The current DLC typed exception is backend-local and has not yet been mapped into the common action result.
4. Add true concurrent-process tests for each per-checkout lock, plus fault injection for fetch, checkout, final verification, rollback and new-clone cleanup.
5. Only after these gates pass, register a TUI-only `routing.dlc.prepare` action and migrate the existing menu callsite. Do not add a mutating CLI route.
6. Keep artifact generation, Panel template synchronization and firewall changes outside this action.

No VPS, Panel, node, service, firewall or production configuration was touched. PR #18 remains Draft and unmerged.


## 22. `routing.dlc.prepare` — verified checkout hardening and next design gate (2026-12-14)

Exact code HEAD reviewed: `d5cfe756e2ad8afb8fcd3629c1683371d00a2d35`.

The previous §20 audit is historical. The two mutable Git worktrees now have independent sibling locks, and the checkout regression suite covers exact pinning, dirty-tree refusal and rollback failure. Exact-HEAD CI is green (see the branch checkpoint).

The remaining work is no longer “add a lock”; it is to make the workflow plan-driven and explicit about its two resource boundaries:

1. Resolve the generation source and the manifest pin without mutating either managed checkout. For GitHub mode, resolve an immutable branch commit and read/validate the manifest from an isolated temporary fetch; do not make plan construction call the current side-effecting `prepare_generation_source()` path.
2. Build one immutable preview containing distinct typed observations for the generation snapshot and DLC checkout. Each target must bind canonical repository, ref, desired commit, absolute target path, ownership, and observed state (explicit `absent`, `present`, or `unknown`; when present, include the observed HEAD and origin). These values must participate in the digest.
3. Keep the two lock boundaries independent. Revalidate each target's observed state under its own lock immediately before mutation; reject stale plans rather than silently rebuilding them after confirmation.
4. Apply in a documented order and preserve partial outcomes. If the generation snapshot is updated but the DLC checkout fails, report that the first resource changed and the second did not complete; do not claim atomic rollback across unrelated worktrees.
5. Map `DLCCheckoutRecoveryRequired` into common `ActionResult.RECOVERY_REQUIRED` with the exact checkout path. A recovery-required result must dominate any generic failure and use exit code 2.
6. Add true multi-process lock tests and fault injection for fetch, checkout, final verification, rollback and new-clone cleanup. Verify that a waiting process re-reads state after acquiring the lock.
7. Only then register `routing.dlc.prepare` as TUI-only and route the existing menu callsite through `management_action`. Do not add a mutating CLI route.

Contract compatibility decision: do not silently change the canonical schema of existing v1 plans. The design document proposes an explicit versioned extension for typed checkout observations; existing v1 serialized plans and digests must remain byte-for-byte stable. The implementation must prove this with golden digest fixtures before migration.

Scope remains limited to source snapshot and DLC checkout preparation. Artifact generation, Panel template synchronization, firewall changes, VPS and production remain out of scope.

Design: [Routing DLC prepare action design](ROUTING_DLC_PREPARE_ACTION_DESIGN.md).


## 23. Versioned resource plan contract — implementation checkpoint (2026-12-14)

Implementation HEAD at initial contract commit: `eba1b52a012f5d1e60adcbd5ee108923dfa11206` (superseded by validation-hardening follow-up).

- Added `ObservedResourceState` (`absent`, `present`, `unknown`) and typed `ResourceObservation` for repository/ref/desired commit/absolute target path and observed checkout state.
- Added separate `ActionPlanV2`; its canonical digest includes typed resource observations and matching target-state digests.
- Kept the existing `ActionPlan` v1 implementation and serialized shape unchanged; added a golden v1 digest assertion.
- `ActionResult.build` accepts either plan version while preserving normalized result/exit-code semantics.
- Focused tests cover v2 construction, digest sensitivity, absent-vs-unknown state, validation failures and typed result compatibility.
- Exact-HEAD CI was not accepted at this checkpoint: push/PR shell-check runs were pending while Migration/API fixtures had passed.

Next: complete validation hardening and obtain exact-HEAD Fast/static + Integration/filesystem success. Then add plan serialization parsing/unknown-version rejection and begin a read-only resolver. Do not wire execution or menu changes into this contract-only slice.


## 24. Versioned ActionPlan parser — exact-HEAD CI accepted (2026-12-14)

Implementation HEAD: `1ede6b64277c4da88770d3a2db0bf9a9d613cd89`  
PR: [#18](https://github.com/brusvv/server-deployment/pull/18) — open, Draft, unmerged.

Added strict `action_plan_from_dict()` parsing for the existing v1 plan and the typed v2 resource plan.

- Dispatch is explicit on integer `schema_version`; booleans are not accepted as integers.
- Each version has an exact top-level field set. Missing and unknown fields fail closed.
- Target and resource observations are parsed through typed constructors; unknown resource-state markers and malformed values are rejected.
- The constructors verify the canonical digest before returning a plan. There is no implicit migration, downgrade or schema guessing.
- Round-trip tests cover both versions. The v1 golden digest remains `06307bbf14f1a685c6868502e4f5c618d423b25c6c6338dd94d96676456b10cc`.

Exact-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49366527604](https://github.com/brusvv/server-deployment/actions/runs/49366527604); both jobs succeeded.
- PR Fast/static + Integration/filesystem: **PASS**, run [49366645474](https://github.com/brusvv/server-deployment/actions/runs/49366645474); both jobs succeeded.
- PR Remnawave migration/API fixtures: **PASS**, run [49366645607](https://github.com/brusvv/server-deployment/actions/runs/49366645607).

Next implementation slice: a strictly read-only resolver for the two checkout resources. It must not call `prepare_generation_source()`, fetch into either managed target, or mutate the installed routing-sources checkout. Resolve remote manifest material in isolated temporary storage, clean it on every exit path, and fail closed on cleanup ambiguity. Inspect each managed target independently and produce observations only; no apply, Dispatcher registration or menu migration in this slice.

PR #18 remains Draft and unmerged. No VPS, Panel, node, service, firewall or production configuration was touched.


## 25. ActionPlanV2 per-resource ownership — exact-HEAD accepted (2026-12-14)

Implementation HEAD: `c90c9f63e7766c4b7214feaa90158ac3f8538937`. PR #18 remains open, Draft and unmerged.

`ActionPlanV2.build()` now accepts `ownership_by_resource`. When supplied, the mapping must contain exactly the plan resource IDs. This preserves the existing `ownership="managed"` default and enables the mixed ownership required by `routing.dlc.prepare`:
- GitHub generation snapshot: managed checkout.
- Local installed generation source: external read-only resource.
- Pinned DLC checkout: managed checkout.

Mixed-ownership construction, exact mapping validation and strict-parser round-trip tests are included.

Exact-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49367446878](https://github.com/brusvv/server-deployment/actions/runs/49367446878).
- PR Fast/static + Integration/filesystem: **PASS**, run [49367461241](https://github.com/brusvv/server-deployment/actions/runs/49367461241).
- PR Migration/API fixtures: **PASS**, run [49367461339](https://github.com/brusvv/server-deployment/actions/runs/49367461339).

### Next bounded implementation slice: read-only resolver

Implement the resolver only; do not implement apply, confirmation, Dispatcher registration or menu migration in the same batch.

1. Resolve source mode from the current configuration without calling `prepare_generation_source()`.
2. In GitHub mode, resolve an immutable branch commit and load/validate its manifest in isolated temporary storage. Do not fetch into the generation snapshot target.
3. In local mode, read the configured installed repository and manifest without modifying it; model it as `external`, not a managed snapshot.
4. Resolve active provider configuration, including supported external overrides, before deriving DLC repository/ref/commit. Include only inputs that can affect those resolved values in the plan identity; document and test the precedence.
5. Inspect generation snapshot and DLC target independently: canonical path, symlink/path safety, origin, HEAD, cleanliness and absent/present/unknown state. Do not convert unreadable or conflicting targets into absent.
6. Build `ActionPlanV2` with exact per-resource ownership. Planning must not fetch/checkout either managed target or mutate the installed local source.
7. Clean temporary remote material on every exit path. Cleanup ambiguity must fail closed with a concrete recovery reference and must never return a successful plan.
8. Add tests for local/GitHub modes, provider/override precedence, absent/present/dirty/symlink/origin mismatch, remote failures and temporary cleanup failures.

After this slice, run exact-HEAD Fast/static, Integration/filesystem and Migration/API workflows. Only then proceed to lock-time revalidation and resource-specific apply boundaries. Keep artifact generation, Panel synchronization and firewall operations out of scope. No mutating CLI route is permitted.


## 26. `routing.dlc.prepare` — read-only resolver and target-observation checkpoint (2026-12-14)

> Historical resolver-only checkpoint. The apply primitives, orchestration, TUI dispatcher integration and current CI evidence are recorded in §27 below.

Implementation HEAD before this documentation update: `903b3380f126dbced0fa52b7007b0b613b6a8635`.

The read-only resolver is implemented in `lib/routing/dlc_prepare.py` and registered in the fast test suite. It resolves GitHub generation source in an isolated temporary clone, resolves the immutable commit SHA, validates the source manifest, inspects generation/DLC targets independently, and builds an `ActionPlanV2` with per-resource ownership and typed observations. Local generation source is represented as external; GitHub snapshot and pinned DLC are managed.

Resolver regressions now cover:
- local mode and GitHub mode using a temporary bare Git remote;
- immutable commit resolution without creating or changing managed target paths;
- temporary clone cleanup failure (fail closed);
- absolute path normalization;
- symlink target rejection;
- mismatched DLC origin rejection;
- dirty DLC checkout observation without modifying its contents or HEAD.

Exact-HEAD CI for `903b3380...`:
- Push Fast/static: **PASS**.
- Push Integration/filesystem: **PASS**.
- PR Fast/static: **PASS**.
- PR Integration/filesystem: **PASS**.
- PR Migration/API fixtures: **PASS**.

The implementation is still intentionally read-only. No apply method, lock-time plan revalidation, partial-outcome orchestration, ActionResult mapping, Dispatcher registration or menu migration is claimed complete.

Next bounded slice:
1. Introduce a resource-scoped lock/revalidation boundary that uses the same lock identity as the existing generation snapshot and DLC checkout writers; do not create a parallel lock namespace.
2. Under each lock, re-read existence, canonical origin, HEAD and worktree cleanliness, then compare the complete observation against the confirmed plan. Stale state must fail before mutation.
3. Add real two-process tests proving lock serialization and re-observation after lock acquisition.
4. Only then add separate apply functions and explicit partial outcomes for the two resources.
5. Map recovery exceptions to common `ActionResult.RECOVERY_REQUIRED` with exit code 2 and a concrete recovery reference.
6. Migrate the current TUI menu callsite through Dispatcher only after the resource execution contract and fault matrix pass.

Do not add a mutating CLI route. Artifact generation, Panel synchronization and firewall operations remain out of scope. PR #18 remains Draft and unmerged; production remains untouched.


## routing.dlc.prepare — lock-time revalidation checkpoint (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact implementation HEAD: `69fc1098de43128d2a61419e4022117fdb07fb1b`.

- Read-only planning now resolves GitHub source from the selected remote-tracking ref and checks out only the resulting immutable commit SHA in a disposable temporary clone.
- Exact-HEAD push shell checks run [49397641996](https://github.com/brusvv/server-deployment/actions/runs/49397641996): Fast/static and Integration/filesystem **PASS**.
- Exact-HEAD PR shell checks run [49397658134](https://github.com/brusvv/server-deployment/actions/runs/49397658134): Fast/static and Integration/filesystem **PASS**.
- Multiprocess lock regression uses the `spawn` start method to avoid inherited lock descriptors; waiter blocks, then rejects the stale observation after lock release.
- Resolver tests are explicitly executed by `tests/ci-fast.sh`.

The independent-lock regression is now present and passed on exact HEAD `51c1b94acd9ec12e2ef91c5a15fa7450395bdd5c`. Next: introduce lock-aware internal writer primitives so the action executor can retain the existing generation/DLC lock descriptor from revalidation through mutation without reacquiring the same flock. First extend the typed plan/result contracts for config fingerprints and per-resource partial outcomes; then implement lease-aware writers and fault-injection coverage. Only afterward migrate the TUI callsite. Preserve partial outcomes; do not claim cross-resource atomicity.

PR #18 remains open, Draft and unmerged. No VPS, Panel, нода, service, firewall or production configuration was touched.


## routing.dlc.prepare — independent lock regression accepted; apply boundary audit (2026-12-15)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact implementation HEAD before this documentation update: `51c1b94acd9ec12e2ef91c5a15fa7450395bdd5c`.

The independent generation-snapshot/DLC lock regression is implemented. It verifies distinct sibling lock paths, simultaneous acquisition, and private lock-file permissions. Exact-HEAD validation is green:
- Push shell checks run [49401317631](https://github.com/brusvv/server-deployment/actions/runs/49401317631): Fast/static and Integration/filesystem **PASS**.
- PR shell checks run [49401327270](https://github.com/brusvv/server-deployment/actions/runs/49401327270): Fast/static and Integration/filesystem **PASS**.
- PR Migration/API fixtures run [49401327335](https://github.com/brusvv/server-deployment/actions/runs/49401327335): **PASS**.

Apply-boundary review found a necessary refactor before orchestration: both existing writers acquire their own flock internally (`generation_source._sync_snapshot()` via `_snapshot_lock()` and `protection_manager.ensure_pinned_dlc_checkout()` via `_checkout_lock()`). Calling either writer inside `locked_resource_revalidation()` would reacquire the same resource lock through a second file descriptor and can self-block. The next implementation slice must extract lock-aware internal apply primitives (or pass the already-held descriptor) so revalidation and mutation share one uninterrupted lock lifetime. Do not paper over this by releasing/reacquiring the lock between validation and mutation.

Additional apply requirements: bind/recheck the generation selector, provider configuration and source-override fingerprints (currently recorded as human-readable plan preconditions, not machine-validated at apply); preserve separate per-resource outcomes; report generation-success/DLC-failure as an explicit partial result; map `DLCCheckoutRecoveryRequired` to `RECOVERY_REQUIRED` with the exact path; and avoid cross-resource rollback. Keep parent-directory creation an explicit apply-time preparation step, not a side effect of read-only planning.

No Dispatcher/menu migration, no mutating CLI route, no VPS/Panel/нода/service/firewall changes. PR #18 remains open, Draft and unmerged.


## routing.dlc.prepare — executor contract review (2026-12-15)

Reviewed the actual writer implementations and common result contract at `7bafad9709a6d70e4a4ee2f1a9f8d0530e79b902` after the preceding apply-boundary audit.

New implementation constraints:

1. `locked_resource_revalidation()` currently yields only a `ResourceObservation` and owns/closes its lock descriptor. That API cannot safely hand the exact lock lease to a writer. Replace it with an explicit lease object/context (observation + lock identity/descriptor, with descriptor lifetime scoped to the context) or split the writer into a public lock-acquiring wrapper and a private `*_locked` primitive. The executor must never call a public wrapper that reacquires the same flock.
2. Generation `_sync_snapshot()` currently acquires `_snapshot_lock()` internally; DLC `ensure_pinned_dlc_checkout()` acquires `_checkout_lock()` internally and loads the manifest before locking. The apply path must move manifest/config freshness checks inside the corresponding held lock and use the exact desired immutable commit from the reviewed plan. A mutable manifest reload must not silently change the target after confirmation.
3. Current `ActionStatus` has no `PARTIAL` state, and `ActionResult` has no per-resource outcome collection. Returning generic `FAILED` with `changed=True` would lose which resource completed and which failed. Extend the result contract in a backward-compatible way (legacy fields and exit codes unchanged; add an explicit partial status and validated resource outcomes) before the executor is exposed. Add round-trip/validation tests and ensure consumers/CLI renderers handle the new status.
4. Plan config/provider/override hashes are presently stored as free-form precondition strings. They are digest-bound as text, but not typed or machine-revalidated by the executor. Add typed file/config fingerprint observations to the versioned plan contract, including absent-file markers, safe path identity, and no-follow regular-file reads; then compare them under an appropriate config lock or fail if the source changes between check and use.
5. The current lock revalidation path creates `target.parent` before acquiring the lock. Keep this explicit and separate as an authorized state-directory preparation step, or require the parent to exist; do not make directory creation look like a read-only revalidation operation.
6. Existing DLC writer performs internal rollback on a failed update and may raise `DLCCheckoutRecoveryRequired` if restore/cleanup fails. Preserve that exact recovery path in the common result. Do not attempt a cross-resource rollback if generation snapshot succeeded before DLC failed.

Required test sequence before TUI migration: lock contention with a single lease; stale typed config fingerprints; exact-commit application for absent and existing clean checkouts; dirty/mismatched-origin refusal; generation-success/DLC-failure partial outcome; DLC rollback failure → `RECOVERY_REQUIRED` with path; idempotent rerun; and independent resource locks. TUI/Dispatcher migration remains blocked until this passes. No production changes.


---

## Current roadmap refresh — source HEAD `57ca31edbd0e9474f0a486cfb721e6936b3e6dbe` (2026-12-15)

This section supersedes older immediate-next-step descriptions and action counts above.

### Verified progress

- All catalogued read-only management actions have moved to the shared dispatcher.
- Four mutating TUI-only actions have bounded typed lifecycles: `backup.create`, `routing.generation.source.select`, `routing.sources.edit`, `routing.dlc.prepare`, and `routing.sources.provider.select`.
- The common result contract supports `PARTIAL` and per-resource outcomes; `manage_run()` has action-specific recovery feedback for the DLC and provider transactions.
- `ActionPlanV3` and the full `routing.dlc.prepare` planner/apply/orchestrator lifecycle are implemented, including secure manifest fingerprints, independent resource locks, exact-SHA/fast-forward checks and typed partial/recovery outcomes.
- `routing.sources.provider.select` uses a two-file compare-and-swap plan bound to provider/override/manifest paths and SHA-256 observations, deterministic locks, staged private files, a durable phase journal, verified rollback and retry reconciliation.
- Current action inventory: 30 registered actions (25 read-only, five mutating); 60 menu callsites (32 shared, 28 legacy); legacy-direct callsites comprise 27 mutating and one destructive.
- Code/test HEAD `decc083954a9c2e89b384e7c51fddeb1bca0ccfa` passed Fast/static and Integration/filesystem in PR run [49433598008](https://github.com/brusvv/server-deployment/actions/runs/49433598008); Migration/API fixtures passed in [49433597968](https://github.com/brusvv/server-deployment/actions/runs/49433597968).

### Next implementation order

1. Audit and migrate `routing.client_whitelist.update` as a multi-resource workflow: transactional local artifact/sidecar publication, separate Panel template synchronization, typed partial outcomes and explicit recovery.
2. Continue migration of the remaining 27 mutating legacy-direct callsites in bounded resource-lifecycle groups; do not bulk-route them.
3. Define and implement a common TUI result renderer for verified, cancelled, failed, partial and recovery-required outcomes. Current recovery feedback remains action-specific.
4. Make action metadata reduce duplicated CLI/dispatcher definitions without dynamic evaluation or arbitrary function dispatch.
5. Reconcile the complete navigation graph, visibility predicates, state probes and external-tool handoffs; then implement the target task-oriented menu.
6. Continue P0 work on transactional restore and ownership-aware uninstall. Both remain fail-closed.
7. Complete the remaining configuration, Remnawave API, MTProxyL/HAProxy, routing/firewall, migration, WARP/MASQUE and cascade lifecycle audits and disposable-VM/runtime acceptance.

## 28. Historical audit — `routing.sources.provider.select` (2026-12-15)

> This section records the pre-migration findings only. The current implementation is documented in §29 and [Source Provider Transaction Design](SOURCE_PROVIDER_TRANSACTION_DESIGN.md).

At audit time, provider selection wrote `domain-provider.yaml` and `client-whitelist-overrides.yaml` separately. It had no combined plan/confirmation, no lock covering both files, no two-file compare-and-swap and no durable recovery journal. A failure after the first write could leave provider and override state inconsistent; the old override could also be overwritten after a concurrent editor save.

The migration in §29 addresses those findings with path/content fingerprints, deterministic locks, staged backups, a durable phase journal, verified rollback and retry reconciliation. The original detailed call graph and required migration checklist have been superseded by the implementation design document.

## 29. `routing.sources.provider.select` — journaled transaction and dispatcher migration (2026-12-15)

Implementation and regression HEAD: `decc083954a9c2e89b384e7c51fddeb1bca0ccfa`.

### Delivered

- The Domain Sources provider menu now invokes `management_action routing.sources.provider.select`; the action is registered as mutating, root-required, TTY-required and TUI-only. The Python adapter independently enforces root and an interactive TTY. The direct menu callsite is retired.
- Existing provider/category/custom-repository prompts are preserved. Remote refs are resolved to immutable commit SHAs before the plan is shown; the plan preview displays the exact provider/repository/ref/commit and preserved extra-domain/CIDR counts.
- `ActionPlan` binds both target paths, the manifest path, original provider/override SHA-256 observations (including explicit absent-state sentinels), candidate provider/override digests and the exact source-manifest digest. The same manifest bytes are used for parsing and fingerprinting.
- Apply revalidates the manifest and both files after acquiring the two locks. Locks are acquired in deterministic sorted-path order: `.client-whitelist-overrides.lock` then `.domain-provider.yaml.lock`. The override lock is shared with the existing source editor.
- Candidate files when present and backups for pre-existing target files are staged privately in the target directory, mode 0600, with file and parent-directory fsync. The journal is durable and records `PREPARED`, `APPLYING`, `COMMITTED`, `ROLLED_BACK` or `RECOVERY_REQUIRED`.
- The two renames are not described as filesystem-atomic. If either publication or final effective-manifest verification fails, the operation attempts to restore both original states. If restoration cannot be verified, it returns `RECOVERY_REQUIRED` with the journal path. At the start of the next apply attempt, the executor reconciles an interrupted journal before any new mutation. If recovery changes the reviewed observations, the old plan fails its compare-and-swap check and must be rebuilt.
- A no-op selection returns `SUCCEEDED` without rewriting either file. A changed provider selection does not rebuild Client Whitelist artifacts, synchronize Panel templates or change firewall state; those remain separate workflows.
- The menu wrapper renders exit code 2 as recovery-required. The action is not exposed through the management CLI.

### Regression coverage

`tests/source-provider.py` covers first-time setup with an absent state directory, custom provider publication, exact candidate and manifest/path binding, no-op reruns, stale override rejection, second-file publication failure, successful rollback, rollback failure, recovery on retry and simulated process interruption. `tests/management-actions-contract.py` and `tests/management-menu-catalog.py` cover registry metadata, dispatcher guards, menu routing and recovery feedback.

### Exact-HEAD CI

For code/test HEAD `decc083954a9c2e89b384e7c51fddeb1bca0ccfa`:

- Fast/static regressions: **PASS**, push run [49433598008](https://github.com/brusvv/server-deployment/actions/runs/49433598008) and PR run [49433598008](https://github.com/brusvv/server-deployment/actions/runs/49433598008).
- Integration/filesystem regressions: **PASS**, same two runs.
- Migration/API fixtures: **PASS**, run [49433597968](https://github.com/brusvv/server-deployment/actions/runs/49433597968).

These are repository CI checks. No VPS, Remnawave Panel, firewall, live traffic or production state was touched. PR #18 remains Draft and unmerged.

## 30. `routing.client_whitelist.update` — next multi-resource audit (2026-12-15)

### Current call graph

The Domain Sources menu still invokes the direct Python parser action `client-update`. It is catalogued as legacy-direct and is not registered in `config/management-actions.json`.

`update_whitelist_and_templates()` currently calls `build_whitelist_artifact()` first, then `client_protection.sync_active_client_whitelist()`. The local artifact builder expands the current Generation/DLC sources and RU-zone data, then calls `write_expansion()`. That writer publishes the whitelist file and its `.manifest.json` sidecar in two separate atomic writes, with the sidecar last. If the second write fails, the output may already have changed while the old sidecar may no longer match; downstream loading fails closed, but the pair is not rolled back as one transaction.

When Client Whitelist lifecycle is `ACTIVE`, the workflow then previews and synchronizes Remnawave templates through `client_whitelist_lifecycle.enable_or_update()`. That lifecycle manager has its own backup, read-back and compensating rollback for Panel templates. For an ordinary Panel synchronization failure, the local artifact remains published and the action now returns top-level `PARTIAL` with exit 3. This is still not a typed `ActionResult` with explicit per-resource outcomes. If the lifecycle state is `RECOVERY_REQUIRED`, the wrapper preserves that state as a top-level `RECOVERY_REQUIRED` result and exits 2. If lifecycle is `OFF`, artifact generation succeeds without implicitly enabling protection.

The current call passes no `confirm_fn` to `sync_active_client_whitelist()`; the menu selection itself is treated as authorization. As interim hardening, the direct `client-update` parser now independently requires root and an interactive TTY, and the menu wrapper renders its exit code 2 as recovery-required. The combined action still has no single plan binding the source inputs, artifact pair and Panel template preview, and it has no typed per-resource `ActionResult`. It does not modify nftables/firewall state.

### Required migration boundary

1. Build the expansion in a private staging location and bind Generation/DLC commit, source-manifest digest, RU-zone digest, current artifact/sidecar fingerprints, output paths and candidate artifact/sidecar digests into one reviewed plan.
2. Publish the artifact and sidecar as one journaled local resource. Verify both final hashes and provenance; recover or roll back if either file cannot be published or verified.
3. Preview the Panel template diff against the staged artifact without publishing it first. Bind the lifecycle status, template identities and lifecycle plan fingerprint into the reviewed action plan.
4. Require explicit y/yes confirmation before either resource is mutated. Preserve the existing lifecycle manager's template backup, read-back and compensating rollback.
5. Keep local artifact and Panel synchronization as separate resource outcomes. If artifact publication succeeds but Panel synchronization fails or requires recovery, return typed `PARTIAL` or `RECOVERY_REQUIRED`; do not misreport the whole operation as a simple failure and do not silently roll back a verified artifact because the Panel is unavailable.
6. Keep the action TUI-only until its artifact and Panel fault matrix passes. Do not combine it with Client Whitelist enable/disable/reconcile, Response Rules configuration or nftables changes.

No code migration has been made for `routing.client_whitelist.update` yet. It is the next bounded mutation slice.

### Completion estimate

Overall refactor is estimated at **45% complete (40–50% uncertainty)**. This is a weighted estimate, not a claim that 45% of the code or features are complete. Read-only management routing is substantially complete; mutating workflow migration, end-to-end UI/CLI contracts, target navigation and system lifecycle/runtime acceptance remain the major unfinished work.


## Historical checkpoint — routing.dlc.prepare partial outcomes (2026-12-15)

> Superseded by §27. The earlier contract-only checkpoint below is retained as historical evidence; current resolver, apply primitives, dispatcher migration and exact-HEAD CI are documented in §27.
 
Exact reviewed HEAD: `9067f210c85aff5b595f99dd5f00137b3bff94cf`.

- Removed the duplicate `ResourceOutcome` class definition; only one top-level definition remains.
- `ActionStatus.PARTIAL` and validated per-resource outcomes are present. Results without resource outcomes retain the legacy schema-v1 shape; results with outcomes serialize as schema v2.
- Exact-HEAD validation:
  - Push shell checks run [49412230972](https://github.com/brusvv/server-deployment/actions/runs/49412230972): Fast/static **PASS**, Integration/filesystem **PASS**.
  - Remnawave migration/API fixtures run [49412230942](https://github.com/brusvv/server-deployment/actions/runs/49412230942): **PASS**.
- PR #18 remains open, Draft and unmerged. No production changes.

Next implementation boundary:
1. Add a top-level AST regression for unique action-contract declarations.
2. Introduce typed config-file observations in a new plan schema version; keep v1/v2 canonical serialization and the v1 golden digest unchanged.
3. Read configuration through no-follow file descriptors, reject symlinks/non-regular files, and bind both present and absent states into the plan digest.
4. Revalidate config observations at apply time under a defined config lock/CAS boundary.
5. Then implement a lock lease that carries the exact resource lock through writer execution; no same-flock reacquisition.
6. Only after the two-resource fault matrix passes, register and migrate the TUI callsite through Dispatcher. No mutating CLI route.


## 31. Client Whitelist local artifact pair — transaction foundation (2026-12-15)

### Verified implementation delta

- `lib/routing/whitelist/dlc.py` now contains a dedicated local artifact/sidecar transaction path used by the existing `write_expansion()` API.
- The artifact and `<artifact>.manifest.json` are treated as one local resource under a shared per-artifact `flock` lock.
- Prior bytes are staged as private rollback backups; candidate bytes are staged before publication. A durable phase journal records `PREPARED`, `APPLYING`, `COMMITTED`, `ROLLED_BACK` or `RECOVERY_REQUIRED`.
- Each publication is read back by SHA-256. A publication exception triggers verified restoration of both prior states. If restoration cannot be verified, the journal remains and `WhitelistArtifactRecoveryRequired` is raised.
- `recover_expansion_transaction(path)` reconciles a prior journal under the same lock. Panel template synchronization remains a separate resource and is not included in this local transaction.
- Regression additions in `tests/whitelist-api.py` cover a sidecar publication failure with full rollback, a failed rollback followed by recovery, and repeated identical publication.

### Exact GitHub state

- `2391ff2ae87c763325fe07a4b663ad45aae3637a` — transaction implementation.
- `e5e0cffab92864a5c457e4e62488a8899f5d9b66` — initial transaction tests.
- `284f019381e2461d99521d4f31facb43ad573059` — test import correction; this was the observed PR head at this checkpoint.
- PR #18 remains open, Draft, unmerged. Run `49436455020` (Fast/static + Integration/filesystem) and `49436455040` (Migration/API) were observed in progress; no PASS is claimed for this transaction change.

### Important limitations / next work

This is the transaction foundation, not completion of §30. The current generator still has a source-provenance contract that must be reconciled carefully: local manifests may contain valid uncommitted edits, while the published output must remain bound to the exact input bytes used for expansion. The current transaction serializes the artifact metadata but does not yet include typed source-file fingerprints in an `ActionPlan` or acquire the Generation/DLC/config source locks around plan revalidation and artifact generation. The writer also currently returns the legacy digest string; the mutating workflow still does not expose a typed resource outcome.

Next bounded steps:
1. Run the exact-head CI and inspect failures; fix any syntax, behavior, test-order or fixture defects before further refactoring.
2. Add a plan model for the artifact pair: absolute target paths, before fingerprints including absent states, candidate artifact/sidecar digests, pinned Generation/DLC commits, source-manifest bytes/digest, RU-zone digest and provider/override/manual-source fingerprints.
3. Make source reads no-follow and bind the actual bytes parsed; allow supported dirty local Generation manifests but reject any post-preview change.
4. Hold source/resource locks continuously through revalidation, expansion and staged publication; avoid nested same-flock acquisitions.
5. Extend fault injection to crashes after each journal phase, missing/corrupt backups, staged-file tampering, journal tampering, symlink/non-regular target and lock contention.
6. Add a read-only Panel template preview bound to lifecycle state and exact template IDs/fingerprint. Keep Panel writes after local transaction commit and preserve Panel's existing compensating rollback as a separate outcome.
7. Convert the orchestration to `ActionPlan` / `ActionResult` with explicit `PARTIAL` and `RECOVERY_REQUIRED` outcomes; only then register the TUI action in the allow-listed dispatcher and retire `client-update` direct routing.
8. Update the action inventory, management menu inventory and this roadmap with exact-head evidence after CI passes.

No menu migration, no Panel API mutation, no VPS/service/firewall changes and no production deployment have been performed in this slice.

## 32. Client Whitelist input-read hardening (2026-12-15)

### Changes

- `lib/routing/domain_sources.py::load_source_override()` now opens the override with `O_NOFOLLOW` (where supported), validates the opened descriptor with `fstat`, enforces regular-file type, mode 0600, private parent directory and the 256 KiB limit, then parses the exact bytes read from that descriptor.
- The read loop is bounded independently of the initial `st_size`, so growth during reading cannot bypass the size limit.
- `tests/domain-sources.py` now includes a symlink rejection regression for the override reader.
- `tests/whitelist-api.py` transaction fixtures now update the provenance expansion counts when constructing modified candidate lists. This ensures injected publication/rollback failures reach the transaction code instead of being rejected by the earlier provenance validator.

### Exact GitHub state

- `8f62f2da04aa1bbeed0dfdf52cb17552b38d4993` — correct transaction fixture expansion counts and remove redundant local import.
- `317d27923c44552bff8aedbc23080e4b690c4b77` — no-follow descriptor read for domain overrides.
- `3cf0dfd156a8af774ed31f2ed12767b3010346d5` — symlink regression and current observed branch/PR head.
- Current PR #18 checks for `3cf0dfd` are in progress/pending; no PASS is claimed for this head yet.

### Remaining security boundary

The override reader now binds the parsed bytes to a no-follow file descriptor, but this does not yet provide a single lock lease across Generation config, provider config, source manifest, manual source files, overrides, DLC checkout and RU-zone snapshot. The whitelist build must still capture all those exact inputs into a typed preview plan and revalidate them while holding the relevant source locks through expansion and local publication. Do not migrate the menu or claim a complete stale-plan guarantee until that lease and its fault-injection coverage exist.

Next implementation: introduce a typed Client Whitelist build plan that records target paths, present/absent fingerprints, pinned Generation/DLC commits, manifest/provider/override/manual-file digests and RU-zone digest; then define a single ordered lock acquisition/release contract and tests for lock contention and input mutation between preview and apply.

## 33. GeoIP / GeoSite source selection split — investigation checkpoint (2026-12-15)

### Current architecture finding

- The existing `routing.sources.provider.select` workflow is specifically a **GeoSite/domain-list provider** selector, despite its broader menu label. It writes `domain-provider.yaml` and overlays the selected repository/ref/commit/tags onto the Client Whitelist DLC manifest.
- The current provider contract accepts V2Fly domain-list-community, RoscomVPN GeoSite, or a custom GitHub repository. Its category field is a GeoSite tag list; it is not a GeoIP source contract.
- GeoIP is currently represented only by the `client_whitelist.geoip_proxy_tags` manifest field (empty in the checked-in manifest), manual IPv4 CIDR lists, and separate RU-zone snapshots used for overlap validation. These are not an independently selectable GeoIP provider.
- Therefore a UI-only split would be misleading. GeoIP and GeoSite need independent provider identities, refs/commits, category selections, source validation and provenance. Their generated artifacts and consumers must remain explicitly typed; a GeoSite repository must never be treated as GeoIP data or vice versa.

### Required design boundary

1. Keep the existing GeoSite selector behavior and preserve legacy `domain-provider.yaml` installations through an explicit compatibility/migration path.
2. Add a separate GeoIP provider contract and state, with its own repository/ref/commit and selected categories; do not reuse GeoSite tags or checkout paths.
3. Make the source menu expose two independent entries: GeoIP and GeoSite. Selecting or clearing one must leave the other provider and its provenance unchanged.
4. Identify and validate the actual GeoIP source format and supported consumers before implementing checkout or publication. Do not silently interpret generic IP CIDR text, Xray `geoip.dat`, and country-prefix snapshots as interchangeable formats.
5. Extend ActionPlan, durable transaction journal and tests so independent provider writes are isolated; if a single combined screen edits both, its transaction must still state exactly which resource is changing.
6. Add tests for independent selection, independent clear/default behavior, migration, invalid cross-type provider documents, stale plan detection and unchanged counterpart state.
7. Keep GeoIP/GeoSite selection separate from Client Whitelist artifact rebuild, Panel template sync and firewall application.

### CI regression discovered and corrected

- Exact observed head before the test correction: `436e6c3599b92d9cac9c8ed4422e18a0ebdc08c4`.
- Integration/filesystem job passed; Fast/static failed in `tests/domain-sources.py` because the test expected the obsolete generic text `sources changed`, while the provenance validator now correctly reports `generated whitelist source overrides are stale`.
- Updated the assertion to match the precise fail-closed provenance error in commit `60937e2b2367a25819613930cb623aca9a516210`. New exact-head CI has not yet been observed; do not claim the fix passed until its Fast/static and Integration jobs complete.

No production, VPS, Panel, firewall or live source data was changed in this investigation.


### GeoIP format decision (confirmed by operator)

- GeoIP means **Xray-compatible `geoip.dat` binary database**, not plain CIDR lists and not the RU-zone snapshot.
- GeoIP and GeoSite are two independent Xray data resources. They need separate source selection, pinning and provenance. The existing `domain-provider.yaml` remains the GeoSite/domain-list provider only.
- GeoIP source contract must describe a trusted repository/release or artifact URL, immutable version/ref, exact artifact path, SHA-256, and the set of available tags verified from the selected database. The selector may let the operator choose a provider and version; it must not claim arbitrary tags exist without inspecting the actual database metadata/content.
- GeoSite keeps its domain-list repository contract and selected domain tags. GeoIP keeps its binary database contract and Xray GeoIP tags. They must never share config schemas, checkout paths, parsers or artifact validation routines merely because both are consumed by Xray.
- The eventual runtime integration must identify where Xray core obtains `geoip.dat` (config/template `geoip` asset path or managed data directory) and publish the selected binary atomically with a checksum-backed sidecar. Do not overwrite an unmanaged database or silently change Xray's effective routing tags.
- The CLI source settings screen should show independent entries/status for `GeoIP database` and `GeoSite domain lists`; each selector must preview provider, version/ref, commit or release, checksum, tags and target path before applying. Updating one leaves the other byte-for-byte unchanged.
- Separate GeoIP provider tests must cover invalid/non-Xray binary, checksum mismatch, absent/unknown tags, source mutation between preview/apply, rollback/recovery and unchanged GeoSite state. GeoSite regression tests remain independent.


### Upstream GeoIP/GeoSite provider reference

- Xray's current routing documentation confirms GeoIP and GeoSite are separate geodata resources resolved from the Xray Resource Directory; routing rules reference GeoIP categories as `geoip:<tag>`, and tags must exist in the selected file. Xray's GeoSite data uses the same geodata file format family. See the [Xray routing documentation](https://xtls.github.io/en/config/routing.html).
- The current upstream data project is `XTLS/Xray-rules-dat`. Its releases publish separate `geoip-lite.dat`, `geoip-full.dat`, `geosite.dat` and `geosite-expand.dat` assets, plus compressed variants and checksums. GeoIP Lite and Full have different category semantics; Full includes global country geolocation while Lite is focused on regional/service routing. See [XTLS/Xray-rules-dat](https://github.com/XTLS/Xray-rules-dat) and [its releases](https://github.com/XTLS/Xray-rules-dat/releases).
- Initial built-in GeoIP provider should therefore target XTLS/Xray-rules-dat release assets, with an explicit Lite/Full asset choice, immutable release tag and checksum verification. Keep a custom HTTPS release-asset provider possible, but validate the downloaded binary as Xray GeoIPList data and enumerate actual category codes before exposing them.
- Important: do not make GeoIP and GeoSite share one release selector just because XTLS publishes both in the same release. The user-facing selectors and active state stay independent; a release can be common metadata while each asset has its own filename, digest, tags and activation status.


## 34. Xray GeoIP provider foundation — typed protobuf contract (2026-12-15)

### Implemented

- Added `lib/routing/geoip_provider.py`, an independent GeoIP provider module. It does not import, reuse or modify the GeoSite `source_provider.py` contract.
- Added strict provider document schema v1 with separate provider identity, GitHub repository, immutable release tag, edition (`lite` / `full` / `custom`), exact `.dat` asset name, SHA-256 and selected GeoIP tags.
- The built-in `xray-rules-dat` provider is pinned to `XTLS/Xray-rules-dat`; Lite and Full resolve only to their corresponding `geoip-lite.dat` and `geoip-full.dat` release assets. Repository substitution and edition/asset mismatch are rejected.
- Implemented a bounded protobuf wire decoder for Xray `GeoIPList` / `GeoIP` / `CIDR`: validates category codes, CIDR address widths and prefix lengths, reverse-match flags, duplicate categories, size and entry limits. It returns the actual category inventory from the selected database rather than trusting a user-entered tag list.
- Added selected-tag validation against the inspected database and a SHA-256-bound artifact validator.
- Added a separate private state file path, `routing/sources/geoip-provider.yaml`, with mode-0600 atomic writes and a provider summary. This is independent of `domain-provider.yaml`.
- Added `tests/geoip-provider.py`, registered it in the fast suite and test manifest. Fixtures exercise valid IPv4/IPv6 CIDRs, Lite/Full asset identity, repository substitution, invalid/absent/duplicate tags, checksum mismatch, malformed protobuf, invalid CIDR prefixes, duplicate category codes and private config persistence.

### Explicitly not implemented yet

- Read-only release discovery, matching upstream checksum parsing and bounded binary download are now implemented. Binary activation/publication is still not implemented.
- No CLI selector or management ActionPlan integration yet. Do not expose this provider in the menu until release discovery, plan freshness, transaction/recovery and read-back verification are implemented.
- No Xray data-directory mutation, template changes, Panel sync, service reload, firewall or VPS changes.
- GeoSite remains on its existing provider and transaction path; no GeoSite config or checkout is modified by this foundation.

### Next steps

1. Add a preview plan binding release metadata, asset URL/name, expected SHA-256, actual parsed tags, current GeoIP config digest, target artifact path and current target digest.
2. Implement a separate durable GeoIP provider/artifact transaction with stale-plan detection and recovery; keep it independent from GeoSite selection and from Client Whitelist/Panel lifecycle.
3. Determine the Xray Resource Directory/data-file ownership and active runtime paths before enabling publication. Refuse to replace unmanaged files.
4. Add CLI actions and independent GeoIP/GeoSite status/select/clear screens only after backend actions and tests are complete.


### GeoIP release discovery increment

- Extended `lib/routing/geoip_provider.py` with read-only XTLS release discovery for the exact `geoip-lite.dat` / `geoip-full.dat` assets. The release API response is bounded and must describe a published, non-draft, non-prerelease release.
- The discovery path requires the exact matching `.sha256sum` release asset, validates its GitHub download URL against the pinned owner/repository, release tag and filename, and parses the checksum only when its filename matches the selected binary.
- Added bounded binary download support that verifies the release metadata size, upstream SHA-256 and Xray GeoIPList protobuf before returning the bytes and discovered category inventory. The download helper does not publish or activate the database.
- Offline tests mock the release API, checksum and binary downloads; no live artifact is downloaded during CI.
- The first CI attempt exposed an escaped line-continuation typo in the fast-suite registration; corrected it in `a4703dd`. The current branch HEAD is newer than the latest observed completed CI run. Wait for Fast/static and Integration/filesystem jobs on the exact current HEAD before treating this increment as validated.


### GeoIP CI correction and runtime ownership audit (2026-12-15)

- Exact failing head: `66baf46ade294fbcf7f6d67a1fcd3ffd8e558b1a`. Integration/filesystem regressions passed; Fast/static failed because the test expected `validate_provider_document()` to reject a syntactically valid tag that was not present in the selected binary.
- This was a test-layering defect, not a parser failure: provider-document validation can validate tag syntax and uniqueness, while only `validate_provider_artifact(document, raw)` has the bytes needed to prove that a selected tag exists in the pinned GeoIP database. Moved the absent-tag assertion to the artifact-validation test.
- Fix committed as `8b4a4c309c2d742636b142223ab6757a301d714a`. Exact-head Fast/static and Integration/filesystem jobs are running; no pass is claimed until both complete.
- Runtime ownership audit: repository documentation confirms that Xray (`rw-core`) is managed inside the RemnaNode container by its `s6` lifecycle. Official Xray documentation defines `XRAY_LOCATION_ASSET` as the resource directory for `geoip.dat` and `geosite.dat`; if unset, Xray searches `./`, `/usr/local/share/xray`, then `/usr/share/xray` ([Xray environment variables](https://xtls.github.io/en/config/env.html)). This establishes Xray's lookup contract, but not the actual environment, executable-relative working directory, mounted paths, persistence or file ownership of the running RemnaNode deployment. There is therefore still no verified publication target. Do not infer a host path, write into the container, patch a Config Profile, or restart/redeploy a Node as part of this provider work.
- Next audit boundary: establish the supported RemnaNode/Xray mechanism for Resource Directory and data-file delivery from authoritative upstream documentation or a disposable local fixture; determine whether the path is persistent and survives container recreation; then define ownership, backup and rollback before any writer is added.

- The next Fast/static run on `8b4a4c3` passed the GeoIP provider tests but exposed a separate fixture assumption in `tests/routing-source-data.py`: it indexed the optional `_source_overrides_sha256` key even when no override document was applied. Changed the fixture to use the optional lookup; commit `fc7cc1efe0cb4786b9e61bcbb64d144c0ca7cb88`. Exact-head CI is pending.

- The completed `74b2aa2` CI run had Integration/filesystem SUCCESS; Fast/static reached a third pre-existing test-contract issue after both GeoIP and optional-override checks passed. The stale-renderer fixture called `write_expansion()` without `expected_manifest`, which intentionally selects structural-only provenance validation; the assertion expected comparison against the current source manifest. Updated the fixture to pass `expected_manifest=manifest`, matching the stale-DLC test immediately below. Fix committed as `339ed0a327dfdb2b9222bab5a6e28f6dcdc142ed`. Await exact-HEAD CI.

## 35. GeoIP Preview Plan — read-only freshness contract (2026-12-15)

### Implemented

- Added `build_geoip_preview_plan()` to the independent Xray GeoIP provider module.
- The plan binds the exact XTLS release tag, Lite/Full asset identity, official asset/checksum URLs, database SHA-256 and size, protobuf entry count, actual parsed category inventory and operator-selected tags.
- The candidate `geoip-provider.yaml` document is normalized and its exact serialized SHA-256 is included, without writing it.
- The plan captures the current GeoIP provider-config digest and current artifact-target digest (including explicit absent state). Both paths are checked for symlinks and bounded regular-file reads.
- Added canonical plan SHA-256 and `revalidate_geoip_preview_plan()`. Revalidation rejects a modified plan, changed provider config or changed target artifact.
- Offline tests cover valid preview, no-write behavior, config/target staleness and plan tampering.

### Explicit limitations

- This is a read-only preview/freshness contract, not an apply transaction.
- It does not publish the downloaded bytes, write provider config, create an artifact cache, touch the Xray Resource Directory, patch Config Profiles, reload Xray or restart RemnaNode.
- The artifact target is caller-supplied and must be a future project-managed cache path; it is not assumed to be the active Xray data path.
- The runtime resource directory, mounted paths, persistent ownership and active `geoip.dat` location remain unverified. No runtime publication target is approved.
- A future apply workflow still needs a resource-scoped lock, verified staged bytes, durable journal, atomic config/artifact transaction, rollback and crash-recovery tests. It must preserve GeoSite state byte-for-byte.

### CI evidence

- The preceding exact head `bfa5339ef0e70419f217320d7376c147bf5994cd` completed both shell-check runs successfully and the Remnawave migration/API fixtures successfully.
- The Preview Plan implementation and its new tests are committed after that head; their CI is pending and must pass on the new exact head before this slice is accepted.

## 36. GeoIP cache transaction boundary — design checkpoint (2026-12-15)

### Audit result

- Inspected the existing Client Whitelist journal/lock/recovery implementation and the independent GeoIP provider/preview-plan code.
- The Client Whitelist transaction is deliberately specialized for a generated artifact plus provenance sidecar. Its journal schema, lock identity, recovery validation and provenance checks are not a safe generic transaction API for GeoIP.
- Reusing its private `_tx_*` helpers or treating `geoip-provider.yaml` as a whitelist sidecar would couple unrelated domains. GeoIP will use a dedicated transaction module, lock, journal schema and recovery entry point.
- The GeoIP transaction resource pair is exactly: independent `geoip-provider.yaml` selection + project-managed cached Xray `geoip.dat`. GeoSite state and Client Whitelist artifacts are expressly outside its transaction boundary.

### Design artifact

- Added `docs/07_repository_audit/GEOIP_CACHE_TRANSACTION_DESIGN.md`.
- The design specifies strict path ownership, lock lifetime, preview/apply revalidation, journal phases, recovery rules, fail-closed behavior and fault-injection coverage.
- Apply must revalidate supplied release metadata and the actual protobuf bytes; the canonical preview-plan digest is an integrity check, not an authorization token.
- Staging/backups are adjacent to each target for same-filesystem atomic replacement; journal/lock are owned by the GeoIP transaction state directory. Every affected directory must be fsynced.
- Recovery must preserve all remaining recovery material if backups are missing/corrupt or read-back cannot prove a complete rollback. New apply is blocked while recovery is unresolved.

### Explicit boundaries

- This is a design checkpoint only. No GeoIP cache writer, CLI action, runtime activation or VPS mutation was added in this step.
- The cache target remains a managed application cache, not an inferred Xray Resource Directory.
- The actual RemnaNode/Xray resource path, mount persistence, file ownership and reload/restart contract remain unverified. No Config Profile, GeoSite provider, Client Whitelist, firewall, container or service state is touched.

### Next implementation slice

1. Implement the isolated GeoIP transaction module and strict journal parser/recovery.
2. Bind apply to the existing preview plan and independently revalidate the downloaded Xray protobuf bytes under the resource lock.
3. Add deterministic fault injection at each journal/rename/fsync boundary, plus concurrency and unchanged-counterpart tests.
4. Run Fast/static and Integration/filesystem CI on the exact new head before adding any dispatcher or menu action.
5. Keep runtime activation as a separate future project requiring a verified resource-directory ownership/persistence audit.

## 37. GeoIP cache transaction — first implementation slice (2026-12-15)

### Implemented

- Added `lib/routing/geoip_cache.py` as a separate GeoIP transaction boundary; no reuse of Client Whitelist private journal helpers.
- Added a dedicated private state layout:
  - `routing/sources/geoip-provider.yaml`
  - `routing/cache/geoip.dat`
  - `routing/geoip-transactions/geoip-cache.transaction.json`
- Apply validates exact preview paths and enforces the layout under one state root; symlink paths and hard-link aliases are rejected.
- The lock spans pending-journal recovery, preview freshness revalidation, release/binary revalidation, staging, publication and read-back.
- The journal records before/after digests and adjacent stage/backup basenames for both resources. Recovery rolls back incomplete transactions and only cleans a committed transaction after both after-digests match.
- Added offline tests for successful publication, stale preview rejection, process interruption after first replacement followed by recovery, and rollback after an injected post-second-replacement failure.
- Added `geoip_cache.py` to the Fast/static `py_compile` list.

### Safety boundary

- Publication targets a managed cache only. The result explicitly reports `runtime_active: false`.
- No Xray Resource Directory, Config Profile, RemnaNode container, service, firewall, GeoSite provider or Client Whitelist runtime state is touched.
- No dispatcher or CLI action is exposed yet.

### Validation status

- At HEAD `97257cb`, both shell-check runs and migration fixtures passed.
- New transaction implementation and test commits supersede that head. The current exact-head CI must complete before this implementation is accepted; cancelled superseded runs are not evidence of failure or success.

### Remaining work

1. Complete exact-head CI and fix any failures.
2. Expand fault-injection coverage for all durable journal/rename/cleanup boundaries, plus lock contention, symlink/hard-link attacks and unchanged GeoSite/Client Whitelist state.
3. Add a bounded orphan-stage cleanup strategy for interruption before the journal is durable.
4. Only after backend acceptance, design ActionPlan/dispatcher integration; defer CLI/TUI exposure until then.

### Follow-up CI finding — absent-state digest normalization

- The first Fast/static run after adding the transaction module reached the new GeoIP transaction test and exposed a mismatch between the Preview Plan's absent-file representation (`null`) and the transaction journal's explicit absent marker (`absent`).
- Added a boundary normalizer so plan fingerprints and journal fingerprints compare consistently without changing the public preview schema.
- The failing run is evidence of a test-discovered implementation defect, not an accepted green result. The fix is on the newer head and requires a fresh exact-head CI run.


## 38. GeoIP cache transaction — CI acceptance and remaining hardening (2026-12-15)

### Exact-head validation

- Source HEAD: `59e6612400e216c6f2596d7814cdecf2678a9480`.
- Both `shell checks` workflow runs completed with Fast/static and Integration/filesystem jobs successful.
- `Remnawave user migration fixtures` completed successfully.
- The integration log confirms local HAProxy PROXY v1/v2 emission and Xray `acceptProxyProtocol` acceptance. This does not prove a full VLESS/REALITY handshake, Nginx client-IP behavior or production-node acceptance.

### Transaction hardening now covered

- Durable file metadata fsync after replacement.
- Post-staging revalidation of both target fingerprints, refusing publication if a non-cooperating writer changed either target.
- Cleanup failure after durable COMMITTED preserves the committed pair and journal for later recovery; it does not enter rollback.
- Regression coverage for cleanup recovery, symlink/hard-link aliases, target mutation during staging, and byte-for-byte preservation of GeoSite and Client Whitelist state.

### Remaining gates — do not expose CLI yet

1. Define and test a bounded orphan stage/backup cleanup policy for process interruption before durable journal creation; alternatively document deliberate retention and operator visibility.
2. Add fault injection around journal writes, each rename/fsync boundary and lock contention.
3. Review path-component race resistance and strict journal-state invariants; add tests for malformed or adversarial journal/stage combinations.
4. After the backend contract is complete, integrate it through the typed ActionPlan/ActionResult dispatcher, with inspect/preview/apply/recover separated and runtime_active=false visible in every result.
5. Keep Xray Resource Directory activation, RemnaNode/Config Profile changes, reload/restart and VPS mutations out of scope until separately audited and explicitly approved.

**Current disposition:** backend transaction passes the exact-head CI gate, but is not yet a user-facing CLI/TUI action and does not activate runtime GeoIP.

 
## 39. Current branch refresh — GeoIP crash recovery and refactoring baseline (2026-12-15)

Exact branch HEAD: `f6835ee21bd868cb2c7264a677b6224fb7a3090a`.

### Current validation

- Push shell checks: **PASS**, run [49447902834](https://github.com/brusvv/server-deployment/actions/runs/49447902834).
- PR shell checks: **PASS**, run [49447911453](https://github.com/brusvv/server-deployment/actions/runs/49447911453).
- Remnawave user migration fixtures: **PASS**, run [49447911545](https://github.com/brusvv/server-deployment/actions/runs/49447911545).
- PR #18 remains open and Draft; current base is `feature/sni-cutover-manager-design`. No live VPS, Panel, node or firewall acceptance is implied.

### GeoIP transaction follow-up

The orphan stage/backup cleanup from §38 is implemented. Recovery runs under the dedicated GeoIP lock, reconciles the journal first, then removes only exact transaction-temp filename matches that are regular files owned by the effective user, have one hard link, have no group/other permission bits and are at least 24 hours old. It fsyncs the affected target directory after deletion. The test verifies an old private orphan is removed while a recent file and unrelated operator data are preserved.

The earlier scan-budget gap is resolved: orphan cleanup now caps both matching candidates (128) and total directory entries traversed (4096) per target directory. A regression places a matching candidate beyond the total-entry budget and verifies it is not inspected or removed.

Crash-recovery regression now interrupts at each durable pre-commit boundary (`PREPARED`, `APPLYING`, provider-config publication and artifact publication), invokes recovery, and verifies that the exact original config/cache pair is restored and the journal removed. The test also retains the earlier post-first-replacement crash scenario, successful rollback after a later publication failure, committed-pair cleanup recovery, stale-state checks, path-alias checks and isolation from GeoSite/Client Whitelist state.

The backend remains deliberately isolated:
- no registered action or menu entry;
- no shared-dispatcher or CLI route;
- no Xray Resource Directory activation;
- no Remnawave Config Profile mutation or service reload;
- result remains `runtime_active: false`.

### Current management/action metrics

- 30 registered actions: 25 read-only, five mutating.
- 60 menu callsites / 56 distinct action IDs.
- 32 shared-dispatcher and 28 legacy-direct callsites.
- All 24 read-only callsites use the dispatcher.
- Eight mutating callsites use the dispatcher; 27 mutating and one destructive callsite remain direct.
- All registered mutating actions are TUI-only.

The completed and remaining mutation workflows, limitations and continuation order are summarized in the current branch checkpoint and management UI inventory.

### Completion estimate

Overall repository refactor: **approximately 50% complete (47–53% uncertainty range)**. This is a weighted estimate and does not mean half of the user-visible feature set is production-ready.

Next, prioritize full Client Whitelist input-plan/lock coverage and honest local-artifact-versus-Panel partial outcomes. Keep GeoIP runtime activation as a separate change after the backend transaction and resource-path ownership have been independently audited.


## 40. GeoIP journal hardening — source baseline 48174d7 (2026-12-15)

### Implemented and validated

- Strict GeoIP journal parsing now rejects unknown top-level and entry keys.
- Backup basenames are exact and consistent with before-state presence; stage basenames must match the exact target, operation ID and tempfile-generated eight-character suffix.
- Adversarial journal tests prove malformed documents are rejected without changing either target and without deleting the journal.
- Orphan cleanup has both a 128 matching-candidate cap and a 4096 total-entry traversal cap per target directory, with conservative ownership/type/link/mode/age checks.
- The first strict stage-name attempt exposed a mismatch with tempfile.mkstemp() suffix length; fixed and revalidated on source HEAD 48174d70e7dcec51768318eecd87480ab6e82122.
- Push shell checks PASS (49453614208), PR shell checks PASS (49453620878), Remnawave Migration/API fixtures PASS (49453620841).

### Remaining order

1. Expand deterministic fault injection around journal replacement, target renames, file/directory fsync, cleanup unlink and lock contention.
2. Test phase invariants and adversarial but syntactically valid combinations of journal phase, backup existence, stage existence and target digests.
3. Review path-component race resistance; current lstat/no-follow checks reduce symlink exposure but should not be treated as a complete descriptor-relative race-proof traversal.
4. Only after these backend gates, design typed ActionPlan/ActionResult integration with distinct inspect, preview, apply and recover operations.
5. Keep CLI/TUI exposure and Xray runtime activation deferred. Runtime resource path, ownership, persistence, Config Profile and service lifecycle remain a separate audited/approved scope.

The repository-wide refactor estimate and management-action inventory above are unchanged by this GeoIP-only increment. Preserve the existing estimate (approximately 50%, 47–53% uncertainty range) until the broader CLI/TUI callsite inventory is refreshed.


## 41. GeoIP journal-publication recovery and phase invariants (2026-12-15)

Source implementation/test baseline: `35602e38965806182489222ea577a7c98a25cc49`.

### Exact-head CI

- Push shell checks: **PASS**, run [49519528399](https://github.com/brusvv/server-deployment/actions/runs/49519528399).
- PR shell checks: **PASS**, run [49519543404](https://github.com/brusvv/server-deployment/actions/runs/49519543404).
- Remnawave Migration/API fixtures: **PASS**, run [49519543391](https://github.com/brusvv/server-deployment/actions/runs/49519543391).
- PR #18 is still open and Draft; mergeability is currently true. No production VPS, Panel, firewall or service mutation was performed.

### New transaction guarantees

- Failed initial `PREPARED` journal publication now reads back the journal before deciding cleanup. If no journal exists, only known unjournaled stages/backups are removed; if a journal is visible or cannot be inspected safely, recovery material is preserved and the operation fails closed.
- Failed `APPLYING` journal update is reconciled under the same exclusive lock before any target replacement. If reconciliation succeeds, the original pair is retained and the journal is cleaned; otherwise the operation reports recovery required.
- Journal parser enforces phase-specific stage-name invariants: both stage names are mandatory in `PREPARED`, and both must be cleared in `COMMITTED`. It intentionally permits crash-valid `APPLYING` states where a stage has already been renamed but its journal field has not yet been cleared.
- New tests cover journal replacement/fsync faults at both phases, target rename/fsync faults, backup directory-fsync and cleanup-unlink failures, lock contention, and impossible phase/stage combinations.

### Remaining order

1. Finish descriptor-relative path-component race analysis; current checks are not claimed to be fully race-proof.
2. Preserve only invariants proven impossible under the actual durable write ordering; do not overconstrain legitimate interrupted states.
3. Complete backend acceptance before introducing typed ActionPlan/ActionResult operations for inspect, preview, apply and recover.
4. Keep CLI/TUI exposure, Xray runtime activation, RemnaNode/Config Profile updates and service lifecycle changes deferred pending separate design and explicit approval.

Repository-wide refactoring estimate remains approximately 50% (47–53% uncertainty range); this GeoIP-only increment does not justify recalculating it. The GeoIP result continues to report `runtime_active: false`.


## 42. GeoIP transaction metadata hard-link protection (2026-12-15)

Source implementation/test baseline: `72b3116cf3fa60071d9498692d6e34fa61c8a6d3`.

### Exact-head CI

- Push shell checks: **PASS**, run [49520695162](https://github.com/brusvv/server-deployment/actions/runs/49520695162).
- PR shell checks: **PASS**, run [49520705731](https://github.com/brusvv/server-deployment/actions/runs/49520705731).
- Remnawave Migration/API fixtures: **PASS**, run [49520705723](https://github.com/brusvv/server-deployment/actions/runs/49520705723).
- PR #18 remains open, Draft and mergeable. No production VPS, Panel, firewall or service mutation was performed.

### Implemented

- Lock descriptor validation now checks regular-file type, effective-UID ownership, one hard link and private permissions before changing file mode.
- Journal and rollback-backup reads use descriptor-based `fstat` validation for effective-UID ownership, single-link identity and private permissions.
- Adversarial regressions verify hard-linked lock, journal and backup files are rejected. The lock test confirms the unrelated peer's permissions are not changed; backup recovery fails closed and preserves the journal/recovery material.

### Remaining path-race review

The hard-link checks do not make the entire path walk race-proof. `lstat` of components followed by path-based `mkdir`, `chmod`, `replace` and `unlink` still leaves a parent-component TOCTOU boundary if an untrusted actor can mutate the private state tree concurrently. The next design decision is whether to introduce a consistent directory-FD-relative filesystem layer (including rename/unlink) or retain an explicit trusted-private-state-directory assumption. Do not claim the current implementation is fully race-proof.

### Continuation order

1. Map every path-based operation in `geoip_cache.py` and classify the parent-directory trust assumption.
2. Design descriptor-relative traversal as a cohesive transaction primitive if the threat model requires protection against concurrent parent replacement.
3. Add deterministic path-component substitution tests for the chosen contract.
4. Only after backend safety acceptance, proceed to typed ActionPlan/ActionResult integration. Keep CLI/TUI exposure, Xray runtime activation, RemnaNode/Config Profile updates and service lifecycle changes deferred.

The repository-wide refactoring estimate remains approximately 50% (47–53% uncertainty range). This GeoIP-only increment does not change it; runtime activation remains disabled and the cache result remains `runtime_active: false`.


## GeoIP filesystem hardening — implementation checkpoint (2026-12-15)

- Added the first reusable descriptor-relative primitive in `lib/routing/geoip_fs.py`: absolute component-by-component traversal, no-follow directory opens, ownership/mode checks, and child creation relative to a pinned parent FD.
- Added deterministic parent-symlink substitution and pinned-directory tests in `tests/geoip-provider.py`.
- Registered the helper in Fast/static bytecode compilation.
- Added a fail-closed platform capability guard; platforms without the required `O_DIRECTORY`, `O_NOFOLLOW`, `open(dir_fd=...)` and `mkdir(dir_fd=...)` support are rejected (commit `5cf765eee60b5e1b2b82334f819fecf5895384e4`).
- Exact implementation HEAD: `5cf765eee60b5e1b2b82334f819fecf5895384e4`; Push Fast/static, Push Integration/filesystem, PR Fast/static, PR Integration/filesystem and PR Migration/API fixtures all **PASS** on this exact SHA (runs `49645426668`, `49645441460`, `49645441482`).
- This remains preparatory infrastructure, not transaction integration. `geoip_cache.py` remains path-based for lock, journal, staging, publication, rollback, recovery and cleanup. Do not claim TOCTOU closure.
- Next: implement one transaction-scoped filesystem context that pins state/routing/sources/cache/transaction directory FDs and provides descriptor-relative primitives for every resource operation. Migrate the transaction as a cohesive unit; do not mix pathname and dirfd operations within a transaction.
- ActionPlan/ActionResult, CLI/TUI, Xray activation and production mutation remain gated.


## GeoIP descriptor-relative transaction context — implementation slice 2 (2026-12-16)

- Added `GeoIPTransactionFS` to pin the state/routing/sources/cache/geoip-transactions directory FDs and expose basename-only descriptor-relative filesystem operations.
- Added deterministic directory-substitution tests for routing, cache and transaction directories, plus FD lifecycle and fail-closed capability tests.
- Tightened capability detection to cover the required dirfd and FD-listing operations. Corrected the rename wrapper to call the checked `os.rename` primitive.
- Slice 1 exact HEAD `5cf765e` passed Push/PR Fast/static, Integration/filesystem and PR Migration/API fixtures. Slice 2 context/test HEAD `aebd858` passed the same three CI categories. Corrective HEAD `81353dd` is pending exact-head validation.
- **Not integrated:** `geoip_cache.py` remains pathname-based. This context does not yet protect the actual transaction. Do not claim TOCTOU closure.
- Next: migrate the complete apply/recovery transaction to the context in one cohesive change, preserving phase ordering, rollback/recovery semantics, orphan limits and all existing fault-injection tests. No mixed pathname/dirfd transaction.
- GeoIP remains isolated; `runtime_active: false`. ActionPlan/ActionResult and CLI/TUI remain gated.


## GeoIP descriptor-relative file I/O — implementation slice 3 (2026-12-16)

- Hardened basename validation against both slash types, including a single Windows backslash.
- Added bounded regular-file reads through pinned directory FDs, with optional owner/single-link/private checks and byte-count verification.
- Added exclusive descriptor-relative file creation with `O_EXCL`, `fchmod`, partial-write handling, file fsync and cleanup on write failure.
- Added regressions for missing/oversize reads, exclusive-create collision and preservation of the original file.
- Prior exact HEAD `064188b` passed Push shell checks, PR shell checks and PR Migration/API fixtures. Slice-3 implementation HEAD `6f4df30` is pending exact-HEAD validation.
- **Not integrated:** `geoip_cache.py` still uses pathnames for its transaction lifecycle. This is not a TOCTOU closure milestone.
- Next: migrate the complete apply/recovery lifecycle as one cohesive change, preserving PREPARED/APPLYING/COMMITTED semantics, rollback, recovery, fsync boundaries, hard-link checks and bounded orphan cleanup. Do not mix path-based and descriptor-relative operations in one transaction.
- GeoIP remains isolated and `runtime_active: false`; CLI/TUI, ActionPlan/ActionResult, Xray activation and production mutation remain gated.


## GeoIP descriptor-relative I/O acceptance — 2026-12-16

Slice 3 is accepted at exact HEAD `288d9ef52c571339fab907411604d86e9146b246`:
Push shell checks run [49660321364](https://github.com/brusvv/server-deployment/actions/runs/49660321364), PR shell checks run [49660331335](https://github.com/brusvv/server-deployment/actions/runs/49660331335), and PR Migration/API fixtures run [49660331321](https://github.com/brusvv/server-deployment/actions/runs/49660331321) all completed **SUCCESS**. This validates only the descriptor-relative helper and bounded file-I/O regressions. `geoip_cache.py` remains pathname-based; the complete apply/recovery transaction is not yet migrated and no TOCTOU closure is claimed. Next: cohesive full-lifecycle migration under one pinned `GeoIPTransactionFS`, then exact-HEAD Fast/static, Integration/filesystem and Migration/API acceptance. Keep GeoIP `runtime_active: false`, with no CLI/TUI, ActionPlan/ActionResult, Xray or production changes. The repository-wide refactoring estimate remains approximately 50% (47–53% uncertainty range).


## 44. Accepted recovery-result reporting increment — 2026-12-16

Source/test HEAD: `8511c2ad966bd4523313a33074e53446bd9d3cee`.

- `manage_run()` presents `RECOVERY_REQUIRED` for generation-source selection and source-override editing, matching the backend's exit-code-2 outcome after possible publication.
- Generation-source registry metadata now includes exit code 2.
- The behavioral regression extracts and invokes the real Bash `manage_run()` function. It asserts the recovery banner for all four registered plan workflows and a generic failure for an unrelated action returning exit 2. Both duplicated source-text assertions in the existing contract test were updated to the same four-ID mapping.
- Push Fast/static + Integration/filesystem passed (run [49689710866](https://github.com/brusvv/server-deployment/actions/runs/49689710866)); PR Fast/static + Integration/filesystem passed (run [49689722510](https://github.com/brusvv/server-deployment/actions/runs/49689722510)); Migration/API fixtures passed (run [49689722616](https://github.com/brusvv/server-deployment/actions/runs/49689722616)).

The next implementation priority remains the multi-resource Client Whitelist update workflow: separately model local artifact and provenance-sidecar publication from the optional Remnawave template synchronization, and return explicit per-resource outcomes. Do not migrate its TUI entrypoint until partial-commit and recovery behavior are tested.


## 45. Current branch audit and weighted completion refresh — exact source HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

This is the current implementation checkpoint and continuation plan. It supersedes earlier current-state metrics and percentages; all earlier sections remain historical evidence. See [the full branch checkpoint](BRANCH_CHECKPOINT_2026-12-14.md), [Management UI inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md), [Mutating action inventory](MUTATING_ACTION_INVENTORY.md), [GeoIP transaction design](GEOIP_CACHE_TRANSACTION_DESIGN.md) and [GeoIP path-race audit](GEOIP_PATH_RACE_AUDIT.md).

### Verified branch and CI baseline

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Current source/test HEAD for this checkpoint: `2ca41cc3addb35bbd9dc5502fbb79154839df163`.
- PR [#18](https://github.com/brusvv/server-deployment/pull/18): open, Draft, mergeable; base `feature/sni-cutover-manager-design`.
- Exact-HEAD Push shell checks, Fast/static and Integration/filesystem: **PASS**, [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721).
- Exact-HEAD PR shell checks, Fast/static and Integration/filesystem: **PASS**, [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857).
- Exact-HEAD Remnawave user migration fixtures: **PASS**, [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881).

These CI runs exercise the repository's configured static, unit, local-filesystem, pseudo-terminal, mocked integration, fault-injection and isolated HAProxy/Xray PROXY wire tests. They do not prove disposable-VM install/upgrade, live Panel API, live production Nginx/WEB cutover, live firewall application, real two-node cascade or real user traffic.

### Current implementation facts

**Management.** The action registry has 30 IDs (25 read-only, five mutating), and the handwritten Bash dispatcher has 30 allow-listed cases. The menu catalog has 60 logical rows / 56 action IDs: 32 shared-dispatcher rows and 28 legacy-direct rows. It contains 24 read-only, 35 mutating and one destructive row. All 24 read-only rows are shared-dispatcher; eight mutating rows (five action IDs, including four Generation-source menu entries) use the dispatcher; 27 mutating and one destructive row remain direct. The public management CLI exposes 25 unique read-only action IDs and no mutating action IDs. The target seven-area task navigation is not implemented; the home screen remains the legacy nine-choice menu. Registry/catalog JSON, the Bash dispatcher, CLI parser and screen handlers are still separately maintained.

**Typed contracts and completed mutating slices.** `ActionPlan` versions and `ActionResult` provide typed targets, resource observations, per-resource ownership, config-file observations, digests and `PARTIAL` / `RECOVERY_REQUIRED` statuses. The accepted workflow pilots are Generation source selection, source override editing, pinned Generation/DLC preparation, GeoSite provider selection and journaled backup creation. They remain workflow-specific: DLC preparation has independent resource locks/results but no cross-resource atomic commit or durable operation journal; provider selection covers provider config plus override but not the generated Client Whitelist artifact or Panel sync.

**Client Whitelist.** The local artifact + provenance pair has its own transaction and fault tests, and source reads have been hardened. The complete input set is not yet bound to one typed preview plan and retained lock lease through expansion/publication. Remnawave template synchronization is a separate side effect and is not yet reflected as a fully integrated per-resource outcome. Its menu update path remains legacy-direct.

**GeoIP.** The typed Xray GeoIP provider validates Xray GeoIPList protobuf data, release assets, checksum metadata, tags and digest-bound preview. The private config/cache transaction has journal, rollback/recovery and substantial phase/fault-injection coverage. The new `GeoIPTransactionFS` now provides pinned no-follow directory FDs, descriptor-relative reads/writes/rename/unlink/lock/fsync, and the GeoIP module has testable descriptor-relative stage/journal writer helpers. However, the active apply/recovery lifecycle still uses path-based `Path` operations; the new helpers are not yet used by `apply_geoip_preview_plan()` or `recover_geoip_cache_transaction()`. Parent-component TOCTOU closure is therefore **not accepted**. GeoIP is not a management action, does not update the live Xray Resource Directory or Panel, and continues to report `runtime_active: false`.

**Ingress.** HAProxy, MTProxyL and Xray have separate provider/inspection, offline-rendering, preflight and runtime-evidence checks. CI includes isolated real HAProxy and Xray PROXY Protocol wire acceptance. This does not establish a complete public :443 SNI cutover, live WEB/ACME/certificate lifecycle, all external-HAProxy modes, full VLESS/REALITY handshake, production Nginx client-IP preservation or actual traffic. WARP/MASQUE and cascade A→B likewise have local tests and design/adapter work, not live acceptance.

**Ownership and backup.** Ownership ledger schema/store supports no-follow opens, identity/permission checks, flock, compare-and-swap and atomic fsync publication. This does not yet create a complete ownership trail from every resource creation/adoption path. Component removal inventories resources and fails closed before destructive side effects. Backup creation is journaled and archive-validated, but is a configured-files backup, not a whole-host image. Restore remains explicitly disabled before extraction until staged no-follow apply, rollback and recovery exist. Keep both gates closed.

### Weighted readiness estimate

Estimated overall architectural refactor readiness: **51% (uncertainty range 47–55%)**. This is a weighted engineering assessment, not a count of files, commits, lines or tests. Weights sum to 100%; each score reflects implementation, tests, integration in a user workflow and unresolved acceptance risk.

| Engineering direction | Weight | Readiness | Weighted contribution | Main reason |
|---|---:|---:|---:|---|
| Architecture and layer boundaries | 10% | 55% | 5.50 | Meaningful module boundaries and adapters exist; orchestration, navigation and truth-source convergence remain partial. |
| Shared contracts and models | 8% | 68% | 5.44 | Versioned plans, typed observations and per-resource outcomes exist; not every resource/action consumes them. |
| Configuration and state management | 10% | 40% | 4.00 | Typed CAS pilots exist; legacy environment readers/writers and configuration ownership remain. |
| Management UI/CLI convergence | 10% | 55% | 5.50 | Read-only paths are migrated and five mutation IDs have workflow pilots; catalog is metadata, navigation and parser/dispatcher convergence remain incomplete. |
| Read-only actions | 6% | 95% | 5.70 | All catalogued read-only menu rows use the dispatcher and all 25 read-only IDs are CLI-routed; full state/visibility graph is not centralized. |
| Mutating lifecycle | 12% | 43% | 5.16 | Five IDs registered and several safe vertical slices accepted; 27 mutating menu rows remain direct and there is no mutating CLI. |
| Transactions and recovery | 12% | 55% | 6.60 | Several local transactions have journals, CAS, rollback and fault tests; Client Whitelist, DLC journaling, GeoIP FD integration and restore remain incomplete. |
| Routing control plane | 10% | 42% | 4.20 | Provider selection, source preparation, Client Whitelist artifacts and typed GeoIP provider exist; one end-to-end compiler/deployer and complete Panel/runtime synchronization do not. |
| Ingress and integrations | 8% | 45% | 3.60 | Inspectors, preflight/offline render and isolated wire tests exist; actual end-to-end public ingress and lifecycle acceptance remain. |
| Ownership and security | 5% | 45% | 2.25 | Ledger store and fail-closed remover exist; creation/adoption/deletion are not connected by complete provenance. |
| Backup and restore | 4% | 55% | 2.20 | Journaled validated create/list path; restore is disabled and backup scope is limited. |
| Runtime acceptance | 5% | 15% | 0.75 | Repository CI and isolated protocol tests only; no disposable VM, live Panel/API, two-node cascade or real traffic proof. |
| **Total** | **100%** |  | **50.90% ≈ 51%** | |

The estimate moves from the previous approximate **50%** to **51%**, not by a large amount. The small gain recognizes the TUI recovery-result correction and additional tested descriptor-relative GeoIP primitives. It deliberately does not award full transaction-safety credit for the new GeoIP helpers because the active lifecycle still uses pathnames. The 71-commit distance from the prior source checkpoint is not a progress measure; many commits are documentation, tests and narrow hardening. Approximately **49% remains**; the uncertainty range corresponds to roughly 45–53% remaining.

### Ordered continuation and dependency gates

#### P0 — integrity and fail-closed safety

1. **Finish GeoIP FD lifecycle migration.** Move lock acquisition/retention, journal reads/writes, target observations, backup and stage creation, target publication, rollback, recovery and bounded orphan cleanup into one `GeoIPTransactionFS` context. Keep it cohesive; no mixed pathname/dirfd mutation. Add substitution tests at each operation boundary, durability/read-back checks and FD-close tests for success, failure, contention and recovery-required. Then run all exact-HEAD CI workflows. This is the next code slice.
2. **Preserve disabled destructive paths.** Do not enable component removal while ownership creation/adoption provenance is incomplete. Do not enable restore before staged no-follow extraction, transaction journal, rollback and recovery pass fault tests.
3. **Protect ambiguous states.** No cleanup of uncertain stage/backup/journal evidence. Recovery-required must remain operator-visible and retries must re-observe the current resource state.

#### P1 — complete user-visible resource workflows

1. **Client Whitelist full plan.** Define typed observations for every input and source identity, parse and bind exact bytes/digests, acquire a deterministic lock lease through source expansion and local artifact+provenance publication, then verify read-back. Represent Remnawave template synchronization as a separate outcome with explicit `PARTIAL` semantics and recovery/retry. Only after fault/concurrency coverage should the menu action migrate to dispatcher.
2. **Client protection lifecycle.** Separate enable, disable and reconcile; bind local artifact, subscription template and Panel/API effects to explicit resource outcomes. Do not conflate an artifact publication with successful Panel synchronization.
3. **Source updates.** Turn schedule/run/approve/rollback into resource-specific plans bound to provider identity, candidate digest and current state, with confirmation, revalidation, transaction and recovery.
4. **Ingress lifecycle acceptance.** Complete one specific supported path at a time (embedded HAProxy/MTProxyL/Xray/WEB first), preserving port ownership, PROXY sender/receiver compatibility, SNI precedence, certificates, service reload and rollback evidence. Do not claim external HAProxy parity until separately implemented and tested.
5. **Ownership integration.** Record identities and ownership on resource creation/adoption paths before considering a safe component removal workflow.

#### P2 — convergence after workflow safety

1. Make registry/catalog/dispatcher/CLI contracts converge with generated or mechanically checked route maps; keep the current allow-list fail-closed while this work proceeds.
2. Extract TUI state/visibility probes and policy from screen handlers, and implement the agreed task-oriented home navigation only after the backend action map is stable.
3. Migrate remaining mutations individually after their own complete plan/confirm/revalidate/apply/verify/recovery lifecycle passes acceptance. Do not move them merely to improve dispatcher percentages.
4. Finish configuration/state source-of-truth migration and remove obsolete readers/writers only after migration compatibility checks.

#### P3 — UX, efficiency and technical debt

1. Improve consistent result rendering, progress, help text and recovery instructions without hiding partial outcomes.
2. Consolidate duplicated route/menu metadata and improve test diagnostics/runner output.
3. Optimize only after measured evidence; avoid generic transaction engines where a narrow resource-specific implementation is easier to audit.

#### Separate disposable-VM and live acceptance gate

Repository CI must remain separate from deployment acceptance. Before a production rollout, run disposable-VM tests for Standard/Extended install, upgrade/idempotency, backup + restore + interrupted-restore recovery, HAProxy SNI/ACME/WEB service lifecycle, Xray/PROXY Protocol end-to-end and uninstall ownership boundaries. Then run live-but-nonproduction Panel/API tests, WARP/MASQUE egress, Remnawave template synchronization and a two-node Cascade A→B test with real VLESS/REALITY client traffic. Record the exact VM image, component versions, configs, logs and rollback outcome. No production VPS mutation is authorized by this roadmap.

No branch merge is implied by these gates. The PR remains Draft until the relevant repository and runtime acceptance criteria are independently satisfied.


## 46. GeoIP descriptor-relative transaction lifecycle — accepted and integrated (2026-12-17)

Exact source/test baseline: 762ad4eff77e848574586807f0e0071542355ddf.

PR #30 is closed/merged into feature/mtproxyl-haproxy-nginx-inspector. PR #18 remains open, Draft and mergeable.

GEOIP-01 / GEOIP-02 are complete:
- Both public entry points use one pinned GeoIPTransactionFS context and descriptor-relative lock for the entire transaction.
- Lock, target validation, plan/current-state reads, backups/stages, journal read/write, replacement, read-back, rollback, recovery and orphan cleanup are descriptor-relative.
- Legacy pathname transaction helper implementations were removed.
- Root/child directory substitution, target/lock substitution, FIFO/symlink/hard-link rejection, bounded FD listing, FD closure, lock contention, journal publication uncertainty, file/directory fsync failure, rollback/recovery retry and process interruption are covered.

Orphan scanning is limited to 4,096 enumerated names and 128 matching candidates per target directory. Only transaction-named, regular, effective-UID-owned, single-link, private files older than 24 hours are eligible.

Exact-HEAD validation:
- Push Fast/static + Integration/filesystem: PASS [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104).
- PR Fast/static + Integration/filesystem: PASS [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529).
- Migration/API fixtures: PASS [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

This closes the audited parent-component substitution gap for the active transaction under the documented filesystem threat model. Pinned descriptors do not defend against a hostile process with the same effective UID.

Scope remains private cache only: runtime_active=false, no registry/menu/dispatcher/CLI action, no Xray Resource Directory publication, no RemnaNode/Config Profile/Panel mutation and no service reload.

The updated weighted estimate is 52% (48–56% uncertainty range). The next task is WL-01, Client Whitelist all-input planning; GeoIP runtime activation remains a separate future workstream.


## 47. CI manifest metadata regression and correction — 2026-12-17

The documentation/manifest refresh at `0d428205b37b871e3d1f9123e79a1e9f105a2596` failed Fast/static because the new GeoIP test-manifest evidence value `local_filesystem_and_fault_injection` was not in `tests/validate-test-manifest.py::EVIDENCE_LEVELS`. Integration/filesystem and migration/API passed. The log identified the exact schema rejection; no source or GeoIP test failed.

Corrected only the manifest metadata in `88cfeb5715ee11b492db3ade0251b06ec45017bc` to the existing supported value `local_fixture_and_fault_injection`. The validator and tests were not weakened.

The corrected HEAD push shell, PR shell and migration/API workflows are pending/in progress at report time:
- Push: [49966563800](https://github.com/brusvv/server-deployment/actions/runs/49966563800).
- PR: [49966569682](https://github.com/brusvv/server-deployment/actions/runs/49966569682).
- Migration/API: [49966569554](https://github.com/brusvv/server-deployment/actions/runs/49966569554).

The previous accepted implementation HEAD `762ad4eff77e848574586807f0e0071542355ddf` remains fully green. Do not mark the corrected metadata HEAD accepted until its own exact-HEAD runs pass.


---

## Historical architecture checkpoint carried by PR #45 (superseded by section 50 below)


## 48. Current architecture checkpoint — 2026-12-21 (exact GitHub state)

This section supersedes the older static PR table and the earlier continuation
ordering where those items have since been completed. It does not rewrite
historical estimates or claim runtime acceptance that has not happened.

### Resolved source-level P0 items

- GeoIP descriptor-relative transaction migration is complete and integrated
  (see section 46). Both public apply and recovery hold one pinned
  `GeoIPTransactionFS` context and lock across observations, journal I/O,
  publication, rollback, recovery and bounded orphan cleanup. The earlier
  section 45 P0 item to finish GeoIP migration is historical. GeoIP remains a
  private cache backend with `runtime_active: false`; do not wire it into
  Xray/Panel or enable runtime use as part of this source-only acceptance.
- The self-uninstall canonical state-path deletion boundary is fixed and
  merged in PR #41. This proves source-level path bounds, not a live uninstall.
- Backup/Restore source hardening is merged in PR #32, but the operation's
  complete host-recovery scope is not proven. The CLI keeps Restore disabled;
  do not expose Apply/Recovery or enable the feature before separate
  disposable-VM hard-reset acceptance and a reviewed recovery threat model.
- Ownership remains a P0 safety gate. PR #35 is deliberately unmerged. The
  separate VM runner has 75 passing local adversarial tests and exact pinned
  source/harness provenance; VM-01…VM-08 are NOT RUN. Only a separate explicit
  user decision can authorize its disposable-VM execution.

### AUD-06 — dependency lock source milestone

PR #43 (`5f347151110b0028d9f98362ad23ac3efa3bd701`) hardens the OCI resolver
against duplicate JSON object keys at any nesting level. PR #44 final
docs-corrected HEAD `32c23b1854af05016c0a44ffa1554bca4bc3f96b` adds a common
producer for already-resolved immutable dependency records. It sorts and
validates OCI/Git/archive/APT entries, checks platform architecture
consistency, creates canonical bytes and publishes with create-only defaults
or SHA-256 compare-and-swap updates. Writers use a private flock, bounded
no-follow reads, mode-0600 staging, file and directory fsync, atomic same-
directory rename and read-back verification. A post-rename durability or
read-back ambiguity is reported as PUBLICATION_UNCERTAIN; published evidence
is preserved for reconciliation.

Exact-HEAD push and PR Fast/static + Integration/filesystem workflows pass for
both #43 and #44. This remains a source-only milestone, not complete
reproducibility: OCI resolution is still Docker Hub public-only/read-only;
no actual image digest was fabricated. APT snapshot/index acquisition,
dedicated Git/ref/archive/APT resolvers, Telemt pinning, subsequent eGamesAPI
self-update control, all Compose-variant lock production, pre-install gate,
digest-bound Compose rendering, post-install RepoDigest/package read-back and
installation-provenance/backup persistence remain open. No production Compose
file was modified.

### Active P1 order

1. **Client Whitelist acceptance and integration.** Review #36 WL-01..WL-04
   against all concurrency/fault/Panel outcome gates; #36 remains Draft.
   Preserve #39's unique post-sync `source-update-recovery-lock.py` tests.
   Do not merge candidate #38 (currently not mergeable) or promote #39 without
   an exact-base comparison and acceptance evidence.
2. **AUD-06 resolver-to-installer lifecycle.** Implement real immutable
   Git/archive/APT resolution and APT snapshots; produce complete lock bundles
   for every supported Compose variant; connect a read-only pre-install gate;
   only then design digest-bound Compose migration/rollback and post-install
   RepoDigest/package read-back. Keep #43/#44 Draft until separately reviewed.
3. **Backup/Restore acceptance.** Keep Restore Apply disabled. Build and
   adversarially validate the disposable-VM hard-reset matrix, including DB,
   volumes, Let's Encrypt and interrupted rollback. Repository tests are not
   VM acceptance.
4. **Ingress and Panel integrations.** Complete Nginx effective include
   inspection, HAProxy parse/reload and real SNI/ACME/WEB evidence, live
   disposable Panel API token and WARP mutation/recovery acceptance, plus
   proof of Node rollout after profile changes.
5. **eGamesAPI installation recovery.** Keep the unsafe re-entry gate;
   implement a phase-aware resume only with fault injection after Compose,
   database, Panel registration, Node creation and post-install hardening.
6. **Ownership completion.** Keep PR #35 separate and unmerged, preserve
   explicit adoption evidence, finish provenance integration for all creation
   paths, and run the pinned VM runner only after the separate user decision.

### P2 and P3 convergence

Do not start broad menu/dispatcher rewrites to improve coverage percentages.
Continue typed action contracts, CLI/TUI result convergence, task-oriented
navigation and configuration-source consolidation after each resource's
mutation/recovery lifecycle is accepted. Keep UI-001/UI-003 open until their
regression-pending status is cleared.

### Readiness accounting and acceptance boundary

The last weighted engineering estimate recorded in section 46 was 52% with
48–56% uncertainty. This checkpoint does not recompute the 12-direction
weighting; the new source milestones do not close integration or runtime
acceptance, so that historical percentage must not be presented as a fresh
2026-12-21 estimate. Potential readiness is likewise not recalculated here.
Use exact test evidence and acceptance gates rather than commit counts.

No disposable VM, production VPS, live Panel, real ingress traffic, full
Restore Apply, destructive uninstall or firewall mutation was performed.
The only permitted next runtime step is the separately authorized disposable
VM process after the specific runner and all static/fixture gates are accepted.


### Post-checkpoint PR #36 update — 2026-12-21

PR #36 is now at exact HEAD
`2795c095ce6ae061c79ef18a08bfc7325957887a`. Scheduled updater
configuration is re-read under the same admission flock used by Disable, with
a dedicated real-process race regression. Candidate filesystem, Fast/static
and Integration/filesystem push and PR workflows pass (runs 50726278629,
50726285016, 50726278624 and 50726285005). PR remains Draft/unmerged. This
does not satisfy combined Ownership/Whitelist reconciliation, Panel outcome
or disposable runtime acceptance.

### 48A. Post-checkpoint AUD-06 Compose gate — 2026-12-21

PR #46 is a Draft stacked on PR #44, exact HEAD `7c0a333ac05a1670e7b877b47e4e521640ff3307`. Push run 50747722960 and PR run 50747730287 both pass Fast/static and Integration/filesystem. It adds a read-only gate for already-rendered Compose JSON and a hardened lock reader. The gate checks canonical lock bytes, exact repository@sha256 OCI references for all rendered services, actual `/etc/os-release` + runtime CPU platform identity, and rejects mutable/unlisted references, build contexts, duplicate JSON object keys and explicit platform mismatch. It does not modify Compose, resolve upstream mutable tags, call Docker, or wire into install.sh.

AUD-06 remains OPEN/P1. Installer wiring is intentionally not attempted until the producer, immutable resolution of every selected component, all Compose-variant coverage and rollback semantics are independently accepted. Remaining work: actual OCI digests for every supported Compose variant; digest-bound rendering and rollback; APT repository snapshots/index hashes/exact versions; Git and release archive resolvers; Telemt pinning; later eGamesAPI self-update control; post-install RepoDigest/package read-back; and lock/provenance/backup persistence. PR #46 must not be merged separately from PR #44.

### 48B. PR #41 merge and self-uninstall boundary confirmation — 2026-12-21

PR #41 final head `1b7418f02d36f3a3b166b530f89df1595db2cf99` was merged as `9d94b3dfb820ef47e011e4508e7dc8cacfd12303`; the current integration branch is 226 commits ahead of that merge and 0 behind. Push/PR shell checks on the final PR head passed (50708984111, 50708988805). The self-removal path now restricts automatic deletion to canonical project/state roots, validates mount inventory and nested mounts, rechecks before removal, and requires interactive exact confirmation. This is source/CI evidence, not a live uninstall. Component removal remains disabled because exclusive resource ownership is not established.

PR #35 stays unmerged; VM-01…VM-08 remain NOT_RUN. PR #36 stays Draft pending its complete acceptance gates. PR #18 stays Draft. Restore Apply remains disabled. No production VPS or disposable VM was used.

### 48C. P0 self-uninstall bootstrap re-audit — PR #47 — 2026-12-21

After PR #41 was merged, adversarial review found an earlier bootstrap boundary: the self-removal entrypoint sourced `$ROOT_DIR/lib/common.sh` before root privilege and canonical path validation, while `SD_ROOT` could override the root. This permits untrusted shell code to execute in a privileged invocation before later refusal. Draft PR #47 (`fix/p0-uninstall-bootstrap-boundary`) fixes this by checking EUID and the exact canonical root before source, rejecting symlinked bootstrap path components, and checking required bootstrap objects. PTY regression tests prove an attacker-controlled helper under an untrusted SD_ROOT and one reached through a canonical-root symlink are not sourced and no rm side effect occurs.

Exact head `502713356d1c3c241a19fc40997d4e4d7c4dac7c`; push run 50748907564 and PR run 50748917226 both pass Fast/static and Integration/filesystem. PR #47 remains Draft/unmerged, so the integration branch still carries the pre-fix state until a separately approved integration decision. No live uninstall was performed.

### 48D. Client Whitelist lock graph review — 2026-12-21

Source inspection of PR #36 confirms candidate apply holds the shared sorted resource-lock lease while checking/publishing the artifact pair, exits that lease, then enters the lifecycle Panel synchronization path, which takes its lifecycle lock separately. Source auto-update promotion uses the same canonical ordered resource lock names; Panel sync runs after leaving the promotion lock scope. No nested acquisition of the same lifecycle lock was identified in these code paths. This is source-level lock-order evidence, not concurrent live Panel or runtime acceptance.

### 48E. Backup fixture CI accepted; P0 follow-up CI portability correction — 2026-12-21

PR #48 exact HEAD `24b80ee3847194a3c3fb83cb832e5c67139e750c` is green on push 50750677066 and PR 50750683938 (Fast/static and Integration/filesystem). It registers/runs the seven existing Restore transaction fixture suites. They only use temporary fixture filesystems; no public Restore Apply wiring or runtime acceptance was added. Restore remains disabled under the controlling ADR.

PR #47 progressed to `64ee7c390ca7e00e96ef78ae932dbdcaff21b5ba`. The prior Integration failure was caused by a portable-path assumption in the guard rejecting Ubuntu 26.04's system-managed `/usr/bin/stat` symlink, before exercising the untrusted SD_ROOT regression. The guard now accepts the executable system-managed absolute stat path; project bootstrap objects remain checked for root ownership, safe modes and link count. Push run 50751483960 is pending; exact-head full CI is not yet confirmed. PR #47 remains Draft/unmerged and the integration P0 remains open.

### 48F. P0 uninstall bootstrap latest exact-head acceptance — 2026-12-21

PR #47 exact HEAD `c5636c488a534a891edb81c93466977256f01c30` passed push 50751712913 and PR 50751718257, both with Fast/static and Integration/filesystem jobs successful. The integration log confirms the destructive uninstall PTY suite passed. The fixture adapts safely to hosted runners whose `/opt` is not root-owned: it verifies fail-closed refusal and does not create or mutate an installation under `/opt`. PR #47 remains Draft/unmerged; the integration branch therefore still carries the earlier bootstrap trust defect until a separate merge decision. No live uninstall, VM or VPS was performed.

PR #48 remains exact HEAD `24b80ee3847194a3c3fb83cb832e5c67139e750c` with push/PR Fast/static and Integration/filesystem PASS. Seven Restore transaction fixtures now run in CI; public Restore remains disabled and no runtime VM acceptance is implied.

The prior subsection that identified `/usr/bin/stat` portability and a pending run was an intermediate checkpoint; this section supersedes it.

## 49. Branch consolidation and post-consolidation execution order — 2026-12-21

The authoritative two-part plan is `docs/07_repository_audit/BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md`. It defines the serial merge order, stacked #44 → #46 dependency, blocked #35/#36 workstreams, candidate #38/#39 disposition, safe branch deletion conditions, and the post-consolidation P0/P1/P2 roadmap sequence.

The branch-cleanup target is one canonical integration branch plus only the two explicitly blocked long-lived streams (Ownership #35 and Client Whitelist #36). This is not permission to bypass their acceptance restrictions. All other topic branches are to be merged or closed only after unique-commit accounting.

The implementation order is: integration/documentation baseline; P0 uninstall/Ownership; AUD-06 reproducibility; Client Whitelist/Protection; routing control plane and source updates; ingress/network lifecycle; Backup/Restore Apply; Remnawave API/installer recovery; CLI/TUI convergence; finally disposable-VM and release acceptance.

No merge or branch deletion is performed by this planning document. Revalidate exact base/head SHAs and required CI immediately before each merge.


## 50. Current architecture checkpoint — 2026-12-21 (authoritative)

Canonical branch is feature/mtproxyl-haproxy-nginx-inspector at 965f1ac85db5618b41597a2e427c2531779d9e7a. The PR #45 section above is retained as a historical planning checkpoint; its old PR states and SHAs are superseded by the branch consolidation execution record.

### Source-level P0

- P0 uninstall bootstrap boundary is merged via PR #47 and passed exact-source and canonical post-merge Fast/static + Integration/filesystem CI.
- Component removal remains fail-closed pending proven Ownership provenance; PR #35 remains unmerged.
- Restore Apply remains disabled pending transaction and disposable-VM acceptance. Existing fixture CI is not runtime acceptance.

### AUD-06 dependency reproducibility

Merged/CI-green milestones:
- OCI duplicate JSON key hardening (#43).
- Common dependency lock producer reconciled and merged as #50, preserving #43 and #48 overlap.
- Read-only Source Intelligence quality layer (#51), preserving existing manifest coverage.
- Read-only Compose dependency lock gate (#52), preserving the full canonical test manifest.
- eGamesAPI and transitive Backup/Restore source pins (#53), including a strict pre-execution helper self-update rewrite.

AUD-06 remains OPEN/P1. The producer assembles already resolved immutable inputs; it is not a full resolver. The Compose gate is not yet wired into installer apply. Remaining work includes all Compose variant image digest resolution and rendering, APT snapshots, Git/archive resolver coverage, Telemt immutable artifact pinning, installer admission/wiring and post-install RepoDigest/package provenance read-back. Source Intelligence is read-only and does not fetch or activate routing feeds.

### Remaining workstream order

1. Ownership lifecycle runner and code acceptance — static/fixture work only until the separate disposable-VM authorization.
2. Client Whitelist + Ownership joint reconciliation — keep #36 open and candidate #38/#39 isolated; preserve all nine joint acceptance scenarios.
3. Routing sources and protection lifecycle — provenance, immutable source inputs, preview/apply, uncertain recovery, and source selection among v2fly/RoscomVPN/custom repository.
4. MTProxyL / HAProxy / Nginx ingress convergence — installer/CLI/runtime contracts, read-only health and fixture testing.
5. Backup/Restore transactional apply — descriptor-relative staging, inode CAS, durable independent journal, fault injection, rollback and disposable-VM hard-reset.
6. Remnawave API/installer recovery — token provisioning, consumer assertions, unattended CI and restart-safe recovery.
7. CLI/TUI convergence — shared action registry and typed ActionPlan/ActionResult after the underlying writer lifecycles are accepted.
8. Final release readiness — exact-head full CI, adversarial P0/P1/P2 audit, VM acceptance when separately authorized, rollback and release checklist.

Do not mark an item DONE based only on code presence or green CI. Keep IMPLEMENTED, TESTED, CI_GREEN, RUNTIME_ACCEPTED and RELEASE_READY distinct.


---

## 51. Live GitHub checkpoint after PR #54 — 2026-12-21

Canonical Integration is now
\`feature/mtproxyl-haproxy-nginx-inspector\` at
\`12f64cd5d010eb76abe4e7032ff0f65684924850\`. PR #54's post-merge
Fast/static and Integration/filesystem jobs both passed (run
\`50859876728\`). There are 28 remote branches and eight open PRs.

- #35 Ownership is OPEN and diverged (276 ahead / 58 behind; merge base
  \`f86896a2bec9b007b677082a3578b5ee781ccdf5\`). Its current runbook-only
  head \`ebddce124cd4c9b087fa774b13ce299069e91086\` passes push Fast/static
  and Integration/filesystem (run \`50860334637\`). This does not satisfy VM
  acceptance. VM-01…VM-08 remain NOT RUN; do not merge #35.
- #36 remains OPEN / Draft. #38/#39 remain candidate-only; all nine joint
  Ownership + Whitelist tests are BLOCKED / NOT RUN.
- PR #45 and #34 are closed/merged through PR #54. Preserve their history.
- Fourteen old integration/source/docs refs were re-compared to canonical:
  each is 0 ahead and changes 0 files. Branch deletion is not exposed by the
  connected tool set; safe candidates and behind counts are in the execution
  plan.

The current Client Whitelist gate and exact nine test descriptions are
recorded in \`CLIENT_WHITELIST_CONSOLIDATION_STATUS_2026-12-21.md\`.

Continue with static Ownership review, Client Whitelist reconciliation planning
only, then the remaining AUD-06, routing, ingress, Backup/Restore, API/installer
and dispatcher roadmap slices. Production VPS and live systemd operations
remain prohibited. Disposable-VM testing requires separate explicit
authorization. Restore Apply stays DISABLED / NOT ACCEPTED.


---

## 52. Agent 0 live checkpoint — post-cleanup and stacked WL fixes — 2026-12-22

### Current repository state

Canonical Integration remains
`feature/mtproxyl-haproxy-nginx-inspector` at
`48d59b01c1640e86852a7fdb495a927ea38b38b5`. Current GitHub inventory:
**15 remote branches, 9 open PRs** (#15, #35, #36, #38, #39, #56, #57, #58,
#59). Three previously approved cleanup refs
(`feature/mtproxyl-runtime-inspector`,
`feature/sni-cutover-manager-design`,
`integration/ownership-client-whitelist-reconciliation-2026-12-21`)
are now deleted; each branch GET returned 404.

### New review/CI state

- #57 sidecar/provenance correction: Push and PR Fast/static +
  Integration/filesystem CI passed on `4cc4081e2472b3c632f07a77be5e74a2334bef39`.
- #58 recovery lock release/post-sync CAS: same four workflow jobs passed on
  `11a9f90f309f01214a23a9317ae0f0665a71a6f7`. A P2 post-unlock journal
  checkpoint comparison finding was fixed by snapshotting and comparing exact
  phase and baseline field presence/value; the review thread is resolved.
- #59 Config Profile nested inbounds: CI passed on
  `8069db29dc927d0d36fbe2c755460eac2464a1dc`, but a P2 review finding remains:
  preserve the distinct top-level `inbounds` metadata array in the fixture
  and validate it separately from `config.inbounds`. Fix and rerun.
- #56 documentation-only consolidation PR passed Push and PR Fast/static +
  Integration/filesystem at its previous head; the current refresh requires
  exact-head CI.

### Next priorities

1. Fix and retest #59 P2 fixture.
2. Fresh independent review of #57/#58, then deliberate stack integration
   into #36 and all nine joint acceptance scenarios on one exact head.
3. Canonical-based functional reconciliation of #15; retain all nftables
   legacy restore, live identity revalidation and Extended+ journal findings.
4. Continue #35 offline acceptance; VM-01…VM-08 not run without separate
   disposable-VM approval.
5. Complete AUD-06 OCI/Git/archive/APT resolver, all Compose variants,
   installer gate and post-install provenance read-back.
6. Fix Remnawave shared-token consumer validation/repeat setup safely.
7. Continue Backup/Restore hardening; Restore Apply stays disabled.
8. Review migration, WARP and Client Whitelist all-input unique branches.
9. Keep GEOIP-01/02 marked complete; runtime activation remains off.

No production VPS, live Panel, live systemd, live firewall, Docker deployment,
Restore Apply or disposable-VM test was performed.

---

## 53. Live Agent 0 checkpoint — focused P0 remediation and review — 2026-12-22

### Canonical and repository inventory

Canonical Integration remains
feature/mtproxyl-haproxy-nginx-inspector at
48d59b01c1640e86852a7fdb495a927ea38b38b5.

Current repository inventory: **18 remote branches and 12 open PRs**.
The original canonical and workstream heads remain unchanged. Three focused
draft remediation PRs were added:
- #60 Extended+ journal descriptor-relative storage, based on #15.
- #61 Ownership trusted-launcher runbook clean-check, based on #35.
- #62 nftables Disable immediate table revalidation, based on #15.

No merge or branch deletion was performed.

### Accepted source-level slices

**Extended+ journal — PR #60**
- Exact HEAD: 17560f89a9a098969d09d7a650c55f4370eba96c.
- Changed files: lib/routing/extended_plus_journal.py and
  tests/extended-plus-journal.py.
- Parent directories are traversed via pinned directory FDs with O_NOFOLLOW;
  owner/type/link-count/mode are checked for directory, lock, journal and
  staging objects.
- Reads use stable file descriptors and verify named-entry identity.
  Writes use an inode+content revision check before descriptor-relative
  publication, exact-byte read-back and directory fsync.
- Exact Push and PR Fast/static + Integration/filesystem jobs passed.
  Codex re-review of this exact HEAD completed with no findings; the P1
  rename/ctime review thread is RESOLVED.
- PR #60 remains Draft and stacked on #15. This is source/fixture acceptance,
  not a live runtime acceptance.

**Ownership trusted launcher — PR #61**
- Exact HEAD: 39852dd5596cfbe0280d3950ebb8077550cb88aa.
- Changed files: docs/05_quality/OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md
  and tests/ownership-vm-runner-tests.py.
- Runbook uses set -euo pipefail, checks a completely clean checkout
  including untracked files, verifies exact harness commit/tree and
  byte-compares the launcher against the pinned Git object before root-owned
  installation.
- A Fast/static source-contract test checks that all trust assertions precede
  sudo install.
- Push workflow passed. Pull Request workflow attempt 2 passed both jobs;
  the first Integration attempt hit a 10-second deadline in unchanged
  tests/install-cli-i18n.py and passed on retry. Codex review of this exact
  HEAD completed with no findings; the source #35 P2 thread is RESOLVED.
- VM-01…VM-08 remain NOT RUN. This does not constitute disposable-VM or
  systemd acceptance.

**nftables Disable — PR #62**
- Exact HEAD: 5ccc71200250eb87738b3e4742145469eb0139a5.
- Changed files: lib/routing/nft_guard.py and tests/nft-guard.py.
- After the recovery snapshot is created, Disable re-reads current state
  immediately before deleting the live table and requires exact table text,
  existence and owned identity to match the original snapshot.
- A fake-nft regression substitutes an external same-name table after backup
  creation and verifies no delete table command is issued.
- Exact Push and PR Fast/static + Integration/filesystem jobs passed.
  Independent Codex review remains in progress; keep #62 Draft until it
  completes and any findings are resolved.

### Other review and integration state

- #57/#58 current exact heads passed all four Push/PR jobs; fresh Codex
  reviews have no findings. #58's journal checkpoint P2 thread remains
  resolved. Do not merge the stack until it is safely integrated into #36 and
  all nine joint acceptance scenarios pass on one exact HEAD.
- #59 current exact head passed all four Push/PR jobs. Top-level metadata
  inbounds and nested raw config.inbounds are preserved and tested
  independently; fresh Codex review has no findings and the P2 thread is
  resolved. #59 is a #15 follow-up, not part of the Client Whitelist stack.
- #15 remains 285 ahead / 27 behind its current base branch, with 53 changed
  files and the previously recorded 15/5/33 blob classification. No
  wholesale merge, copy or rebase is permitted.
- #35 remains OPEN and mergeable=false. Its launcher runbook P2 is resolved
  by #61; VM-01…VM-08 remain NOT RUN.
- #56 is being updated with this checkpoint. The new documentation HEAD
  requires fresh exact-head CI.

### Remaining P0/P1 and safety gates

1. Complete #62 independent review.
2. Strictly support legacy RU Guard Disable → Restore only for a validated,
   narrowly recognized legacy state; do not accept arbitrary backup content
   or legacy hook scripts.
3. Continue #15 functional, file-by-file reconciliation on a new branch
   based on current canonical Integration.
4. Integrate #57 → #58 into #36 deliberately; all nine joint acceptance
   scenarios remain BLOCKED / NOT RUN.
5. AUD-06 remains OPEN/P1: complete OCI/Git/archive/APT snapshots and hashes,
   Telemt immutable pinning, digest-bound Compose rendering/rollback and
   post-install RepoDigest/package provenance read-back.
6. Remnawave API remains OPEN/P1: shared-token consumer validation,
   corruption/repeat-setup behavior, unattended CI prompts, diagnostic
   preservation and fail-closed token handling.
7. Restore Apply remains DISABLED / NOT ACCEPTED pending expected-inode CAS,
   durable independent journal, descriptor-relative staging/apply, rollback
   proof, fault injection and disposable-VM hard-reset acceptance.
8. GEOIP-01/02 remain COMPLETE and integrated; GeoIP runtime activation stays
   runtime_active=false.

No production VPS, live Panel, live systemd, live firewall/nftables, Docker
deployment, Restore Apply or disposable-VM test was performed.
---
## 54. Live checkpoint — Remnawave token and legacy nftables safety — 2026-12-22

### Remnawave shared token fail-closed — PR #63

- Branch: fix/remnawave-token-reprovision-fail-closed-2026-12-22
- Exact HEAD: 252e7bdaf4cb288dcf60705a3107ced41304ce6e
- Files: lib/remnawave_api.py, tests/remnawave-api.py
- Exact Push run 50915959949: Fast/static and Integration/filesystem PASS.
- Exact PR run 50915972445: Fast/static and Integration/filesystem PASS.
- Fresh Codex review exact HEAD: completed with no findings.
- Corrupt state and invalid shared scope metadata now preserve errors; saved
  legacy consumer tokens are validated against their own contract; an
  auth-rejected saved token requires explicit interactive replacement
  approval. Non-TTY/declined replacement cannot mint a new token.
- PR remains Draft/unmerged. All Panel API tests use fixtures.

### Legacy RU Guard Disable / Restore boundary — PR #64

- Branch: fix/nftables-legacy-disable-restore-preflight-2026-12-22
- Exact HEAD: c3075c4901d0f871ae8718e8a3660986d4f48dad
- Files: lib/routing/nft_guard.py, tests/nft-guard.py
- Exact Push run 50916666474: Fast/static and Integration/filesystem PASS.
- Exact PR run 50916674082: Fast/static and Integration/filesystem PASS.
- Fresh Codex review is still running.
- Before a disable backup is created or any state is removed, the current
  implementation validates that all captured state is fully restorable:
  current ownership markers, one-table syntax, live/rules byte equality,
  and exact current managed hook template.
- Legacy states recognized by the old ownership heuristic but lacking the
  current restore contract are rejected without backup or mutation. This
  closes the immediate destructive path but is not full backwards-compatible
  legacy restore support.
- PR remains Draft/unmerged. No live nftables or systemd operations.

### Routing Protection reconciliation

The exact #15 diff is 53 paths from merge-base 40c4adbd... to
a8160a6c...: 15 new, 5 modified with base blob equal to canonical, and 33
modified divergent from canonical. Compare this merge-base result rather than
the current base-tip-to-head tree delta. Do not merge/copy #15 wholesale.

#62's table-handle deletion fix and #60's descriptor-journal fix are reviewed
source slices only; both remain unmerged. Continue the legacy lifecycle
review and canonical file-by-file reconciliation before release gates.

### Acceptance state

- Ownership VM-01…VM-08: NOT RUN.
- Joint Ownership + Client Whitelist scenarios: 9/9 BLOCKED / NOT RUN.
- Restore Apply: DISABLED / NOT ACCEPTED.
- GeoIP: COMPLETE as private cache only; runtime activation remains false.
- No production VPS, live Panel, live systemd, live firewall/nftables or
  Docker deploy was performed.

## Review and branch-cleanup correction — 2026-12-22

- PR #64's earlier P1 hook-fixture finding was attached to intermediate
  commit ba0baf8..., before the fixture correction in current head c3075c4....
  Exact current source shows both fixtures include the old recognizer markers;
  exact Push/PR CI passed and the stale thread is resolved. A fresh Codex
  review of current c3075c4... remains RUNNING, so #64 stays Draft.
- PR #56 head f5fb64a... passed both Push and PR Fast/static plus
  Integration/filesystem jobs. This addendum creates a new docs head and
  requires another exact-head CI run.
- Branch audit found no safe deletions: feature/client-whitelist-all-input-plan,
  feature/remnawave-user-migration and fix/warp-local-panel-api each retain
  unique commits/paths; main is preserved. Keep all current 20 refs until
  their feature/dependency audit is complete.

## 55. Canonical update — shared API token fail-closed merged — 2026-12-22

- PR #63 merged to canonical Integration.
- Canonical head: b8ea4fa6a8d3f5a900544016636f1d81529536ad.
- Merge commit: same SHA.
- Exact pre-merge Push/PR workflows passed all four jobs; fresh independent
  review had no findings and no unresolved threads.
- Shared token provisioning now fails closed on malformed state/scope
  metadata and requires explicit interactive approval before replacing a
  Panel-rejected saved token.
- No live Panel calls; all API acceptance remained fixture-based.

### Current Routing Protection follow-up

- PR #64 exact HEAD be599b3659d0c96febc758ced0a935d660c0c69b.
- Push and Pull Request workflows both passed Fast/static and
  Integration/filesystem.
- Numeric nft priority normalization is implemented consistently for state
  capture, rollback/restore comparisons, post-apply read-back and the
  generated persistent hook (nft -s -y list table).
- FakeNft models both symbolic filter and numeric 0; regression confirms the
  managed state text matches the rendered rules file.
- A fresh independent review of be599b3... is pending; keep #64 Draft.
- The legacy compatibility preflight remains fail-closed for snapshots that
  cannot be restored by the current strict validator. This is not a claim of
  full historical legacy restore support.


## 56. Canonical integration refresh — 2026-12-23

### Exact branch and validation

- Canonical Integration:
  `feature/mtproxyl-haproxy-nginx-inspector`.
- Exact HEAD: `fd20e82d9c4c3113288413d65ba59bbdc16f8645`, merge of PR #69.
- Exact Push CI [51198568238](https://github.com/brusvv/server-deployment/actions/runs/51198568238):
  Fast/static and Integration/filesystem jobs both SUCCESS on the exact HEAD.
- Do not inherit this result to a later SHA. A docs-only follow-up will require
  its own exact-head checks.

### Integrated changes accepted on the canonical branch

- #47 — privileged uninstall bootstrap trust boundary.
- #63 — Remnawave shared API token validation/replacement fail-closed behavior.
- #67 — descriptor-relative Extended+ execution journal with explicit
  interrupted-run / uncertain-component `RECOVERY_REQUIRED` behavior.
- #68 — transactional nftables Guard Disable/Restore, conflict-preserving
  recovery and exact owned-table checks.
- #69 — read-only UUID-bound Config Profile readiness and manual installer
  hand-off; `MANUAL_REQUIRED` is not converted to PASS.

The #68 Restore path concerns only the nftables Guard. It does not enable the
repository-wide Backup/Restore Apply path. Older nftables snapshots that do
not satisfy the strict current restore contract remain fail-closed.

### Integration inventory and open work

At this exact HEAD the management registry has 34 actions (29 read-only,
5 mutating; 25 with CLI entrypoints). The menu catalog has 64 rows, 60
distinct action IDs, 34 shared-dispatcher rows and 30 legacy-direct rows.
There are still 37 mutating menu rows and one destructive row; the catalog
does not yet replace the handwritten Bash dispatcher or the full UI graph.

Four PRs are currently open: #70, #71, #35 and #36. The most material
candidate work is deliberately not included in the integrated readiness:

- #70 (`244ef4f3b9eb1a0c3460528976e94526c10975a8`) consolidates Ownership,
  Client Whitelist and Extended+ lifecycle changes across 63 changed paths
  with no deleted paths. Push/PR shell checks and the Client Whitelist
  candidate workflow passed; exact-head Codex re-review reported no major
  issues. It remains Draft. Ownership VM-01…VM-08 and joint disposable-host
  acceptance are NOT_RUN; do not merge or mark Ready before those gates.
- #71 (`2a3481065c23b5e05776dbd49d2dc7f4724233fc`) adds GHCR support to the
  OCI resolver. Its exact Push and PR shell workflows passed. It remains
  Draft and is only the first AUD-06 slice. Its PR description still quotes
  an older HEAD (`6cb16c7...`), which must be reconciled before approval.

PR #15 is closed without merge after a 53-path source audit; no additional
behavior is required for the current integration. The old aggregate all-stage
`--check` proposal remains deferred. PR #35 and #36 remain open as source
references for #70. No branch deletion was performed.

### Updated integrated readiness

The 12-direction weighted model now gives **53.88%, rounded to 54%**
(uncertainty 51–57%). This is a small, evidence-based increase from 52% for
the integrated journal, nftables Guard recovery, Config Profile readiness,
shared-token fail-closed behavior and bootstrap trust-boundary changes.
Draft PRs #70 and #71 are reported separately and do not increase this score.

| Direction | Weight | Readiness |
|---|---:|---:|
| Architecture and layer boundaries | 10% | 56% |
| Shared contracts and models | 8% | 68% |
| Configuration and state management | 10% | 40% |
| Management UI/CLI convergence | 10% | 57% |
| Read-only layer | 6% | 96% |
| Mutating lifecycle | 12% | 47% |
| Transactions and recovery | 12% | 68% |
| Routing control plane | 10% | 46% |
| Ingress and integrations | 8% | 46% |
| Ownership and security | 5% | 47% |
| Backup and Restore | 4% | 55% |
| Runtime acceptance | 5% | 15% |
| **Total** | **100%** | **53.88% ≈ 54%** |

### Immediate execution order

1. Correct PR #71's stale evidence HEAD and complete exact-head independent
   review; then continue AUD-06 with immutable Git/archive/APT resolution,
   digest-bound Compose admission/render/rollback, Telemt pinning and
   post-install provenance read-back.
2. Continue #70 offline review/fixtures without promoting it. The separate
   VM gate is still closed; preserve #35/#36 and do not delete their branches.
3. Maintain strict nftables Restore validation; only add narrowly recognized
   legacy compatibility with explicit fixtures and fault injection.
4. Keep repository Backup/Restore Apply disabled until its journal, CAS,
   staging, rollback and disposable-VM hard-reset requirements pass.
5. Continue config source-of-truth and TUI/CLI convergence in small,
   independently tested batches.
6. Keep VM/VPS/Panel/Node/firewall/traffic acceptance separate from CI and
   require explicit authorization for any disposable or production runtime.

No production VPS, live Panel, live Node, live systemd, firewall/nftables
apply, Docker deploy, disposable VM or real traffic acceptance is claimed.


## 56A. Superseding PR #71 live update — 2026-12-23

PR #71 advanced to exact HEAD
`49deb010201d8621be9fda0823ed1124aa31fca4` after the preceding checkpoint.
It now contains more than the first GHCR resolver slice:

- GHCR OCI manifest/index/config and digest verification.
- `lib/egamesapi-digest-admission.py`, which checks the pinned eGamesAPI
  commit/tree and six pinned upstream blobs, resolves seven OCI images and
  publishes a private dependency lock.
- Installer integration that runs the digest admission before upstream
  eGamesAPI execution and fails closed if admission/lock publication fails.
- Six Compose `up` call sites across four source files are wrapped. The
  wrapper renders JSON once, admits those exact bytes against the dependency
  lock and deploys the same rendered JSON file.
- Seven new behavioral tests for digest admission plus the GHCR resolver
  regression.

Exact current-head Push run
[51201184031](https://github.com/brusvv/server-deployment/actions/runs/51201184031) and PR run
[51201193788](https://github.com/brusvv/server-deployment/actions/runs/51201193788) were
IN_PROGRESS when checked. Previous green results for `2a348106...` do not
validate `49deb010...`. PR description is stale: it still cites
`6cb16c7...` and omits the eGamesAPI digest-admission work. Update its scope
and exact SHA, then request independent review of `49deb010...`.

PR #71 metadata still records base `fd20e82...`, while canonical Integration
is `9ec0e4f...`; compare reports 7 commits ahead / 1 behind, with the
behind commit being the report-only canonical docs update. No base rewrite
or merge was performed. Remaining AUD-06 work includes Telemt pinning,
remaining Git/archive/APT acquisition paths, post-install RepoDigest/package
provenance read-back and separate runtime acceptance.

This candidate remains OPEN / Draft and is not counted in the canonical
54% integrated readiness estimate. The existing next priorities remain
unchanged; update the next checkpoint to the newest PR head before acting.


## 56B. PR #71 exact-head failure analysis — 2026-12-23

Canonical Integration remains at
`6366827176acaff2c049bec2051c46e5bad844c0`; exact Push run
[51201558334](https://github.com/brusvv/server-deployment/actions/runs/51201558334) passed both
Fast/static and Integration/filesystem jobs on that SHA.

PR #71 current HEAD is
`dc60b6e97b7f4f60ce6a9fcd9a5c8612627584dc`, parent
`49deb010201d8621be9fda0823ed1124aa31fca4`. Its latest Push run
[51201598573](https://github.com/brusvv/server-deployment/actions/runs/51201598573) and PR run
[51201608511](https://github.com/brusvv/server-deployment/actions/runs/51201608511) both failed
both suites.

The manifest-only follow-up correctly changed the evidence level to the
existing allowed value `local_fixture_and_fault_injection`, but two test
defects remain:

1. Fast/static: `tests/egamesapi-digest-admission.py:256` calls
   `self.assertRaisesRegex` on a plain class that is driven by a custom
   method-discovery runner, yielding AttributeError. Replace it with an
   assertion compatible with the custom runner or consistently use
   `unittest.TestCase`.
2. Integration/filesystem: `tests/egamesapi-tty-handoff.py::prepare()` does
   not stage new mandatory `dependency_lock_gate.py` and
   `egamesapi-digest-admission.py` helper files in the temporary `SD_ROOT`.
   The production module's fail-closed prerequisite check correctly stops
   before upstream work. Add the helpers to the fixture and test missing-file
   refusal, keeping any execution and dependency-lock path isolated; no
   `/var/lib` write, live registry or real Docker operation is acceptable.

PR #71 description remains stale (old `6cb16c7...` head and incomplete scope).
Compare from canonical `6366827...` to candidate `dc60b6e...` is 8 ahead /
2 behind, both behind commits being canonical report-only commits. Keep it
Draft, repair the two fixture/test problems, run all focused tests, and
require fresh exact-head Push and PR suites before review/merge consideration.
The integrated readiness remains 54%; PR #71 is not counted.

Do not weaken the test-manifest validator, remove the fail-closed helper
checks, skip the integration test, or count prior green results from older
PR heads. Do not merge, rebase or force-push this candidate during the fixes.


## 56C. PR #71 latest exact-head update — 2026-12-23

Canonical Integration remains `e2c5b273b9e70ee5b808a21933c547e8e8c06885`;
exact Push run [51202229047](https://github.com/brusvv/server-deployment/actions/runs/51202229047)
passed Fast/static and Integration/filesystem.

PR #71 current head is
`8960e76e072e05db18449a4c3b4c0b3c88046088`, parent
`e959af7b67fead0ea11abfbdb7cd3a411f415431`. Exact Push run
[51202641278](https://github.com/brusvv/server-deployment/actions/runs/51202641278) and PR run
[51202649458](https://github.com/brusvv/server-deployment/actions/runs/51202649458) were still
running at the time of this checkpoint.

Recent failure history:
- `49deb010...`: manifest enum and missing PTY helper fixtures.
- `dc60b6e...`: evidence enum corrected, but test harness and fixture still
  failed.
- `b9a87bcc...`: adopted `unittest.TestCase` and added PTY helper stubs;
  tests then exposed a scratch cleanup assertion and a mismatched fixture lock
  path.
- `e959af7...`: added Compose scratch cleanup, but exact Push and PR runs
  [51202278417](https://github.com/brusvv/server-deployment/actions/runs/51202278417) and
  [51202290071](https://github.com/brusvv/server-deployment/actions/runs/51202290071) failed.
  Fast/static reported a Python SyntaxError at the generated cleanup block;
  Integration still reported an unpublished fake dependency lock.
- `8960e76...`: adjusts cleanup generation and makes fake lock creation use
  the configured fixture path. Exact-head status remains pending/in progress.

Before promoting #71, verify literal Bash parameter expansion in the Python
f-string-generated wrapper, execute `bash -n` on the generated function,
test cleanup on success/failure, and rerun both focused eGamesAPI tests.
Require Push + PR Fast/static and Integration/filesystem PASS on the same
exact SHA. The PR description still cites stale head `6cb16c7...` and omits
digest admission; update it only after the new exact head is green, then
request independent review. Keep it Draft and exclude it from the 54%
integrated readiness estimate until accepted and merged.

PR #70 and VM-01…VM-08 gates remain unchanged. No production or disposable
runtime work is authorized or claimed.


## 56D. PR #71 latest candidate update — 2026-12-23

Canonical Integration remains `838117fe74a99c4d139f6d9de3dd15f64c0fc956`;
exact Push run [51202945798](https://github.com/brusvv/server-deployment/actions/runs/51202945798)
passed both regression jobs.

PR #71 current head is
`9b30300eda679a86adc24735f9627a7a816e7369`, parent
`ddc1346fb014aa13cfa2f60b5018a371c630af3f`. Push
[51203300436](https://github.com/brusvv/server-deployment/actions/runs/51203300436) and PR
[51203311405](https://github.com/brusvv/server-deployment/actions/runs/51203311405) were
IN_PROGRESS when checked. No success is recorded for this head.

This candidate includes GHCR resolution, pinned eGamesAPI source/blob
verification, seven immutable OCI image resolutions, a private dependency
lock and a Compose admission wrapper that validates and deploys the same
rendered JSON. Commit `9b30300...` adds deterministic lock creation time,
same-input lock reuse coverage and the missing fixture shell files required
by the production validation list.

Previous head `8960e76...` failed because the generated f-string cleanup
block raised Python SyntaxError and the PTY fixture lacked
`src/nginx/install_panel.sh`. Commit `ddc1346...` still failed both runs
with the same cleanup SyntaxError and missing fixture file. The latest
`9b30300...` must prove both defects are resolved on exact-head CI.

Review the new f-string rendering under the CI Python version; assert the
generated Bash contains correct literal parameter expansions and passes
`bash -n`. Run isolated digest-admission and PTY tests, assert complete
pinned fixture coverage and temporary-root-only artifacts, then require
Push and PR Fast/static + Integration/filesystem PASS on the same SHA.
Update PR description and request independent review only after green CI.
PR #71 remains Draft and contributes nothing to integrated readiness until
accepted/merged; integrated readiness remains 54%.

PR #70 remains Draft with VM-01…VM-08 and joint disposable-host gates
outstanding. No production or disposable runtime work is claimed.


## 56E. PR #71 current blocker — exact head 4a1d8f5 — 2026-12-23

Canonical Integration HEAD `3ed74b79aae11273a8129b8ffdba53954eb274d9`
passed exact Push run
[51203597160](https://github.com/brusvv/server-deployment/actions/runs/51203597160) in both
Fast/static and Integration/filesystem.

PR #71 current HEAD is
`4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`. Exact PR run
[51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100) completed
with Integration/filesystem SUCCESS and Fast/static FAILURE. Push run
[51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841) had
Fast/static FAILURE and Integration/filesystem still IN_PROGRESS at the
latest check.

The latest commit replaces the f-string generated cleanup handler with a
literal Bash trap; the PR integration suite now passes the pinned PTY
fixture. The remaining fast failure is
`tests/egamesapi-digest-admission.py::test_patches_all_immutable_images_and_all_compose_up_calls`:
`src/nginx/install_panel_node.sh still contains a mutable tagged Compose
image` after patching.

Inspect the pinned eGamesAPI source anchors for all supported Compose files
and TinyAuth against the fixture, exact image resolver output and expected
occurrence counts. Do not weaken the post-patch mutable-tag rejection. Test
every source occurrence and make the transaction fail before publication
when any expected image anchor is missing or remains mutable. Then rerun the
focused tests, both full suites and fresh exact-head Push + PR CI.

PR #71 description remains stale (old `6cb16c7...` SHA and GHCR-only scope).
Update the body and request independent review only after exact-head CI is
green. Keep it Draft and exclude it from the integrated 54% score until
accepted/merged. PR #70 remains Draft with VM acceptance outstanding.


## 56F. PR #71 current exact-head blocker — 2026-12-23

Canonical Integration is
`feature/mtproxyl-haproxy-nginx-inspector` at
`2078a9e4b1804fd9044d8a563bd55399caf63416`. Exact Push run
[51204150379](https://github.com/brusvv/server-deployment/actions/runs/51204150379) passed both
Fast/static and Integration/filesystem jobs.

PR #71 remains OPEN / Draft at
`4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`. Exact Push run
[51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841) and PR run
[51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100) both show
Integration/filesystem SUCCESS and Fast/static FAILURE.

The current failure is a **false positive in the mutable-image postcondition**
at `lib/egamesapi-digest-admission.py:482–483`. The current regex interprets
the colon in `@sha256:<digest>` as a mutable tag delimiter. A valid
digest-only image reference is therefore rejected. The pinned upstream
eGamesAPI commit/tree and the expected image anchors were separately inspected:
the exact image lines and six Compose `up` callsites exist in the five
pinned source files. Do not change occurrence counts or relax immutability.

Implement reference-aware parsing: require one valid `@sha256:` digest, then
check the final repository path component before `@` for a mutable tag. Do
not mistake a registry port in an earlier path component for a tag. Add
negative/positive cases for digest-only, tagged, tagged-plus-digest, registry
port, malformed digest and actual expected mappings. Preserve exact blob
pins, atomic no-partial publication, temporary-file cleanup and same-rendered-
JSON admission/deployment.

Earlier PR #71 failures (unknown manifest evidence level, test-runner method,
incomplete PTY fixture and f-string cleanup) are no longer the current
Integration blocker; the exact Integration job now passes. Do not confuse
their old run results with the latest current-head failure.

After the parser fix: run the focused digest test and both full suites; require
Push and PR Fast/static + Integration/filesystem SUCCESS for one exact SHA.
Only then correct the stale PR body (still old `6cb16c7...`, GHCR-only) and
request independent exact-head review. Keep Draft until review completes.
PR #70 VM-01…VM-08 remains NOT_RUN; global Backup/Restore Apply stays disabled.
Integrated readiness remains 54%; neither Draft candidate is counted.


## 56G. PR #71 AUD-06 security hardening checkpoint — 2026-12-23

This checkpoint supersedes the earlier PR #71 blocker sections for current-state reporting; those sections remain historical evidence.

### Exact GitHub state

- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector` at `b64b89dbf2c6aef7646f98dc8784cd0ed06887d9`.
- PR #71: OPEN / Draft; branch `feature/aud06-egamesapi-digest-admission-2026-12-23`; code checkpoint immediately before this documentation refresh `e1aa140914eb3a0b5c31e204aa8090d326522989`; this section is committed as a documentation-only child. The live PR ref is authoritative for the final SHA.
- At the pre-refresh compare snapshot: 60 commits ahead, 0 behind, 17 changed files. Re-query GitHub after this documentation-only child commit.
- The preceding code-only HEAD `dab52f046f3ff199f0ae04897d27ed46799b9dfe` had Push runs `51249671255` and `51249687541` pending/queued and PR run `51249695425` queued. Those runs do not validate the documentation checkpoint SHA; fresh exact-head Push and PR CI are required.
- PR #70 remains OPEN / Draft at `244ef4f3b9eb1a0c3460528976e94526c10975a8`; Ownership VM-01…VM-08 and joint Ownership/Client Whitelist disposable-host scenarios remain NOT_RUN.
- PRs #35 and #36 are now CLOSED. Their source branches/history have not been deleted.
- PR #70 and #71 both modify `tests/ci-fast.sh` and `tests/test-manifest.json`; reconcile these shared files explicitly during any future integration. The observed CI-fast hunks are separate, but the manifest requires a three-way merge audit. No merge is implied.

### AUD-06 changes on the candidate branch

- Strict immutable Docker reference parsing now checks ASCII/printability, one separator, lowercase SHA-256, registry hostname/port, and Docker-compatible repository path components. The resolver output is bound to the exact requested repository, tag, selection policy and platform for all seven image mappings.
- eGamesAPI source patching now applies to the disposable checkout before publishing the lock. Any replacement, syntax or lock-publication failure triggers reverse-order source rollback; injected mid-sequence failure tests prove original bytes and clean Git state are restored.
- Existing-lock reuse now fsyncs the containing directory and performs a second no-follow read-back. If durability cannot be confirmed, reuse fails closed and source changes are rolled back.
- Dependency-lock producer tests inject partial write/ENOSPC, failed rename, post-rename directory-fsync uncertainty and concurrent create-only publishers.
- Runtime image read-back verifies each actual image's Linux OS and architecture, exact Config.Image and RepoDigest. TinyAuth inventory includes stopped containers and refuses VERIFIED for a present non-running instance. Docker stderr is not echoed into installer logs.
- Runtime evidence tests inject a post-link directory-fsync failure and prove the verifier does not return success on uncertain evidence publication.
- Current suites execute 16 eGamesAPI admission cases and 12 runtime read-back cases; dependency-lock producer suite includes the partial-write/ENOSPC regression. CI must still confirm this checkpoint's exact SHA.

### Review and acceptance boundary

- Previous Codex P1 runtime-platform and P2 stopped-TinyAuth findings have code/test responses on the candidate; their review threads remain open pending fresh independent review.
- A fresh read-only Codex review was requested for the preceding code HEAD `dab52f046f3ff199f0ae04897d27ed46799b9dfe` (comment `7979729201`); a new review is required for the documentation-only child commit at the live PR branch tip.
- No live registry pull, Docker daemon, disposable VM, VPS, systemd, nftables, Panel, Node, public listener or production traffic acceptance was performed.
- Git/archive acquisition, signed APT repository/snapshot/index provenance, Telemt pinning, broader install/update rollback admission and live runtime acceptance remain open.

### Readiness accounting

The integrated 12-direction weighted score remains **53.88% (uncertainty 51–57%)**. PR #71 is unmerged and contributes no integrated readiness. Potential readiness is not increased until its exact-head CI and independent review are accepted. Runtime acceptance remains **15%** in the existing weighted model; no runtime gate was executed. Do not equate fixture/CI success with runtime acceptance.



## 56H. AUD-06 Compose model admission hardening and exact-head status — 2026-12-23

This checkpoint supersedes section 56G for current PR #71 status. Earlier sections remain historical evidence; use the live PR ref for its final SHA.

### Exact GitHub state

- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector` at `b64b89dbf2c6aef7646f98dc8784cd0ed06887d9`.
- PR #71 remains OPEN / Draft on `feature/aud06-egamesapi-digest-admission-2026-12-23`; exact code/test HEAD immediately before this documentation-only refresh: `7d2a7965316e942cedaec34d89433feef8887f39`. The current PR ref after this section commit is authoritative.
- PR #71 compare at that exact SHA: 71 commits ahead / 0 behind, 17 changed files, mergeable=true. No merge or canonical update was performed.
- On exact code/test SHA `7d2a7965316e942cedaec34d89433feef8887f39`, both required workflows passed:
  - Push run [51255707056](https://github.com/brusvv/server-deployment/actions/runs/51255707056): Fast/static SUCCESS; Integration/filesystem SUCCESS.
  - Pull Request run [51255718054](https://github.com/brusvv/server-deployment/actions/runs/51255718054): Fast/static SUCCESS; Integration/filesystem SUCCESS.
- The CI results above apply to `7d2a796...`, not to the documentation-only child this checkpoint creates. Fresh exact-head Push and PR CI are required after this section commit.
- PR #70 remains OPEN / Draft at `4503c8615d8e690655f649b891d2edb36763b056`. The PR metadata records stale base `fd20e82...`; live canonical is `b64b89d...`. Compare is diverged: 580 ahead / 7 behind; GitHub reports mergeable=false. Its Ownership VM-01…VM-08 and joint Ownership/Client Whitelist disposable-VM acceptance are NOT_RUN / BLOCKED because no disposable Ubuntu Server 24.04 systemd VM is available in this session.
- PR #70 and #71 overlap in exactly `tests/ci-fast.sh` and `tests/test-manifest.json`; reconcile via a three-way merge after the PR order and runtime gates allow it.
- PR #35 and #36 are CLOSED without merge. Their source branches remain preserved because their commits are ancestors of consolidated PR #70, not canonical Integration.

### Compose override finding and fix

A fresh independent Codex review reported a P1 at `lib/egamesapi-digest-admission.py`: the Compose admission render did not explicitly pin the Compose file, so an inherited `COMPOSE_FILE` or project `.env` override could substitute a different model with extra privileged services/host binds while using otherwise locked image digests.

The current candidate fixes this fail-closed:

- Resolve the only allowed manifest as `$project_dir/docker-compose.yml`; reject it when missing or a symlink.
- Unset inherited `COMPOSE_FILE` before invoking Compose.
- Render with explicit `docker compose --project-directory "$project_dir" --file "$compose_file" config --format json`.
- Continue applying the exact admitted rendered JSON file so the deployed model is the same byte sequence that passed the gate.
- The behavioral fixture constructs a malicious alternate Compose model with a locked image digest, `privileged: true`, and a host-root bind; it injects both inherited `COMPOSE_FILE` and project `.env` override, and asserts the exact pinned manifest is rendered with the environment override removed.
- The test also asserts the exact rendered-file handoff. The static source assertion was updated to the explicit `--file "$compose_file"` contract.

The Compose override P1 is therefore **addressed in code and regression coverage**, but its final independent review disposition remains pending. Do not resolve the review thread or call it independently cleared until fresh exact-head review confirms the fix.

### Review and acceptance boundary

- Fresh Code Review requested for exact code/test SHA `7d2a796...` (comment `7980664554`): RUNNING at last poll.
- Separate Security Review requested for the same SHA (comment `7980665340`): no result/status returned at last poll.
- Earlier review threads for runtime platform, TinyAuth and Compose remain open until current review is complete and the implemented responses are independently checked.
- The code/test SHA `7d2a796...` has Fast/static and Integration/filesystem PASS on both Push and PR workflows. This is offline/fixture evidence only.
- Live registry pull, Docker daemon read-back, disposable-VM acceptance and production acceptance were NOT_RUN. No production/VPS, Docker, systemd, nftables, Remnawave Panel, Node or live traffic mutation was performed.
- Broader Git/archive acquisition, signed APT repository/snapshot/index provenance, Telemt artifact pinning, broader install/update rollback admission and live runtime acceptance remain open.

### Readiness accounting

Integrated 12-direction weighted readiness remains **53.88% (uncertainty 51–57%)**; PR #71 is not merged and contributes no integrated readiness. Potential readiness is not raised on the basis of CI alone while exact-head independent Code/Security review and runtime gates remain incomplete. Runtime acceptance remains **15%** in the existing weighted model. No acceptance gate is waived by this documentation checkpoint.


## 57. PR #70 ownership and Client Whitelist reconciliation — 2026-12-24

### Exact Git baseline and strategy

- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector` at `d87d0604994d71f1f21bcc5ab03ce5015a40a248`.
- Preserved PR #70 source: `reconcile/ownership-whitelist-lifecycle-2026-12-22` at `6e3228cce58895b26492aac6255eb3a950564f23`.
- The common merge-base is `fd20e82d9c4c3113288413d65ba59bbdc16f8645`; GitHub compare reports #70 599 commits ahead / 190 behind, 64 changed paths. These counts include ancestry and repeated integration history, not 599 independent features.
- Strategy: create a clean branch from Canonical and transfer the 56 paths changed only by #70. The eight paths changed on both sides were semantically reconciled; stale #70 copies were not allowed to replace newer Canonical implementations.
- PR #35 and #36 remain closed without merge; their heads remain ancestors of #70 and their original refs are preserved.

### Shared-path decisions

- `README.md`: retain current Canonical context, update the status line to reflect merged #71/#75/#80–#82 and the separate Ownership/Client Whitelist reconciliation.
- `modules/12-routing-protection.sh`: retain Canonical `prepare-dlc-action` and current CLI wiring; carry only the explicit safe `configure --disable` behavior when the initial auto-update prompt is declined or invalid.
- `tests/ci-fast.sh`: start from the current Canonical runner, retain #71/#75/#80–#82 and Extended+ runtime-evidence checks, and add Ownership runner/admission, updater recovery, immutable Client Whitelist candidate and artifact-pair transaction regressions.
- `tests/ci-integration.sh`: retain the Canonical Extended+ CLI contract and add the Routing Sources menu PTY test.
- `tests/installer-profiles.sh`: retain the Canonical version, including the newer #75 profile/installer guard assertions. The older #70 snapshot was stale and removed some of those assertions.
- `tests/test-manifest.json`: retain Canonical records/coverage and merge the seven #70 lifecycle records, plus records for the immutable candidate, the scheduled updater config race and the routing menu PTY suite. CI status is explicitly pending for the reconciliation SHA.
- `docs/07_repository_audit/REFACTORING_ROADMAP.md` and `BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md`: preserve the full newer Canonical history and append this reconciliation checkpoint rather than replacing it with #70's older snapshot.

### Functional content carried from #70

- Ownership systemd lifecycle/ledger/schema and the source updater admission lease, including identity validation, fail-closed state, explicit recovery, lock ordering and root-owned fixture handling.
- Immutable Client Whitelist candidate/action/lifecycle contracts, fingerprints, ordered lock lease, artifact + provenance sidecar transaction, exact plan revalidation, read-back and drift-safe compensation.
- Source updater provider/override before-image binding, lifecycle recovery and real subprocess flock regressions.
- Ownership disposable-VM acceptance runner, preflight, pinned harness/source support and runbook. These are tools and contracts; they are not evidence that the VM acceptance has been run.

### Integration preservation

- #71 AUD-06, #75 installer profile guard, #80 Subscription HTTPS probe, #81 optional MTProxyL/HAProxy acceptance and #82 Xray Server Guard fail-closed rollback remain in Canonical and are explicitly retained in the merged runners/manifest.
- The current Subscription evidence collector, Extended+ journal, Xray Guard rollback correction and updated manifest entries remain in the base tree.
- No production VPS, live Panel, live Node, systemd service, Xray, Nginx, Docker, firewall or nftables operation was performed.

### Validation boundary

- Exact reconciliation-head CI: pending at checkpoint creation; record only exact SHA/run evidence after the new Push and PR workflows finish.
- Independent Code Review and separate Security Review of the exact reconciliation head: pending.
- Ownership VM-01…VM-08, live systemd/Panel and joint Client Whitelist acceptance: NOT_RUN.
- Runtime acceptance and MUP are not established by this reconciliation or by repository CI.


## 58. PR #83 exact-head CI confirmation — 2026-12-24

The product/source/test reconciliation candidate at `4c65c4b873aab5ebedc85904bd1efcff9f21fdbf` completed all required repository CI workflows:

- Push shell workflow [#8811](https://github.com/brusvv/server-deployment/actions/runs/51609714922): Fast/static SUCCESS; Integration/filesystem SUCCESS.
- Pull Request shell workflow [#8812](https://github.com/brusvv/server-deployment/actions/runs/51609721069): Fast/static SUCCESS; Integration/filesystem SUCCESS.
- Client Whitelist candidate workflow [#387](https://github.com/brusvv/server-deployment/actions/runs/51609721021): all candidate filesystem, manager, provider, updater-admission and diff-format checks SUCCESS.

This confirms the source/test candidate at the exact SHA above, not a later documentation-only child. The PR remains Draft. The configured independent Code Review service rejected a fresh request because its usage limit was reached; a separate Security Review has not completed. No Code/Security approval is inferred from this self-audit or from CI.

Ownership VM-01…VM-08, live systemd, live Panel/Client Whitelist and joint disposable Ubuntu host acceptance remain NOT_RUN. No production operation was performed. Runtime acceptance and MUP remain NOT achieved.


## 59. Reconciled PR #83 current-head CI — 2026-12-24

The current PR #83 docs/manifest status HEAD `2c374e214a598476143616b85dbadd020c431e8a` passed all exact-head workflows:

- Push [#8813](https://github.com/brusvv/server-deployment/actions/runs/51610590693): Fast/static SUCCESS and Integration/filesystem SUCCESS.
- Pull Request [#8814](https://github.com/brusvv/server-deployment/actions/runs/51610601044): Fast/static SUCCESS and Integration/filesystem SUCCESS.
- Client Whitelist candidate [#388](https://github.com/brusvv/server-deployment/actions/runs/51610600999): SUCCESS.

The product/source/test implementation itself remains at `4c65c4b873aab5ebedc85904bd1efcff9f21fdbf`, which also passed exact Push #8811, PR #8812 and candidate #387. The next commit after this checkpoint refreshes CI status metadata only and requires its own CI.

PR #83 remains Draft. Independent Code Review could not complete because the configured service reported its usage limit reached. Separate Security Review is outstanding. Ownership VM-01…VM-08, live systemd, live Panel/Client Whitelist, joint disposable-host and production acceptance remain NOT_RUN. Runtime acceptance and MUP are not achieved.
