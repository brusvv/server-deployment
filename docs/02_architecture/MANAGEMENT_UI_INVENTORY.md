# Management UI Inventory and Action Mapping

> Source inventory verified at branch checkpoint
> `b6703cd433dd08126b04babbf3a08dd8fec3c0f1` (2026-12-14).
> This document records current source paths and implemented routes; it does
> not claim that every menu action has a shared CLI implementation.

## Purpose

Keep a current, source-backed map of management navigation and executable
actions. Menu numbers and translated labels are presentation only. Stable
action IDs are the dispatch contract; navigation nodes are not executable
actions.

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


## Source refresh — exact PR HEAD `b6703cd` (2026-12-14)

This refresh supersedes the older `f1ad689` inventory figures above.

- Action registry: **10** unique read-only actions.
- Menu catalog: **60** entries and **57** distinct action IDs.
- Implementation mapping: **9** `shared_dispatcher` entries and **51** `legacy_direct` entries.
- Legacy safety breakdown: **15 read-only**, **35 mutating**, **1 destructive**. The safety classes total 51; the remaining nine entries use the shared dispatcher.
- The 15 remaining read-only menu entries are:
  - `backup.list` (`manage_backup_list`);
  - `cascade.audit` (`manage_audit`);
  - `routing.client_whitelist.preview_sources` (`manage_routing_source_preview`);
  - `routing.client_whitelist.inspect` (`manage_client_whitelist_status`);
  - `routing.client_protection.preview` (`manage_client_protection_preview`);
  - `routing.client_protection.disable_preview` (`manage_client_whitelist_disable_preview`);
  - `remnawave.client_templates.inspect` (`manage_client_templates_inspect`);
  - `protection.xray_server_guard.inspect` (`manage_routing_server_guard_inspect`);
  - `protection.xray_server_guard.preview` (`manage_routing_server_guard_preview`);
  - `protection.xray_server_guard.rollback_preview` (`manage_routing_server_guard_rollback_preview`);
  - `protection.xray_server_guard.backups.list` (`manage_routing_server_guard_backups`);
  - `protection.xray_server_guard.allowlist.inspect` (`manage_routing_server_guard_allowlist_status`);
  - `protection.nftables_guard.preview` (`manage_routing_nft_guard_preview`);
  - `routing.source_updates.report` (`manage_routing_auto_report`);
  - `remnawave.users.audit` (`manage_users_audit`).

### Verified CI evidence for this exact HEAD

- PR workflow `49183930682`: Fast/static and Integration/filesystem jobs both **success** (job IDs `151303040279` and `151303039875`).
- PR workflow `49183930678`: Migration/API fixture workflow **success**.
- Push workflow `49183925503`: shell-checks workflow **success**.

These runs do not establish live VPS, Remnawave Panel or client traffic acceptance.

### Next UI/CLI batch

1. Keep all 35 mutating and the single destructive legacy entry out of the generic dispatcher until the plan/approval/ownership/revalidation/journal/verify/recovery contract is implemented.
2. Continue the 15 read-only entries in small behavior-preserving slices. Candidate first slice: Server RU Guard read-only inspect/preview/rollback-preview/backup-list/allowlist inspection and nftables preview. These adapters must validate typed profile/backup arguments, preserve the current backend commands, and never invoke apply/rollback.
3. Before moving a TUI callsite, prove parity between the old and new argument vectors and test missing, repeated, empty and unknown arguments. Preserve the existing TUI profile default `StealConfig`; do not silently make it a dispatcher default for CLI.
4. Add callsite tests that fail if migrated read-only actions retain direct backend invocations in screen handlers.
5. Update the inventory and exact-HEAD checkpoint on every follow-up baseline; do not copy old counts from earlier commits.

This is an inventory and work-order refresh only. It does not claim the candidate actions have been migrated.
