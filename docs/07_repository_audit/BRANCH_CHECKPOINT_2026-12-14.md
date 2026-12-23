# Branch checkpoint — 2026-12-14

**Repository:** `brusvv/server-deployment`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Latest source baseline reviewed:** `89fcaf0e55a477d95d5f62cec91de16e73c1b2ff`  
**Source commit time:** 2026-12-13 23:51:30 UTC  
**Purpose:** current-state handoff for repository architecture and refactoring work.

This is a checkpoint, not a declaration that the repository audit or target architecture is complete. The source facts below were reviewed against the exact source baseline above. Documentation-only commits made after that baseline are not covered by its CI runs.

## 1. Repository snapshot and CI evidence

This refresh uses source HEAD `b6703cd433dd08126b04babbf3a08dd8fec3c0f1`.
The historical `f61fa08` inventory counts (313 file blobs / 87 Markdown
files / 364 tree entries) are retained only as historical measurements and
are not asserted as current tree counts.

Exact-HEAD CI evidence:

| Workflow run | Jobs | Result |
|---|---|---|
| [49183930682](https://github.com/brusvv/server-deployment/actions/runs/49183930682) | Fast/static; Integration/filesystem | Both passed (job IDs `151303040279`, `151303039875`) |
| [49183930678](https://github.com/brusvv/server-deployment/actions/runs/49183930678) | Migration/API fixtures | Passed |
| [49183925503](https://github.com/brusvv/server-deployment/actions/runs/49183925503) | Push shell-check workflow | Passed |

These runs establish only the CI coverage listed above at `b6703cd`. They
do not prove live VPS behaviour, Panel token creation/scope enforcement,
external provider acceptance, end-to-end traffic, public :443 handover or
transactional restore.

## 2. Current implementation facts

### 2.1 Management UI and CLI

Verified at source HEAD `89fcaf0`:

- `installer/manage.sh` remains the TUI facade/home-menu entrypoint.
- Task-area screens are split into System, Routing, Network and Integrations
  modules; Routing is a facade plus five focused modules.
- `config/management-actions.json` contains 15 registered read-only actions.
- `config/management-menu-actions.json` contains 60 entries and 57 distinct
  action IDs: 11 `shared_dispatcher`, 49 `legacy_direct`.
- Of the 46 legacy entries: 10 are read-only, 35 mutating and 1 destructive.
- `installer/management-actions.sh` is still a handwritten allow-listed Bash
  `case` dispatcher; `installer/management-cli.sh` is still a separate
  handwritten command router. JSON metadata is validated against these maps,
  but is not yet the executable source of truth.
- Screen handlers still contain state calculation and direct backend calls.
  The menu catalog validates `manage_run` labels, not the complete
  navigation/visibility/subprocess graph.
- Mutating CLI operations remain intentionally unavailable.

The exact remaining 10 read-only legacy entries and ordered migration work
are recorded in [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md)
and [Refactoring Roadmap](REFACTORING_ROADMAP.md).

Canonical documents:
- [CLI, Installer and Management UX](../02_architecture/CLI_AND_MANAGEMENT_UX.md)
- [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md)

### 2.2 Ingress discovery and runtime evidence

Implemented at the source baseline:

- Read-only HAProxy/provider discovery in `checks/ingress-provider-discover.py`.
- Provider assessment contract in `lib/ingress/provider_contract.py`.
- MTProxyL-specific runtime inspection in `checks/mtproxyl-runtime-inspect.py`.
- Conservative runtime-evidence mapping in `lib/ingress/runtime_evidence.py`.

The provider assessment distinguishes configured selection, detected candidates, process/unit/listener ownership evidence and adoption. Discovery does not adopt a provider or modify services/configuration.

The runtime evidence adapter requires report schema version 2, the expected inspector identity, validated check counts/status, a fresh timestamp and an exact HAProxy config binding (path and SHA-256). A stale report or config mismatch is not applied. The adapter only consumes MTProxyL inspector evidence for the MTProxyL-managed provider. PROXY Protocol negotiation and real traffic acceptance remain `UNKNOWN`.

Important support boundary:

- MTProxyL-managed HAProxy is the only implemented ingress lifecycle.
- External HAProxy discovery/assessment exists, but standalone installation, render/apply, public-port cutover and rollback are not implemented as a supported workflow.
- Nginx is not a selectable ingress provider.
- Provider discovery must not be interpreted as ownership or permission to mutate a detected installation.

Canonical document: [Ingress topology options](INGRESS_TOPOLOGY_OPTIONS.md).

### 2.3 Ownership, uninstall and backup/restore

- Ownership schema/store code exists, but the component-removal path does not yet have enough durable resource-creation/adoption evidence to authorize deletion.
- `modules/09-uninstall-components.sh` performs read-only inventory and exits before confirmation or mutation. Component removal is intentionally unavailable.
- Backup create/list/archive validation exist.
- `modules/07-backup.sh restore` validates the selected archive and then exits with an explicit disabled message. It does not write destination files.
- Staged no-follow restore, durable journaling, rollback and crash recovery are not implemented.

Do not re-enable component removal or restore by removing the fail-closed guards. The ownership and transaction gates must be implemented and fault-tested first.

Canonical documents:
- [Resource Ownership Contract](../02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md)
- [P0 lifecycle safety plan](P0_LIFECYCLE_SAFETY_PLAN.md)

### 2.4 Configuration source of truth

The Python configuration foundation exists:

- `lib/configuration/schema.py`
- `lib/configuration/loader.py`
- `lib/configuration/writer.py`
- associated CLI and contract tests.

However, `config/settings.json` is not present at this source baseline and the current installer/runtime still consumes legacy `*.env` files through multiple readers/writers. The canonical JSON all-consumer cutover is not complete. The settings schema's provider default and settings-directory ownership policy remain explicit design issues; do not silently change them in unrelated work.

Canonical documents:
- [Configuration source inventory](CONFIGURATION_INVENTORY.md)
- [Configuration target architecture](CONFIGURATION_TARGET.md)

### 2.5 Source index and audit coverage

`docs/02_architecture/SOURCE_MODULE_INDEX.md` is known to be stale against the current tree. In particular, it does not fully reflect the current modules 10–15 and the complete current package/test layout. Treat it as a documentation debt item until it is regenerated or mechanically checked.

The repository-wide audit is not file-complete. Historical findings in `REPOSITORY_AUDIT.md` retain their original baseline and must not be silently relabelled as findings from `f61fa08`.

## 3. Documentation ownership map

Avoid creating parallel specifications. Keep one canonical owner for each topic:

| Topic | Canonical document |
|---|---|
| Overall target architecture and layer boundaries | [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md) |
| Ordered implementation phases and gates | [REFACTORING_ROADMAP.md](REFACTORING_ROADMAP.md) |
| Confirmed source findings and evidence | [REPOSITORY_AUDIT.md](REPOSITORY_AUDIT.md) |
| Installer and management UX | [CLI_AND_MANAGEMENT_UX.md](../02_architecture/CLI_AND_MANAGEMENT_UX.md) |
| Current menu/action inventory | [MANAGEMENT_UI_INVENTORY.md](../02_architecture/MANAGEMENT_UI_INVENTORY.md) |
| Ingress provider support boundary | [INGRESS_TOPOLOGY_OPTIONS.md](INGRESS_TOPOLOGY_OPTIONS.md) |
| MTProxyL admission/certification policy | [MTPROXYL_INSTALLATION_ADMISSION.md](MTPROXYL_INSTALLATION_ADMISSION.md) |
| Resource ownership | [RESOURCE_OWNERSHIP_CONTRACT.md](../02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md) |
| Configuration migration | [CONFIGURATION_TARGET.md](CONFIGURATION_TARGET.md) |
| Uninstall and restore safety | [P0_LIFECYCLE_SAFETY_PLAN.md](P0_LIFECYCLE_SAFETY_PLAN.md) |

This checkpoint is the dated source-status handoff; it does not replace these specifications or the older historical audit baseline.

## 4. Recommended continuation

Continue in the order and safety gates defined in [REFACTORING_ROADMAP.md](REFACTORING_ROADMAP.md):

1. Finish the remaining high-risk source audit and reconcile defect statuses against the current branch.
2. Keep component uninstall and restore blocked until ownership and transaction/recovery requirements pass.
3. Complete the shared configuration and state/ownership contracts before migrating more consumers.
4. Normalize existing inspectors and capability/evidence contracts; do not create duplicate provider-specific discovery paths.
5. Converge action metadata, dispatcher, TUI and CLI after the required lifecycle contracts exist. Do not add new `legacy_direct` actions.
6. Implement provider mutation/cutover only after the external provider prerequisites and disposable-VM acceptance are proven.

Do not treat the completion of a source-file split, a green CI run or a successful static inspector as completion of the broader architecture refactor.


## 5. Current management UI/CLI continuation

The detailed source-backed UI/action inventory is current at `64484a7`.
Server RU Guard inspect and preview now use the common action boundary.
The next bounded batch is rollback-preview, backup-list and allowlist inspection,
plus nftables preview. These remaining actions have **not** yet been migrated.
Preserve existing behavior and parameters; CLI profile selection must be
explicit, while the current TUI-only `StealConfig` default stays in the UI
adapter. Do not route apply, update or rollback through the read-only actions.

Before each migration, add argument validation, old/new argv parity tests,
backend failure tests and assertions that the migrated screen callsite no
longer invokes the backend directly. After this safe slice, proceed to
structured action results and registry-derived command routing. Keep all
mutating paths behind plan/approval/ownership/revalidation/journal/verify/
recovery gates.



## 6. Management UI/CLI continuation — exact source HEAD `89fcaf0`

Server Guard read-only migration now covers all five operations:

- `protection.xrayserverguard.inspect`;
- `protection.xrayserverguard.preview`;
- `protection.xrayserverguard.rollbackpreview`;
- `protection.xrayserverguard.backups.list`;
- `protection.xrayserverguard.allowlist.inspect`.

The TUI state probe and menu actions use the shared dispatcher. CLI routes require an explicit profile for profile-bound operations; rollback-preview accepts an optional explicit backup path; allowlist inspection has no arguments. Mutating apply/update/rollback remain legacy TUI paths.

Current catalog counts: 15 registered actions, 14 shared-dispatcher entries, 46 legacy-direct entries (10 read-only, 35 mutating, 1 destructive).

CI note: the first integration run after this batch failed because a PTY assertion still expected the old direct allowlist call. The assertion was corrected to require the dispatcher. The corrected workflow run must be checked before this batch is declared validated. The previous failure does not establish a backend/runtime regression, but the corrected run remains the required acceptance gate.

Next bounded action: nftables Guard preview; then Client Whitelist read-only operations. No VPS changes, no merge, PR remains Draft.


## 7. nftables Guard preview — source baseline `4844c03`

- Added `protection.nftablesguard.preview` to the action registry.
- TUI status probe and Preview selection now both call `management_action protection.nftablesguard.preview`.
- Removed direct TUI calls to both `nft_guard.py preview` and `protection_manager.py nftables-guard-preview`.
- Added CLI route `routing protection nftables-guard preview`.
- Updated menu catalog, CLI fixture test and PTY boundary assertions.
- Counts: 16 registered actions; 15 shared dispatcher; 45 legacy direct (9 read-only, 35 mutating, 1 destructive); menu catalog 60 / 57 distinct IDs.
- CI: migration/API fixtures PASS; Fast/static and Integration/filesystem were running when this checkpoint was written. Recheck before treating the slice as validated.

Next: Client Whitelist status/preview read-only migration. Preserve lifecycle state semantics; no apply, disable, update or reconcile actions in this batch. PR #18 remains Draft; no merge or VPS operations.


## 8. Client Whitelist read-only migration — source baseline `957664d`

- Migrated `routing.clientwhitelist.inspect`, `routing.clientprotection.preview`, `routing.clientwhitelist.disablepreview`, and `routing.clientwhitelist.sourcespreview` to the shared dispatcher.
- TUI no longer calls the lifecycle status, Client Protection preview, disable-preview, or source-preview backend directly.
- CLI routes now include `routing protection client-whitelist status|disable-preview`, `routing protection client-protection preview`, and `routing sources client-whitelist-preview`.
- Source preview retains `protection_manager.py client-source-preview`; it is read-only and does not build/write artifacts or update Panel templates.
- Current counts: 20 registered actions; 19 shared dispatcher; 41 legacy direct (5 read-only, 35 mutating, 1 destructive); menu catalog 60 / 57 distinct IDs.
- Five read-only legacy actions remain: `manage_backup_list`, `manage_audit`, `manage_client_templates_inspect`, `manage_routing_auto_report`, `manage_users_audit`.
- CI for preceding Client Whitelist slice HEAD `30acc96`: Fast/static PASS, Integration/filesystem PASS, migration/API fixtures PASS.
- Current source preview slice HEAD is `957664d9bfaba8b763235118ae2e7aab72557b82`; its CI must be checked before acceptance.

Next: validate the source-preview slice, then migrate backup listing and cascade audit. No VPS changes, no merge; PR #18 remains Draft.


## 9. Cascade audit migration — implementation HEAD `bc89fea235fddc7ee3e8781eaf93f16c989e4785`

- Registered `diagnostics.cascade.audit` as a read-only action.
- Routed `manage_audit` through the shared dispatcher; no direct cascade script call remains in the TUI screen.
- Added CLI route `diagnostics cascade-audit --role A|B`; role is mandatory and limited to A/B.
- Kept the existing `checks/cascade-audit.sh` implementation and output. It remains read-only and does not inspect secrets.
- Updated the action registry, menu catalog, dispatcher, TUI, CLI, CLI fixture tests and action-contract tests.
- Current counts: 21 registered actions; 60 menu entries / 57 distinct IDs; 20 shared dispatcher / 40 legacy direct; legacy safety: 4 read-only, 35 mutating, 1 destructive.
- Four read-only legacy menu actions remain: `backup.list`, `remnawave.clienttemplates.inspect`, `routing.source_updates.report`, and `remnawave.users.audit`.
- First CI attempt caught a missing fixture environment variable; the follow-up caught a catalog action-ID mismatch. Both were corrected. The migration/API fixture run passed on `bc89fea`; Fast/static and Integration/filesystem checks for that exact code HEAD were pending at the time of this checkpoint update.
- Documentation was refreshed in subsequent commits. Re-check CI on the latest documentation HEAD before treating the branch state as fully green.

### Next action

Review `backup.list` as the next read-only candidate. The existing module applies `require_root` and validates every archive during listing. Preserve both the access boundary and archive-validation semantics; do not silently make the list operation metadata-only. Keep backup creation and restore out of the read-only dispatcher migration.

No VPS changes. PR #18 remains Draft and unmerged.


## 10. Backup listing action migration — implementation HEAD `13b66133ce971caeb02a1cc35007d87c791c9e23`

- Registered `backup.list` as a read-only action with `requires_root: true`.
- Routed the TUI's backup listing through `management_action backup.list`.
- Added CLI route `manage.sh backup list`; unknown/missing/extra arguments are rejected.
- Preserved the existing `modules/07-backup.sh` implementation, including `require_root`.
- Preserved per-archive validation via `lib/backup_archive.py` for every `.tar.gz` file. No metadata-only shortcut was introduced.
- Backup creation and restore remain outside this action; restore remains fail-closed.
- Added CLI fixture and action-contract checks for dispatcher mapping, root enforcement metadata/backend and validator invocation.
- Counts: 22 registered actions; 60 menu entries / 57 distinct IDs; 21 shared dispatcher / 39 legacy direct; legacy safety: 3 read-only, 35 mutating, 1 destructive.
- Remaining read-only legacy menu actions: `remnawave.clienttemplates.inspect`, `routing.source_updates.report`, `remnawave.users.audit`.
- CI was running on implementation HEAD at the time of this checkpoint. Documentation commits follow; verify all checks on the latest HEAD before accepting the slice.

### Next action

Review `remnawave.clienttemplates.inspect`. Preserve Panel/API permission boundaries and ensure no API tokens, credentials or other secrets are included in output. Migrate only the read-only inspection path.

No VPS changes. PR #18 remains Draft and unmerged.


## 11. CI follow-up — backup listing

Final code HEAD: `0c5aa453d188a4f80ff9e46165dfa2f901270881`.

- Fast/static regressions: PASS.
- Migration/API fixtures: PASS.
- Integration/filesystem: prerequisite failure before integration suite; official Xray release endpoint returned repeated HTTP 500 while downloading the official `Xray-linux-64.zip.dgst` checksum file. HAProxy setup succeeded; Xray checksum verification and the integration suite were skipped.
- Do not classify the integration suite as passed. Retry on the next HEAD. Preserve the official release checksum verification; do not pin a version or bypass verification.

No VPS changes. PR #18 remains Draft and unmerged.


## 12. Xray template inspection action migration — implementation HEAD `f860806ab0b12414a9761c048260c77229641cec`

- Registered `remnawave.clienttemplates.inspect` as a read-only shared action.
- Replaced the TUI's direct `api.py inspect-client-xray` call with `management_action remnawave.clienttemplates.inspect`.
- Added CLI route `routing subscriptions inspect-xray-template`; missing and extra arguments are rejected.
- Kept the existing backend and its read-only behavior. The shared API token is checked for `subscription-templates`; the Host-binding subcheck requires `client-host-inspector` on the same unified token.
- Added registry/dispatcher/TUI/CLI contract assertions and CLI fixture coverage.
- Added a fixture assertion that the inspection result does not serialize the API token or Authorization header.
- Corrected the backend module docstring, which still described the retired dedicated-token model.
- Counts: 23 registered actions; 60 menu entries / 57 distinct IDs; 22 shared dispatcher / 38 legacy direct; legacy safety: 2 read-only, 35 mutating, 1 destructive.
- Remaining read-only legacy menu actions: `routing.source_updates.report` and `remnawave.users.audit`.
- Exact-HEAD CI is pending. Recheck all three checks before accepting this slice.

Next: migrate the routing source-update report only. Preserve report-only semantics; do not route source refresh or scheduler changes through the read-only action.

No VPS changes. PR #18 remains Draft and unmerged.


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


## Backup lifecycle implementation update — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `de5b0f685713dbf623d33b6f3251a24b02f19569`.

- Added the backup-specific private JSONL operation journal, private state preparation, persistent flock lock, lifecycle events, and conservative crash reconciliation.
- Integrated journal/reconciliation into `modules/07-backup.sh`; creation now verifies the published archive by final path and digest before success.
- Added `tests/backup-operation-journal.py`; expanded `tests/backup-restore-safety.sh`; registered the new test in `tests/ci-integration.sh`.
- The first Integration run exposed a test-only permission issue when the non-root harness read the root-owned private journal. The fixture now uses its existing `as_root` helper for that assertion. No production permission was relaxed.
- Exact HEAD CI: push Fast/static + Integration/filesystem **PASS** (run [49322049584](https://github.com/brusvv/server-deployment/actions/runs/49322049584)); PR Fast/static + Integration/filesystem **PASS** (run [49322067070](https://github.com/brusvv/server-deployment/actions/runs/49322067070)); Migration/API fixtures **PASS** (run [49322067205](https://github.com/brusvv/server-deployment/actions/runs/49322067205)).
- Still outstanding: fault injection and concurrency tests. Dispatcher migration, menu changes, restore and mutating CLI remain blocked.

PR #18 remains open and Draft. No VPS, Panel, firewall, service or production backup state was changed.


## Backup lifecycle fault-injection acceptance — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `e83988106915e657ddcf65096576613649d6ccf5`.

- Added fault-injection coverage for tar failure, validator failure, publication collision, process termination before publication and immediately after publication, plus concurrent create rejection.
- Recovery behavior is covered: only the registered unpublished staging artifact is removed; a published archive is validated by its final path and digest, preserved, and marked recovered/verified.
- CI exact HEAD: push Fast/static + Integration/filesystem **PASS** (run [49323278206](https://github.com/brusvv/server-deployment/actions/runs/49323278206)); PR Fast/static + Integration/filesystem **PASS** (run [49323296546](https://github.com/brusvv/server-deployment/actions/runs/49323296546)); Migration/API fixtures **PASS** (run [49323296568](https://github.com/brusvv/server-deployment/actions/runs/49323296568)).
- Backup creation lifecycle acceptance is complete for the currently defined fault matrix. The next step is a mutation-specific action contract and TUI-only dispatcher registration of `backup.create`. CLI exposure, restore and all other mutating actions remain disabled/out of scope.
- PR #18 remains Draft. No VPS or production state was touched.


## TUI-only backup action dispatcher checkpoint — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `cd869095264d568e1159cca5a95eca2573a2c4b1`.

- The backup creation lifecycle passed the fault-injection and concurrency acceptance matrix on HEAD `e839881`.
- `backup.create` is now registered as a mutating, root-required, TTY-required, TUI-only action. The existing Backups menu calls the shared allow-listed dispatcher; its presentation and labels are unchanged.
- The dispatcher independently rejects non-TTY invocation. The backend still enforces root and its own `/dev/tty` confirmation. No CLI route exists.
- Registry and menu catalog now contain 26 actions, including 25 read-only and one mutating action. The menu catalog has 25 shared-dispatcher entries and 35 legacy-direct entries (34 mutating, one destructive).
- Exact-HEAD CI: push Fast/static + Integration/filesystem **PASS** (run [49324772334](https://github.com/brusvv/server-deployment/actions/runs/49324772334)); PR Fast/static + Integration/filesystem **PASS** (run [49324792593](https://github.com/brusvv/server-deployment/actions/runs/49324792593)); Migration/API fixtures **PASS** (run [49324792585](https://github.com/brusvv/server-deployment/actions/runs/49324792585)).
- Remaining next step: typed plan/result contract. Restore, mutating CLI and other mutating menu actions remain disabled/unmigrated.

PR #18 remains Draft. No VPS or production state was touched.


## Typed management action contract — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `917377a1ccd73f2fa6e2ca9bb758d5d57da900fa`.

- Added immutable `PlanTarget`, `ActionPlan` and `ActionResult` data models under `lib/management/action_contracts.py`.
- Plans include explicit target resource IDs, ownership classification, optional expected-state SHA-256, preconditions, expected effects, confirmation requirement and deterministic digest.
- Results normalize success, verified, cancellation, failure and recovery-required states with stable message codes and exit codes.
- Direct model construction validates invariants and verifies the plan digest; secret-like text and malformed identities are rejected.
- Added pure contract tests and registered them in the fast CI suite and test manifest.
- This is not an execution engine or generic journal. No menu/CLI action was migrated in this batch; backup keeps its existing dedicated journal and lifecycle.
- Fast/static and Integration/filesystem CI are pending for this exact HEAD at checkpoint creation.

Next: after exact-HEAD CI passes, inspect the real call graphs of the remaining mutating menu entries and select one existing config-only workflow. Confirm file ownership, preconditions, atomic write, reload and recovery semantics before integrating the contract. Do not assume a proposed action ID exists. PR #18 remains Draft; no VPS or production state was touched.


## Config-only workflow candidate audit — 2026-12-14

Reviewed the actual menu and backend call graph for generation-source selection.

- Existing menu action IDs: `routing.generation_source.select_local` and `routing.generation_source.select_github`.
- TUI callsite: `installer/management/menus/routing-domain-sources.sh::manage_generation_source_menu`.
- Backend: `lib/routing/protection_manager.py` dispatches `generation-source-set` to `lib/routing/generation_source.py::write_source_selection`.
- Mutation target: `STATE_DIR/routing/generation-source.yaml`.
- Existing atomicity: same-directory temp file, file fsync, atomic replace and private file/parent modes.
- Missing lifecycle guarantees: inter-process lock, stale-plan compare-and-swap, read-back verification and typed result. The current menu does not display a plan or request a separate y/yes confirmation.
- Selecting GitHub only changes the selected source. Remote snapshot synchronization happens later in `prepare_generation_source()` and is explicitly outside this config-only transaction.

This is the selected candidate for the next vertical slice, subject to hardening and fault-injection tests. No menu/dispatcher migration has been made yet.


## Generation source selection — 2026-12-14

**Implementation HEAD:** `4d9643bab9279ec14aecfe8054c1a86889c4ec26`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`

The typed `ActionPlan` / `ActionResult` contract is now used by the first config-only mutation:

- Unified action ID: `routing.generation.source.select`.
- Four existing menu callsites now route through the shared TUI Dispatcher.
- Input is restricted to `--source local|github`.
- Registry requires root and a real TTY; action is TUI-only and has no CLI route.
- Backend plan fingerprints exact current config bytes; apply uses exclusive flock and compare-and-swap.
- Config is written through same-directory temporary file, file fsync, atomic replace and parent-directory fsync.
- Read-back verifies selected source and private file permissions.
- Operator decline returns `cancelled`; stale plan returns `failed` without write; post-replace verification uncertainty returns `recovery_required`.
- GitHub snapshot synchronization remains separate and is not triggered by source selection.

Acceptance tests cover successful application, stale-plan rejection, competing concurrent plans, pre-publication failure and post-publication read-back failure.

Exact implementation-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49330869928](https://github.com/brusvv/server-deployment/actions/runs/49330869928).
- PR Fast/static: **PASS**; PR Integration/filesystem was still running at checkpoint time, run [49330885953](https://github.com/brusvv/server-deployment/actions/runs/49330885953).
- Migration/API fixtures: **PASS**, run [49330885837](https://github.com/brusvv/server-deployment/actions/runs/49330885837).

Current action inventory: 27 registry actions (25 read-only, two mutating); 60 menu entries / 56 distinct action IDs; 29 shared-dispatcher and 31 legacy-direct entries. The 31 remaining legacy-direct entries comprise 30 mutating and one destructive action.

Next: complete the matching PR Integration/filesystem check, then audit the next candidate from the real menu/backend call graph. Do not expose mutating CLI routes or enable restore. PR #18 remains Draft; no VPS or production state was touched.


## Next vertical-slice audit — domain source override editor

Reviewed the actual `routing.sources.edit` path. It is a suitable second config-only candidate, but it is not yet migrated.

- Menu: `manage_domain_source_settings_menu` calls `python3 lib/routing/protection_manager.py sources-edit` directly.
- Backend: `edit_domain_source_overrides()` opens a private staging file, validates edited YAML, displays a unified diff and requires exact `SAVE`.
- Save path: `save_domain_source_overrides()` validates DLC tags against the active pinned checkout, creates a private backup of the previous override, then calls `write_source_override()`.
- Target: `STATE_DIR/routing/sources/client-whitelist-overrides.yaml`.
- Effects: local override file changes and generated Client Whitelist artifact becomes stale; no Panel PATCH or firewall change occurs.

Identified gaps: no lock over read/backup/replace, original digest is not used for compare-and-swap, backup name selection is racy, backup directory is not fsynced/read-back verified, override writer lacks parent-directory fsync/read-back mode verification, and post-replace failure is not normalized as recovery-required.

Next: bind both the original override fingerprint and candidate-document digest into ActionPlan; keep editor/diff/`SAVE`; add serialized CAS, verified no-overwrite backup publication, atomic override replacement/read-back, and fault/concurrency tests before Dispatcher registration. Do not combine source editing with provider switching or artifact/Panel synchronization.


## Domain source override typed lifecycle checkpoint — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `b60c2f4e15b7305a7161ebee7741694189d7c920`.

- The source editor now creates a typed plan binding both the old override fingerprint and candidate-document SHA-256.
- The backend verifies the candidate digest against the confirmed plan, then acquires a lock and rechecks the old digest before writing.
- Backup publication is no-overwrite, fsynced and read-back verified.
- Override publication is atomic, parent-directory fsynced and read-back verified for bytes/type/mode.
- Plan-driven outcomes use typed ActionResult states. Post-publication uncertainty is explicitly recovery-required.
- Added success, stale-editor, concurrent-editor and post-replace failure regressions.
- Exact HEAD CI: push Fast/static + Integration/filesystem **PASS** (run [49339762592](https://github.com/brusvv/server-deployment/actions/runs/49339762592)); PR Fast/static + Integration/filesystem **PASS** (run [49339780775](https://github.com/brusvv/server-deployment/actions/runs/49339780775)); PR Migration/API fixtures **PASS** (run [49339780762](https://github.com/brusvv/server-deployment/actions/runs/49339780762)).

The action remains legacy-direct and is not yet registered with the shared Dispatcher. Next: finish fault injection for backup/publication boundaries and define actionable recovery handling; only then migrate the TUI callsite. Provider switching, artifact generation/update, Panel synchronization and firewall operations remain out of scope.

PR #18 remains open, Draft, mergeable and unmerged. No VPS, Panel, firewall or production configuration was touched.


## Domain source publication fault matrix — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `12f8c040dd69bb96dfdfc78ff75440c333c02eab`.

Added and passed explicit fault-injection coverage for:
- Backup name collision and no-overwrite retry.
- Backup fsync failure before publication.
- Backup read-back failure after publication; the ambiguous backup is retained for inspection.
- Override atomic-replace failure; the old document remains unchanged.
- Post-replace read-back I/O failure; the operation returns `recovery_required` and preserves the candidate file.

The existing tests also cover stale-editor rejection, two concurrent editors with one shared old fingerprint, typed-plan digest binding, successful verified save, and effective-manifest failure after replacement.

Exact HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49341595316](https://github.com/brusvv/server-deployment/actions/runs/49341595316).
- PR Fast/static + Integration/filesystem: **PASS**, run [49341611399](https://github.com/brusvv/server-deployment/actions/runs/49341611399).
- PR Migration/API fixtures: **PASS**, run [49341611405](https://github.com/brusvv/server-deployment/actions/runs/49341611405).

The mutation remains legacy-direct. Do not register it with the shared Dispatcher until the recovery-reference/operator guidance is made actionable and the full review is complete. PR #18 remains Draft and unmerged. No VPS or production state was touched.


## Actionable source-editor recovery reference — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `e0ac5b78d02e4820503f19dae5d95c6ad33bb8d8`.

The typed `RECOVERY_REQUIRED` result now carries the exact override file path as its recovery reference, rather than only an opaque operation identifier. The operator message directs inspection of that file and the timestamped domain-sources backup directory before any retry. The code deliberately does not attempt an automatic rollback when publication may already have occurred.

Exact HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49342501717](https://github.com/brusvv/server-deployment/actions/runs/49342501717).
- PR Fast/static + Integration/filesystem: **PASS**, run [49342526062](https://github.com/brusvv/server-deployment/actions/runs/49342526062).
- PR Migration/API fixtures: **PASS**, run [49342525879](https://github.com/brusvv/server-deployment/actions/runs/49342525879).

The action remains legacy-direct pending final review and TUI-only Dispatcher migration. PR #18 remains Draft and unmerged. No VPS, Panel, firewall or production configuration was touched.


## Domain source editor — Dispatcher migration complete (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD: `3bbe91a7926d0877bd558297ce9e50a4daccce7f`.

- Registered `routing.sources.edit` as mutating, root-required, TTY-required and TUI-only.
- Dispatcher validates the empty argument contract, TTY and root before invoking the backend; the backend independently enforces TTY and root.
- Migrated the existing menu callsite to `management_action routing.sources.edit` without changing the label or menu layout.
- CLI route remains disabled.
- Registry and menu catalog record exact `SAVE` confirmation, state-fingerprint CAS, lock, verified backup publication, final verification and manual recovery inspection.
- Recovery-required is represented by exit code 2 and a concrete override-file recovery reference.
- Inventory: 28 registered actions (25 read-only, three mutating); 60 menu entries / 56 distinct IDs; 30 shared-dispatcher / 30 legacy-direct entries. Remaining legacy-direct: 29 mutating, one destructive.

Exact HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49343597593](https://github.com/brusvv/server-deployment/actions/runs/49343597593).
- PR Fast/static + Integration/filesystem: **PASS**, run [49343613745](https://github.com/brusvv/server-deployment/actions/runs/49343613745).
- PR Migration/API fixtures: **PASS**, run [49343613856](https://github.com/brusvv/server-deployment/actions/runs/49343613856).

Next: audit remaining mutating legacy-direct actions by resource lifecycle, then choose one bounded workflow. Do not bulk-migrate or combine unrelated Panel/firewall/provider actions. PR #18 remains Draft and unmerged. No VPS or production state was touched.


## Next mutating candidate audit — `routing.dlc.prepare` (2026-12-14)

Reviewed the existing Domain Sources menu callsite and backend.

- Menu callsite: `manage_domain_sources_menu` invokes `protection_manager.py prepare-dlc` directly.
- Backend: resolves the active manifest and calls `ensure_pinned_dlc_checkout()`.
- Existing protections: symlink rejection, origin allowlist, clean-tree requirement, fast-forward-only update, exact pinned commit verification, rollback to the previous commit on verification failure, cleanup of a newly created clone on failure.
- Main concern: when GitHub generation source is selected, `_load_generation_manifest()` may first synchronize the generation-source snapshot via `_sync_snapshot()`, then the same action prepares the separate DLC checkout. Neither Git fetch/checkout path currently has an exclusive lock.
- Missing lifecycle: typed plan/confirmation, lock over inspect/fetch/checkout, typed recovery-required result on rollback failure, and explicit resource boundaries for the two checkouts.

Recommendation: split generation-source snapshot synchronization from DLC checkout preparation before dispatcher migration. Then add a plan binding provider/repository/commit/target/current HEAD, exclusive locking, revalidation and fault/concurrency acceptance. No implementation change was made to this action.

Current branch inventory after the source-editor migration: 28 registered actions (25 read-only, three mutating); 60 menu entries / 56 distinct IDs; 30 shared-dispatcher / 30 legacy-direct entries. PR #18 remains Draft and unmerged.


## Pinned routing checkouts — implementation checkpoint 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact branch HEAD: `9dfa3aacf6c7ad225d274fca4b46906a6b81545b`.

Changes on this branch:
- `17fb863`: generation-source snapshot sync now has its own exclusive sibling lock; checkout uses the fetched immutable commit SHA instead of mutable `FETCH_HEAD`.
- `b2e384d`: DLC checkout has its own exclusive sibling lock; fetch precedes fast-forward ancestry validation; final checkout is pinned by exact SHA; failed restore or new-clone cleanup maps to `DLCCheckoutRecoveryRequired` with a concrete path.
- `51a4926`: local bare-Git tests for fetch/ancestry order, exact SHA, lock mode and dirty-tree refusal.
- `9dfa3aa`: fault-injection test for checkout failure followed by rollback failure.

CI on exact HEAD:
- Migration/API fixtures: **PASS**, run [49349835577](https://github.com/brusvv/server-deployment/actions/runs/49349835577).
- Push Fast/static + Integration/filesystem: **PENDING**, run [49349823629](https://github.com/brusvv/server-deployment/actions/runs/49349823629).
- PR Fast/static + Integration/filesystem: **PENDING**, run [49349835540](https://github.com/brusvv/server-deployment/actions/runs/49349835540).

Do not treat this as complete `routing.dlc.prepare` transactionalization. Both checkouts are serialized independently, but common immutable plans/results, two-resource orchestration/partial-state handling, process-level concurrency and full fault matrix remain open. The existing Domain Sources menu still calls `prepare-dlc` directly; Dispatcher registration and CLI exposure have not been added.

PR #18 remains open, Draft, unmerged. No production/VPS changes were made.


## Routing checkout CI and ActionPlan design checkpoint — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact code HEAD: `d5cfe756e2ad8afb8fcd3629c1683371d00a2d35`  
PR: [#18](https://github.com/brusvv/server-deployment/pull/18) — open, Draft, unmerged.

The corrected provider-prompt localization regression in commit `d5cfe75` is green on the exact HEAD:
- Push shell checks: **PASS**, run [49361281617](https://github.com/brusvv/server-deployment/actions/runs/49361281617); Fast/static and Integration/filesystem jobs both succeeded.
- PR shell checks: **PASS**, run [49361292223](https://github.com/brusvv/server-deployment/actions/runs/49361292223); Fast/static and Integration/filesystem jobs both succeeded.
- PR Remnawave user migration fixtures: **PASS**, run [49361292283](https://github.com/brusvv/server-deployment/actions/runs/49361292283).

The routing checkout audit confirms:
- Generation-source snapshot synchronization is protected by its own sibling flock and checks out the fetched immutable commit SHA.
- DLC checkout preparation is protected by a separate sibling flock, fetches the exact manifest pin before ancestry validation, rejects dirty/non-fast-forward states, and attempts rollback/cleanup on failure.
- `DLCCheckoutRecoveryRequired` already exposes the checkout path, but the current `prepare-dlc` CLI branch does not yet convert this exception into the common typed result.
- Important side effect remains: `_load_generation_manifest()` calls `prepare_generation_source()`; in GitHub mode that synchronizes the generation snapshot before the DLC checkout. The current menu still calls `prepare-dlc` directly.

Added the design gate in [ROUTING_DLC_PREPARE_ACTION_DESIGN.md](ROUTING_DLC_PREPARE_ACTION_DESIGN.md) and linked it from the roadmap. It specifies read-only plan resolution, immutable typed checkout observations, versioned digest compatibility, per-resource revalidation, explicit partial outcomes, multi-process concurrency/fault tests and TUI-only Dispatcher migration. This is a design/documentation checkpoint, not a claim that the workflow has been migrated.

Next implementation slice: add the versioned typed resource-observation contract with v1 golden-digest compatibility tests. Do not change `routing.dlc.prepare` execution or menu wiring until that contract and the two-resource plan/application boundaries are tested.

No VPS, Panel, node, service, firewall or production configuration was touched.


## Versioned resource plan contract — CI pending checkpoint (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Implementation HEAD at checkpoint: `eba1b52a012f5d1e60adcbd5ee108923dfa11206`  
PR #18 remains open, Draft and unmerged.

Added `ActionPlanV2` and typed `ResourceObservation` while retaining the existing v1 plan implementation. The v2 digest binds checkout identity and observed state. Added a golden digest fixture for v1 and v2 field-sensitivity/state-validation tests. `ActionResult.build` accepts either version.

CI observed at checkpoint:
- Push shell checks: run [49364575533](https://github.com/brusvv/server-deployment/actions/runs/49364575533), pending.
- PR shell checks: run [49364588013](https://github.com/brusvv/server-deployment/actions/runs/49364588013), pending.
- PR Migration/API fixtures: run [49364588192](https://github.com/brusvv/server-deployment/actions/runs/49364588192), PASS.

This is not yet an accepted implementation batch. Wait for Fast/static and Integration/filesystem to finish on the exact final code HEAD. No plan parser, resolver, execution, Dispatcher registration or menu migration is included yet.

No VPS, Panel, node, service, firewall or production configuration was touched.


## ActionPlan parser — accepted exact-HEAD checkpoint (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact implementation HEAD: `1ede6b64277c4da88770d3a2db0bf9a9d613cd89`  
PR #18: open, Draft, unmerged.

Commit: `1ede6b64277c4da88770d3a2db0bf9a9d613cd89` — **Add strict versioned action plan parser**.

Implemented:
- strict `action_plan_from_dict()` for schema v1 and v2;
- exact field-set enforcement, explicit integer schema dispatch and unknown-version rejection;
- typed parsing for `PlanTarget` and `ResourceObservation`;
- constructor invariant and canonical digest verification;
- v1/v2 round-trip, tampering, malformed schema/state and v1 golden-digest tests.

Exact-HEAD CI:
- Push shell checks run [49366527604](https://github.com/brusvv/server-deployment/actions/runs/49366527604): **PASS** — Fast/static and Integration/filesystem jobs.
- PR shell checks run [49366645474](https://github.com/brusvv/server-deployment/actions/runs/49366645474): **PASS** — Fast/static and Integration/filesystem jobs.
- PR migration/API fixtures run [49366645607](https://github.com/brusvv/server-deployment/actions/runs/49366645607): **PASS**.

Next: implement the read-only resolver for generation snapshot and pinned DLC observations. Keep planning separate from mutation: no target fetch/checkout, no side effects in either managed worktree, no Dispatcher/menu migration yet. Add isolated temporary remote-resolution cleanup tests and local-mode tests before proceeding to apply boundaries.

No VPS, Panel, node, service, firewall or production configuration was touched.


## ActionPlanV2 ownership and exact-HEAD CI checkpoint — 2026-12-14

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact implementation HEAD: `c90c9f63e7766c4b7214feaa90158ac3f8538937`  
PR [#18](https://github.com/brusvv/server-deployment/pull/18): open, Draft, unmerged.

Commit: `c90c9f63e7766c4b7214feaa90158ac3f8538937` — **Support per-resource ownership in ActionPlanV2**.

- Added `ownership_by_resource` to `ActionPlanV2.build()`, allowing each typed resource target to declare its own ownership without changing the existing default ownership behavior.
- The mapping must cover exactly the plan's resource IDs; missing and extra IDs are rejected.
- Added mixed-ownership and parser round-trip tests. The intended prepare plan can now represent the generation snapshot as `external` in local-source mode while keeping the pinned DLC checkout `managed`.
- This is still a contract-only increment: no resolver, apply orchestration, Dispatcher registration or menu migration is included.

Exact-HEAD CI:
- Push shell checks run [49367446878](https://github.com/brusvv/server-deployment/actions/runs/49367446878): **PASS** — Fast/static job [151930975640](https://github.com/brusvv/server-deployment/actions/runs/49367446878) and Integration/filesystem job [151930976112](https://github.com/brusvv/server-deployment/actions/runs/49367446878).
- PR shell checks run [49367461241](https://github.com/brusvv/server-deployment/actions/runs/49367461241): **PASS** — Fast/static job [151930930885](https://github.com/brusvv/server-deployment/actions/runs/49367461241) and Integration/filesystem job [151930931277](https://github.com/brusvv/server-deployment/actions/runs/49367461241).
- PR Migration/API fixtures run [49367461339](https://github.com/brusvv/server-deployment/actions/runs/49367461339): **PASS**, job [151930930952](https://github.com/brusvv/server-deployment/actions/runs/49367461339).

Next: implement the strictly read-only resolver specified in [ROUTING_DLC_PREPARE_ACTION_DESIGN.md](ROUTING_DLC_PREPARE_ACTION_DESIGN.md). Resolve GitHub branch/manifest data in isolated temporary storage; local generation source remains external and read-only; inspect managed targets independently; clean temporary material on every path and fail closed on cleanup ambiguity. Do not fetch or checkout either managed target during plan construction.

No VPS, Panel, nода, service, firewall or production configuration was touched.


## Read-only routing DLC resolver — exact-HEAD CI accepted (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Code HEAD reviewed: `903b3380f126dbced0fa52b7007b0b613b6a8635`  
PR #18: open, Draft, unmerged.

Added a read-only `routing.dlc.prepare` resolver and fast-suite tests. GitHub source manifest resolution occurs in isolated temporary storage and resolves an immutable commit SHA. The resolver inspects the generation snapshot and pinned DLC checkout without fetching, checking out, creating or modifying either target. Local generation source has external ownership; managed GitHub snapshot and DLC checkout have managed ownership.

Additional regressions cover temporary cleanup failure, path normalization, DLC origin mismatch and dirty DLC checkout observation without mutation. The test fixture strings were normalized to actual newline characters in the following documentation/test-only commit.

Exact-HEAD CI for code HEAD `903b3380...`:
- Push Fast/static: **PASS**, job [152010592202](https://github.com/brusvv/server-deployment/actions/runs/49389801106/job/152010592202).
- Push Integration/filesystem: **PASS**, job [152010592987](https://github.com/brusvv/server-deployment/actions/runs/49389801106/job/152010592987).
- PR Fast/static: **PASS**, job [152010550455](https://github.com/brusvv/server-deployment/actions/runs/49389790184/job/152010550455).
- PR Integration/filesystem: **PASS**, job [152010550852](https://github.com/brusvv/server-deployment/actions/runs/49389790184/job/152010550852).
- PR Migration/API fixtures: **PASS**, run [49389800924](https://github.com/brusvv/server-deployment/actions/runs/49389800924).

Next: establish lock-time revalidation using the existing lock identity for each resource; then add process-level concurrency tests, separate apply boundaries, partial results and recovery mapping. No Dispatcher or menu migration yet. No mutating CLI route. No VPS, Panel, нода, service, firewall or production configuration touched.


## routing.dlc.prepare — immutable resolver and lock revalidation (2026-12-14)

Active branch: `feature/mtproxyl-haproxy-nginx-inspector`  
Exact code HEAD: `69fc1098de43128d2a61419e4022117fdb07fb1b`.

The read-only resolver, typed resource observations, strict plan parser and lock-time revalidation are present. GitHub generation source resolution now uses the selected `refs/remotes/origin/<branch>` ref, validates a full commit SHA, and checks out that immutable SHA in the temporary clone. This fixes the local bare-remote regression without relying on `FETCH_HEAD`.

Exact-HEAD CI:
- Push Fast/static + Integration/filesystem: **PASS**, run [49397641996](https://github.com/brusvv/server-deployment/actions/runs/49397641996), jobs [152038490085](https://github.com/brusvv/server-deployment/actions/runs/49397641996/job/152038490085) and [152038490915](https://github.com/brusvv/server-deployment/actions/runs/49397641996/job/152038490915).
- PR Fast/static + Integration/filesystem: **PASS**, run [49397658134](https://github.com/brusvv/server-deployment/actions/runs/49397658134), jobs [152038543340](https://github.com/brusvv/server-deployment/actions/runs/49397658134/job/152038543340) and [152038542663](https://github.com/brusvv/server-deployment/actions/runs/49397658134/job/152038542663).

The next bounded slice is a regression proving that the generation snapshot and DLC checkout locks are independent, followed by apply orchestration with lock retention across mutation and typed partial/recovery outcomes. Do not migrate the menu or register the action in Dispatcher before the apply/fault matrix is accepted.

PR #18 remains open, Draft and unmerged. No VPS, Panel, нода, service, firewall or production configuration was touched.


## routing.dlc.prepare — apply-boundary audit (2026-12-15)

Exact reviewed HEAD: `51c1b94acd9ec12e2ef91c5a15fa7450395bdd5c`.

The generation and DLC lock-independence regression is complete and all three CI workflows on this exact HEAD passed (push shell, PR shell, PR Migration/API fixtures). Before implementing the executor, refactor the existing writer entry points to accept/retain the lock already acquired by `locked_resource_revalidation`; they currently reacquire their own flock and must not be called naively from inside the revalidation context. The executor must also revalidate selector/provider/override fingerprints, preserve per-resource partial outcomes, and map recovery exceptions to the common result contract. See the roadmap for the ordered next slice.

PR #18 remains open, Draft and unmerged. No VPS, Panel, нода, service, firewall or production configuration was touched.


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

## Current source audit — exact HEAD `57ca31edbd0e9474f0a486cfb721e6936b3e6dbe` (2026-12-15)

This section supersedes earlier current-state counts in this checkpoint. The branch advanced 29 commits from the previous audit HEAD `1bc4dd555674c006865415225cc71e8387461a30`. The current recursive tree contains 329 tracked blobs, including 94 Markdown files.

### Management UI / action inventory

Verified against the exact HEAD:

- `config/management-actions.json`: 28 registered actions — 25 read-only and three mutating.
- `config/management-menu-actions.json`: 60 menu callsites and 56 distinct action IDs.
- 30 callsites use `shared_dispatcher`; 30 remain `legacy_direct`.
- All catalogued read-only callsites are on the shared dispatcher.
- The remaining legacy callsites are 29 mutating and one destructive.
- The three registered mutating actions are `backup.create`, `routing.generation.source.select`, and `routing.sources.edit`. They remain TUI-only.
- `routing.sources.provider.select` and `routing.dlc.prepare` remain legacy-direct; neither has been migrated to the shared dispatcher.
- The registry and dispatcher remain separately maintained: the JSON is validated metadata, while the runtime allow-list is a handwritten Bash `case`. The CLI grammar remains a separate handwritten router.
- The target task-oriented menu is still a design direction. The implemented top-level menu has not yet been replaced.

### Typed action contracts and DLC prepare

Since the previous audit, the common contract has advanced:

- `ActionStatus.PARTIAL` is implemented with exit code 3.
- `ResourceOutcome` and `ActionResult.resource_outcomes` preserve independent per-resource success/failure/recovery state.
- `ActionPlanV2` binds typed resource observations, immutable desired commits, target paths, repository identity, observed HEAD/origin and worktree cleanliness.
- The new `lib/routing/dlc_prepare.py` is a read-only planner. It resolves both generation snapshot and pinned DLC checkout targets, inspects them without mutating target checkouts, and revalidates each target under the corresponding resource lock.
- Tests cover local/GitHub plan resolution, dirty and mismatched-origin states, symlink rejection, cleanup failure, independent locks, lock contention and stale-state rejection.

Important boundary: this is not yet a complete DLC prepare executor. The menu still calls `protection_manager.py prepare-dlc` directly. There is no registered `routing.dlc.prepare` action, no shared-dispatcher migration and no complete plan → confirm → apply → verify orchestration consuming the new planner. The planner's precondition fingerprints for generation/provider/override configuration are currently encoded as strings rather than typed, lock-revalidated file observations. The writer lock lease API and lock-time freshness checks still need to be resolved before apply.

### ResourceOutcome contract cleanup

The duplicate top-level `ResourceOutcome` definition reported by the preceding audit was removed in commit `9067f210c85aff5b595f99dd5f00137b3bff94cf`. The module now contains one authoritative definition. A static AST regression is being added to prevent duplicate top-level declarations.

The common result contract now preserves the legacy schema-v1 representation when no per-resource outcomes are present and uses schema v2 when those outcomes are serialized.

### Provider selection remains an unfinished mutation boundary

`routing.sources.provider.select` still calls `select_domain_source_provider()` directly. That backend updates provider configuration and source overrides in separate writes. A failure between those writes can leave a mixed provider/override state. It has no common multi-resource plan, lock/CAS spanning both files, journal or tested rollback/recovery contract. Do not migrate it by simply adding a dispatcher label; implement the multi-file transaction first.

### Exact-HEAD CI

At `57ca31edbd0e9474f0a486cfb721e6936b3e6dbe`:

- Push shell checks: **PASS**, run [49411179376](https://github.com/brusvv/server-deployment/actions/runs/49411179376).
- PR shell checks: **PASS**, run [49411164396](https://github.com/brusvv/server-deployment/actions/runs/49411164396).
- Remnawave user migration fixtures: **PASS**, run [49411179306](https://github.com/brusvv/server-deployment/actions/runs/49411179306).

These are repository CI results only; they do not prove live VPS, public ingress cutover, Panel-side mutation or restore acceptance.

### Refactoring completion estimate

Estimated overall repository refactor completion: **about 45% (reasonable uncertainty range: 40–50%)**. This is a weighted engineering estimate, not a LOC or file-count ratio. It accounts for architecture foundations, completed read-only action migration, tested mutation pilots, remaining mutation lifecycle, CLI/TUI convergence, target navigation, configuration and ingress lifecycle work, restore/uninstall safety, and runtime acceptance.

Measured sub-indicators:
- shared-dispatcher coverage: 30/60 catalogued menu callsites (50%);
- mutating callsite migration: 6/35 mutating menu callsites (about 17%); 29 mutating callsites and one destructive callsite remain legacy-direct;
- registered action coverage: 28 actions, of which three are mutating and TUI-only;
- all catalogued read-only actions have been migrated, but full navigation/subprocess/external-tool coverage is not established.

The percentage must be revised after each substantial implementation batch. Do not interpret 45% as 45% of features being production-ready.


## routing.dlc.prepare — partial outcomes accepted; typed config observations next (2026-12-15)

Exact reviewed HEAD: `9067f210c85aff5b595f99dd5f00137b3bff94cf`.

- Duplicate `ResourceOutcome` definition removed.
- `PARTIAL` status and per-resource outcomes are present; legacy results retain schema-v1 serialization, results with resource outcomes use schema v2.
- Exact-HEAD CI: shell checks run [49412230972](https://github.com/brusvv/server-deployment/actions/runs/49412230972) — Fast/static **PASS**, Integration/filesystem **PASS**; migration/API run [49412230942](https://github.com/brusvv/server-deployment/actions/runs/49412230942) — **PASS**.
- PR #18 remains open, Draft and unmerged. No production changes.

Next: add unique top-level contract AST regression; add typed config observations as a new plan schema version without changing v1/v2 digests; implement no-follow config reads and absent-file markers; define lock-time config revalidation; then implement lease-aware exact-commit writers and the partial/recovery fault matrix. TUI/Dispatcher migration remains blocked until those tests pass.

 
## Current source checkpoint — exact branch HEAD `f6835ee21bd868cb2c7264a677b6224fb7a3090a` (2026-12-15)

This is the current handoff and supersedes the earlier current-state measurements at `57ca31e` and `decc083`. Older sections remain historical evidence.

### Branch, PR and CI

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- PR [#18](https://github.com/brusvv/server-deployment/pull/18): open, Draft, mergeable; its current base is `feature/sni-cutover-manager-design`.
- Current HEAD: `f6835ee21bd868cb2c7264a677b6224fb7a3090a`, commit `test(geoip): cover crash recovery across durable phases`.
- Recursive tree: 390 entries, 337 tracked blobs and 98 Markdown files.
- Exact-HEAD CI: push shell checks [49447902834](https://github.com/brusvv/server-deployment/actions/runs/49447902834), PR shell checks [49447911453](https://github.com/brusvv/server-deployment/actions/runs/49447911453), and Remnawave user migration fixtures [49447911545](https://github.com/brusvv/server-deployment/actions/runs/49447911545) all completed successfully. These are repository test results, not live VPS or client acceptance.

### Management UI / action inventory

- `config/management-actions.json`: 30 registered actions — 25 read-only and five mutating.
- `config/management-menu-actions.json`: 60 menu callsites and 56 distinct action IDs.
- 32 callsites use the shared dispatcher; 28 remain legacy-direct.
- All 24 catalogued read-only callsites use the shared dispatcher.
- The menu catalog has 35 mutating callsites: eight use the dispatcher and 27 remain direct. One destructive callsite remains direct and fail-closed.
- The eight migrated mutating callsites are: `backup.create`; four Generation source-selection callsites; `routing.sources.edit`; `routing.dlc.prepare`; and `routing.sources.provider.select`.
- All five registered mutating actions remain TUI-only. Mutating CLI exposure is still disabled.

The JSON registry and menu catalog remain metadata around handwritten Bash allow-lists; the CLI router is separately handwritten. The task-oriented target menu is not implemented. The catalog is still not a complete navigation, visibility/state-probe, subprocess or external-tool-handoff graph.

### Completed mutation workflows

**Pinned DLC preparation — `routing.dlc.prepare`.** The current menu callsite is on the shared dispatcher. The backend builds a versioned plan for the Generation snapshot and pinned DLC checkout, binds secure config/manifest observations and immutable desired commits, applies each resource under its own retained sibling lock, and verifies the exact resulting commit. Generation and DLC outcomes are preserved independently; a Generation success followed by a DLC failure is reported as `PARTIAL`, while ambiguous resource rollback/cleanup is `RECOVERY_REQUIRED`. Existing checkouts are guarded by fast-forward policy. This is not a cross-resource atomic transaction and has no durable operation journal; interruption is reconciled by building a fresh plan from observed state.

**GeoSite provider selection — `routing.sources.provider.select`.** The current menu callsite is on the shared dispatcher. Provider configuration and Client Whitelist overrides are treated as one reviewed two-file transaction: deterministic lock ordering, exact path/content fingerprints, staged candidates and verified backups, durable journal phases, read-back, rollback and recovery on the next apply. It does not rebuild the Client Whitelist artifact, synchronize Panel templates or change firewall state.

**Client Whitelist artifact pair.** The artifact and provenance sidecar now have a dedicated local transaction with a journal, staged publication, read-back, rollback/recovery and no-follow override reads. This is only the local artifact pair. The full Generation/DLC/provider/manifest/manual-source/RU-zone input set is not yet captured under one typed preview plan and continuous lock lease; Panel template synchronization is a separate resource. The update action remains legacy-direct, and its partial-result semantics still need to distinguish local publication from Panel synchronization.

### GeoIP / GeoSite separation

- GeoIP is explicitly the Xray-compatible `geoip.dat` binary, not a CIDR list or RU-zone snapshot. GeoIP and GeoSite have independent formats, schemas, provider state and provenance.
- `lib/routing/geoip_provider.py` provides Xray GeoIPList protobuf validation, release/asset/checksum verification, available-tag enumeration and a read-only digest-bound preview plan. The built-in source is XTLS/Xray-rules-dat with explicit Lite/Full assets.
- `lib/routing/geoip_cache.py` provides an isolated journaled transaction for the private GeoIP provider document plus a managed cache artifact. It revalidates the preview, stages and verifies both resources, fsyncs durable state, rolls back or reports recovery-required, and can reconcile interrupted transactions.
- The result explicitly reports `runtime_active: false`. There is no GeoIP action in the action registry/menu and no CLI/dispatcher exposure. The cache is not installed into the effective Xray/Remnawave Resource Directory; there is no Config Profile mutation or service reload.

The GeoIP orphan cleanup currently removes only matching private, regular, single-link, owner-owned stage/backup/restore files older than 24 hours, under the GeoIP lock, and considers at most 128 matching candidates per target directory. The current loop does not impose a separate hard limit on all unrelated directory entries traversed; this remains a small bounded-scan hardening item, not a reason to describe the cleanup as a general temp-file cleaner.

### Architecture and remaining gaps

- The routing control-plane target and workstream docs are design artifacts. They define typed source/client/capability models, per-target deployment outcomes and control-plane boundaries; they are not yet a unified runtime compiler/deployer.
- The legacy top-level management menu remains. TUI/CLI workflow convergence, registry-derived dispatch and screen-only presentation are incomplete.
- Configuration source-of-truth migration is incomplete; legacy `*.env` readers/writers remain.
- The 27 remaining mutating legacy callsites include Client Whitelist update/reconcile/apply/disable, Response Rules, Server Guard/nftables apply, source-update operations, HAProxy/Xray inbound setup, WARP, Bridge, Remnawave API setup and user migration.
- Component uninstall and backup restore remain fail-closed. Ownership proof, staged restore, recovery and disposable-VM acceptance are still required.
- MTProxyL/HAProxy runtime inspector and isolated PROXY v1/v2 acceptance do not prove a full VLESS/REALITY handshake, production Nginx client-IP preservation, public :443 cutover or live traffic.

### Updated completion estimate

Estimated overall repository refactor completion: **about 50% (reasonable uncertainty range: 47–53%)**. This is a weighted engineering estimate, not a LOC, file-count or action-count ratio. It is up from the previous 45% estimate because two additional high-risk mutation workflows are now plan/recovery-gated and migrated to the shared dispatcher, and the isolated GeoIP provider/cache backend has gained crash-recovery coverage. The remaining half is substantial: most mutating callsites, CLI/TUI convergence, target navigation, full Client Whitelist orchestration, runtime activation, configuration/ownership work, restore/uninstall and disposable-environment acceptance remain incomplete.

### Recommended next implementation order

1. Complete the Client Whitelist build plan: bind all source inputs and exact parsed bytes; acquire a documented ordered lock lease through expansion and local publication; then model Panel synchronization as a separate outcome and migrate the action.
2. Finish GeoIP journal fault injection/path-race review, then add inspect/preview/apply/recover action contracts without enabling runtime activation. Runtime Resource Directory integration must be a separate audited change.
3. Continue the mutation inventory by resource lifecycle; do not bulk-migrate legacy actions or expose mutating CLI routes prematurely.
4. Unify TUI/CLI dispatch and normalized result rendering, then implement the agreed task-oriented navigation.
5. Finish configuration source-of-truth and ownership contracts; keep restore/uninstall disabled until their recovery gates pass.
6. Run disposable-VM, live Panel/API, two-node cascade and real client-traffic acceptance separately from repository CI.

No VPS, Panel, node, service, firewall or production configuration was changed as part of this repository checkpoint.


## Current branch checkpoint — exact code/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

This dated checkpoint supersedes the older current-state claims above. Historical sections are retained as evidence and must be read at their stated source SHAs. The source audit below is bound to the exact code/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163`; subsequent commits made solely to update audit documents do not change that implementation baseline.

### 1. Repository snapshot, branch and PR

- Repository: `brusvv/server-deployment`.
- Audited branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Exact source/test HEAD: `2ca41cc3addb35bbd9dc5502fbb79154839df163` — `Add descriptor-relative GeoIP journal staging primitives`.
- PR [#18](https://github.com/brusvv/server-deployment/pull/18): **OPEN**, **DRAFT**, **MERGEABLE**; base branch: `feature/sni-cutover-manager-design`; not merged.
- Since the previous implementation checkpoint `f6835ee21bd868cb2c7264a677b6224fb7a3090a`, the branch is 71 commits ahead and zero behind. The commit delta is not a progress metric: it includes audit docs, test fixtures and narrow hardening slices as well as code.
- The recursive source tree at the audited HEAD contains 393 entries.

### 2. Changes since the previous implementation checkpoint

The substantive code/test deltas in this interval are concentrated in two areas:

1. **Management result handling.** The TUI `manage_run()` wrapper now recognizes `RECOVERY_REQUIRED` for the four plan-driven actions that can publish state before an error: Generation source selection, source override editing, DLC preparation and provider selection. A focused regression invokes the real Bash wrapper and verifies that unrelated exit-code-2 results remain ordinary failures.
2. **GeoIP filesystem hardening.** Added a transaction-scoped `GeoIPTransactionFS` with pinned no-follow directory descriptors and descriptor-relative file/lock/fsync primitives. Added nonblocking FIFO handling, basename validation, private owner/single-link checks, bounded regular-file reads, exclusive writes, descriptor-relative rename/unlink/stat and journal-stage publication helpers. Added path-substitution, lock, FIFO, I/O and injected journal-publication regressions.

Other changes in this interval add or refresh documentation, action-contract assertions and tests. Do not count those as completed product workflows. In particular, no broad ingress, backup-restore, ownership-removal, Client Whitelist or live cascade workflow became production-accepted in this interval.

### 3. Management UI / CLI — exact metrics

| Measure | Audited value |
|---|---:|
| Registered actions | 30 |
| Registered read-only / mutating | 25 / 5 |
| Unique Bash dispatcher action cases | 30 |
| Catalogued menu rows / menu keys | 60 / 60 |
| Distinct action IDs in menu catalog | 56 |
| Shared-dispatcher / legacy-direct menu rows | 32 / 28 |
| Read-only / mutating / destructive menu rows | 24 / 35 / 1 |
| Read-only rows on shared dispatcher | 24 / 24 |
| Mutating rows on shared dispatcher | 8 / 35 |
| Mutating legacy-direct rows | 27 / 35 |
| Destructive legacy-direct rows | 1 / 1 |
| Unique action IDs exposed by the management CLI | 25 |
| Mutating CLI action IDs | 0 |

The 30 registered IDs match 30 unique cases in the handwritten allow-listed Bash dispatcher. The 25 unique CLI IDs are read-only; all five mutating registered IDs remain unavailable through the public management CLI. Eight migrated menu rows represent five mutating IDs because Generation source selection has four menu entries.

The catalog remains a logical menu-action inventory, not the complete runtime graph. Source files contain repeated `manage_run` expressions for two mutually exclusive rollback branches and re-use of the source-list label in separate screens. Tests check catalog label presence and contract consistency, not every navigation edge, visibility/state probe, subprocess or external-tool handoff. The actual home menu remains the legacy nine-choice layout. The agreed task-oriented seven-area navigation is not implemented. JSON metadata, Bash dispatcher, CLI parser and screen handlers remain separately maintained; the registry is not an executable source of truth.

### 4. What is actually implemented

**Action contracts.** `lib/management/action_contracts.py` contains versioned `ActionPlan` contracts, resource observations, per-resource ownership, typed configuration-file observations, digests, strict parsing, `ResourceOutcome` and `ActionResult`. Statuses include `PARTIAL` and `RECOVERY_REQUIRED`. These contracts are used by some workflow pilots; they are not yet universal across all mutations.

**Accepted mutation pilots.**

- `backup.create`: private operation lock/journal, staged archive creation, archive validation and digest/read-back, publication and journal reconciliation. This is a configured-files backup, not a full machine image. Restore remains disabled.
- `routing.generation.source.select`: typed plan, explicit confirmation, lock-time state comparison and compare-and-swap config publication.
- `routing.sources.edit`: candidate digest bound to the plan, explicit confirmation, backup, revalidation/read-back and recovery-required result for ambiguous publication/rollback.
- `routing.dlc.prepare`: immutable Generation/DLC observations and desired revisions, separate per-resource locks and exact commit verification, independent outcomes and `PARTIAL` / `RECOVERY_REQUIRED`. It is not a cross-resource atomic commit and has no durable operation journal.
- `routing.sources.provider.select`: deterministic lock order and journaled two-file transaction for provider configuration plus Client Whitelist override, with staged candidates, verified backups, read-back, rollback and recovery.

The remaining 27 mutating catalog rows still call legacy paths directly. They include Client Whitelist update/enable/disable/reconcile and API setup; Response Rules; Xray Server Guard/nftables apply, update and rollback; routing source-update schedule/run/approve/rollback; Remnawave API/user operations; HAProxy bootstrap/Xray inbound; WARP and Bridge. Do not migrate them to a dispatcher merely to increase the coverage ratio.

### 5. Routing control plane and GeoIP / GeoSite

**GeoSite / domain sources.** Source-provider selection now has a journaled two-file config transaction. Generation source selection and pinned DLC preparation have their own typed workflows. The Client Whitelist artifact and provenance sidecar have a dedicated local transaction and read hardening. However, the complete input set (Generation/DLC/provider/manual overrides/RU-zone and exact parsed source bytes) is not yet captured under one typed preview and continuous lock lease through expansion and local publication. Remnawave template synchronization remains a separate side effect and needs explicit per-resource outcomes and `PARTIAL` recovery semantics. The full routing-control-plane target remains an architectural design, not one end-to-end runtime compiler/deployer.

**GeoIP.** The independent Xray GeoIP provider validates Xray GeoIPList protobuf data, release asset/checksum metadata, tags and digest-bound preview. The private config/cache transaction has strict journal validation, phase invariants, digest checks, backups, rollback/recovery and substantial fsync/fault-injection coverage. The new `GeoIPTransactionFS` helper pins private state/routing/sources/cache/transaction directory FDs, rejects symlink/path substitution and provides descriptor-relative lock/read/write/rename/unlink/stat/list/fsync operations. `geoip_cache.py` now has `_tx_write_stage(fs, ...)` and `_tx_write_journal(fs, ...)` helpers, with tests.

**Critical GeoIP limitation:** the active `apply_geoip_preview_plan()` / `recover_geoip_cache_transaction()` lifecycle still uses `Path` and path-based lock, journal read/write, target observation, backup/stage, publication, rollback, recovery and orphan-cleanup operations. The new descriptor-relative writers are helper-level tests and are not yet called from the active lifecycle. Do not claim transaction-level TOCTOU closure. The next GeoIP change must migrate all these operations together through one retained descriptor context, not a partial mixture. GeoIP remains isolated, not registered as a management action, does not update the live Xray Resource Directory or Panel, and reports `runtime_active: false`.

### 6. Ingress, MTProxyL, HAProxy, Xray, Nginx/WEB and cascade

- The repository contains HAProxy bootstrap inspection and provider discovery, MTProxyL runtime inspector, WEB preflight/offline-render checks, Xray inbound and PROXY Protocol contracts, and separate runtime-evidence helpers.
- CI installs a real HAProxy binary and the official Xray core for isolated PROXY Protocol wire tests. The HAProxy wire test verifies emitted PROXY data and the Xray receiver test verifies protocol parsing on an isolated local stream. This is stronger than mocks but is not a public VLESS/REALITY, TLS or client-traffic acceptance test.
- The tests do not establish live WEB/ACME/certificate lifecycle, complete SNI cutover and rollback, all external-HAProxy modes, production Nginx client-IP preservation, public :443 operation or actual end-to-end user traffic.
- MTProxyL runtime/preflight/offline-render checks are not equivalent to a live external provider transition or a production service restart.
- WARP/MASQUE has local/unit coverage, not live egress/Panel acceptance.
- Cascade audit and bridge adapters exist, but no verified two-node A→B cascade with a real client connection is accepted at this checkpoint.

### 7. Backup / restore / ownership / uninstall

- Backup archive creation uses a private append-only operation journal, exclusive lock, staging, archive validation and digest verification; ambiguous publication is journaled for reconciliation. The backup scope is the configured backup manifest, not the entire VPS or all runtime state.
- Backup restore is deliberately disabled before extraction. It explicitly states that no files were changed because safe no-follow staged extraction with rollback/recovery is not implemented.
- Ownership ledger schema/store supports no-follow opens, identity/owner/mode/link checks, locking, compare-and-swap and atomic fsync publication. This proves the ledger store, not end-to-end ownership registration for every component.
- The component-removal workflow inventories Compose files, systemd services and configured paths, then stops before confirmation or side effects because ownership cannot yet be proven. Keep it fail-closed.
- Self-uninstall is a separate explicitly confirmed destructive path; it is not proof of safe removal of installed components/services. Preserve its distinct semantics and backup retention behavior.

### 8. Test manifest and exact-HEAD CI

The current `tests/test-manifest.json` contains **80 entries: 50 fast and 30 integration**. A path-by-path check found every manifest entry referenced by `tests/ci-fast.sh` or `tests/ci-integration.sh`; Fast/static also runs manifest validation. Current evidence levels include unit/static contracts, local config/filesystem/Git fixtures, PTY tests, mocked commands/Docker, local fault injection, and isolated real HAProxy / Xray PROXY Protocol wire receivers.

Exact source/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163`:

- Push shell checks: **PASS**, [run 49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721). Both Fast/static and Integration/filesystem jobs completed successfully.
- PR shell checks: **PASS**, [run 49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857). Both Fast/static and Integration/filesystem jobs completed successfully.
- Remnawave user migration fixtures: **PASS**, [run 49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881).

There were no failed, cancelled, queued or in-progress jobs in these three exact-HEAD runs. No workflow-dispatch run was returned for this SHA. CI acceptance is limited to the configured repository/local suite. Manifest-defined acceptance outside CI still includes disposable VM, live API/Panel, restore recovery under VM fault, live ingress/certificate lifecycle, WARP egress, live routing/subscription template/firewall application, two-node cascade and real client traffic. Those are **not run / not accepted** by the listed workflows.

### 9. Weighted readiness and remaining work

Overall architecture-refactor readiness is estimated at **51% (uncertainty 47–55%)**, approximately **49% remaining**. This changes the previous `f6835ee` estimate of about 50% by only one percentage point. The increase recognizes the TUI recovery-result correction and additional tested GeoIP descriptor-relative primitives. It does not award complete transaction safety for GeoIP because its active lifecycle remains pathname-based. The 71-commit distance is not used as a progress metric.

| Direction | Weight | Readiness | Weighted points |
|---|---:|---:|---:|
| Architecture and layer boundaries | 10% | 55% | 5.50 |
| Shared contracts and models | 8% | 68% | 5.44 |
| Configuration and state management | 10% | 40% | 4.00 |
| Management UI/CLI convergence | 10% | 55% | 5.50 |
| Read-only action layer | 6% | 95% | 5.70 |
| Mutating lifecycle | 12% | 43% | 5.16 |
| Transactions and recovery | 12% | 55% | 6.60 |
| Routing control plane | 10% | 42% | 4.20 |
| Ingress and integrations | 8% | 45% | 3.60 |
| Ownership and security | 5% | 45% | 2.25 |
| Backup and restore | 4% | 55% | 2.20 |
| Runtime acceptance | 5% | 15% | 0.75 |
| **Total** | **100%** |  | **50.90 ≈ 51%** |

The highest-confidence progress is read-only dispatcher/CLI coverage and several bounded resource-specific mutation pilots. The largest remaining blockers are complete Client Whitelist orchestration, the legacy mutation surface, configuration-source convergence, full GeoIP dirfd transaction integration, ownership registration, restore, task-oriented TUI/CLI convergence and runtime acceptance.

### 10. Prioritized continuation

**P0 — security and data integrity**

1. Finish GeoIP's complete descriptor-relative apply/recovery lifecycle in one transaction-scoped context; preserve locks, phases, CAS/digests, fsync/read-back, rollback/recovery, hard-link and bounded orphan cleanup. Add deterministic substitution/fault/FD-close tests and rerun exact-HEAD CI. Do not mix pathname and descriptor-relative operations.
2. Keep component deletion disabled until creation/adoption paths register reliable ownership identity. Keep backup restore disabled until no-follow staged extraction, journal, rollback and recovery are accepted.
3. Preserve ambiguous stage, backup and journal material whenever publication/recovery state is uncertain.

**P1 — complete high-value workflows**

1. Build the all-input Client Whitelist preview plan and retained lock lease through local artifact+provenance publication; model Remnawave synchronization as a separate outcome, with explicit partial/retry/recovery semantics. Only then migrate its TUI entrypoint to the dispatcher.
2. Implement independent resource lifecycle contracts for Client Protection enable/disable/reconcile.
3. Convert source update schedule/run/approve/rollback to pinned, plan-bound, confirmed, revalidated and recoverable operations.
4. Complete one documented ingress topology at a time (embedded HAProxy/MTProxyL/Xray/WEB), with SNI, PROXY Protocol, TLS/certificate, service and rollback acceptance. Do not infer external HAProxy parity.
5. Connect ownership-ledger writes to actual create/adopt paths before designing destructive removal.

**P2 — architecture and navigation convergence**

1. Mechanically align action registry, menu catalog, dispatcher and CLI route definitions without weakening the handwritten allow-list in the interim.
2. Extract TUI visibility/state probes and implement the task-oriented navigation after backend actions and evidence contracts are stable.
3. Migrate remaining mutation one by one only after complete plan/confirm/revalidate/apply/verify/recovery acceptance; no percentage-driven migration and no mutating CLI exposure early.
4. Continue configuration/state source-of-truth migration with compatibility and rollback tests.

**P3 — UX and debt**

Improve consistent result rendering, progress, operator recovery guidance, duplicate metadata and diagnostics. Optimize only against measured bottlenecks; prefer focused resource transactions to abstract universal transaction engines.

**Separate disposable-VM / live acceptance.** Repository CI is not a VPS sign-off. Before rollout, execute disposable-VM Standard/Extended install, upgrade/idempotency, backup/restore and interrupted-recovery, HAProxy SNI/ACME/WEB service lifecycle, Xray/PROXY Protocol, and ownership/uninstall scenarios. Then run nonproduction live Panel/API tests, live WARP/MASQUE egress, Client Whitelist template synchronization and a two-node Cascade A→B path with actual VLESS/REALITY user traffic. Save versions, image ID, configs, logs and rollback outcome as a separate acceptance record.

### 11. Operational boundary

This audit and its repository-documentation updates use GitHub repository APIs only. **No production VPS, Remnawave Panel, node, systemd service, firewall, Xray/HAProxy runtime or production configuration was accessed or changed.** PR #18 was not merged. The PR remains Draft.


## Current branch checkpoint — exact code/test HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

This section supersedes the earlier current checkpoint at 2ca41cc3addb35bbd9dc5502fbb79154839df163. Older checkpoints remain historical and are valid only for their stated SHAs.

### Branch, PR and CI

- Repository: brusvv/server-deployment.
- Branch: feature/mtproxyl-haproxy-nginx-inspector.
- Exact source/test HEAD: 762ad4eff77e848574586807f0e0071542355ddf — Merge GeoIP descriptor-relative transaction lifecycle.
- Since the previous source/test checkpoint 2ca41cc3addb35bbd9dc5502fbb79154839df163, the branch advanced 102 commits. The delta contains implementation, tests, documentation and merges; commit count is not a progress metric.
- PR #18: OPEN, DRAFT, MERGEABLE; base feature/sni-cutover-manager-design; not merged.
- GeoIP lifecycle PR #30: CLOSED / MERGED into this branch on 2026-12-16.
- Recursive tree: 395 entries, 342 blobs, 102 Markdown files.

Exact-HEAD CI:
- Push shell checks: PASS, run [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104) — Fast/static and Integration/filesystem both succeeded.
- PR shell checks: PASS, run [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529) — Fast/static and Integration/filesystem both succeeded.
- Remnawave user migration fixtures: PASS, run [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

These runs validate repository CI only, not live VPS, Panel/API, disposable-VM, public ingress or client traffic.

### Changes since 2ca41cc

The principal implementation delta is completion of the GeoIP descriptor-relative transaction lifecycle:

- GeoIPTransactionFS pins the private state root and managed routing, sources, cache and geoip-transactions directories through no-follow directory descriptors.
- Both public entry points — apply_geoip_preview_plan() and recover_geoip_cache_transaction() — use one pinned filesystem context and one descriptor-relative lock per operation.
- Active apply/recovery uses descriptor-relative reads, locks, stage/backup creation, journal read/write, rename, unlink, metadata checks, fsync, read-back, rollback, recovery and orphan cleanup.
- The previous pathname-based transaction helper implementations were removed. Regression tripwires reject accidental reintroduction/use.
- Added root/child directory substitution, lock/target substitution, FD closure, lock contention/recovery, uncertain journal publication and fsync, rollback retry, COMMITTED cleanup retry and bounded directory-enumeration tests.
- Orphan cleanup enumerates at most 4,096 names per target directory and processes at most 128 matching candidates. Candidates must be regular files, effective-UID-owned, single-link, private and older than 24 hours.
- TUI manage_run() now displays RECOVERY_REQUIRED for all four registered plan-driven mutations; unrelated exit-code-2 actions remain ordinary failures.

### Current Management UI / CLI metrics

| Measure | Current |
|---|---:|
| Registered actions | 30 |
| Registered read-only / mutating | 25 / 5 |
| Unique Bash dispatcher cases | 30 |
| Menu rows / menu keys | 60 / 60 |
| Distinct menu action IDs | 56 |
| Shared-dispatcher / legacy-direct rows | 32 / 28 |
| Read-only / mutating / destructive rows | 24 / 35 / 1 |
| Read-only rows on dispatcher | 24 / 24 |
| Mutating rows on dispatcher | 8 / 35 |
| Mutating legacy-direct rows | 27 / 35 |
| Destructive legacy-direct rows | 1 / 1 |
| Unique CLI action IDs | 25 |
| Mutating CLI action IDs | 0 |

All five registered mutating actions remain TUI-only. GeoIP is not registered as an action and is not included in dispatcher metrics. The legacy nine-choice home menu remains; target task-oriented navigation is not implemented. JSON registry/catalog, handwritten Bash dispatcher, CLI parser and screen handlers remain separate contracts rather than one executable source of truth.

### GeoIP status — backend transaction complete, runtime integration absent

Completed backend scope:
- Xray GeoIPList protobuf validation, release/asset/checksum verification, available-tag enumeration and a digest-bound preview plan.
- Separate private transaction for routing/sources/geoip-provider.yaml and managed routing/cache/geoip.dat.
- One retained pinned-FD context and lock across recovery, freshness checks, staging, backup, journal, publication, read-back, rollback and cleanup.
- Durable journal phases and recovery semantics; ambiguous publication/rollback retains recovery material; a verified COMMITTED pair is not rolled back merely because cleanup later fails.
- Bounded FD-relative orphan enumeration, hard-link, owner/mode checks and fail-closed behavior when required filesystem capabilities are unavailable.
- GeoIP and GeoSite remain independent; Client Whitelist state is outside this transaction.

Explicit limits:
- The operation reports runtime_active: false.
- There is no GeoIP action registry entry, menu option, management CLI route or user-facing inspect/preview/apply/recover flow.
- The cache is not installed into the effective Xray/RemnaNode Resource Directory; active runtime path, mount persistence and ownership policy remain unverified.
- No Config Profile mutation, Panel update, container/service restart or runtime Xray activation is performed.
- Pinned directory descriptors protect against pathname/parent-entry substitution after pinning. They do not defend against a hostile process running under the same effective UID and therefore the same discretionary-access principal.

### Remaining architecture and workflow gaps

- Client Whitelist update remains legacy-direct. The local artifact + provenance-sidecar transaction exists, but all Generation/DLC/provider/manifest/manual-source/RU-zone inputs are not yet bound to one all-input plan and retained lock lease through expansion/publication. Panel template synchronization is separate and needs explicit PARTIAL/retry outcomes.
- The 27 remaining mutating legacy-direct callsites and one destructive callsite remain outside the shared dispatcher.
- TUI/CLI convergence, registry-derived dispatch, complete navigation/state-probe inventory and the target task-oriented menu remain incomplete.
- Configuration source-of-truth migration is incomplete; multiple legacy *.env readers/writers remain.
- Ownership registration/adoption is incomplete. Component removal remains fail-closed.
- Backup restore remains disabled; safe staged no-follow extraction, journal, rollback and recovery are not implemented.
- Ingress inspectors and isolated real HAProxy/Xray PROXY wire tests do not establish live WEB/ACME, public :443 cutover, production Nginx client-IP preservation, VLESS/REALITY handshake or real client traffic.
- Two-node Cascade A→B and live WARP/MASQUE egress remain unaccepted.

### Updated weighted readiness

Overall repository refactor readiness is estimated at 52% (uncertainty range 48–56%), approximately 48% remaining. This is a weighted engineering estimate, not a LOC, file-count, commit-count or number-of-tests ratio.

The estimate increases from 51% because the GeoIP parent-directory TOCTOU gap was closed in the active apply/recovery lifecycle and accepted by exact-HEAD Fast/static and Integration/filesystem CI, including crash/fault/FD-closure coverage. The increase is deliberately modest: GeoIP is still not a management action and does not activate the runtime database. The legacy mutation surface, Client Whitelist orchestration, configuration/state convergence, ownership, restore, navigation and live acceptance remain large unfinished areas.

| Direction | Weight | Readiness | Weighted points |
|---|---:|---:|---:|
| Architecture and layer boundaries | 10% | 55% | 5.50 |
| Shared contracts and models | 8% | 68% | 5.44 |
| Configuration and state management | 10% | 40% | 4.00 |
| Management UI/CLI convergence | 10% | 55% | 5.50 |
| Read-only action layer | 6% | 95% | 5.70 |
| Mutating lifecycle | 12% | 43% | 5.16 |
| Transactions and recovery | 12% | 63% | 7.56 |
| Routing control plane | 10% | 44% | 4.40 |
| Ingress and integrations | 8% | 45% | 3.60 |
| Ownership and security | 5% | 45% | 2.25 |
| Backup and restore | 4% | 55% | 2.20 |
| Runtime acceptance | 5% | 15% | 0.75 |
| Total | 100% | | 52.06 ≈ 52% |

### Next implementation order

1. WL-01 — Client Whitelist all-input plan. Capture exact bytes/digests and present/absent fingerprints for Generation config/source, DLC manifest/checkout, GeoSite provider, overrides, manual domain/IP inputs and RU-zone snapshot. Preserve supported dirty local Generation inputs while rejecting changes after preview.
2. WL-02 — lock lease and local publication. Define deterministic lock order and retain relevant source locks across revalidation, expansion and artifact + provenance publication. Avoid nested same-flock reacquisition.
3. WL-03 — Panel synchronization outcome. Treat Panel template sync as a separate resource; preserve each outcome and return honest PARTIAL/retry/recovery state.
4. WL-04 — dispatcher migration. Move the Client Whitelist update entry only after the complete workflow and fault matrix pass.
5. Continue Client Protection enable/disable/reconcile and source-update workflows individually, with workflow-specific recovery.
6. Complete ownership registration/adoption and staged restore before any component-removal or restore enablement.
7. Converge registry/dispatcher/CLI and then implement task-oriented navigation.
8. Run disposable-VM, live Panel/API, full ingress and two-node/client-traffic acceptance as separate gates.

No production VPS, Panel, node, service, firewall, Xray/HAProxy runtime or production configuration was accessed or changed. PR #18 was not merged.


## CI follow-up — manifest metadata correction (2026-12-17)

The report-only HEAD `0d428205b37b871e3d1f9123e79a1e9f105a2596` exposed one Fast/static failure after the GeoIP manifest evidence label was changed. The validator rejected the unsupported value `local_filesystem_and_fault_injection`; Integration/filesystem and Remnawave Migration/API passed. This was a metadata schema mismatch, not a GeoIP implementation or test failure.

Corrected `tests/test-manifest.json` in commit `88cfeb5715ee11b492db3ade0251b06ec45017bc` to use the validator's supported `local_fixture_and_fault_injection` evidence level. The detailed notes still describe the descriptor-relative local filesystem and fault-injection coverage. The validator was not weakened and no tests were removed.

Exact corrected HEAD workflows are running:
- Push shell checks: [49966563800](https://github.com/brusvv/server-deployment/actions/runs/49966563800).
- PR shell checks: [49966569682](https://github.com/brusvv/server-deployment/actions/runs/49966569682).
- Remnawave migration/API fixtures: [49966569554](https://github.com/brusvv/server-deployment/actions/runs/49966569554).

Do not treat the corrected manifest as CI-accepted until all three workflows complete successfully on the final documentation HEAD. The implementation baseline `762ad4eff77e848574586807f0e0071542355ddf` remains fully green (runs 49945099104, 49935150529 and 49935150484).


## Current canonical integration checkpoint — 2026-12-23

This section supersedes earlier "current" snapshots in this file. Older
sections remain historical and are valid only for their pinned SHAs.

### Canonical ref and exact-head CI

- Repository: `brusvv/server-deployment`.
- Integration branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Exact canonical HEAD: `fd20e82d9c4c3113288413d65ba59bbdc16f8645`.
- HEAD merges PR #69, "feat: add read-only Config Profile readiness
  inspection"; first parent is #68 integration
  `4a9c82c5d77892058ce62302c63826c28d94bcf2`, second parent is PR #69 head
  `121ccffe1a3d1f81e7b413de3469425733bdb419`.
- Exact HEAD Push workflow [51198568238](https://github.com/brusvv/server-deployment/actions/runs/51198568238)
  completed SUCCESS. Both **Fast and static regressions** and
  **Integration and filesystem regressions** passed on this exact SHA.
- This is source/fixture CI evidence, not live VPS, Panel, Node, firewall,
  network, disposable-VM, public traffic or production acceptance.

### Integrated work since the 2026-12-17 source baseline

- **PR #47 merged**: self-uninstall bootstrap trust boundary rejects an
  untrusted `SD_ROOT` / bootstrap path before sourcing privileged helpers.
- **PR #63 merged**: shared Remnawave API token state/scope validation now
  fails closed; corrupt state is not silently treated as unconfigured, and
  replacing a Panel-rejected token requires explicit interactive approval.
  API behavior remains fixture-tested; no live Panel calls are claimed.
- **PR #67 merged**: Extended+ execution journal uses descriptor-relative,
  no-follow durable storage and records run/component transitions. The
  journal starts after previews and before the first component apply. Component
  applies keep their separate typed TTY confirmations. An uncertain failed
  component is recorded as `RECOVERY_REQUIRED` and blocks a new run.
  The journal does not yet capture component backup paths from child output
  and does not replace component-specific recovery.
- **PR #68 merged**: nftables Guard gained transactional Disable/Restore
  paths, exact owned-table identity/content checks, create-only recovery
  publication, conflict preservation and compensating rollback checks.
  Legacy snapshots that do not satisfy the strict restore contract remain
  rejected. This is **nftables Guard Restore**, not repository-wide
  Backup/Restore Apply.
- **PR #69 merged**: read-only, UUID-bound Config Profile inspection and
  profile acceptance; Server Guard uses an explicit profile identity. The
  Network Adapter check/dry-run remains read-only. Run mode preserves
  `MANUAL_REQUIRED` (exit 12) until manual Config Profile and live-Node
  hand-off are completed, preventing MTProxyL/HAProxy startup from being
  reported as fully ready. Adapter-dependent profiles remain `NOT_READY`
  until live Node hand-off is verified.

### Current action/menu inventory at exact HEAD

- `config/management-actions.json`: **34 registered actions** —
  29 read-only and 5 mutating; 25 registered actions have CLI entrypoints.
- `config/management-menu-actions.json`: **64 menu rows** and 60 distinct
  action IDs — 34 rows use the shared dispatcher and 30 remain legacy-direct;
  26 rows are read-only, 37 mutating and 1 destructive.
- The catalog remains metadata validated against handwritten Bash routing;
  it is not yet a unified executable source of truth. Mutating CLI exposure
  remains intentionally unavailable. The legacy-direct mutation surface,
  full navigation graph and installer/CLI/UI convergence are still open.

### Current PR and branch disposition

| PR | Current state | Exact head / evidence | Disposition |
|---|---|---|---|
| #70 Ownership + Client Whitelist reconciliation | OPEN / Draft | `244ef4f3b9eb1a0c3460528976e94526c10975a8`; exact Push and PR shell suites plus Client Whitelist candidate regressions passed; exact-head Codex re-review reported no major issues | Candidate only; not merged. VM-01…VM-08 and joint disposable-host acceptance remain NOT_RUN. |
| #71 AUD-06 GHCR resolver | OPEN / Draft | `2a3481065c23b5e05776dbd49d2dc7f4724233fc`; exact Push and PR shell suites passed | Candidate only; Compose digest admission, Git/archive/APT acquisition, Telemt pinning and post-install provenance read-back remain open. PR description still contains an older head value `6cb16c7...`; reconcile that stale evidence text before Ready. |
| #35 Ownership source workstream | OPEN | `e23648d84669f5d8c71e49361be7281d0cafbd5d` | Preserve while #70 and VM-acceptance dependencies remain unresolved. |
| #36 Client Whitelist source workstream | OPEN / Draft | `70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e` | Preserve while #70 and joint acceptance dependencies remain unresolved. |

PRs #67–#69, #47 and #63 are merged. PR #15 is closed without merge after
the 53-path source audit: no remaining required behavior was identified for
the current integration, while the legacy aggregate all-stage `--check`
proposal remains deferred. Do not copy or merge PR #15 wholesale. No branch
deletion is authorized by this checkpoint.

### Weighted readiness refresh

The updated integrated estimate is **53.88%, reported as 54% complete**
(uncertainty range **51–57%**). It counts only functionality integrated on
the canonical branch. Draft PR #70 and #71 are not counted as integrated
readiness.

| Engineering direction | Weight | Readiness | Weighted points |
|---|---:|---:|---:|
| Architecture and layer boundaries | 10% | 56% | 5.60 |
| Shared contracts and models | 8% | 68% | 5.44 |
| Configuration and state management | 10% | 40% | 4.00 |
| Management UI/CLI convergence | 10% | 57% | 5.70 |
| Read-only layer | 6% | 96% | 5.76 |
| Mutating lifecycle | 12% | 47% | 5.64 |
| Transactions and recovery | 12% | 68% | 8.16 |
| Routing control plane | 10% | 46% | 4.60 |
| Ingress and integrations | 8% | 46% | 3.68 |
| Ownership and security | 5% | 47% | 2.35 |
| Backup and Restore | 4% | 55% | 2.20 |
| Runtime acceptance | 5% | 15% | 0.75 |
| **Total** | **100%** | | **53.88 ≈ 54%** |

The increase from 52% recognizes the integrated Extended+ journal,
nftables Guard Disable/Restore, Config Profile readiness/manual hand-off,
shared-token fail-closed fix and uninstall bootstrap trust-boundary fix.
It does **not** award completion for the still-open Ownership/Client
Whitelist integration candidate, repository-wide Backup/Restore Apply,
full configuration cutover, standalone external HAProxy lifecycle or live
runtime acceptance.

### Remaining gates and next order

1. **AUD-06 / PR #71** — reconcile the stale head string in the PR body;
   complete independent exact-head review; continue beyond GHCR to immutable
   Git/archive/APT acquisition, digest-bound Compose rendering/admission and
   rollback, Telemt artifact pinning, and post-install RepoDigest/package
   provenance read-back.
2. **Ownership + Client Whitelist / PR #70** — preserve Draft state. Continue
   exact-head static review and offline fixtures only. VM-01…VM-08 and joint
   disposable-host scenarios remain NOT_RUN; do not merge until the separate
   VM gate and required authorization are satisfied. Keep #35/#36 as source
   references.
3. **nftables Guard compatibility** — keep strict rejection of snapshots that
   cannot be safely restored. Any legacy compatibility must be narrowly
   specified and adversarially tested; never weaken validation to accept
   arbitrary tables, files or hooks.
4. **Repository Backup/Restore Apply** — keep disabled until expected-inode
   CAS, independent durable journal, descriptor-relative staging/apply,
   rollback/recovery proof, fault injection and hard-reset VM acceptance pass.
5. Continue configuration source-of-truth migration, management TUI/CLI
   convergence and remaining mutation workflows only after their ownership,
   transaction and recovery contracts are explicit.
6. Treat disposable-VM, live Panel/Node, firewall, ingress, two-node cascade,
   real traffic, reboot persistence and production rollout as separate
   acceptance gates with explicit authorization.

No VPS, live Panel, live Node, production systemd, nftables/firewall apply,
Docker deployment, Restore Apply, disposable-VM or production operation was
performed during this refresh.


## Superseding live PR #71 update — 2026-12-23

The PR #71 branch advanced after the preceding checkpoint. Its current exact
HEAD is now `49deb010201d8621be9fda0823ed1124aa31fca4`, not the earlier
`2a348106...`. Do not treat CI from the earlier SHA as validation of this
newer head.

### Current PR #71 scope

- Extends the read-only OCI resolver from Docker Hub to allowlisted GHCR,
  validating registry manifests/indexes, selected platform config and
  content digests; only the expected GHCR blob redirect host is accepted.
- Adds `lib/egamesapi-digest-admission.py`: it verifies the exact pinned
  eGamesAPI commit/tree and six upstream source blobs, resolves seven OCI
  images, creates a private immutable dependency-lock record and patches the
  pinned Compose image references.
- The installer invokes this admission before starting the upstream
  eGamesAPI installer. If resolution, lock publication or patch validation
  fails, upstream execution is blocked.
- All six Compose `up` call sites are wrapped across four Compose source
  files. The wrapper renders Compose JSON once, validates those exact bytes
  against the lock and passes the same rendered JSON file to Compose, avoiding
  a second render of mutable YAML/.env input between admission and deployment.
- Added GHCR resolver and eGamesAPI digest-admission behavioral fixtures;
  the new digest-admission suite contains seven tests.

### Exact-head evidence and stale metadata

- Current PR head: `49deb010201d8621be9fda0823ed1124aa31fca4`.
- Exact Push run [51201184031](https://github.com/brusvv/server-deployment/actions/runs/51201184031):
  IN_PROGRESS at this checkpoint.
- Exact Pull Request run [51201193788](https://github.com/brusvv/server-deployment/actions/runs/51201193788):
  IN_PROGRESS at this checkpoint.
- The prior `2a348106...` CI results are historical and are not inherited.
- PR body is stale: it still cites `6cb16c7...` as the current head and
  describes only the GHCR resolver, omitting the new eGamesAPI digest-lock
  admission. Update the PR description and request independent review for
  the exact `49deb010...` head before Ready.
- PR metadata still records base `fd20e82...`; the canonical branch is now
  `9ec0e4f...`. The compare from current canonical to PR #71 is 7 commits
  ahead / 1 behind; the behind commit is the canonical report-only update.

This is meaningful AUD-06 progress, but remains unmerged and is not included
in the canonical 54% readiness score. It does not complete all dependency
provenance: Telemt pinning, the remaining Git/archive/APT acquisition paths,
post-install RepoDigest/package read-back and end-to-end runtime evidence
remain separate work. The candidate must be reviewed and its exact-head CI
must pass before any integration decision.


## Superseding PR #71 CI blocker update — 2026-12-23

This section supersedes the prior PR #71 status above. The canonical
Integration branch did not move during this verification.

### Canonical branch and report validation

- Current canonical branch:
  `feature/mtproxyl-haproxy-nginx-inspector`.
- Canonical HEAD: `6366827176acaff2c049bec2051c46e5bad844c0`.
- Exact Push workflow [51201558334](https://github.com/brusvv/server-deployment/actions/runs/51201558334)
  completed SUCCESS on this SHA. Fast/static and Integration/filesystem
  regressions both passed.
- This successful workflow validates the report-only canonical commit, not
  the separate unmerged PR #71 candidate.

### PR #71 latest exact head — still blocked

- Current PR #71 HEAD: `dc60b6e97b7f4f60ce6a9fcd9a5c8612627584dc`.
- Parent: `49deb010201d8621be9fda0823ed1124aa31fca4`.
- PR remains OPEN / Draft / UNMERGED.
- Exact Push run [51201598573](https://github.com/brusvv/server-deployment/actions/runs/51201598573)
  and PR run [51201608511](https://github.com/brusvv/server-deployment/actions/runs/51201608511)
  both FAILED; each run failed both Fast/static and Integration/filesystem.
- The latest commit `dc60b6e` changes only the test-manifest evidence value
  from unsupported `isolated_git_and_filesystem_fixtures` to the existing
  allowed value `local_fixture_and_fault_injection`. This correctly fixes
  the manifest enum failure; the validator remains strict and unchanged.

### Two remaining concrete CI failures

**Fast/static — digest-admission test harness bug**

- Failure: `tests/egamesapi-digest-admission.py:256`.
- `EGamesAPIDigestAdmissionTests` is a plain class with a hand-written
  method-discovery runner; it is not derived from `unittest.TestCase`.
- The new test calls `self.assertRaisesRegex(...)`, so execution raises
  `AttributeError: 'EGamesAPIDigestAdmissionTests' object has no attribute
  'assertRaisesRegex'`.
- Fix the assertion using the existing runner's style (explicit try/except
  plus exact exception/message assertion), or consistently convert the
  class and runner to `unittest.TestCase`. Do not suppress the intended
  fail-closed assertion.

**Integration/filesystem — incomplete PTY fixture**

- Failure: `tests/egamesapi-tty-handoff.py`, successful hand-off fixture,
  where `modules/02-remnawave.sh` exits with
  `Не найден модуль Server Deployment для проверки digest в Compose.`
- The module now correctly requires non-empty
  `lib/dependency_lock_gate.py` and
  `lib/egamesapi-digest-admission.py` under `SD_ROOT/lib` before proceeding.
- The PTY fixture's `prepare()` copies the pre-existing helper modules but
  does not stage these two new helpers. Extend the isolated fixture so the
  new prerequisite contract is represented, and add/retain a negative
  missing-helper test proving the module blocks before upstream checkout.
- The test must not create real dependency locks under
  `/var/lib/server-deployment`, call a live registry, invoke a real Docker
  daemon, or mutate the runner host. Any helper execution and lock path must
  remain fixture-scoped/mocked. Preserve the production fail-closed checks.

### PR metadata and disposition

- PR #71 description is still stale: it names
  `6cb16c7d878e2436c90907a20922780262ff77ed` as the current head and describes
  only the GHCR resolver, omitting the eGamesAPI digest-lock admission work.
- Current compare from canonical `6366827...` to PR #71 `dc60b6e...` is
  **8 commits ahead / 2 behind**. The common base is `fd20e82...`; the two
  behind commits are the report-only canonical updates `9ec0e4f...` and
  `6366827...`. Do not rewrite or rebase the PR history just to clear this
  documentation-only divergence before the functional fixes are accepted.
- No exact-head independent review of `dc60b6e...` is recorded.
- Keep #71 Draft. Fix the two failures, run the focused tests locally, then
  require fresh Push and PR Fast/static + Integration/filesystem PASS on the
  same exact final SHA. Only then update the PR description and request a
  fresh independent review.
- #70 remains OPEN / Draft at
  `244ef4f3b9eb1a0c3460528976e94526c10975a8`; its previously passing
  candidate CI/review does not satisfy Ownership VM-01…VM-08 or joint
  disposable-host acceptance. Keep #35 and #36 as source references.

Integrated readiness remains **54%** (weighted 53.88%, uncertainty 51–57%).
PR #70 and #71 are not counted because neither is integrated. No branch was
merged or deleted. No production VPS, live Panel/Node, systemd, firewall,
Docker deployment, disposable-VM or live network operation was performed.


## Superseding PR #71 refresh — exact head 8960e76 — 2026-12-23

This is the newest live PR #71 checkpoint and supersedes the earlier
`dc60b6e` blocker note.

### Canonical branch

- Integration branch remains `feature/mtproxyl-haproxy-nginx-inspector`.
- Current canonical report HEAD: `e2c5b273b9e70ee5b808a21933c547e8e8c06885`.
- Exact Push run [51202229047](https://github.com/brusvv/server-deployment/actions/runs/51202229047)
  passed Fast/static and Integration/filesystem on this exact SHA.
- This is documentation/source CI only; it is not runtime or VM acceptance.

### PR #71 current status

- Current exact PR head: `8960e76e072e05db18449a4c3b4c0b3c88046088`.
- Parent: `e959af7b67fead0ea11abfbdb7cd3a411f415431`.
- PR remains OPEN / Draft / UNMERGED.
- Exact Push run [51202641278](https://github.com/brusvv/server-deployment/actions/runs/51202641278)
  and PR run [51202649458](https://github.com/brusvv/server-deployment/actions/runs/51202649458)
  were IN_PROGRESS when checked. No success is recorded for this head yet.
- PR body is still stale: it reports `6cb16c7...` as the current head and
  describes only the GHCR resolver, not the eGamesAPI digest-lock admission.
- Candidate compare against canonical `e2c5b27...` remains ahead/behind
  relative to common ancestor `fd20e82...`; the canonical-only commits are
  report updates. Do not rewrite history while CI is pending.

### Recent PR #71 test-fix sequence

- `49deb010...`: first integrated eGamesAPI digest-lock admission. Its CI
  failed because the manifest contained unsupported
  `isolated_git_and_filesystem_fixtures` and the old PTY fixture lacked the
  new helper prerequisites.
- `dc60b6e...`: correctly changed the manifest evidence value to the
  existing `local_fixture_and_fault_injection`, but both suites still failed.
  The custom test class used `assertRaisesRegex` without inheriting
  `unittest.TestCase`; the PTY fixture still lacked the helper files.
- `b9a87bcc...`: converted the test class to `unittest.TestCase` and staged
  the new Compose/digest helpers in the temporary `SD_ROOT`. CI still failed:
  Fast/static asserted that Compose scratch files had been fully removed;
  Integration failed because the fake helper printed a path different from
  the path at which the fixture created its lock.
- `e959af7...`: added cleanup of Compose JSON/stderr scratch files and the
  scratch directory. Exact Push run [51202278417](https://github.com/brusvv/server-deployment/actions/runs/51202278417)
  and PR run [51202290071](https://github.com/brusvv/server-deployment/actions/runs/51202290071)
  both FAILED.
  - Fast/static: the helper function generation failed with a Python
    SyntaxError at the new shell cleanup statement in
    `lib/egamesapi-digest-admission.py:371`.
  - Integration/filesystem: PTY hand-off still failed with
    `Dependency lock eGamesAPI не был опубликован`; the fake lock creation
    and `FAKE_DEPENDENCY_LOCK` path did not match.
- `8960e76...`: updates the Compose scratch-cleanup implementation and
  changes the PTY fixture to create the fake lock at the path passed through
  `FAKE_DEPENDENCY_LOCK`. Its exact-head Push and PR runs remain IN_PROGRESS
  as of this checkpoint.

### Next exact checks

1. Inspect the generated shell function string in
   `lib/egamesapi-digest-admission.py` and prove that Bash parameter
   expansions such as `${rendered:-}` survive Python f-string rendering
   literally. Verify generated shell with `bash -n` and assert cleanup after
   both success and gate failure; do not weaken the scratch-cleanup test.
2. Run `tests/egamesapi-digest-admission.py` and
   `tests/egamesapi-tty-handoff.py` independently on the exact current head.
   Verify the fake lock path is identical at creation and consumption, and
   confirm every helper/lock remains inside the test's temporary root.
3. Refresh Push and PR runs for `8960e76...`. Do not reuse the failed
   `e959af7...` or earlier SHA results. If this head fails, inspect the new
   failing job logs and fix the actual cause on a new small commit.
4. Only after both exact-head suites pass, refresh the PR body to the real
   current SHA and full scope, then request independent review. Keep PR #71
   Draft until review and all remaining AUD-06 gates are complete.

PR #70 remains OPEN / Draft at
`244ef4f3b9eb1a0c3460528976e94526c10975a8`; it is not integrated.
Ownership VM-01…VM-08 and the joint disposable-host acceptance remain
NOT_RUN. PRs #35/#36 remain source references. Integrated readiness remains
**54%** (weighted 53.88%, uncertainty 51–57%); #70/#71 candidates are
excluded. No merge, branch deletion, production VPS, live Panel/Node,
systemd, firewall, Docker or disposable-VM action was performed.


## Superseding PR #71 checkpoint — exact head 9b30300 — 2026-12-23

This is the newest inspected PR #71 state. Earlier `ddc1346...` and
`8960e76...` CI results below remain historical; do not reuse them for this
new SHA.

### Canonical Integration

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Current canonical HEAD: `838117fe74a99c4d139f6d9de3dd15f64c0fc956`.
- Exact Push workflow [51202945798](https://github.com/brusvv/server-deployment/actions/runs/51202945798)
  completed SUCCESS; Fast/static and Integration/filesystem jobs passed on
  this exact SHA.
- This remains source/fixture evidence, not live VPS, Panel, Node, firewall,
  production or disposable-VM acceptance.

### PR #71 latest state

- Current exact HEAD: `9b30300eda679a86adc24735f9627a7a816e7369`.
- Parent: `ddc1346fb014aa13cfa2f60b5018a371c630af3f`.
- PR is OPEN / Draft / UNMERGED.
- Exact Push run [51203300436](https://github.com/brusvv/server-deployment/actions/runs/51203300436)
  and PR run [51203311405](https://github.com/brusvv/server-deployment/actions/runs/51203311405)
  were IN_PROGRESS when inspected. No green evidence exists yet for this SHA.
- PR body is stale: it still reports `6cb16c7...` as “Current head” and
  describes only GHCR resolver work, omitting eGamesAPI dependency-lock
  admission and Compose gating.

### What changed through the current candidate

The current candidate includes GHCR OCI resolver support, a pinned eGamesAPI
digest-admission helper, a private dependency-lock record and a Compose
wrapper that validates the exact rendered JSON bytes that are later passed to
Compose. The most recent commit `9b30300...` additionally:
- makes dependency-lock creation time stable from the pinned upstream commit,
  supporting reproducible lock bytes for the same pinned inputs;
- adds a regression for reusing the exact lock with unchanged inputs;
- completes the fake pinned-upstream fixture with the files required by the
  production shell syntax-validation loop:
  `src/nginx/install_panel.sh`, `install_node.sh`, `install_sub.sh` and
  `src/modules/tinyauth.sh`.

### Recent CI failure history — superseded SHAs only

- `49deb010...`: manifest enum and missing PTY helper prerequisites.
- `dc60b6e...`: manifest evidence level corrected to the existing
  `local_fixture_and_fault_injection`, but test harness and fixture errors
  remained.
- `b9a87bcc...`: class converted to `unittest.TestCase` and helper fixtures
  added; CI then exposed scratch cleanup and fake-lock path issues.
- `e959af7...`: attempted scratch cleanup and fake-lock adjustments; Push and
  PR both failed.
- `8960e76...`: aligned the fake-lock path and adjusted cleanup, but Push
  [51202641278](https://github.com/brusvv/server-deployment/actions/runs/51202641278) and PR
  [51202649458](https://github.com/brusvv/server-deployment/actions/runs/51202649458) both
  failed:
  - Fast/static: Python `SyntaxError` in the generated f-string cleanup block
    at `lib/egamesapi-digest-admission.py:371`.
  - Integration/filesystem: the fake pinned checkout lacked
    `src/nginx/install_panel.sh`, so the production `bash -n` validation
    stopped with “No such file or directory”.
- `ddc1346...`: attempted to escape Bash parameter expansions in the
  generated template and ran again, but exact Push [51203012923] and PR
  [51203023214] failed:
  - Fast/static still reported a Python `SyntaxError` at cleanup line 371.
  - Integration still reported missing `src/nginx/install_panel.sh`.
- `9b30300...` addresses the cleanup-template braces again, completes the
  pinned-upstream fixture files and adds deterministic-lock coverage. Its
  exact-head Push and PR runs remain IN_PROGRESS at this checkpoint.

### Next gate for PR #71

1. Inspect the generated Compose wrapper on `9b30300...`; make sure Python
   emits literal Bash parameter expansions without trying to parse them as
   f-string expressions. Require Python import/compile, generated-script
   assertions and `bash -n` on the generated function.
2. Run the seven-plus digest-admission tests and the PTY hand-off fixture
   independently. Verify lock reproducibility on repeated identical inputs,
   lock conflict behavior on changed inputs, and cleanup after both Compose
   success and gate failure.
3. Confirm the fake eGamesAPI checkout contains every file in the exact
   production syntax-validation list; no real registry/Docker/network calls or
   host writes are permitted.
4. Refresh exact Push and PR CI for `9b30300...`; require both Fast/static
   and Integration/filesystem PASS on that same head. If it fails, inspect the
   actual failing logs and create only a narrowly scoped fix.
5. Update the stale PR description to the actual exact SHA and complete scope,
   then request independent review. Keep PR #71 Draft until exact-head CI and
   review are green.

PR #70 remains OPEN / Draft at
`244ef4f3b9eb1a0c3460528976e94526c10975a8`; Ownership VM-01…VM-08 and the
joint disposable-host acceptance remain NOT_RUN. Preserve #35 and #36 as
source references. Integrated readiness remains **54%** (weighted 53.88%,
uncertainty 51–57%); #70/#71 candidates are not counted. No merge, branch
deletion, production VPS, live Panel/Node, firewall, Docker or disposable VM
operation was performed.


## Superseding PR #71 exact-head status — 4a1d8f5 — 2026-12-23

This is the newest inspected status. The previous `9b30300...` addendum is
now historical for PR #71.

### Canonical branch and documentation CI

- Canonical Integration HEAD: `3ed74b79aae11273a8129b8ffdba53954eb274d9`.
- Exact Push run [51203597160](https://github.com/brusvv/server-deployment/actions/runs/51203597160)
  completed SUCCESS; Fast/static and Integration/filesystem both passed on
  this exact SHA.
- This is source/fixture CI, not runtime or VM acceptance.

### PR #71 current candidate

- Current exact HEAD: `4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`.
- Parent: `9b30300eda679a86adc24735f9627a7a816e7369`.
- Still OPEN / Draft / UNMERGED.
- Exact PR workflow [51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100)
  completed FAILURE:
  - Integration/filesystem: SUCCESS.
  - Fast/static: FAILURE.
- Exact Push workflow [51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841):
  - Fast/static: FAILURE.
  - Integration/filesystem was still IN_PROGRESS at the latest check.
- PR body remains stale: it cites `6cb16c7...` as the current head and has
  only the old GHCR-resolver description, omitting eGamesAPI digest-lock
  admission.

### Current failing test and candidate history

- `8960e76...` had resolved the prior shell syntax-validation fixture gap
  sufficiently for later PR changes to move forward, but the cleanup template
  still produced Python `SyntaxError`.
- `9b30300...` added the missing pinned upstream fixture shell files and
  deterministic lock/reuse coverage. Its exact Push and PR runs both passed
  Integration/filesystem but failed Fast/static on the f-string cleanup
  template.
- `4a1d8f5...` replaces the f-string cleanup body with a literal Bash
  `trap`, removing Bash parameter expansion from Python f-string rendering.
  On this head the PR Integration/filesystem suite passes. Fast/static now
  reaches a different failure:
  `tests/egamesapi-digest-admission.py::test_patches_all_immutable_images_and_all_compose_up_calls`
  raises `DigestAdmissionError`:
  `src/nginx/install_panel_node.sh still contains a mutable tagged Compose image`.
- The failure is after `_patch_checkout_sources(...)`; determine whether the
  pinned-source fixture is inconsistent with the actual expected image
  anchors or the patcher leaves a real mutable image. Do not weaken the
  postcondition. Add an exact fixture assertion for every image occurrence
  and prove every expected Compose image becomes an immutable digest before
  publication.
- The latest `4a1d8f5...` PR run establishes that the complete pinned PTY
  fixture now reaches/passes its prior Integration gate. The Fast/static
  mutable-image assertion remains a blocker.

### Immediate next step

1. Re-read the exact image occurrence anchors in all four Nginx Compose
   source variants and TinyAuth on the pinned eGamesAPI source. Compare them
   with `make_checkout()` and the seven resolver outputs used by the tests.
2. Identify why `src/nginx/install_panel_node.sh` still has a mutable tag
   after patching. Fix the matcher/fixture only where evidence shows it is
   wrong; preserve exact occurrence counts, no-partial-patch behavior,
   source/blob pin validation and fail-closed postconditions.
3. Run digest admission tests directly and the whole fast suite; verify
   integration/PTY suite also passes. Refresh Push and PR runs for the exact
   new SHA and require both suites green on the same head.
4. Then update the stale PR body with the real SHA/full scope and request
   independent exact-head review. Keep PR #71 Draft until CI and review pass.

PR #70 remains OPEN / Draft at
`244ef4f3b9eb1a0c3460528976e94526c10975a8`; Ownership VM-01…VM-08 and
joint disposable-host acceptance remain NOT_RUN. Preserve #35/#36. Integrated
readiness remains **54%** (weighted 53.88%, uncertainty 51–57%); #70/#71 are
not integrated and do not increase the score. No merge, branch deletion,
production VPS, live Panel/Node, firewall, Docker or VM operation was done.


## Superseding PR #71 blocker update — 2026-12-23, exact head 4a1d8f5

This addendum supersedes earlier PR #71 status entries in this checkpoint.

### Canonical branch and exact-head CI

- Canonical Integration HEAD: `2078a9e4b1804fd9044d8a563bd55399caf63416`.
- Exact Push workflow [51204150379](https://github.com/brusvv/server-deployment/actions/runs/51204150379)
  completed SUCCESS; Fast/static and Integration/filesystem both passed on
  this exact canonical HEAD.
- The canonical documentation updates do not alter the integrated readiness
  estimate. Current integrated estimate remains 54% (weighted 53.88%,
  uncertainty 51–57%).

### PR #71 current status

- Branch: `feature/aud06-egamesapi-digest-admission-2026-12-23`.
- PR #71 exact HEAD: `4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`.
- PR #71 remains OPEN / Draft / UNMERGED; the PR description still cites
  stale head `6cb16c7...` and describes only GHCR resolver work, omitting
  the eGamesAPI digest-lock admission.
- Exact Push run [51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841):
  Fast/static FAILURE; Integration/filesystem SUCCESS.
- Exact Pull Request run [51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100):
  Fast/static FAILURE; Integration/filesystem SUCCESS.
- The prior manifest evidence-level failure, invalid test-runner
  `assertRaisesRegex`, incomplete PTY fixture, f-string syntax issue and
  Compose cleanup fixture errors have been addressed sufficiently for the
  current Integration/filesystem suite to pass. Do not rely on their old
  failing-run results as the current blocker.

### Exact current Fast/static root cause

The failing test is
`tests/egamesapi-digest-admission.py::test_patches_all_immutable_images_and_all_compose_up_calls`.
The exception is raised from
`lib/egamesapi-digest-admission.py:482–483`:

`src/nginx/install_panel_node.sh still contains a mutable tagged Compose image`.

The current "mutable tagged image" regex treats the colon in an immutable
reference such as
`docker.io/library/postgres@sha256:<64-hex-digest>`
as though it were a tag separator. A direct regex check against a valid
digest-only image reference confirms the current expression returns a false
positive. This is a validator defect, not evidence that the upstream pinned
source has a missing/changed image anchor.

The upstream pinned commit is `93e6631aae5f7bff28eadfc45faab43150cc22c6`,
tree `1d489eea6bbcc9744896c0f40436302b7c829ab8`. Its five reviewed source
files contain the exact expected image lines and six Compose `up` callsites:
- `src/nginx/install_panel_node.sh`: 6 images, 2 Compose up calls.
- `src/nginx/install_panel.sh`: 5 images, 2 Compose up calls.
- `src/nginx/install_node.sh`: 2 images, 1 Compose up call.
- `src/nginx/install_sub.sh`: 2 images, 1 Compose up call.
- `src/modules/tinyauth.sh`: two TinyAuth image references (Docker run and
  embedded Compose service).

Do **not** weaken the postcondition. Replace the ambiguous regex with
reference-aware validation:
1. Parse each Compose `image:` scalar as one reference token.
2. Require exactly one `@sha256:` separator and a 64-character lowercase
   hexadecimal digest.
3. Validate that the reference portion before `@` has no tag on its final
   repository component; a registry port in an earlier path component is
   not a tag.
4. Reject malformed, missing or additional image tokens and any image with
   a mutable tag even if a digest suffix is also present.
5. Keep exact source/blob pins, expected occurrence counts, no-partial-patch
   behavior and atomic publication unchanged.

Add focused tests for digest-only references, mutable tags, a mutable tag
combined with a digest suffix, registry host ports, malformed digest syntax,
and the actual seven image mappings. The existing suite must continue to
prove every upstream image becomes immutable before publication.

### Next exact execution sequence

1. Fix the reference parser/postcondition and add the adversarial matrix above.
2. Run `tests/egamesapi-digest-admission.py`, the complete Fast/static suite
   and Integration/filesystem suite locally/through CI; preserve all other
   fail-closed behavior.
3. Require Push and PR Fast/static + Integration/filesystem SUCCESS on the
   same exact new PR #71 SHA.
4. Correct the PR body to the exact HEAD and complete GHCR + eGamesAPI
   digest-admission scope; request independent review only after exact-head
   CI is green. Keep PR #71 Draft until review passes.
5. Compare against the then-current canonical branch and reconcile the
   report-only base drift deliberately. Do not merge automatically.

PR #70 remains OPEN / Draft at
`244ef4f3b9eb1a0c3460528976e94526c10975a8`; Ownership VM-01…VM-08 and the
joint disposable-host acceptance remain NOT_RUN. Preserve #35 and #36.
No branch merge, deletion, rebase, force-push, production VPS, live Panel/Node,
firewall, Docker deployment, Restore Apply or disposable-VM operation was
performed during this refresh.
