# Branch consolidation and roadmap execution plan

**Date:** 2026-12-21  
**Repository:** `brusvv/server-deployment`  
**Status:** Execution in progress; earlier tables are historical planning snapshots. The authoritative execution record is appended below.  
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




## Execution checkpoint — 2026-12-21 (authoritative)

The planning-time snapshot above is historical. This section records the live GitHub execution state and supersedes older PR/branch statuses in the planning tables.

### Canonical integration

- Branch: feature/mtproxyl-haproxy-nginx-inspector
- Current HEAD: 965f1ac85db5618b41597a2e427c2531779d9e7a
- The repository had 27 remote branches and 10 open PRs at this checkpoint.
- No branch refs have been deleted. GitHub MCP in this execution session exposes reads, branch creation, merges and CAS ref updates, but no delete-ref/delete-branch operation. Safe deletion candidates are recorded below for a separate GitHub UI/CLI cleanup.

### Successfully integrated PRs

| PR | Scope | Merge commit | Exact-head CI | Post-merge CI |
|---|---|---|---|---|
| #47 | P0 uninstall bootstrap trust boundary | 928ab3bf0b71b7210bff16c5f32622bc653a9f40 | 50751718257: Fast/static + Integration/filesystem SUCCESS | 50852113439: both SUCCESS |
| #48 | Seven Backup/Restore fixture suites in Integration CI | 59f24d0dd2df0c19d44bbf7dce40fed474207461 | 50750683938: both SUCCESS | 50852508207: both SUCCESS |
| #43 | OCI JSON duplicate-key rejection | eecdf09a212c4c7be1fac95d9f2216d9c848842a | 50723596268: both SUCCESS | 50852981850: both SUCCESS |
| #50 | Common dependency-lock producer; preserves #43 and #48 overlaps | b9ac364cb16c7f415960caa58c42c6776409002a | 50853586454 and 50853647654: both jobs SUCCESS | 50854563468: both SUCCESS |
| #51 | Read-only Source Intelligence quality layer (original #40) | 9364aa0add95efca13b270ca83db9eb95fab7ec0 | 50855038294, 50855074938 and Source Intelligence 50855038318/50855074892: SUCCESS | 50855709541: both SUCCESS |
| #52 | Read-only Compose dependency-lock pre-install gate (original #46) | 64353673cd5d52c3cf2a2fb78355e7a340b129c2 | 50855959089 and 50856011542: both SUCCESS | 50856447951: both SUCCESS |
| #53 | eGamesAPI and transitive Backup/Restore helper immutable source pins (original #49) | 965f1ac85db5618b41597a2e427c2531779d9e7a | 50857874800 and 50857970057: both SUCCESS; Source Intelligence 50857874801 SUCCESS | 50858464905: both SUCCESS |

All merges were ordinary merge commits with expected source HEADs; semantic reconciliation branches retained the original PR branch HEADs as additional parents. No force-push was used. #44 was closed as superseded by #50; #40 and #46 were superseded by #51 and #52; #49 was recognized as merged through #53's second parent. Their original commit histories remain reachable.

### Remaining open workstreams and restrictions

- PR #35 Ownership: OPEN, branch head 3533f5ab105ebcdd0d7653ebb16518632c08088b. Do not merge. VM-01…VM-08 remain NOT RUN; runner/code/fixtures and runbook work may continue. Disposable-VM execution requires a separate user decision. Never use production VPS.
- PR #36 Client Whitelist: OPEN / Draft, branch head 2795c095ce6ae061c79ef18a08bfc7325957887a. Not integrated. Preserve WL-01…WL-04 and all nine joint Ownership/Whitelist acceptance scenarios. Candidate PRs #38/#39 are not trunk integration paths; do not merge them or candidate history wholesale.
- PR #38/#39: OPEN candidate PRs to integration/workstreams-candidate. Keep both candidate branches until semantic extraction is complete.
- PR #34: historical parallel-agent handoff documentation; source commits are preserved in the documentation reconciliation. Keep until the updated docs PR is accepted.
- PR #45: branch-consolidation and roadmap documentation; source commits are preserved in the documentation reconciliation. Keep until the updated docs PR is accepted.
- PR #15–#18: open legacy installer-menu / MTProxyL runtime / SNI chain. #18 has canonical integration as its head and SNI design as its base; do not merge it in that direction or delete the base branches until their unique changes have been reviewed.
- PR #32: closed/merged at 73000da723a5c9ae449f259f6ec5e33139f90ce6. This does not enable Restore Apply.

### Branch cleanup disposition

The following source refs have no unique code delta against the integrated history and can be considered for deletion after a fresh compare and confirmation that no external/local agent checkout depends on them:

- feature/aud06-common-lock-producer
- feature/aud06-compose-preinstall-gate
- feature/source-intelligence-quality-layer
- fix/aud06-egamesapi-source-self-update-pin
- fix/aud06-oci-json-duplicate-keys
- fix/p0-uninstall-bootstrap-boundary
- test/backup-restore-fixtures-in-ci
- integration/aud06-common-lock-producer-reconciled-2026-12-21
- integration/aud06-compose-preinstall-gate-reconciled-2026-12-21
- integration/source-intelligence-reconciled-2026-12-21
- integration/aud06-egamesapi-backup-helper-pin-2026-12-21

Do not delete: canonical integration; Ownership and Client Whitelist branches; integration/workstreams-candidate and integration/workstreams-candidate-wl-reconciled; feature/client-whitelist-all-input-plan; the open PR #15–#18 dependency chain; docs/parallel-agent-handoff until its updated checkpoint is accepted; main; fix/warp-local-panel-api; feature/remnawave-user-migration. Keep integration/ownership-client-whitelist-reconciliation until its purpose and references are explicitly retired.

### Workstream state and next order

1. **P0 Ownership:** continue static/adversarial runner and code review only. The merge and disposable-VM gates remain closed.
2. **AUD-06 P1:** implemented/CI-green source milestones now include duplicate-key rejection, common lock production, Compose lock validation and eGamesAPI/helper source pinning. Still OPEN: all Compose variant image resolution and digest-bound rendering; installer gate wiring; Git/archive/APT source acquisition and APT snapshots; Telemt artifact pin; post-install RepoDigest/package provenance read-back. Source Intelligence remains read-only, not an updater.
3. **Client Whitelist P1:** reconcile only missing WL changes from #39, preserve nested recovery lock, sealed-bundle retry, post-sync lifecycle CAS, Response Rules format binding, lock parity, artifact-pair recovery and cleanup-failure recovery; run all nine joint scenarios on one exact HEAD after its dependencies are accepted.
4. **Routing control plane:** unify source/provider lifecycle, provenance, immutable inputs, preview/apply transaction and recovery; retain v2fly, RoscomVPN and custom DLC source selection without enabling unaccepted writer paths.
5. **Ingress:** converge MTProxyL/HAProxy/Nginx installer, CLI and runtime health contracts, with fixture coverage before runtime acceptance.
6. **Backup/Restore:** keep Apply disabled until expected-inode CAS, independent durable journal witness, descriptor-relative staging/apply, rollback/recovery fault injection and disposable-VM hard-reset acceptance all pass.
7. **Remnawave API/installer:** resolve token provisioning and consumer assertion retry/prompt loops; require exact-head CI and recovery tests.
8. **CLI/TUI/dispatcher:** converge action registry, ActionPlan/ActionResult, read-only preview and mutating lifecycle only after their underlying transactions are accepted.
9. **Final release:** full CI, adversarial review, complete P0/P1/P2 audit, runtime and disposable-VM gates, documentation and rollback/release checklist.

Keep the distinctions IMPLEMENTED, TESTED, CI_GREEN, RUNTIME_ACCEPTED and RELEASE_READY. CI-green source code is not runtime acceptance.


---

## Post-documentation-merge checkpoint — 2026-12-21 (authoritative update)

The earlier execution checkpoint in this file recorded canonical HEAD
\`965f1ac85db5618b41597a2e427c2531779d9e7a\`. PR #54 has since merged the
current-state documentation and advanced the canonical branch to
\`12f64cd5d010eb76abe4e7032ff0f65684924850\`.

- PR #54 merge commit: \`12f64cd5d010eb76abe4e7032ff0f65684924850\`.
- Post-merge run \`50859876728\`: Fast/static — SUCCESS; Integration/filesystem — SUCCESS.
- Original PR #45 and #34 are CLOSED / MERGED by PR #54; their original
  histories remain reachable as additional parents.
- Current inventory after #54: 28 branches and 8 open PRs.
- Open PRs are #15–#18, #35, #36, #38 and #39.

### Current Ownership and Client Whitelist state

- PR #35 current head: \`ebddce124cd4c9b087fa774b13ce299069e91086\`.
  The only change after its earlier implementation HEAD is the runbook
  comparison refresh. Push run \`50860334637\` passes Fast/static and
  Integration/filesystem. The branch remains DIVERGED against canonical:
  276 ahead / 58 behind, merge base \`f86896a2bec9b007b677082a3578b5ee781ccdf5\`.
  PR metadata remains \`mergeable=false / dirty\`; do not merge or rebase it.
  The immutable acceptance-source pin's own compare is documented separately
  in the Ownership VM runbook; do not conflate it with the current PR head.
- PR #36 remains OPEN / Draft at
  \`2795c095ce6ae061c79ef18a08bfc7325957887a\`.
- PR #38 remains candidate-only; PR #39 remains candidate-only at
  \`36274d560d04f95c98cd6dc6e85aff9207d6f21e\`.
- Candidate #39 push/PR shell and immutable-candidate jobs passed on that
  exact candidate head. The nine joint Ownership + Whitelist scenarios remain
  BLOCKED / NOT RUN. See
  \`CLIENT_WHITELIST_CONSOLIDATION_STATUS_2026-12-21.md\`.
- Do not merge candidate history or delete its branches.

### Branch cleanup revalidation

Compared against canonical \`12f64cd5d010eb76abe4e7032ff0f65684924850\`,
the following 14 refs are each exactly 0 commits ahead, with no changed files.
They are cleanup candidates only after confirmation that no external/local
agent checkout depends on them:

| Ref | Ahead | Behind | Changed files |
|---|---:|---:|---:|
| `feature/aud06-common-lock-producer` | 0 | 54 | 0 |
| `feature/aud06-compose-preinstall-gate` | 0 | 49 | 0 |
| `feature/source-intelligence-quality-layer` | 0 | 45 | 0 |
| `fix/aud06-egamesapi-source-self-update-pin` | 0 | 56 | 0 |
| `fix/aud06-oci-json-duplicate-keys` | 0 | 56 | 0 |
| `fix/p0-uninstall-bootstrap-boundary` | 0 | 51 | 0 |
| `test/backup-restore-fixtures-in-ci` | 0 | 56 | 0 |
| `integration/aud06-common-lock-producer-reconciled-2026-12-21` | 0 | 39 | 0 |
| `integration/aud06-compose-preinstall-gate-reconciled-2026-12-21` | 0 | 17 | 0 |
| `integration/source-intelligence-reconciled-2026-12-21` | 0 | 24 | 0 |
| `integration/aud06-egamesapi-backup-helper-pin-2026-12-21` | 0 | 13 | 0 |
| `docs/current-refactoring-checkpoint-2026-12-21` | 0 | 50 | 0 |
| `docs/parallel-agent-handoff-2026-12-17` | 0 | 307 | 0 |
| `integration/docs-consolidation-2026-12-21` | 0 | 1 | 0 |

No ref was deleted. The connected GitHub action set does not expose a
delete-ref/delete-branch operation. Do not simulate deletion by moving a ref.

Keep the canonical branch, Ownership and Client Whitelist refs, both candidate
integration refs, the legacy #15–#18 dependency chain, main,
\`fix/warp-local-panel-api\`, \`feature/remnawave-user-migration\`, and
\`integration/ownership-client-whitelist-reconciliation\` until each has a
separate unique-commit/dependency audit. Do not delete the Owner/Whitelist
candidate branches.

### Implementation order after this checkpoint

1. Continue static Ownership review and runner/runbook hardening; no VM or
   systemd live test until explicit disposable-VM authorization.
2. Preserve #36 Draft and candidate #38/#39 while the nine joint scenarios
   remain NOT RUN.
3. Continue AUD-06 resolver/rendering and installer admission work; do not
   declare the read-only producer/gate or source pins full dependency
   reproducibility.
4. Audit the legacy MTProxyL/SNI chain before merging or deleting any of its
   dependency branches.
5. Keep Restore Apply DISABLED pending its separate transaction and
   disposable-VM acceptance gates.


---

## Post-cleanup live checkpoint — 2026-12-21 (authoritative)

This section supersedes the earlier branch/PR inventory above. It records the
state after the remote branch cleanup and the follow-up audit of the legacy
MTProxyL/SNI chain.

### Canonical and inventory

- Canonical Integration: feature/mtproxyl-haproxy-nginx-inspector.
- Canonical HEAD: 48d59b01c1640e86852a7fdb495a927ea38b38b5.
- Remote branches: **14** (down from 29 after 15 individually verified
  deletions). All 15 deleted refs were checked after deletion and returned
  GitHub API GET 404. No additional refs were deleted in this checkpoint.
- Open PRs after closing superseded #16–#18: **5** — #15, #35, #36, #38, #39.
- No canonical code or commit history changed as part of the branch/PR audit.

### Legacy MTProxyL/SNI PR disposition

PRs #16, #17 and #18 are now CLOSED / superseded, with explanatory comments:

- #16 head feature/mtproxyl-runtime-inspector at
  b014783a6cf30150281cc76b1a72763a675d6d95 is fully contained in
  canonical Integration: compare reports 0 ahead, 0 changed files.
- #17 head feature/sni-cutover-manager-design at
  b61e1bb9a67c2b5613df1110e8aaa9437b0dbc8d is fully contained in
  canonical Integration: compare reports 0 ahead, 0 changed files. Its own
  PR description identifies the initial design as superseded by #18.
- #18 head is canonical Integration itself
  (48d59b01c1640e86852a7fdb495a927ea38b38b5), while its base is the
  older SNI branch. It was a backwards tracking PR, not a feature-to-trunk
  merge candidate, and is now CLOSED / superseded.
- These three branch refs remain present for now. PR closure is not branch
  deletion. feature/domain-route-inspector-mvp must remain while open PR #15
  still uses it as its base.

### PR #15 — legacy Routing Protection / Server Guard

- PR #15 remains OPEN / Draft, head
  feature/installer-menu-routing-protection at
  a8160a6cad32c0be38f8a25b2965937a29a8c05b, base
  feature/domain-route-inspector-mvp at
  40c4adbdc385816fef59ff7c3ddedc6e02bd01a6.
- It contains 285 commits and 53 changed files relative to its old base.
  Compare against current canonical reports 285 ahead / 2460 behind and
  53 changed files; it is not integrated and GitHub reports mergeable=false.
- It contains unique Server Guard Config Profile selection, state-aware
  nftables Guard lifecycle/recovery, Extended+ journaling and management-menu
  behavior. Do not close as obsolete, merge wholesale or delete either branch.
- Next: build a file-by-file reconciliation against canonical, preserving
  later Integration changes in shared files. Use a new reconciliation branch
  from canonical and an ordinary PR. No force-push/rebase of the original
  branch; do not merge until exact-head CI and review pass.

### Ownership and Client Whitelist

- PR #35 remains OPEN / unmerged at
  ebddce124cd4c9b087fa774b13ce299069e91086; GitHub reports mergeable=false.
  Its VM-01…VM-08 acceptance remains NOT RUN. No VM/VPS run without separate
  disposable-VM authorization.
- PR #36 remains OPEN / Draft at
  2795c095ce6ae061c79ef18a08bfc7325957887a; it is the canonical
  Client Whitelist feature branch.
- PR #38 uses the exact same head branch and SHA as #36 but targets the
  candidate base. It is not a second implementation branch; GitHub reports
  mergeable=false. Its two P1 findings are relevant to the shared source head:
  provenance manifest must not be used as the managed Sing-box sidecar, and
  recovery must not reacquire the lifecycle flock while the ordered resource
  locks are held. These findings are not considered resolved on #36.
- PR #39 remains a separate candidate-only reconciliation branch at
  36274d560d04f95c98cd6dc6e85aff9207d6f21e, based on
  integration/workstreams-candidate at
  849ced0305e58915f815213e5332c9dd4bb47e04.
  It contains Ownership context and later Client Whitelist/source-recovery
  corrections, including managed-sidecar/provenance separation and
  candidate-bound post-sync recovery. It must not be merged wholesale into
  canonical or used to silently replace #36.
- Required next action: semantically port the Client Whitelist-only corrections
  from #39 into a reconciliation branch based on #36 (or a canonical-based
  feature reconciliation branch), keep Ownership changes separate, then run
  all nine joint acceptance scenarios on one exact HEAD.
- All nine joint Ownership + Client Whitelist scenarios remain
  BLOCKED / NOT RUN. Fixture CI is not live Panel/systemd acceptance.
- Restore Apply remains DISABLED / NOT ACCEPTED.

### Remaining 14 remote branches — disposition

Keep:
- canonical Integration and main;
- feature/ownership-provenance-lifecycle;
- feature/client-whitelist-transaction-lifecycle;
- integration/workstreams-candidate;
- integration/workstreams-candidate-wl-reconciled;
- feature/installer-menu-routing-protection while #15 is reconciled;
- feature/domain-route-inspector-mvp while it remains #15's base;
- feature/client-whitelist-all-input-plan until its dependencies/unique work
  are audited;
- fix/warp-local-panel-api and feature/remnawave-user-migration until their
  remaining roadmap work is verified.

Potential cleanup after one final dependent-ref check:
- feature/mtproxyl-runtime-inspector;
- feature/sni-cutover-manager-design.
Both are fully contained in canonical and their PRs #16/#17 are closed.
Do not delete them until no open PR, runbook, release or agent checkout
references them and an authorized branch-delete mechanism is available.

### Immediate execution order

1. Reconcile #15's 53-file diff into a canonical-based branch without
   overwriting newer shared Integration behavior.
2. Port #39's Client Whitelist P1 corrections into the #36 workstream while
   excluding Ownership-only changes; retain the nine joint gates as blocked.
3. Keep #35 isolated and finish its offline runner review; VM acceptance only
   after separate authorization.
4. Proceed with GEOIP-01…04 descriptor-relative transaction integration.
5. Continue AUD-06 full Compose resolver/render/enforcement and post-install
   RepoDigest provenance.
6. Fix Remnawave API initial-setup fail-closed behavior and repeat-setup tests.
7. Keep Backup/Restore Apply disabled; finish its CAS/journal/VM gates separately.

CI_GREEN is not RUNTIME_ACCEPTED and neither is RELEASE_READY.


### PR #15 blob-level reconciliation detail — 2026-12-21

A recursive Git tree comparison was made for the old PR base, current PR head and canonical Integration. It found 53 changed paths: 15 new paths absent from canonical; 5 modified paths whose old-base blob still exactly matches canonical; and 33 shared modified paths whose PR-head blob differs from canonical. No changed path is byte-identical between the PR head and canonical. The 33 shared paths need explicit three-way reconciliation; the 15 additions need dependency/review checks; even the 5 base-stable files need semantic review. The exact ref tuple and findings are recorded in the PR #15 conversation. This rules out a wholesale file copy or direct merge.


### PR #15 additional adversarial findings — 2026-12-21

These findings were added to the PR #15 review conversation after inspecting the exact branch source and existing canonical contracts:

1. **Config Profile response shape (P1):** new `get_config_profile()` expects top-level `inbounds`, but canonical `server_guard._get_profile()` and its FakePanel fixture use `{uuid, name, config}` with inbound data nested under `config.inbounds`. The new helper rejects the accepted Panel response shape. Reuse/factor the existing GET contract and validate nested inbounds.
2. **Legacy nftables disable backup (P1):** `inspect_nft_state()` accepts the exact unmarked legacy table/rules form as owned, but `_load_disable_backup()` requires `OWNER_PREFIX`. A Disable backup created from recognized legacy state cannot be restored. Add legacy snapshot support or migrate with explicit identity evidence and test legacy -> disable -> restore.
3. **Live nftables deletion race (P1):** Disable re-reads `latest` before backup, then later deletes `inet rw-guard` unconditionally. A same-named external replacement during backup creation can be deleted. Add lifecycle serialization plus immediate live-table ownership/content revalidation before delete; treat ambiguous state as recovery-required.
4. **Extended+ journal storage boundary (P2):** path-based symlink checks, `fchmod` without `fstat` type/owner/link checks, pathname reads and replace do not meet the existing descriptor-relative resource-store contract. Use pinned directory FDs, no-follow reads, fstat owner/type/link-count validation, bounded read, descriptor-relative publication/fsync, and adversarial race fixtures.

No source changes have been made to #15. All added regressions are fixture-only; no VM/VPS or live firewall/systemd validation is authorized by these comments.


### Follow-up reconciliation PRs — live status 2026-12-21

This section supersedes earlier notes that #57/#58/#59 did not yet exist.

Current inventory after cleanup and creation of focused follow-ups:
- Remote branches: **18**.
- Open PRs: **9**.
- Canonical Integration remains `48d59b01c1640e86852a7fdb495a927ea38b38b5`.
- No follow-up branch has been merged into #36, PR #15, or canonical Integration.

#### Client Whitelist follow-up stack

**PR #57 — managed sidecar binding**
- Branch `fix/client-whitelist-managed-sidecar-binding-2026-12-21`.
- HEAD `4cc4081e2472b3c632f07a77be5e74a2334bef39`.
- Base: `feature/client-whitelist-transaction-lifecycle` at #36 HEAD
  `2795c095ce6ae061c79ef18a08bfc7325957887a`.
- Two files: `lib/routing/source_auto_update.py`,
  `tests/source-provider.py`.
- Both Response Rules and explicit all-five preview paths now use the
  managed Sing-box sidecar; the candidate provenance manifest remains a
  separate digest-bound input.
- Push and PR Fast/static + Integration/filesystem CI: SUCCESS.
- Independent Codex review on this exact HEAD: completed with no findings and
  no unresolved findings.
- PR remains OPEN / Draft; not merged into #36.

**PR #58 — recovery lock release and post-sync CAS**
- Branch `fix/client-whitelist-recovery-lock-cas-2026-12-21`.
- Current HEAD `11a9f90f309f01214a23a9317ae0f0665a71a6f7`.
- Stacked on PR #57 head `4cc4081e2472b3c632f07a77be5e74a2334bef39`.
- Five files: source updater, recovery subprocess test, legacy orchestration
  fixture, Fast CI registration and test manifest.
- Panel lifecycle sync runs outside the updater's overlapping resource locks;
  recovery reacquires deterministic locks and compares the exact original
  journal phase, bundle digest, Panel binding, and immutable disable-baseline
  field presence/value before COMMITTED.
- New schema-v5 promotions persist the immutable original disable baseline.
  Older v5 journals without this field remain eligible only for exact
  PRE_SYNC recovery, never inferred POST_SYNC.
- The bounded subprocess suite exercises real temporary flocks, PRE_SYNC /
  POST_SYNC crash recovery, no repeated Panel mutation after a durable
  post-sync checkpoint, read-only Panel read-back, baseline tampering,
  journal phase/baseline tampering during the unlocked window, payload drift,
  ambiguous Panel result and retry of the same sealed bundle.
- The test is mandatory in Fast/static CI and no longer silently succeeds
  when launched as non-root; CI uses `sudo -n`.
- Push and PR Fast/static + Integration/filesystem CI: SUCCESS on
  `11a9f90f309f01214a23a9317ae0f0665a71a6f7`.
- The new test manifest validates at 84 tests / 20 required coverage items;
  exact PR Fast/static log confirms
  `Source-update recovery bundle integrity, post-sync CAS, and public-entrypoint lock tests passed.`
- Earlier Codex review on `d8dcc07` found a P2 journal phase/baseline
  comparison gap. That finding was fixed in `11a9f90`; a fresh review is
  running on the current HEAD. Do not treat the previous review receipt as
  approval of the new head.
- PR remains OPEN / Draft; not merged into #57/#36.

PR #38 remains OPEN / Draft / candidate-only and still points to the exact
same #36 head, not a separate implementation. Do not close #38 until the #57
and #58 corrections have been deliberately integrated into #36 and the
candidate tracker is no longer needed. All nine joint scenarios remain
BLOCKED / NOT RUN.

#### PR #15 Config Profile follow-up

**PR #59 — nested Config Profile inbounds**
- Branch `fix/config-profile-inspector-nested-inbounds-2026-12-21`.
- HEAD `769cd1a97d5118c1170eb698dfd8bd80a66c403f`.
- Base: `feature/installer-menu-routing-protection` at PR #15 head
  `a8160a6cad32c0be38f8a25b2965937a29a8c05b`.
- Two files: `lib/remnawave_api.py` and
  `tests/remnawave-config-inspector.py`.
- The GET response contract validates the actual shape
  `{uuid, name, config: {inbounds: [...]}}`; the bogus top-level
  `inbounds` requirement is removed and malformed nested shapes are rejected.
- Push and PR Fast/static + Integration/filesystem CI: SUCCESS.
- Independent Codex review on the exact HEAD: running at checkpoint time.
- PR remains OPEN / Draft; not merged into #15.

The other PR #15 blockers remain:
- legacy RU Guard backup restore must support the exact recognized legacy
  snapshot or migrate it to a verifiable owned snapshot before disable;
- Disable must revalidate live nftables table identity/content immediately
  before deleting the same-named table, with a serialized lifecycle;
- Extended+ journal lock/read/write must adopt a descriptor-relative,
  no-follow, fstat-validated storage contract.
The 53-file #15 diff remains unmerged and must be reconciled against
canonical via a file-by-file, canonical-based PR rather than copied wholesale.

### Current branch-count target

The 18-branch count includes the three temporary follow-up branches above.
After #57/#58 are reviewed and integrated into #36 under the normal merge
process, their temporary branches can be retired after dependency checks.
The same applies to #59 after it is accepted into #15's feature workstream.
Do not delete any branch while its stacked PR is open or any downstream PR
uses it as a base.


---

## Latest live refresh — 2026-12-22 00:16 Europe/Berlin

This inventory supersedes earlier counts above.

- Canonical Integration remains `feature/mtproxyl-haproxy-nginx-inspector` at
  `48d59b01c1640e86852a7fdb495a927ea38b38b5`.
- Current remote branch count: **18**.
- Current open PRs: **9** — #15, #35, #36, #38, #39, #56, #57, #58, #59.
- Current integration code has not been changed by this inventory update.

### Three safe branch-deletion candidates

Each candidate was compared against the exact canonical SHA above and checked
against every PR head/base (all states):

| Branch | Current SHA | Ahead / behind canonical | PR references | Disposition |
|---|---|---:|---|---|
| `feature/mtproxyl-runtime-inspector` | `b014783a6cf30150281cc76b1a72763a675d6d95` | 0 / 2240 | #16 head and #17 base; both CLOSED, unmerged | Safe to delete |
| `feature/sni-cutover-manager-design` | `b61e1bb9a67c2b5613df1110e8aaa9437b0dbc8d` | 0 / 2239 | #17 head and #18 base; both CLOSED, unmerged | Safe to delete |
| `integration/ownership-client-whitelist-reconciliation-2026-12-21` | `f86896a2bec9b007b677082a3578b5ee781ccdf5` | 0 / 60 | No PR head/base references in all-state search | Safe to delete |

No unique commits or changed files are present in any of these three branches.
The GitHub connector available to this session exposes branch create/update
and GET operations but no branch/ref deletion operation. Therefore these are
**verified deletion candidates, not deleted refs**. Do not emulate deletion by
force-updating a ref or deleting commits.

### Branches that must remain

- #15/#59 chain: `feature/domain-route-inspector-mvp`,
  `feature/installer-menu-routing-protection`,
  `fix/config-profile-inspector-nested-inbounds-2026-12-21`.
- Ownership: `feature/ownership-provenance-lifecycle`.
- Client Whitelist core/candidates: `feature/client-whitelist-transaction-lifecycle`,
  `integration/workstreams-candidate`,
  `integration/workstreams-candidate-wl-reconciled`,
  `feature/client-whitelist-all-input-plan`.
- Stacked WL fixes: `fix/client-whitelist-managed-sidecar-binding-2026-12-21`,
  `fix/client-whitelist-recovery-lock-cas-2026-12-21`.
- #56 docs head: `docs/post-branch-cleanup-checkpoint-2026-12-21`.
- Unique unfinished feature work: `feature/remnawave-user-migration`
  (88 ahead / 2519 behind / 8 changed paths) and
  `fix/warp-local-panel-api` (22 ahead / 3776 behind / 15 changed paths).
- Canonical Integration and `main`.

### Latest stacked Client Whitelist fix status

- #57 remains OPEN / Draft at
  `4cc4081e2472b3c632f07a77be5e74a2334bef39`; Push and PR Fast/static +
  Integration/filesystem checks succeeded.
- #58 remains OPEN / Draft at
  `11a9f90f309f01214a23a9317ae0f0665a71a6f7`; Push and PR workflows succeeded.
  The independent P2 review finding about post-unlock journal CAS was fixed:
  recovery now compares the original pending phase, baseline-field presence,
  and exact baseline digest after reacquiring locks. A regression mutates each
  field during the unlocked window. Its review thread is RESOLVED.
- #59 is newly OPEN / Draft at
  `8069db29dc927d0d36fbe2c755460eac2464a1dc`, based on #15's
  `feature/installer-menu-routing-protection`; it fixes Config Profile
  `config.inbounds` response-shape handling. Keep both its head and #15 base.
- #57/#58 fix only the two known Client Whitelist P1s. #36 remains unmerged
  until full review and all nine joint acceptance scenarios pass.
- Nine joint Ownership + Client Whitelist scenarios remain BLOCKED / NOT RUN.
  Ownership VM-01…VM-08 remain NOT RUN. Restore Apply remains
  DISABLED / NOT ACCEPTED.

CI_GREEN is not RUNTIME_ACCEPTED and neither is RELEASE_READY.

---

## Authoritative Agent 0 checkpoint — 2026-12-22

This section supersedes all earlier branch counts, cleanup-candidate dispositions
and PR head snapshots in this document.

### Repository snapshot

- Repository: `brusvv/server-deployment`.
- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector`.
- Canonical HEAD: `48d59b01c1640e86852a7fdb495a927ea38b38b5`.
- Remote branches: **15**.
- Open PRs: **9** — #15, #35, #36, #38, #39, #56, #57, #58, #59.
- Canonical Integration has not changed during this audit.

### Branch cleanup completed and verified

The following three refs have now been removed. Each individual GitHub
Branches GET returned HTTP 404 after deletion:

- `feature/mtproxyl-runtime-inspector`
- `feature/sni-cutover-manager-design`
- `integration/ownership-client-whitelist-reconciliation-2026-12-21`

These were verified 0-ahead / 0-changed-file branches against canonical and had
no active PR dependency. Their old PR history #16–#18 remains CLOSED (unmerged)
as superseded. Do not recreate these refs.

The current 15 remote branches are:

1. `docs/post-branch-cleanup-checkpoint-2026-12-21` — PR #56 head.
2. `feature/client-whitelist-all-input-plan` — 38 unique commits / 10 changed paths vs canonical.
3. `feature/client-whitelist-transaction-lifecycle` — PR #36/#38 head.
4. `feature/domain-route-inspector-mvp` — PR #15 base.
5. `feature/installer-menu-routing-protection` — PR #15 head and PR #59 base.
6. `feature/mtproxyl-haproxy-nginx-inspector` — canonical Integration.
7. `feature/ownership-provenance-lifecycle` — PR #35 head.
8. `feature/remnawave-user-migration` — 88 unique commits / 8 changed paths vs canonical.
9. `fix/client-whitelist-managed-sidecar-binding-2026-12-21` — PR #57 head / PR #58 base.
10. `fix/client-whitelist-recovery-lock-cas-2026-12-21` — PR #58 head.
11. `fix/config-profile-inspector-nested-inbounds-2026-12-21` — PR #59 head.
12. `fix/warp-local-panel-api` — 22 unique commits / 15 changed paths vs canonical.
13. `integration/workstreams-candidate` — PR #38/#39 base.
14. `integration/workstreams-candidate-wl-reconciled` — PR #39 head.
15. `main`.

### Exact current open PR topology

| PR | Head SHA | Base | State / current disposition |
|---|---|---|---|
| #15 | `a8160a6cad32c0be38f8a25b2965937a29a8c05b` | `feature/domain-route-inspector-mvp` | OPEN / Draft / diverged; reconcile 53-file diff, do not merge wholesale |
| #35 | `ebddce124cd4c9b087fa774b13ce299069e91086` | canonical, recorded old base SHA `f86896a…` | OPEN; mergeable=false; VM-01…VM-08 NOT RUN |
| #36 | `2795c095ce6ae061c79ef18a08bfc7325957887a` | canonical, recorded old base SHA `f86896a…` | OPEN / Draft; primary WL feature workstream |
| #38 | same head as #36 | `integration/workstreams-candidate` | OPEN / Draft / candidate tracker only; not an integration route |
| #39 | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | `integration/workstreams-candidate` | OPEN / Draft / candidate-only; never merge wholesale |
| #56 | `216e79b32abe83d7ec59e761b48621141321bb43` before this refresh | canonical | OPEN / Draft; docs-only consolidation checkpoint |
| #57 | `4cc4081e2472b3c632f07a77be5e74a2334bef39` | #36 head | OPEN / Draft; managed-sidecar/provenance correction |
| #58 | `11a9f90f309f01214a23a9317ae0f0665a71a6f7` | #57 head | OPEN / Draft; lock-safe, sealed-bundle and post-sync recovery |
| #59 | `8069db29dc927d0d36fbe2c755460eac2464a1dc` | #15 head | OPEN / Draft; Config Profile nested-inbounds correction |

#57, #58 and #59 passed their exact-head Push and Pull Request Fast/static
plus Integration/filesystem workflows at the SHAs above. #56 also passed both
workflows at its pre-refresh head; the new documentation commit created by
this checkpoint requires its own CI result before this PR may be considered
CI_GREEN.

### Latest review findings

**Client Whitelist #57/#58**
- #57 separates the managed Sing-box sidecar path from the candidate
  provenance manifest in both Response Rules and explicit all-five preview.
  No inline review threads are currently returned for #57; this is not a
  substitute for a fresh independent review.
- #58 releases the ordered resource locks around the public Panel lifecycle
  call, reacquires and validates the sealed bundle and lifecycle checkpoint,
  and preserves fail-closed recovery.
- A P2 review finding on #58 was fixed: after the unlocked window, compare
  the exact original journal phase, bundle digest, Panel binding, and
  presence/value of `panel_lifecycle_baseline_sha256`. Regression fixtures
  mutate phase and baseline during the unlocked window. Its review thread is
  RESOLVED. Panel and systemd remain fixtures only.
- #57/#58 remain Draft and unmerged. Do not integrate the stack into #36
  until both heads receive fresh review and the integration plan for this
  stacked topology is explicit.

**Config Profile #59**
- The current exact HEAD passed CI, but an independent P2 review finding is
  still open/outdated: the FakePanel fixture must retain the distinct
  top-level `inbounds` metadata array in addition to raw
  `config.inbounds`. Validate both independently; do not model them as
  duplicates. Fix the fixture and add regression coverage, then rerun CI and
  review. Keep #59 and its #15 base.

**Routing Protection #15**
- Original PR remains 285 ahead / 2460 behind with 53 changed files against
  canonical. Blob comparison classified 15 new paths, 5 modified paths whose
  base blob still matches canonical, and 33 shared modified paths that differ
  from canonical. Reconcile by functional boundary and three-way review;
  never merge or copy the 53-file patch wholesale.
- Additional findings remain: legacy nftables disable backup must be
  restorable; live table identity/content must be revalidated immediately
  before delete; Extended+ journal must use descriptor-relative,
  no-follow/fstat-validated storage; Config Profile response must preserve
  the actual API contract. #59 addresses only the nested inbound contract,
  not the other Guard/journal findings.

### Next execution order

1. **Finish #59 P2**: preserve both top-level and nested inbounds in the
   fixture; exact-head Fast/static + Integration/filesystem and review.
2. **Finish #57/#58 review and integrate the stack deliberately into #36**.
   Then run all nine joint Ownership + Client Whitelist acceptance scenarios
   on one exact reconciled HEAD. Only after that reconsider #38/#39 status.
3. **Reconcile #15** into a new canonical-based feature branch by functional
   slices: Config Profile inspector, Extended+ journal, nftables Guard
   lifecycle/recovery, installer/menu integration. Resolve all review findings
   before any merge.
4. **Ownership #35**: finish offline runner/review. VM-01…VM-08 remain NOT RUN;
   a disposable-VM run needs separate explicit authorization. Never use VPS.
5. **AUD-06 P1**: complete real immutable OCI/Git/archive/APT resolution,
   platform-specific lock bundles for every Compose variant, digest-bound
   rendering and rollback, Telemt pinning, installer gate wiring and
   post-install RepoDigest/package read-back.
6. **Remnawave API P1**: revisit saved shared-token consumer assertions,
   repeat setup and unattended prompt loop; fail closed without losing the
   original diagnostic or silently provisioning a replacement token.
7. **Backup/Restore AUD-03**: continue journal/CAS/staging work and
   disposable-VM hard-reset planning. Restore Apply stays
   `DISABLED / NOT ACCEPTED`.
8. Review the unique changes in `feature/remnawave-user-migration`,
   `fix/warp-local-panel-api` and `feature/client-whitelist-all-input-plan`
   against current architecture. Keep them until explicit disposition.
9. After PR merges/closures, perform another dependency-aware branch cleanup;
   delete temporary stacked branches only after their downstream PRs no longer
   reference them.

### Completed versus still open
- GEOIP-01 / GEOIP-02 descriptor-relative transaction migration is
  COMPLETE and integrated. GeoIP remains a private cache backend with
  `runtime_active=false`; do not re-enable or wire it into Xray/Panel here.
- P0 uninstall bootstrap/path boundary source changes are integrated and
  CI-green, not live uninstall acceptance.
- AUD-06 remains OPEN/P1.
- Client Whitelist joint acceptance remains BLOCKED / NOT RUN.
- Ownership VM-01…VM-08 remain NOT RUN.
- Restore Apply remains DISABLED / NOT ACCEPTED.
- CI_GREEN is not RUNTIME_ACCEPTED and neither is RELEASE_READY.

---

## Agent 0 authoritative execution refresh — 2026-12-22

### Live repository snapshot

Canonical Integration remains feature/mtproxyl-haproxy-nginx-inspector at
48d59b01c1640e86852a7fdb495a927ea38b38b5.

The current inventory is **18 remote branches and 12 open PRs**:
#15, #35, #36, #38, #39, #56, #57, #58, #59, #60, #61 and #62.
Three new remediation refs were created without changing canonical or the
original workstream heads:

| PR | Branch | Exact HEAD | Base | Purpose / state |
|---|---|---|---|---|
| #60 | fix/extended-plus-journal-descriptor-storage-2026-12-22 | 17560f89a9a098969d09d7a650c55f4370eba96c | #15 head | Descriptor-relative Extended+ journal; Push + PR CI green; independent review no findings; P1 resolved; Draft |
| #61 | fix/ownership-runbook-launcher-clean-check-2026-12-22 | 39852dd5596cfbe0280d3950ebb8077550cb88aa | #35 head | Fail-closed launcher install preflight; Push + PR CI green; independent review no findings; original P2 resolved; Draft |
| #62 | fix/nftables-disable-immediate-table-cas-2026-12-22 | 5ccc71200250eb87738b3e4742145469eb0139a5 | #15 head | Immediate table identity/content revalidation before disable; Push + PR CI green; independent review pending; Draft |

No PR was merged and no branch was deleted during this execution cycle. The
three new branches remain stacked remediation PRs and must not be deleted.

### Exact-head evidence and review disposition

- #56 previous docs head 5a7c5e71... passed Push and PR Fast/static plus
  Integration/filesystem. This refresh adds a new docs commit; its new exact
  HEAD requires fresh CI.
- #57 exact head 4cc4081e...: Push and PR Fast/static + Integration/filesystem
  passed; Codex review completed with no findings.
- #58 exact head 11a9f90f...: all four Push/PR jobs passed; fresh Codex review
  completed with no findings; its post-unlock checkpoint P2 thread is resolved.
- #59 exact head 8069db29...: all four Push/PR jobs passed; the fixture keeps
  top-level metadata inbounds separate from raw config.inbounds, validates
  both, and retains GET-only behavior. Fresh Codex review has no findings and
  the P2 thread is resolved.
- #60 exact head 17560f89...: all four Push/PR jobs passed; fresh Codex
  review has no findings. The post-rename publication check now re-stats the
  open staging FD after rename and byte-verifies the published payload; the
  ctime P1 thread is resolved.
- #61 exact head 39852dd...: Push workflow passed; Pull Request workflow
  attempt 2 passed both Fast/static and Integration/filesystem. The initial PR
  attempt's Integration job hit the existing 10-second PTY deadline in
  unchanged tests/install-cli-i18n.py; retry passed. Fresh Codex review has
  no findings. The dirty-checkout launcher-install P2 thread on #35 is resolved.
- #62 exact head 5ccc7120...: both Push and Pull Request Fast/static and
  Integration/filesystem jobs passed. Independent Codex review is still
  running; do not treat this slice as review-accepted yet.

### Current P0/P1 blockers

**Routing Protection #15** remains a 53-file divergent branch; the live
three-way blob audit remains 15 new paths, 5 shared paths whose old-base blob
matches canonical, and 33 shared changed paths differing from canonical.
Never merge or copy #15 wholesale. #59, #60 and #62 are isolated follow-ups
based on its exact head; they do not reconcile the rest of the 53-file patch.

- Extended+ journal descriptor storage is implemented and CI/review accepted
  in #60.
- nftables Disable now performs an immediate table existence/ownership/content
  re-read after the recovery backup and directly before nft delete; exact CI
  is green in #62, independent review pending.
- Legacy RU Guard Disable → Restore lifecycle remains BLOCKED until a legacy
  snapshot can pass a strict, safe restore contract. Do not loosen backup
  validation or accept arbitrary legacy hook scripts.
- Remaining #15 file-by-file functional reconciliation still needs a
  canonical-based integration branch and adversarial review.

**Ownership #35** now has its runbook launcher-install dirty-check P2 resolved
through #61. Its runner remains offline-only: VM-01…VM-08 are NOT RUN, no
VM/VPS/systemd acceptance has been performed, and a disposable-VM run still
requires separate explicit user authorization.

**Client Whitelist #36/#38/#39** remains unmerged. All nine joint
Ownership + Client Whitelist acceptance scenarios remain BLOCKED / NOT RUN
on a single reconciled exact HEAD. #57/#58 CI and review evidence is not
live Panel or systemd acceptance.

### Execution order

1. Complete independent review of #62; resolve any newly found finding before
   accepting the nftables Disable slice.
2. Finish strict legacy RU Guard backup/restore validation without accepting
   foreign tables or arbitrary legacy persistence hooks.
3. Build the canonical-based Routing Protection reconciliation branch and
   port only reviewed functional slices from #15.
4. Integrate #57 → #58 into #36 only after exact-head stack review and all nine
   joint acceptance scenarios on one exact commit.
5. Continue AUD-06 OCI/Git/archive/APT immutable dependency resolution and
   digest-bound Compose admission/render/rollback.
6. Continue Remnawave API shared-token consumer validation and unattended
   repeat-setup fault handling.
7. Keep Restore Apply DISABLED / NOT ACCEPTED; no production VPS or
   disposable-VM operations without separate explicit approval.
8. Keep branch cleanup dependency-aware. Do not delete #57/#58/#59/#60/#61/#62
   while open PRs or downstream references depend on them.

CI_GREEN is not RUNTIME_ACCEPTED and neither is RELEASE_READY.
---
## Agent 0 execution refresh — 2026-12-22 (latest refs)

### Inventory correction

Fresh Git refs show **20 remote branches and 14 open PRs**. Canonical
Integration remains 48d59b01c1640e86852a7fdb495a927ea38b38b5.

New follow-up PRs since the prior checkpoint:
- #63 fix/remnawave-token-reprovision-fail-closed-2026-12-22,
  HEAD 252e7bdaf4cb288dcf60705a3107ced41304ce6e, base canonical.
- #64 fix/nftables-legacy-disable-restore-preflight-2026-12-22,
  HEAD c3075c4901d0f871ae8718e8a3660986d4f48dad, base #15.

No branch was merged or deleted. #60–#64 are focused, Draft follow-up PRs;
keep them while open or referenced.

### New exact-head evidence

**PR #62 — nftables Disable table identity race**
- Current HEAD ebd755879c362c072ee2d8af7e512eeae939664e.
- Push 50914828697: Fast/static PASS; Integration/filesystem PASS.
- Pull Request 50914832282: Fast/static PASS; Integration/filesystem PASS.
- Codex review completed with no findings; P1 check-to-delete race thread is
  resolved. The implementation uses the kernel table handle from
  nft -j -a list tables and deletes by captured handle, not reusable name.
  Fixture replaces the object at the delete invocation and proves the
  foreign replacement remains intact.
- Remains Draft and stacked on #15; source/fixture acceptance only.

**PR #63 — Remnawave shared token fail-closed**
- Current HEAD 252e7bdaf4cb288dcf60705a3107ced41304ce6e.
- Push 50915959949: Fast/static PASS; Integration/filesystem PASS.
- Pull Request 50915972445: Fast/static PASS; Integration/filesystem PASS.
- Codex review completed on exact HEAD with no findings; no unresolved
  review threads.
- initial_setup() no longer masks corrupt JSON or invalid consumer scopes
  as "not configured". configure_api() validates stored managed tokens
  against their own consumer contract. A Panel-rejected saved token requires
  explicit interactive approval before minting a replacement; non-TTY and
  declined replacement fail closed without POST /api/tokens.
- Remains Draft; no live Panel calls.

**PR #64 — legacy RU Guard Disable/Restore preflight**
- Current HEAD c3075c4901d0f871ae8718e8a3660986d4f48dad.
- Push 50916666474: Fast/static PASS; Integration/filesystem PASS.
- Pull Request 50916674082: Fast/static PASS; Integration/filesystem PASS.
- Independent Codex review is RUNNING, with no findings posted so far.
- Disable now requires current ownership marker and a valid one-table
  snapshot; live table and persistent rules must be identical when both
  exist; any existing if-up hook must exactly equal the managed hook
  template. It rejects non-round-trippable legacy state before creating a
  backup or deleting a table. Fixtures cover both an unmarked legacy table
  and an arbitrary hook that passes the old loose recognizer.
- This is a fail-closed safeguard, not full support for the historical
  legacy Disable → Restore lifecycle. Until the historical generator/hook
  format is verified and strict restore is implemented, legacy Disable
  remains blocked by design.

**Other focused follow-ups**
- #60 current 17560f89...: all four CI jobs pass; fresh review no findings;
  Extended+ journal descriptor-storage P1 resolved.
- #61 current 39852dd...: Push passed; PR attempt 2 passed both jobs after
  an unrelated 10-second PTY timeout in unchanged i18n smoke on attempt 1;
  fresh review no findings; source #35 launcher-install P2 resolved.
- #57/#58/#59 all retain exact-head CI/review evidence recorded above.
- #56's present head is c61cd38...; this commit refreshes documentation
  and therefore requires a new exact-head CI cycle.

### Routing Protection #15 diff basis clarified

GitHub Compare reports 53 files because its diff uses merge-base
40c4adbdc385816fef59ff7c3ddedc6e02bd01a6 against PR head
a8160a6cad32c0be38f8a25b2965937a29a8c05b. Three non-truncated Git tree
snapshots independently reproduce the same classification relative to that
merge-base:
- 15 added paths;
- 5 modified paths whose merge-base blob equals canonical Integration;
- 33 modified paths divergent from canonical;
- 0 deleted paths.

Comparing current base branch tip 1252db4... directly with the PR head is
not the same diff basis: it includes the base branch's 27 commits not present
in the PR and yields 60 tree-entry changes. Do not mix that result with the
53-file PR diff.

### Remaining blockers

- #15: 53-file functional reconciliation still required. #59/#60/#62/#64
  are source follow-ups on #15, not a canonical reconciliation. Legacy RU
  Guard Disable is now explicitly blocked for snapshots the strict Restore
  path cannot consume; full historical compatibility remains unresolved.
- #35: offline runner remains source/fixture-only; VM-01…VM-08 NOT RUN.
  #61 resolves the trusted launcher install preflight review finding.
- #36/#38/#39: all nine joint Ownership + Client Whitelist acceptance
  scenarios remain BLOCKED / NOT RUN on one reconciled exact HEAD.
- AUD-06 remains OPEN/P1. Complete OCI, Git/archive/APT snapshot/hash and
  Telemt pinning, digest-bound Compose render/rollback/admission before
  compose up, plus post-install provenance read-back across supported layouts.
- Remnawave API P1 follow-up #63 has passed code/CI/review acceptance but
  remains unmerged and must be integrated deliberately after dependencies
  are checked.
- Restore Apply remains DISABLED / NOT ACCEPTED.
- GEOIP-01/02 remain COMPLETE, private cache only, runtime_active=false.

No production VPS, live Panel, live systemd, live nftables, Docker deployment,
Restore Apply or disposable-VM test was performed.

## Branch deletion audit — 2026-12-22

Current snapshot: 20 remote branches; 14 open PRs. Sixteen branches are
directly referenced as an open PR head or base. The four not directly
referenced are:
- feature/client-whitelist-all-input-plan: 38 unique commits / 10 changed
  paths against canonical; contains a distinct client-whitelist-plan module
  and tests. Keep until its feature is reconciled or explicitly retired.
- feature/remnawave-user-migration: 88 unique commits / 8 changed paths;
  includes shell migration behavior, API regressions and fault-injection/
  live-acceptance docs. Keep pending dedicated migration acceptance audit.
- fix/warp-local-panel-api: 22 unique commits / 15 changed paths; includes
  WARP/MASQUE, HAProxy, domain-validation and tests. Keep pending dedicated
  routing/installer reconciliation.
- main: preserve as the repository's mainline ref.

**No branch is currently approved for deletion.** An open-PR dependency
absence is not proof that its unique feature has been superseded.

## Post-merge refresh — 2026-12-22

- PR #63 was merged successfully after all four exact-head CI jobs passed and
  independent review completed with no findings.
- Merge commit: b8ea4fa6a8d3f5a900544016636f1d81529536ad.
- Canonical Integration now points to b8ea4fa6a8d3f5a900544016636f1d81529536ad.
  Shared Remnawave API token fail-closed handling is now integrated.
- PR #64 current exact head is be599b3659d0c96febc758ced0a935d660c0c69b.
  Both Push and Pull Request CI pass Fast/static and Integration/filesystem.
  The priority-normalization P1 finding is addressed by using nft -s -y list
  table consistently for current state, restore comparison, post-apply
  verification and the persistent hook. FakeNft now models symbolic and
  numeric priorities. Fresh independent review for be599b3... is pending;
  keep #64 Draft until review is completed with no unresolved findings.
- PR #56 itself remains documentation-only and is mergeable against the new
  canonical. This addendum is on its new exact head and requires a fresh CI run.


## Live consolidation refresh — 2026-12-23

### Canonical Integration

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Exact HEAD: `fd20e82d9c4c3113288413d65ba59bbdc16f8645`.
- PRs #67, #68 and #69 are merged into this branch in that order.
- Exact Push run [51198568238](https://github.com/brusvv/server-deployment/actions/runs/51198568238)
  passed Fast/static and Integration/filesystem on the exact branch HEAD.
- Earlier P0 integrations #47 (uninstall bootstrap boundary) and #63
  (shared Remnawave token fail-closed) are also present.

### Current open PR inventory

The live GitHub open-PR query returned four PRs:

| PR | Head branch | Exact head | State | Current handling |
|---|---|---|---|---|
| #70 | `reconcile/ownership-whitelist-lifecycle-2026-12-22` | `244ef4f3b9eb1a0c3460528976e94526c10975a8` | OPEN / Draft | Ownership + Client Whitelist reconciliation candidate; 63 changed paths, no deletions; exact Push/PR shell and Client Whitelist regression workflows passed; Codex re-review found no major issues. Hold for VM-01…VM-08 and joint disposable-host acceptance. |
| #71 | `feature/aud06-egamesapi-digest-admission-2026-12-23` | `2a3481065c23b5e05776dbd49d2dc7f4724233fc` | OPEN / Draft | First GHCR OCI resolver slice; 3 commits / 5 paths vs Integration; exact Push and PR shell workflows passed. Independent review and the rest of AUD-06 are pending. |
| #35 | `feature/ownership-provenance-lifecycle` | `e23648d84669f5d8c71e49361be7281d0cafbd5d` | OPEN | Keep as original Ownership source and VM acceptance reference. Do not delete while #70 depends on it. |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e` | OPEN / Draft | Keep as original Client Whitelist source and acceptance reference. Do not delete while #70 depends on it. |

The #71 body currently cites `6cb16c7...` as its "current head", while
GitHub PR metadata and exact CI identify `2a348106...`. Correct the stale
description before treating the PR as review-ready.

PR #15 is closed without merge following a 53-path audit; its old aggregate
all-stage `--check` proposal remains deferred. PR #18 is closed without
merge. No branch deletion or history rewrite was performed by this refresh.

### Integrated source slices

- #67 — durable Extended+ execution journal; does not replace component
  backups or recovery and records uncertain apply outcomes as
  `RECOVERY_REQUIRED`.
- #68 — nftables Guard Disable/Restore transaction; foreign-state conflicts
  are preserved and unsupported legacy snapshots fail closed.
- #69 — read-only UUID-bound Config Profile inspection and installer manual
  hand-off; stored profile readiness does not prove live Node rollout,
  listener readiness or client traffic.
- #47 and #63 — uninstall bootstrap trust boundary and shared API token
  fail-closed behavior.

### Readiness and work order

Integrated readiness is now assessed at **54%** (weighted calculation
53.88%, uncertainty 51–57%). #70 and #71 remain candidate work and are not
included in that figure.

1. Reconcile #71's evidence SHA and review; continue OCI/Git/archive/APT
   immutable resolution, Compose digest admission/render/rollback, Telemt
   pinning and post-install provenance.
2. Keep #70 Draft and continue offline review only until its explicit VM and
   joint acceptance gates are met. Preserve #35/#36.
3. Keep global Backup/Restore Apply disabled; nftables Guard Restore is a
   separate feature and does not satisfy those requirements.
4. Continue remaining lifecycle, config convergence and UI/CLI work with
   exact-head CI, source review and fault/concurrency coverage.

CI_GREEN is not VM_ACCEPTED, RUNTIME_ACCEPTED or RELEASE_READY. No production
or disposable-host operation is claimed.


## PR #71 superseding refresh — 2026-12-23

The earlier #71 row in this document is superseded by this live refresh.

- Current PR HEAD: `49deb010201d8621be9fda0823ed1124aa31fca4`.
- The scope now includes GHCR OCI resolution plus eGamesAPI digest-lock
  admission. The new helper pins the exact upstream eGamesAPI commit/tree and
  six upstream blobs, resolves seven OCI images, publishes a private lock,
  and rewrites the pinned installer Compose image references to immutable
  digests.
- The pinned installer runs this admission before upstream execution. The
  wrapper covers six Compose `up` sites across four Compose source files:
  render once, validate the exact rendered JSON against the lock, and deploy
  that same JSON file.
- GHCR and eGamesAPI digest-admission fixtures are included; the new
  eGamesAPI suite reports seven behavioral tests.
- Exact current-head Push [51201184031](https://github.com/brusvv/server-deployment/actions/runs/51201184031)
  and PR [51201193788](https://github.com/brusvv/server-deployment/actions/runs/51201193788)
  were IN_PROGRESS. The prior `2a348106...` green results are not reusable.
- The PR description remains stale (`6cb16c7...`) and omits this new
  installer admission slice. Correct the body and request exact-head review.
- PR base metadata remains `fd20e82...`, whereas canonical Integration is
  `9ec0e4f...`; the candidate is one report-only commit behind canonical.

The PR remains OPEN / Draft. Telemt pinning, remaining Git/archive/APT
acquisition and post-install RepoDigest/package read-back are not complete.
Do not count this candidate toward integrated readiness or merge before
exact-head CI and independent review.


## Superseding PR #71 status — 2026-12-23

The latest PR #71 head is `dc60b6e97b7f4f60ce6a9fcd9a5c8612627584dc`
(parent `49deb010201d8621be9fda0823ed1124aa31fca4`), not the earlier
`49deb010...` or `2a348106...`.

- Exact Push [51201598573](https://github.com/brusvv/server-deployment/actions/runs/51201598573)
  and PR [51201608511](https://github.com/brusvv/server-deployment/actions/runs/51201608511)
  both FAILED in Fast/static and Integration/filesystem.
- The manifest enum failure was fixed on `dc60b6e` by switching to the
  existing allowed `local_fixture_and_fault_injection` evidence value.
- Fast/static still fails because
  `tests/egamesapi-digest-admission.py:256` calls `assertRaisesRegex` on a
  plain class that is not `unittest.TestCase`.
- Integration/filesystem still fails because
  `tests/egamesapi-tty-handoff.py::prepare()` does not stage the new required
  `dependency_lock_gate.py` and `egamesapi-digest-admission.py` files in
  the temporary `SD_ROOT/lib`. Preserve the production fail-closed helper
  presence checks; fix and isolate the fixture. No real `/var/lib` writes,
  live registry or Docker operation is allowed.
- PR description remains stale: old `6cb16c7...` SHA and GHCR-only summary;
  current scope also has eGamesAPI digest-lock admission. No independent
  review of `dc60b6e...` is recorded.
- Candidate compare to canonical `6366827...`: 8 ahead / 2 behind; the
  behind commits are docs-only canonical updates after common base
  `fd20e82...`.

Canonical report HEAD `6366827176acaff2c049bec2051c46e5bad844c0` passed
exact Push run [51201558334](https://github.com/brusvv/server-deployment/actions/runs/51201558334)
in both suites. PR #71 remains OPEN / Draft; keep it that way until its two
remaining failures are fixed and exact-head CI/review pass. PR #70 remains
Draft and awaits separate Ownership/Whitelist disposable-VM acceptance.
Integrated readiness remains 54%; unmerged candidates are excluded.


## PR #71 newest live state — exact head 8960e76 — 2026-12-23

- PR #71 remains OPEN / Draft at
  `8960e76e072e05db18449a4c3b4c0b3c88046088` (parent `e959af7...`).
- Push [51202641278](https://github.com/brusvv/server-deployment/actions/runs/51202641278)
  and PR [51202649458](https://github.com/brusvv/server-deployment/actions/runs/51202649458)
  were IN_PROGRESS; no green exact-head evidence was yet available.
- The previous exact-head `e959af7...` Push and PR runs both failed:
  Python source generation had a SyntaxError in the Compose scratch cleanup
  block, and the PTY fixture created the fake lock at a different path from
  the configured helper output.
- `8960e76...` changes the helper cleanup logic and aligns the fixture fake
  lock file path with `FAKE_DEPENDENCY_LOCK`. Verify generated Bash expansion
  and run both focused eGamesAPI tests before further scope expansion.
- PR body still references the stale `6cb16c7...` SHA and understates the
  actual eGamesAPI digest-lock scope. Fix description and request review after
  exact-head CI is green.
- Canonical Integration `e2c5b27...` passed exact Push run
  [51202229047](https://github.com/brusvv/server-deployment/actions/runs/51202229047).

PR #70 remains Draft; no Ownership VM acceptance has been run. Readiness is
still 54% integrated; unmerged #70/#71 work is not counted. No branch merge,
branch deletion, VM/VPS or production operation was performed.


## PR #71 newest candidate — exact head 9b30300 — 2026-12-23

- PR #71 current HEAD: `9b30300eda679a86adc24735f9627a7a816e7369`.
- Push [51203300436](https://github.com/brusvv/server-deployment/actions/runs/51203300436)
  and PR [51203311405](https://github.com/brusvv/server-deployment/actions/runs/51203311405)
  were IN_PROGRESS when last inspected.
- Commit adds stable lock creation time, same-input lock reuse coverage and
  missing pinned-upstream fixture shell files (`install_panel.sh`,
  `install_node.sh`, `install_sub.sh`, `tinyauth.sh`).
- Previous exact head `ddc1346...` failed in both workflows with Python
  SyntaxError in the f-string-generated cleanup block and missing
  `src/nginx/install_panel.sh` in the PTY fixture. The latest head should be
  checked for both fixes, not assumed green.
- PR description still references stale `6cb16c7...` and omits the
  eGamesAPI digest-lock admission scope. Correct only after exact-head CI.
- Canonical Integration `838117f...` passed exact Push run
  [51202945798](https://github.com/brusvv/server-deployment/actions/runs/51202945798).

PR #71 remains Draft, and #70 remains Draft with VM acceptance outstanding.
Readiness remains 54% integrated; no candidate work is counted. No merge,
branch deletion, VM/VPS or production operation was performed.


## PR #71 current state — 4a1d8f5

- Latest inspected PR head: `4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`.
- PR run [51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100):
  Integration/filesystem PASS; Fast/static FAIL.
- Push run [51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841):
  Fast/static FAIL; Integration/filesystem still IN_PROGRESS at the last
  check.
- The remaining Fast/static failure is the immutable-image postcondition:
  `src/nginx/install_panel_node.sh` still contains a mutable tagged Compose
  image after patching. Inspect real pinned-source anchors against fixture
  and resolver outputs; keep the postcondition strict.
- The previous f-string cleanup failure is addressed by the literal Bash
  trap on this head; PR Integration has now passed the PTY hand-off suite.
- PR description remains stale and omits the digest-lock admission work.
  Correct it and request independent review only after fresh exact-head CI
  passes both suites.
- Canonical Integration `3ed74b7...` passed exact Push
  [51203597160](https://github.com/brusvv/server-deployment/actions/runs/51203597160).

PR #71 remains Draft; readiness remains 54% integrated. PR #70 remains Draft
with VM acceptance outstanding. No merges, branch deletions, VM/VPS or
production operations were performed.


## PR #71 newest exact-head correction — 2026-12-23

Current canonical Integration HEAD is
`2078a9e4b1804fd9044d8a563bd55399caf63416`, and exact Push
[51204150379](https://github.com/brusvv/server-deployment/actions/runs/51204150379) passed both
regression jobs.

PR #71 current HEAD is
`4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`. Exact Push
[51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841) and PR
[51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100) both have
Integration/filesystem SUCCESS and Fast/static FAILURE.

The Fast failure is not an upstream image-anchor mismatch. The current
mutable-tag regex in `lib/egamesapi-digest-admission.py:482–483` falsely
matches the colon in `@sha256:<digest>` for valid digest-only references.
It was checked directly against a synthetic valid image reference and
returns true. The pinned upstream commit contains the exact expected image
lines and all six Compose `up` callsites across four Nginx files; TinyAuth
has two references.

Next action: implement a reference-aware validator, preserving strict
immutable-digest requirements. Add fixtures for digest-only, tag-only,
tag-plus-digest, registry port, malformed digest and every actual pinned
image mapping. Then run the focused digest suite, both full suites, and
fresh exact-head Push and PR workflows. Do not edit the manifest validator,
drop tests, loosen occurrence counts or skip the failing postcondition.
Correct PR #71's stale SHA/scope and request independent review only after
both exact-head CI workflows pass. Keep Draft until then.

PR #70 remains Draft with VM-01…VM-08 and joint disposable-host acceptance
outstanding. Integrated readiness remains 54%; no candidate work is counted.


## PR #70 reconciliation handoff — 2026-12-24

- Current Canonical Integration at reconciliation start: `d87d0604994d71f1f21bcc5ab03ce5015a40a248`.
- Preserved source PR #70 HEAD: `6e3228cce58895b26492aac6255eb3a950564f23`; its common base is `fd20e82d9c4c3113288413d65ba59bbdc16f8645`, compare 599 ahead / 190 behind / 64 paths.
- A separate clean reconciliation branch is based directly on the Canonical SHA. It transfers 56 PR #70-only paths and semantically reconciles eight overlapping files; no force-push/rebase/reset or merge of #70 is used.
- #35 and #36 remain closed without merge and their source refs are preserved.
- The reconciliation keeps current Canonical versions of the roadmap, installer profile checks, DLC action flow, Subscription evidence, AUD-06, Optional Proxy acceptance and Xray Guard CAS fix. In particular, do not overwrite newer #75 profile guards or #80–#82 test coverage with older #70 snapshots.
- Newer Canonical runners and manifest coverage are the base. Ownership, updater recovery, immutable Client Whitelist candidate/artifact-pair tests and Routing Sources menu PTY test are added explicitly; exact reconciliation CI is required before review.
- PR #70 remains OPEN / Draft until every unique source change is either integrated via the new PR or explicitly dispositioned. Do not delete source branches #35/#36/#70 or the reconciliation branch.
- Disposable Ubuntu 24.04 Ownership VM-01…VM-08, live systemd, live Panel/Node, joint Client Whitelist acceptance and production acceptance remain separate gates. No production changes were made.


## PR #83 CI checkpoint — 2026-12-24

- Exact source/test HEAD `4c65c4b873aab5ebedc85904bd1efcff9f21fdbf` passed Push [51609714922](https://github.com/brusvv/server-deployment/actions/runs/51609714922), PR [51609721069](https://github.com/brusvv/server-deployment/actions/runs/51609721069) and candidate [51609721021](https://github.com/brusvv/server-deployment/actions/runs/51609721021). Both shell jobs passed in Push and PR; the candidate workflow passed all steps.
- These runs validate source/test HEAD `4c65c4b...` only. Any subsequent commit needs its own exact-head validation.
- The independent Codex Code Review request is blocked by the configured usage limit; a separate Security Review is still outstanding. PR #83 remains Draft; do not merge on CI alone.
- Ownership VM-01…VM-08, systemd/Panel and joint disposable-host acceptance remain NOT_RUN. Runtime/MUP are not achieved. No production operation was performed.


## PR #83 latest current-head validation — 2026-12-24

- Product/source/test SHA `4c65c4b873aab5ebedc85904bd1efcff9f21fdbf`: Push #8811 and PR #8812 passed Fast/static and Integration/filesystem; candidate #387 passed.
- Current PR HEAD at this checkpoint `2c374e214a598476143616b85dbadd020c431e8a`: Push #8813 [51610590693](https://github.com/brusvv/server-deployment/actions/runs/51610590693) and PR #8814 [51610601044](https://github.com/brusvv/server-deployment/actions/runs/51610601044) both passed Fast/static and Integration/filesystem; candidate #388 [51610600999](https://github.com/brusvv/server-deployment/actions/runs/51610600999) passed.
- The branch is conflict-free against Canonical and remains Draft. The configured Code Review service is blocked by usage limits; no independent Code Review or separate Security Review has approved the current head.
- Ownership VM-01…VM-08, live systemd/Panel and joint disposable-host acceptance remain NOT_RUN. No production operation was performed.
