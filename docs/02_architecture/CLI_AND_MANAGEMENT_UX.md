# CLI, Installer and Management UX Architecture

> Status: TARGET / architectural decisions for `feature/mtproxyl-haproxy-nginx-inspector`.
> Historical baseline: `449ca9769d0dc95d19cceb50ede58ad45c2c9b7b`. The current focused management UI/CLI re-audit is recorded in Section 19.
> This document extends the current installer/profile architecture. It does not
> replace the existing module, inspector, workflow or ownership boundaries.

## 1. Product decision

`server-deployment` has two distinct operator surfaces that must remain distinct:

1. **Installer** (`install.sh`, `installer/`): first deployment, profile selection,
   configuration wizard and ordered profile stages.
2. **Management** (`manage.sh`, `installer/manage.sh`): day-2 operations,
   inspection, maintenance, protection, routing, backups and recovery.

They share command contracts, state models, inspection providers, operation
results, confirmation policy, localization and presentation primitives. They
must not become one giant menu or one giant shell script.

Interactive menus are one adapter. Non-interactive commands are another.
Both must call the same application workflows; neither owns business logic.

## 2. Target architecture

```text
                         server-deployment

 install.sh                                      manage.sh
    |                                               |
 Installer CLI                                 Management CLI
 Profile / stage router                       Management command router
 Installer TUI / wizards                       Management TUI
    |                                               |
    +---------------- Shared application boundary --+
                            |
             Command / Action Registry
                            |
       +--------------------+----------------------+
       |                    |                      |
   Inspectors          Plans / Policy          Workflows
       |                    |                      |
       +--------------------+----------------------+
                            |
               Operation Lifecycle / Journal
                            |
             Domain / Provider Adapters
                            |
       Remnawave, Xray, HAProxy, MTProxyL,
       Telemt, Docker, systemd, nftables, files
```

Keep domain inspectors read-only. Keep provider adapters responsible for
external effects. Keep orchestration and policy out of rendering functions.

## 3. Installer surface

Intended command grammar:

```bash
install.sh                         # interactive profile/install wizard
install.sh --check                 # read-only validation/preflight
install.sh --list-profiles
install.sh --profile extended-plus
install.sh --profile extended-plus --plan
install.sh --profile extended-plus --run
install.sh --stage mtproxyl --plan
install.sh --stage mtproxyl --run
```

Existing flags and exit-code semantics remain authoritative until explicitly
changed with tests. The examples describe the target CLI shape, not an assertion
that all flags currently exist.

Installer interaction contract:

- Profile selection and domain/configuration wizards collect input only.
- The selected profile is shown with exact ordered stages, required/optional
  status, preconditions and expected effects before confirmation.
- No package/service/firewall/API/config mutation before confirmation.
- Stages execute only through the profile orchestrator.
- Required stage failure stops the profile. Optional skip/failure retains its
  existing distinct status semantics; it must not be reported as installed.
- Non-TTY invocation never silently opens a menu or waits for input.
- A wizard input source (TTY, argv, config file, JSON) produces the same
  validated configuration model.

Do not collapse install, update, repair and migration into a generic install
operation. Their preconditions and rollback guarantees differ.

## 4. Management surface

Target command families:

```bash
manage.sh --help
manage.sh routing status --json
manage.sh routing sources --json
manage.sh routing updates status --json
manage.sh ingress haproxy-bootstrap status [--json]
manage.sh ingress mtproxyl inspect [--json]

# Planned command families (not yet implemented):
manage.sh status [--json]
manage.sh inspect [component] [--json]
manage.sh doctor [--json]
manage.sh operations list [--json]
manage.sh backup create|list|validate
manage.sh ingress haproxy inspect|preview|apply
manage.sh ingress xray inspect|preview
manage.sh protection inspect|preview|apply
manage.sh warp inspect|preview|apply
manage.sh uninstall inspect|plan|apply
manage.sh update check|plan|apply
```

Commands are stable identifiers and must not depend on menu numbers or labels.
Read-only commands should be scriptable and support JSON output. Mutating
commands must use the same plan/approval/revalidate/apply/verify workflow as
the interactive screen.

Do not expose an apply command before its workflow has an explicit safety
contract, ownership evidence, tests and appropriate recovery behaviour.

## 5. Management TUI: task-oriented information architecture

The agreed working direction is documented in
[Management Navigation and Overview Contract](MANAGEMENT_NAVIGATION_AND_OVERVIEW.md).
It is a design baseline, not a frozen 100% menu specification. Use it to place
current and future capabilities; refine labels and grouping when the complete
navigation/action graph is reconciled.

The Russian top-level labels are:

1. **Обзор** (Overview).
2. **Remnawave**.
3. **Входящий трафик** (Ingress).
4. **Маршрутизация и защита** (Routing & Protection).
5. **Туннели и внешние соединения** (Tunnels & External Connections).
6. **Резервные копии** (Backups).
7. **Система и обслуживание** (System & Maintenance).

0 — Выход (Exit) is navigation, not a domain. The canonical navigation contract
defines the recommended second-level grouping, placement of migration and
external tools, terminology, and feature-availability rules. Do not create
parallel top-level sections for Migration, Diagnostics, External Panels, API
or individual components when they belong inside one of these domains.

A section or action is shown only when its capability is registered or when
a meaningful blocked state needs to be explained. Do not present an
unimplemented workflow as an available command. In particular, backup restore
and component removal remain unavailable until their respective safety and
recovery contracts pass.

### 5.1 Ingress UX

MTProxyL and HAProxy are related but separate components. The UI must display:

- selected frontend/provider: MTProxyL-managed HAProxy or external HAProxy;
- selected MTProxyL engine/runtime separately from the frontend provider;
- detected owner and evidence, not merely a matching service/file name;
- listener and port topology (TCP/UDP where relevant);
- Xray loopback endpoint and PROXY protocol sender/receiver state separately;
- WEB/Selfmask/Panel/Node SNI route readiness;
- active config path, candidate config path and validation result;
- apply/reload outcome and last known-good backup reference.

Inspection remains available for an unverified MTProxyL installation. Lack of
verification blocks unsafe mutation/adoption where required; it must not hide
read-only diagnostics or impose a blanket inspection restriction.

Never auto-switch the HAProxy owner/provider. Provider selection is explicit.
The engine choice and frontend ownership are orthogonal decisions.

## 6. Shared command and action contract

All user-visible operations receive stable IDs independent of shell file,
menu label, number or CLI spelling. Example IDs:

- `system.inspect`, `system.doctor`, `system.ports.inspect`
- `remnawave.inspect`, `remnawave.api.inspect`, `remnawave.node.inspect`
- `ingress.inspect`, `ingress.provider.select`
- `mtproxyl.inspect`, `mtproxyl.readiness.inspect`
- `haproxy.inspect`, `haproxy.plan`, `haproxy.apply`
- `xray.loopback.inspect`, `xray.proxy_protocol.inspect`
- `routing.domain.inspect`, `routing.protection.preview`,
  `routing.protection.apply`
- `backup.create`, `backup.list`, `backup.validate`
- `operation.list`, `operation.inspect`, `operation.recover`
- `installer.profile.plan`, `installer.profile.run`

Each action contract contains:

- stable ID and owning domain;
- input schema with types, required values, bounds and enum constraints;
- read-only / mutating / destructive / long-running classification;
- capability and privilege requirements;
- inspection/precondition requirements;
- ownership/adoption requirement;
- plan and confirmation policy;
- idempotency/retry policy;
- operation result and stable error codes;
- progress event contract;
- supported entrypoints (TUI, CLI, internal workflow).

Use an allow-listed dispatcher; do not construct shell function names from
untrusted command strings and do not use `eval` as a registry mechanism.

## 7. State and result presentation

UI must distinguish:

- **Desired** — selected configuration/target;
- **Observed** — live system inspection;
- **Owned** — resources proven to be managed by this installation;
- **Attested** — operator or external evidence that a precondition is true.

Recommended component state vocabulary:

- `ACTIVE`, `INACTIVE`, `DEGRADED`, `UNKNOWN`;
- `DRIFT`, `CONFLICT`, `UNTRACKED_ACTIVE`;
- `PARTIALLY_INSTALLED`, `NOT_INSTALLED`;
- `RECOVERY_REQUIRED`.

Do not overload one state field with installed/running/owned/healthy.
Represent those as distinct dimensions in the typed snapshot.

Shared operation result:

- `ok` and stable `status` (completed, failed, cancelled, skipped, partial,
  recovery_required);
- `action_id` and optional durable `operation_id`;
- structured `data`, `warnings` and safe `error` details;
- optional progress events;
- exact exit-code mapping at CLI boundary.

Human renderer may display coloured labels, tables and progress. JSON renderer
must emit only the documented result to stdout. Diagnostics go to stderr.
Internal callers should consume structured results, not parse terminal text.

## 8. Wizards and confirmation UX

Any operation that changes VPS state follows:

```text
Inspect -> Collect -> Validate -> Plan -> Preview
        -> Confirm -> Revalidate -> Journal -> Apply -> Verify -> Result
```

The plan should tell the operator:

- what was detected and what is desired;
- exact files, services, containers, ports, firewall rules and API objects
  to be created, changed, restarted or removed;
- provider/engine ownership and supporting evidence;
- whether downtime or connectivity interruption is expected;
- backup/rollback availability and limitations;
- unresolved conflicts and prerequisites;
- which optional stages will be skipped.

Confirmation must name the action and relevant impact. Destructive actions
require stronger confirmation than ordinary apply. `--yes` may satisfy a
declared approval prompt only; it cannot bypass ownership, validation,
precondition, revalidation or recovery safeguards.

Wizard must not write configuration as a side effect of merely browsing
choices. Save/commit configuration only after explicit user confirmation
and successful validation; distinguish local config save from VPS apply.

## 9. Localization and presentation

Keep RU/EN language support. Do not duplicate business logic per language.
Every action/field/error has a stable message key; translation files contain
presentation strings only.

Common presentation primitives should cover:

- title/section/option/status rows;
- tables and key/value summaries;
- warning/error/success output;
- masked secret input;
- validated select/list/yes-no/typed confirmation;
- progress and operation summary;
- consistent Back/Cancel/Exit behaviour.

Use plain text fallback when no TTY, TERM=dumb or NO_COLOR is set. Avoid
unnecessary terminal clearing for piped output or logs.

## 10. Current implementation map and gaps

Initial source review baseline (subsequently extended by the action registry and TUI catalog): 

- `install.sh` is the installer/stage entrypoint; `installer/main.sh` coordinates
  language selection, profile selection, domain wizard and profile stages.
- Root `manage.sh` preserves the interactive TUI when called without arguments;
  explicit arguments now dispatch to `installer/management-cli.sh`.
- `installer/management-cli.sh` currently exposes only read-only routes:
  `routing status --json`, `ingress haproxy-bootstrap status [--json]`, and
  `ingress mtproxyl inspect`. No mutating management CLI command is exposed yet.
- `installer/menu.sh` owns install menu presentation, language loading,
  terminal input, profile selection and profile confirmation.
- `installer/domain-wizard.sh` has separate prompt/render/validation logic.
- `profiles/**/profile.sh` declare stage composition.
- `installer/manage.sh` is the interactive management TUI with many nested
  menu functions; it still owns menu navigation and calls modules, Python tools
  and external helpers through `manage_run`.
- top-level `manage.sh` is a thin launcher.
- `lib/configuration/cli.py` is a focused CLI adapter for settings validate and
  export-env; it is not the whole-project management command router.
- existing state labels already include `ACTIVE`, `INACTIVE`,
  `RECOVERY_REQUIRED`, `DRIFT` and `UNTRACKED_ACTIVE` in management UI.
- RU/EN translations and PTY/contract tests already exist.

Main gaps to address:

1. Installer and management surfaces do not yet share a complete action
   registry/result/error contract.
2. Management CLI command grammar is not yet a first-class, documented
   equivalent for the menu's action set.
3. The management TUI has grown into a large file with many hand-built
   submenus and direct action wiring.
4. Inspector snapshots and UI status rendering are not yet one reusable
   typed presentation contract.
5. Input acquisition and operation execution are still coupled in parts of
   the installer and menu workflows.
6. Current menu/action inventory and translations need a contract test so
   new capabilities cannot silently exist without an entrypoint or docs.

Do not repeat a broad audit when an unrelated module changes. Revisit only
the relevant action/menu contract when its source interface changes.

## 11. Recommended target module boundaries

Keep this minimal; add files when real callers and tests exist:

```text
installer/
  main.sh                 # install TUI/profile stage entrypoint
  menu.sh                 # install presentation and input adapter
  domain-wizard.sh        # configuration collection/validation adapter
  command.sh              # optional future install command router

installer/manage.sh       # temporary facade during decomposition
installer/management/
  router.sh                # management command/action routing
  menus/                   # task-oriented TUI screens only
  presentation.sh          # common human/JSON presentation helpers

lib/
  contracts/               # typed states, results, errors and action contracts
  inspection/              # read-only component inspectors/snapshot aggregation
  planning/                 # operation plans and precondition evaluation
  workflows/                # application-level orchestration
  transactions/             # operation journal, apply and recovery
  providers/                # systemd/docker/filesystem/API adapters
```

Do not create a second generic framework inside `installer/` that competes
with the shared contracts. Do not move all menu code mechanically; separate
presentation from action wiring first.

## 12. Implementation sequence

1. **Contract freeze**: document existing menu/action inventory, stable IDs,
   result/error/status shapes, capability requirements and CLI mapping.
2. **Contract tests**: menu references resolve; every mutating menu item has
   an action ID and safety class; every CLI action maps to the same ID; RU/EN
   keys exist; non-TTY behaviour is deterministic.
3. **Read-only command layer**: implement unified `status`, `inspect`,
   `doctor` and JSON output using existing inspectors. No system mutation.
4. **Shared planning/result interface**: adapt one existing low-risk workflow
   while preserving its underlying operation and rollback semantics.
5. **Management TUI decomposition**: split `installer/manage.sh` by task area
   behind a thin facade, without changing menu behaviour in the same commit.
6. **Ingress UX**: expose provider/engine/ownership/topology as separate
   fields and share existing MTProxyL/HAProxy inspectors.
7. **Installer input adapters**: make profile/domain values injectable via
   CLI/config/TTY while preserving current profile stage contracts.
8. **Mutation command rollout**: add CLI counterparts only after each action
   has plan, ownership, approval, journal, verification and tests.
9. **Deprecation**: remove duplicated paths only when repository-wide search
   and tests prove no remaining callers.

Do not perform production server operations as part of this refactor.

## 13. Testing gates

- TTY and non-TTY tests for both entrypoints, including EOF and Ctrl+C.
- RU/EN message-key completeness and stable message IDs.
- Menu navigation, back/cancel/exit and error return behaviour.
- Menu action and CLI command invoke the same action ID.
- `--json` stdout is valid single-document JSON; stderr holds diagnostics.
- Every management menu entry maps to a registered action or navigation node.
- Every exposed mutating command has precondition, plan, confirmation and
  recovery tests.
- `--yes` cannot bypass hard ownership or safety checks.
- Inspector failure/timeouts result in `UNKNOWN` or explicit degraded status,
  not false healthy state.
- Snapshot fields keep observed/desired/owned/attested distinct.
- Stage/profile required/optional exit semantics remain unchanged.
- Static tests prevent management UI from duplicating inspector logic or
  directly modifying state outside workflow/provider boundaries.

## 14. Non-goals

- Replacing the project with a large TUI library.
- Merging installer and management into a single menu.
- Rewriting all modules or inspectors just to fit a new tree.
- Making menu numbers a public API.
- Allowing discovery by name to imply resource ownership.
- Implementing apply commands before safe workflow contracts exist.

## 15. Related decisions

- `docs/02_architecture/INSTALLER_ARCHITECTURE.md` — current installer/profile
  orchestration model.
- `docs/installer-architecture.md` — detailed profile lifecycle and interaction
  contract.
- `docs/02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md` — ownership/adoption.
- `docs/07_repository_audit/TARGET_ARCHITECTURE.md` — repository-wide target.
- `docs/02_architecture/CONFIGURATION_CONTRACT.md` — configuration sources.

## 16. First implementation slice (current branch)

The command adapter is implemented as a deliberately narrow,
read-only slice:
- `manage.sh status --json` — returns the partial host/deployment overview snapshot.
- `manage.sh ingress mtproxyl inspect [--json]` — returns the existing human report or a versioned structured check report.

- `manage.sh --help` — documents the currently supported command grammar.
- `manage.sh routing status --json` — delegates to the existing
  `lib/routing/protection_manager.py status` report.
- `manage.sh ingress haproxy-bootstrap status [--json]` — delegates to the
  existing SNI bootstrap lifecycle inspector.
- `manage.sh ingress mtproxyl inspect` — delegates to the existing
  read-only MTProxyL/HAProxy runtime inspector.

Root `manage.sh` dispatches explicit arguments to
`installer/management-cli.sh`; no arguments preserve the current interactive
menu path. Both adapters now invoke the same allow-listed
`installer/management-actions.sh` dispatcher for the implemented action
IDs: `system.overview.inspect`, `routing.status.inspect`, `routing.sources.list`, `routing.sourceupdates.inspect`,
`haproxy.bootstrap.inspect`, and `mtproxyl.runtime.inspect`. The Overview TUI
screen and `status --json` CLI both invoke `system.overview.inspect`. The TUI remains TTY-only. The CLI adapter does not
expose mutations, does not reimplement inspector logic and does not change
installer profile execution.

The management regression suites verify command routing with a disposable
fixture and fake Python executable, plus the Overview provider's schema,
timeout handling and conservative UNKNOWN aggregation. They are registered
in `tests/ci-fast.sh` and `tests/test-manifest.json`.

The initial machine-readable registry is `config/management-actions.json`.
It records stable IDs, owning domain, entrypoints, CLI/TUI placement, adapter,
safety class, ownership applicability and exit-code contract. The executable
allow-list is `installer/management-actions.sh`; CI validates parity between
the registry, dispatcher, menu callsites, CLI callsites and RU/EN message keys.
This is the first typed metadata slice, not yet the complete ActionDefinition
contract: rich input schemas, capability predicates, dynamic preconditions,
plans, operation IDs, progress events and structured result payloads remain
future work.

The registry contract is tested by `tests/management-actions-contract.py` and is part of `tests/ci-fast.sh`.


## 17. Full current TUI action inventory

`config/management-menu-actions.json` now catalogs every unique translation key used by a `manage_run` call in `installer/manage.sh` (60 entries at the time of this change). It assigns a stable action ID, owning domain, safety class, whether planning/confirmation is required, ownership-gate applicability, and migration status.

The catalog deliberately distinguishes:
- `shared_dispatcher`: already routed through the common allow-listed dispatcher;
- `legacy_direct`: still executed by the existing TUI adapter and not exposed through CLI.

The catalog does not pretend that legacy actions are already migrated. Mutating and destructive actions remain TUI-only until their application workflow, ownership checks, plan, approval, journal, verification and CLI result contract are ready. The uninstall entry is explicitly classified destructive and remains fail-closed.

`tests/management-menu-catalog.py` compares the catalog against actual `manage_run` callsites. Adding, removing or renaming a menu action without updating its catalog now fails Fast/static CI.


See also: [Management Navigation and Overview Contract](MANAGEMENT_NAVIGATION_AND_OVERVIEW.md) for the target menu tree, overview snapshot, CLI grammar and rollout states.

## 18. Initial Overview implementation (partial v1)

`lib/system_overview.py` emits the `system.overview.inspect` envelope with host facts, bounded Docker/Compose probes, known Remnawave Compose container state/health, HAProxy SNI-bootstrap status, and a bounded local Routing & Protection readiness summary. It does not call remote APIs or mutate host state. Overall status and the broader ingress/protection components remain `UNKNOWN`; the bootstrap subcomponent is explicitly optional, and readiness does not prove that protection is enforced. Missing/partial container topology, missing health data and provider timeouts are represented conservatively. Ownership is never inferred: the ownership ledger is read-only, never auto-initialized, and its validity does not prove live resource ownership. The TUI renders the same snapshot through the temporary Overview entry (option 9); navigation ordering remains deferred.


## 17. Historical UI/UX and command-path audit refresh — 2026-12-14 (superseded)

This checkpoint is based on source review at branch HEAD
`f61fa08107d8d865b66ab2ea0a8abd8fa034ab2d`. It refreshes the measured
baseline below; it does not mark the UI/CLI refactor complete.

### 17.1 Measured current baseline — 2026-12-14

- `installer/manage.sh`: 173 lines and six functions. It is the management
  entrypoint/home-menu module and still owns overview rendering plus shared
  run/pause/status helpers.
- Task-area screens are extracted into focused modules. System, network and
  integrations remain separate; routing is now split into a navigation facade
  (`routing.sh`, 39 lines) and five task modules:
  domain sources (81), client whitelist/subscriptions (73), protection (135),
  source updates (59), and route diagnostics (24). The former 390-line
  routing screen is no longer a single maintenance unit.
- `installer/management-cli.sh`: 164 lines. It still contains a manually
  maintained nested `case` command router.
- `installer/management-actions.sh`: 128 lines. It is an allow-listed Bash
  `case` dispatcher, not yet a registry-driven application engine.
- `config/management-actions.json`: ten stable read-only action definitions,
  including the CLI-only `ingress.providers.inspect` route and the TUI/CLI
  `routing.domain.inspect.full` action.
- `config/management-menu-actions.json`: 60 catalog entries representing
  57 distinct action IDs. Nine entries are marked
  `shared_dispatcher`; 51 remain `legacy_direct`. These counts describe the
  catalog, not every possible navigation option, state probe or external
  tool launch.
- Root `manage.sh` preserves the split: no arguments open TUI; explicit
  arguments enter the non-interactive CLI.
- The current home menu has nine numbered entries plus 0 Back. The prompt
  advertises 1–9/0.
- The CLI exposes read-only command families for preflight, overview, routing
  inspection/status/sources/updates, full route diagnostics, SNI bootstrap
  status, MTProxyL runtime inspection and provider discovery. The `ingress providers inspect` route
  is now the CLI-only `ingress.providers.inspect` action and runs through
  `management_action`; the CLI adapter no longer invokes its Python backend
  directly.
- `tests/management-menu-catalog.py` validates the catalog against
  `manage_run` callsites. It remains a partial callsite catalog, not a
  complete graph of navigation, visibility predicates, state probes, nested
  external menus or all subprocess invocations.

The routing split is a source-organization change only. It does not yet make
screens presentation-only or remove direct Python/Bash calls from their
handlers. Fast/static and Integration/filesystem regressions, plus migration
API fixtures, passed on exact HEAD
`629b44b0b88230826aa0731b91fdb6e36dd40eed`. This does not establish live VPS
acceptance.

### 17.2 Confirmed remaining gaps

1. **The UI extraction is partial, not an action migration.** Screen functions
   have been separated into task-area files, but many still invoke Python
   scripts, shell modules or external commands directly.
2. **The action registry is not the sole dispatch source.** The JSON action
   registry contains eight read-only definitions; the menu-action catalog
   separately tracks 60 entries; the Bash dispatcher and CLI parser still
   maintain their own mappings.
3. **Most catalogued operations remain legacy paths.** 52 of 60 catalog
   entries are marked `legacy_direct`. The current TUI and CLI therefore do
   not yet share one application workflow for most operations.
4. **Provider discovery has a direct CLI route.** It is read-only, but it
   bypasses the common action registry/dispatcher and has no corresponding
   menu action ID.
5. **Input handling is not yet one cross-application contract.** The latest
   branch adds a targeted EOF regression for the language-selection
   interaction. A complete matrix for nested-menu EOF, Ctrl+C, invalid input,
   action cancellation, non-TTY use and wizard hand-off is still required.
6. **Action result handling remains presentation-oriented.** The TUI
   `manage_run` helper prints generic success/failure text and pauses; it
   does not expose a reusable structured result with stable reason codes,
   progress and recovery status.
7. **CLI parity is intentionally incomplete.** Mutating CLI operations remain
   unavailable. Parser definitions and argument checks are handwritten,
   rather than generated from or exhaustively validated against one typed
   action schema.
8. **State presentation is still partly screen-owned.** Domain state,
   visibility rules and operational readiness must move into shared
   inspectors/policies; screens should render normalized snapshots.

### 17.3 Required refactoring workstreams

**UI-1 — Complete inventory and navigation contract**
- Enumerate every visible option, state-dependent option, navigation node,
  direct subprocess call and external menu hand-off.
- Give every executable operation one stable action ID; type navigation
  nodes separately from actions.
- Define menu metadata once: parent, order, RU/EN message key, visibility
  predicate, action ID, safety class and required capability.
- Derive visible option ranges from rendered options instead of maintaining
  prompt ranges independently.

**UI-2 — Shared input and interaction primitives**
- Define input outcomes: `VALUE`, `BACK`, `CANCEL`, `EOF`,
  `INTERRUPTED`, `INVALID`.
- Provide shared select, yes/no, typed confirmation, masked input and
  validated text input functions.
- Keep prompt rendering separate from input acquisition.
- Make EOF and Ctrl+C deterministic at every nesting level. EOF must never
  become an affirmative answer or an unreported successful exit.
- Preserve plain-text behavior for `TERM=dumb`, `NO_COLOR` and redirected
  output. Interactive prompts must not pollute machine-readable stdout.

**UI-3 — One action execution boundary**
- Expand the allow-listed dispatcher to all safe read-only actions first.
- Add typed arguments, stable error/reason codes and structured results.
- Make TUI and CLI thin adapters over the same application workflow.
- Represent `completed`, `failed`, `cancelled`, `skipped`, `partial`
  and `recovery_required` explicitly.
- Keep JSON stdout pure; progress and diagnostics go to stderr.
- Mutating CLI actions remain unavailable until plan, approval, ownership,
  revalidation, journal and recovery contracts are implemented.

**UI-4 — Finish TUI decomposition**
- Retain `installer/manage.sh` as a compatibility facade/home-menu owner.
- Keep task-area screens small and focused; move domain status calculations
  and operation decisions out of screen files.
- Extract common navigation, state rendering and result presentation.
- Do not mechanically split files without behavior characterization and
  source-loading tests.

**UI-5 — Command grammar and CLI parity**
- Document canonical action IDs, aliases, argument types, required flags,
  output formats and exit codes.
- Generate or exhaustively validate parser/dispatch mappings against the
  action registry.
- Add root and nested `--help` coverage.
- Verify JSON stdout contains exactly one document on success and failure.
- Keep no-argument interactive mode; non-TTY no-argument invocation must
  return a stable non-zero usage error.

**UI-6 — Installer wizard consistency**
- Reuse shared input and validation primitives for profile and domain
  wizards.
- Separate collect → validate → preview → confirm → save from stage
  execution.
- Preserve stage ordering and required/optional failure semantics.
- Do not expose secrets in argv or logs.

### 17.4 Acceptance gates

The UI/CLI refactor is complete only when:

- Every visible executable menu item maps to exactly one registered action.
- Every navigation item maps to a known screen/node; no dangling translation
  key, dead option or stale prompt range remains.
- Every action has safety classification, typed inputs, capability
  requirements, result/error contract and supported entrypoints.
- TUI and CLI use the same application action for shared functionality.
- All safe read-only actions have CLI equivalents or a documented reason
  for remaining TUI-only.
- No mutating CLI command bypasses plan/approval/ownership/revalidation/
  recovery.
- RU/EN dictionaries cover all visible UI and error messages.
- PTY tests cover navigation, invalid input, EOF, Ctrl+C, nested Back,
  action success/failure and interruption.
- Non-TTY tests cover help, valid/invalid commands, missing arguments,
  JSON stdout purity and exit-code mapping.
- TUI rendering is testable independently of system actions.
- ShellCheck, syntax checks, fast/static and integration suites pass.

### 17.5 Execution order

1. Complete the menu/action/navigation graph, including direct subprocess
   calls and external tool hand-offs.
2. Close P0 lifecycle and ownership dependencies before exposing additional
   mutating actions.
3. Finalize action/result/input contracts and expand shared read-only
   dispatch.
4. Migrate read-only TUI callsites and expose equivalent CLI routes.
5. Finish TUI decomposition without changing behavior.
6. Introduce typed plans and approval flow for mutating workflows.
7. Add mutating CLI routes only after each workflow passes its safety gate.
8. Unify installer wizard input and validation, then complete RU/EN/TTY
   acceptance.

A green CI run for a narrow change is evidence only for the commands in that
run; it does not establish completion of the broader UI/UX/CLI refactor.


## 19. Current management UI/CLI source re-audit — exact implementation HEAD 4d9643bab9279ec14aecfe8054c1a86889c4ec26

The focused review covers management entrypoints, TUI screens, action metadata, dispatcher, CLI parser, relevant tests, typed contracts and backup/generation-source mutation paths. It is not a file-by-file audit of all 326 tracked blobs.

### 19.1 Current structure and measured state

- Root manage.sh preserves separate entrypoints: no arguments open TUI; explicit arguments enter the CLI adapter.
- The TUI still globally requires root and still displays the old nine-item management menu. Overview is item 9, not the landing screen.
- Screens remain split into System, Network, Routing and Integrations modules; Routing is a facade plus five task modules.
- config/management-actions.json has 29 actions: 25 read-only, four mutating and TUI-only.
- config/management-menu-actions.json has 60 labels / 56 distinct action IDs; 31 shared_dispatcher and 29 legacy_direct. The legacy entries are 28 mutating and one destructive.
- All catalogued read-only menu actions use the shared dispatcher. The four mutating actions are `backup.create`, `routing.generation.source.select`, `routing.sources.edit` and `routing.dlc.prepare`.
- The JSON registry/catalog remain contract metadata; the runtime allow-list is a handwritten Bash case dispatcher and the CLI remains a separate handwritten command router.

### 19.2 The generation-source typed workflow

The new action routing.generation.source.select replaces the previous separate local/GitHub menu action IDs. It is TUI-only, root-required and TTY-required. The TUI uses one stable action ID with the source as a validated enum argument.

The backend displays a state-fingerprinted ActionPlan, requires explicit y/yes approval on a real TTY, then applies through an exclusive flock, CAS fingerprint revalidation, same-directory atomic replacement, parent-directory fsync, read-back and permission verification. It returns an ActionResult, including cancelled, verified, failed and recovery_required states.

Tests cover successful selection, stale-plan rejection, concurrent plans (only one applies), failure before replacement and recovery_required after an injected post-replacement read-back failure. GitHub snapshot synchronization remains separate from the selector transaction.

The workflow has no durable per-operation journal and no automatic rollback after the file has been replaced but final verification fails. That state is explicitly surfaced as recovery_required for manual review; it must not be described as journaled or fully recoverable.

### 19.3 The multi-resource `routing.dlc.prepare` workflow

The Domain Sources menu now invokes `management_action routing.dlc.prepare`. The action is registered as mutating, root-required, TTY-required and TUI-only. The legacy direct `prepare-dlc` parser route has been retired; the adapter independently checks root/TTY, displays the reviewed two-resource plan and requires explicit y/yes confirmation.

The resolver binds secure config observations and, in local-source mode, fingerprints the exact manifest bytes passed to the YAML parser. Dirty local worktrees remain supported; a manifest change after preview invalidates the plan. Generation snapshot and pinned DLC checkout are separate resources with independent locks held through mutation. Both use the exact planned commit SHA; existing checkouts advance only by fast-forward, shallow Generation snapshots are deepened before ancestry checks, and failed apply attempts perform resource-specific rollback or cleanup. The orchestrator preserves both outcomes and returns `PARTIAL` or `RECOVERY_REQUIRED` without cross-resource rollback.

The TUI gives exit code 3 a partial-completion message and exit code 2 for this action a recovery-required message in English and Russian. There is no durable journal; interruption recovery is based on re-observing actual resource state and manual recovery paths. The implementation and fault-injection tests are documented in [Routing DLC prepare design](../07_repository_audit/ROUTING_DLC_PREPARE_ACTION_DESIGN.md).

### 19.4 Confirmed remaining gaps and boundary conditions

1. **No Navigation Registry.** The current menu catalog is only a manage_run translation-key label catalog. Its test does not enumerate every navigation node, visibility condition, state probe, direct subprocess, external-tool hand-off or action outside manage_run.
2. **Direct paths remain.** Twenty-eight mutating legacy catalog entries and one destructive component-removal entry remain outside the shared dispatcher. Direct self-removal is also invoked outside the manage_run catalog. External eGamesAPI/MTProxyL launchers are contextual hand-offs, not registered external-tool contracts.
3. **State policy is still partly screen-owned.** Provider selection and other remaining screen operations still include direct backend calls or local state decisions. Generation-source selection, source editing and DLC preparation now use the dispatcher. manage_run has action-specific partial/recovery feedback for DLC preparation, but not a uniform typed result renderer for every action.
4. **No generic mutation engine.** backup.create has a dedicated journaled lifecycle; generation-source selection and source editing consume typed plans/results without a durable journal; DLC preparation uses ActionPlanV3 and per-resource outcomes but has no durable journal or cross-resource rollback.
5. **Root policy is inconsistent by layer.** The TUI entrypoint requires root globally even though many read-only action definitions state requires_root=false. User audit and all four TUI-only mutating actions legitimately require root and TTY.
6. **Parallel backup entrypoint.** There is no manage.sh backup create route. The Backups TUI calls management_action backup.create. Separately, install.sh backup create still invokes modules/07-backup.sh create directly; the backend independently requires root and a real /dev/tty confirmation.
7. **Self-removal is a distinct destructive route.** modules/10-uninstall-self.sh is invoked directly by the TUI and is not represented by the 60-entry manage_run catalog. It requires exact TTY confirmation and has a narrowly scoped deletion boundary. The separate component-removal action remains fail-closed.
8. **Current Overview is partial.** It does not prove complete ingress readiness or active protection; conservative UNKNOWN is intentional.
9. **Localization is not fully aligned with the agreed terminology.** The Russian language dictionary still contains legacy Node wording in installation/profile descriptions. New Russian UI text should consistently use «нода» / «ноды».

### 19.5 Provider selection migrated to the shared dispatcher

`routing.sources.provider.select` now uses the shared dispatcher and is registered as a mutating, root-required, TTY-required, TUI-only action. The backend preserves the current provider/category/custom-repository prompts, resolves remote refs to exact commits, previews a combined plan and requires explicit y/yes confirmation. The plan binds both target paths, both original file digests, candidate digests and the exact source-manifest bytes. Apply holds the existing override lock plus a provider lock, stages both files and backups, journals each phase, verifies the final effective manifest and rolls both files back on failure. An interrupted journal is reconciled on the next invocation; failed recovery returns `RECOVERY_REQUIRED`. It does not rebuild the generated whitelist or synchronize Panel/firewall state. See [Source Provider Transaction Design](../07_repository_audit/SOURCE_PROVIDER_TRANSACTION_DESIGN.md).

### 19.6 Next mutation candidate: `routing.client_whitelist.update`

The Domain Sources menu still invokes the direct `client-update` Python action. `update_whitelist_and_templates()` first calls `build_whitelist_artifact()`, which expands Generation/DLC and RU-zone inputs and publishes the whitelist plus `.manifest.json` sidecar through two separate atomic writes. The sidecar is written last; if that second write fails, the output may already have changed while the old sidecar no longer matches, causing downstream loading to fail closed without restoring the previous pair.

If Client Whitelist lifecycle is ACTIVE, the workflow then calls `sync_active_client_whitelist()` and the lifecycle manager performs its own Panel template backup, read-back and compensating rollback. If Panel synchronization fails, the local artifact remains published but the action returns `TEMPLATE_SYNC_FAILED` with exit 1 rather than a typed `PARTIAL`. If lifecycle is OFF, the artifact is built without implicitly enabling protection. The call currently passes no `confirm_fn`, so menu selection is treated as authorization. This action does not change firewall state.

Before migration, bind source-manifest/DLC commit/RU-zone digests, existing artifact/sidecar hashes, candidate output paths and the Panel template preview in one plan. Stage and journal the local artifact pair as one resource, preserve the lifecycle manager's Panel rollback as a separate resource, and return typed `PARTIAL`/`RECOVERY_REQUIRED` outcomes. Keep this TUI-only and separate from enable/disable/reconcile and nftables. The detailed audit is in §30 of [Refactoring Roadmap](../07_repository_audit/REFACTORING_ROADMAP.md).

### 19.7 CI evidence

Code/test HEAD `9c236554be79b08b5c6ea4188b4efab8f0e2c596` passed Fast/static and Integration/filesystem regressions in push run [49430319646](https://github.com/brusvv/server-deployment/actions/runs/49430319646) and PR run [49430330159](https://github.com/brusvv/server-deployment/actions/runs/49430330159), plus Migration/API fixtures in [49430330383](https://github.com/brusvv/server-deployment/actions/runs/49430330383). CI does not establish live VPS/Panel, external HAProxy adoption, public traffic cutover or restore acceptance.
Implementation code HEAD `e42916f0cd483bc0b2c38808625079018aeffb94`, validated in PR commit `204b36345347b478024d300f7961d05257ef2b09`, passed PR Fast/static and Integration/filesystem regressions (run [49426329904](https://github.com/brusvv/server-deployment/actions/runs/49426329904)) and Migration/API fixtures (run [49426329876](https://github.com/brusvv/server-deployment/actions/runs/49426329876)). CI does not establish live VPS/Panel, external HAProxy adoption, public traffic cutover or restore acceptance.

