> **Historical archive notice:** Imported from `reconcile/ownership-whitelist-lifecycle-2026-12-22` during branch consolidation on 2026-12-27. This document preserves provenance and historical evidence only. It is not a statement of current implementation, CI, review, or runtime acceptance. Verify current source and exact-head evidence before relying on any procedure.

## 56. Client Whitelist artifact-pair recovery drift guard — 2026-12-23

This checkpoint records the P2 finding and remediation in consolidated PR #70. It does not declare Ownership/Client Whitelist integrated or runtime-accepted.

### Exact candidate and CI

- Canonical Integration remains `feature/mtproxyl-haproxy-nginx-inspector` at `b64b89dbf2c6aef7646f98dc8784cd0ed06887d9`.
- PR #70 branch: `reconcile/ownership-whitelist-lifecycle-2026-12-22`.
- Code/test candidate reviewed for the P2 change: `015c876726a37765d3cb93811f36e37cb9045838`.
- Exact Push workflow run [51260052329](https://github.com/brusvv/server-deployment/actions/runs/51260052329): **Fast/static SUCCESS** and **Integration/filesystem SUCCESS**.
- Fast/static log confirms `Test manifest valid: 107 tests, 20 required coverage items` and `Client Whitelist candidate preview/apply transaction tests passed.`
- The new regression is now included in `tests/ci-fast.sh` (syntax/compile list and execution) and `tests/test-manifest.json` as `client-whitelist-artifact-pair-transaction`, evidence level `local_fixture_and_fault_injection`.
- No separate Pull Request-event run was returned for this SHA; the Push workflow is explicitly associated with PR #70 and contains both required jobs.
- PR base metadata remains stale at `fd20e82...`; live canonical is `b64b89...`. Compare remains diverged with 7 commits behind and GitHub reports `mergeable=false`. A later merge-based reconciliation is required; no rebase, force-push or canonical update was performed.

### P2 finding: refuse to restore over drifted artifact pairs

Codex identified that an interrupted Client Whitelist transaction in APPLYING, or a terminal COMMITTED journal after cleanup failure, could fall through to `_tx_restore` even after an operator changed either artifact target. That path risked replacing the changed file with the old backup.

The current candidate changes `lib/routing/whitelist/dlc.py`:

- `_tx_recover_locked()` reads both live artifact and sidecar fingerprints before any rollback write.
- For APPLYING and RECOVERY_REQUIRED, each target must match its journaled before- or after-image. A third digest on either member aborts recovery before either member is changed, leaves both live targets intact, marks the non-terminal journal RECOVERY_REQUIRED and preserves the journal for manual recovery.
- Before a target that remains at its after-image is restored, the corresponding before-image backup must exist and hash to the journaled digest. Both required backups are preflighted before the first compensating write.
- `_tx_restore()` independently re-reads the target immediately before unlink/replacement. A target already at its before-image is a no-op; a value other than the recorded before/after digest is rejected.
- COMMITTED is terminal: cleanup occurs only when both targets still match their after-images. Any drift preserves both targets and the COMMITTED journal; it is never converted into a rollback instruction.
- ROLLED_BACK is terminal: cleanup occurs only when both targets match their before-images. Any drift preserves the targets and journal.
- This is fail-closed for cooperating writers under the ordered pair lock; the immediate per-target read narrows races with uncoordinated path changes, but does not claim a kernel-level atomic compare-and-swap against a hostile concurrent filesystem actor.

Regression cases added to `tests/client-whitelist-transaction.py`:

1. APPLYING with after-image artifact plus foreign sidecar: recovery changes neither file and records RECOVERY_REQUIRED.
2. COMMITTED with foreign artifact plus expected sidecar: recovery changes neither file and keeps COMMITTED.
3. ROLLED_BACK with foreign artifact plus before-image sidecar: recovery changes neither file and keeps ROLLED_BACK.
4. Valid interrupted APPLYING pair: both before-images are restored and the journal is removed only after successful recovery.
5. Corrupt required rollback backup: pair preflight fails before the first compensating write; both after-images remain intact and journal is RECOVERY_REQUIRED.

The review finding is answered in PR #70 comment `7981359892`; a fresh Code Review and separate Security Review were requested on exact code/test HEAD `015c876...` (comments `7981338572` and `7981339532`). At this checkpoint, the Code Review summary is RUNNING on `015c876...`; no separate Security Review result/status has been returned. Do not resolve the P2 review thread or mark the PR Ready until the independent review confirms the fix.

### Acceptance boundary and integration

- Offline source/fixture tests and exact Push CI: PASS on `015c876...`.
- Disposable VM Ownership VM-01…VM-08: NOT_RUN / BLOCKED; no isolated Ubuntu Server 24.04 systemd VM is available here.
- Joint Ownership + Client Whitelist acceptance: NOT_RUN / BLOCKED.
- Live Panel and systemd acceptance: NOT_RUN.
- Docker read-back: NOT_RUN.
- Production acceptance: NOT_RUN and prohibited. No VPS, Docker, systemd, nftables, Remnawave Panel, Node or live traffic mutation was performed.
- PR #70 remains OPEN / Draft and is not mergeable against the stale base. PR #35 and #36 remain closed without merge; their unique commits remain ancestors of #70 and their branches must be preserved until canonical ancestry is verified after integration.

### Readiness accounting

Integrated weighted readiness remains **53.88% (uncertainty 51–57%)**. These changes remain unmerged in PR #70 and contribute no integrated uplift. Potential readiness is not raised until exact-head independent Code/Security review and required runtime gates are complete. Runtime acceptance remains **15%** in the existing model.
