# Repository-wide audit and refactoring

**Current Product Readiness entrypoint (2026-12-23):**
- [Product Readiness Audit](PRODUCT_READINESS_AUDIT.md) — source-grounded current product inventory, user-journey status, E2E findings, MUP, prioritised backlog and readiness metrics.
- [Operational Guide](OPERATIONAL_GUIDE.md) — verified current commands and explicit boundaries for read-only, mutating, manual, disabled and unverified operations.

These two documents supersede older audit snapshots for the question “what can a user safely use today?”. Historical architecture and refactoring checkpoints below remain useful for provenance and implementation history, but must not be used as evidence that a feature is integrated or runtime-accepted today.

**Audited source snapshot:** `feature/mtproxyl-haproxy-nginx-inspector` at `b64b89dbf2c6aef7646f98dc8784cd0ed06887d9`.  
**Evidence boundary:** canonical exact-head CI passed; no fresh disposable-VM, live Panel/Node, firewall, ingress or production acceptance was performed in this audit.  
**Product readiness estimate:** 47.75% (~48%); MUP-Production ~25%; Runtime verification 15%.

**Scope:** `brusvv/server-deployment`  
**Working branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Baseline inspected:** `dd1562b0e3a4a4121ee07144455f4f0c6aac407f` (2026-12-13)  
**Status:** Initial repository inventory and critical-path review completed; full file-by-file audit is still in progress.

This folder is the canonical home for the repository-wide audit. The existing focused MTProxyL/HAProxy/NGINX audit remains in `docs/05_quality/FEATURE_MTPROXYL_HAPROXY_NGINX_INSPECTOR_AUDIT_PLAN.md` and should be treated as a subsystem workstream, not a replacement for this audit.

## Documents

0. [Current branch checkpoint — 2026-12-14](BRANCH_CHECKPOINT_2026-12-14.md) — exact source HEAD, current implementation facts, CI evidence, documentation ownership and continuation handoff.
1. [Target architecture](TARGET_ARCHITECTURE.md) — целевые слои, ownership, state/evidence, workflows, provider boundaries, структура каталогов и gates реализации.
2. [Repository audit](REPOSITORY_AUDIT.md) — scope, baseline, confirmed findings, evidence and coverage gaps.
3. [Architecture review](ARCHITECTURE_REVIEW.md) — current architecture, dependency boundaries, risks and target architecture.
4. [Optimization plan](OPTIMIZATION_PLAN.md) — evidence-led code/performance/maintainability optimization.
5. [Refactoring roadmap](REFACTORING_ROADMAP.md) — ordered implementation batches, gates, dependencies and acceptance criteria.
6. [Python library architecture refactor](PYTHON_LIBRARY_REFACTOR_PLAN.md) — target package boundaries and extraction proposals for high-risk Python modules.
7. [Ingress topology options](INGRESS_TOPOLOGY_OPTIONS.md) — proposal for MTProxyL-managed versus standalone external HAProxy, current support boundary and migration gates.
8. [MTProxyL installation admission](MTPROXYL_INSTALLATION_ADMISSION.md) — proposal to admit existing/custom installations for inspection without weakening artifact-integrity or lifecycle safety gates.
9. [Configuration source inventory](CONFIGURATION_INVENTORY.md) — current keys, example values, readers, writers, overrides and test fixtures.
10. [Configuration target architecture](CONFIGURATION_TARGET.md) — strict JSON source of truth, shared loader/writer, safe Bash boundary and acceptance tests.
11. [P0 lifecycle safety plan](P0_LIFECYCLE_SAFETY_PLAN.md) — implementation batches and exit gates for uninstall and backup/restore safety.
16. [Backup / Restore safety blockers ADR](BACKUP_RESTORE_SAFETY_BLOCKERS_ADR.md) — unresolved expected-inode CAS, torn-journal witness, Restore UID exclusivity and disposable-VM durability gates.
17. [Dependency lock contract (AUD-06)](DEPENDENCY_LOCK_CONTRACT.md) — immutable OCI/Git/archive/APT lock schema, read-only validator, adversarial tests and remaining integration gates.
12. [CLI and Management UX Architecture](../02_architecture/CLI_AND_MANAGEMENT_UX.md) — installer/management UX, common action contracts, CLI and TUI design.
13. [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md) — verified management-menu map and target action/CLI coverage.



15. [Refactoring execution guide — 2026-12-17](REFACTORING_EXECUTION_GUIDE_2026-12-17.md) — detailed coding-agent handoff with task order, exact source entrypoints, test mapping, acceptance criteria and copy-ready first-task prompt.

14. [GeoIP transaction path-race audit](GEOIP_PATH_RACE_AUDIT.md) — operation inventory, parent-component TOCTOU findings, dirfd implementation decision and required substitution tests.

18. [Branch consolidation and roadmap execution plan — 2026-12-21](BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md) — live merge/CI evidence, branch disposition, safety gates and next implementation order.
19. [Parallel agent handoff — 2026-12-17](PARALLEL_AGENT_HANDOFF_2026-12-17.md) — historical handoff retained with an authoritative 2026-12-21 update for Ownership, Client Whitelist and Backup/Restore.

## Current checkpoint

The initial repository audit below remains anchored to its historical baseline
`dd1562b` and must not be read as a current source snapshot. The latest
selected source review is recorded in
[BRANCH_CHECKPOINT_2026-12-14.md](BRANCH_CHECKPOINT_2026-12-14.md):
HEAD `f61fa08`, 313 tracked file blobs, 87 documentation files, and passing
Fast/static plus Integration/filesystem CI jobs at that exact source HEAD.
Later documentation-only commits are not covered by those CI runs.

## Rules

- Findings must cite a path, function/line range, exact commit and evidence level.
- Distinguish **confirmed defect**, **architectural risk**, **hypothesis to validate**, and **accepted trade-off**.
- A green CI run is evidence only for the commands in that run; it is not live VPS acceptance.
- Do not claim runtime performance improvements without a before/after measurement.
- Do not change production VPS state during repository audit/refactoring.
- Before code changes, preserve a baseline and add/identify regression tests.
- Each refactor batch must be small, reviewable, independently testable and revertible.
- Destructive operations must fail closed if stop, backup, ownership or verification checks fail.

## Initial snapshot

- 262 tracked file paths were present in the recursive Git tree at the baseline.
- Repository areas include Bash installer/modules, Python libraries, profiles, checks, configuration, docs, tests, vendor snapshots and web assets.
- CI is split into `fast-static` and `integration-regression`.
- Workflow run [49103113405](https://github.com/brusvv/server-deployment/actions/runs/49103113405) for the baseline commit completed successfully: both Fast/static and Integration/filesystem jobs passed. This is CI evidence for baseline `dd1562b`, not for later documentation commits or live VPS acceptance.
- A confirmed high-risk uninstall path is recorded in the repository audit. This is a source-review finding; it has not been executed against a live server.

## Suggested reading order

Start with the repository audit, then architecture review, optimization plan and roadmap. Do not implement the menu redesign or Remnawave update workflow before the foundational lifecycle/state/ownership design is accepted.


## Latest verified branch status — 2026-12-16

The original baseline and initial checkpoint text above are historical. The latest full source review is recorded in [the 2026-12-16 branch checkpoint](BRANCH_CHECKPOINT_2026-12-14.md#current-branch-checkpoint--exact-codetest-head-2ca41cc3addb35bbd9dc5502fbb79154839df163-2026-12-16), bound to code/test HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163`. PR #18 is open, Draft and mergeable. Push shell checks, PR shell checks and Remnawave migration fixtures all passed on that exact source/test HEAD (runs [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721), [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857) and [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881)).

For current continuation, use these documents together:

- [Refactoring roadmap](REFACTORING_ROADMAP.md) — current weighted estimate, ordered priorities and dependency gates.
- [Mutating action inventory](MUTATING_ACTION_INVENTORY.md) — exact registered/menu/dispatcher/CLI mutation boundaries.
- [Management UI inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md) — current action coverage and navigation/CLI limitations.
- [GeoIP transaction design](GEOIP_CACHE_TRANSACTION_DESIGN.md) — current transaction state and descriptor-relative integration gap.
- [GeoIP path-race audit](GEOIP_PATH_RACE_AUDIT.md) — operation-by-operation dirfd migration and acceptance gate.
- [Routing-control-plane GeoIP hardening](../03_workstreams/routing-control-plane/GEOIP_TRANSACTION_HARDENING.md) — implementation invariants and required next slice.

The latest estimate is **51% (uncertainty 47–55%)**. Do not treat this as a runtime-readiness percentage: Client Whitelist orchestration, the majority of mutation callsites, GeoIP end-to-end dirfd migration, ownership registration, restore, task-oriented navigation and disposable-VM/live acceptance remain open. No production mutation is authorized by this audit.


## Latest verified branch status — 2026-12-17

The current implementation checkpoint is exact HEAD 762ad4eff77e848574586807f0e0071542355ddf. PR #18 remains open, Draft and mergeable; GeoIP lifecycle PR #30 is closed/merged into the working branch. Exact-HEAD Push Fast/static + Integration/filesystem passed in run [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104), PR Fast/static + Integration/filesystem passed in [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529), and Migration/API fixtures passed in [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

The full GeoIP descriptor-relative apply/recovery lifecycle is now implemented and tested. Its parent-directory substitution finding is closed within the documented same-effective-UID trust model. GeoIP remains private-cache-only (runtime_active=false) and has no TUI/CLI action or active Xray Resource Directory integration.

Current overall weighted refactor estimate: 52% (48–56% uncertainty range). The next implementation task is WL-01, the Client Whitelist all-input preview plan. Read the current branch checkpoint, roadmap, execution guide and GeoIP transaction design together.


## CI follow-up — 2026-12-17

The latest manifest refresh initially used an unsupported GeoIP evidence-level string and failed Fast/static. The issue was metadata-only; Integration/filesystem and Migration/API passed. Fixed the value to the validator-supported `local_fixture_and_fault_injection` in commit `88cfeb5715ee11b492db3ade0251b06ec45017bc`. Fresh exact-HEAD push/PR/migration workflows are running: [Push 49966563800](https://github.com/brusvv/server-deployment/actions/runs/49966563800), [PR 49966569682](https://github.com/brusvv/server-deployment/actions/runs/49966569682), [Migration/API 49966569554](https://github.com/brusvv/server-deployment/actions/runs/49966569554).


## Current continuation — 2026-12-21

- [Branch consolidation and execution evidence](BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md) — current post-PR #54 exact canonical SHA, merged PRs/CI and branch disposition.
- [Client Whitelist consolidation status](CLIENT_WHITELIST_CONSOLIDATION_STATUS_2026-12-21.md) — PR #36/#38/#39 boundaries, seven fixes to preserve and all nine joint tests (BLOCKED / NOT RUN).
- [Parallel-agent handoff](PARALLEL_AGENT_HANDOFF_2026-12-17.md) — current Ownership, Client Whitelist and Backup/Restore handoff appended to historical content.


## Latest authoritative checkpoint — 2026-12-23

The canonical Integration branch is
`feature/mtproxyl-haproxy-nginx-inspector` at
`fd20e82d9c4c3113288413d65ba59bbdc16f8645`. Exact-head Push run
[51198568238](https://github.com/brusvv/server-deployment/actions/runs/51198568238) passed
Fast/static and Integration/filesystem.

The integrated branch now includes PRs #47, #63 and #67–#69. Current Draft
candidates are #70 (Ownership + Client Whitelist) and #71 (AUD-06 GHCR
resolver); source PRs #35 and #36 remain open. Integrated weighted readiness
is 54% (53.88%, uncertainty 51–57%); unmerged work is excluded.

See the latest dated sections in
[Branch Checkpoint](BRANCH_CHECKPOINT_2026-12-14.md),
[Refactoring Roadmap](REFACTORING_ROADMAP.md) and
[Branch Consolidation and Execution Plan](BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md).
VM/VPS/Panel/Node/firewall/traffic and production acceptance remain separate
gates. No branch cleanup or production operation was performed in this refresh.


### PR #71 current-head correction — 2026-12-23

PR #71 advanced to `49deb010201d8621be9fda0823ed1124aa31fca4` and now
contains GHCR resolution plus pinned eGamesAPI digest-lock admission for
seven OCI images and six Compose `up` call sites. Its current Push run
[51201184031](https://github.com/brusvv/server-deployment/actions/runs/51201184031) and PR run
[51201193788](https://github.com/brusvv/server-deployment/actions/runs/51201193788) were still
running when inspected. The PR body is stale and must be reconciled before
review/Ready. See the latest PR #71 addendum in the Branch Checkpoint and
Refactoring Roadmap. This unmerged work does not change integrated readiness.


### Latest PR #71 CI blocker — 2026-12-23

Canonical Integration report HEAD
`6366827176acaff2c049bec2051c46e5bad844c0` passed Push Fast/static and
Integration/filesystem CI in run
[51201558334](https://github.com/brusvv/server-deployment/actions/runs/51201558334).

PR #71 current head is `dc60b6e97b7f4f60ce6a9fcd9a5c8612627584dc`.
Its exact Push and PR runs [51201598573](https://github.com/brusvv/server-deployment/actions/runs/51201598573)
and [51201608511](https://github.com/brusvv/server-deployment/actions/runs/51201608511) both
failed. The manifest evidence level is now corrected, but two blockers remain:
the digest-admission test runner incorrectly calls `assertRaisesRegex` on
a plain class, and the eGamesAPI PTY fixture lacks the two newly required
Compose/digest helper files. PR #71 remains Draft; see the newest dated
addendum in the Branch Checkpoint and Refactoring Roadmap for exact details.


### PR #71 latest exact-head status — 2026-12-23

PR #71 currently points to `8960e76e072e05db18449a4c3b4c0b3c88046088`.
Push [51202641278](https://github.com/brusvv/server-deployment/actions/runs/51202641278) and
PR [51202649458](https://github.com/brusvv/server-deployment/actions/runs/51202649458) were
still running at the latest check. The preceding `e959af7...` attempt failed
in both workflows: Python-generated Compose cleanup syntax and a mismatched
temporary fake-lock path in the PTY fixture. The current head attempts to
address both. See the latest PR #71 addendum in the Branch Checkpoint and
Refactoring Roadmap. PR remains Draft; no candidate work is counted in
integrated readiness.


### PR #71 latest head — 2026-12-23

PR #71 current candidate is `9b30300eda679a86adc24735f9627a7a816e7369`.
Push [51203300436](https://github.com/brusvv/server-deployment/actions/runs/51203300436) and
PR [51203311405](https://github.com/brusvv/server-deployment/actions/runs/51203311405) were
still running at the latest check. The latest change adds reproducible
dependency-lock metadata, same-input lock reuse coverage and missing
upstream fixture shell files. Earlier `ddc1346...` failed due to generated
Python f-string cleanup syntax and an incomplete PTY checkout fixture.
PR remains Draft; see the newest Branch Checkpoint addendum for exact gates.


### PR #71 latest CI blocker — 2026-12-23

PR #71 current head is `4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3`.
Its PR workflow [51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100)
has Integration/filesystem PASS but Fast/static FAIL. The Fast failure is
the post-patch assertion that `src/nginx/install_panel_node.sh` still
contains a mutable tagged Compose image. See the latest dated Branch
Checkpoint and Roadmap sections for the exact next steps. Keep PR Draft.


## PR #71 exact-head status correction — 2026-12-23

Canonical Integration HEAD
`2078a9e4b1804fd9044d8a563bd55399caf63416` passed exact Push
[51204150379](https://github.com/brusvv/server-deployment/actions/runs/51204150379) with both
regression jobs green.

PR #71 HEAD `4a1d8f5dbf97f2c829c50fc11e6c888eed6d74f3` remains Draft; exact
Push [51203433841](https://github.com/brusvv/server-deployment/actions/runs/51203433841) and PR
[51203448100](https://github.com/brusvv/server-deployment/actions/runs/51203448100) passed
Integration/filesystem but failed Fast/static. Root cause is a false-positive
mutable-tag regex matching the colon in valid `@sha256:<digest>` references.
See the newest checkpoint/roadmap sections for the reference-aware parser
fix and adversarial test matrix. Do not count #71 as integrated readiness.
