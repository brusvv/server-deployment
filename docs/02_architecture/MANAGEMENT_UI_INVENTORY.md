# Management UI Inventory and Action Mapping

> Historical source inventory checkpoint: `b6703cd433dd08126b04babbf3a08dd8fec3c0f1` (2026-12-14).
> The current focused source re-audit is recorded in the later sections: implementation HEAD `4d9643bab9279ec14aecfe8054c1a86889c4ec26`, with source-editor candidate audit added on documentation HEAD `28ce08a8e9c2167025195e4056ff4dee16ff7c5c`.
> The repository-wide file-by-file audit remains open; this document does not claim that all tracked source files have been reviewed.

## Purpose

Keep a source-backed map of management navigation and executable actions. Menu numbers and translated labels are presentation only. Stable action IDs are the dispatch contract; navigation nodes are not executable actions. The sections near the top describe the actual implementation at the earlier checkpoint; the later dated sections supersede those counts where they differ. Current measured state: 27 registered actions (25 read-only, two mutating TUI-only), 60 menu catalog entries / 56 distinct action IDs, 29 shared-dispatcher and 31 legacy-direct entries (30 mutating, one destructive).

## Current top-level management navigation

Source: `installer/manage.sh::manage_menu`.

| Order | Menu item | Entry |
|---:|---|---|
| 1 | Backups | `manage_backups_menu` in `installer/management/menus/system.sh` |
| 2 | Diagnostics | `manage_diagnostics_menu` in `installer/management/menus/system.sh` |
| 3 | Routing | `manage_routing_menu` in `installer/management/menus/routing.sh` |
| 4 | Network services | `manage_network_services_menu` in `installer/management/menus/network.sh` |
| 5 | Data transfer | `manage_data_transfer_menu` in `installer/management/menus/network.sh` |
| 6 | Remnawave API setup | Direct call to `lib/remnawave_api.py configure` |
| 7 | External panels | `manage_external_panels_menu` in `installer/management/menus/integrations.sh` |
| 8 | Uninstall | `manage_uninstall_menu` in `installer/management/menus/system.sh` |
| 9 | Overview | `manage_overview_screen` in `installer/manage.sh` |
| 0 | Back / exit | Navigation only |

The current prompt advertises `1–9/0`; the previous 1–8 range mismatch is
not present at this checkpoint.

This table is the **implemented source navigation**, not the target menu.
For the proposed task-oriented hierarchy and naming rules, see
[Management Navigation and Overview Contract](MANAGEMENT_NAVIGATION_AND_OVERVIEW.md).

## Extracted screen modules

| File | Main functions | Responsibility |
|---|---|---|
| `installer/manage.sh` | `manage_menu`, `manage_overview_screen`, shared run/pause/status helpers | Home navigation and overview |
| `installer/management/menus/system.sh` | `manage_backups_menu`, `manage_audit`, `manage_diagnostics_menu`, `manage_uninstall_menu`, `manage_quick_checks_menu` | Backup, diagnostics, uninstall, quick checks |
| `installer/management/menus/routing.sh` | `manage_routing_menu` | Routing navigation facade; sources the focused modules below |
| `installer/management/menus/routing-domain-sources.sh` | generation source, domain source settings and domain sources menus | Domain-source provider selection and whitelist preparation |
| `installer/management/menus/routing-client-whitelist.sh` | client whitelist and client subscriptions menus | Client protection state and subscription/template operations |
| `installer/management/menus/routing-protection.sh` | Xray Server Guard state/menu, nftables Guard menu, server protection menu | Server protection workflows |
| `installer/management/menus/routing-source-updates.sh` | source updates menu | Scheduled source update status and controls |
| `installer/management/menus/routing-diagnostics.sh` | route diagnostics menu | Route inspection and diagnostics |
| `installer/management/menus/network.sh` | `manage_data_transfer_menu`, `manage_haproxy_bootstrap_menu`, `manage_network_services_menu` | Migration, SNI bootstrap, network services |
| `installer/management/menus/integrations.sh` | `manage_external_panels_menu` and external launch helper | eGamesAPI and MTProxyL external tools |


The former 390-line routing screen has been split into a small navigation
facade and five focused modules. This is a behavior-preserving source
reorganization; it does not yet move state policy or direct operation calls
out of the screen handlers. Existing source aggregation and PTY fixtures
continue to include all sibling `menus/*.sh` files.

The screen extraction is implemented. It does not mean screen files are
presentation-only: many handlers still make direct Python, Bash and external
CLI calls, and some screens still derive component state themselves.

## Implemented action registry

The canonical initial metadata file is
`config/management-actions.json`. At this checkpoint it contains ten
unique read-only action definitions:

| Action ID | CLI form | Backend |
|---|---|---|
| `system.validate` | `manage.sh preflight config` | `install.sh --check` |
| `system.overview.inspect` | `manage.sh status --json` | `lib/system_overview.py --json` |
| `routing.status.inspect` | `manage.sh routing status --json` | `lib/routing/protection_manager.py status` |
| `routing.sources.list` | `manage.sh routing sources --json` | `lib/routing/protection_manager.py sources-show` |
| `routing.sourceupdates.inspect` | `manage.sh routing updates status --json` | `lib/routing/source_auto_update.py status` |
| `haproxy.bootstrap.inspect` | `manage.sh ingress haproxy-bootstrap status [--json]` | `lib/haproxy_bootstrap_manager.py status` |
| `mtproxyl.runtime.inspect` | `manage.sh ingress mtproxyl inspect [--json]` | `checks/mtproxyl-runtime-inspect.py` |
| `routing.domain.inspect.quick` | `manage.sh routing inspect [--all-inbounds]` | `lib/domain_route_inspector.py --quick` |
| `ingress.providers.inspect` | `manage.sh ingress providers inspect [--runtime-report PATH] [--json]` | `checks/ingress-provider-discover.py` |
| `routing.domain.inspect.full` | `manage.sh routing diagnostics` | `lib/domain_route_inspector.py` |

The registry is dispatched by the allow-listed
`installer/management-actions.sh` function. The dispatcher is still a
hand-maintained Bash `case` statement; the JSON metadata is not yet an
executable typed registry.

## CLI-only action contract

Provider discovery is a registered read-only CLI-only action. Its optional
`--runtime-report PATH` and `--json` arguments are validated by the shared
dispatcher. It intentionally has no TUI entrypoint because the current
management screens do not expose a standalone provider-discovery operation.

## Menu action catalog coverage

At the checkpoint, `config/management-menu-actions.json` contains:

- 60 catalog entries;
- 57 distinct `action_id` values;
- 9 entries marked `shared_dispatcher`;
- 51 entries marked `legacy_direct`.

These are menu action labels extracted from the catalog, not the total number
of navigation nodes or executable operations. Some action IDs are referenced
by multiple labels. The catalog does not fully inventory state probes,
visibility predicates, navigation-only options or all external-tool launches.

`tests/management-menu-catalog.py` checks the catalog against
`manage_run` callsites. `tests/management-actions-contract.py` checks the
implemented action metadata, dispatcher IDs and TUI/CLI references. Neither
test proves that every subprocess call in every screen is routed through the
dispatcher.

## Current implementation hazards

1. 51 catalogued menu entries still use direct legacy handlers.
2. The CLI parser, JSON action metadata, menu catalog and Bash dispatcher are
   maintained separately and can drift.
3. `manage_run` provides generic terminal output rather than a structured
   operation result.
4. Several screen files perform state probes and choose actions locally.
5. External panel launchers and the provider-discovery CLI route are not
   represented by the same action contract.
6. Mutating CLI commands remain intentionally unavailable until planning,
   approval, ownership, revalidation, journaling, verification and recovery
   are enforced by the underlying workflow.

## Target contract

- Navigation nodes and executable actions are distinct types.
- Every executable action has one stable ID, typed arguments, safety class,
  capability/precondition requirements, result/error contract and entrypoint
  policy.
- TUI and CLI are presentation/input adapters over the same application
  action.
- Screens render normalized state; they do not implement domain policy.
- The workflow rechecks all preconditions. Hidden or disabled menu options
  are not a security boundary.
- No mutating action is exposed through CLI before its safety and recovery
  gates pass.
- RU/EN labels are presentation metadata and never dispatch keys.
- JSON stdout contains one machine-readable document; progress and diagnostics
  use stderr.

## CI contract tests

1. Unique navigation keys, action IDs and CLI command IDs.
2. Every visible navigation node resolves to a known screen.
3. Every executable action maps to one action contract or an explicitly
   documented external-tool contract.
4. Every action has RU and EN labels, or an explicit internal-only marker.
5. Mutating actions declare plan, approval and ownership gates.
6. TUI and CLI resolve shared operations to the same action ID.
7. Exposed CLI commands have argument, help, output and exit-code tests.
8. JSON stdout is a single valid document.
9. PTY tests cover normal navigation, invalid input, nested Back, EOF,
   Ctrl+C and action failure.
10. No new direct action callsite is added without an inventory update.

## Related documents

- [CLI, Installer and Management UX Architecture](CLI_AND_MANAGEMENT_UX.md)
- [Resource Ownership Contract](RESOURCE_OWNERSHIP_CONTRACT.md)
- [Target Architecture](../07_repository_audit/TARGET_ARCHITECTURE.md)
- [Refactoring Roadmap](../07_repository_audit/REFACTORING_ROADMAP.md)


## Source refresh — exact PR HEAD `64484a7` (2026-12-14)

This refresh supersedes the older `f1ad689` and `b6703cd` inventory figures above.

- Action registry: **12** unique read-only actions.
- Menu catalog: **60** entries and **57** distinct action IDs.
- Implementation mapping: **11** `shared_dispatcher` entries and **49** `legacy_direct` entries.
- Legacy safety breakdown: **13 read-only**, **35 mutating**, **1 destructive**. The safety classes total 49; the remaining eleven entries use the shared dispatcher.
- The 13 remaining read-only menu entries are:
  - `backup.list` (`manage_backup_list`);
  - `cascade.audit` (`manage_audit`);
  - `routing.client_whitelist.preview_sources` (`manage_routing_source_preview`);
  - `routing.client_whitelist.inspect` (`manage_client_whitelist_status`);
  - `routing.client_protection.preview` (`manage_client_protection_preview`);
  - `routing.client_protection.disable_preview` (`manage_client_whitelist_disable_preview`);
  - `remnawave.clienttemplates.inspect` (`manage_client_templates_inspect`);
  - `protection.xray_server_guard.rollback_preview` (`manage_routing_server_guard_rollback_preview`);
  - `protection.xray_server_guard.backups.list` (`manage_routing_server_guard_backups`);
  - `protection.xray_server_guard.allowlist.inspect` (`manage_routing_server_guard_allowlist_status`);
  - `protection.nftablesguard.preview` (`manage_routing_nft_guard_preview`);
  - `routing.source_updates.report` (`manage_routing_auto_report`);
  - `remnawave.users.audit` (`manage_users_audit`).

### CI evidence

- Previous baseline `b6703cd`: Fast/static, Integration/filesystem and Migration/API fixtures passed.
- New source HEAD `64484a7`: PR shell checks run `49274157695` was in progress at checkpoint time; Migration/API fixtures run `49274157677` passed. The new Fast/static and Integration/filesystem jobs must both complete successfully before treating this batch as validated.

CI does not establish live VPS, Remnawave Panel or client traffic acceptance.

### Next UI/CLI batch

1. Keep all 35 mutating and the single destructive legacy entry out of the generic dispatcher until the plan/approval/ownership/revalidation/journal/verify/recovery contract is implemented.
2. Continue the 13 remaining read-only entries. Server RU Guard inspect and preview are now registered and dispatched through shared actions; continue with rollback-preview, backup-list, allowlist inspection and nftables preview. Validate typed profile/backup arguments and never invoke apply/rollback from read-only actions.
3. Before moving a TUI callsite, prove parity between the old and new argument vectors and test missing, repeated, empty and unknown arguments. Preserve the existing TUI profile default `StealConfig`; do not silently make it a dispatcher default for CLI.
4. Add callsite tests that fail if migrated read-only actions retain direct backend invocations in screen handlers.
5. Update the inventory and exact-HEAD checkpoint on every follow-up baseline; do not copy old counts from earlier commits.

At `64484a7`, only Server Guard inspect and preview have been migrated from the candidate group. The remaining items are not complete.


## Source refresh — exact PR code HEAD `89fcaf0` (2026-12-14)

This refresh supersedes the earlier `64484a7` figures and migration plan above.

- Action registry: **15** unique read-only actions.
- Menu catalog: **60** entries and **57** distinct action IDs.
- Implementation mapping: **14** `shared_dispatcher` entries and **46** `legacy_direct` entries.
- Legacy safety breakdown: **10 read-only**, **35 mutating**, **1 destructive**.
- Server Guard read-only actions now dispatched through the shared boundary:
  - `protection.xrayserverguard.inspect`;
  - `protection.xrayserverguard.preview`;
  - `protection.xrayserverguard.rollbackpreview`;
  - `protection.xrayserverguard.backups.list`;
  - `protection.xrayserverguard.allowlist.inspect`.
- CLI exposes explicit profile selection for inspect, preview, rollback-preview and backups; rollback-preview alone accepts optional `--backup PATH`. Allowlist inspection accepts no arguments.
- The TUI state probe now also uses the dispatcher for backup listing and rollback preview. Mutating apply/update/rollback remain legacy direct operations and are not exposed through CLI.
- The menu contract test was updated after the first integration run correctly detected its obsolete assertion that expected a direct allowlist backend call. That run failed only at this stale test assertion; a new run for the corrected test is pending.

The remaining 10 read-only legacy entries are:

1. `backup.list` (`manage_backup_list`);
2. `cascade.audit` (`manage_audit`);
3. `routing.client_whitelist.preview_sources` (`manage_routing_source_preview`);
4. `routing.client_whitelist.inspect` (`manage_client_whitelist_status`);
5. `routing.client_protection.preview` (`manage_client_protection_preview`);
6. `routing.client_protection.disable_preview` (`manage_client_whitelist_disable_preview`);
7. `remnawave.clienttemplates.inspect` (`manage_client_templates_inspect`);
8. `protection.nftablesguard.preview` (`manage_routing_nft_guard_preview`);
9. `routing.source_updates.report` (`manage_routing_auto_report`);
10. `remnawave.users.audit` (`manage_users_audit`).

### Next bounded slice

Migrate nftables Guard preview only after checking whether its current preview path in the TUI calls `nft_guard.py preview` or `protection_manager.py nftables-guard-preview`, and preserve its current JSON contract. Then continue with Client Whitelist read-only inspection/preview actions. Do not migrate apply/update/rollback in this read-only batch.


## Source refresh — nftables Guard preview migration (2026-12-14)

Latest implementation baseline: `4844c0369cb131bfb72b7cc034b6b80c01e7ecea`.

- Action registry: **16** unique read-only actions.
- Menu catalog: **60** entries / **57** distinct action IDs.
- Implementation mapping: **15** `shared_dispatcher` / **45** `legacy_direct`.
- Legacy safety breakdown: **9 read-only**, **35 mutating**, **1 destructive**.
- `protection.nftablesguard.preview` now owns the nftables Guard read-only preview.
- Both the TUI status probe and the selected Preview action call the same dispatcher action, which invokes `protection_manager.py nftables-guard-preview`. This removes the prior split between `nft_guard.py preview` and `protection_manager.py nftables-guard-preview` at the menu boundary while preserving the existing preview function and JSON fields.
- CLI route: `manage.sh routing protection nftables-guard preview`.
- Contract and PTY assertions now require the shared dispatcher and reject the previous direct backend invocations.

Remaining read-only legacy menu actions:

1. `backup.list` (`manage_backup_list`);
2. `cascade.audit` (`manage_audit`);
3. `routing.client_whitelist.preview_sources` (`manage_routing_source_preview`);
4. `routing.client_whitelist.inspect` (`manage_client_whitelist_status`);
5. `routing.client_protection.preview` (`manage_client_protection_preview`);
6. `routing.client_protection.disable_preview` (`manage_client_whitelist_disable_preview`);
7. `remnawave.clienttemplates.inspect` (`manage_client_templates_inspect`);
8. `routing.source_updates.report` (`manage_routing_auto_report`);
9. `remnawave.users.audit` (`manage_users_audit`).

CI for this code baseline is running: migration/API fixtures have passed; Fast/static and Integration/filesystem are in progress. Do not mark the nftables slice accepted until both complete successfully on this code HEAD.


## Source refresh — Client Whitelist read-only actions (2026-12-14)

Implementation HEAD: `957664d9bfaba8b763235118ae2e7aab72557b82`.

- Action registry: **20** unique actions.
- Menu catalog: **60** entries / **57** distinct action IDs.
- Implementation mapping: **19** `shared_dispatcher` / **41** `legacy_direct`.
- Legacy safety breakdown: **5 read-only**, **35 mutating**, **1 destructive**.
- Client Whitelist lifecycle status, Response Rules preview, disable preview, and source preview now route through the shared dispatcher.
- Source preview CLI: `manage.sh routing sources client-whitelist-preview`; it calls the existing `protection_manager.py client-source-preview` implementation and does not build an artifact, update templates, or change Panel state.

Remaining read-only legacy menu actions:

1. `manage_backup_list`;
2. `manage_audit`;
3. `manage_client_templates_inspect`;
4. `manage_routing_auto_report`;
5. `manage_users_audit`;

Next: migrate the remaining five read-only legacy actions in bounded slices. Keep mutating and destructive actions out of this phase.


## Source refresh — cascade audit migration (2026-12-14)

Implementation HEAD: `bc89fea235fddc7ee3e8781eaf93f16c989e4785`.

- Action registry: **21** registered read-only actions (20 are represented in the menu catalog; one remains CLI-only).
- Menu catalog: **60** entries / **57** distinct action IDs.
- Implementation mapping: **20** `shared_dispatcher` / **40** `legacy_direct`.
- Legacy safety breakdown: **4 read-only**, **35 mutating**, **1 destructive**.
- `manage_audit` now dispatches `diagnostics.cascade.audit`; the screen no longer calls `checks/cascade-audit.sh` directly.
- The role is an explicit required argument, restricted to `A` or `B`. CLI: `manage.sh diagnostics cascade-audit --role A|B`.
- The dispatcher preserves the existing read-only audit script and its role-specific output. It does not change services or firewall state and does not read secrets.
- CLI tests cover both roles and reject missing, invalid, and extra arguments. Registry and menu-catalog tests enforce the shared action mapping.

Remaining read-only legacy menu actions:

1. `backup.list` (`manage_backup_list`);
2. `remnawave.clienttemplates.inspect` (`manage_client_templates_inspect`);
3. `routing.source_updates.report` (`manage_routing_auto_report`);
4. `remnawave.users.audit` (`manage_users_audit`).

### Next bounded slice

Review and migrate `backup.list`. Preserve the existing root-only access boundary and archive validation semantics. The current listing validates every `.tar.gz` archive, so measure/retain that cost and do not silently downgrade it to filename-only listing. Keep create/restore out of the read-only action.


## Source refresh — backup listing migration (2026-12-14)

Implementation HEAD: `13b66133ce971caeb02a1cc35007d87c791c9e23` (CI validation pending).

- Action registry: **22** registered actions.
- Menu catalog: **60** entries / **57** distinct action IDs.
- Implementation mapping: **21** `shared_dispatcher` / **39** `legacy_direct`.
- Legacy safety breakdown: **3 read-only**, **35 mutating**, **1 destructive**.
- `manage_backup_list` now dispatches `backup.list` through the shared action boundary; CLI: `manage.sh backup list`.
- Root access is still enforced by `modules/07-backup.sh` through `require_root`. The action metadata also declares `requires_root: true`.
- The existing `list_backups()` behavior is preserved: it enumerates `.tar.gz` files, reports size/date/format, and runs `lib/backup_archive.py` against every archive to mark it valid or invalid. This remains a full validation pass and may be expensive for large archives.
- Backup creation and restore remain outside this read-only action. Restore remains fail-closed in the backend.

Remaining read-only legacy menu actions:

1. `remnawave.clienttemplates.inspect`;
2. `routing.source_updates.report`;
3. `remnawave.users.audit`.

Next: review client-template inspection. Preserve any Panel/API authorization boundaries and ensure inspection output does not leak tokens or other secrets.


## CI follow-up — backup listing implementation

Final code HEAD: `0c5aa453d188a4f80ff9e46165dfa2f901270881`.

- Fast/static regressions: **PASS**.
- Migration/API fixtures: **PASS**.
- Integration/filesystem: blocked before the suite started. The job successfully installed HAProxy, then the official Xray release download returned repeated HTTP 500 responses for `Xray-linux-64.zip.dgst`; Xray SHA-256 verification could not run, and the integration suite was skipped.
- This is an external release-download failure, not a test failure in backup listing. The integrity verification was not weakened or bypassed. Re-run the workflow on a fresh HEAD before accepting the migration.


## Source refresh — Xray template inspection migration (2026-12-14)

Implementation HEAD: `bbfd076fdf697e723147ba0f220c8614dc0361a3` (CI validation pending).

- Action registry: **23** registered read-only actions.
- Menu catalog: **60** entries / **57** distinct action IDs.
- Implementation mapping: **22** `shared_dispatcher` / **38** `legacy_direct`.
- Legacy safety breakdown: **2 read-only**, **35 mutating**, **1 destructive**.
- `remnawave.clienttemplates.inspect` now dispatches through the shared action boundary from both TUI and CLI.
- CLI: `manage.sh routing subscriptions inspect-xray-template`. Missing and extra arguments are rejected.
- The adapter preserves the existing `inspect-client-xray` backend and its output. It validates the shared API token's `subscription-templates` consumer scope; the Host-binding subcheck separately validates the `client-host-inspector` consumer scope against the same protected credential file.
- Inspection remains read-only. It lists outbound tags and protocols, checks `addVirtualHostAsOutbound`, and reports Panel Host binding. User Squad access and the generated subscription's actual proxy outbound remain explicitly `NOT_VERIFIED`; no claim of end-to-end subscription validation is made.
- The output contains no API credential or Authorization header. A fixture assertion guards this boundary. No template PATCH, state write, or API-token setup is performed by this inspection action.

Remaining read-only legacy menu actions:

1. `routing.source_updates.report` (`manage_routing_auto_report`);
2. `remnawave.users.audit` (`manage_users_audit`).

Next: migrate the routing source-update report, preserving its current report-only semantics and ensuring the TUI and CLI share the same action. Keep source refresh/scheduler mutation outside this action.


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


## Source refresh — mutating action audit (2026-12-14)

At PR HEAD `2935dc6302bfb0d1511a37ddc9e75ba2b547e357`:

- 25 registered read-only actions.
- 60 menu catalog entries / 57 distinct action IDs.
- 24 shared-dispatcher / 36 legacy-direct entries.
- Legacy-direct safety classes: 35 mutating, 1 destructive, 0 read-only.

The remaining mutations are grouped by resource lifecycle in [Mutating Action Inventory](../07_repository_audit/MUTATING_ACTION_INVENTORY.md). The first vertical slice is `backup.create`, not because it is the most important feature but because it offers a contained local filesystem workflow with an existing validator and test fixtures. It must gain plan, explicit confirmation, precondition revalidation, private operation journaling, final-path verification and bounded recovery before being moved to the shared dispatcher. Restore remains fail-closed.


## Latest verified implementation — 2026-12-14

Implementation HEAD: `cd869095264d568e1159cca5a95eca2573a2c4b1`.

The management action registry now contains **27 actions**: 25 read-only actions and two mutating TUI-only actions, `backup.create` and `routing.generation.source.select`.

- The Backups screen calls `management_action backup.create`; the former direct module invocation has been removed.
- The allow-listed dispatcher rejects non-TTY invocation before calling the backend.
- The backend continues to enforce root, real `/dev/tty` approval, stale-plan rejection, exclusive locking, journal/reconciliation and final-path verification.
- The action metadata declares its mutation lifecycle and explicitly disables CLI exposure. There is no `backup create` CLI route.
- Restore remains disabled.

Current menu catalog: 60 entries / 56 distinct action IDs; 29 shared-dispatcher entries and 31 legacy-direct entries. The remaining legacy-direct safety classes are 30 mutating and one destructive. All read-only actions remain on the shared dispatcher.

Acceptance on exact HEAD:

- Push Fast/static + Integration/filesystem: **PASS**, run [49324772334](https://github.com/brusvv/server-deployment/actions/runs/49324772334).
- PR Fast/static + Integration/filesystem: **PASS**, run [49324792593](https://github.com/brusvv/server-deployment/actions/runs/49324792593).
- Migration/API fixtures: **PASS**, run [49324792585](https://github.com/brusvv/server-deployment/actions/runs/49324792585).

The dispatcher is still an allow-listed Bash case statement, not a generic mutation engine. The next refactoring step is a typed plan/result contract that preserves operation status, cancellation, recovery-required and verified outcomes without moving backend safety policy into menu code.


## Typed action contracts — 2026-12-14

Implementation HEAD: `917377a1ccd73f2fa6e2ca9bb758d5d57da900fa` (CI validation pending).

Added pure immutable models in `lib/management/action_contracts.py`:

- `PlanTarget` records a concrete resource ID, ownership classification and optional expected-state fingerprint.
- `ActionPlan` records action/operation IDs, UTC timestamp, targets, preconditions, expected effects, confirmation requirement and a deterministic SHA-256 digest.
- `ActionResult` normalizes succeeded, verified, cancelled, failed and recovery-required outcomes, including stable message codes, verification checks, recovery reference and exit code.

Contract tests are in `tests/management-action-contracts.py`, registered in `tests/test-manifest.json` and the Fast/static suite.

This batch adds no new executable action, does not alter the dispatcher or menu, and does not persist generic plans/results. Backend safety checks, capability/ownership gates, confirmation, journaling and recovery remain outside the model. The next step is to audit actual mutating menu call graphs and choose one existing config-only workflow for a vertical-slice integration; no speculative action ID is assumed.


## First config-only mutation candidate audit — 2026-12-14

The menu catalog contains two existing entries for source selection:

- `routing.generation_source.select_local`
- `routing.generation_source.select_github`

Both are currently `legacy_direct` and call `python3 lib/routing/protection_manager.py generation-source-set local|github` from `installer/management/menus/routing-domain-sources.sh`. They are not registered in `config/management-actions.json` and do not use the shared dispatcher.

Backend path: `protection_manager.py` → `generation_source.write_source_selection()` → `STATE_DIR/routing/generation-source.yaml`.

Current behavior and boundary:

- Selection writes only the source-choice YAML. It does not fetch or update the GitHub snapshot; snapshot synchronization occurs later in `prepare_generation_source()`.
- The writer already uses a same-directory temporary file, fsync, atomic `os.replace`, mode 0600 for the file and 0700 for its parent.
- Gaps before migration: no inter-process lock, no compare-and-swap check against the state previewed by the operator, no post-write read-back verification and no normalized typed result.
- The current menu performs an explicit source choice but does not show a mutation plan or ask for a separate confirmation.
- Existing tests in `tests/source-provider.py` cover basic source selection, permissions and later snapshot behavior, but not stale-plan rejection, writer concurrency, interrupted atomic replacement or normalized action results.

This is the preferred first vertical slice for the typed contract because it changes one private configuration file and does not itself reload a service, change firewall state, call Panel APIs or synchronize the remote snapshot. It is not yet safe to migrate until the writer and tests cover the gaps above.


## Generation source selection migration — 2026-12-14

Implementation HEAD: `4d9643bab9279ec14aecfe8054c1a86889c4ec26`.

The four generation-source menu callsites now use the same registered action ID, `routing.generation.source.select`, with `--source local|github`. The old `routing.generation_source.select_local` and `routing.generation_source.select_github` catalog IDs were consolidated because source is an input to one operation, not two different operations.

- Registry: mutating, `mutates_host: true`, `requires_root: true`, `requires_tty: true`, `entrypoints: ["tui"]`.
- Dispatcher: allow-listed argument validation, no-TTY refusal, backend invocation. No CLI exposure.
- Backend: creates and prints a typed ActionPlan, requires explicit TTY y/yes, obtains exclusive flock, performs SHA-256 compare-and-swap, writes atomically, fsyncs file and parent directory, reads back the result and returns typed ActionResult.
- Outcomes: `verified`, `cancelled`, `failed`, or `recovery_required`. Post-replace uncertainty is not reported as an ordinary failure.
- Scope: only the source-selection YAML changes. GitHub snapshot fetch remains separate.

Tests in `tests/source-provider.py` cover lock mode, stale plan, concurrent competing plans, pre-publication failure and post-publication read-back failure. `tests/management-actions-contract.py` covers the registry, TUI-only route and TTY boundary.

Current inventory: 27 registered actions (25 read-only, two mutating); 60 menu entries / 56 distinct IDs; 29 shared-dispatcher / 31 legacy-direct entries. Legacy-direct entries: 30 mutating, one destructive.

Push Fast/static and Integration/filesystem passed on implementation HEAD (run `49330869928`). Matching PR Fast/static passed; PR Integration/filesystem was still running at documentation time. Migration/API fixtures passed (run `49330885837`).


## `routing.sources.edit` — typed lifecycle implementation checkpoint (2026-12-14)

The config-only source editor has advanced from audit to a typed backend lifecycle, but is not yet migrated to the shared Dispatcher.

- Preserved the editor, private staging file, YAML validation, unified diff and exact `SAVE` UX.
- `ActionPlan` binds the original override fingerprint and exact candidate-document SHA-256.
- The backend revalidates the candidate digest, locks the full stale-check/backup/replace sequence and rejects stale editors.
- Backup uses no-overwrite publication, directory fsync and independent byte/hash/mode verification.
- Override write uses atomic replace, parent-directory fsync and final byte/type/mode verification.
- Plan-driven save returns typed `ActionResult`; uncertain post-publication verification returns `recovery_required`.
- Tests cover verified save, stale editor, two concurrent sessions and post-replacement effective-manifest failure.

Additional fault injection covers backup name collision, backup fsync failure, backup read-back failure with preservation, override replace failure and post-replace read-back I/O failure mapped to recovery-required.

Recovery-required results now carry the exact override file path and direct the operator to inspect the file and timestamped backup directory before retrying; no automatic rollback is attempted.

Exact implementation HEAD `e0ac5b78d02e4820503f19dae5d95c6ad33bb8d8`: push Fast/static + Integration/filesystem **PASS** (run [49342501717](https://github.com/brusvv/server-deployment/actions/runs/49342501717)); PR Fast/static + Integration/filesystem **PASS** (run [49342526062](https://github.com/brusvv/server-deployment/actions/runs/49342526062)); PR Migration/API fixtures **PASS** (run [49342525879](https://github.com/brusvv/server-deployment/actions/runs/49342525879)).

Remaining acceptance before Dispatcher migration: backup collision/write/fsync/read-back fault injection, override replace/read-back fault injection, and actionable recovery guidance. Do not combine with provider switching, artifact generation/update, Panel synchronization or firewall changes.


## Dispatcher migration — `routing.sources.edit` (2026-12-14)

The typed source-editor lifecycle passed its fault matrix and is now registered with the shared Dispatcher.

- Registry action: `routing.sources.edit`, mutating, root-required, TTY-required, TUI-only.
- The Dispatcher rejects arguments, non-TTY and non-root calls; the backend independently checks TTY/root.
- The existing source editor menu callsite now invokes the Dispatcher; presentation remains unchanged.
- No CLI route is registered.
- Registry metadata documents exact `SAVE`, CAS, backup, verification and recovery requirements.
- Recovery-required uses exit code 2 and identifies the override file to inspect.

Current inventory: **28** registered actions (25 read-only, three mutating); **60** menu entries / **56** distinct IDs; **30** shared-dispatcher / **30** legacy-direct. Remaining legacy-direct entries: 29 mutating, one destructive.

Exact implementation HEAD `3bbe91a7926d0877bd558297ce9e50a4daccce7f`: push Fast/static + Integration/filesystem **PASS** (run [49343597593](https://github.com/brusvv/server-deployment/actions/runs/49343597593)); PR Fast/static + Integration/filesystem **PASS** (run [49343613745](https://github.com/brusvv/server-deployment/actions/runs/49343613745)); PR Migration/API fixtures **PASS** (run [49343613856](https://github.com/brusvv/server-deployment/actions/runs/49343613856)).

Next: re-audit the remaining mutating legacy-direct actions by resource lifecycle and select one bounded workflow. Do not bulk-migrate unrelated actions.


## Historical audit snapshot — `routing.dlc.prepare`

> Superseded by the implementation checkpoint in the current inventory section below and [Routing DLC prepare design](../07_repository_audit/ROUTING_DLC_PREPARE_ACTION_DESIGN.md). The former direct `prepare-dlc` call graph and missing-lock findings no longer describe the current branch.


---

## Current management UI/action inventory — code/test checkpoint `decc083954a9c2e89b384e7c51fddeb1bca0ccfa` (2026-12-15)

This source refresh supersedes the older inventory counts above.

- Registry: 30 actions (25 read-only, five mutating).
- Menu catalog: 60 callsites / 56 unique action IDs.
- Shared dispatcher: 32 callsites.
- Legacy direct: 28 callsites (27 mutating, one destructive).
- All catalogued read-only actions use the shared dispatcher.
- Mutating TUI-only actions: `backup.create`, `routing.generation.source.select`, `routing.sources.edit`, `routing.dlc.prepare`, `routing.sources.provider.select`.
- Remaining notable legacy actions: Client Whitelist update/reconcile/apply/disable, Response Rules configuration, Xray Server Guard apply/update/rollback, nftables apply/update, source-update scheduling/execution/approval/rollback, HAProxy/Xray inbound configuration, WARP, Bridge, Remnawave API configuration and user migration.
- The target top-level task-oriented menu is still not implemented. Current source navigation remains the older menu arrangement.
- The catalog remains a callsite inventory, not a complete navigation graph, state-probe map or external-tool handoff contract.
- CLI parsing and the shared dispatcher remain separately maintained handwritten Bash routers; JSON action metadata is not yet the executable source of truth.

### `routing.dlc.prepare` — migrated multi-resource workflow

The Domain Sources menu now routes through the shared dispatcher. The action is TUI-only, root-required and TTY-required; the legacy direct `prepare-dlc` parser branch has been retired. The backend displays a plan for the Generation snapshot and pinned DLC checkout, requires explicit confirmation, revalidates config/manifest observations, and holds separate resource locks through exact-SHA fetch/checkout and verification.

The local Generation manifest is securely read once and the exact bytes passed to the YAML parser are fingerprinted in the plan. Dirty local worktrees remain supported; changing the manifest after preview makes the plan stale. Existing managed checkouts advance only by fast-forward, shallow Generation snapshots are deepened before ancestry validation, and failed apply operations attempt resource-specific rollback or cleanup. The orchestrator preserves both outcomes and returns typed `PARTIAL` or `RECOVERY_REQUIRED` results without cross-resource rollback. There is no durable journal.

The menu wrapper now distinguishes partial completion and recovery-required results in English and Russian. Detailed design and fault-injection coverage are in [Routing DLC prepare design](../07_repository_audit/ROUTING_DLC_PREPARE_ACTION_DESIGN.md).

### `routing.sources.provider.select` — migrated two-file transaction

The Domain Sources menu now routes through the shared dispatcher. The action is TUI-only, root-required and TTY-required. Its reviewed plan binds provider/override/manifest paths and digests, candidate bytes and the exact manifest bytes used for parsing. It holds the override editor lock and a provider-config lock through revalidation, staged publication and final effective-manifest verification. A durable phase journal supports rollback and recovery on the next invocation; no-op selections do not rewrite files.

The workflow preserves the existing provider/category/custom-repository prompts and exact remote commit pinning. It does not rebuild Client Whitelist artifacts, synchronize Panel templates or change firewall state. Detailed behavior and fault-injection coverage are in [Source Provider Transaction Design](../07_repository_audit/SOURCE_PROVIDER_TRANSACTION_DESIGN.md).

`routing.client_whitelist.update` is the next bounded multi-resource mutation to audit. It publishes the local whitelist and provenance sidecar before synchronizing Panel templates; a Panel failure currently returns exit 1 even though the artifact is already changed. See §30 of [Refactoring Roadmap](../07_repository_audit/REFACTORING_ROADMAP.md).

The complete current continuation order is in [Refactoring Roadmap](../07_repository_audit/REFACTORING_ROADMAP.md); exact source and CI evidence are in [Routing DLC prepare design](../07_repository_audit/ROUTING_DLC_PREPARE_ACTION_DESIGN.md) and [Refactoring Roadmap](../07_repository_audit/REFACTORING_ROADMAP.md).

 
## Current UI/action inventory — exact branch HEAD `f6835ee21bd868cb2c7264a677b6224fb7a3090a` (2026-12-15)

This section supersedes all earlier current-state counts in this document. The implemented navigation itself is unchanged; the target task-oriented hierarchy remains design-only.

### Counts

| Measure | Current |
|---|---:|
| Registered actions | 30 |
| Read-only registered actions | 25 |
| Mutating registered actions | 5 |
| Menu callsites | 60 |
| Distinct menu action IDs | 56 |
| Shared-dispatcher callsites | 32 |
| Legacy-direct callsites | 28 |
| Read-only menu callsites | 24 |
| Mutating menu callsites | 35 |
| Destructive menu callsites | 1 |

All 24 read-only menu callsites use the shared dispatcher. Eight mutating callsites are migrated: backup creation, four Generation source-selection callsites, source-override editing, pinned DLC preparation and GeoSite provider selection. The remaining 27 mutating and one destructive callsites remain legacy-direct. All five registered mutating actions are TUI-only; mutating CLI exposure remains disabled.

### Current implemented mutation actions

- `backup.create` — journaled local archive creation; restore is not enabled.
- `routing.generation.source.select` — typed, locked, compare-and-swap config-only selection.
- `routing.sources.edit` — typed and confirmed override-editor publication with backup and recovery reporting.
- `routing.dlc.prepare` — plan-bound, per-resource-locked Generation/DLC checkout preparation with `PARTIAL` and `RECOVERY_REQUIRED` outcomes; no durable journal.
- `routing.sources.provider.select` — journaled provider-config + override two-file transaction with deterministic lock order and recovery.

### GeoIP backend status (not a management action)

The new GeoIP provider and cache-transaction modules are not registered in the action registry or menu catalog. They expose backend contracts for validated Xray `geoip.dat` release discovery, protobuf inventory, digest-bound preview, journaled private cache/config publication and recovery. They explicitly do not activate the database in Xray and currently have no TUI or CLI action. Do not include them in dispatcher-coverage counts.

### Remaining UI/CLI architecture work

- The top-level menu remains the legacy arrangement (Backups, Diagnostics, Routing, Network services, Data transfer, Remnawave API setup, External panels, Uninstall, Overview).
- The agreed task-oriented navigation is not implemented.
- Dispatcher cases, CLI parsing and JSON action metadata are still maintained separately; the registry is not the executable source of truth.
- The callsite catalog validates managed menu labels, not the full navigation graph, state probes, visibility, subprocesses or external-tool handoffs.
- Mutating CLI commands remain intentionally unavailable pending workflow-specific plan, approval, ownership, revalidation, journal, verification and recovery contracts.


## Repeat audit refresh — exact source baseline `56688df78ac17b814e9a9fca946c73e5e56bb4f5` (2026-12-16)

The registry/catalog counts have not changed since the preceding refresh: **30** registered actions (25 read-only, five mutating), **60** menu callsites / **56** unique action IDs, **32** shared-dispatcher rows and **28** legacy-direct rows. The catalog contains 24 read-only, 35 mutating and one destructive row. All read-only rows use the shared dispatcher; 27 mutating and one destructive callsites remain direct.

The actual home menu remains the legacy nine-choice layout. The task-oriented seven-area menu is still a target, not an implementation. User migration is still in the top-level Data Transfer area, and the CLI parser, Bash dispatcher and JSON metadata remain separately maintained. The catalog does not validate the complete navigation/state-probe/external-tool graph.

### TUI operation result reporting

The common `manage_run()` wrapper now recognizes exit code 2 as `RECOVERY_REQUIRED` for all four plan-driven actions that expose that result: `routing.dlc.prepare`, `routing.sources.provider.select`, `routing.generation.source.select` and `routing.sources.edit`. It continues to show generic failure for unrelated actions returning 2. The generation-source registry's failure-code metadata now includes the recovery code. A focused regression executes the actual wrapper function with a stub backend and checks both sides of this distinction.

The UI still computes several visibility states locally inside screen handlers. This remains a separate inspector/policy extraction task; it was not mixed into the result-reporting fix.


## Final result verification — source/test HEAD `8511c2ad966bd4523313a33074e53446bd9d3cee` (2026-12-16)

The registry comparison is now explicit: earlier checkpoint **27 actions (25 read-only, two mutating)** → current **30 actions (25 read-only, five mutating)**. The added registered mutating workflows are `routing.sources.edit`, `routing.dlc.prepare` and `routing.sources.provider.select`. The menu catalog remains 60 rows / 56 IDs; the actual split is 32 shared-dispatcher / 28 legacy-direct, with the latter comprising 27 mutating and one destructive row.

The `manage_run()` recovery-status fix and regression passed Fast/static and Integration/filesystem in both Push ([49689710866](https://github.com/brusvv/server-deployment/actions/runs/49689710866)) and PR ([49689722510](https://github.com/brusvv/server-deployment/actions/runs/49689722510)); Migration/API fixtures passed ([49689722616](https://github.com/brusvv/server-deployment/actions/runs/49689722616)). The final test executes the real wrapper function with a stub backend and checks that unrelated exit-2 results remain ordinary failures.

This validates the source/test checkpoint only. It does not complete the entire UI redesign, migrate the remaining 27 mutating legacy-direct callsites or establish live VPS acceptance.


## Current audit refresh — exact source HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

This section supersedes the older current-state metrics above. The previous `8511c2a` source/test checkpoint remains historical evidence.

### Exact action and callsite counts

| Measure | Current |
|---|---:|
| Registered action IDs | 30 |
| Registered read-only actions | 25 |
| Registered mutating actions | 5 |
| Bash dispatcher action cases | 30 |
| Catalogued menu rows / unique menu keys | 60 / 60 |
| Distinct action IDs referenced by the menu catalog | 56 |
| Catalogued shared-dispatcher rows | 32 |
| Catalogued legacy-direct rows | 28 |
| Read-only menu rows | 24 |
| Mutating menu rows | 35 |
| Destructive menu rows | 1 |
| Read-only rows routed through shared dispatcher | 24 / 24 |
| Mutating rows routed through shared dispatcher | 8 / 35 |
| Mutating rows still legacy-direct | 27 / 35 |
| Destructive rows still legacy-direct | 1 / 1 |
| Unique action IDs routed through the read-only CLI | 25 |
| Mutating CLI action IDs | 0 |

The 30 registered IDs match 30 unique allow-listed action cases in `installer/management-actions.sh`. The 25 unique action IDs invoked by `installer/management-cli.sh` are read-only; the five registered mutating IDs remain unavailable through the public management CLI. The eight migrated mutating menu rows represent five IDs because Generation source selection has four menu entries.

The catalog and the source files should not be confused with a complete call-graph inventory. A source scan finds repeated `manage_run` expressions for mutually exclusive rollback branches and repeated use of the `manage_routing_sources_show` label in separate menu screens. The menu-catalog regression verifies that catalogued labels exist and that their declared safety/implementation metadata is consistent; it does not model every navigation edge, state probe, subprocess, external-tool handoff or one-to-one physical invocation. Keep the 60-row figure as the catalog's logical inventory, not as proof that the full runtime graph has 60 nodes.

### Shared-dispatcher and legacy boundaries

The shared dispatcher currently has five mutating IDs:

- `backup.create` — invokes the dedicated journaled backup-creation workflow.
- `routing.generation.source.select` — typed configuration plan and compare-and-swap apply.
- `routing.sources.edit` — typed confirmed override publication with backup and recovery reporting.
- `routing.dlc.prepare` — plan-bound Generation/DLC checkout workflow with per-resource locking and `PARTIAL` / `RECOVERY_REQUIRED` outcomes.
- `routing.sources.provider.select` — journaled two-file provider/override transaction.

The dispatcher is a handwritten Bash `case` allow-list. The action registry is JSON metadata, not the executable source of truth. The CLI parser is another handwritten router. Do not infer registry-derived dispatch, generated CLI routes or full TUI/CLI convergence from the matching IDs and contract tests.

The 27 legacy-direct mutating rows still include Client Whitelist update/enable/disable/reconcile and API setup; Response Rules; Xray Server Guard and nftables apply/update/rollback; routing source-update schedule/run/approve/rollback; Remnawave API/user migration; HAProxy bootstrap enable/disable and Xray inbound configuration; WARP and Bridge. The single destructive menu row, component uninstall, remains fail-closed. No bulk migration is authorized until each resource has a complete plan/confirm/revalidate/apply/verify/recovery contract.

### TUI result semantics and target navigation

The common `manage_run()` wrapper now reports `RECOVERY_REQUIRED` for the four plan-driven configuration/routing actions that can publish state before an error: Generation source selection, source override editing, DLC preparation and provider selection. Other actions returning exit code 2 are not globally mislabeled as recovery. The regression invokes the real wrapper with a stub backend; the exact current branch HEAD passes the configured Fast/static and Integration/filesystem suites.

The home menu remains the legacy nine-choice arrangement (Backups, Diagnostics, Routing, Network services, Data transfer, Remnawave API, External panels, Uninstall and Overview). The proposed task-oriented seven-area navigation is still target architecture, not implemented behavior. Screen handlers continue to calculate some visibility/state themselves. The catalog does not establish a complete visibility/state-probe policy or the subprocess/external-tool graph.

### Acceptance boundary

- Read-only action coverage is mature relative to the rest of the refactor: all 24 read-only menu rows route through the shared dispatcher, and the CLI exposes the 25 read-only registry IDs.
- Mutating migration is deliberately partial: eight catalogued mutating rows use five workflow-specific dispatcher actions; 27 remain direct.
- Mutating CLI exposure remains disabled.
- GeoIP provider/cache is not an action, menu row or dispatcher route. It remains a separate backend with `runtime_active: false`; its descriptor-relative filesystem helpers are not yet integrated into the active GeoIP apply/recovery lifecycle.

Exact-HEAD CI: Push [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721), PR [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857) and Migration/API fixtures [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881) all **PASS** for source/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163`. This remains repository CI evidence, not live VPS acceptance.


## Current UI/action inventory — exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

The GeoIP descriptor-relative transaction work changes no management registry or menu callsites. Current metrics remain:

| Measure | Current |
|---|---:|
| Registered actions | 30 |
| Read-only / mutating registered actions | 25 / 5 |
| Unique dispatcher cases | 30 |
| Menu rows / unique action IDs | 60 / 56 |
| Shared-dispatcher / legacy-direct rows | 32 / 28 |
| Read-only / mutating / destructive menu rows | 24 / 35 / 1 |
| Mutating rows through dispatcher | 8 / 35 |
| Mutating legacy-direct rows | 27 / 35 |
| Destructive legacy-direct rows | 1 |
| Unique CLI action IDs | 25 |
| Mutating CLI IDs | 0 |

All 24 read-only rows use the dispatcher. Five registered mutating actions remain TUI-only. The eight migrated menu callsites represent five mutating action IDs.

### GeoIP backend is not a management action

GeoIP now has a completed descriptor-relative private cache transaction and crash-recovery path, but no action registry entry, menu option or CLI route. It remains runtime_active=false; its private cache is not the active Xray Resource Directory. Do not count it as a new UI migration.

### Current boundaries

The target task-oriented navigation remains design-only. The legacy home menu is still implemented. Registry metadata, dispatcher cases, CLI parser and TUI screen handlers remain separate handwritten/runtime structures. The menu catalog is not a complete navigation graph or inventory of every subprocess/state probe. The remaining 27 mutating and one destructive callsites remain direct. Component uninstall and restore remain fail-closed.

Exact source/test HEAD and CI are recorded in the current branch checkpoint.
