# Client Whitelist refactoring checkpoint

> Status: **IMPLEMENTED FOUNDATION — FINAL ACCEPTANCE PENDING**. The branch now has an immutable candidate preview/apply path, exact-byte local publication, independently verified Panel synchronization, lifecycle serialization and a shared local resource-lock order. This is not a claim of cross-filesystem/remote-API atomicity, production acceptance or completed management-dispatcher migration.

## 1. Git baseline and ownership

- Repository: `brusvv/server-deployment`
- Integration branch: `feature/mtproxyl-haproxy-nginx-inspector`
- Dedicated working branch: `feature/client-whitelist-transaction-lifecycle`
- Exact source baseline: `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb`
- Current implementation HEAD at this checkpoint: `676f17e6a61cdb167fb4a089ba98fbd0ddb6a779`
- The implementation branch is based directly on the source baseline (`behind_by=0`).
- Parallel GeoIP branches and PRs were not merged or cherry-picked into this branch.
- No changes were made to the integration branch, PR #18, shared `tests/ci-fast.sh`, `tests/ci-integration.sh` or `tests/test-manifest.json`.

The authoritative task design remains section 3 (WL-01..WL-03) of `docs/07_repository_audit/REFACTORING_EXECUTION_GUIDE_2026-12-17.md`.

## 2. Source baseline and resulting route

The original menu/backend flow was:

`routing-domain-sources.sh` → `manage_routing_update_whitelist` → `protection_manager.py client-update` → local artifact build → active Panel template synchronization.

The old implementation read Generation/DLC/source inputs independently for preview and build, published the local artifact pair, and then performed a separate Panel sync. It did not persist one immutable plan binding all exact source bytes, publication bytes and the Panel plan.

The current `client-update` backend route now uses:

1. `preview_whitelist_candidate()` to resolve and fingerprint Generation, provider, override, manual-list, recursive DLC-tag, RU-zone, renderer and current local state inputs.
2. Exact artifact and provenance rendering without publishing either file.
3. When Lifecycle is ACTIVE, read-only Panel discovery/rendering against the exact temporary candidate bytes, producing a delivery fingerprint, template-plan digest and target before/after fingerprints.
4. A frozen, private, persisted candidate and a typed `ActionPlan` bound to the candidate digest.
5. Explicit confirmation of that exact digest.
6. `apply_whitelist_candidate()` to revalidate local observations under the ordered resource lease, publish exact candidate bytes through the existing file-pair transaction, then separately revalidate/apply the Panel plan.
7. Typed `ActionResult` resource outcomes for local artifact/provenance and Panel templates.

The legacy menu/CLI action name remains `client-update`; its backend implementation is candidate-backed, but a separate shared Action registry/dispatcher migration has not been done in this slice.

## 3. Implemented code

### 3.1 Immutable candidate and input capture

Added `lib/routing/client_whitelist_candidate.py`:

- Frozen `FileFingerprint` and `ClientWhitelistCandidate` models.
- Bounded no-follow regular-file reads, exact content SHA-256, path/device/inode/mode/mtime/ctime identity and read-time mutation checks.
- Explicit present/absent observations, so a file appearing after preview invalidates the plan.
- ctime binding catches an ABA write/restore even when content and inode return to their prior values.
- Canonical plan digest binds operation ID, observations, non-file context, exact artifact bytes and exact sidecar bytes.
- Base64 serialization preserves the exact publication bytes across preview/confirmation/apply.
- Exclusive no-overwrite persistence, private owner-controlled mode-0700 directory, candidate mode 0600, fsync and read-back.
- Context drift checks bind Git checkout identity, Panel plan/delivery observations and execution/source module versions.
- `ordered_lock_lease()` acquires no-follow private lock files in one lexicographical order of normalized absolute paths and releases in reverse.

### 3.2 Source observations and exact rendering

Updated `lib/routing/whitelist/dlc.py`:

- Manifest loading records exact manifest/provider/override source paths and content digests.
- DLC expansion can record every recursively read tag file and its exact digest.
- `render_expansion_candidate()` returns exact artifact and provenance bytes without publication.
- `publish_expansion_candidate()` publishes those exact bytes through the existing journaled artifact/sidecar transaction, with before-digest CAS, read-back and rollback.
- An already-published exact pair is an idempotent retry.
- `load_generated_expansion()` can require exact candidate artifact/sidecar hashes and avoid re-reading an unrelated default manifest during Panel preview/apply.

The candidate observes the actual input bytes used by generation: Generation config/manifest, tracked manual suffix/exact/CIDR lists, provider config, domain overrides, recursively included DLC tag files and the validated IPv4 RU-zone snapshot. The current Client Whitelist renderer remains IPv4-only. If a separate IPv6 RU-zone exists, its path/content identity and validation state are bound to the candidate but IPv6 is not represented as a Client Whitelist overlap input.

### 3.3 Shared local resource lock order

The candidate builder/apply, build-only publisher and existing source writers use the same resource-scoped lock names and lexical order. The participating writer paths updated or verified are:

- Generation source config and GitHub snapshot.
- Provider config and domain overrides.
- DLC checkout.
- IPv4/IPv6 RU-zone source resources.
- Generated artifact/provenance pair.
- Client Whitelist lifecycle state.

The shared lease is also used by source-auto-update promotion/rollback. Provider/override transaction locking retains its own two-file transaction semantics and the same lexical order.

Build-only routes (`client-build` and standalone `whitelist/dlc.py --apply`) use the shared lock-aware builder and refuse local-only publication while Client Whitelist Lifecycle is not OFF. This prevents a local artifact-only build from silently desynchronizing an ACTIVE Panel lifecycle. The standalone `--dry-run` remains read-only.

The candidate builder verifies the prepared GitHub Generation snapshot under its lock: snapshot path, origin, exact HEAD and clean worktree must still match the preparation result. The DLC checkout is likewise checked against the pinned commit and clean worktree before expansion.

### 3.4 Panel and lifecycle semantics

Updated `lib/routing/whitelist/api.py`, `lib/routing/client_protection.py` and `lib/routing/client_whitelist_lifecycle.py`:

- Panel preview and apply can bind exact candidate artifact/sidecar hashes.
- Panel plan digest and Response Rules delivery fingerprint are checked against the preview.
- Candidate apply also binds the persisted lifecycle state fingerprint.
- Lifecycle mutators (enable/update, disable and managed-state reconciliation) are serialized by a lifecycle-specific lock.
- Lifecycle revalidates the candidate artifact before Panel PATCH and after Panel read-back, before committing ACTIVE state.
- Definite Panel failure after successful local publication returns PARTIAL and retains the local artifact.
- Uncertain Panel/lifecycle outcome returns RECOVERY_REQUIRED with recovery evidence.
- Full success returns VERIFIED and independent ResourceOutcome values.

Do not describe this as one atomic transaction. Local filesystem publication and remote Panel API mutation remain separate resources/phases. The lifecycle operation lock currently serializes the lifecycle mutation through its Panel operation; this is intentionally a per-resource lock, not a global routing lock.

### 3.5 Compatibility and source-update writers

- `write_expansion()` remains as a low-level compatibility helper and delegates to the exact renderer/publisher pair transaction.
- Production-facing build/apply entrypoints in this branch route through the shared ordered lease.
- The standalone DLC `--apply` route now delegates to the lock-aware builder; its `--dry-run` remains a read-only expansion.
- Source-auto-update promotion and rollback acquire the shared resource lock set and verify provider/checkout identity again after lock acquisition.
- Source-auto-update active template synchronization still has its own existing preview/apply route after local promotion; it has not yet been collapsed into the same persisted Client Whitelist candidate record. This remains a follow-up for complete all-entrypoint orchestration.

## 4. Tests added or extended

Added:

- `tests/client-whitelist-candidate.py`: candidate serialization, exact bytes, file drift, absent-to-present, tampering, private persistence, symlink rejection, ABA detection, lexical lock-order rejection and cross-process lock contention.
- `tests/client-whitelist-transaction.py`: preview → typed ActionPlan → exact-byte apply, idempotent retry, stale local input rejection, Panel PARTIAL and RECOVERY_REQUIRED outcomes.

Extended:

- `tests/domain-sources.py`: actual manifest/provider/override and recursively read DLC tag fingerprints.
- `tests/whitelist-api.py`: exact candidate artifact publication, idempotent re-apply and stale before-digest CAS.
- `tests/routing-protection-manager.py`: candidate-backed update orchestration, typed ActionPlan, build-only shared lock, refusal to build while Lifecycle is ACTIVE, standalone DLC `--apply` delegation and Generation snapshot drift refusal.

A dedicated workflow `.github/workflows/client-whitelist-candidate.yml` runs the candidate primitive tests, preview/apply transaction tests, Routing Protection manager regressions and `git diff --check` against the exact source baseline. Shared CI scripts and test manifests were left untouched.

## 5. CI evidence at this checkpoint

- Dedicated Candidate workflow #49927766332 on `676f17e6a61cdb167fb4a089ba98fbd0ddb6a779`: **SUCCESS**.
  - Candidate primitive regressions: SUCCESS.
  - Preview/apply transaction regressions: SUCCESS.
  - Routing Protection manager integration regressions: SUCCESS.
  - Baseline-to-HEAD `git diff --check`: SUCCESS.
- Full shell checks #49927766341 on the same HEAD: **PENDING** at checkpoint update. Fast/static and Integration/filesystem results are not yet claimed.
- Earlier full Integration/filesystem workflow #49925316521 on `7d7e0e165f729e70fd0af4cd514468a4d7d193de`: SUCCESS, but this predates the later standalone CLI and final source-code fingerprint additions and is not final-HEAD acceptance.
- Earlier full shell workflow #49914270904 on `4a84e08dae482ec7203e882d5cc26a40888648ab`: Fast/static SUCCESS and Integration/filesystem SUCCESS, but this is an older implementation checkpoint only.

The exact final implementation SHA must have both Fast/static and Integration/filesystem SUCCESS before final acceptance is reported.

## 6. Status against WL scope

| Area | Status | Evidence / remaining work |
|---|---|---|
| WL-01 — immutable all-input candidate | Implemented foundation | Exact inputs/output bytes, persisted digest, Generation/DLC/Panel observations; final full CI pending |
| WL-02 — ordered local apply and exact publication | Implemented foundation | Shared lock lease, CAS, journaled pair publisher, source-writer coordination; low-level CLI now delegates to shared builder |
| WL-03 — Panel/lifecycle outcomes and recovery | Implemented foundation | Panel plan revalidation, lifecycle lock, PARTIAL/RECOVERY_REQUIRED, typed ResourceOutcome; source-auto-update Panel phase remains a separate flow |
| WL-04 — shared Action registry/dispatcher/menu migration | Not done | Existing `client-update` CLI remains the user-facing entrypoint, now internally candidate-backed |
| Production/live Panel acceptance | Not performed | No live credentials/API mutation, no production VPS action |

## 7. Remaining acceptance and risks

1. Complete full Fast/static and Integration/filesystem CI on exact current HEAD; fix any regressions and rerun both on the same final commit.
2. Keep the dedicated workflow green, including baseline-to-HEAD `git diff --check`.
3. Review the source-auto-update active Panel synchronization path and decide whether it must persist/use the same candidate record, rather than its existing independently previewed sync.
4. Complete WL-04 only after backend acceptance: register the typed ActionPlan/action ID in the shared action/dispatcher layer and migrate the management menu deliberately. Do not change menu routing before tests pass.
5. Review the lifecycle lock lifetime against the desired remote-network lock policy; it is deliberately per-lifecycle-resource and currently serializes an entire lifecycle mutation.
6. Keep `write_expansion()` documented as a low-level compatibility helper; no user-facing apply route should bypass the shared lease.
7. No PR or merge is created from this branch in this task. Integrate only after the remaining acceptance and ownership review.

## 8. Execution limitations and safety boundary

- No local checkout is available in the execution container; repository edits and verification use GitHub branch operations and hosted Actions.
- No local Python execution or local `git diff --check` is claimed. The dedicated hosted workflow performs these checks on the runner.
- No production API mutation, live Panel template change, production VPS action or Client Whitelist enable/disable was performed.
- Cross-filesystem/remote-API atomicity is not claimed.
