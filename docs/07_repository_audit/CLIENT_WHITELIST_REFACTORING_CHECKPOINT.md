# Client Whitelist refactoring checkpoint

**Repository:** `brusvv/server-deployment`
**Working branch:** `feature/client-whitelist-transaction-lifecycle`
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`
**Implementation verification HEAD:** `1fcd69aa882b0a68d3863c77c769a011a04ca933`
**Integration baseline:** `0d428205b37b871e3d1f9123e79a1e9f105a2596`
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

The branch was synchronized by ordinary two-parent merge commits; no force update was used. The latest integration baseline incorporated by the working branch is `0d428205b37b871e3d1f9123e79a1e9f105a2596`.

The branch comparison against the integration branch reports `ahead`, `behind_by = 0`; merge base equals the integration HEAD. The current PR diff does not include unrelated integration changes. `tests/test-manifest.json` is byte-identical to the integration branch (`content_sha = 468a937f886c9c3c5b7a49668a524ae20455a2a2)); it was not locally redesigned or edited.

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

Dedicated workflow: `.github/workflows/client-whitelist-candidate.yml`.

It runs, in order:
1. immutable candidate primitive tests;
2. preview/apply transaction tests;
3. routing protection manager / action registry regressions;
4. source provider + source auto-update regressions;
5. domain source and override regressions;
6. Whitelist API publication and Lifecycle regressions;
7. branch diff formatting check.

**Final dedicated Client Whitelist candidate workflow on code verification HEAD `1fcd69aa882b0a68d3863c77c769a011a04ca933`:**
- Push run `49965743094` — `SUCCESS`.
- PR run `49965748879` — `SUCCESS`.
- All six suites and `git diff --check` passed. This includes the new unified enable registry, stale artifact/Panel preview rejection, managed sidecar PRESENT/ABSENT binding, public Whitelist API compatibility, and source auto-update Panel binding regressions.

**General shell checks on the same code verification HEAD:**
- Push run `49965743059`; PR run `49965748834`.
- `Fast and static regressions` fails during test manifest integrity after 33 static checks pass. Error: `routing-geoip-provider: unknown evidence_level 'local_filesystem_and_fault_injection'`.
- `Integration and filesystem regressions` was still running when this checkpoint was refreshed; its final conclusion must be read from the exact run before merging.

The fast/static failure is inherited from integration baseline HEAD `0d428205b37b871e3d1f9123e79a1e9f105a2596`, where run `49952378851` fails with the same validator error; the integration/filesystem job on that baseline passed. The synchronized `tests/test-manifest.json` is byte-identical to integration (`content_sha = 468a937f886c9c3c5b7a49668a524ae20455a2a2`). It has not been locally modified. The shared validator and common CI scripts were not changed because they are outside this task's allowed scope. PR #35 contains the validator vocabulary update that should resolve this baseline blocker after it is merged.

A documentation-only refresh after the above code verification HEAD requires the workflows to rerun on the resulting final branch HEAD. Do not treat a run on an earlier HEAD as exact-HEAD evidence.

**Review blocker:** fast/static cannot be claimed green until PR #35's manifest evidence-level validator support is in the integration baseline and the workflow reruns cleanly.

## 8. Ownership integration status

PR #35 (`feature/ownership-provenance-lifecycle`) is still OPEN and unmerged. The integration branch remains at `0d428205b37b871e3d1f9123e79a1e9f105a2596`. Therefore this branch has **not** yet performed the post-PR-#35 synchronization or merged the Ownership lifecycle into the source updater.

The two overlapping files are:
- `lib/routing/source_auto_update.py`;
- `tests/source-provider.py`.

The Ownership branch adds systemd service/timer ownership identity, verify/adopt/recovery and scheduled-execution gating. This branch adds the immutable source bundle, pre-promotion Panel plan binding, promotion journal, rollback and source-update recovery. Neither side should replace the other. The intended resolution after PR #35 merges is an ordinary merge from the newly advanced integration branch, followed by a semantic merge of both feature sets in those two files and joint tests. No `lib/ownership/**` files or ownership schema have been modified here.

Until that merge and joint CI, Ownership + Client Whitelist scheduled-update coexistence, service/timer adoption/recovery and concurrent ownership/source-update interaction remain **not yet verified**. Do not claim the cross-subsystem criterion complete based only on the current two separate branches.

## 8. Scope, risks and production boundary

Remaining non-code acceptance:
- live compatibility with a deployed Remnawave version and disposable Panel API acceptance;
- a real server/VPS test of remote API ambiguity recovery;
- operator review of the documented distinction between PARTIAL and RECOVERY_REQUIRED.

No production Panel/VPS, live API token, live subscription template, server firewall or production Client Whitelist state was changed. All API interactions in this task are mock-backed CI/test invocations or read-only code inspection.

The branch is not merged. PR #36 remains Draft and targets `feature/mtproxyl-haproxy-nginx-inspector`. PR #33 and `feature/client-whitelist-all-input-plan` remain untouched. Do not merge until PR #35 is merged, both overlapping source-update files are reconciled, joint Ownership/Client Whitelist tests pass, and the full CI is green.
