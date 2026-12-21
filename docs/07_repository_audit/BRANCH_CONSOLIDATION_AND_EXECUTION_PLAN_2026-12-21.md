# Branch consolidation and roadmap execution plan

**Date:** 2026-12-21  
**Repository:** `brusvv/server-deployment`  
**Status:** Proposed execution plan; no branch merge or deletion is authorized by this document.  
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Integration HEAD at planning snapshot:** `f86896a2bec9b007b677082a3578b5ee781ccdf5`

This document contains two coordinated plans. Plan 1 reduces parallel work without losing unique commits or bypassing safety gates. Plan 2 defines the order of work after consolidation, using the defect backlog and the refactoring roadmap as the source of truth.

---

## Plan 1 — Consolidate active branches into one integration line

### 1.1 Target topology

Target steady-state topology: **one integration branch plus no more than two blocked feature branches**.

1. `feature/mtproxyl-haproxy-nginx-inspector` — only integration/trunk working branch.
2. `feature/ownership-provenance-lifecycle` — retained only while the Ownership P0 VM acceptance and explicit merge prohibition remain unresolved.
3. `feature/client-whitelist-transaction-lifecycle` — retained only while its combined lifecycle, Panel and Ownership acceptance gates remain open.

All other short-lived implementation, test, dependency and documentation branches should be merged and deleted, or closed and deleted after unique commits have been accounted for. A temporary fix branch may exist during a batch, but it should not become another long-lived workstream.

The `main` branch is not the active integration target. Do not move the project back to `main` as part of this cleanup.

### 1.2 Current branch/PR disposition

The GitHub snapshot returned 23 remote branches and 17 open PRs. Recent PR activity is concentrated on 2026-12-20 and 2026-12-21. The following is the proposed treatment of the active set.

| PR | Branch | Current evidence | Consolidation decision |
|---|---|---|---|
| #47 | `fix/p0-uninstall-bootstrap-boundary` | Exact HEAD `c5636c488a534a891edb81c93466977256f01c30`; push #50751712913 and PR #50751718257 passed Fast/static and Integration/filesystem | First P0 merge candidate, after rechecking exact HEAD/base and rerunning CI if either moved |
| #48 | `test/backup-restore-fixtures-in-ci` | Exact HEAD `24b80ee3847194a3c3fb83cb832e5c67139e750c`; push #50750677066 and PR #50750683938 passed | Merge after #47; adds seven transaction-level fixture suites to Integration CI, without enabling Restore Apply |
| #43 | `fix/aud06-oci-json-duplicate-keys` | Exact HEAD `5f347151110b0028d9f98362ad23ac3efa3bd701`; push #50723592292 and PR #50723596268 passed | Independent AUD-06 fix; merge after exact diff/base review |
| #44 | `feature/aud06-common-lock-producer` | Exact HEAD `32c23b1854af05016c0a44ffa1554bca4bc3f96b`; push #50724951875 and PR #50724961158 passed | Merge before #46; keep its branch until the stacked dependant is retargeted |
| #46 | `feature/aud06-compose-preinstall-gate` | Exact HEAD `7c0a333ac05a1670e7b877b47e4e521640ff3307`; push #50747722960 and PR #50747730287 passed; PR base is #44's branch | Stacked merge only: merge #44, retarget #46 to integration, verify its diff contains only #46's changes, rerun CI, then merge |
| #40 | `feature/source-intelligence-quality-layer` | Exact HEAD `417afee1e534fae3642c7f20e3ddfc3517557bba`; push #50722127719 and PR #50722131791 passed | Optional independent merge after read-only scope review; reject or split any mutation path not covered by its stated contract |
| #45 | `docs/current-refactoring-checkpoint-2026-12-21` | Current docs branch HEAD at planning time `90e85f70dafcaf94fc701094ef01f0fedbd05cf5`; push #50752160051 and PR #50752166243 passed | Update this PR with the present plans and accurate statuses; merge near the end of the consolidation batch |
| #49 | `fix/aud06-egamesapi-source-self-update-pin` | HEAD `d0643e4d6d5b5b68b87994702943383fcbd2834b`; Fast/static passed but Integration/filesystem failed on push #50752948561 and PR #50752998169 | Not merge-ready. Repair the patcher/fixture anchor mismatch, include the separately identified transitive helper pin, add regressions, and require fresh exact-HEAD push and PR CI |
| #35 | `feature/ownership-provenance-lifecycle` | Exact HEAD `3533f5ab105ebcdd0d7653ebb16518632c08088b`; source CI passed | Keep separate. The existing Ownership runbook prohibits merge; VM-01…VM-08 are NOT RUN. Do not override that restriction as part of branch cleanup |
| #36 | `feature/client-whitelist-transaction-lifecycle` | Exact HEAD `2795c095ce6ae061c79ef18a08bfc7325957887a`; candidate, push and PR regressions passed | Keep separate until full concurrency/fault, Panel outcome and Ownership reconciliation acceptance passes |
| #38 | `feature/client-whitelist-transaction-lifecycle` to `integration/workstreams-candidate` | Candidate integration PR; not based on the canonical integration branch | Do not merge candidate output into trunk. Compare its unique commits/files with #36; migrate only demonstrably unique value, then close as superseded |
| #39 | `integration/workstreams-candidate-wl-reconciled` to `integration/workstreams-candidate` | Candidate Ownership/Whitelist reconciliation PR | Do not merge the candidate branch wholesale. Audit its unique commits against #35/#36 and the canonical integration HEAD; port only missing, reviewed changes into the appropriate canonical feature branch |
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` to `feature/sni-cutover-manager-design` | Its head is the integration branch itself; it is not a normal feature-to-integration PR | Do not merge it into the SNI design branch to reduce branch count. Reclassify/close only after confirming that the design branch contains no unique SNI work that must be ported to the roadmap |
| #34 | `docs/parallel-agent-handoff-2026-12-17` | Older handoff/documentation branch; superseded by #45 | Compare unique documentation commits, port only missing content, then close/delete if superseded |
| #15–#17 | Older installer-menu, MTProxyL inspector and SNI design branches | Not part of the 20–21 December active batch | Keep out of this merge wave. Perform a separate ancestry/unique-commit audit before closure or deletion |

PRs #32 and #41 are already merged; do not reintegrate them. PR #37 is closed and its merge commit created the old candidate branch, not the canonical integration branch.

Branches with no corresponding recent open PR, including `feature/client-whitelist-all-input-plan`, `feature/domain-route-inspector-mvp`, `feature/installer-menu-routing-protection`, `feature/mtproxyl-runtime-inspector`, `feature/remnawave-user-migration`, `feature/sni-cutover-manager-design`, and `fix/warp-local-panel-api`, belong to the legacy/orphan audit. Do not delete them until their last commit date, unique commits and dependency relationships have been checked.

### 1.3 Merge order

All merges must be serial, not parallel. Immediately before each merge, re-fetch PR metadata and verify the exact base SHA, head SHA, mergeability and both required CI workflows.

**Wave A — P0 and test safety**

1. #47 — privileged uninstall bootstrap trust boundary.
2. #48 — make the seven existing Restore transaction fixture suites part of required Integration CI.
3. Re-run the complete integration CI on the resulting integration HEAD.

**Wave B — independent dependency correctness**

4. #43 — reject duplicate JSON keys in OCI registry responses.
5. #44 — merge the atomic dependency lock producer.
6. Retarget #46 from `feature/aud06-common-lock-producer` to the updated integration branch. Verify the retargeted PR diff has no missing producer changes and no unrelated files.
7. #46 — merge the read-only rendered-Compose digest gate.
8. Re-run all affected dependency and integration suites on the new integration HEAD.

**Wave C — independent read-only and documentation work**

9. #40 — only after code review confirms the read-only boundary.
10. #45 — after this plan and the current roadmap/backlog statuses are committed to the docs branch.
11. Re-run Fast/static and Integration/filesystem on the final docs PR HEAD.

**Wave D — eGamesAPI source pin**

12. Repair #49's failing Integration fixture. The observed failure is `AssertionError: HEADING: Установка Remnawave`, followed by `expected exactly one patch anchor, found 0` from `egamesapi-prefill.py`. The current PR branch does not contain a verified passing run for the proposed self-update patch.
13. Add a fixture that exactly represents the upstream source configuration and verifies the patcher output. Pin the separate `distillium/remnawave-backup-restore` helper and its own updater URL to a separately verified commit; do not claim this is done until that code and its tests are present on the PR head.
14. Merge #49 only after exact-head push and PR Fast/static + Integration/filesystem success and review of all source URLs touched.

After each merge, update the integration SHA, run required CI on that exact integration HEAD, and only then proceed. If the base advances unexpectedly or a head changes, stop and re-evaluate the diff; never force-push or merge against a stale SHA.

### 1.4 Branch deletion rules

A branch is deletable only when every condition below is met:

- Its PR is merged, or its PR is explicitly closed after the unique commits have been preserved or formally declared obsolete.
- GitHub comparison proves that every required commit is an ancestor of the canonical integration branch, or that its unique changes have been ported and independently verified.
- No open PR uses that branch as a head or base. This is especially important for #44 while #46 remains stacked on it.
- No runbook, release process, VM runner or downstream feature branch pins that branch name or its SHA.
- The resulting integration HEAD has the required CI green.

Do not delete #35 or #36 under this plan. Do not delete the candidate integration refs until the #38/#39 unique-commit audit is complete. Do not delete legacy/orphan branches merely because their names look old.

### 1.5 Exit criteria for Plan 1

- One canonical integration branch is the only merge target.
- Only Ownership #35 and Client Whitelist #36 remain as long-lived blocked feature branches.
- Every other active branch is merged or closed with unique changes preserved.
- Candidate integration branches are retired only after their unique commits have been accounted for.
- No P0/P1 item disappears from the defect backlog during consolidation.
- The latest integration HEAD has green Fast/static and Integration/filesystem CI.

---

## Plan 2 — Execute the roadmap in the consolidated branch

### 2.1 Documentation authority

Keep `docs/05_quality/DEFECT_BACKLOG.md` as the defect/task register and `docs/07_repository_audit/REFACTORING_ROADMAP.md` as the ordered execution plan. The new consolidation plan is the branch-topology/merge authority.

Do not rewrite historical roadmap checkpoints in-place. Add one clearly marked current execution section and mark older sections as historical/superseded where their statuses conflict with the latest exact-HEAD evidence.

### 2.2 Ordered implementation phases

| Order | Workstream | Required output | Exit gate |
|---|---|---|---|
| 0 | Integration baseline and documentation | One canonical branch; updated backlog, roadmap, P0 plan, dependency contract and branch inventory | Exact HEAD recorded; no unaccounted unique commits; Fast/static and Integration/filesystem pass |
| 1 | P0 uninstall and ownership | Integrate #47; complete Ownership ledger/provenance, non-adoption and recovery lifecycle; preserve component-removal fail-closed state | Ownership source acceptance plus separately authorized VM-01…VM-08 acceptance; no production VPS test |
| 2 | AUD-06 dependency reproducibility | Complete common lock producer, all selected dependency resolvers, OCI digest binding for every Compose variant, APT snapshots/package versions, Telemt pin, eGamesAPI and transitive helper pins, installer preflight enforcement, post-install read-back and provenance persistence | No mutable/unlisted selected input reaches install; lock is atomic and retained; installed RepoDigest/package/source matches lock; rollback is tested |
| 3 | Client Whitelist and Client Protection | Complete WL-01…WL-04 acceptance, all input fingerprints, transaction/rollback behavior, Panel result reconciliation, Ownership lifecycle integration and concurrency/fault tests | Full candidate regressions, concurrent-process tests, injected failures, Panel contract tests and Ownership acceptance all pass |
| 4 | Routing control plane and Source Updates | Reconcile source selection, pinned DLC/source updates, GeoIP transaction lifecycle, generation-source provenance and partial-outcome recovery | Read-only plan is stable; mutation has ownership, journal, revalidation, read-back and recovery; no unmanaged resource adoption |
| 5 | Ingress and network lifecycle | MTProxyL, HAProxy, Nginx, PROXY Protocol, SNI cutover, certificates/ACME, Telemt and Remnawave integration | Listener/sender/receiver contracts, real upstream compatibility, rollback and runtime tests; mocked protocol results are not called production acceptance |
| 6 | Backup/Restore transactional Apply | Implement the remaining Batch C apply boundary: expected-inode CAS, descriptor-bound no-follow publication, independent durable journal witness, full rollback/recovery and bounded resource ordering | Restore remains DISABLED until adversarial tests and separate disposable-VM hard-reset/crash acceptance pass; backups and secrets are preserved |
| 7 | Remnawave API and installer recovery | Complete API token lifecycle, initial install hand-off, repeat-installer guard, Nginx-only managed flow and recovery from partial installation | API fixtures, repeat invocation tests, partial-failure recovery and exact-head CI pass |
| 8 | CLI/TUI/dispatcher convergence | Align action contracts, result models, navigation and confirmation/revalidation across CLI and TUI | Every mutating action uses the same validated plan/execute/result/recovery contract; no UI-only bypass |
| 9 | Final acceptance and release readiness | Disposable-VM matrix for Ownership, install, upgrade, failure recovery, Backup/Restore and network ingress | Runner and fixture CI pass first; separate user authorization for VM execution; production rollout only with tested rollback plan |

### 2.3 Hard dependencies and non-negotiable gates

- Ownership and provenance must precede any operation that deletes, adopts or recovers an external resource.
- AUD-06 must provide a complete immutable selection before changing production Compose or package installation behavior. The current Compose gate is read-only and is not an installer enforcement mechanism.
- Client Whitelist apply must preserve its deterministic resource lock order and release the candidate lock before Panel lifecycle synchronization; concurrency acceptance must cover both processes and failure paths.
- Restore Apply remains disabled until the blockers in `BACKUP_RESTORE_SAFETY_BLOCKERS_ADR.md` are addressed and a disposable-VM acceptance decision is made.
- No disposable VM execution is allowed until the VM Runner's local fixture tests, adversarial review and exact-head CI pass. No production VPS is a test environment.
- A mocked registry, fake Panel, protocol fixture or local filesystem test must be labelled by its actual evidence level; it cannot be reported as production runtime acceptance.

### 2.4 Required documentation updates

During Plan 1 and at each roadmap milestone, update the following in the same PR as the accepted code or in the documentation PR immediately following it:

1. `docs/05_quality/DEFECT_BACKLOG.md` — authoritative P0/P1/P2 status, owner PR, blocking reason, exact HEAD and evidence links.
2. `docs/07_repository_audit/REFACTORING_ROADMAP.md` — current phase/order, dependencies, completed and blocked gates, next bounded batch.
3. `docs/07_repository_audit/P0_LIFECYCLE_SAFETY_PLAN.md` — uninstall bootstrap status, Ownership gate, Restore-disable rationale and VM acceptance status.
4. `docs/07_repository_audit/DEPENDENCY_LOCK_CONTRACT.md` — exact resolver/producer/gate/source-pin coverage and remaining mutable dependencies.
5. `docs/05_quality/OWNERSHIP_DISPOSABLE_VM_ACCEPTANCE_RUNBOOK.md` and runner/evidence schema — exact source/harness SHA, VM-01…VM-08 evidence and recovery/cleanup criteria.
6. `docs/07_repository_audit/BACKUP_RESTORE_SAFETY_BLOCKERS_ADR.md` and disposable-VM acceptance doc — expected-inode CAS, journal witness, Apply disablement and hard-reset evidence.
7. The test manifest and CI docs — exact test names, suite, evidence level, runtime requirements and timeout.

### 2.5 Readiness accounting

Maintain separate figures and never conflate them:

- **Integrated readiness:** only functionality present on the canonical integration branch with exact-head CI.
- **Potential readiness:** accepted source work on non-integrated PR branches, reported separately.
- **P0/P1/P2 completion:** task-level disposition from the defect backlog, not PR count.
- **Runtime acceptance readiness:** runner and test-matrix preparation; it remains distinct from runtime acceptance actually executed.

Recalculate readiness only after merged batches and their integration CI. Do not increase integrated readiness when a Draft PR merely passes its own branch CI.

### 2.6 Definition of done

The roadmap is complete only when required P0/P1 work is integrated, all required CI passes on the exact integration HEAD, all operations have explicit recovery semantics, dependency provenance is reproducible, documentation matches code, disposable-VM acceptance has been separately authorized and passed, and the final production rollout has a verified rollback plan.

