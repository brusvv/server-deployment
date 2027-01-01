# Universal Installer Execution Journal — Architecture Audit and Agent 2 Handoff

**Repository:** `brusvv/server-deployment`  
**Target branch:** `work/vps2-extendedplus-final-audit-20261229`  
**Audited base HEAD:** `92ec9be0feb9068f7d45eb31021fa6b0cc66ed45`  
**Audit date:** 2026-12-31  
**Status:** Architecture/API audit complete; implementation not started in this document.

## 1. Purpose

Add a general, durable execution journal for installer runs and stages. The journal must make interrupted or partially applied installer work discoverable and must prevent unsafe automatic retries.

This is an outer lifecycle journal. It does **not** replace specialized transactional journals, does not implement arbitrary rollback, and must not infer that a failed operation made no changes.

The target is a small, auditable core that can later be integrated independently into:
- profile orchestration in `installer/main.sh`;
- direct CLI execution in `install.sh`;
- the Extended+ routing stage in `modules/12-routing-protection.sh`.

Agent 2 owns only the journal core in this phase. Integration is explicitly out of scope.

## 2. Source audit: verified current architecture

The following source files and related tests/docs were inspected at the audited HEAD:
- `installer/main.sh`, `install.sh`;
- `profiles/remnawave-extended-plus/profile.sh`;
- `modules/12-routing-protection.sh`, `modules/11-remnawave-api.sh`;
- `lib/routing/extended_plus_journal.py`, `tests/extended-plus-journal.py`;
- `tests/installer-orchestration.py`, `tests/installer-fresh-install-guard.py`, `tests/install-resume.py`, `tests/install-run-policy.py`;
- `lib/backup_operation_journal.py`, `lib/backup_journal_repair.py`;
- `lib/warp_masque.py`, `lib/egamesapi-install-state.sh`;
- `lib/routing/client_whitelist_lifecycle.py`, `lib/routing/source_provider_transaction.py`;
- `modules/07-backup.sh`;
- `docs/02_architecture/DEPENDENCY_AND_PERSISTENCE_RULES.md`;
- installer architecture/validation and acceptance backlog documentation.

### 2.1 General installer lifecycle gap

There is no general Universal Installer Execution Journal at this HEAD.

`installer/main.sh` keeps profile stage status in in-memory Bash arrays and launches child processes with commands of the form:

```bash
bash install.sh --run --stage "$stage"
```

If the parent or child process dies, there is no durable overall run/stage lifecycle record to establish which stage was running, which stages completed, and whether a failed stage changed system state.

There are two execution entry paths that must eventually be covered without merging their business logic:
1. Profile orchestration via `installer/main.sh`.
2. Direct CLI execution via `install.sh --run` and `install.sh --run --stage`.

The direct legacy `install.sh --run` path does not include `routing-protection`; do not treat it as equivalent to the Extended+ profile.

The Domain Wizard runs before the profile stage loop and may persist configuration. Therefore the future outer run journal must begin before the first mutating action, not merely when the profile stage loop starts.

### 2.2 Existing Extended+ journal

`lib/routing/extended_plus_journal.py` is an existing specialized journal and must be retained. It already provides a sophisticated lifecycle for three components:
- Client Whitelist;
- Xray Server Guard;
- nftables Guard.

It includes run identity, PID/process-start-ticks/boot-ID stale-process detection, states such as `IN_PROGRESS`, `RECOVERY_REQUIRED`, `UNKNOWN`, `APPLIED`, `FAILED`, and `PARTIALLY_APPLIED`, backup/capture references, locking, schema validation, secure descriptor-based operations, atomic persistence, and manual recovery resolution.

It is not a general installer journal and does not cover the entire `modules/12-routing-protection.sh` stage.

Important boundary: `modules/12-routing-protection.sh` performs significant preparation and applies Xray Host binding before it calls the Extended+ journal `begin`. Its auto-update config flow occurs after the internal journal `finish`. The future outer journal must therefore wrap the complete stage, including preparation, Host binding and post-journal work.

### 2.3 Specialized journals and state owners

These systems must remain separate and continue to own their domain transactions:
- `lib/backup_operation_journal.py`: append-only JSONL Backup/Restore operation journal.
- `lib/warp_masque.py`: per-profile WARP transaction with before/after snapshots, PREPARED/PANEL_CONFIRMED states and recovery based on live Panel readback.
- `lib/routing/client_whitelist_lifecycle.py`: Client Whitelist lifecycle/sidecar transaction and recovery evidence.
- `lib/routing/source_provider_transaction.py`: two-file provider-selection transaction.
- `lib/egamesapi-install-state.sh`: read-only fresh-install guard; detects partial state and returns recovery-required, without automatic resume.

`docs/02_architecture/DEPENDENCY_AND_PERSISTENCE_RULES.md` explicitly treats these as specialized writers. The new journal must record links to their operation IDs/journal references where appropriate; it must not unify or replace their transactional logic.

## 3. Proposed architecture

New module:

`lib/installer_execution_journal.py`

Responsibilities:
- durable record of installer run lifecycle;
- durable record of declared stage order and stage lifecycle;
- owner/process identity sufficient to detect stale runs;
- outcome/effect classification;
- links to specialized child operations;
- read-only status and explicit evidence-based reconciliation;
- safe handling of corrupt, truncated, stale or concurrent state.

Non-responsibilities:
- applying installer stages;
- arbitrary rollback;
- interpreting component-specific journal formats;
- automatically retrying uncertain stages;
- automatically resuming interrupted runs;
- storing secrets or full command output;
- replacing the Extended+ / Backup / WARP / Client Whitelist / provider transaction journals.

## 4. Proposed API contract

The following is a design contract, not an assertion that these functions already exist. Agent 2 may propose a minimal adjustment if the implementation evidence requires it, but must document the reason and preserve the semantics.

```python
begin_run(
    profile_id: str,
    stages: list[dict],
    entrypoint: str,
    owner_pid: int,
    source_revision: str | None = None,
) -> str

start_stage(run_id: str, stage_id: str) -> str

finish_stage(
    run_id: str,
    stage_id: str,
    outcome: str,
    exit_code: int,
    effect_state: str,
    detail: str | None = None,
) -> dict

link_operation(
    run_id: str,
    stage_id: str,
    operation_kind: str,
    operation_id: str,
    journal_ref: str,
) -> None

finish_run(run_id: str) -> dict
status(run_id: str | None = None) -> dict
reconcile(run_id: str, decisions: list[dict], evidence_note: str) -> dict
```

Expected contract rules:
- validate all identifiers, stage declarations, enum values and input types;
- reject unknown run/stage IDs and invalid state transitions;
- reject duplicate stage IDs within a run;
- preserve declared stage order;
- use stable, documented return shapes;
- make operations idempotent where safe;
- do not convert uncertain effects into safe-to-retry states;
- make reconciliation explicit, evidence-bearing and auditable.

## 5. State model

### 5.1 Run states

- `IN_PROGRESS`
- `COMPLETED`
- `COMPLETED_WITH_WARNINGS`
- `FAILED`
- `CANCELLED`
- `RECOVERY_REQUIRED`

### 5.2 Stage states

- `PENDING`
- `RUNNING`
- `SUCCEEDED`
- `SKIPPED`
- `FAILED`
- `MANUAL_REQUIRED`
- `UNKNOWN`
- `RECOVERY_REQUIRED`

### 5.3 Effect classification

- `NO_CHANGE`
- `APPLIED`
- `ROLLED_BACK`
- `PARTIAL`
- `UNKNOWN`
- `NOT_APPLICABLE`

### 5.4 Safety semantics

- A mutating stage failure without positive evidence of rollback must not be represented as `NO_CHANGE` or safe to retry.
- Process death while a stage is `RUNNING` must be represented as uncertain (`UNKNOWN` and run `RECOVERY_REQUIRED`) until reconciled.
- Do not automatically retry `UNKNOWN`, `PARTIAL` or `RECOVERY_REQUIRED` stages.
- A non-zero exit code alone does not prove that no side effects occurred.
- A successful process exit does not prove the component is operational; runtime verification remains a separate acceptance layer.
- Manual reconciliation must include an evidence note and explicit decisions. It must not silently erase the prior history.
- PID alone is insufficient for stale-process detection because of PID reuse. Use process start ticks and boot ID (or a rigorously justified equivalent) where available.

## 6. Persistence and security requirements

Recommended layout:
- private state directory under the existing state root, e.g. `STATE_DIR/installer/`;
- directory mode `0700`;
- journal and lock files mode `0600`.

Required properties:
- atomic durable persistence;
- inter-process locking and safe concurrent updates;
- strict schema validation and explicit schema version;
- symlink/path traversal protections consistent with project persistence rules;
- correct fsync ordering and error propagation;
- safe behavior for missing, corrupt, truncated and partially written records;
- read-only `status()` must not create or mutate state;
- preserve unresolved/non-terminal runs;
- only prune old terminal records under an explicit, documented retention policy;
- do not store passwords, API tokens, JWTs, authorization headers, private keys, secrets or secret-bearing output;
- details must be bounded and sanitized; prefer structured reason codes over captured command output.

The existing `durable_fs` module may be used for filesystem primitives if its public contract fits. It does not replace journal schema validation, locking, state-transition validation or recovery semantics.

## 7. Integration contract for later agents (not Agent 2 scope)

This section records the intended consumers so the core API is designed to support them, but Agent 2 must not edit these files.

### 7.1 Profile orchestration

- Start the run after operator confirmation and before the first mutation, including Domain Wizard writes.
- Record profile ID, entrypoint, ordered stage plan and source revision.
- Pass `SD_INSTALL_RUN_ID` to child stages.
- Record optional skip, required failure, manual-required and normal completion distinctly.

### 7.2 Direct CLI

- `install.sh --run` creates a run with entrypoint `legacy-direct`.
- `install.sh --run --stage` creates a standalone one-stage run unless a future explicit continuation contract is implemented.
- Do not silently attach a direct invocation to an unrelated active run.
- Check-only and dry-run modes must not create persistent journal records.
- Explicit continuation, if later added, must require a run ID and prove that retry is safe; never automatically resume uncertain stages.

### 7.3 Extended+ stage

- Outer journal covers the entire routing-protection stage, including preparation, Xray Host binding and post-processing.
- The existing Extended+ journal remains authoritative for its three internal component operations.
- Link internal operation/run IDs to the outer installer run when supported.
- Do not alter production Panel/Xray/firewall state as part of unit tests.

### 7.4 Specialized operations

Backup/Restore, WARP, Client Whitelist and source-provider transactions keep their own journals. The outer journal may link child operation identifiers, but must not duplicate or reinterpret their transactional state.

## 8. Agent ownership and sequencing

- **Agent 2 — Journal Core:** new module, core tests, focused documentation. No Installer Core or module 12 integration.
- **Agent 3 — Installer Core Integration:** `installer/main.sh`, `install.sh`, orchestration/fresh-install/resume tests. Must consume the stable Agent 2 API; no journal-core redesign.
- **Agent 4 — Extended+ Integration:** `modules/12-routing-protection.sh`, Extended+ integration tests; keep the existing specialized journal.
- **Agent 5 — Independent acceptance:** read-only review of core, integration, recovery, security, fault injection, docs and CI.

Do not run these agents concurrently against overlapping files. Agent 2 should finish and publish a stable API contract before Agent 3/4 integration begins.

## 9. Agent 2 implementation scope

### Allowed paths
- `lib/installer_execution_journal.py` (new);
- new focused tests, preferably `tests/installer-execution-journal.py` or a naming convention consistent with the repository;
- a focused architecture/contract document or a narrow update to the relevant architecture docs.

### Forbidden paths for this task
Do not modify:
- `installer/main.sh`;
- `install.sh`;
- `modules/12-routing-protection.sh`;
- `lib/routing/extended_plus_journal.py`;
- Backup/Restore, WARP, Client Whitelist or provider transaction implementations;
- production VPS, Panel, Docker, systemd, nftables, DNS or Xray configuration.

Do not refactor unrelated modules or broaden the scope.

## 10. Required tests and acceptance

At minimum:
1. Normal run with multiple stages and stable order.
2. Stage transitions: pending → running → success/skip/failure/manual-required.
3. Invalid transitions and unknown run/stage rejection.
4. Duplicate stage IDs and malformed stage definitions.
5. Mutating failure without rollback evidence remains unsafe/uncertain.
6. Simulated process death while a stage is running is detected as stale/unknown using process identity, including PID reuse safeguards.
7. Concurrent writers / lock contention do not corrupt or lose updates.
8. Corrupt and truncated journal handling is fail-closed and diagnosable.
9. Atomic write/fsync failures propagate; no false success.
10. Read-only status on missing state does not create files.
11. Reconciliation requires explicit decisions and evidence note, preserves history, and cannot silently mark uncertain work safe.
12. Child operation references are validated and retained without interpreting child journal formats.
13. Secret redaction / bounded detail fields.
14. Terminal retention does not prune unresolved runs.
15. Compatibility with the project's supported Python version and test conventions.

Run focused tests first, then the relevant fast suite. Run integration suite if feasible and safe. Do not claim runtime acceptance from unit/CI results.

## 11. Deliverables

Agent 2 must provide:
- complete implementation and tests;
- concise API contract and state-transition table;
- exact changed paths and modes;
- full unified diff with no omitted hunks or ellipses;
- complete final contents for every added/changed text file as fallback;
- exact base HEAD and resulting commit SHA;
- test commands and raw summarized outcomes;
- known limitations and explicit NOT_RUN items;
- evidence that no forbidden integration/production paths were changed.

No force-push, no history rewrite, no destructive reset. Use a new work branch based on the exact target HEAD unless the user explicitly directs otherwise. Do not merge to beta or canonical integration.

## 12. Current repository facts at audit time

- Target branch HEAD: `92ec9be0feb9068f7d45eb31021fa6b0cc66ed45`.
- `beta` HEAD at the previous check: `dfe9691b5f08a8ff04b285b3af84a7e7818bf622`.
- `main` HEAD at the previous check: `1d32629310802c770547aa352c16e7908cff7378`.
- Old Agent 1 branch `work/vps2-universal-installer-journal-20261230` was not found on GitHub (404).
- PR #86 was open/draft at the previous check; re-check before relying on that status.
- CI run #9398 for exact audited HEAD `92ec9be0...` was completed successfully (shell checks). This is not installer runtime acceptance.
- Target branch and beta had the same tree SHA `bc855e02467b09e10371445d0a62f998d02d9fc0` at the audit check, despite different commit metadata.
- No Universal Installer Execution Journal implementation was found at this HEAD.
- No production/runtime changes were made by the architecture audit.

These are time-bounded audit observations, not promises about current remote state. Re-check the target branch HEAD and working tree before creating a work branch or applying changes.

## 13. Definition of done for Agent 2

Agent 2 is done when:
- the journal core implements the agreed lifecycle and safety semantics;
- focused tests demonstrate durability, concurrency, crash/stale-process handling and fail-closed recovery;
- docs accurately describe guarantees and limitations;
- the diff stays within the allowed paths;
- tests pass on the exact resulting commit;
- no production or Installer Core integration was attempted;
- a complete handoff is supplied for Agents 3 and 4.

The goal is a reliable minimal journal core, not a broad installer refactor.
