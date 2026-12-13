# Management UI Inventory and Action Mapping

> Verified against `feature/mtproxyl-haproxy-nginx-inspector` at baseline
> `449ca9769d0dc95d19cceb50ede58ad45c2c9b7b`. This is a source inventory,
> not an assertion that every action already has a standalone CLI command.

## Purpose

Keep a machine-checkable inventory of management menu nodes and their
corresponding stable action IDs / command IDs. Menu numbers and translated
labels are presentation only. An action must not exist only as an untracked
`case` branch in a large menu function.

## Current top-level management navigation

| Menu order | Current key | Current function | Target area |
|---:|---|---|---|
| 1 | backups | `manage_backups_menu` | Backups |
| 2 | diagnostics | `manage_diagnostics_menu` | Diagnostics |
| 3 | routing | `manage_routing_menu` | Ingress, routing and protection |
| 4 | network-services | `manage_network_services_menu` | WARP, bridge, MTProxyL, HAProxy |
| 5 | data-transfer | `manage_data_transfer_menu` | Migration and user audit |
| 6 | api | direct action | Remnawave API setup |
| 7 | external-panels | `manage_external_panels_menu` | External management tools |
| 8 | uninstall | `manage_uninstall_menu` | Lifecycle / uninstall |

## Existing screen inventory

| Screen key | Current function | Responsibility |
|---|---|---|
| `overview` | `manage_menu` | status snapshot |
| `backups` | `manage_backups_menu` | backup create/list |
| `diagnostics` | `manage_diagnostics_menu` | server audit and validation |
| `uninstall` | `manage_uninstall_menu` | uninstall component/self |
| `quick-checks` | `manage_quick_checks_menu` | route quick checks |
| `routing-generation-source` | `manage_generation_source_menu` | generation source selection |
| `routing-source-settings` | `manage_domain_source_settings_menu` | provider and source configuration |
| `domain-sources` | `manage_domain_sources_menu` | source preparation/preview/update |
| `client-whitelist` | `manage_client_whitelist_menu` | status/preview/enable/disable/reconcile |
| `client-subscriptions` | `manage_client_subscriptions_menu` | client rules/templates |
| `xray-server-guard` | `manage_xray_server_guard_menu` | preview/apply/config profile |
| `nftables-guard` | `manage_nftables_guard_menu` | preview/apply host firewall |
| `server-protection` | `manage_server_protection_menu` | Xray and nftables guards |
| `source-updates` | `manage_source_updates_menu` | schedule/report/approve/rollback |
| `route-diagnostics` | `manage_route_diagnostics_menu` | domain route, quick checks, API |
| `routing` | `manage_routing_menu` | all routing and protection features |
| `data-transfer` | `manage_data_transfer_menu` | users migration/audit |
| `haproxy-bootstrap` | `manage_haproxy_bootstrap_menu` | SNI bootstrap inspect/apply |
| `network-services` | `manage_network_services_menu` | WARP, bridge, MTProxyL, HAProxy |
| `external-panels` | `manage_external_panels_menu` | eGamesAPI and MTProxyL CLIs |

## Required action mapping

Every actionable option must map to a stable ID. Initial target namespace:

| Domain | Action IDs (target names) | CLI family |
|---|---|---|
| System | `system.status`, `system.inspect`, `system.doctor`, `system.ports.inspect`, `system.services.inspect` | Planned: `manage.sh status/inspect/doctor` |
| Remnawave | `remnawave.api.configure`, `remnawave.api.inspect`, `remnawave.node.inspect`, `remnawave.profile.inspect` | `manage.sh remnawave ...` |
| Ingress | `ingress.inspect`, `ingress.provider.inspect`, `ingress.provider.select` | Planned: `manage.sh ingress ...` |
| MTProxyL | `mtproxyl.inspect`, `mtproxyl.readiness.inspect`, `mtproxyl.runtime.open` | `manage.sh mtproxyl ...` |
| HAProxy | `haproxy.inspect`, `haproxy.preview`, `haproxy.apply`, `haproxy.bootstrap.inspect`, `haproxy.bootstrap.apply` | `manage.sh ingress haproxy ...` |
| Xray | `xray.loopback.inspect`, `xray.proxy_protocol.inspect`, `xray.server_guard.preview`, `xray.server_guard.apply` | `manage.sh ingress xray ...` / `manage.sh protection xray ...` |
| WEB / Selfmask | `web_routes.inspect`, `web_routes.preview`, `web_routes.apply` | `manage.sh ingress web ...` |
| Client whitelist | `client_whitelist.status`, `client_whitelist.preview`, `client_whitelist.enable`, `client_whitelist.disable.preview`, `client_whitelist.disable`, `client_whitelist.reconcile` | `manage.sh protection client-whitelist ...` |
| nftables | `nft_guard.preview`, `nft_guard.apply`, `nft_guard.status` | `manage.sh protection nftables ...` |
| Routing sources | `routing.sources.inspect`, `routing.sources.configure`, `routing.sources.preview`, `routing.sources.update`, `routing.sources.rollback` | `manage.sh routing sources ...` |
| Scheduled updates | `routing.updates.status`, `routing.updates.configure`, `routing.updates.run`, `routing.updates.approve`, `routing.updates.rollback` | `manage.sh routing updates ...` |
| Backups | `backup.create`, `backup.list`, `backup.validate`, `backup.restore.plan`, `backup.restore.apply` | `manage.sh backup ...` |
| Migration | `migration.users.plan`, `migration.users.run`, `migration.users.audit` | `manage.sh migration ...` |
| Lifecycle | `uninstall.inspect`, `uninstall.plan`, `uninstall.apply` | `manage.sh uninstall ...` |
| Manager | `manager.update.inspect`, `manager.update.plan`, `manager.update.apply` | `manage.sh update ...` |

Initial implemented read-only IDs: `system.overview.inspect`, `routing.status.inspect`, `routing.sources.list`, `routing.source_updates.inspect`, `haproxy.bootstrap.inspect`, and `mtproxyl.runtime.inspect`. They share the allow-listed dispatcher across the documented CLI/TUI entrypoints. This remains an initial slice, not a complete Action Registry migration. Before exposing mutating commands, connect them to safe workflows, ownership evidence, confirmation, operation journaling, verification and tests.

## Cross-cutting UI contract

- `manage_run` (or its successor) is the single operation runner used by
  menu actions and CLI actions; renderers do not invoke modules directly.
- Menu navigation nodes and action nodes are distinct types.
- Every action has read-only/mutating/destructive/long-running classification.
- Every mutating action declares preconditions, ownership requirements,
  approval level and expected effects.
- No blanket `|| true` may erase operation failure; the screen controller
  handles return status and displays the structured result.
- Pause/Enter-to-continue is a presentation policy, not hidden inside the
  operation implementation.
- RU/EN message keys are required for every visible action/result/error.
- A status view uses shared inspector snapshots, not menu-specific probes.
- Ingress view presents frontend/provider ownership separately from the
  MTProxyL engine choice.
- MTProxyL read-only inspection remains available for unverified installs;
  mutation is gated independently by capabilities and ownership evidence.

## Current implementation hazards to characterize

- `installer/manage.sh` is 763 lines and contains many screen functions.
- There are conditional/feature-dependent menus that render different
  choices based on state; their option IDs must remain unique independent
  of displayed numbers.
- Some screen functions are one-line dispatchers to other functions.
- External management CLIs are launched from menu handlers; separate their
  launch action from menu rendering.
- Some handlers intentionally exit the management process (e.g. self
  uninstall); model this as an explicit terminal action result, not a
  generic menu callback side effect.
- Existing tests are partly source-contract assertions and partly PTY tests;
  preserve both until the new command/action contracts have executable
  coverage.

## CI contract tests to add

1. Unique menu keys, action IDs and CLI route names.
2. Every actionable menu item maps to a known action or external-tool action.
3. Every action appears in the RU and EN catalogs, or is explicitly internal.
4. Every mutating action declares precondition, approval and ownership gates.
5. Menu numbering is not used as a dispatcher identifier.
6. Management CLI and TUI resolve to the same action ID.
7. Every exposed CLI command has help, usage and exit-code tests.
8. JSON stdout is a single valid document; progress and warnings are stderr.

## Initial CLI implementation status

Root `manage.sh` has two modes:

- no arguments: preserve the existing interactive management TUI;
- explicit arguments: dispatch to `installer/management-cli.sh`.

Implemented read-only routes. The CLI adapter and the matching TUI menu entries both dispatch through the allow-listed `installer/management-actions.sh` function using the same stable IDs:

| Command | Action target | Backend |
|---|---|---|
| `manage.sh routing status --json` | `routing.status.inspect` | `lib/routing/protection_manager.py status` |
| `manage.sh ingress haproxy-bootstrap status [--json]` | `haproxy.bootstrap.inspect` | `lib/haproxy_bootstrap_manager.py status` |
| `manage.sh ingress mtproxyl inspect` | `mtproxyl.runtime.inspect` | `checks/mtproxyl-runtime-inspect.py` |

`manage.sh --help` documents only the implemented routes. The shared dispatcher is backed by `config/management-actions.json`; CI verifies metadata, dispatcher IDs and TUI/CLI callsite parity. It is an initial typed metadata contract, not yet the complete ActionDefinition schema. Mutating CLI actions
are intentionally not exposed yet. The initial route test uses a disposable
checkout and a fake `python3` executable; it does not touch host services.

Important correction: `installer/manage.sh` is the interactive TUI, while
root `manage.sh` is the stable operator entrypoint and now dispatches explicit
arguments to the non-interactive CLI adapter. `installer/main.sh` remains the
top-level install/manage selector.

The canonical initial action metadata is stored in `config/management-actions.json`; the allow-listed implementation is `installer/management-actions.sh`. `tests/management-actions-contract.py` checks that every registered action is implemented and exposed consistently.
