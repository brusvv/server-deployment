# Architecture review

## 1. Current architecture

The repository is a layered Bash/Python deployment tool, not a single application process.

### Current execution layers

1. **Bootstrap/CLI** — `install.sh` resolves local/remote checkout, validates branch/worktree and starts the local installer.
2. **Interactive UI** — `installer/menu.sh`, `installer/manage.sh` and language files collect operator choices.
3. **Orchestration** — `installer/main.sh` and `profiles/*` select ordered stages and optional operations.
4. **Stage modules** — `modules/*` perform system, Remnawave, MTProxyL, HAProxy, routing, backup, migration and removal operations.
5. **Shared libraries** — `lib/*.sh`, `lib/*.py`, `lib/routing/*` implement configuration, API, validation, rendering and lifecycle helpers.
6. **Adapters/checks** — `checks/*` inspect system/runtime state and validate integrations.
7. **External systems** — systemd, Docker/Compose, eGamesAPI, Remnawave API, MTProxyL installer, HAProxy, Xray, nftables and external routing sources.

This layering is present in the source layout and architecture docs, but boundaries are not uniformly enforced. Some stage scripts contain orchestration, policy, UI prompts and system mutation together.

## 2. Main architectural risks

### 2.1 Lifecycle state is distributed

State can be represented in several places:
- environment/config files such as `config/services.env`;
- active HAProxy/Xray configuration;
- systemd unit/service status;
- Docker Compose/container status and labels;
- Remnawave API objects;
- generated state and backup files;
- operator confirmation flags.

A config flag is not proof that a process is active. A running process is not proof that it loaded the expected config. A listener is not proof that the intended service owns it. A successful command exit is not proof of application health.

### 2.2 Read-only inspection and mutation are not consistently separated

The repository has read-only check scripts and explicit preview/apply paths, which is good. The audit must verify that each `check`, `inspect`, `preview`, and `status` action is genuinely side-effect free, including temporary state, Git checkouts and API writes.

### 2.3 Workflow orchestration is split across languages

Bash stages call Python managers and external installers. This is appropriate for system orchestration, but contracts must be explicit:
- structured input/output;
- stable exit codes;
- clear distinction between skipped, blocked, failed and successful;
- no hidden interactive prompts in non-TTY execution;
- bounded timeouts;
- reliable propagation of child process failures.

### 2.4 Configuration source of truth needs formal ownership

Configuration is spread across example env files, local env files, generated configs, active service configs, API state and runtime-generated routing artifacts. Each setting should have one authoritative owner and explicit derived copies. Avoid two-way synchronization without conflict detection.

### 2.5 Resource ownership is insufficiently explicit for destructive workflows

Uninstall, restore, update and cutover need ownership metadata for directories, units, containers, networks, volumes, images, firewall rules and API objects. Resource discovery alone does not grant permission to delete or overwrite a resource.

## 3. Proposed target architecture

Use Ports-and-Adapters with explicit workflows and a small shared domain model. Do not create a monolithic "manager" class.

### A. Domain contracts

Define stable concepts:
- `ComponentId`, `OperationId`, `ResourceId`;
- `ObservedState` and `DesiredState`;
- `InspectionResult` with source, timestamp, evidence, warnings and errors;
- `OperationPlan` with prerequisites, resources, changes, downtime, backup and recovery path;
- `OperationResult` with stage results, verified postconditions and recovery status;
- `OwnershipRecord` for resources managed by this project.

State vocabulary should include at least:
`ACTIVE`, `INACTIVE`, `UNKNOWN`, `DEGRADED`, `CONFLICT`, `UNTRACKED_ACTIVE`, `RECOVERY_REQUIRED`.

Observed facts must remain separate from operator attestations and policy conclusions.

### B. Inspectors/adapters (read-only)

Provide focused adapters:
- `SystemdInspector`
- `SocketInspector`
- `ProcessOwnerInspector`
- `DockerInspector`
- `FilesystemInspector`
- `HAProxyRuntimeInspector`
- `XrayConfigInspector`
- `RemnawaveAPIInspector`
- `FirewallInspector`

Inspectors return normalized evidence and do not mutate system state. An operation should build one immutable inspection snapshot and revalidate volatile facts immediately before apply.

### C. Pure policy and planning

A planner consumes a snapshot plus operator intent and produces a deterministic plan:
- resources to be read/created/changed/deleted;
- preconditions and blockers;
- candidate config and diff/hash;
- service actions;
- expected downtime;
- backup requirements;
- postconditions and rollback strategy.

Planning must not write active configs, restart services, modify API objects or alter firewall rules.

### D. Transaction/lifecycle layer

A small transaction service owns:
- per-resource or per-component lock;
- durable operation journal;
- verified backup;
- staged candidate files;
- atomic replacement;
- exact service reload/restart;
- postcondition checks;
- rollback/recovery;
- final audit record.

Use resource-scoped locks to prevent concurrent operations that conflict. A single global lock may be too restrictive; no lock is unsafe.

### E. Workflow orchestration

Expose explicit workflows such as:
- `InstallProfileWorkflow`
- `EnableSniBootstrapWorkflow`
- `DisableSniBootstrapWorkflow`
- `EnableSharedWebWorkflow`
- `UpdateRemnawaveWorkflow`
- `RestoreBackupWorkflow`
- `UninstallComponentWorkflow`
- `UpdateMTProxyLWorkflow`

Bash remains a thin host-facing orchestration layer where it is useful. Python modules should not become an oversized god object.

### F. UI and action registry

The CLI menu should be a presentation layer over a stable action registry:
- action ID;
- localization key;
- read-only or mutating classification;
- component scope;
- required state;
- prerequisites;
- confirmation class;
- workflow handler.

Menu text must never be the dispatch identifier. The UI displays actions permitted by inspected state and links to the same workflow used by CLI/API automation.

## 4. Target boundaries

| Concern | Owns | Must not own |
|---|---|---|
| Menu/UI | Collect intent, show state and preview | Shell commands, business policy, direct file mutation |
| Inspector | Read system/runtime facts | Applying configuration |
| Planner | Validate intent and produce plan/diff | Service restart, API writes |
| Transaction | Lock, backup, stage, apply, verify, rollback | User-facing menu logic |
| Provider adapter | Version-specific upstream contract | Global lifecycle policy |
| Workflow | Coordinate domain operations | Reimplement parsing/backup/locking |
| Config owner | Parse and validate settings | Infer runtime state from desired values |

## 5. Design constraints

- Keep existing operator-facing CLI stable while internals are migrated.
- Avoid introducing a framework or dependency-heavy runtime.
- Prefer small standard-library Python modules and shell primitives where justified.
- Do not force Bash-only system tasks into Python without a clear benefit.
- Keep upstream/vendor snapshots unchanged unless a reviewed patch is explicitly required.
- Do not collapse distinct protocol parsers into one generic parser.
- Preserve RU/EN parity.
- Keep all destructive actions fail-closed.
- No production changes during refactor.

## 6. Architecture decisions still open

1. Whether the action registry is a static JSON/Python registry or generated from typed definitions.
2. Whether the operation journal is JSONL, SQLite or atomic JSON records. Choose based on crash consistency and portability.
3. Which state belongs in `/var/lib/server-deployment` versus repository checkout/config.
4. How ownership metadata is attached to systemd units, Docker Compose resources and firewall rules.
5. Whether provider adapters expose a common protocol or separate narrow interfaces.
6. How non-interactive CLI invocation maps to confirmation policy and `SD_ASSUME_YES`.

Resolve these with a small ADR before broad implementation.


## 7. Canonical target architecture

The detailed target model and implementation gates are now maintained in [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md). That document is canonical for future-state design; this review remains the concise assessment of the current layering and risks.

The previously open decisions are resolved at the architectural level as follows:

1. **Action registry:** stable action IDs and typed definitions; menu labels are presentation only. Start with a small Python registry, not generated metadata.
2. **Operation journal:** durable per-operation records with explicit fsync and recovery states. The storage backend must be selected by a dedicated transaction ADR after crash-consistency tests; do not prematurely bind the whole application to SQLite or JSONL.
3. **Runtime state:** root-only state and journals under `/var/lib/server-deployment`; repository checkout contains defaults/policies, not mutable operational state.
4. **Ownership:** explicit ownership ledger and adoption workflow. Resource discovery is not ownership proof.
5. **Provider adapters:** narrow provider-specific interfaces over shared lifecycle contracts; do not force all providers into one lowest-common-denominator parser.
6. **Non-interactive confirmation:** explicit structured approval for mutating workflows; environment flags alone must not silently bypass high-impact confirmation.

These are target decisions, not a claim that the current code already enforces them.