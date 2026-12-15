# Management Navigation and Overview Contract

> Status: target contract; initial partial provider and shared `status --json` / TUI Overview entry are implemented.
> Scope: day-2 management only. Installer/profile selection remains a separate surface.

## 1. Navigation is not an action

A menu item is one of three different things:

- **Navigation node** — opens a screen or a child group; it does not mutate state.
- **Action** — invokes one stable action ID from the action catalog.
- **External tool** — hands control to a separately installed application; its availability and return status must be explicit.

Menu numbers and translated labels are presentation only. They are never action identifiers or a CLI API.

The current TUI is preserved during migration. config/management-menu-actions.json catalogs 60 manage_run callsite labels; it is not a complete navigation graph and does not include every state probe, direct call or external-tool hand-off. No Navigation Registry/manifest exists yet. New screens should use stable navigation IDs and action IDs from their first commit.

## 2. Target information architecture

> This is the agreed **working direction** for the management TUI, not a 100% final menu specification. Use it as the default guide when redesigning screens and placing existing or future capabilities. Names, grouping and depth may be refined after the complete screen/action inventory; do not force every feature into this exact tree.

The menu is organized around operator tasks and operational areas, not source files, scripts or a flat list of products. The first screen is Overview. The remaining top-level sections are:

1. **Обзор (Overview)** — host, installation profile, deployment/component state, critical warnings and pending recovery.
2. **Remnawave** — Panel, нода/ноды, users, subscription delivery, templates and API access.
3. **Входящий трафик (Ingress)** — ingress topology, HAProxy provider, SNI routes, MTProto, Xray and web routes.
4. **Маршрутизация и защита (Routing & Protection)** — client routing, domain/list sources, scheduled updates, Xray Server Guard, nftables Guard and route inspection.
5. **Туннели и внешние соединения (Tunnels & External Connections)** — Cascade A → B, Shadowsocks Bridge and WARP/MASQUE.
6. **Резервные копии (Backups)** — project archive creation, inventory and validation; restore/recovery only when its safety workflow is implemented.
7. **Система и обслуживание (System & Maintenance)** — configuration checks, server audit, services/containers, ports/processes, logs/reports, project version/update and project removal when supported.

0 — Выход (Exit) is the navigation exit, not a domain section.

### 2.1 Remnawave

- **Панель и ноды**
  - Panel status and API reachability;
  - local нода and remote ноды;
  - Node connectivity, Config Profiles and node-specific diagnostics.
- **Пользователи**
  - user inspection and audit;
  - related-data audit;
  - migration to another Panel and migration verification.
- **Подписки и шаблоны**
  - Subscription Settings and Response Rules;
  - Subscription Templates and the mapping between response formats and templates;
  - **Client applications & formats** — user-managed client names/variants, request-header matchers, compiler/format mappings, template selection, match testing and fallback;
  - subscription delivery settings and supported client formats.
- **API и токены доступа**
  - Panel API connection;
  - scoped tokens, consumers, permissions and token validation.
- **Инструменты eGamesAPI**
  - launch and inspect the external eGamesAPI management tools that belong to the Remnawave workflow.

User migration belongs under **Remnawave → Пользователи**, not in a separate top-level Migration section. Subscription Response Rules belong under **Remnawave → Подписки и шаблоны**: they govern subscription responses, not client-side domain/IP routing.

### 2.2 Входящий трафик

- **Схема входящего трафика** — current/desired topology, frontend provider, listeners, backends and route relationships.
- **HAProxy и SNI**
  - select or inspect the frontend provider: **HAProxy под управлением MTProxyL** or **Внешний HAProxy**;
  - discover HAProxy, inspect capabilities and establish ownership evidence;
  - manage SNI routes and backend mapping;
  - inspect PROXY Protocol sender and receiver independently;
  - inspect HTTP → HTTPS redirects, ACME and config validation;
  - show plan/apply/reload/history only where those workflows are actually available.
- **MTProto (MTProxyL / Telemt)**
  - inspect the selected MTProto engine and its runtime capabilities;
  - inspect service, listener, backend and WEB/Selfmask/FakeTLS readiness;
  - open the MTProxyL CLI as a contextual external tool when installed.
- **Xray**
  - inspect inbounds/outbounds relevant to the incoming path;
  - inspect loopback listeners and the HAProxy → Xray connection;
  - inspect PROXY Protocol receiver configuration and end-to-end evidence.
- **Веб-маршруты** — Panel, Subscription Page, Node and other configured web/SNI destinations, including their actual backend (for example the Remnawave Nginx Unix socket).
- **Проверка входящего трафика** — listener/port conflicts, backend readiness and end-to-end checks.

The HAProxy frontend provider and the MTProto engine are **independent choices**. External HAProxy is not a child feature of MTProxyL; MTProxyL-managed HAProxy is one possible provider relationship. Discovering an external service is not permission to adopt or modify it.

Remnawave Nginx is normally a web/backend integration in the documented topology, not automatically a competing public ingress provider. The UI must show its real role and socket/listener arrangement instead of presenting it as an interchangeable HAProxy option.

### 2.3 Маршрутизация и защита

- **Клиентская маршрутизация** — Client Whitelist, generated domain/IP policies, routing sources and Explain Route. Client identity detection and Response Rule/template mapping remain under Remnawave → Подписки и шаблоны; link between the screens without merging their responsibilities.
- **Источники доменов и списков** — provider selection, local/custom sources, source preview and provenance.
- **Обновление списков** — schedules, update runs, reports, approval of pending changes and rollback.
- **Защита Xray** — Xray Server Guard inspection, preview, apply and rollback.
- **Защита firewall** — nftables Guard inspection, preview and supported apply/update actions.
- **Проверка маршрутов** — Domain Route Inspector and per-domain/inbound route diagnostics.

Keep client-side routing separate from server-side protection. Keep Subscription Response Rules under Remnawave: they select subscription response formats and do not replace client routing rules.

### 2.4 Туннели и внешние соединения

- **Каскад A → B**
  - VPS A — Entry;
  - VPS B — Panel + Exit;
  - Shadowsocks Bridge;
  - A → B connectivity and routing checks;
  - clearly identified manual eGamesAPI steps while end-to-end automation is incomplete.
- **WARP / MASQUE** — configuration, Xray outbound, connectivity and readiness.
- **Проверка соединений** — route/connectivity diagnostics for the supported external paths.

MTProto is not part of the A → B Shadowsocks Bridge. Client-facing VLESS/XHTTP, the inter-server Shadowsocks transport and the Telegram MTProto path are separate traffic paths and should remain separate in the UI.

### 2.5 Резервные копии

- **Создать резервную копию**;
- **Список резервных копий**;
- **Проверить архив**;
- **Восстановление** — show as unavailable/blocked with the exact reason until staged, no-follow, journaled and rollback-capable restore is implemented.

Do not describe the current project .tar.gz archive as a full server or database backup. It does not include PostgreSQL data, Docker volumes, provider firewall state or the full VPS disk. Component-specific rollback/backups remain within the relevant component workflow.

### 2.6 Система и обслуживание

- **Проверка конфигурации** — settings validation and installer preflight.
- **Аудит сервера** — host inventory and role-specific A/B audit.
- **Службы и контейнеры** — systemd, Docker and Compose inventory/health.
- **Порты и процессы** — listeners, sockets, processes and conflicts.
- **Журналы и отчёты** — logs, diagnostics and support bundle.
- **Версия и обновление проекта** — current revision, update check, plan and apply when implemented.
- **Удаление Server Deployment** — self-removal, with explicit scope and preservation summary.

Component uninstall/removal must not be presented as an available operation until resource ownership and its transaction/recovery contract are implemented. The current fail-closed inventory command is not a functional uninstall feature.

### 2.7 Naming and navigation rules

- Main-menu labels describe an operator domain or goal; second-level labels describe a task/capability; component-specific controls belong one level deeper.
- Prefer short, recognizable Russian labels. Keep official product/protocol names where they add precision: Remnawave, HAProxy, Xray, MTProxyL, Telemt, WARP, MASQUE, nftables, SNI.
- For Remnawave Nodes, use **«нода»** in the singular and **«ноды»** in the plural in Russian UI labels and documentation. Keep upstream identifiers and API field names such as node/Node unchanged.
- Keep action labels verb-led where they represent an operation: «Проверить архив», «Создать резервную копию», «Обновить список». Keep navigation labels noun/task-led: «Пользователи», «Подписки и шаблоны», «Порты и процессы».
- Do not create top-level sections for Migration, Diagnostics, External Panels, API, Update or individual technologies when they naturally belong under an existing domain.
- Do not show a nonfunctional placeholder. When a capability exists but is blocked by a safety/precondition gate, show it as unavailable only when that helps the operator understand the limitation, and explain the precise reason.
- Keep external CLIs contextual: MTProxyL CLI belongs on the MTProto screen; eGamesAPI tools belong under Remnawave. Returning from an external tool must report its exit status.
- Menu numbers, labels and hierarchy are presentation. They must never become action IDs, CLI command names or persistent identifiers.

The actual current menu remains a separate source inventory in [Management UI Inventory](MANAGEMENT_UI_INVENTORY.md). This target hierarchy does not claim that all listed screens or workflows are implemented today.

### 2.8 Current implementation snapshot — source re-audit 2026-12-14

Latest focused source baseline: code/test HEAD 540fef8259e8dd84d5cc38b8ad0f530bdba1815c; Fast/static and Integration/filesystem passed in push run 49431578195 and PR run 49432758590. The agreed target tree above remains a working direction; it has not been implemented in the TUI.

- installer/manage.sh still renders the old nine-item menu: Backups, Diagnostics, Routing, Network services, Data transfer, Remnawave API setup, External panels, Uninstall and Overview. Overview remains option 9.
- config/management-actions.json contains 30 actions: 25 read-only and five mutating TUI-only actions.
- config/management-menu-actions.json contains 60 entries and 56 distinct action IDs: 32 shared_dispatcher and 28 legacy_direct. The 28 legacy entries comprise 27 mutating and one destructive entry.
- All catalogued read-only menu actions and five mutating TUI-only actions use the shared dispatcher: `backup.create`, `routing.generation.source.select`, `routing.sources.edit`, `routing.dlc.prepare` and `routing.sources.provider.select`.
- The generation-source selector displays a fingerprinted ActionPlan, requires y/yes on a real TTY, uses flock, revalidates the SHA-256 fingerprint, atomically replaces the config, fsyncs the parent directory and verifies read-back/permissions. Tests cover stale plans, concurrent writers, pre-publication failure and recovery_required after post-publication verification failure. It has no durable journal or automatic rollback.
- The Domain Sources `routing.dlc.prepare` action previews a Generation snapshot and pinned DLC checkout as separate resources, requires confirmation, holds independent locks through exact-SHA apply, revalidates config/manifest fingerprints, and returns typed per-resource `PARTIAL`/`RECOVERY_REQUIRED` outcomes. It is TUI-only and does not publish whitelist artifacts or change Panel/firewall state.
- The Domain Sources `routing.sources.provider.select` action previews provider config and source overrides as a two-file transaction, binds both file paths/digests plus the source-manifest digest, holds sorted locks, publishes staged files with a durable journal, and supports rollback/retry recovery. It is TUI-only and does not rebuild the whitelist, synchronize Panel templates or change firewall state.
- backup.create retains its separate specialized operation journal and reconciliation. That journal is not shared with generation-source selection.
- The JSON registry/catalog remain validated metadata; the runtime dispatcher and CLI parser are still handwritten Bash case statements.
- No Navigation Registry exists. The 60-entry menu-catalog test covers manage_run labels, not every visible option, navigation branch, state probe, direct subprocess, external tool or self-removal path.
- The management TUI still globally requires root, despite many read-only action definitions declaring requires_root false.
- The overview provider remains partial and conservative; it does not prove complete ingress readiness or active protection.

The complete current callsite/action inventory and exact-HEAD evidence are maintained in Management UI Inventory and the latest Branch checkpoint.

## 3. Overview snapshot contract

Overview is a read-only aggregate, not a second implementation of every inspector. It composes existing typed/read-only providers and does not infer health from file presence or service-name matches.

Proposed envelope:

```json
{
  "schema_version": 1,
  "action_id": "system.overview.inspect",
  "generated_at": "2026-12-13T00:00:00Z",
  "status": "degraded",
  "host": {
    "hostname": "node.example",
    "os": "Ubuntu",
    "kernel": "…",
    "uptime_seconds": 0
  },
  "installation": {
    "profile": null,
    "version": null,
    "installation_id": null
  },
  "components": [],
  "warnings": [],
  "errors": []
}
```

This is a shape example, not observed data. Null means unavailable/not yet recorded; it must not be filled by guessing.

Each component item has separate dimensions:

- component_id, display_key;
- desired_state: configured target or UNKNOWN;
- observed_state: ACTIVE, INACTIVE, DEGRADED, UNKNOWN, CONFLICT;
- ownership_state: OWNED, ADOPTED, UNMANAGED, CONFLICT, UNKNOWN, NOT_APPLICABLE;
- health: HEALTHY, DEGRADED, UNHEALTHY, UNKNOWN;
- evidence: bounded references to inspector facts, not raw secrets;
- warnings and last_operation_id where available.

Never collapse installed/running/healthy/owned/configured into one boolean. A running but unmanaged HAProxy is not the same state as a healthy managed HAProxy.

### 3.1 Initial component set

The first Overview implementation should be deliberately small:

- host/runtime prerequisites (OS, hostname, systemd, Docker/Compose availability);
- Remnawave Compose project presence and container health, only where the existing read-only provider can establish it;
- ingress provider setting (desired) separately from discovered HAProxy/MTProxyL runtime (observed);
- Xray/HAProxy/MTProxyL listener and PROXY Protocol facts from existing inspectors;
- protection state from existing status inspectors;
- ownership ledger availability and validity, without interpreting a missing ledger as permission to adopt;
- pending/recovery-required operation count once the operation journal exists.

Do not make Overview fail completely because one component is missing or times out. Each provider has a bounded timeout and returns an explicit UNKNOWN/DEGRADED result. Aggregate status is derived from component statuses and criticality, with the underlying component details always available.

Do not query remote APIs or perform network mutations just to render Overview. API connectivity is a separate capability with explicit timeout and redaction.

### 3.2 Initial implementation boundary (partial v1)

`lib/system_overview.py` provides host identity, OS/kernel and uptime; bounded Docker/Compose probes; a structured Docker Compose container/health snapshot for the known eGamesAPI topology; the existing HAProxy SNI-bootstrap status contract; the MTProxyL native shared-WEB runtime inspector as a distinct component; and a bounded read-only Routing & Protection readiness report. It deliberately keeps the aggregate `UNKNOWN`: the broader ingress topology is not yet composed, and protection readiness is not proof of enforcement. The Remnawave topology is `UNKNOWN` when no known containers are detected, `DEGRADED` when only part of the known topology is present, and healthy only when all expected containers are running and the three health-checked core containers report healthy. The bootstrap inspector is shown as a separate optional subcomponent; `OFF` is not a failure. The MTProxyL native shared-WEB runtime inspector is invoked with bounded timeout and its versioned PASS/WARN/BLOCK report is retained under `inspections.mtproxyl_runtime`; this inspector is specific to the native shared-WEB topology and is not evidence that an external HAProxy provider is selected or owned. Protection enforcement remains `UNKNOWN`. The ownership ledger is read without creating or repairing it: a missing ledger remains `MISSING`/`UNKNOWN`, an unavailable or untrusted ledger remains `UNKNOWN`/`DEGRADED`, and a valid ledger does not attest live resource state. Provider calls have bounded timeouts, and failures/timeouts remain `UNKNOWN`. The `manage.sh status --json` CLI and TUI Overview invoke the same `system.overview.inspect` action ID. The TUI entry is temporarily appended as option 9; navigation reordering remains deferred.

## 4. Overview presentation

The human TUI screen should show, in order:

1. **Overall state** — Healthy / Degraded / Attention required / Unknown.
2. **Critical warnings** — ownership conflict, recovery required, listener conflict, broken dependencies.
3. **Deployment** — profile/version/host when known.
4. **Core services** — Remnawave, Node, ingress frontend, MTProxyL engine, Xray.
5. **Protection** — Client Whitelist, Xray Server Guard, nftables Guard.
6. **Recent operation** — last operation and recovery state when journal is implemented.
7. **Next action** — stable action ID behind a localized label, e.g. inspect ingress or open recovery details.

Do not display a green overall state if a critical component is UNKNOWN. Do not equate missing optional components with failure.

JSON output is a single document on stdout. Human progress/diagnostics go to stderr for CLI calls. TUI renders the same snapshot object using localized presentation keys.

## 5. CLI grammar

CLI names are human-facing aliases mapped to stable action IDs:

```bash
manage.sh status [--json]
manage.sh inspect [component] [--json]
manage.sh doctor [--json]
manage.sh operations list [--json]
manage.sh operations inspect <operation-id> [--json]

manage.sh remnawave inspect [--json]
manage.sh ingress inspect [--json]
manage.sh ingress mtproxyl inspect [--json]
manage.sh ingress haproxy inspect [--json]
manage.sh routing inspect [--json]
manage.sh protection inspect [--json]

manage.sh backup create|list|validate
manage.sh migration users audit|plan|run
manage.sh update check|plan|apply
```

This grammar is a target, not a claim that the commands are currently implemented. Status maps to system.overview.inspect; doctor is a diagnostic suite with explicit check IDs; inspect remains read-only. The current CLI has no manage.sh backup create or generation-source selection route and exposes no mutating management actions. All four registered mutating actions are TUI-only. The separate install.sh backup create maintenance entrypoint remains protected by root and real-TTY confirmation.

## 6. Action lifecycle and CLI exposure

Each catalog action progresses through explicit implementation states:

- legacy_direct — existing TUI direct call; cataloged, not CLI exposed.
- dispatcher_read_only — shared allow-listed dispatcher; safe read-only contract.
- workflow_planned — action has typed input, preconditions and plan.
- workflow_journaled — operation journal and recovery contract integrated.
- cli_exposed — CLI alias added and contract-tested.
- deprecated — old direct path removed after parity tests.

The registry must not mark an action CLI-exposed merely because its backend script accepts command-line arguments. A command-line parser is not an application-level safety contract.

## 7. Implementation order

1. Keep the existing menu stable; freeze current action inventory and safety classifications.
2. Implement the typed read-only Overview provider and JSON contract.
3. Add Overview as a new TUI screen and manage.sh status [--json] using one action ID.
4. Add component-level inspect routes reusing existing inspectors.
5. Move low-risk read-only menu actions from direct calls to the shared dispatcher in small batches.
6. Add typed plan/result and operation journal integration before migrating mutating actions.
7. Reorganize navigation groups only after action IDs and call paths are stable.
8. Expose CLI aliases only when they invoke the same action/workflow as TUI.

## 8. Safety invariants

- Overview and inspect never mutate host state.
- Discovery never proves ownership.
- Unknown ownership blocks destructive actions and is visible in the UI.
- The UI cannot bypass workflow preconditions or approval.
- CLI and TUI share action IDs, input validation, workflow and result contracts.
- Menu numbers and labels may change without changing action IDs.
- Missing or timed-out inspectors produce UNKNOWN/DEGRADED, never a false healthy result.
- Secrets, tokens, private keys and raw credential-bearing configuration never appear in snapshots or logs.
