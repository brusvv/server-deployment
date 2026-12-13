# Management Navigation and Overview Contract

> Status: target contract; initial partial provider and shared `status --json` / TUI Overview entry are implemented.
> Scope: day-2 management only. Installer/profile selection remains a separate surface.

## 1. Navigation is not an action

A menu item is one of three different things:

- **Navigation node** — opens a screen or a child group; it does not mutate state.
- **Action** — invokes one stable action ID from the action catalog.
- **External tool** — hands control to a separately installed application; its availability and return status must be explicit.

Menu numbers and translated labels are presentation only. They are never action identifiers or a CLI API.

The current TUI is preserved during migration. The existing 60 manage_run callsite labels are cataloged in config/management-menu-actions.json. New screens should use stable navigation IDs and action IDs from their first commit.

## 2. Target top-level information architecture

The target layout is task-oriented and separates operational domains that are currently mixed:

1. **Overview** — one read-only host/deployment/component snapshot, critical warnings and recovery state.
2. **Remnawave** — Panel, local/remote Nodes, API connectivity, users and subscription/configuration-profile diagnostics.
3. **Ingress & Routing** — frontend provider, MTProxyL engine, HAProxy, Xray, WEB/Selfmask, listeners, SNI routes and topology.
4. **Protection** — Client Whitelist, Xray Server Guard, nftables Guard, source status and last apply result.
5. **WARP & Bridge** — WARP/MASQUE and bridge configuration/readiness.
6. **Backups** — create, list, validate and explicit restore/recovery status. Restore stays unavailable until its safety contract is implemented.
7. **Migration** — user migration, audit, source/target checks and transfer verification.
8. **System & Diagnostics** — dependencies, ports, services, filesystem, container health, logs and doctor checks.
9. **Update** — current revision, update availability, plan and apply, only when update workflow is implemented.

Do not display a nonfunctional placeholder. A group is shown when at least one capability is registered; unavailable child actions explain their missing prerequisite.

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

This grammar is a target, not a claim that the commands are currently implemented. status maps to system.overview.inspect; doctor is a diagnostic suite with explicit check IDs; inspect remains read-only. Mutating commands are not exposed until their workflow safety gates are complete.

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
