# Python library architecture refactor plan

**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`
**Planning baseline:** `de815f624d12245cb7eb5c62f868dea81dea5f96`
**Status:** architectural plan; no Python runtime modules moved by this document.

## 1. Why this work is required

The current `lib/` tree contains several large modules that combine transport, domain logic, persistence, lifecycle orchestration, presentation and CLI entry points. File size alone is not the reason to split them: the problem is that unrelated responsibilities change and fail together, making focused testing and safe reuse difficult.

The first inventory identified these large candidates (sizes are repository blob sizes at the planning baseline):

| Module | Approx. lines | Blob size | Main concern |
|---|---:|---:|---|
| `routing/server_guard.py` | 2,208 | 94 KB | source ingestion, policy, Xray transformation, API, backup, rollback, apply, CLI |
| `domain_route_inspector.py` | 1,477 | 83 KB | runtime discovery, DNS, route analysis, reports, interactive CLI |
| `routing/whitelist/api.py` | 1,397 | 58 KB | API, template discovery, inspection, planning, backup, rollback, apply |
| `routing/subscription_settings.py` | 1,258 | 58 KB | API, persistence, preset construction, backup/restore, apply, UI |
| `remnawave_api.py` | 1,224 | 57 KB | HTTP transport, auth/scopes, credentials, token lifecycle, migration, CLI |
| `routing/client_whitelist_lifecycle.py` | 1,201 | 50 KB | state persistence, reconciliation, lifecycle orchestration |
| `routing/source_auto_update.py` | 1,068 | 54 KB | source download, validation, promotion, synchronization, rollback, scheduler |
| `routing/protection_manager.py` | 1,120 | 52 KB | provider selection, source management, artifacts, template updates, CLI |
| `warp_masque.py` | 877 | 54 KB | UI, API client, crypto/material generation, profile mutation, lifecycle |
| `routing/haproxy_xray_inbound.py` | 865 | 49 KB | API, Xray transformation, validation, persistence, backup, apply/remove, UI |

These are refactoring candidates, not confirmed defects. The split must preserve public commands, import paths, state-file formats and operator-visible behavior unless an explicitly reviewed contract change is made.

## 2. Target package boundaries

Use a layered structure, not a package-per-function approach:

- **`core/`** — small, side-effect-free value objects, validation, canonical serialization, result/error contracts. No CLI, network, Docker or systemd.
- **`integrations/remnawave/`** — HTTP transport, endpoint client, auth/scope validation and token operations. One shared transport implementation.
- **`routing/<domain>/`** — domain policy and transformations, with pure planning separated from execution.
- **`persistence/`** — private JSON, atomic writes, locks, backup manifests and schema/version checks. No domain decisions.
- **`runtime/`** — systemd, Docker, filesystem, DNS and process inspection adapters. External commands must be injectable.
- **`workflows/`** — orchestration of inspect -> plan -> backup -> apply -> verify -> rollback. Must depend on interfaces/adapters, not shell/UI.
- **`cli/`** — argument parsing, menus, localization and rendering. Must not contain business logic or perform hidden mutations.

Keep current top-level entry points as thin compatibility adapters during extraction. Do not copy helpers into multiple new packages.

## 3. Per-module extraction proposals

### 3.1 `routing/server_guard.py`

Proposed package:

- `routing/server_guard/models.py`: `ZoneSnapshot`, `IPv6ZoneSnapshot`, `AllowResolution`, `GuardSource`, `GuardPlan`.
- `routing/server_guard/sources.py`: source manifest parsing and RU-zone/IPv6-zone loading.
- `routing/server_guard/allowlist.py`: DNS resolution and manual allowlist policy/diagnostics.
- `routing/server_guard/xray.py`: guard-rule recognition, Xray config transformation and server-config inspection.
- `routing/server_guard/panel.py`: profile selection and Remnawave Config Profile access.
- `routing/server_guard/backups.py`: private backup validation, listing and recovery backup creation.
- `routing/server_guard/rollback.py`: rollback preview, preparation and execution.
- `routing/server_guard/workflow.py`: plan, preview, apply and post-check orchestration.
- `routing/server_guard/cli.py`: current `main` and operator interaction.

### 3.2 `domain_route_inspector.py`

Proposed package `routing/domain_inspector/`:

- `targets.py`: target normalization and validation.
- `config_discovery.py`: config discovery and safe config loading.
- `runtime.py`: Docker/Xray runtime inspection adapter.
- `dns.py`: resolver implementations and DNS evidence.
- `inventory.py`: outbound/rule inventory.
- `analysis.py`: route context construction, core route test and limitations.
- `reports.py`: full/quick report rendering.
- `interactive.py`: interactive parameter collection.
- `cli.py`: argument parsing and command dispatch.

### 3.3 `remnawave_api.py`

Proposed package `integrations/remnawave/`:

- `transport.py`: URL normalization, HTTP transport, safe error parsing and timeouts.
- `auth.py`: JWT inspection, role and scope resolution, token validation.
- `credentials.py`: secure state read/write and candidate discovery.
- `tokens.py`: create, validate, migrate and revoke Server Deployment-owned tokens.
- `profiles.py`: Config Profile read/list helpers.
- `workflows.py`: shared-token setup and legacy-owned-token migration.
- `cli.py`: current command-line behavior.

### 3.4 `routing/whitelist/api.py`

Proposed package `routing/whitelist/`:

- `models.py`: template/operation/plan types.
- `storage.py`: private JSON, selectors and backup storage.
- `template_inspector.py`: Xray host binding, template and Sing-box sidecar inspection.
- `panel_api.py`: template inventory/discovery and panel calls.
- `renderer.py`: payload rendering.
- `planner.py`: immutable plan construction and diff.
- `transaction.py`: backup, apply, verify and rollback.
- `cli.py`: current entry point.

The existing `routing/whitelist/renderers.py` must be assessed for reuse before introducing another renderer module.

### 3.5 Other high-priority candidates

- `routing/subscription_settings.py`: separate API adapter, preset/rule builder, settings snapshot, backup/restore transaction, CLI.
- `routing/client_whitelist_lifecycle.py`: separate state repository, template reconciliation, enable/update workflow, disable workflow, CLI adapter (if any).
- `routing/source_auto_update.py`: provider fetch, source validation, candidate build/diff, promotion, rollback, scheduler/systemd adapter.
- `routing/protection_manager.py`: provider selection, source configuration, artifact generation, template synchronization and CLI.
- `warp_masque.py`: presentation/localization, Remnawave API adapter, key/credential generation, Xray rule transformation, profile workflow and CLI.
- `routing/haproxy_xray_inbound.py`: panel client, pure Xray transformer/validator, state/backup repository, apply/remove transaction, CLI.

These proposals are intentionally responsibility-based. Exact function moves must be confirmed by import/call-graph analysis before code is moved.

## 4. Extraction order and gates

1. **Inventory and contracts:** build import graph, external callers, CLI invocations, state-file schemas and tests for each candidate. Record public symbols that must remain compatible.
2. **Shared foundations:** identify genuinely duplicated HTTP, secure JSON, atomic-write, lock and subprocess helpers. Consolidate only after proving semantic equivalence; do not make a generic framework prematurely.
3. **Low-risk pilot:** extract pure models and transformations from one bounded module, with a compatibility facade and characterization tests.
4. **Remnawave transport/auth:** consolidate only after token-scope and secret-persistence behavior is covered by contract tests.
5. **Whitelist and subscription workflows:** separate inspect/plan/apply/rollback; prove apply and rollback equivalence with failure injection.
6. **Server Guard:** split last among the highest-risk routing components because its apply/rollback and remote profile behavior require stronger fixtures.
7. **Remaining inspector, auto-update, WARP and HAProxy inbound modules:** extract in independent batches.

Every batch must:
- preserve the existing public CLI and import compatibility or explicitly version the change;
- include before/after characterization tests and failure-path tests;
- avoid simultaneous behavior changes and code movement;
- pass Fast/static and Integration/filesystem CI on the exact HEAD;
- leave production VPS and live Panel untouched;
- record file moves, test evidence and revert path.

## 5. Design rules

- Pure domain functions must not import CLI, systemd, Docker, network clients or filesystem mutation helpers.
- Inspection functions must be read-only; planning functions must not mutate; execution workflows must require explicit apply intent.
- External dependencies (HTTP, subprocess, DNS, clock, filesystem) must be injectable at workflow boundaries.
- Backup and rollback code must be centralized only where formats and safety semantics are truly identical.
- Avoid broad `except Exception` that converts partial failures into success-shaped reports.
- Avoid import-time side effects, hidden environment reads and implicit current-working-directory assumptions.
- No circular imports. CLI modules are leaves in the dependency graph.
- Keep stable serialized state contracts and add explicit schema versions before changing them.
- Use typed dataclasses/protocols only where they clarify boundaries; do not add abstraction layers without multiple real consumers.

## 6. Out of scope

- No runtime behavior changes in this planning batch.
- No change to Remnawave permissions or token scopes.
- No new HAProxy/MTProxyL topology behavior.
- No menu redesign.
- No mass rename of modules or immediate removal of old import paths.
- No production VPS validation.

## 7. Definition of done

The Python library is considered refactored only when high-risk modules have clear domain/persistence/integration/workflow/CLI boundaries, compatibility facades are covered, no circular dependencies exist, pure transformations are independently tested, and apply/rollback behavior has fault-injection coverage. Merely reducing line counts is not acceptance evidence.
