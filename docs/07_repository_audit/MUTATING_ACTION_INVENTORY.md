# Mutating Action Inventory and Lifecycle Priorities

**Repository:** `brusvv/server-deployment`  
**Code/test checkpoint:** `decc083954a9c2e89b384e7c51fddeb1bca0ccfa`  
**Date:** 2026-12-15

## Purpose

This document classifies the remaining legacy mutating menu actions by the resources they change and the safety model they need. The menu catalog is metadata, not proof that the implementation already enforces a plan or confirmation. Backend behavior and preconditions must be audited before an action is migrated.

## Current baseline

- 30 registered actions: 25 read-only and five mutating TUI-only actions.
- 60 menu catalog entries and 56 distinct action IDs.
- 32 menu entries use the shared dispatcher; 28 remain legacy-direct.
- Legacy-direct entries: 27 mutating and one destructive.
- All read-only menu actions are on the shared dispatcher.
- Mutating CLI exposure remains disabled.

CI checkpoint for code/test HEAD `decc083954a9c2e89b384e7c51fddeb1bca0ccfa`:

- Fast/static and Integration/filesystem regressions: **PASS** in push run [49433598008](https://github.com/brusvv/server-deployment/actions/runs/49433598008) and PR run [49433598008](https://github.com/brusvv/server-deployment/actions/runs/49433598008).
- Migration/API fixtures: **PASS** (run [49433597968](https://github.com/brusvv/server-deployment/actions/runs/49433597968)).
- These checks validate source/CI behavior only; they do not establish live VPS/Panel or production acceptance.

Repeated menu entries are retained in the count because the same action can appear in more than one context.

## Mutation families

| Family | Action IDs | Main resources / side effects | Risk and lifecycle notes |
|---|---|---|---|
| Backup creation | `backup.create` | New local archive and backup directory permissions | Local-only write. Existing backend validates source paths, rejects unsafe archive members, stages in the destination directory and publishes with a no-overwrite hard link. Best first end-to-end lifecycle candidate. |
| Routing source selection | `routing.generation.source.select`, `routing.sources.edit` | Generation source configuration and domain-source override file | Config-only or metadata changes. Plans bind the original config/override digest and preserve user overrides. |
| Routing provider selection | `routing.sources.provider.select` | `routing/sources/domain-provider.yaml` and `routing/sources/client-whitelist-overrides.yaml` | Implemented as a TUI-only journaled two-file transaction. The plan binds both target paths, both original digests, the source-manifest digest and candidate digests; sorted locks, staged backups, read-back and retry recovery protect the pair. It does not rebuild artifacts or change Panel/firewall state. |
| Routing source preparation | `routing.dlc.prepare` | Generation snapshot and pinned DLC checkout | Implemented as two independently locked resources with exact-SHA fetch/checkout, fast-forward-only updates, rollback/cleanup attempts, typed per-resource outcomes and TUI-only dispatcher entry. It does not publish whitelist artifacts or change Panel/firewall state. |
| Routing artifact generation | `routing.client_whitelist.update` | Generated whitelist plus provenance sidecar, followed by optional Panel template synchronization | Next audit: the two local artifact writes are not one journaled transaction, and ordinary Panel sync failure now returns top-level PARTIAL/exit 3 after the artifact has changed; lifecycle recovery-required returns exit 2, but the workflow still lacks typed per-resource ActionResult outcomes. Preserve separate resource outcomes and typed `PARTIAL`/`RECOVERY_REQUIRED` semantics. |
| Client protection lifecycle | `routing.client_protection.apply`, `routing.client_protection.disable`, `routing.client_whitelist.reconcile`, `remnawave.client_whitelist.configure_api`, `remnawave.subscription_rules.configure` | Remnawave templates/API configuration, subscription rules, local lifecycle state | External API and/or client-impacting changes. Requires API capability checks, target/template identity, before/after diff, ownership and post-write GET verification. Disable/reconcile need distinct recovery semantics. |
| Server protection lifecycle | `protection.xray_server_guard.apply`, `protection.xray_server_guard.update`, `protection.xray_server_guard.rollback`, `protection.nftables_guard.apply`, `protection.nftables_guard.update` | Xray config profile, host files, nftables rules and possibly live traffic | High impact. Require explicit preview, managed-resource ownership, backup identity, conflict detection, staged writes, service/ruleset validation, apply, runtime verification and a tested rollback path. Never treat a successful file write as successful protection. |
| Scheduled source updates | `routing.source_updates.schedule.weekly`, `routing.source_updates.schedule.daily`, `routing.source_updates.enable.weekly`, `routing.source_updates.enable.daily`, `routing.source_updates.disable`, `routing.source_updates.run`, `routing.source_updates.approve`, `routing.source_updates.rollback` | Persistent schedule state, systemd timer/service and routing artifacts | Split scheduler configuration from a source refresh run. Timer changes need unit/config preflight and systemd state verification. Source runs need candidate review, approval identity and artifact rollback. |
| Ingress / network services | `haproxy.bootstrap.enable`, `haproxy.bootstrap.disable`, `haproxy.xray_inbound.configure`, `warp.configure`, `bridge.configure` | HAProxy config/service, Xray inbound config, network routes and external installer state | Network availability risk. Require listener/port conflict plan, config validation, service reload/restart verification, live listener checks and explicit recovery. Interactive nested flows must become typed inputs rather than opaque menu callbacks. |
| Remnawave access and data | `remnawave.route_inspector.configure_api`, `remnawave.api.configure`, `remnawave.users.migrate` | Credential/config files and remote Panel users/permissions | Secret handling and remote mutation. Never put tokens in argv/logs. Separate credential setup from user migration. Migration needs a dry-run diff, stable source/target identity, duplicate policy, per-user result journal and resumable/idempotent writes. |
| Destructive system action | `system.uninstall.plan` | Managed components, files, services and potentially data | Remains separately gated and fail-closed. Must not be enabled by the generic mutation path. Requires a complete ownership inventory and explicit irreversible-impact confirmation. |

## Recommended first implementation: `backup.create`

Why this is the right first vertical slice:

1. It is local-only and does not change traffic, firewall rules, Remnawave objects or service configuration.
2. The backend already has meaningful safety primitives: absolute/non-root path validation, symlink rejection for backup directories, source-path de-duplication, restricted archive-member validation, private directory/file modes, temporary staging and no-overwrite publication.
3. It already has focused filesystem tests in `tests/backup-dry-run.sh` and `tests/backup-restore-safety.sh`.
4. The output is independently verifiable with the existing `lib/backup_archive.py` validator.
5. The same workflow can establish the first tested contract without exposing a mutating CLI route.

### Required vertical-slice behavior

- **Plan:** resolve the exact source paths that exist, reject invalid/overlapping backup destinations, show destination, scope exclusions and expected archive name. The plan is informational and must not create the backup directory or archive.
- **Confirm:** explicit interactive confirmation after the plan. Cancellation must leave no archive and no published temporary file. No implicit yes in the TUI.
- **Revalidate:** recompute the plan immediately before staging; abort if source paths, destination safety or relevant preconditions changed.
- **Apply:** preserve same-filesystem staging and no-overwrite publication. Never overwrite an existing archive.
- **Journal:** record operation ID, plan digest, timestamps, destination, status and final archive path in a private state file. Do not record file contents, credentials or sensitive configuration values. An interrupted operation must be distinguishable from a verified completion.
- **Verify:** validate the published archive at its final path, then mark the operation verified. A failed verification must not report success.
- **Recovery:** remove only unpublished temporary artifacts owned by the operation. Do not automatically delete a published archive after an ambiguous result; inspect and validate it first. Retry semantics must not silently create a second archive for the same operation.

### Implementation status — TTY plan and approval gate

Implementation HEAD: `0c04e4e9f90428f791ffb5de6a78e8af3d40b19a`.

Completed in this increment:

- The backup backend now computes a canonical plan from the existing configured source paths and destination, including the exact archive member roots.
- The TUI-facing create path displays the destination, included roots, explicit exclusions and SHA-256 plan digest before asking for approval.
- Backup creation requires a real readable/writable `/dev/tty` and an explicit `y/yes`. EOF and every other response cancel without creating the backup directory or archive.
- `SD_ASSUME_YES=1` is deliberately ignored by this backup-specific gate; the shared generic `confirm()` behavior is unchanged.
- The source-path plan is recomputed after approval and its digest compared before staging. A changed source set or destination aborts before archive creation.
- The existing archive format, validator policy, same-filesystem staging and no-overwrite hard-link publication are unchanged.
- The filesystem regression now drives the operation through a PTY, proves that `SD_ASSUME_YES=1` does not bypass approval, and checks that declining creates no archive.
- The filesystem fixture now treats a not-yet-created backup destination as an empty archive set, preserving the assertion that declining does not create the destination directory. The test emits a precise ERR diagnostic without introducing ShellCheck warnings.
- Corrected the backup plan digest and TTY plan rendering to use actual newline delimiters rather than literal `\\n` text.

Not yet complete:

- No durable operation journal or crash reconciliation exists yet.
- Final-path verification after publication is not yet a separate lifecycle stage; current validation still runs on the staged archive before publication.
- Fault injection for tar failure, validator failure, publication collision and interruption is still outstanding.
- The menu callsite is still legacy-direct and `backup.create` remains absent from the shared dispatcher. This is intentional until journaling, final-path verification and recovery are implemented.
- Mutating CLI exposure remains disabled.

The next increment must add the private append-only journal and interrupted-operation reconciliation under the existing `STATE_DIR`, then validate the published archive by its final path. Do not mark the vertical slice accepted until fault-injection coverage and all required CI checks pass on the same HEAD.

### Explicit non-goals

- Do not enable backup restore. The current restore path is intentionally fail-closed because direct extraction is not transaction-safe.
- Do not change the backup contents/scope, archive format, or validator policy in this refactor.
- Do not expose `backup.create` as a non-interactive CLI command in the first slice.
- Do not generalize a backup-specific recovery mechanism into a universal rollback API before another resource family demonstrates the same contract.

## Implementation order after the first slice

1. Complete and fault-test the backup creation lifecycle.
2. Implement a small typed action/plan/result contract that can be reused without embedding backend-specific policy in the menu.
3. Take a config-only workflow (generation source selection) through the same contract and test stale-plan rejection.
4. Address source-update scheduling separately from source refresh/approval/rollback.
5. Address client and server protection only after ownership, conflict detection and recovery behavior are proven.
6. Keep user migration, ingress/network changes and uninstall behind dedicated higher-risk workflows.

## Acceptance gates

A mutating action is not considered migrated merely because its menu handler calls the dispatcher. Acceptance requires:

- typed and validated arguments;
- plan output containing exact affected resources and side effects;
- explicit confirmation at the correct risk level;
- precondition revalidation immediately before mutation;
- operation journal with unambiguous terminal/partial states;
- idempotency or explicitly documented retry behavior;
- post-apply verification against the actual target;
- bounded recovery behavior tested with injected failures;
- TUI cancellation, EOF and Ctrl+C behavior;
- CLI remains unavailable unless its own non-interactive safety contract is complete;
- Fast/static, Integration/filesystem and relevant fixture suites pass on the same HEAD.


### Follow-up implementation — journaled creation and reconciliation

Implementation HEAD: `de5b0f685713dbf623d33b6f3251a24b02f19569`.

Completed in this increment:

- Added `lib/backup_operation_journal.py`, a backup-specific append-only JSONL journal in the configured `STATE_DIR`.
- Journal records carry a UUID operation ID, event, UTC timestamp, plan digest, destination, final archive path and (after staging validation) archive SHA-256. No archive contents or credentials are recorded.
- Journal and lock files are opened with no-follow semantics, checked as regular files owned by the effective user and restricted to mode `0600`; `STATE_DIR` is required to be a private mode-`0700` directory.
- Added a persistent exclusive `backup-create.lock` and hold its flock across reconciliation, staging, publication and final verification.
- Creation records `started` before creating the staging file and registers the exact operation-owned staging path. Events then advance through `staging`, `staged`, `published` and `verified`; controlled failures record `failed`.
- Before each new archive, reconciliation runs under the same exclusive lock. It removes only an exact operation-owned unpublished staging file, and it verifies a published archive at its final path against the recorded digest and existing archive validator.
- If a final archive exists but cannot be proven to match the recorded operation, it is retained and marked `ambiguous`; subsequent creation fails closed until an operator resolves that state.
- The create path now rechecks SHA-256 and runs the archive validator against the final published path before reporting success.
- Added journal unit/filesystem tests and extended the backup acceptance test to check verified journal entries, private permissions and absence of leftover staging files. Cancellation still creates neither the backup destination nor `STATE_DIR`.

CI for exact implementation HEAD:

- Push Fast/static and Integration/filesystem: **PASS**, run [49322049584](https://github.com/brusvv/server-deployment/actions/runs/49322049584).
- PR Fast/static and Integration/filesystem: **PASS**, run [49322067070](https://github.com/brusvv/server-deployment/actions/runs/49322067070).
- Migration/API fixtures: **PASS**, run [49322067205](https://github.com/brusvv/server-deployment/actions/runs/49322067205).

Still open:

- Fault injection at tar failure, validator failure, publication collision, interruption during staging and interruption immediately after publication.
- Concurrency regression proving a second creator is rejected while the first holds the operation lock.
- Additional malformed/interior journal corruption and hostile-path tests.
- Dispatcher migration and menu changes remain blocked until the above fault-injection coverage is complete.

The action remains legacy-direct. Restore remains disabled and no mutating CLI route was added.


### Fault-injection acceptance — lifecycle gate passed

Implementation HEAD: `e83988106915e657ddcf65096576613649d6ccf5`.

The new `tests/backup-create-fault-injection.sh` now injects and verifies:

- `tar` failure: no archive or staging file is left; the operation is recorded as failed.
- Archive-validator failure: no archive or staging file is left; the operation is recorded as failed.
- No-overwrite publication collision: the pre-existing target is preserved and staging is removed.
- Process termination after staging but before publication: reconciliation removes the exact registered staging file and records interruption.
- Process termination immediately after hard-link publication but before the `published` event: reconciliation validates the final archive, checks the staged digest, preserves the archive, removes its matching staging hard link and records recovered verification.
- Concurrent create attempt: a second creator is rejected while the first operation holds the exclusive lock.

Exact-HEAD CI:

- Push Fast/static + Integration/filesystem: **PASS**, run [49323278206](https://github.com/brusvv/server-deployment/actions/runs/49323278206).
- PR Fast/static + Integration/filesystem: **PASS**, run [49323296546](https://github.com/brusvv/server-deployment/actions/runs/49323296546).
- Migration/API fixtures: **PASS**, run [49323296568](https://github.com/brusvv/server-deployment/actions/runs/49323296568).

The backup creation lifecycle now passes its planned failure and concurrency acceptance gates. This does not authorize restore or mutating CLI exposure.

### Next bounded step — TUI-only mutation action contract

Do not expose `backup.create` through the CLI. Extend the management action contract with an explicit mutating/TUI-only shape, then register `backup.create` in the allow-listed dispatcher and migrate only its existing TUI callsite. The backend remains responsible for mandatory TTY approval, root enforcement, stale-plan rejection, journal/recovery and final-path verification. Add contract tests proving that no CLI route exists and that the legacy direct menu call is gone. Preserve the current menu layout.


### TUI-only dispatcher registration — `backup.create`

Implementation HEAD: `cd869095264d568e1159cca5a95eca2573a2c4b1`.

- Registered `backup.create` in `config/management-actions.json` as `mutating`, `mutates_host: true`, `requires_root: true`, `requires_tty: true`, with `entrypoints: ["tui"]` only.
- Added explicit mutation metadata for plan, interactive confirmation, pre-apply revalidation, journal, recovery and final-path verification.
- Added an allow-listed dispatcher case with an independent TTY gate.
- Migrated the existing Backups TUI callsite from direct module execution to `management_action backup.create`.
- Updated the menu catalog to `shared_dispatcher` while keeping `cli_exposure: not_exposed`.
- Extended registry/catalog tests for the first mutating TUI-only action, no direct menu call and no-TTY rejection.
- No CLI route was added; backup restore remains disabled.

Exact-HEAD CI: push Fast/static + Integration/filesystem **PASS** (run [49324772334](https://github.com/brusvv/server-deployment/actions/runs/49324772334)); PR Fast/static + Integration/filesystem **PASS** (run [49324792593](https://github.com/brusvv/server-deployment/actions/runs/49324792593)); Migration/API fixtures **PASS** (run [49324792585](https://github.com/brusvv/server-deployment/actions/runs/49324792585)).

The reusable typed plan/result model is implemented. `ActionPlanV3` binds resource observations, secure config/manifest fingerprints and immutable commit identities; `ActionResult` supports independent resource outcomes and `PARTIAL`/`RECOVERY_REQUIRED`. `routing.dlc.prepare` is the first multi-resource workflow using that contract.


### Typed config-only mutation — `routing.generation.source.select`

Implementation HEAD: `4d9643bab9279ec14aecfe8054c1a86889c4ec26`.

This is the second mutating TUI-only action in the shared dispatcher, after `backup.create`. Four menu callsites (switch-local, switch-GitHub and the two initial-choice entries) now share the stable action ID `routing.generation.source.select`; the selected source is an explicit `--source local|github` argument.

Lifecycle and safeguards:

- Backend constructs a typed ActionPlan with a SHA-256 fingerprint of the exact current YAML bytes (or a stable missing-file marker).
- The menu action requires root and an interactive TTY; backend independently enforces both and asks for explicit y/yes.
- An exclusive flock serializes writers. The backend compares the fingerprint again under the lock and rejects stale plans before any write.
- Same-directory temporary file, mode 0600, file fsync, atomic replace and parent-directory fsync.
- Read-back verifies the requested source and private permissions.
- Operator decline is `cancelled`; stale plan and pre-publication errors are `failed`; if the file was replaced but final verification is uncertain, the result is `recovery_required`.
- GitHub snapshot synchronization is explicitly out of scope for this action.

Tests cover concurrent competing plans, stale-plan rejection, failure before replace and post-replace read-back failure. The action has no CLI entrypoint. Restore remains disabled.

Push Fast/static and Integration/filesystem passed on the implementation HEAD (run `49330869928`). Matching PR Fast/static passed; PR Integration/filesystem was in progress at the time of this update (run `49330885953`). Migration/API fixtures passed (run `49330885837`).


### Completed migration: domain source override editor

`routing.sources.edit` is registered as a mutating, root-required, TTY-required, TUI-only action and its existing editor callsite uses the shared dispatcher. The editor/diff/exact `SAVE` interaction is preserved. Its backend binds original and candidate digests, locks the full stale-check/backup/replace sequence, publishes a no-overwrite backup, fsyncs and verifies the final override, and returns typed recovery outcomes. It does not change Panel templates or firewall state.

The next configuration mutation candidate is `routing.sources.provider.select`. It writes provider configuration and source overrides separately; treat those files as one multi-file transaction before dispatcher migration.


---

## Current mutating-action baseline — code/test HEAD `decc083954a9c2e89b384e7c51fddeb1bca0ccfa` (2026-12-15)

The earlier counts in this inventory are historical. Recounted from the current action registry and menu catalog:

| Metric | Current |
|---|---:|
| Registered actions | 30 |
| Read-only registered actions | 25 |
| Mutating registered actions | 5 |
| Catalogued menu callsites | 60 |
| Distinct action IDs | 56 |
| Shared-dispatcher callsites | 32 |
| Legacy-direct callsites | 28 |
| Legacy mutating callsites | 27 |
| Legacy destructive callsites | 1 |

All catalogued read-only menu callsites use the shared dispatcher. Eight mutating callsites are already on it: backup creation, four generation-source selection callsites, source-override editing, `routing.dlc.prepare` and `routing.sources.provider.select`. The remaining 27 mutating and one destructive callsites remain direct. Mutating CLI exposure remains disabled.

### New mutation-contract work

The shared result contract has `ActionStatus.PARTIAL`, `ResourceOutcome`, and per-resource outcomes on `ActionResult`. `ActionPlanV3` binds resource observations, secure config/manifest fingerprints and exact immutable commits. The new DLC workflow consumes this contract end-to-end.

### Priority candidates and gates

1. **Client Whitelist update** — still legacy-direct. It publishes the local artifact/sidecar and then synchronizes Panel templates; model these as separate resource outcomes and report `PARTIAL` when only the artifact succeeds.
2. **Client protection apply / disable / reconcile** — keep artifact publication, Panel/template writes and protection lifecycle as distinct workflows; do not bundle them into one generic mutation.
3. **Server Guard / nftables / HAProxy / Xray / WARP / Bridge** — require capability and ownership evidence, preview, conflict detection, staged apply, runtime verification and workflow-specific recovery.
4. **User migration and API configuration** — require secret-safe inputs, stable source/target identities, per-resource journal and resumable/idempotent behavior.
5. **Component removal and restore** — remain fail-closed; do not expose them through the generic dispatcher until ownership and recovery gates pass.

### Contract hygiene finding

The duplicate `ResourceOutcome` definition reported by the earlier audit is resolved; the current `lib/management/action_contracts.py` contains one definition. Keep contract changes covered by the dedicated fast/static regression.

Exact-HEAD CI is green for code/test HEAD `decc083954a9c2e89b384e7c51fddeb1bca0ccfa`: [Fast/static + Integration/filesystem](https://github.com/brusvv/server-deployment/actions/runs/49433598008) and [Migration/API fixtures](https://github.com/brusvv/server-deployment/actions/runs/49433597968).

 
## Current mutating-action baseline — exact branch HEAD `f6835ee21bd868cb2c7264a677b6224fb7a3090a` (2026-12-15)

The current counts are unchanged from the code/test baseline `decc083`; the later commits in this branch add GeoIP provider/cache backend work, not new management action callsites.

| Metric | Current |
|---|---:|
| Registered actions | 30 |
| Read-only registered actions | 25 |
| Mutating registered actions | 5 |
| Catalogued menu callsites | 60 |
| Distinct action IDs | 56 |
| Shared-dispatcher callsites | 32 |
| Legacy-direct callsites | 28 |
| Legacy mutating callsites | 27 |
| Legacy destructive callsites | 1 |

All read-only callsites use the shared dispatcher. Eight mutating callsites are already migrated: `backup.create`, four Generation source-selection entries, `routing.sources.edit`, `routing.dlc.prepare` and `routing.sources.provider.select`. The remaining 27 mutating and one destructive callsites stay legacy-direct. Every registered mutating action is TUI-only; there is no mutating CLI route.

### New backend that is not yet an action

The Xray GeoIP provider/cache work adds a separate backend transaction, but no action ID, menu callsite or dispatcher route. It must not be counted as a migrated mutation. Its cache/config transaction reports `runtime_active: false` and does not touch the live Xray Resource Directory or Panel.

### Priority remains

1. Client Whitelist build/update: complete the typed all-input preview and lock/revalidation boundary; distinguish committed local artifact/sidecar from the independent Panel-template outcome and return explicit `PARTIAL` when appropriate.
2. Client protection apply/disable/reconcile: separate local artifacts, Panel writes and lifecycle enforcement into independently observable resource outcomes.
3. Server Guard, nftables, HAProxy/Xray inbound, WARP and Bridge: require capability and ownership evidence, scoped plan, explicit confirmation, revalidation, journal, read-back/runtime verification and recovery.
4. Remnawave API setup/user migration and source-update apply/schedule paths: add workflow-specific secret-safe identities, resumability and recovery.
5. Component removal and backup restore: remain fail-closed until ownership, staged publication/extraction and recovery acceptance are complete.


## Repeat audit refresh — exact source baseline `56688df78ac17b814e9a9fca946c73e5e56bb4f5` (2026-12-16)

The action counts remain unchanged from the 2026-12-15 snapshot: 30 registered actions (25 read-only, five mutating), 60 menu rows / 56 unique IDs, 32 shared-dispatcher rows and 28 legacy-direct rows. Of the 60 menu rows, 24 are read-only, 35 mutating and one destructive. All 24 read-only rows use the shared dispatcher; eight mutating callsites are migrated, while 27 mutating and one destructive remain legacy-direct. The GeoIP transaction backend is not an action and is not included in these counts.

### Recovery-result reporting correction

The typed result contract maps `RECOVERY_REQUIRED` to exit code 2. Both `routing.generation.source.select` and `routing.sources.edit` can legitimately return that status after a possible file publication. The TUI wrapper previously showed a generic failure banner for those two actions even though the backend JSON carried a recovery reference. The wrapper now reports `RECOVERY_REQUIRED` for both. The generation-source registry metadata now includes exit code 2, matching the backend contract. The regression invokes the real `manage_run()` function with a stub backend and checks that unrelated exit-2 results are not mislabeled as recovery.

The implementation and regression are accepted on source/test HEAD `8511c2ad966bd4523313a33074e53446bd9d3cee`. Push Fast/static + Integration/filesystem passed in run [49689710866](https://github.com/brusvv/server-deployment/actions/runs/49689710866); PR equivalents passed in run [49689722510](https://github.com/brusvv/server-deployment/actions/runs/49689722510); Migration/API fixtures passed in run [49689722616](https://github.com/brusvv/server-deployment/actions/runs/49689722616). The audit records the initial intermediate test-harness failures and their correction.

### Confirmed operational boundaries

- `backup.create` has journal/lock/staging/final-path verification; the archive remains a configured-files backup, not a complete VPS backup.
- `restore` still validates and then stops before extraction. It is intentionally unavailable until staged no-follow restore, journal, rollback and recovery are implemented.
- Component uninstall still fails closed before side effects because resource ownership cannot be proven.
- Self-uninstall remains an explicitly confirmed destructive operation; it removes the project directory, log directory and configured state, preserves the backup directory, and does not remove installed services or Docker data.
- The registered mutation list remains TUI-only. The legacy direct mutation families remain the next major risk area; no generic dispatcher migration should be performed without a workflow-specific lifecycle.


## Registry delta and acceptance checkpoint — 2026-12-16

Compared with the earlier 27-action snapshot (25 read-only, two mutating), the current registry has 30 actions (25 read-only, five mutating). The three additional mutating registrations are `routing.sources.edit`, `routing.dlc.prepare` and `routing.sources.provider.select`. The menu catalog remains 60 callsites / 56 unique IDs: 32 shared-dispatcher and 28 legacy-direct, of which 27 are mutating and one destructive.

The recovery-result reporting patch and its actual-`manage_run()` regression passed Fast/static and Integration/filesystem on both Push and PR at code/test HEAD `8511c2ad966bd4523313a33074e53446bd9d3cee`; Migration/API fixtures also passed. See the run links in [Repository audit](REPOSITORY_AUDIT.md). The direct local `sudo ./install.sh --check` command was not run; remote CI ran the two regression scripts from `.github/workflows/ci.yml`.


## Current mutation inventory refresh — exact source HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

This replaces the preceding current-state measurements while retaining the historical sections above.

### Current counts

| Measure | Count |
|---|---:|
| Registered actions | 30 |
| Registered read-only / mutating | 25 / 5 |
| Catalogued menu rows | 60 |
| Distinct menu action IDs | 56 |
| Shared-dispatcher / legacy-direct rows | 32 / 28 |
| Read-only / mutating / destructive menu rows | 24 / 35 / 1 |
| Mutating rows already on shared dispatcher | 8 |
| Mutating legacy-direct rows | 27 |
| Destructive legacy-direct rows | 1 |
| Public CLI mutating action IDs | 0 |

All 24 read-only rows use the shared dispatcher. The eight migrated mutating rows correspond to five registered action IDs: backup creation, Generation source selection (four menu entries), domain source override editing, DLC preparation and source-provider selection. The Bash dispatcher has 30 allow-listed action cases, matching the 30 registry IDs. The 25 unique CLI action IDs are read-only; there is no mutating CLI exposure.

### Accepted workflows and their actual limits

1. **Backup creation — `backup.create`.** Uses an exclusive operation lock, a private append-only journal, staged archive creation, archive validation and digest/read-back checks before the final archive is treated as published. Reconciliation handles ambiguous interrupted creation. The archive is a configured-files backup, not a complete VPS/system image. Restore remains explicitly disabled before extraction.
2. **Generation source selection — `routing.generation.source.select`.** Uses a typed configuration plan, explicit confirmation, lock-time state comparison and compare-and-swap publication; stale plans are rejected and uncertain rollback is reported as recovery-required.
3. **Domain source override editor — `routing.sources.edit`.** Binds the candidate document digest and the expected resource fingerprint to the plan, requires explicit confirmation, creates a backup and performs read-back. If publication/rollback state is ambiguous, it returns `RECOVERY_REQUIRED` with a recovery reference.
4. **Pinned Generation/DLC preparation — `routing.dlc.prepare`.** Resolves immutable Generation and DLC intent, uses independent resource locks and exact commit verification, and preserves per-resource results. A Generation success followed by DLC failure is `PARTIAL`; ambiguous cleanup/rollback is `RECOVERY_REQUIRED`. It is not a cross-resource atomic commit and does not have a durable operation journal.
5. **GeoSite source-provider selection — `routing.sources.provider.select`.** Treats provider configuration and Client Whitelist override as a reviewed two-file transaction with deterministic lock order, fingerprints, staged candidates, verified backups, durable journal, read-back, rollback and recovery. It does not rebuild the Client Whitelist artifact or synchronize Remnawave templates.

The `manage_run()` recovery-result correction is accepted: the four plan workflows that can report recovery-required are presented distinctly in TUI, while unrelated exit-code-2 failures remain ordinary failures. Exact current HEAD CI passes the relevant repository suites.

### Backend work that must not be counted as a migrated action

The GeoIP provider/cache backend and the new descriptor-relative filesystem helpers are not management actions. No GeoIP action ID, TUI menu row, shared-dispatcher route or CLI command exists. The helper adds pinned-directory, no-follow and descriptor-relative I/O primitives and tested stage/journal writer functions, but active `apply_geoip_preview_plan()` / `recover_geoip_cache_transaction()` still use pathname-based transaction operations. It is not yet a transaction-level TOCTOU closure milestone. GeoIP remains isolated and `runtime_active: false`.

### Remaining mutations and safety gates

- **Client Whitelist:** full build/update plan must bind every input (Generation/DLC/source provider/manual overrides/RU-zone and parsed source bytes), retain an ordered lock lease through expansion and local artifact+provenance publication, and model Remnawave template synchronization as a separate outcome. Until partial apply/retry and recovery behavior is tested, do not move the direct update callsite.
- **Client protection:** apply, disable and reconcile cross local artifacts and Panel templates; separate enable/disable confirmation from artifact build and API sync, and return explicit per-resource outcomes.
- **Server protection:** Xray Server Guard and nftables apply/update/rollback need full resource-specific plan, ownership/evidence, apply, verification and recovery. Existing preview/inspect actions are read-only.
- **Source updates:** schedule, run, approve and rollback remain direct mutations; they need pinned source identity, candidate validation, explicit approval, transaction and durable recovery.
- **Ingress/integrations:** HAProxy bootstrap, Xray inbound, WARP, Bridge and Remnawave API/user operations must remain workflow-specific; do not make a generic dispatcher mutation merely because the registry supports an action ID.
- **Ownership and deletion:** the ownership schema/store can validate and CAS-write a ledger, but install/adoption paths do not yet provide enough durable end-to-end resource provenance to authorize component deletion. The component remover inventories and exits fail-closed before confirmation or side effects.
- **Restore:** archive validation is not restoration. Keep restore disabled until no-follow staged extraction, destination ownership, journal, rollback and crash recovery are all tested.

The next safe vertical slice is the Client Whitelist all-input plan and lock/revalidation boundary, with independent local-artifact and Panel-sync results. Do not migrate its mutation through the dispatcher until this acceptance gate is met. Do not migrate any mutation in bulk, and do not expose mutating CLI routes early.

Exact source/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` passed Push [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721), PR [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857) and Migration/API fixtures [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881). These are repository CI results only; no live production acceptance is inferred.


## Current mutating-action baseline — exact branch HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

GeoIP transaction work completed in this interval, but GeoIP is not registered as a management action and the action/menu counts do not change.

| Metric | Current |
|---|---:|
| Registered actions | 30 |
| Read-only registered actions | 25 |
| Mutating registered actions | 5 |
| Menu callsites | 60 |
| Distinct action IDs | 56 |
| Shared-dispatcher callsites | 32 |
| Legacy-direct callsites | 28 |
| Read-only menu callsites | 24 |
| Mutating menu callsites | 35 |
| Destructive menu callsites | 1 |
| Mutating callsites migrated | 8 / 35 |
| Mutating legacy-direct callsites | 27 / 35 |
| Destructive legacy-direct callsites | 1 / 1 |
| Mutating CLI routes | 0 |

The five registered mutation IDs remain backup.create, routing.generation.source.select, routing.sources.edit, routing.dlc.prepare and routing.sources.provider.select. Eight menu rows are migrated because Generation source selection has four callsites. All five are TUI-only.

### GeoIP disposition

lib/routing/geoip_provider.py, lib/routing/geoip_fs.py and lib/routing/geoip_cache.py now implement and test the isolated Xray GeoIP provider/cache transaction, including full descriptor-relative apply/recovery. This is not a migrated management action: it has no registry ID, menu callsite or CLI route, and reports runtime_active=false. Do not change dispatcher metrics because of this backend work.

### Next mutation priorities

1. Client Whitelist all-input plan, ordered lock lease and local artifact/provenance publication.
2. Separate Panel template synchronization result from local publication; introduce explicit PARTIAL and recovery/retry handling.
3. Only then migrate Client Whitelist update to the shared dispatcher.
4. Proceed with Client Protection, source updates, ingress, WARP/Bridge and Remnawave operations one resource lifecycle at a time.
5. Keep component removal and backup restore fail-closed until ownership and recovery gates pass.
