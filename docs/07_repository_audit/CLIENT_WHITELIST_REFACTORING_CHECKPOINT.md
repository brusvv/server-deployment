# Client Whitelist refactoring checkpoint

**Repository:** `brusvv/server-deployment`
**Working branch:** `feature/client-whitelist-transaction-lifecycle`
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`
**Current WL source/test baseline:** `219fd0831afbeaf77cd25fc7e03a406a8db0f567`
**Current WL branch HEAD (documentation-only audit commits, verified 2026-12-19):** `e5330d65e59bb0915ee46bd4cd4043bb5a964777`
**Current Ownership branch audit HEAD:** `e1c76d3971e952237676d6980b893cc24f9267d9`
**Initial integration baseline:** `0d428205b37b871e3d1f9123e79a1e9f105a2596`
**Live integration HEAD (not yet merged into this branch):** `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
**Initial accepted working HEAD:** `cccdd805446c00e2e8344a526f9ae7322524cc46`

> This checkpoint describes the architecture and code state at the recorded HEAD. Final CI evidence is recorded only for an exact matching commit. A later source/test/documentation change invalidates that evidence until CI is rerun.

## 1. WL status

| Work item | Status | Evidence / result |
|---|---|---|
| WL-01 — immutable candidate and exact byte fingerprint | Implemented; candidate and transaction regressions pass on candidate workflow runs | Candidate persistence is no-overwrite/private; exact artifact bytes and sidecar provenance are fingerprinted |
| WL-02 — serialized publication, lock/CAS and compensation | Implemented; transaction and fault-injection regressions pass | Ordered resource lease, stale-input rejection, before/after hashes, exact read-back, recovery state |
| WL-03 — Lifecycle-owned Panel application | Implemented; Lifecycle and Whitelist API regressions pass on the current WL code/test baseline | Public API apply delegates to the serialized Lifecycle; exact plan candidate is passed to the Panel phase |
| WL-04 — action registry, dispatcher and CLI backend routing | Implemented in routing backend; candidate and shell Push/PR workflows pass on the current WL code/test baseline | Registry covers enable/apply, disable and reconcile; public API, active Response Rules CLI, Extended+ install CLI and scheduled Panel sync use the same dispatcher and typed ActionPlan/ActionResult |
| Auto-update bundle + Panel plan binding | Implemented; source-provider suite passes on recent candidate runs | Candidate manifest v2 binds source snapshots, generated artifact pair, clean DLC checkout and the read-only Panel plan |
| Writer-path audit | Completed for active routing-owned writers; documented separately | Active provider and source-override direct writers fail closed; build-only paths remain non-publishing while Lifecycle is ACTIVE |

WL-01–WL-03 must be interpreted as guarantees of the **current public writer graph**, not merely as properties of the candidate happy path. Their all-writer validation was completed in this branch by routing the compatibility API and CLI mutation paths into Lifecycle/dispatcher and by rejecting remaining active-file direct writer APIs.

## 2. Synchronization

The branch initially merged the integration baseline `0d428205b37b871e3d1f9123e79a1e9f105a2596` by an ordinary two-parent merge; no force update was used. PR #36 now includes the current integration HEAD `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`: compare reports 211 commits ahead, 0 behind, with that SHA as merge-base.

Current PR refs (read-only audit, 2026-12-18):

- PR #36 remains OPEN / Draft / mergeable and still targets base `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`. Its last source/test baseline is `219fd0831afbeaf77cd25fc7e03a406a8db0f567`; subsequent branch movement in this task is limited to this checkpoint document.
- PR #35 is OPEN / Ready for review / mergeable, not merged. Head: `e1c76d3971e952237676d6980b893cc24f9267d9`; recorded base: `762ad4eff77e848574586807f0e0071542355ddf`.
- PR #35 is not synchronized to current integration: compare reports 113 commits ahead / 4 behind, merge-base `0d428205b37b871e3d1f9123e79a1e9f105a2596`.
- PR #35's shared-file blob SHAs are unchanged from the audited prior Ownership head `b9daa2200de627156c88521b6cf329cbd4706f60`: source updater `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e`; provider tests `a1c8b863d51cde828cf24f3cb36406e95daa7da7`. The one-commit advance to `e1c76d3` changes three documentation files only.

The PR overlap remains exactly two files:
- `lib/routing/source_auto_update.py`;
- `tests/source-provider.py`.

**Important sequence correction:** PR #35 must first absorb the current integration branch with an ordinary merge (not rebase), because it is 4 commits behind. Resolve any resulting conflicts semantically, rerun Ownership CI on that new exact HEAD, and re-check reviews. Only then can PR #35 be accepted into integration. After integration advances from that merge, merge the new integration HEAD into PR #36 with an ordinary merge and reconcile the two shared files. The current green PR #35 CI is valid for `e1c76d3` on its present branch, but does not validate a future synchronization merge.

Manifest state:
- Current integration / Ownership branch `tests/test-manifest.json`: `8b3d72e8d9c9ec38b2ba311565b0c50a9acb60f2`; the GeoIP entry uses `local_fixture_and_fault_injection`.
- `tests/validate-test-manifest.py` retains the finite, closed `EVIDENCE_LEVELS` allowlist; it does not accept the obsolete `local_filesystem_and_fault_injection` alias.
- The WL branch was not changed in this audit except for this checkpoint document. The manifest/validator were not edited.

The obsolete `feature/client-whitelist-all-input-plan` branch and PR #33 were not used or revived.

## 3. Writer-path inventory

The full writer-path graph and per-resource details are in [CLIENT_WHITELIST_WRITER_PATH_AUDIT.md](CLIENT_WHITELIST_WRITER_PATH_AUDIT.md).

| Resource | Active writer | Guard |
|---|---|---|
| Local whitelist artifact + sidecar | `whitelist.dlc.publish_expansion_candidate` | One candidate, same transaction, exact byte fingerprint pair, CAS, journal, read-back and rollback |
| Candidate source snapshot | `client_whitelist_candidate.persist_candidate` | Private no-overwrite file and immutable candidate identity |
| Active provider config | `source_provider_transaction` | Pair transaction; direct `write_provider_config` / `clear_provider_config` reject active path |
| Active source override | `protection_manager.save_domain_source_overrides` | Reviewed ActionPlan, ordered lock, backup, read-back; public `write_source_override` rejects active path |
| Panel apply/update | `client_whitelist_lifecycle.enable_or_update` | Serialized Lifecycle; preflight revalidation; exact plan and candidate bytes; backup/PATCH/read-back/compensation |
| Panel disable | `client_whitelist_lifecycle.disable` | Expected lifecycle state fingerprint, restore and read-back; CLI enters registry |
| Panel reconcile | `client_whitelist_lifecycle.reconcile_managed_state` | Expected state + reconcile fingerprint; CLI enters registry |
| Lifecycle state | Lifecycle state writer | Lifecycle serialization lock and typed recovery state |
| Auto-update local sources + generated artifacts | `source_auto_update._promote_under_resource_locks` | Sealed bundle, ordered resource lease, durable schema-v5 journal, per-file read-back and recovery |
| Auto-update Panel synchronization | `client_protection.sync_active_client_whitelist` | Same sealed artifact/sidecar, Panel plan SHA, delivery fingerprint and lifecycle state SHA |

Low-level primitives such as `whitelist.api._apply_plan()` remain internal implementation details and are not public mutation entrypoints. Compatibility APIs delegate into Lifecycle. The legacy build-only route does not publish active state while Lifecycle is ACTIVE.

## 4. Auto-update and exact Panel binding

A scheduled/manual source candidate contains:
- provider config;
- IPv4 and IPv6 RU-zone snapshots;
- generated Client Whitelist artifact;
- sidecar/provenance metadata;
- pinned clean DLC Git checkout;
- `candidate-manifest.json`.

Manifest v2 seals SHA-256 values for every payload file and a Panel binding.

For ACTIVE Lifecycle, the Panel binding is captured **before promotion** using a read-only preview against the candidate's temporary artifact/sidecar. It includes Lifecycle status and state-file SHA, active format scope, delivery fingerprint and Panel `plan_sha256`.

Before promotion, the read-only Panel plan is recomputed against the candidate and compared byte-for-byte at the metadata/fingerprint level. Under the ordered resource locks, the Lifecycle status and state-file fingerprint are checked again. After local promotion, the same binding is sent to the Lifecycle synchronization entrypoint, where the expected artifact SHA, sidecar SHA, plan SHA, delivery fingerprint and lifecycle-state SHA are revalidated before the first Panel mutation. The result is not marked COMMITTED unless the Panel result matches the sealed plan binding.

For OFF Lifecycle, the candidate seals OFF and the exact state observation; auto-update does not enable Client Whitelist as a side effect.

Local filesystem writes and the remote Panel API do not share a distributed transaction. The journal makes that boundary explicit:
- local promotion failure with proven rollback → `ROLLED_BACK`;
- local promotion committed, Panel known failure → `PANEL_SYNC_FAILED` / PARTIAL;
- ambiguous Panel outcome or lifecycle recovery state → `PANEL_RECOVERY_REQUIRED` / RECOVERY_REQUIRED;
- local rollback uncertainty or third-party mutation → `LOCAL_RECOVERY_REQUIRED` / RECOVERY_REQUIRED.

The recovery worker runs before another update, approval or rollback. It restores interrupted local promotions using before/after CAS evidence or retries exact Panel synchronization against the sealed candidate.

## 5. Lock graph

The Client Whitelist candidate layer defines a normalized absolute-path order: `ordered_lock_lease()` rejects duplicate or unsorted paths, validates private lock files, acquires in lexicographic order and releases in reverse. The WL source updater's managed set covers provider config, source overrides, IPv4/IPv6 zones, generated artifact, Client Whitelist Lifecycle state and old/new DLC checkout resources. The source updater state lock `auto-update.lock` is a separate outer lock.

For the ordinary forward path, `promote()` releases its managed-resource lease before `attach_template_sync()` enters the Panel Lifecycle dispatcher. That boundary is correct and must be preserved.

**New read-only finding — recovery path does not follow that boundary.** `recover_incomplete_promotions()` acquires `ordered_lock_lease(_managed_resource_lock_paths(...))`; this set includes `.client-whitelist-lifecycle.lock`. While still inside that lease, the recovery function calls `synchronize_active_client_templates()`. That calls `client_protection.sync_active_client_whitelist()`, which dispatches `routing.clientwhitelist.enable/apply`; the action calls the decorated `client_whitelist_lifecycle.enable_or_update()`, whose `_serialized_lifecycle` decorator opens and flocks the same `.client-whitelist-lifecycle.lock` again through a separate `open()`. On Linux, an independent open file description is a distinct flock owner, so the same thread can block waiting on its own still-held exclusive lock. This is a nested same-flock self-deadlock in recovery of `LOCAL_COMMITTED_PANEL_PENDING`, `PANEL_SYNC_FAILED` or `PANEL_RECOVERY_REQUIRED` journals. It also affects callers that invoke recovery while holding the source state lock: `run_update()`, `approve_pending()` and `rollback_latest()`.

The existing source-provider recovery fixture does not detect this: before the retry tests it patches `auto.ordered_lock_lease = lambda _paths: nullcontext()`. That bypasses the production lock while testing the journal state transition. The existing concurrency probe tests two explicit `state_lock()` users, not full source update/Ownership operations. The green WL CI therefore does not prove that the real recovery lock path is deadlock-free.

The earlier checkpoint statement that the recovery worker always releases the managed-resource lease before Panel synchronization was too broad. It is true for the normal forward promotion path; it is **not true for the journal recovery path** and is superseded by this finding.

Ownership uses another lock hierarchy:
- `SystemdUnitLifecycle._operation_lock()` takes `.routing-source-units.lock` in the Ownership ledger directory with non-blocking exclusive flock.
- `OwnershipLedgerStore._locked_directory()` takes the separate `.ledger.lock`; lifecycle transitions can acquire this under the systemd operation lock.
- The scheduled-run gate currently calls `verify_active()` before taking `auto-update.lock`; `verify_active()` releases the systemd operation lock on return.
- Neither Ownership lock is part of the WL `_managed_resource_lock_paths()` set.

Consequently, there is no combined lock graph or shared lease spanning Ownership verification/recovery and the WL source transaction. Do not solve this by simply nesting existing context managers. The semantic merge must define one explicit cross-subsystem acquisition order and avoid reacquiring an already-held flock via another file descriptor. Suitable designs include an explicit lock-lease/under-lock API or a deliberate release-and-revalidate boundary before Lifecycle Panel mutation; whichever design is selected must preserve the CAS and exact fingerprint checks.

Required lock/CAS rules after reconciliation:
- Re-read schedule enabled state after acquiring the updater admission lock; a scheduled invocation that only waited for the lock must not use a stale pre-lock `enabled=True`.
- Keep already-started transaction work distinguishable from queued/not-yet-admitted work. Timer disable can block new admission but must not cancel an in-flight transaction.
- Serialize ownership verification/recovery/configure with the admitted source transaction for the required lifetime, not only for a one-time preflight.
- Keep provider/artifact/provenance/lifecycle/checkout locks globally ordered; define how the Ownership operation and ledger locks participate without inversion.
- Never recursively open/flock the same lock while its exclusive lease is held. Recovery tests must exercise the real lock implementation with a subprocess timeout, not `nullcontext()`.
- Revalidate the source journal, candidate/backup identity and the Panel binding after every intentional lock-release boundary.

## 6. WL-04 registry and CLI

Registry: `lib/routing/client_whitelist_actions.py`.

| Action ID | Existing CLI alias | Operation |
|---|---|---|
| `routing.clientwhitelist.apply` | `client-update`, `routing.client_whitelist.update` | Preview/apply immutable generated candidate through Lifecycle |
| `routing.clientwhitelist.enable` | `client-enable`, active Response Rules apply, `install-enable`, public `whitelist.api.apply_client_whitelist()` | Bind exact artifact + provenance, managed-sidecar PRESENT/ABSENT, lifecycle state, Panel plan, delivery rules and format scope; then apply via Lifecycle |
| `routing.clientwhitelist.disable` | `client-disable` | Restore baseline through Lifecycle |
| `routing.clientwhitelist.reconcile` | `client-reconcile-state` | Reconcile only verified managed state |

The dispatcher validates preview ActionPlans (action ID, operation ID and digest) and requires the caller to submit the exact confirmed plan digest. Apply handlers return typed ActionResults tied to the same action and operation ID. The enable ActionPlan distinguishes the generated artifact's mandatory provenance manifest from the Sing-box managed ownership sidecar: the latter may be ABSENT on first enable, but its exact PRESENT/ABSENT state and SHA are bound into the plan and rechecked under the Lifecycle lock immediately before Panel PATCH.

The existing menu shell scripts and shared action-catalogue metadata were not edited because they are outside the allowed `lib/routing/**` and Client Whitelist test/doc scope. Their command names remain compatible; the CLI backend branches now dispatch through the routing registry.

The auto-update workflow is a programmatic Lifecycle orchestration, not a human menu action. It uses the same serialized Lifecycle and exact candidate plan contract through `client_protection.sync_active_client_whitelist`; it does not invent an operator confirmation for a scheduled task.

## 7. CI and test evidence

The evidence-level manifest and validator are aligned with the live integration contract:

- `tests/test-manifest.json` uses `local_fixture_and_fault_injection` for `routing-geoip-provider`.
- `tests/validate-test-manifest.py` retains a finite, closed `EVIDENCE_LEVELS` allowlist. The obsolete `local_filesystem_and_fault_injection` alias is not accepted.
- No manifest entries, validator conditions, shell-suite checks or tests were removed or weakened for this correction.

**Exact code/test HEAD:** `c6a9bf33d7f67ba4a83fa59dd67f6085ed0cb4eb`.

| Workflow | Run | Jobs | Result |
|---|---:|---|---|
| Candidate Push | `50074707017` | `154379170845` | SUCCESS |
| Candidate PR | `50074727177` | `154379240864` | SUCCESS |
| Shell Push | `50074706784` | Fast/static `154380022641`; Integration/filesystem `154380022058` | Both SUCCESS |
| Shell PR | `50074726741` | Fast/static `154379498668`; Integration/filesystem `154379499411` | Both SUCCESS |

The dedicated candidate workflow exercised the immutable candidate and transaction tests, routing protection manager, source-provider, domain-source and Whitelist API regressions, followed by `git diff --check`. The Fast/static suite includes `tests/client-protection.py`; the Integration/filesystem suite completed independently on the same HEAD.

The active Response Rules test uses a temporary dedicated Subscription Settings API token and a mock Panel transport. It exercises the real `routing.clientwhitelist.enable` dispatcher for preview and apply, checks READY, the exact template-plan and delivery fingerprints, identical ActionPlan/plan SHA across the dispatch boundary, and a verified ActionResult. A separate missing-token assertion confirms that the dedicated token requirement still fails closed.

A discovered contract mismatch is corrected in `lib/routing/client_whitelist_actions.py`: `preview_active_client_protection()` publishes the effective scope under `protection_scope.mode`; the action planner now reads that exact field and rejects an absent/empty scope. The manager fixture models the same field. The Extended+ explicit five-format path retains its explicit scope and delivery binding.

These workflow results apply to the exact code/test HEAD above. The subsequent documentation-only checkpoint commit is validated separately by its own final-HEAD workflows; no source or test behavior is changed by that documentation batch.


**Current exact-head evidence (2026-12-18):**
- WL code/test HEAD `219fd0831afbeaf77cd25fc7e03a406a8db0f567`: Push candidate `50075502469` SUCCESS; Push shell `50075502555` SUCCESS (Fast/static job `154381972328`, Integration/filesystem job `154381971582`); PR candidate `50075516274` SUCCESS; PR shell `50075516436` SUCCESS (Fast/static job `154382024975`, Integration/filesystem job `154382025687`).
- Ownership HEAD `e1c76d3971e952237676d6980b893cc24f9267d9`: Push shell `50310522751` SUCCESS (Integration/filesystem job `155187332390`, Fast/static job `155187333205`); PR shell `50310531789` SUCCESS (Fast/static job `155187360475`, Integration/filesystem job `155187361138`).
- The Ownership branch moved from `b9daa220...` to `e1c76d3...` by one documentation-only commit; its two shared-file blob SHAs did not change.
- All these runs validate their respective current branch HEADs only. None is joint Ownership + WL evidence on one HEAD, and the Ownership runs do not include the future merge of its four-behind integration base.

## 8. Ownership integration status

Current Ownership PR #35:
- Branch: `feature/ownership-provenance-lifecycle`.
- Current HEAD: `e1c76d3971e952237676d6980b893cc24f9267d9`.
- State: OPEN, Ready for review, mergeable=true, not merged.
- Base recorded by PR: `762ad4eff77e848574586807f0e0071542355ddf`.
- Current integration: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Compare: 113 ahead / 4 behind; merge-base `0d428205b37b871e3d1f9123e79a1e9f105a2596`.

The PR #35 review thread query returned three inline threads, all RESOLVED (one is outdated); there are no unresolved inline findings. Review submissions are COMMENTED rather than an approval. PR #36 has no current inline review threads or review submissions. Review state must be refreshed after the future synchronization merge.

Ownership CI on exact HEAD `e1c76d3...` is green:
- Push `50310522751`: Fast/static `155187333205` SUCCESS; Integration/filesystem `155187332390` SUCCESS.
- PR `50310531789`: Fast/static `155187360475` SUCCESS; Integration/filesystem `155187361138` SUCCESS.

The exact overlap between PR #35 and PR #36 remains:
- `lib/routing/source_auto_update.py`;
- `tests/source-provider.py`.

PR #36 must retain the complete WL immutable candidate, provenance, Panel binding, promotion journal, rollback and recovery behavior. PR #35 must retain its systemd Ownership creation/read-back, ledger, ACTIVE verification, explicit adoption/recovery, compensation and ACTIVE menu restrictions. Neither complete file is an acceptable merge winner.

**Required sequence (not executed in this audit):**
1. Merge current integration `0ab33db...` into Ownership branch `feature/ownership-provenance-lifecycle` using an ordinary Git merge. Do not rebase or force-push. Resolve every conflict semantically, including the shared files if present.
2. Run Fast/static and Integration/filesystem Push/PR on the new exact Ownership HEAD; refresh review threads and obtain the required review approval.
3. Only after Ownership acceptance, merge PR #35 into integration.
4. Merge the resulting new integration HEAD into WL branch with an ordinary merge. Do not change PR #36 base.
5. Semantically reconcile the two shared files, add the joint tests in Section 10, and run Candidate Push/PR plus Fast/static and Integration/filesystem Push/PR on one exact final HEAD.
6. Keep PR #36 Draft/unmerged until all joint acceptance tests pass.

No post-PR-#35 synchronization or semantic merge was attempted. No source updater, provider test, Ownership schema/lifecycle file, PR base, branch history or production state was changed in this audit.

## 9. Scope, risks and production boundary

Remaining non-code acceptance:
- live compatibility with a deployed Remnawave version and disposable Panel API acceptance;
- a real server/VPS test of remote API ambiguity recovery;
- operator review of the documented distinction between PARTIAL and RECOVERY_REQUIRED.

No production Panel/VPS, live API token, live subscription template, server firewall or production Client Whitelist state was changed. All API interactions in this task are mock-backed CI/test invocations or read-only code inspection.

The branch is not merged. PR #36 remains Draft and targets `feature/mtproxyl-haproxy-nginx-inspector`. PR #33 and `feature/client-whitelist-all-input-plan` remain untouched. Do not merge until PR #35 is merged, both overlapping source-update files are reconciled, joint Ownership/Client Whitelist tests pass, and the full CI is green.


## 10. Read-only semantic compatibility audit — 2026-12-18

### 10.1 Audited refs and blob identities

| Item | Exact ref / blob SHA |
|---|---|
| WL source/test baseline (unchanged by this audit) | `219fd0831afbeaf77cd25fc7e03a406a8db0f567` |
| Ownership PR #35 HEAD | `e1c76d3971e952237676d6980b893cc24f9267d9` |
| Current integration HEAD | `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` |
| WL `lib/routing/source_auto_update.py` | `93bda632c6fead7ca5971e81570e8d62e8d623de` |
| Ownership `lib/routing/source_auto_update.py` | `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e` |
| Integration `lib/routing/source_auto_update.py` | `4b33937f864228690386a31afebf3da414661c1b` |
| WL `tests/source-provider.py` | `1d96793ad52bc0d94ef76127a988bfad06dd52b5` |
| Ownership `tests/source-provider.py` | `a1c8b863d51cde828cf24f3cb36406e95daa7da7` |
| Integration `tests/source-provider.py` | `f2295eddc245fd6996f894cbba425dbe197620e7` |

The PR changed-file intersection is exactly the two shared files above. Current Ownership HEAD `e1c76d3...` is one commit ahead of `b9daa220...`, but those two shared-file blobs are unchanged; the extra commit changes only documentation. Function maps below were therefore verified against the exact current Ownership HEAD.

### 10.2 Shared file A — `lib/routing/source_auto_update.py`

**Ownership-owned behavior to preserve:**
- `_systemd_unit_specs()`: exact service/timer names, `ExecStart`, `OnCalendar`, timer-to-service binding and unit content.
- `_systemd_lifecycle()`: Ownership store/lifecycle factory.
- `_require_typed_tty_confirmation()`: root + controlling TTY + exact typed confirmation.
- `initialize_ownership_ledger()`, `adopt_existing_units()`, `recover_existing_units()`: explicit ledger initialization, adoption and recovery; discovery must not imply adoption.
- `configure()`: persist disabled admission state, use Ownership lifecycle for unit activate/disable, preserve compensation and read-back; reject unsupported cadence changes for owned units.
- `run_update(scheduled=True)`: require active systemd ownership verification before scheduled source work.
- CLI parser/main branches for initialize/adopt/recover and configure must survive.
- Dependencies: `lib/ownership/schema.py`, `lib/ownership/store.py`, `lib/ownership/systemd_lifecycle.py`, current menu and its PTY regression.

**Client Whitelist-owned behavior to preserve:**
- `_managed_resource_lock_paths()` and its exact per-resource lock names.
- `UpdateRecoveryRequired` / `UpdatePartialRequired`.
- `_preview_source_candidate_panel()`, `_verify_source_candidate_panel_binding()`, `_verify_lifecycle_binding_under_resource_locks()`.
- `_seal_candidate_bundle()` / `_read_candidate_bundle()`: five payload hashes, clean pinned checkout, Panel binding and canonical bundle SHA.
- `_promote_under_resource_locks()`, `promote()`: exact candidate byte publication, provider/checkout identity, durable schema-v5 journal, per-target read-back and CAS compensation.
- `_mark_promotion_panel_result()`, `recover_incomplete_promotions()`, `synchronize_active_client_templates()`, `attach_template_sync()`: Panel result classification, exact artifact/sidecar/plan/delivery/lifecycle binding and restart recovery.
- WL's full `run_update()`, `rollback_backup()`, `rollback_latest()`, `approve_pending()`, result/CLI exit-code semantics and report handling.
- Dependencies: `routing.client_whitelist_candidate`, `routing.client_whitelist_actions`, `routing.client_whitelist_lifecycle`, `routing.client_protection`, source provider/config/manifest code.

**Function collisions / semantic merge points:**
- imports and constants;
- `configure()` — older unmanaged systemd writer in WL versus Ownership-aware Lifecycle orchestrator;
- `state_lock()` and `run_update()` — source transaction serialization versus Ownership admission;
- `promote()` and `synchronize_active_client_templates()` — older basic source promotion versus sealed bundle and exact Panel binding;
- `attach_template_sync()`, `rollback_backup()`, `rollback_latest()`, `approve_pending()`, `main()` — Ownership command surface must coexist with WL recovery/journal behavior.

**Order of semantic assembly:**
1. Use the WL source pipeline as the preservation baseline for all candidate, publication, Panel and recovery functions.
2. Port Ownership imports, unit-spec/factory/confirmation/ledger/adopt/recover helpers and the exact ACTIVE menu command contract.
3. Replace only the old `configure()` semantics with the Ownership-aware lifecycle, retaining fail-closed config and verified compensation.
4. Rework scheduled `run_update()` as one admission/transaction coordinator: obtain a well-defined updater admission lock, then read the current config; distinguish a transaction that has entered from an invocation merely waiting; verify Ownership while holding the intended operation lease; keep verification/recovery from racing the admitted update; invoke WL recovery/promotion without recursively acquiring an already-held flock.
5. Preserve every WL journal and Panel binding field and all CLI exit codes.
6. Reconcile `main()` command routing only after both command sets are listed; do not drop `initialize-ownership-ledger`, `adopt-existing-units`, `recover-existing-units`, or any WL action.

**Specific contradictions to resolve before coding:**
- Ownership currently reads `enabled` before taking `auto-update.lock` and verifies ACTIVE before that lock; a queued invocation can therefore carry stale `enabled=True` across timer disable, and the Ownership operation lock is released before source update begins.
- The Ownership operation lock is not present in the WL ordered resource set; the ledger lock is a second nested lock owned by `OwnershipLedgerStore`.
- WL journal recovery currently holds the lifecycle lock inside its ordered lease and dispatches a Lifecycle operation which reacquires that same lock. This must be fixed without weakening the Lifecycle serializer or candidate CAS.

### 10.3 Shared file B — `tests/source-provider.py`

The WL version is 1,545 lines and contains the expanded source-provider transaction and WL source-update regressions. The Ownership version is 974 lines and is based on the older test body. Its additions are:
- `SystemdLifecycleError` import;
- Ownership-aware `TemporaryDirectory(dir=OWNERSHIP_TEST_ROOT)` setup with root-owned private state fixture;
- richer mocked systemctl state/read-back fixture;
- fail-closed `configure(True, "weekly")` test for uncertain enable result and compensation.

Do not replace the WL test file with the shorter Ownership version. Preserve the full WL suite and transplant/adapt the Ownership fixture. Keep `tests/ownership-schema.py` and `tests/ownership-store.py` as separate independent suites; the latter owns the deep SystemdUnitLifecycle create/read-back, drift, compensation, crash and recovery tests. Keep `tests/routing-source-updates-menu.py` and its ACTIVE read-only schedule restrictions.

**Existing test gaps discovered:**
- WL's concurrent lock test acquires `state_lock()` directly in worker threads; it does not run two full `run_update()` calls.
- WL's Panel recovery fixture replaces `auto.ordered_lock_lease` with `nullcontext()`, so it cannot detect the nested same-flock deadlock described above.
- Ownership unit tests prove `verify_active()` rejects missing/non-ACTIVE/drifted resources, but `tests/source-provider.py` does not exercise `source_auto_update.run_update(scheduled=True)` with that verifier wired in. The scheduled integration gate has no end-to-end source-provider regression yet.
- Recovery fixtures store `candidate_bundle_sha256`, but do not assert that recovery revalidates the backup `candidate-manifest.json` canonical bundle digest against the journal and all sealed payload identities.

### 10.4 Cross-subsystem contract and nine required joint tests

| # | Test | Required assertions |
|---|---|---|
| 1 | ACTIVE Ownership admission | `run_update(scheduled=True)` rejects missing ledger, missing service/timer records, PLANNED, RECOVERY_REQUIRED, non-ACTIVE timer or failed live read-back before source download, candidate publication, promotion or Panel call. |
| 2 | Ownership drift before mutation | Inject service/timer fragment, drop-in, unit identity or ledger drift after initial observation but before promotion; update must stop before any source target write or Panel mutation and persist/retain Recovery Required. |
| 3 | Timer disable with in-flight transaction | A has entered its transaction; B is waiting for updater admission. Disable writes the disabled guard; A may finish its already-admitted transaction; B re-reads config after admission and returns SKIPPED_DISABLED without downloading, promoting or calling Panel. |
| 4 | Update versus Ownership verification/recovery | Concurrent configure-disable, Ownership recover/adopt and scheduled update serialize according to the agreed lease lifetime. No operation observes a half-transition or changes unit/ledger evidence during the admitted update. Busy/failure paths must not publish a false ACTIVE config. |
| 5 | Deterministic combined lock ordering | All participants use the documented global order; permutations of requested resources produce the same order; duplicate lock identities are rejected; concurrent reverse-entry probes complete without deadlock. |
| 6 | No nested same-flock deadlock | Run the real schema-v5 Panel recovery path in a subprocess with real `ordered_lock_lease` and a mock Panel transport. Exercise `run_update`, `approve_pending` and `rollback_latest` recovery callers. Complete within a bounded timeout; no `nullcontext()` substitution. |
| 7 | Uncertain Panel response | Simulate a lost/ambiguous response after remote apply; journal remains `PANEL_RECOVERY_REQUIRED`, never COMMITTED, and next scheduled/automatic update cannot overwrite the unresolved generation. |
| 8 | Same sealed bundle identity | Recovery re-reads backup `candidate-manifest.json`, recomputes canonical `bundle_sha256`, compares it with journal `candidate_bundle_sha256`, verifies every payload fingerprint against `promoted_sha256`/active targets and retries the same artifact, sidecar and Panel binding. Any mismatch fails closed before Panel call. |
| 9 | Recovery cannot bypass Ownership gate | A scheduled invocation with pending local/Panel recovery still verifies ACTIVE Ownership before calling recovery or mutating state. Missing/drifted ownership blocks scheduled recovery. Manual TTY-confirmed rollback/approval must remain a separately documented operator path, not an implicit scheduled bypass. |

No one of these nine tests is currently proven as a combined suite on one HEAD. WL currently covers parts of #7 and the file-level inputs of #8, but the recovery-lock bypass and missing full-bundle revalidation mean those are partial until the real recovery path is corrected and tested. Ownership covers unit-level ACTIVE verification and drift, but not the scheduled updater call path.

### 10.5 Current compatibility assessment

- WL candidate/provenance/Panel plan/delivery/Lifecycle binding: implemented and green on the recorded WL HEAD.
- Ownership systemd creation/read-back/adoption/recovery/ACTIVE verification: implemented and green on the recorded Ownership HEAD.
- Scheduled Ownership gate timing and lock lifetime: NOT ACCEPTED; stale-config/race window remains.
- Combined source updater/Ownership lock ordering: NOT ACCEPTED; no global graph.
- WL recovery no-nested-flock requirement: BLOCKED by the same-lock reacquisition in the recovery call path.
- Full immutable bundle identity during recovery: PARTIAL; journal stores bundle SHA and manifest, but retry does not recompute/check the whole bundle digest.
- Panel uncertain outcome: state transition exists, but actual lock-safe recovery path is not accepted.
- Ownership + WL integration: NOT INTEGRATED. Separate branch CI is not evidence of joint acceptance.

This section is an exact read-only audit snapshot, not an implementation claim. No source code, shared test file, Ownership lifecycle file, PR base, branch history or production resource was modified.


## 11. Live reference refresh — 2026-12-19

This append-only refresh records a new live check of the branch tips, PR review state and existing exact-head CI evidence. It does not replace the 2026-12-18 semantic audit or erase its historical findings.

### 11.1 Exact branch tips and source/test identity

| Item | Verified value |
|---|---|
| WL branch tip before this refresh | `e5330d65e59bb0915ee46bd4cd4043bb5a964777` |
| WL source/test baseline | `219fd0831afbeaf77cd25fc7e03a406a8db0f567` |
| Ownership branch tip | `e1c76d3971e952237676d6980b893cc24f9267d9` |
| User-supplied earlier Ownership ref (superseded) | `b9daa2200de627156c88521b6cf329cbd4706f60` |
| Integration branch tip | `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` |
| Checkpoint blob before this refresh | `b9aa287cd13bb1f6bf756cd25e8f2e32f8ea18ed` |

Live compare results:
- WL branch versus the source/test baseline: 3 commits ahead, 0 behind (two prior documentation commits plus the 2026-12-19 live-reference refresh commit). The only changed path is this checkpoint document. The two commits are documentation-only; the Client Whitelist source and test blobs remain unchanged.
- Ownership branch versus the earlier supplied `b9daa220...` ref: 1 commit ahead, 0 behind. The only changed paths are three documentation files; `lib/routing/source_auto_update.py` and `tests/source-provider.py` remain byte-identical to their audited Ownership blobs.
- Integration branch resolves exactly to `0ab33db0...`.

The current shared-file identities remain those recorded in Section 10.1:
- WL source updater: `93bda632c6fead7ca5971e81570e8d62e8d623de`; Ownership source updater: `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e`; Integration source updater: `4b33937f864228690386a31afebf3da414661c1b`.
- WL provider tests: `1d96793ad52bc0d94ef76127a988bfad06dd52b5`; Ownership provider tests: `a1c8b863d51cde828cf24f3cb36406e95daa7da7`; Integration provider tests: `f2295eddc245fd6996f894cbba425dbe197620e7`.

### 11.2 PR and review state

- PR #35 is OPEN and not a draft. It is not merged. Its current branch tip is `e1c76d3...`.
- PR #36 is OPEN and remains Draft. It is not merged. Its current branch tip at the 2026-12-19 live check is `2c18f0e3afb7068fbff8aeaea0fdc3b54e6990d5`.
- PR #35 has 3 inline review threads: all 3 are RESOLVED, including 1 outdated thread; 0 unresolved. The 5 recorded review submissions are COMMENTED; no APPROVED review submission is present.
- PR #36 has 0 inline review threads and 0 review submissions.
- These review counts are a snapshot. Re-check them after the Ownership synchronization merge; a resolved thread set does not substitute for an approval of the synchronized HEAD.

### 11.3 Branch divergence and merge sequence

- Ownership versus current Integration: 113 commits ahead / 4 behind; merge-base `0d428205b37b871e3d1f9123e79a1e9f105a2596`.
- WL versus current Integration: 214 commits ahead / 0 behind; merge-base `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.

The required order is unchanged:
1. Merge current Integration into the Ownership branch using an ordinary merge (never rebase or force-push); resolve conflicts semantically.
2. Run Fast/static and Integration/filesystem Push and PR CI on that exact synchronized Ownership HEAD; refresh review and obtain the required approval.
3. Only then accept PR #35 into Integration.
4. Merge the resulting Integration HEAD into the WL branch using an ordinary merge, without changing PR #36's base.
5. Semantically reconcile the two shared files, implement and pass all nine joint tests in Section 10.4, and run Candidate Push/PR plus Fast/static and Integration/filesystem Push/PR on one exact merged HEAD.
6. Keep PR #36 Draft and unmerged until joint acceptance is complete.

### 11.4 Exact-head CI snapshot before this documentation refresh

WL branch tip `e5330d65...` was green on all four workflow runs:
- Candidate Push `50315498481`, job `155204393055`: SUCCESS.
- Candidate PR `50315510956`, job `155204437461`: SUCCESS.
- Shell Push `50315498442`: Fast/static job `155204393519` SUCCESS; Integration/filesystem job `155204394048` SUCCESS.
- Shell PR `50315510998`: Fast/static job `155204438538` SUCCESS; Integration/filesystem job `155204437934` SUCCESS.

Ownership branch tip `e1c76d3971e952237676d6980b893cc24f9267d9` was green on its standalone Push run `50310522751` (Fast/static `155187333205`; Integration/filesystem `155187332390`) and PR run `50310531789` (Fast/static `155187360475`; Integration/filesystem `155187361138`).

These are separate-branch results, not joint acceptance evidence. The checkpoint-only commit created by this 2026-12-19 refresh has exact-head CI evidence recorded in Section 12.4.

### 11.5 Compatibility disposition

No change to the Section 10 compatibility assessment: WL candidate/provenance/Panel binding and Ownership lifecycle are independently implemented, but they are NOT integrated. The scheduled-gate timing/lock lifetime, common lock graph, nested same-flock recovery, and full sealed-bundle revalidation findings remain open. No joint tests have been executed on a single merged HEAD.

This refresh changed only this checkpoint document. It did not modify shared source or test files, Ownership lifecycle code, test manifests, PR bases, branch history, production Panel/VPS state or deployment state. No PR was merged, no rebase or force-push was performed.


## 12. Ownership integration blocker remediation gate — 2026-12-19

### 12.1 Live refs, comparison and shared-file boundary

| Ref | Exact value |
|---|---|
| WL branch HEAD at task start | `2c18f0e3afb7068fbff8aeaea0fdc3b54e6990d5` |
| WL code/test baseline | `219fd0831afbeaf77cd25fc7e03a406a8db0f567` |
| Ownership PR #35 HEAD | `e1c76d3971e952237676d6980b893cc24f9267d9` |
| Integration HEAD | `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` |
| WL branch current merge-base with Integration | `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` |
| Ownership branch merge-base with Integration | `0d428205b37b871e3d1f9123e79a1e9f105a2596` |

Live compare: WL is 214 commits ahead / 0 behind Integration. The prior 213-ahead value is superseded. Ownership is 113 ahead / 4 behind Integration. PR #35 remains OPEN/unmerged and PR #36 remains OPEN/Draft/unmerged. The WL branch is already synchronized to current Integration; the Ownership PR is not. Therefore the required post-Ownership Integration SHA does not yet exist.

Shared blob SHAs (unchanged; no shared file edited in this task):
- `lib/routing/source_auto_update.py`: WL `93bda632c6fead7ca5971e81570e8d62e8d623de`; Ownership `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e`; Integration `4b33937f864228690386a31afebf3da414661c1b`.
- `tests/source-provider.py`: WL `1d96793ad52bc0d94ef76127a988bfad06dd52b5`; Ownership `a1c8b863d51cde828cf24f3cb36406e95daa7da7`; Integration `f2295eddc245fd6996f894cbba425dbe197620e7`.

The WL branch differs from code/test baseline `219fd083...` only in this checkpoint document (documentation-only commits). The Ownership ref `e1c76d3...` differs from the earlier `b9daa220...` only in documentation; its two shared-file blob identities are unchanged.

### 12.2 Implementation status — blockers are not fixed

The three compatibility blockers remain **BLOCKED / NOT IMPLEMENTED** because the required Ownership integration baseline is unavailable and the task explicitly prohibits editing shared implementation files before PR #35 is merged into Integration.

A. Scheduled admission and lease lifetime — NOT IMPLEMENTED. Required future design: take one documented updater admission lease before reading enabled/config; after waiting, re-read config and verify Ownership; distinguish already-admitted work from queued invocations; ensure disable/recovery/adoption cannot mutate Ownership evidence during the admitted transaction. Gate before download, candidate generation/publication, promotion, Panel and any automatic recovery mutation. No source-level claim of correctness is made yet.

B. Nested same-flock recovery — NOT IMPLEMENTED. The WL recovery path must not hold the Lifecycle flock and call a dispatcher which reacquires it. The future solution must provide explicit, auditable lock ownership (e.g. internal already-locked lifecycle execution reachable only with a validated lease token) or an explicit release/revalidate boundary. Keep Lifecycle serialization and all CAS checks. Never replace the real lock with `nullcontext()`. Bounded subprocess coverage is required.

C. Sealed bundle retry validation — NOT IMPLEMENTED. Before another Panel call, recovery must re-read the original backup `candidate-manifest.json`, recompute canonical `bundle_sha256`, compare journal identity, validate every payload against `promoted_sha256` and active targets, and verify exact artifact, sidecar and original Panel plan binding. A different rebuilt candidate must not be passed off as the same retry.

No competing implementation of either shared file was created. Common CI runners and `tests/test-manifest.json` were not changed.

### 12.3 Nine joint tests — current PASS/FAIL status

All nine are **NOT RUN / BLOCKED**, not PASS. They may only be implemented and executed after PR #35 has been accepted into Integration and the new Integration SHA has been merged into this WL branch.

| # | Acceptance test | Status |
|---|---|---|
| 1 | Missing ledger/units, PLANNED, RECOVERY_REQUIRED, inactive timer and drift block scheduled work before source/Panel mutation | BLOCKED — NOT RUN |
| 2 | Queued invocation cannot use stale `enabled=True` after timer Disable | BLOCKED — NOT RUN |
| 3 | Disable and scheduled update serialize without an unverified state transition | BLOCKED — NOT RUN |
| 4 | Ownership verification/recovery and scheduled update cannot observe/create a half-transition | BLOCKED — NOT RUN |
| 5 | Combined lock order is deterministic; reverse-entry probes do not deadlock | BLOCKED — NOT RUN |
| 6 | Real recovery call paths (`run_update`, `approve_pending`, `rollback_latest`) do not reacquire held flock; subprocess timeout | BLOCKED — NOT RUN |
| 7 | Ambiguous/lost Panel response remains `PANEL_RECOVERY_REQUIRED`, never COMMITTED | BLOCKED — NOT RUN |
| 8 | Retry validates and reuses the same sealed bundle, artifact, sidecar and Panel binding | BLOCKED — NOT RUN |
| 9 | Scheduled recovery cannot bypass ACTIVE gate; manual TTY path remains separate | BLOCKED — NOT RUN |

Standalone WL and Ownership suites do not count as joint tests. The nine-test acceptance gate remains closed.

### 12.4 Exact-head CI — WL HEAD `2c18f0e3...`

All six jobs have now completed SUCCESS on exact HEAD `2c18f0e3afb7068fbff8aeaea0fdc3b54e6990d5`:

| Event/workflow | Run ID | Job ID | Result |
|---|---:|---:|---|
| Push shell / Fast-static | `50432340282` | `155608657892` | SUCCESS |
| Push shell / Integration-filesystem | `50432340282` | `155608657463` | SUCCESS |
| Push candidate | `50432340312` | `155608657418` | SUCCESS |
| PR candidate | `50432346026` | `155608675433` | SUCCESS |
| PR shell / Integration-filesystem | `50432346169` | `155608675851` | SUCCESS |
| PR shell / Fast-static | `50432346169` | `155608676096` | SUCCESS |

This confirms the current WL baseline and documentation state. It is not cross-subsystem acceptance evidence: no Ownership code has been merged into this HEAD and none of the nine joint tests ran.

### 12.5 Review state and PR metadata

- PR #36: OPEN, Draft, unmerged; head `2c18f0e3...`; base remains `feature/mtproxyl-haproxy-nginx-inspector` at `0ab33db...`. There are 0 inline threads and 0 review submissions.
- PR #35: OPEN, Ready for review, unmerged; head `e1c76d3...`; base recorded as `feature/mtproxyl-haproxy-nginx-inspector` at `762ad4e...`. Its branch is still 4 commits behind current Integration.
- The current PR #36 description is stale and must be replaced with current source/test baseline and exact-head CI evidence. Its update is a metadata-only operation and does not change the PR base or Draft state.

### 12.6 Required next sequence

1. Ownership owner synchronizes PR #35 with current Integration using an ordinary merge, resolves its shared-file semantics and runs all required checks/review on the new exact Ownership HEAD.
2. PR #35 is accepted into Integration; record the resulting new Integration SHA.
3. Merge that Integration SHA into the WL branch using an ordinary merge. Do not rebase or force-push.
4. Only then semantically reconcile `source_auto_update.py` and `tests/source-provider.py`; preserve WL source transaction/Panel bundle logic and Ownership lifecycle/ACTIVE gate. Preserve both full test suites. Update common CI runners only with explicit joint review. No test-manifest change unless a verified manifest requirement demands it.
5. Implement the three blocker fixes, the agreed global lock order and all nine tests using real lifecycle/lock paths.
6. Run Candidate Push/PR and Fast/static + Integration/filesystem Push/PR on the same exact merged HEAD; inspect reviews and keep PR #36 Draft until all nine tests PASS.

This section records a gated plan, not completed implementation. No shared source/test/CI file, test manifest, Ownership lifecycle file, Restore code, PR base, merge state, branch history or production state was changed in this task.


## 13. Follow-up verification — PR metadata refresh, 2026-12-19

This section supersedes the earlier snapshot where the branch was recorded as 214 commits ahead. The PR #36 description update did not change branch contents.

- PR #36 exact HEAD: `d4d552cc072609a99888846c325627446662a98e`.
- WL source/test baseline: `219fd0831afbeaf77cd25fc7e03a406a8db0f567`.
- Current Integration: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Live compare: **215 ahead / 0 behind**, merge-base `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Versus source/test baseline: 4 commits ahead / 0 behind; changed path remains only `docs/07_repository_audit/CLIENT_WHITELIST_REFACTORING_CHECKPOINT.md`.
- Shared blobs are unchanged: WL source `93bda632c6fead7ca5971e81570e8d62e8d623de`, WL tests `1d96793ad52bc0d94ef76127a988bfad06dd52b5`; Ownership source `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e`, Ownership tests `a1c8b863d51cde828cf24f3cb36406e95daa7da7`; Integration source `4b33937f864228690386a31afebf3da414661c1b`, Integration tests `f2295eddc245fd6996f894cbba425dbe197620e7`.

PR #36 description has been refreshed to remove the obsolete `a3d00779` head and the historical test-manifest failure as current status. It now records current refs, baseline, 215/0 compare, exact six-job CI for the preceding code-equivalent HEAD, current validation caveat, all three open compatibility blockers and nine joint tests. PR #36 remains OPEN / Draft / unmerged, and its base remains `feature/mtproxyl-haproxy-nginx-inspector` at `0ab33db...`. There are still 0 inline review threads and 0 review submissions.

### Exact-head CI for `d4d552cc...`

- Candidate Push run `50439973454`, job `155633633160`: SUCCESS.
- Candidate PR run `50439977249`, job `155633645244`: SUCCESS.
- Shell Push run `50439973412`: Fast/static `155633633093` and Integration/filesystem `155633632889` were still in progress at the last status query.
- Shell PR run `50439977259`: Integration/filesystem `155633645444` and Fast/static `155633645761` were still in progress at the last status query.

The six-job full-green result on `2c18f0e...` remains recorded in Section 12.4. It is not a substitute for completion of the newer exact-head shell jobs. All three blocker fixes and all nine joint tests remain NOT IMPLEMENTED / BLOCKED because PR #35 has not been merged into Integration.

No source, test, shared CI, manifest, Ownership lifecycle, Restore, production, branch-base or merge-state changes were made by this metadata refresh.


## 14. Live head refresh after PR body update — 2026-12-19

This append-only note corrects Section 13's now superseded pre-update snapshot. Updating PR metadata does not change git contents, but the latest document commit is the current branch tip.

- Exact WL / PR #36 HEAD: `1408bf415244caf7256a809e2f61edd27e0b25f0`.
- WL code/test baseline: `219fd0831afbeaf77cd25fc7e03a406a8db0f567`.
- Integration HEAD and WL merge-base: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Live compare: **216 ahead / 0 behind**, merge-base `0ab33db...`.
- Compared with source/test baseline, 5 documentation-only commits ahead / 0 behind; the only changed path is this checkpoint file.
- PR #36 is OPEN / Draft / unmerged; base unchanged at `feature/mtproxyl-haproxy-nginx-inspector`.
- PR description was updated to remove the obsolete `a3d00779` reference and stale manifest-failure-as-current wording. It records `d4d552cc...` as the HEAD at description-update time. A subsequent checkpoint-only commit moved the branch tip to `1408bf...`; no source/test file changed.
- PR #36 has 0 inline review threads and 0 review submissions.

Shared blobs remain unchanged:
- Source updater WL `93bda632c6fead7ca5971e81570e8d62e8d623de`, Ownership `8a73d069859f4dd256f4b723c39f09bcc1b5cb3e`, Integration `4b33937f864228690386a31afebf3da414661c1b`.
- Provider tests WL `1d96793ad52bc0d94ef76127a988bfad06dd52b5`, Ownership `a1c8b863d51cde828cf24f3cb36406e95daa7da7`, Integration `f2295eddc245fd6996f894cbba425dbe197620e7`.

Exact-head CI for `d4d552cc...` at the last query:
- Candidate Push `50439973454` and Candidate PR `50439977249`: SUCCESS.
- Shell Push `50439973412` and Shell PR `50439977259`: still in progress at last query.

Fresh workflows have started for current `1408bf...`:
- Push shell `50440080945`: pending; Push candidate `50440081004`: in progress.
- PR shell `50440084624`: pending; PR candidate `50440084631`: queued.

Ownership remains 113 ahead / 4 behind Integration at HEAD `e1c76d3...`; PR #35 is still unmerged. The three implementation blockers remain NOT IMPLEMENTED and all nine joint acceptance tests remain BLOCKED / NOT RUN. No source, test, shared CI, manifest, Ownership lifecycle, Restore, production, PR base or merge state was changed in this refresh.


## 15. CI status refresh — current branch `bb903bc714d1a85215845ebd6a5fa6bb7a14012c`

Exact-head workflow status at this query:
- Candidate Push `50440124478`, job `155634129547`: SUCCESS.
- Candidate PR `50440129574`, job `155634147671`: SUCCESS.
- Shell Push `50440124509`: Fast/static `155634182347` and Integration/filesystem `155634182473` were still in progress.
- Shell PR `50440129558`: Fast/static `155634166229` and Integration/filesystem `155634166396` were still in progress.

The PR description was updated to refer to `bb903bc...` and current live compare. PR #36 remains OPEN / Draft / unmerged; base unchanged. Live compare is `217 ahead / 0 behind`, merge-base `0ab33db...`. All three implementation blockers remain NOT IMPLEMENTED; all nine joint acceptance tests remain BLOCKED / NOT RUN because PR #35 is still not integrated. No code or test files changed.


## 16. Live verification after PR description correction — 2026-12-19

- Current PR #36 HEAD: `4b799a3486602be31f5363d5db7a7d31854a36c5`.
- Integration HEAD / merge-base: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- Live compare: **218 ahead / 0 behind**.
- The PR description has been refreshed to remove the obsolete `a3d00779` reference and the stale manifest failure report. It now states the three open blockers, nine blocked joint tests, current branch refs, shared blobs and exact CI caveats.
- PR #36 remains OPEN / Draft / unmerged, base unchanged. Review threads: 0; review submissions: 0.

### Exact-head CI status `4b799a34...`
- Candidate Push `50440198426`, job `155634373733`: SUCCESS.
- Candidate PR `50440202219`, job `155634385804`: SUCCESS.
- Shell Push `50440198419`: workflow pending; no job result returned at last query.
- Shell PR `50440202238`: Fast/static `155634611255` queued; Integration/filesystem `155634611442` queued.

Previous documentation-only HEAD `bb903bc...`:
- Candidate Push `50440124478` / job `155634129547`: SUCCESS.
- Candidate PR `50440129574` / job `155634147671`: SUCCESS.
- Shell PR `50440129558`: Fast/static `155634166229` and Integration/filesystem `155634166396` SUCCESS.
- Shell Push `50440124509`: Fast/static `155634182347` SUCCESS; Integration/filesystem `155634182473` was still running at last query.

The three code blockers remain NOT IMPLEMENTED and all nine joint tests remain BLOCKED / NOT RUN because PR #35 remains unmerged. Shared source/test/CI files and manifest were not changed.


## 17. Final exact-head CI and ref status — 2026-12-19

- Current PR #36 / WL HEAD: `1caee7fbc6d5961d6a9261deb1df07666c2d9aa8`.
- Integration / merge-base: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.
- WL compare: **219 ahead / 0 behind**. Relative to code/test baseline `219fd083...`, the changed path remains only this checkpoint.
- PR #36 remains OPEN / Draft / unmerged; base unchanged. Reviews remain 0 inline threads / 0 submissions.
- PR #35 remains OPEN/unmerged at `e1c76d3...`, 113 ahead / 4 behind Integration.

Exact-head CI for `1caee7f...`:
- Candidate Push run `50440299584`, job `155634706586`: SUCCESS.
- Candidate PR run `50440306860`, job `155634728441`: SUCCESS.
- Shell Push run `50440299576`: PENDING at last query; no job rows returned.
- Shell PR run `50440306875`: PENDING at last query; no job rows returned.

No code/test changes occurred. Three integration blockers remain NOT IMPLEMENTED; all nine joint acceptance tests remain BLOCKED / NOT RUN pending Ownership integration. This is not a joint acceptance result.


## 18. Ownership + Client Whitelist reconciled candidate — exact-head acceptance (2026-12-20)

This section supersedes the earlier "blocked / not implemented" status only for the separate reconciliation candidate below. Sections 12–17 remain historical records of the original PR #36 branch before Ownership integration was available; their original refs and CI results are not rewritten.

### 18.1 Exact refs and PR state

| Ref | Exact value |
|---|---|
| Repository | brusvv/server-deployment |
| Reconciliation branch | integration/workstreams-candidate-wl-reconciled |
| Reconciliation HEAD | 7214a29851d7357bafd8174a43ef9a9cb60c227f |
| Base branch | integration/workstreams-candidate |
| Base SHA | 849ced0305e58915f815213e5332c9dd4bb47e04 |
| Draft PR | #39 — [candidate] Reconcile Ownership + Client Whitelist |
| PR #39 state | OPEN / Draft / unmerged; last GitHub read: mergeable=true |
| Original Ownership PR #35 | unchanged; OPEN / unmerged |
| Original Client Whitelist PR #36 | unchanged; OPEN / Draft / unmerged |
| Earlier conflicted candidate PR #38 | unchanged; OPEN / unmerged |

PR #39 is a manually reconciled candidate branch, not a merge of PR #36. The base candidate already contains the Ownership integration candidate; source PR #35 itself remains unmerged. The original source branches and PR bases were not changed during this task. No merge, rebase or force-push was performed.

### 18.2 Adversarial review findings and remediations

A. **Nested recovery lock / Panel handoff.** Recovery previously held the managed-resource lock set while dispatching Panel synchronization. The Client Whitelist action/lifecycle path acquires overlapping lifecycle/resource locks, which can self-deadlock with separate flock file descriptors. Recovery now verifies the journal under the ordered lock lease, releases that lease before Panel synchronization, reacquires it afterwards, and re-reads both the journal and every managed payload before committing.

B. **Sealed-bundle retry.** Before another Panel attempt, recovery now re-reads the original backup manifest, validates its exact schema and five payload names, recomputes the canonical bundle digest, checks all five payload hashes against the journal, verifies the backup provider snapshot, pinned checkout origin/HEAD/cleanliness, original Panel binding, and current active artifact/sidecar/source files. Any mismatch fails closed before Panel is called.

C. **Post-sync compare-and-swap.** The original lifecycle-state file SHA is checked before the Panel call. A successful lifecycle enable_or_update intentionally writes a new checkpoint, so recovery no longer incorrectly requires the post-sync file SHA to equal the old candidate SHA. Instead it requires ACTIVE status, the exact new artifact/plan/delivery fingerprints and format scope, and an unchanged original disable/restore baseline. A failed Panel attempt is classified as a known rollback only when the lifecycle checkpoint is byte-identical to the original; otherwise the result remains recovery-required.

D. **Bounded lock/recovery acceptance.** Added tests/source-update-recovery-lock.py, wired into tests/ci-fast.sh and tests/test-manifest.json. Its child process has a 15-second hard timeout and uses isolated fixture paths plus real kernel flock calls. The Panel collaborator is deliberately mocked; the fixture proves lock release/reacquisition, state transitions and fail-closed behavior without contacting a live Panel, systemd or network service.

### 18.3 Nine joint acceptance scenarios — candidate-HEAD coverage

The nine scenarios below have test coverage on the same reconciliation HEAD. Coverage is distributed across Ownership lifecycle, updater admission and recovery subprocess suites; it is not represented as one monolithic end-to-end test module.

| # | Acceptance scenario | Candidate-HEAD coverage |
|---|---|---|
| 1 | Missing/uninitialized Ownership, non-ACTIVE lifecycle states, inactive timer and drift block scheduled work before source/Panel mutation | COVERED — tests/ownership-store.py scheduled/live ACTIVE, missing-ledger, PLANNED/RECOVERY_REQUIRED, timer/readback and drift cases; tests/source-update-recovery-lock.py proves failed scheduled Ownership verification leaves a pending promotion untouched and performs no Panel call |
| 2 | Queued invocation cannot use stale enabled=true after Disable | COVERED — real cross-process flock test test_disable_wins_and_waiter_reads_fresh_disabled_config in tests/updater-admission-lock.py |
| 3 | Disable and scheduled update serialize without an unverified transition | COVERED — test_scheduled_wins_disable_waits_for_terminal_completion and concurrent scheduled serialization in tests/updater-admission-lock.py |
| 4 | Ownership verification/recovery and scheduled execution cannot observe or create a half-transition | COVERED — Ownership transition/crash/compensation tests in tests/ownership-store.py, combined with updater admission and public-entrypoint flock tests |
| 5 | Reversed resource enumeration resolves to the same deterministic lock order; concurrent entry does not deadlock | COVERED — opposite resource enumeration equality assertion and concurrent acquisition of the real managed-resource flock set in tests/source-update-recovery-lock.py |
| 6 | run_update, approve_pending and rollback_latest recovery paths do not retain/reacquire an already-held resource flock | COVERED — bounded subprocess calls all three public entrypoints; the Panel adapter reacquires the exact real resource lock set and the parent kills/fails the child on timeout |
| 7 | Ambiguous/lost Panel response remains PANEL_RECOVERY_REQUIRED, never COMMITTED | COVERED — unknown Panel result remains recovery-required; later retry commits only the same journal/bundle digest |
| 8 | Retry validates and reuses the same sealed bundle, artifact, sidecar and Panel binding | COVERED — tampered active payload blocks Panel retry; post-sync active-file drift blocks COMMITTED; recovery retry retains the same canonical bundle digest and supplies the sealed artifact/sidecar hashes and Panel binding |
| 9 | Scheduled recovery cannot bypass Ownership ACTIVE gate; manual TTY actions remain separate | COVERED — failed ACTIVE verification leaves the journal untouched and has zero Panel calls; an ACTIVE fixture permits scheduled recovery; TTY-wrapped approve/rollback flows are exercised separately |

The fixture's Panel adapter is mocked, and Ownership lifecycle tests use isolated systemd/readback fixtures. These tests are not live Remnawave Panel acceptance or real systemd/VM acceptance.

### 18.4 Exact-head CI evidence — HEAD 7214a298...

All four shell workflow jobs completed SUCCESS on the exact candidate HEAD:

| Trigger | Run | Job | Result |
|---|---:|---|---|
| Push | 50582206668 | Fast/static 156077702770 | SUCCESS |
| Push | 50582206668 | Integration/filesystem 156077702930 | SUCCESS |
| Pull request | 50582210109 | Fast/static 156077729991 | SUCCESS |
| Pull request | 50582210109 | Integration/filesystem 156077730147 | SUCCESS |

The Fast/static log reports: Test manifest valid: 85 tests, 18 required coverage items; the new recovery suite printed Source-update recovery bundle integrity, post-sync CAS, and public-entrypoint lock tests passed. The Fast/static suite and Integration/local regression suite both passed.

### 18.5 Remaining gates and explicit non-claims

- PR #39 remains OPEN / Draft / unmerged. The base candidate SHA remains 849ced0305e58915f815213e5332c9dd4bb47e04.
- This is a joint local-fixture/CI acceptance result, not a live Panel, production, VM/VPS or real systemd runtime acceptance.
- No VPS, production firewall, Docker, real Panel, network or systemd service was touched.
- Backup/Restore PR #32 remains unchanged; Restore remains DISABLED / NOT ACCEPTED.
- Review/merge authorization is still required before changing the candidate base or merging PR #39.


## 19. Independent adversarial review — format binding and artifact journal recovery (2026-12-20)

This section supersedes Section 18's earlier code/test ref and acceptance evidence for the current reconciliation candidate. Sections 12–17 remain historical records of the original PR #36 branch and are not rewritten.

### 19.1 Current refs and review boundary

| Ref | Exact value |
|---|---|
| Repository | brusvv/server-deployment |
| Reconciliation branch | integration/workstreams-candidate-wl-reconciled |
| Exact code/test HEAD | b3e85189df8cd148d4dfe5cdc758720c65c46674 |
| Base branch | integration/workstreams-candidate |
| Base SHA | 849ced0305e58915f815213e5332c9dd4bb47e04 |
| PR | #39 — [candidate] Reconcile Ownership + Client Whitelist |
| PR state | OPEN / Draft / unmerged; last GitHub read: mergeable=true |
| Compare | 63 ahead / 0 behind |
| Changed files | 26 |
| Review submissions / inline threads | 0 / 0 |

Original PRs #35, #36 and #32 remain unchanged and unmerged. PR #38 remains the earlier conflicted candidate record. No merge, rebase, force-push, base retarget, production change or VM/VPS operation was performed.

### 19.2 New adversarial findings and fixes

A. **Exact Response Rules format binding.** The source-candidate Panel preview previously compared only the number of preview templates with the persisted lifecycle format count. Equal cardinality with a different set could pass preview and only fail later during recovery. The preview now compares the exact Response Rules format set with the persisted lifecycle set, requires exactly one valid plan template per managed format, rejects duplicate or unknown formats, and binds the normalized exact format set into the candidate Panel binding. A regression uses equal counts with a swapped format and proves the candidate is rejected before local source promotion.

B. **Shared resource-lock parity.** The recovery subprocess acceptance now computes the actual Client Whitelist writer lock set and compares it with the source updater lock set, excluding only the old-checkout rollback lock. It also checks reversed checkout enumeration resolves to the same sorted lock tuple and that concurrent acquisitions of the real managed-resource flock set complete without deadlock.

C. **Artifact transaction terminal drift.** The Client Whitelist artifact-pair journal previously treated any COMMITTED or ROLLED_BACK hash mismatch as a reason to restore the prior bytes. That could overwrite an out-of-band edit made after a terminal transaction. Terminal phases now only clean their journal when both targets match the appropriate terminal hashes; otherwise they enter RECOVERY_REQUIRED and preserve the files. PREPARED/APPLYING recovery now restores only when each target is exactly at its recorded before or after digest; a third digest is preserved and requires manual recovery.

D. **Terminal-origin preservation.** When terminal drift is recorded as RECOVERY_REQUIRED, the journal retains recovery_origin_phase as COMMITTED or ROLLED_BACK. After the operator restores the exact terminal generation, a subsequent recovery only cleans the journal; it never converts a completed commit into a rollback. The reader rejects recovery-origin markers outside RECOVERY_REQUIRED or with unsupported values.

E. **Test suite registration.** The new transaction regressions were initially present in tests/client-whitelist-transaction.py but not wired into CI. They are now explicitly included in tests/ci-fast.sh (compile and execution) and tests/test-manifest.json. The suite covers post-COMMITTED drift, post-ROLLED_BACK drift, terminal-origin idempotent cleanup, malformed origin markers, unexpected in-flight target drift and normal partial-apply rollback.

### 19.3 Exact-head CI evidence — HEAD b3e85189...

All four shell workflow jobs completed SUCCESS on the exact code/test HEAD:

| Trigger | Run | Job | Result |
|---|---:|---|---|
| Push | 50584015273 | Fast/static 156083509893 | SUCCESS |
| Push | 50584015273 | Integration/filesystem 156083510139 | SUCCESS |
| Pull request | 50584018159 | Fast/static 156083564399 | SUCCESS |
| Pull request | 50584018159 | Integration/filesystem 156083564202 | SUCCESS |

The Fast/static logs confirm Test manifest valid: 86 tests, 18 required coverage items; the new Client Whitelist candidate preview/apply transaction tests passed, the source-update recovery bundle integrity/post-sync CAS/public-entrypoint lock tests passed, and the complete Fast/static suite passed. Both Integration/local regression jobs also passed.

### 19.4 Remaining gates and explicit non-claims

- PR #39 remains OPEN / Draft / unmerged, based on candidate SHA 849ced0305e58915f815213e5332c9dd4bb47e04. Mergeability does not mean approval or merge authorization.
- The new transaction tests use local files, injected failures and mocked Panel collaborators. The source-update recovery Panel adapter is mocked. This proves local transaction, lock and state-machine behavior, not live Remnawave Panel compatibility.
- No live Panel, real systemd service, disposable VM/VPS, production firewall, Docker or network operation was performed.
- Backup/Restore PR #32 remains unchanged. Restore remains DISABLED / NOT ACCEPTED.
- Independent human review and explicit merge authorization are still required before changing the candidate base or merging PR #39.


## 20. Terminal journal cleanup-failure hardening — exact-head acceptance (2026-12-20)

This section supersedes Section 19's current code/test ref and CI evidence. Earlier sections remain historical records.

### 20.1 Exact refs

| Ref | Exact value |
|---|---|
| Code/test HEAD | 55444c5f8b580e57d746ffc5a5e92a1e25b152a7 |
| Base branch | integration/workstreams-candidate |
| Base SHA | 849ced0305e58915f815213e5332c9dd4bb47e04 |
| PR | #39 — OPEN / Draft / unmerged |
| Compare at code/test HEAD | 66 ahead / 0 behind |

### 20.2 Final recovery edge case found and fixed

The artifact-pair journal cleanup itself can fail after a terminal phase is already durable. The generic exception path previously changed the journal to RECOVERY_REQUIRED without retaining whether the prior terminal state was COMMITTED or ROLLED_BACK. A subsequent recovery could then interpret a completed transaction as an incomplete APPLYING transaction and roll it back.

The exception handler now preserves recovery_origin_phase when a cleanup or terminal journal write fails after COMMITTED or ROLLED_BACK. A retry in RECOVERY_REQUIRED with a terminal origin only removes journal/backup files after both targets match the correct terminal hashes; it never restores the other generation.

Added fault-injection regressions for both phases: force _tx_cleanup to raise after matching COMMITTED and ROLLED_BACK targets; assert RECOVERY_REQUIRED retains the respective origin; then retry with cleanup restored and prove the exact terminal bytes remain unchanged while the journal is removed.

### 20.3 Exact-head CI — HEAD 55444c5...

All four shell workflow jobs completed SUCCESS on this exact code/test HEAD:

| Trigger | Run | Job | Result |
|---|---:|---|---|
| Push | 50584519636 | Fast/static 156085098176 | SUCCESS |
| Push | 50584519636 | Integration/filesystem 156085097863 | SUCCESS |
| Pull request | 50584523825 | Fast/static 156085166330 | SUCCESS |
| Pull request | 50584523825 | Integration/filesystem 156085166124 | SUCCESS |

Fast/static confirmed the manifest remains valid at 86 tests and 18 required coverage items; Client Whitelist candidate preview/apply transaction tests passed, including terminal cleanup-failure fault injection. Both Integration/local regression suites passed.

### 20.4 Remaining gates

- PR #39 remains OPEN / Draft / unmerged. GitHub last reported mergeable=true; no merge or base change was performed.
- The transaction and recovery tests use local files, injected failures and mocked Panel collaborators. They do not prove live Remnawave Panel compatibility or real systemd/VM/VPS runtime behavior.
- No production VPS, live Panel, systemd service, firewall, Docker or network operation was performed.
- Backup/Restore PR #32 remains unchanged. Restore remains DISABLED / NOT ACCEPTED.
- Independent human review and explicit merge authorization are still required.

## 21. Provenance manifest / managed sidecar contract correction — exact-head acceptance (2026-12-20)

This section supersedes prior candidate source/test refs for the specific P1 preview contract below. Earlier sections remain historical evidence.

### 21.1 Exact refs and artifacts

| Item | Exact value |
|---|---|
| Candidate branch | `integration/workstreams-candidate-wl-reconciled` |
| PR | #39 — OPEN / Draft / unmerged |
| Candidate base | `integration/workstreams-candidate` at `849ced0305e58915f815213e5332c9dd4bb47e04` |
| Exact code/test HEAD | `ba0765d42a6aa1d7d800a43012afef64f9ed0444` |
| `lib/routing/source_auto_update.py` blob | `49b27053dca8f5c946a7fd4602ae689dad9aa766` |
| `tests/source-provider.py` blob | `3d19cd9edd4549f3bf898cbc1f20224af9cccc0d` |
| `lib/routing/whitelist/api.py` blob (unchanged) | `f4a1330d248131341cee6561302764ab8ecf0a55` |

### 21.2 P1 correction

The source candidate preview had passed `client-whitelist.txt.manifest.json` as `sidecar_file`. That file is the artifact provenance manifest; the API's `sidecar_file` contract is the separate managed Sing-box ownership state (default `client-whitelist-sidecar.json`).

Both preview paths now pass `client_protection.DEFAULT_SIDECAR_FILE`:

- explicit all-five-format preview via `whitelist_api.preview_client_whitelist()`;
- ACTIVE Response Rules preview via `client_protection.preview_active_client_protection()`.

The candidate provenance remains independently fingerprinted through `expected_candidate_sidecar_sha256`. The two resources are not conflated.

The source-provider regression now:
- creates a private managed-sidecar fixture and a distinct provenance fixture;
- proves `load_singbox_sidecar()` accepts the managed sidecar and rejects the provenance manifest;
- asserts both preview paths receive the managed-sidecar path;
- asserts both preview paths receive the provenance digest separately;
- exercises Response Rules and explicit all-five scope bindings.

The first candidate CI attempt exposed an incomplete explicit-preview test fixture (it omitted the required `total_templates` field). The fixture was corrected to return the exact format count; no product validation or test assertion was weakened.

### 21.3 Exact-head CI — HEAD `ba0765d...`

Both Push and Pull Request workflows completed SUCCESS on the exact code/test HEAD:

| Trigger | Run | Fast/static | Integration/filesystem |
|---|---:|---|---|
| Push | 50588455693 | job 156096861245 — SUCCESS | job 156096861476 — SUCCESS |
| Pull request | 50588460144 | job 156096871829 — SUCCESS | job 156096872039 — SUCCESS |

The successful runs followed the fixture correction and both include the same exact head SHA `ba0765d42a6aa1d7d800a43012afef64f9ed0444`. No local test run is claimed.

### 21.4 Remaining gates and explicit non-claims

- PR #39 remains OPEN / Draft / unmerged. At the latest metadata read GitHub reported mergeable=true; this is not approval or merge authorization.
- PR #39 has no inline review threads or submitted reviews at this checkpoint.
- The Panel collaborators are mocked in CI. The tests prove the local preview argument/schema boundary, not live Remnawave Panel compatibility.
- The nested-flock recovery correction from the earlier P1 remains as already documented: release the ordered resource-lock lease before Panel synchronization, reacquire it and revalidate the sealed bundle/lifecycle/artifact state before terminal COMMITTED.
- No live Panel, VM/VPS, production systemd, firewall, Docker or network operation was performed.
- Original PRs #35, #36 and #32 remain unmerged. Backup/Restore remains DISABLED / NOT ACCEPTED.
- Independent human review and explicit merge authorization are still required.


## 22. Post-sync ACTIVE checkpoint recovery — P1 remediation (2026-12-20)

### 22.1 Failure mode confirmed

A source promotion can durably publish the candidate and then call the Client Whitelist lifecycle. The lifecycle manager writes its new `ACTIVE` state only after the Panel template mutation and independent record read-back have succeeded. A process crash in the small window after that durable `ACTIVE` write but before the promotion journal is advanced to `COMMITTED` left the journal at `LOCAL_COMMITTED_PANEL_PENDING`.

The old recovery path accepted only the original pre-sync lifecycle file SHA from the candidate's Panel binding. The durable, valid post-sync lifecycle file necessarily has a different SHA, so recovery incorrectly classified this state as drift and retained `PANEL_RECOVERY_REQUIRED`.

### 22.2 Recovery classification and safety binding

The candidate branch now distinguishes two admissible lifecycle checkpoints under the ordered resource locks:

- **PRE_SYNC:** the exact original lifecycle status and raw file SHA still match the sealed candidate Panel binding. For a journal that carries an original ACTIVE disable-baseline fingerprint, that fingerprint must also match.
- **POST_SYNC:** only an originally ACTIVE binding may take this path. The current record must be ACTIVE, its original disable-baseline fingerprint must match the value recorded at promotion time, and its artifact SHA, delivery fingerprint, plan SHA and exact format set must match the sealed candidate and original Panel plan binding.

The promotion journal records `panel_lifecycle_baseline_sha256` while the exact original lifecycle file SHA is still verified under the lock set. Existing schema-v5 journals without this additional field remain eligible for PRE_SYNC recovery only; they cannot claim POST_SYNC without a recorded baseline and remain fail-closed.

For a classified POST_SYNC checkpoint, recovery does **not** retry the mutating Panel lifecycle action. It releases the source updater's resource lock set, runs the read-only Client Whitelist `preview_disable()` to verify that the live Panel templates and managed sidecar still match the recorded ACTIVE state, then reacquires the ordered lock set and verifies the raw lifecycle file SHA and candidate-bound fields did not change before marking the promotion journal COMMITTED. The preview's logical lifecycle-record SHA is compared with the embedded `state_sha256`; the under-lock TOCTOU guard separately compares the raw file SHA. These are intentionally distinct digests.

Any changed baseline, non-READY Panel read-back, changed lifecycle file or mismatched candidate-bound field leaves the journal `PANEL_RECOVERY_REQUIRED`; no automatic retry or rollback is inferred from ambiguous state.

### 22.3 Regression coverage

`tests/source-update-recovery-lock.py` now covers:

1. process-crash simulation after the durable post-sync ACTIVE lifecycle checkpoint but before promotion-journal COMMITTED;
2. successful recovery after read-only Panel read-back, with an assertion that the mutating Panel sync function is not called a second time;
3. a forged lifecycle-baseline fingerprint, rejected before Panel read-back;
4. a conflicting live Panel read-back, which preserves `PANEL_RECOVERY_REQUIRED`;
5. existing sealed-bundle, payload-drift, recovery/lock ordering and no-nested-flock cases.

The test uses isolated filesystem/lifecycle fixtures and mocked Panel collaborators. It is not evidence from a live Remnawave Panel or production system.

Exact source/test blobs at candidate HEAD `9c880932887587b7b684b0a21eedacdcffc9470c`:

| File | Blob SHA |
|---|---|
| `lib/routing/source_auto_update.py` | `1378f0e96173dc14f6a8adb4b13048224b8ea195` |
| `tests/source-update-recovery-lock.py` | `226ef36ad73f3768c6f7664a358c9105ca0dd36f` |
| `tests/test-manifest.json` | `bab075ef570e44a21d7a8255ac8b8e6e0965a863` |

### 22.4 Exact-head CI — candidate HEAD `9c880932887587b7b684b0a21eedacdcffc9470c`

All six required jobs completed SUCCESS:

| Workflow | Run | Job | Result |
|---|---:|---|---|
| Candidate Push | [50593047171](https://github.com/brusvv/server-deployment/actions/runs/50593047171) | Immutable candidate filesystem regressions `156110967092` | SUCCESS |
| Shell Push | [50593047180](https://github.com/brusvv/server-deployment/actions/runs/50593047180) | Fast/static `156110967066` | SUCCESS |
| Shell Push | [50593047180](https://github.com/brusvv/server-deployment/actions/runs/50593047180) | Integration/filesystem `156110967308` | SUCCESS |
| Candidate Pull Request | [50593052965](https://github.com/brusvv/server-deployment/actions/runs/50593052965) | Immutable candidate filesystem regressions `156110984288` | SUCCESS |
| Shell Pull Request | [50593052968](https://github.com/brusvv/server-deployment/actions/runs/50593052968) | Integration/filesystem `156110984388` | SUCCESS |
| Shell Pull Request | [50593052968](https://github.com/brusvv/server-deployment/actions/runs/50593052968) | Fast/static `156110984402` | SUCCESS |

The first shell run after adding the recovery case failed because the read-only preview returns the embedded logical lifecycle-record SHA while the source recovery helper had compared it to the raw-file SHA. The implementation now carries both values explicitly and compares each at the correct boundary. The exact-head workflows above ran after that correction. No test assertion or validation was removed or weakened.

### 22.5 Review and remaining limits

- PR #39 remains OPEN / DRAFT / unmerged; the candidate base `integration/workstreams-candidate` remains `849ced0305e58915f815213e5332c9dd4bb47e04`.
- Codex's first follow-up review on pre-digest-fix HEAD `a9f759fb7779bb775b0951ebf63366abdd344132` found no major issues. A fresh review has been requested for current HEAD `9c880932887587b7b684b0a21eedacdcffc9470c`.
- Panel collaborators remain mocked in CI. The tests do not establish live Panel API compatibility or resistance to an unrelated external Panel administrator changing templates after read-back.
- No VM/VPS, production Panel, systemd service, firewall, Docker or live network operation was performed.
- Original PRs #35, #36 and #32 remain unmerged. Restore remains **DISABLED / NOT ACCEPTED**.
- No candidate-base update, main Integration update, merge, rebase, force-push or branch deletion was performed.
