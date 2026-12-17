# Client Whitelist refactoring checkpoint

**Repository:** `brusvv/server-deployment`
**Working branch:** `feature/client-whitelist-transaction-lifecycle`
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`
**Implementation verification HEAD:** `64fccbd8f9473a9302a512b96699fa26b32a97a4`
**Initial integration baseline:** `0d428205b37b871e3d1f9123e79a1e9f105a2596`
**Live integration HEAD (not yet merged into this branch):** `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
**Initial accepted working HEAD:** `cccdd805446c00e2e8344a526f9ae7322524cc46`

> This checkpoint describes the architecture and code state at the recorded HEAD. Final CI evidence is recorded only for an exact matching commit. A later source/test/documentation change invalidates that evidence until CI is rerun.

## 1. WL status

| Work item | Status | Evidence / result |
|---|---|---|
| WL-01 — immutable candidate and exact byte fingerprint | Implemented; candidate and transaction regressions pass on candidate workflow runs | Candidate persistence is no-overwrite/private; exact artifact bytes and sidecar provenance are fingerprinted |
| WL-02 — serialized publication, lock/CAS and compensation | Implemented; transaction and fault-injection regressions pass | Ordered resource lease, stale-input rejection, before/after hashes, exact read-back, recovery state |
| WL-03 — Lifecycle-owned Panel application | Implemented; Lifecycle and Whitelist API regressions are under final CI verification | Public API apply delegates to the serialized Lifecycle; exact plan candidate is passed to the Panel phase |
| WL-04 — action registry, dispatcher and CLI backend routing | Implemented in routing backend; all dedicated Client Whitelist suites pass on implementation verification HEAD | Registry covers enable/apply, disable and reconcile; public API, active Response Rules CLI, Extended+ install CLI and scheduled Panel sync use the same dispatcher and typed ActionPlan/ActionResult |
| Auto-update bundle + Panel plan binding | Implemented; source-provider suite passes on recent candidate runs | Candidate manifest v2 binds source snapshots, generated artifact pair, clean DLC checkout and the read-only Panel plan |
| Writer-path audit | Completed for active routing-owned writers; documented separately | Active provider and source-override direct writers fail closed; build-only paths remain non-publishing while Lifecycle is ACTIVE |

WL-01–WL-03 must be interpreted as guarantees of the **current public writer graph**, not merely as properties of the candidate happy path. Their all-writer validation was completed in this branch by routing the compatibility API and CLI mutation paths into Lifecycle/dispatcher and by rejecting remaining active-file direct writer APIs.

## 2. Synchronization

The branch initially merged the integration baseline `0d428205b37b871e3d1f9123e79a1e9f105a2596` by ordinary two-parent merge; no force update was used.

During this task, integration subsequently advanced to `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` while PR #35 remained open. That movement is **not** the merge of PR #35. PR #35 is still OPEN, head `52ccd975e24166009dce8f95e82be334ae028ad2`, base ref `feature/mtproxyl-haproxy-nginx-inspector` (its recorded base SHA is still `762ad4eff77e848574586807f0e0071542355ddf`).

The current branch was deliberately **not** synchronized to the new live integration HEAD because the requested sequence is to integrate PR #35 first, then merge the resulting integration baseline. The current comparison is diverged: working branch ahead by 4 and behind by 192 commits from the common merge base `0d428205...`; the visible changed paths in that comparison are integration audit documents and `tests/test-manifest.json`. PR #36 remains open against the integration branch; do not merge this stale-baseline PR before the post-PR-#35 synchronization.

Manifest state:
- Working branch `tests/test-manifest.json`: `468a937f886c9c3c5b7a49668a524ae20455a2a2`, evidence level `local_filesystem_and_fault_injection`.
- Current integration `tests/test-manifest.json`: `8b3d72e8d9c9ec38b2ba311565b0c50a9acb60f2`, the GeoIP test entry now uses `local_fixture_and_fault_injection`, which is accepted by the current validator.
- Both manifest files were left untouched in this WL branch; the upstream content difference is not copied before the scheduled PR #35 integration.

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

Resource locks are normalized, de-duplicated and acquired in one lexicographic path order; they are released in reverse order. The shared set covers provider, source override, IPv4/IPv6 zone, generated artifact pair, Client Whitelist Lifecycle state and old/new DLC checkout resources.

Candidate publish releases the shared resource lease before entering the Lifecycle Panel phase. Source auto-update likewise releases its shared resource lease before remote Panel synchronization. Lifecycle then owns its own serialization lock. This prevents recursive acquisition of the same lock while avoiding holding the global local-resource lease during network/API calls.

CAS/recovery rules:
- exact candidate observations are rechecked after acquiring locks;
- active resource identities are re-read after lock acquisition;
- artifact and sidecar are validated and published as one pair;
- publication read-back must equal the sealed candidate hashes;
- source updater journals record before and candidate hashes and modes before active mutation;
- during recovery, any current hash that is neither the before-image nor candidate-image causes a fail-closed recovery result;
- Panel plan, delivery, artifact, sidecar and Lifecycle-state fingerprints are checked immediately before mutation.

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

## 8. Ownership integration status

PR #35 (`feature/ownership-provenance-lifecycle`) is still OPEN and unmerged at head `918ad0cc0c8995576deb1b4308a0a8855171005c`. Its recorded base SHA is `762ad4eff77e848574586807f0e0071542355ddf`. PR #36 remains Draft and targets the current integration branch at `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.

The exact overlap between PR #35 and PR #36 is two files:

- `lib/routing/source_auto_update.py`;
- `tests/source-provider.py`.

PR #36 contains the Client Whitelist immutable candidate, Panel-plan binding, promotion journal, rollback and recovery behavior in its source updater. PR #35 contributes the systemd Ownership lifecycle, including creation/read-back, adoption/recovery and scheduled-run verification. Neither complete file is an acceptable merge winner. The full WL regression suite and all Ownership-specific tests must be retained.

No post-PR-#35 synchronization or semantic merge was attempted because PR #35 is not merged. No rebase, force push, PR merge, Ownership schema change or extra edit to either shared file was made in this correction batch.

After PR #35 is merged into integration, the required sequence is an ordinary merge of the newly advanced integration branch into PR #36, semantic conflict resolution in both overlapping files, then joint tests for:

1. ACTIVE Ownership is mandatory before scheduled source update.
2. Ownership drift blocks update before any promotion or Panel mutation.
3. Disabling the timer does not interrupt an already-started transaction.
4. Source update cannot race Ownership verification or recovery.
5. The combined lock order is deterministic and deadlock-free.
6. An uncertain Panel response remains `PANEL_RECOVERY_REQUIRED`.
7. The same sealed immutable bundle can be safely retried after recovery.

Until those joint tests run on one final HEAD, Ownership + WL scheduled-update compatibility remains PENDING. It is not counted as complete by separate branch-level test success.

## 9. Scope, risks and production boundary

Remaining non-code acceptance:
- live compatibility with a deployed Remnawave version and disposable Panel API acceptance;
- a real server/VPS test of remote API ambiguity recovery;
- operator review of the documented distinction between PARTIAL and RECOVERY_REQUIRED.

No production Panel/VPS, live API token, live subscription template, server firewall or production Client Whitelist state was changed. All API interactions in this task are mock-backed CI/test invocations or read-only code inspection.

The branch is not merged. PR #36 remains Draft and targets `feature/mtproxyl-haproxy-nginx-inspector`. PR #33 and `feature/client-whitelist-all-input-plan` remain untouched. Do not merge until PR #35 is merged, both overlapping source-update files are reconciled, joint Ownership/Client Whitelist tests pass, and the full CI is green.
