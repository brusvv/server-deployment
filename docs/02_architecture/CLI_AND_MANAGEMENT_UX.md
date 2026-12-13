# CLI, Installer and Management UX Architecture

> Status: TARGET / architectural decisions for `feature/mtproxyl-haproxy-nginx-inspector`.
> Baseline inspected: `449ca9769d0dc95d19cceb50ede58ad45c2c9b7b`.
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

Recommended top-level navigation:

1. **Overview** — host, profile, components, health, pending recovery and
   actionable warnings.
2. **Remnawave** — Panel, local Node, remote Nodes, API connectivity and
   configuration profile diagnostics.
3. **Ingress & Routing** — MTProxyL, HAProxy, Xray, WEB/Selfmask, listeners,
   SNI map, provider ownership and route readiness.
4. **Protection** — Client Whitelist, Xray Server Guard, nftables Guard,
   source status and last apply result.
5. **WARP / MASQUE** — current configuration, route, readiness and actions.
6. **Backups** — create, list, verify and documented restore/recovery status.
7. **Migration** — source/target inspection, plan, transfer and verification.
8. **System** — dependencies, ports, services, filesystem, container health,
   firewall and operation journal.
9. **Update** — current version/ref, available update, plan and apply.

These are user-facing groups, not a required one-to-one mapping to modules.
A section appears only when its capability is available; unavailable actions
show the missing prerequisite rather than disappearing without explanation.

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
IDs: `system.overview.inspect`, `routing.status.inspect`, `routing.sources.list`, `routing.source_updates.inspect`,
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
