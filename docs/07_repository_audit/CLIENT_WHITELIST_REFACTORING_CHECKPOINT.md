# Client Whitelist refactoring checkpoint

> Status: **IN PROGRESS — NOT ACCEPTED**. This checkpoint records the verified source baseline and the implementation blockers. It does not claim that the transaction lifecycle has been implemented.

## 1. Git baseline and scope

- Repository: `brusvv/server-deployment`
- Integration branch: `feature/mtproxyl-haproxy-nginx-inspector`
- Exact source HEAD: `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb`
- Dedicated branch created from that exact SHA: `feature/client-whitelist-transaction-lifecycle`
- This branch must remain isolated; do not merge or cherry-pick the parallel GeoIP work into it.
- No changes were made to PR #18, PR #30, PR #31, the integration branch, management UI/CLI, or shared CI/manifest files.

The execution guide at the source baseline is `docs/07_repository_audit/REFACTORING_EXECUTION_GUIDE_2026-12-17.md`. Its section 3 (WL-01..WL-03) is the authoritative task-specific design baseline.

Current implementation branch HEAD: `4e7344d1f1ac36372d0a27b2387ba21353e1d029`. The branch contains a first, intentionally isolated candidate primitive and focused regression suite; it is not yet wired into the production Client Whitelist call chain.

### Related PR state observed at checkpoint creation

| PR | Head | Base | State | Relevance |
|---|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `feature/sni-cutover-manager-design` | OPEN, Draft | Shared Remnawave token/API integration; do not modify |
| #30 | `feature/geoip-transaction-fs-hardening` | `feature/mtproxyl-haproxy-nginx-inspector` | OPEN, Draft | Parallel GeoIP slice; separate ownership |
| #31 | `feature/geoip-transaction-lifecycle` | `feature/geoip-transaction-fs-hardening` | OPEN, Draft | Nested GeoIP continuation; not based directly on integration branch |

PR #31 is based on PR #30's head branch, not directly on the integration branch. Its code must not be used as an integration baseline for this Client Whitelist branch.

## 2. Source baseline: actual call chain

Current legacy menu route:

`installer/management/menus/routing-domain-sources.sh` → `manage_routing_update_whitelist` → `python3 lib/routing/protection_manager.py client-update`.

Backend chain:

1. `protection_manager.source_preview()` loads a Generation manifest, resolves/validates the DLC checkout and expands the list for display.
2. `protection_manager.build_whitelist_artifact()` independently reloads Generation config/manifest, verifies the DLC checkout, expands it again and calls `whitelist.dlc.write_expansion()`.
3. `protection_manager.update_whitelist_and_templates()` publishes the local artifact pair first, then calls `client_protection.sync_active_client_whitelist()`.
4. If lifecycle is ACTIVE, `sync_active_client_whitelist()` builds a Panel/template preview and calls the lifecycle executor.
5. `client_whitelist_lifecycle.enable_or_update()` rebuilds the template plan, compares its fingerprint with the preview fingerprint, preserves the original pre-enable baseline, invokes `whitelist.api._apply_plan()`, verifies resulting templates and writes ACTIVE lifecycle state.

The path therefore has two publication domains (local filesystem and remote Panel) but no single persisted, immutable operation plan joining them.

## 3. Existing mechanisms worth reusing

### Local artifact pair

`lib/routing/whitelist/dlc.py` already contains a journaled two-file transaction:

- `write_expansion()`
- `recover_expansion_transaction()`
- `_tx_stage()`, `_tx_journal_write()`, `_tx_restore()`, `_tx_recover_locked()`
- phase values PREPARED, APPLYING, COMMITTED, ROLLED_BACK, RECOVERY_REQUIRED
- before/after digests, backup and stage names, read-back and rollback verification

The protected pair is the generated artifact and its provenance sidecar. This does not currently bind the artifact bytes to one preview plan.

### Panel template transaction

`lib/routing/whitelist/api.py` already implements template GET/plan/render, backup, before-write comparisons, PATCH, read-back and reverse compensation. It records ambiguous PATCH attempts in the attempted set before sending the request, so compensation is attempted even when the response is lost.

`lib/routing/client_protection.py` fingerprints Response Rules and repeats the check immediately before template PATCH. It also has separate explicit-all-formats and Response-Rules-derived scopes.

`lib/routing/client_whitelist_lifecycle.py` preserves baseline template payloads and distinguishes OFF, APPLYING, ACTIVE, DISABLING and RECOVERY_REQUIRED. Disable and managed-state reconciliation already have preview/confirmation/fingerprint checks.

These mechanisms should be extended rather than replaced.

## 4. Confirmed gaps

1. Preview and build are separate reads. `source_preview()` and `build_whitelist_artifact()` call `_load_generation_manifest()`, `verify_dlc_checkout()` and expansion independently.
2. The current generation reads manifest/provider/override and rule sources through path-based readers. The expansion has no complete immutable input snapshot API.
3. `verify_dlc_checkout()` validates origin, HEAD and clean worktree, but the checkout lock is not held continuously across checkout validation, tag expansion and local publication.
4. RU-zone validation records path, SHA-256 and IPv4 counts, but the bytes are read inside expansion and are not stored as a candidate input.
5. Existing provider config + overrides transaction locks its own files in lexical order. The generation snapshot and DLC checkout have separate locks. There is no documented common lock lease covering the full local candidate snapshot/publication.
6. Existing local artifact journal has its own output lock; it is not ordered with Generation, DLC, provider and override locks.
7. Panel sync is invoked after local publication. The resulting mode may be PARTIAL or RECOVERY_REQUIRED, but the operation has no persisted top-level journal tying local operation ID, candidate digest, Panel plan fingerprint and Panel resource outcome together.
8. Lifecycle state writes are atomic/private, but there is no single lifecycle operation lock spanning enable/update/disable/reconcile. Concurrent entrypoints can observe the same state and race before their respective state-file writes.
9. `ActionPlanV3.ResourceObservation` is checkout-specific (repository/ref/commit/worktree). It does not directly model remote Panel templates. Reuse it only where its semantics are truthful; do not disguise Panel state as a Git checkout. A specialized Client Whitelist plan may be more accurate, while ActionResult/ResourceOutcome remain candidates for normalized reporting.

## 5. Resource and fingerprint inventory

The final plan must include, at minimum:

- Generation selection/config bytes, selected repository/ref, snapshot identity, resolved commit and manifest path/content digest.
- The exact Generation manifest bytes and any tracked generation source bytes actually read.
- DLC repository origin, requested ref, resolved commit, HEAD, dirty state, data root identity and the selected/recursively included tag inputs used by expansion.
- Provider config and provider manifest bytes/digests, including absent/present identity.
- Domain source override exact bytes/digest, private file mode/type and parent directory checks.
- RU-zone source path identity, file type, bounded size, SHA-256, parsed counts and validation result. The current implementation accepts IPv4 only; do not claim IPv6 validation until implementation and fixtures explicitly support it.
- Renderer/schema implementation version, renderer tags and selected output formats.
- Current artifact and provenance sidecar existence/type/mode/size/content digests.
- Current lifecycle state and digest.
- When ACTIVE: Subscription Settings Response Rules delivery fingerprint, selector/Host binding inputs, template UUID/type/field identity, before payload fingerprints, template-plan digest, Sing-box sidecar identity/digest and Panel API observation result.

The plan digest must bind the candidate artifact bytes and sidecar bytes, not just timestamps or source paths.

## 6. Lock inventory and required order

Existing locks observed:

- Generation source snapshot: `generation_source._snapshot_lock(snapshot)`.
- DLC checkout: `protection_manager._checkout_lock(target)`.
- Provider selection: `source_provider_transaction._lock_files(provider_path, override_path)`, which sorts provider/override lock paths lexically.
- Artifact pair: `whitelist.dlc._tx_lock(output)`.
- No lifecycle-wide lock currently serializes enable/update/disable/reconcile.

A common order has not yet been implemented or proven. Before implementation, map every writer to each protected resource and ensure all participating writers honor the same lock names. A lock held only by the new executor does not protect against a writer that ignores it.

Do not hold local file locks across slow Panel network operations. Snapshot/confirm locally, then acquire/revalidate the Panel resource independently immediately before Panel mutation. Preserve manual changes; never overwrite a target whose current fingerprint differs from the confirmed plan.

## 7. Required target stages

1. Observe all local and (when ACTIVE) Panel inputs.
2. Build an immutable candidate containing exact artifact and provenance bytes, plus template plan identity when relevant.
3. Confirm the full plan digest before any mutation.
4. Revalidate under the agreed local resource locks; compare all local identities/digests to the candidate.
5. Publish the exact candidate artifact + sidecar through the existing local transaction; read both back.
6. Independently revalidate Panel delivery/template observations and apply only the exact matching plan.
7. Verify Panel read-back and lifecycle state.
8. On definite Panel failure after local success, return PARTIAL and retain the new local artifact. Do not automatically delete it.
9. On ambiguous API outcome or failed compensation, return RECOVERY_REQUIRED, retain backup/journal/evidence and block blind retry.
10. Report independent resource outcomes and recovery references.

Cross-filesystem/remote-API atomicity must not be claimed.

## 8. Test baseline and required additions

Related existing suites:

- `python3 tests/domain-sources.py`
- `python3 tests/client-protection.py`
- `python3 tests/whitelist-renderers.py`
- `python3 tests/whitelist-api.py`
- `python3 tests/subscription-settings.py`
- `python3 tests/routing-protection-manager.py`
- `python3 tests/source-provider.py`

Required new specialized regression coverage includes every source mutation after preview, candidate immutability, stale local artifact/sidecar, Response Rules and template drift, definite and ambiguous Panel failures, rollback failure, retry after recovery-required, lock contention/deadlock, idempotency, foreign-resource preservation, enable/update/disable/reconcile and partial outcomes.

The task owner prohibited edits to `tests/ci-fast.sh`, `tests/ci-integration.sh` and `tests/test-manifest.json`. Therefore the new specialized test must be run directly and its exact invocation handed to the integrator for CI registration after ownership is coordinated.

## 9. Baseline CI evidence

Before Client Whitelist changes, exact integration HEAD `7e55e49f06ba66af46ebbed71ef15cd4091fd4eb` had successful baseline workflows:

- Push shell checks #49908558217: Fast/static SUCCESS; Integration/filesystem SUCCESS.
- PR shell checks #49908572343: Fast/static SUCCESS; Integration/filesystem SUCCESS.
- PR Migration/API fixtures #49908572361: migration-api-fixtures SUCCESS.

These runs validate the pre-task integration baseline only. They are not acceptance evidence for the implementation branch.

## 10. First implementation slice: immutable candidate primitive

Added `lib/routing/client_whitelist_candidate.py`:

- Frozen `FileFingerprint` and `ClientWhitelistCandidate` dataclasses.
- Bounded no-follow regular-file observation with path/device/inode/mode/content identity, mtime/ctime change metadata and read-time mutation checks. ctime catches an ABA write/restore even when content and inode return to the same values.
- Explicit present/absent observations, so a file appearing after preview invalidates the plan.
- Canonical JSON digest over operation ID, input observations, exact artifact bytes and exact sidecar bytes.
- Base64 serialization so the exact publication bytes survive a preview/confirmation boundary.
- Exclusive, no-overwrite candidate persistence under an operator-owned mode-0700 directory; candidate files must be mode 0600 and are read back after fsync.
- Revalidation helper that compares every input observation and fails closed on drift. It deliberately does not acquire locks; the caller must hold the agreed locks.

Added `tests/client-whitelist-candidate.py` covering stable round-trip, exact output bytes, changed input, absent-to-present drift, tampered candidate digests, symlink rejection, exclusive persistence, private-file checks and ABA write/restore detection.

Added a narrowly scoped workflow `.github/workflows/client-whitelist-candidate.yml` to execute this specialized test without modifying the shared CI runners or `tests/test-manifest.json`.

### Evidence

- Candidate regression workflow #49913729392 on `b70a97b3fa4dddad6f30aa5a74167ea0360c4e33`: SUCCESS.
- Candidate regression workflow #49913972767 on `1c7d42436391b58945234a39c1fe00c6d3f01789`: SUCCESS.
- Candidate regression workflow #49914722034 on `4e7344d1f1ac36372d0a27b2387ba21353e1d029`: SUCCESS, including the ABA regression.
- Full shell workflow #49914270904 on `4a84e08dae482ec7203e882d5cc26a40888648ab`: Fast/static SUCCESS and Integration/filesystem SUCCESS.
- Full shell workflow #49914722052 for the latest implementation HEAD `4e7344d1f1ac36372d0a27b2387ba21353e1d029` is pending at the time this checkpoint was updated; no latest-HEAD full-CI success is claimed.

This slice is a reusable primitive only. It does **not** yet capture the actual Generation/DLC/provider/RU-zone inputs, prepare the candidate from `ExpandedClientList`, persist it through the real preview UI, or apply its bytes through the current local artifact transaction. It therefore does not close WL-01 or WL-02.

## 11. Current status and remaining acceptance

- [x] Exact source HEAD recorded.
- [x] Dedicated branch created from the exact integration HEAD.
- [x] Profiled the actual call chain and existing transaction helpers.
- [x] Reviewed existing Client Whitelist tests and current baseline CI.
- [x] Added immutable candidate data model, exact-byte binding and bounded observation helpers.
- [x] Added isolated candidate regression tests.
- [x] Executed specialized regression workflow successfully on the current implementation HEAD.
- [x] Completed a source-file whitespace scan on all four changed files; no trailing whitespace was found. This is not a substitute for `git diff --check`, which remains unexecuted locally.
- [ ] Implement all-input capture from the actual Generation/DLC/provider/override/RU-zone/renderer sources.
- [ ] Integrate candidate creation into the real preview path and bind operator confirmation to its digest.
- [ ] Define and implement a lock order honored by every participating writer.
- [ ] Apply exact candidate bytes and perform local read-back.
- [ ] Separate Panel sync into independently journaled/observable resource outcome.
- [ ] Add lifecycle lock and recovery/ambiguous API semantics.
- [ ] Add specialized regression tests and run them.
- [ ] Run all related existing tests, `bash tests/ci-fast.sh`, `bash tests/ci-integration.sh`, and `git diff --check` on the exact final implementation commit.
- [ ] Register tests with the integrator (not in this branch's ownership scope).
- [ ] Create a Draft PR to `feature/mtproxyl-haproxy-nginx-inspector` only after implementation has meaningful code and honest test evidence.

### Execution environment limitation

The available container still has no checkout of this repository and DNS resolution for `github.com` is unavailable. GitHub API access and hosted GitHub Actions are available. The specialized candidate test has executed on a hosted runner, but local Python execution, filesystem fault-injection of the full workflow, `git diff --check` and the complete Fast/static + Integration suites on the latest implementation HEAD remain pending. This is an execution limitation, not a passing result.

No production API mutation, live Panel template change, production VPS action or Client Whitelist enable/disable was performed.
