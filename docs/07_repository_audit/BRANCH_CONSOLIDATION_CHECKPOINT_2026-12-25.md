> **Historical snapshot — 2026-12-25.** The 13-ref inventory below is no longer current. Several branches have since been deleted, PR #70 and PR #83 have been closed as superseded, and the sole integration candidate is PR #84. Do not follow the old KEEP/ARCHIVE labels without checking the current PR #84 consolidation disposition. No production or runtime acceptance is implied by this archive.

# Branch Consolidation Checkpoint — 2026-12-25

## 1. Scope and safety

Repository: `brusvv/server-deployment`

Authoritative isolated Client Whitelist recovery branch: `work/client-whitelist-recovery-audit-20261225`.

This document is a read-only branch inventory and evidence-based disposition. It does **not** archive, delete, merge, force-push, reset or rebase any published branch. All 13 listed refs remain present. No merge was made into `main`, Canonical Integration, PR #70 or PR #83. The recovery work was not run against production, a live Remnawave Panel or the user's VPS.

The snapshot below was refreshed from GitHub after the F-02 code/test and documentation work. Compare counts are relative to Canonical Integration unless otherwise stated. They are graph facts, not quality scores.

## 2. Canonical and protected refs

| Ref | HEAD | Disposition |
|---|---|---|
| `main` (default) | `1d32629310802c770547aa352c16e7908cff7378` | KEEP — protected default branch |
| `feature/mtproxyl-haproxy-nginx-inspector` (Canonical Integration) | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | KEEP — protected integration branch |
| `audit/pr83-self-review-20261225` | `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba` | KEEP — immutable audit baseline |
| `reconcile/pr70-into-current-canonical-20261224` (PR #83 head) | `27c70a1a71adfc961e5f8f02a79163c7557883c2` | KEEP — open PR #83 |
| `reconcile/ownership-whitelist-lifecycle-2026-12-22` (PR #70 head) | `6e3228cce58895b26492aac6255eb3a950564f23` | KEEP — open PR #70 |
| `work/client-whitelist-recovery-audit-20261225` | `d7634097ec3fde6058bf5a98d5a07fe676ba8cbf` | KEEP — authoritative isolated recovery branch |

Canonical comparison anchor: `d87d0604994d71f1f21bcc5ab03ce5015a40a248`.

## 3. Complete live branch inventory (13 refs)

| Branch | Exact HEAD | Merge-base with Canonical | Ahead | Behind | Unique commits vs Canonical | PR mapping | Disposition |
|---|---|---|---:|---:|---:|---|---|
| `audit/pr83-self-review-20261225` | `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | 10 | 0 | 10 | audit baseline for #83 | KEEP |
| `feature/client-whitelist-crash-recovery-20261225` | `000599778e6a9ad66c1b4278ac7488692f061f79` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | 63 | 0 | 63 | no current PR | ARCHIVE CANDIDATE |
| `feature/client-whitelist-crash-recovery-agent2-20261225` | `19fd7d4c43628955a9ff9f920913155274706c35` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | 11 | 0 | 11 | no current PR | ARCHIVE CANDIDATE |
| `feature/client-whitelist-transaction-lifecycle` | `70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e` | `f86896a2bec9b007b677082a3578b5ee781ccdf5` | 243 | 443 | 243 | #36 and #38, both closed unmerged | KEEP |
| `feature/mtproxyl-haproxy-nginx-inspector` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | same | 0 | 0 | 0 | #18 is closed unmerged and targeted a different design branch | KEEP |
| `feature/ownership-provenance-lifecycle` | `e23648d84669f5d8c71e49361be7281d0cafbd5d` | `f86896a2bec9b007b677082a3578b5ee781ccdf5` | 278 | 443 | 278 | #35 closed unmerged; #37 merged to candidate integration; #61 merged into this branch | KEEP |
| `feature/remnawave-user-migration` | `bad7de27ce085e9801e98989b2767b5654ca0ddc` | `e85de5a45c4f55c9b18756ffba6094b76b372f8e` | 88 | 2902 | 88 | #13 merged into this branch, not Canonical | KEEP |
| `fix/warp-local-panel-api` | `0fd628cc594d556ff102be17ba08f5c6ed1a745c` | `52ac98c7893109dcc15a83ebbf5a0ed6f20d85bc` | 22 | 4159 | 22 | no current PR found | KEEP |
| `main` | `1d32629310802c770547aa352c16e7908cff7378` | `cae98947e6f8f19dc8422a3dd7cfa818a0922226` | 3 | 4491 | 3 | default branch | KEEP |
| `reconcile/ownership-whitelist-lifecycle-2026-12-22` | `6e3228cce58895b26492aac6255eb3a950564f23` | `fd20e82d9c4c3113288413d65ba59bbdc16f8645` | 599 | 190 | 599 | #70 OPEN / Draft | KEEP |
| `reconcile/pr70-into-current-canonical-20261224` | `27c70a1a71adfc961e5f8f02a79163c7557883c2` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | 6 | 0 | 6 | #83 OPEN / Draft | KEEP |
| `work/client-whitelist-recovery-audit-20261225` | `d7634097ec3fde6058bf5a98d5a07fe676ba8cbf` | `d87d0604994d71f1f21bcc5ab03ce5015a40a248` | 140 | 0 | 140 | no current PR | KEEP |

The list is complete for the GitHub branch listing at the snapshot time. No other branch refs were returned.

## 4. PR map and integration interpretation

| PR | State | Head branch | Base | What its merge state actually proves |
|---|---|---|---|---|
| #13 | CLOSED / MERGED | `docs/remnawave-live-acceptance` | `feature/remnawave-user-migration` | Documentation landed in the migration workstream only, not Canonical |
| #18 | CLOSED / unmerged / Draft | Canonical branch at an old PR head | `feature/sni-cutover-manager-design` | No integration evidence for current Canonical |
| #35 | CLOSED / unmerged | `feature/ownership-provenance-lifecycle` | Canonical | Ownership pilot was not merged to Canonical |
| #36 | CLOSED / unmerged / Draft | `feature/client-whitelist-transaction-lifecycle` | Canonical | Client Whitelist workstream was not merged to Canonical |
| #37 | CLOSED / MERGED | `feature/ownership-provenance-lifecycle` (PR head `a6b79e...`) | `integration/workstreams-candidate` | Candidate integration only; current branch continued after that PR head |
| #38 | CLOSED / unmerged / Draft | `feature/client-whitelist-transaction-lifecycle` | `integration/workstreams-candidate` | Candidate proposal was not merged |
| #57 | CLOSED / MERGED | `fix/client-whitelist-managed-sidecar-binding-2026-12-21` | `feature/client-whitelist-transaction-lifecycle` | Sidecar change landed in that workstream branch only |
| #58 | CLOSED / MERGED | `fix/client-whitelist-recovery-lock-cas-2026-12-21` | sidecar-binding fix branch | Lock/recovery change landed in that fix branch only |
| #61 | CLOSED / MERGED | `fix/ownership-runbook-launcher-clean-check-2026-12-22` | `feature/ownership-provenance-lifecycle` | Ownership change landed in that workstream branch only |
| #70 | OPEN / Draft / mergeable=false | `reconcile/ownership-whitelist-lifecycle-2026-12-22` | Canonical | Not integrated |
| #83 | OPEN / Draft / mergeable=true | `reconcile/pr70-into-current-canonical-20261224` | Canonical | Not integrated |

A CLOSED PR is not proof of Canonical integration. Candidate branch merges (#37) and merges into feature branches (#13, #57, #58, #61) remain local to those respective workstreams.

## 5. Agent 2 ADR decision

Agent 2's unique commit is `19fd7d4c43628955a9ff9f920913155274706c35`. It added `docs/02_architecture/CLIENT_WHITELIST_CRASH_RECOVERY_ADR.md`, alongside the first lifecycle/test implementation.

The duplicate ADR specifies requirements that must not be lost:
- durable private backup and PREPARED journal before external effects;
- ordered per-template PATCH_INTENT, PATCH, full GET/read-back, then PATCH_VERIFIED;
- sidecar intent, atomic publication, file and directory fsync, exact read-back;
- corresponding DISABLE restore sequence;
- recovery classification BEFORE/AFTER/THIRD/UNKNOWN, no success inference from HTTP response;
- complete inventory and explicit operator confirmation tied to transaction/evidence identity;
- idempotent restart/recovery and journal/evidence retention;
- raw sidecar byte SHA-256 with PRESENT/ABSENT identity;
- explicit statement that local flock and GET→compare→PATCH are not server-side CAS.

**Canonical document decision:** keep only `docs/02_architecture/ADR_CLIENT_WHITELIST_CRASH_RECOVERY.md` as the maintained ADR in Working. The duplicate Agent 2 filename is not copied into Working. Its requirements are now incorporated into the canonical ADR and runbook, including schema-v2 exact raw-byte before/after images, backup-before-journal, backup hash binding, RENAME_EXCHANGE/RENAME_NOREPLACE semantics, file/directory fsync, fail-closed behavior and F-05 separation. The Agent 2 branch remains preserved as an archive candidate; its unique commit/history is not deleted.

## 6. Long recovery's five commits absent from Working history

Long recovery and Working share merge-base `ab4bb2ce60bdae3bdec230f7682c7593149fb6e6`. At this snapshot, Working is 33 commits ahead of Long and Long is 5 commits ahead of Working. These five commits are **absent from Working history**, so their functional changes were reviewed and carried forward; they were not cherry-picked or rewritten.

| Commit | Original change | Functional-equivalence check in Working |
|---|---|---|
| `27ed17b4f7b75e2f88bf599ec822119abe18bb8c` | Classify identical before/after resources as BOTH in Panel and sidecar classification; treat BOTH as a no-op in compensation and an exact image for COMMIT_INTENT | Equivalent behavior is present in `_classify_resource` / `_classify_sidecar`; Working requires both canonical payload and raw-byte image identity for BOTH. Regression tests cover no-op templates/sidecars and COMMIT_INTENT. The Working rule is strictly stronger than Long's canonical-only sidecar check |
| `649eba5916b7878fc5a703fb9ac2860f63820aec` | Preserve corrupt journal bytes on preflight failure; final DISABLE inventory before COMMIT_INTENT | Working preserves invalid lifecycle/journal bytes, writes separate diagnostic evidence, surfaces evidence-write failure, re-reads all templates and sidecar after restore, and blocks OFF on late drift. Tests cover corrupt journal/evidence failure and late operator edit |
| `3d6453f4082aa6392b246520aca937f75cf7a227` | Documentation/manifest checkpoint | Superseded by current canonical ADR, runbook, defect backlog and manifest with exact source/test SHA and newer CI run identifiers |
| `e03bc77352d04ba363588e76f12d8a42a93bab93` | Unique DELIVERY_CONTROL F-02 checkpoint | Its historical milestone/evidence was carried into Working's DELIVERY_CONTROL addendum, then superseded with schema-v2/raw-byte and latest CI details |
| `000599778e6a9ad66c1b4278ac7488692f061f79` | Tip-neutral documentation refresh | No unique runtime algorithm; the current Working documentation and manifest supersede it |

The two implementation commits were reviewed at algorithm/test level, not just by commit subject:
- BOTH logic was compared at classification, compensation skip, COMMIT_INTENT eligibility and exact regression assertions.
- Corrupt-journal handling was compared at exception path, byte-preservation side effects, evidence write failure, and DISABLE final-read/rollback path.
Working adds raw-byte sidecar identity, schema-v2 backup integrity and fresh-process/SIGKILL evidence beyond these Long implementations.

**Long recovery disposition:** functionally superseded for the Client Whitelist recovery workstream and an ARCHIVE CANDIDATE. It remains published and unchanged. Do not delete it without separate authorization.

## 7. Other unique-workstream branches

- `feature/client-whitelist-transaction-lifecycle`: KEEP. It is highly diverged (243 ahead / 443 behind Canonical), carries substantial unique historical Client Whitelist code, and PR #36/#38 were not merged. The present F-02 branch does not justify deleting this unrelated historical workstream without a separate whole-branch semantic audit.
- `feature/ownership-provenance-lifecycle`: KEEP. PR #37 merged to a candidate branch only; PR #61 landed in this branch; it has 278 unique commits relative to its Canonical merge-base and contains continuing ownership work.
- `feature/remnawave-user-migration`: KEEP. Independent migration workstream with 88 commits ahead of its merge-base; PR #13 merged into this branch only.
- `fix/warp-local-panel-api`: KEEP. 22 unique commits relative to its merge-base; no complete semantic supersession audit was performed here.
- `work/ownership-vm-harness-repin-20261224`: KEEP. Related ownership VM harness workstream; 589 ahead / 190 behind its merge-base. Not proven superseded.
- `reconcile/ownership-whitelist-lifecycle-2026-12-22`: KEEP, open PR #70.
- `reconcile/pr70-into-current-canonical-20261224`: KEEP, open PR #83.

## 8. KEEP / ARCHIVE / DELETE decision

### KEEP
- `main`
- `feature/mtproxyl-haproxy-nginx-inspector`
- `audit/pr83-self-review-20261225`
- `reconcile/ownership-whitelist-lifecycle-2026-12-22`
- `reconcile/pr70-into-current-canonical-20261224`
- `work/client-whitelist-recovery-audit-20261225`
- `feature/client-whitelist-transaction-lifecycle`
- `feature/ownership-provenance-lifecycle`
- `feature/remnawave-user-migration`
- `fix/warp-local-panel-api`
- `work/ownership-vm-harness-repin-20261224`

### ARCHIVE CANDIDATE (not archived/deleted)
- `feature/client-whitelist-crash-recovery-agent2-20261225` — its unique ADR requirements and initial implementation are retained in the canonical ADR/Working branch; original ref remains untouched.
- `feature/client-whitelist-crash-recovery-20261225` — the two implementation corrections and documentation checkpoints are functionally represented in Working; original ref remains untouched.

### DELETE CANDIDATE
- **None.** No branch was proven to have zero unique value across its full history in this task. No delete permission was given.

## 9. F-02 implementation and exact-head test evidence

Latest code/test SHA verified in this workstream: `f7d306d1dbf6140cc0bc0d5e4fe3b7b28b040475`.

Push #8957 (`51784944058`):
- Fast/static job `160092826790`: SUCCESS.
- Integration/filesystem job `160092826406`: SUCCESS.
- Logs explicitly contain the Client Whitelist API lifecycle and crash-recovery contract suite pass markers; the Fast suite also reports 23 unittest tests OK.

Manifest checkpoint `51d283d210a95e0a9b21589aebe79c8639508d62` and DELIVERY_CONTROL checkpoint `d7634097ec3fde6058bf5a98d5a07fe676ba8cbf` are documentation/status commits after the code/test SHA. Their own workflow checks ran successfully; they do not replace the exact source/test SHA recorded above.

F-02 implementation is fixture/CI verified. Independent Code Review and Security Review remain pending. Ubuntu Server 24.04 disposable VM Runtime Acceptance and live Panel acceptance remain NOT_RUN.

## 10. Separate release gates / completion metrics

- **Branch inventory/consolidation assessment:** 100% of the requested 13-ref inventory and disposition completed; no branch mutations made.
- **F-02 implementation:** complete to the current checked-in acceptance matrix and CI-tested at the exact source/test SHA above. Independent approval still pending.
- **F-05:** OPEN; reviewed backend PATCH path has no demonstrated server-side ETag/If-Match/revision predicate or server lock. Local flock/GET→compare→PATCH is not CAS.
- **Integration Completion (this recovery workstream):** 0%; no merge to Canonical, PR #83 or main was authorized/performed.
- **Runtime Acceptance:** NOT_RUN; no separate disposable Ubuntu Server 24.04 VM was used.
- **Weighted whole-repository Refactoring Completion:** not recalculated by this branch-focused task. The prior repository checkpoint was approximately 52% integrated (approximately 54% potential), but this is inherited historical context, not a new exact-head measurement.
- **MUP Completion:** NOT READY. Client Whitelist CI does not establish system-wide MUP, runtime, ownership, backup/restore or independent review completion.

## 11. Decision log / no-loss statement

1. Preserve all original published refs and histories.
2. Keep `work/client-whitelist-recovery-audit-20261225` as the single authoritative Client Whitelist recovery work branch; do not create another recovery branch.
3. Use `ADR_CLIENT_WHITELIST_CRASH_RECOVERY.md` as the sole maintained canonical ADR; duplicate Agent 2 ADR requirements have been transferred.
4. Treat the two Long implementation fixes as functionally equivalent and carried forward; keep their original commits in the Long branch history.
5. Carry Long's unique Delivery Control evidence into Working and update it to current exact SHA/CI state.
6. Classify Agent 2 and Long recovery as archive candidates only. No branch was archived or deleted.
7. Preserve F-01/F-03/F-04 commits and existing regression assertions.
8. Keep F-05, Runtime Acceptance, independent review and MUP as separate open gates.

**No unique code or requirements were deleted or overwritten in this consolidation. No branch cleanup operation has been executed.** This statement is limited to the four recovery branches and the commit/ADR/workstream comparisons documented above; it is not a claim that every one of the 13 branches has been exhaustively audited for every line of unique code.

## 12. Agent 8 branch and P1 checkpoint — 2026-12-26

Fresh branch inventory: 14 refs. Canonical Integration remains d87d0604994d71f1f21bcc5ab03ce5015a40a248; Authoritative Working remains 06c1097234f1bf99844ca49312d8eaadc5b4d687. The final tested source/test SHA is 6289ce7ead0fe42a95efe4973bab751f6ba6150f (163 ahead / 0 behind Canonical; 19 ahead / 0 behind Working). The documentation checkpoint parent HEAD was 0b0b066cfd125cd2f777fe156a653602796e5553 (169 ahead / 0 behind Canonical; 25 ahead / 0 behind Working). The two counts differ because six documentation/manifest commits follow the tested source/test SHA. Do not merge the remediation branch wholesale.

| Branch | HEAD | Ahead / behind Canonical | Disposition |
|---|---|---:|---|
| main | 1d32629310802c770547aa352c16e7908cff7378 | +3 / -4491 | KEEP — default branch |
| audit/pr83-self-review-20261225 | c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba | +10 / 0 | KEEP — audit baseline |
| feature/client-whitelist-crash-recovery-20261225 | 000599778e6a9ad66c1b4278ac7488692f061f79 | +63 / 0 | KEEP — unique history; archive candidate only after line-by-line transfer verification |
| feature/client-whitelist-crash-recovery-agent2-20261225 | 19fd7d4c43628955a9ff9f920913155274706c35 | +11 / 0 | KEEP — unique history/ADR provenance; no deletion |
| feature/client-whitelist-transaction-lifecycle | 70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e | +243 / -443 | KEEP — heavily diverged historical workstream |
| feature/mtproxyl-haproxy-nginx-inspector | d87d0604994d71f1f21bcc5ab03ce5015a40a248 | 0 / 0 | KEEP — Canonical Integration |
| feature/ownership-provenance-lifecycle | e23648d84669f5d8c71e49361be7281d0cafbd5d | +278 / -443 | KEEP — separate Ownership stream |
| feature/remnawave-user-migration | bad7de27ce085e9801e98989b2767b5654ca0ddc | +88 / -2902 | KEEP — unrelated migration stream |
| fix/warp-local-panel-api | 0fd628cc594d556ff102be17ba08f5c6ed1a745c | +22 / -4159 | KEEP — separate API fix |
| reconcile/ownership-whitelist-lifecycle-2026-12-22 | 6e3228cce58895b26492aac6255eb3a950564f23 | +599 / -190 | KEEP — PR #70 head; untouched |
| reconcile/pr70-into-current-canonical-20261224 | 27c70a1a71adfc961e5f8f02a79163c7557883c2 | +6 / 0 | KEEP — PR #83 head; untouched |
| work/client-whitelist-recovery-audit-20261225 | 06c1097234f1bf99844ca49312d8eaadc5b4d687 | +144 / 0 | KEEP — Authoritative Working |
| work/client-whitelist-sidecar-toctou-20261226 | 0b0b066cfd125cd2f777fe156a653602796e5553 | +169 / 0 | KEEP — isolated P1 remediation (docs checkpoint parent; source/test SHA 6289ce7) |
| work/ownership-vm-harness-repin-20261224 | e2e6be273dded15046f5dee283ec108a3ff7d73b | +589 / -190 | KEEP — separate VM harness workstream |

PR #70 remains OPEN / Draft / mergeable=false (64 changed files); PR #83 remains OPEN / Draft / mergeable=true (63 changed files). Both still target Canonical; neither was closed, retargeted or merged. No branch was deleted.

### Agent 8 evidence and disposition

- Agent 8 added deterministic adversarial checks for same-JSON/different-raw bytes, parser-time path replacement, missing Sidecar/private parent, expected-PRESENT missing Sidecar, corruption, symlink, hardlink, wrong owner/mode, non-regular object, duplicate JSON keys, stale recovery inventory, repeated blocked recovery and the post-final-check terminal race for both ACTIVE and OFF.
- Run #8974 (51872270380) on 173cf8d708d3e3069187a730adac47648034008c failed exactly on the missing Sidecar under mode 0755; this reproduced an implementation gap.
- Run #8975 (51872376249) on 6dd619417dd33cf5107a502da6fea693e8089081: Fast/static 160372651124 SUCCESS; Integration/filesystem 160372650875 SUCCESS. The Fast log includes the Agent 8 adversarial pass marker.
- The expected-PRESENT/missing-path case passed in Run #8976. The final O_NONBLOCK/FIFO addition is on source/test SHA 6289ce7ead0fe42a95efe4973bab751f6ba6150f; exact-head Run #8984 (51872939164) passed Fast/static job 160374553305 and Integration/filesystem job 160374553842.

The post-final-revalidation race is a confirmed concurrency gap: an independent writer can change the Sidecar after the final snapshot and before terminal journal archival/state write, allowing ACTIVE/OFF to be published while current Sidecar bytes are third-party. The lifecycle flock serializes only cooperating writers on the same state-file path. renameat2 CAS covers Sidecar publish/remove, not compound Panel + Sidecar + journal terminalization.

### Integration preparation

Do not transfer the 169-commit documentation checkpoint branch or the 144-commit Working branch as a single unit. Canonical lacks the typed Client Whitelist Action Registry, immutable candidate module, and the F-02 crash-recovery suite; those are dependencies of the lifecycle implementation, alongside the modifications to the existing lifecycle/API/Response Rules integration, action/menu bindings and CI/manifest registration. Prepare a clean F-02-only integration branch from Canonical with the minimum dependency slice after a fresh dependency/path audit. Explicitly exclude Ownership, Updater, Installer, unrelated Source Provider, Backup/Restore and VM harness workstreams. PR #70/#83 are separate reconciliation candidates, not an F-02 minimal diff.

**Current decision:** F-02 P1 PARTIALLY MITIGATED; no Canonical merge; Runtime Acceptance NOT_RUN; F-05 OPEN; MUP NOT_READY.

### Final source/test and branch checkpoint — 2026-12-26

Final tested source/test SHA is 6289ce7ead0fe42a95efe4973bab751f6ba6150f, 163 ahead / 0 behind Canonical and 19 ahead / 0 behind Authoritative Working. Run #8984 (51872939164) passed both exact-head jobs: Fast/static 160374553305 and Integration/filesystem 160374553842. The tested tree includes FIFO/O_NONBLOCK rejection. Six documentation/manifest commits followed that source/test SHA; the docs checkpoint parent was 0b0b066cfd125cd2f777fe156a653602796e5553 (+169 Canonical / +25 Working).

No branch has been deleted, archived, force-pushed, reset or rebased. PR #70 and #83 remain Open/Draft. P1 remains PARTIALLY MITIGATED because the deterministic post-final-check writer race can still produce ACTIVE/OFF despite changed Sidecar bytes. Runtime Acceptance is NOT_RUN; integration diff remains BLOCKED.

## 15. Agent 9 — Terminal-state Sidecar concurrency acceptance checkpoint (2026-12-26)

| Ref | SHA / state | Disposition |
|---|---|---|
| feature/mtproxyl-haproxy-nginx-inspector | d87d0604994d71f1f21bcc5ab03ce5015a40a248 | Canonical Integration; unchanged |
| main | 1d32629310802c770547aa352c16e7908cff7378 | Default branch; unchanged |
| work/client-whitelist-recovery-audit-20261225 | 06c1097234f1bf99844ca49312d8eaadc5b4d687 | Authoritative Working; unchanged |
| work/client-whitelist-sidecar-toctou-20261226 | 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1 | Agent 8 remediation; retained |
| work/client-whitelist-terminal-state-race-20261226 | 466a2d4ea0a616a94bae8d500454ac5c35b5127b | Agent 9 acceptance candidate; retained |
| feature/client-whitelist-crash-recovery-20261225 | 000599778e6a9ad66c1b4278ac7488692f061f79 | Retain; unique commits remain |
| feature/client-whitelist-crash-recovery-agent2-20261225 | 19fd7d4c43628955a9ff9f920913155274706c35 | Retain; unique ADR/source history remains |

Fresh inventory: 15 branches. PR #70 remains OPEN/Draft/mergeable=false; PR #83 remains OPEN/Draft/mergeable=true. Neither was modified, closed or merged. No branch was deleted, renamed, force-pushed, reset or rebased.

### Agent 9 source/test and CI acceptance

Source/test SHA: 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58

Run #9013 / 51877730608:
- Fast/static 160389601301 SUCCESS.
- Integration/filesystem 160389601554 SUCCESS.

The Fast log includes Client Whitelist API/lifecycle, crash-recovery, Agent 8 snapshot adversarial, Agent 9 directory-inode concurrency, multi-directory/SIGKILL, terminal-state persistence SIGKILL, Sidecar in-place/rename/unlink/symlink race matrix and same-UID lock-bypass trust-boundary markers. Integration log reports Integration/local regression suite passed.

Relative to Agent 8 remediation base 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1, Agent 9 implementation/test/doc checkpoint at source/test acceptance is 21 commits ahead / 0 behind. The branch inherits unrelated ancestry and is not an integration-ready branch from Canonical: do not merge its full history. At the source/test SHA, the branch was 191 commits ahead / 0 behind Canonical and 47 ahead / 0 behind Authoritative Working. A clean F-02 dependency slice must be constructed separately after independent review.

### Final disposition

P1 terminal-state race is **CLOSED WITHIN THE DECLARED TRUST MODEL**: supported lifecycle writers sharing the canonical state path and service identity cannot change Sidecar between final revalidation and ACTIVE/OFF persistence. Root or same-service-UID code that ignores the advisory lock can bypass it; root is a trusted host administrator. If root is adversarial, P1 remains OPEN.

F-02 is READY FOR INDEPENDENT REVIEW, not accepted. Runtime Acceptance is NOT_RUN (no disposable Ubuntu Server 24.04 VM). F-05 remains OPEN. Canonical/main merge NOT_EXECUTED. PR #70/#83 unchanged. No branch deletion.

### Final Agent 9 documentation HEAD — 2026-12-26

After the acceptance report, manifest and final ADR/runbook/backlog/writer-audit updates, the current Agent 9 branch HEAD is a88192d12fb8b8c5cc2070c047c44902f2b9e7a3. Relative to Canonical it is 201 commits ahead / 0 behind (merge-base remains Canonical); relative to Authoritative Working it is 57 ahead / 0 behind; relative to Agent 8 remediation it is 31 ahead / 0 behind. The tested implementation SHA remains 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58, which passed Run #9013. The final docs/manifest HEAD requires its own CI run before the complete branch checkpoint can be marked green.

The diff from Agent 8 remediation is limited to the two lifecycle/lease source files, the Client Whitelist crash-recovery test, ADR-CLW-002, the F-02 ADR supersession addendum, Runbook, Defect Backlog, Writer Path Audit, Delivery Control, Branch Consolidation Checkpoint, Test Manifest and Terminal Concurrency Acceptance Report. It does not contain config/domains.env changes. It remains unsuitable for wholesale merge because it inherits 170+ unrelated commits from earlier history.

### Final remote tip after manifest convergence — 2026-12-26

The branch HEAD is now 1f255f5c4d45070454306061a1d9eb7f2caa92ba. It is 203 commits ahead / 0 behind Canonical (merge base d87d0604994d71f1f21bcc5ab03ce5015a40a248), 59 ahead / 0 behind Authoritative Working (merge base 06c1097234f1bf99844ca49312d8eaadc5b4d687), and 33 ahead / 0 behind Agent 8 remediation (merge base 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1). The source/test code remains 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58; the commits after it are acceptance/report/manifest/branch documentation corrections. Run #9025 (51878554853) passed both jobs on the manifest-converged HEAD: Fast/static 160392348286 SUCCESS and Integration/filesystem 160392348122 SUCCESS.

The branch remains an acceptance candidate only. Do not merge the inherited 203-commit branch into Canonical; build a minimal dependency slice separately after independent review. Canonical and main refs remain unchanged; PR #70/#83 remain open/draft and untouched; no branches were deleted.

### Final Agent 9 tip including pre-publication SIGKILL proof — 2026-12-26

The branch HEAD is 466a2d4ea0a616a94bae8d500454ac5c35b5127b. It is 205 commits ahead / 0 behind Canonical (merge base d87d0604994d71f1f21bcc5ab03ce5015a40a248), 61 ahead / 0 behind Authoritative Working (merge base 06c1097234f1bf99844ca49312d8eaadc5b4d687), and 35 ahead / 0 behind Agent 8 remediation (merge base 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1).

Commit 466a2d4 was authored by the repository owner and adds a real SIGKILL test after Sidecar temp-stage write/fsync but before renameat2 publication. Run #9027 (51878923841) passed exact-head Fast/static job 160393873205 and Integration/filesystem job 160393872897. Fast log contains “Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed”; Integration log contains “Integration/local regression suite passed”. This supersedes the earlier NOT_RUN row for that exact crash boundary.

The final branch still inherits a large unrelated history and is not suitable for wholesale merge. Canonical and main refs remain unchanged; PR #70 and #83 remain Open/Draft and untouched; all 15 branches are retained. Runtime Acceptance remains NOT_RUN; F-05 remains OPEN; independent review remains pending.


## 18. Agent 11 F-02 remediation branch — 2026-12-26

- Remediation branch: `work/f02-state-identity-fork-safe-remediation`
- Exact source/test HEAD: `197427741621008d0458e21a98da153989c51dc2`
- Parent: Agent 9 exact HEAD `2f9486ae57bd919b7af9be4b04500896d7de1d4d`
- Compare: 29 commits ahead / 0 behind Agent 9 base; five paths changed.
- Changed paths: `lib/routing/client_whitelist_candidate.py`, `lib/routing/client_whitelist_lifecycle.py`, `tests/ci-fast.sh`, `tests/client-whitelist-crash-recovery.py`, `tests/client-whitelist-transaction.py`.
- Exact source/test Push Run #9066 (`51899825228`): Fast/static `160460540404` SUCCESS; Integration/filesystem `160460540516` SUCCESS.
- No changes to `main` (`1d32629310802c770547aa352c16e7908cff7378`) or Canonical Integration (`d87d0604994d71f1f21bcc5ab03ce5015a40a248`). PR #70 remains OPEN/Draft at `6e3228cce58895b26492aac6255eb3a950564f23`; PR #83 remains OPEN/Draft at `27c70a1a71adfc961e5f8f02a79163c7557883c2`. No merges, force-pushes, resets, rebases or branch deletions.
- `config/domains.env` is absent from the changed path set. F-05 remains OPEN. Runtime Acceptance is NOT_RUN.

## 19. Final Agent 11 / Claude F-02 checkpoint and branch inventory — 2026-12-26

### Exact source/test evidence

Remediation branch: work/f02-state-identity-fork-safe-remediation
Source/test SHA: 662fe050d98c3ea7c5f445baae428bf3f18e302a
Agent 9 base: 2f9486ae57bd919b7af9be4b04500896d7de1d4d
Compare to Agent 9: 44 commits ahead / 0 behind; 15 paths changed (7 implementation/test paths plus the 8 documentation/manifest paths).

Run #9081 (51905195675) on exact source/test SHA:
- Fast/static 160477793002: SUCCESS.
- Integration/filesystem 160477792532: SUCCESS.
- URL: https://github.com/brusvv/server-deployment/actions/runs/51905195675

Fast/static confirms C-01…C-14, N-1…N-7 current reproductions, A10-01/A10-02 including PID-owner checks, Agent 8/9 adversarial/SIGKILL suites and the existing F-01/F-03/F-04 regression suites.

### Branch inventory snapshot at source/test HEAD 662fe050d98c3ea7c5f445baae428bf3f18e302a

"Unique commits" is the branch-only ahead_by count from GitHub compare final-remediation...branch; "files" is the count of unique paths reported by that comparison. "Agent 9 relation" is branch...Agent9-base expressed as branch ahead / behind Agent 9. These counts are not a recommendation to merge or delete.

| Branch | HEAD SHA | Last commit (UTC) | Unique commits vs remediation / files | Relation to Agent 9 (ahead/behind) | Related PRs | Recommendation |
|---|---|---|---:|---:|---|---|
| audit/pr83-self-review-20261225 | c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba | 2026-12-25 01:08 | 0 / 0 | 0 / 203 | none on this ref | KEEP UNTIL AUDIT — retained review evidence/ancestor |
| feature/client-whitelist-crash-recovery-20261225 | 000599778e6a9ad66c1b4278ac7488692f061f79 | 2026-12-25 08:52 | 5 / 8 | 5 / 155 | no current PR ref | DO NOT DELETE — unique lifecycle/test/docs commits |
| feature/client-whitelist-crash-recovery-agent2-20261225 | 19fd7d4c43628955a9ff9f920913155274706c35 | 2026-12-25 07:32 | 1 / 9 | 1 / 203 | no current PR ref | DO NOT DELETE — unique ADR/action/lifecycle/CI commit |
| feature/client-whitelist-transaction-lifecycle | 70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e | 2026-12-21 23:56 | 243 / 34 | 243 / 656 | #36 and #38 CLOSED, unmerged | DO NOT DELETE — substantial unique unmerged work |
| feature/mtproxyl-haproxy-nginx-inspector | d87d0604994d71f1f21bcc5ab03ce5015a40a248 | 2026-12-24 13:30 | 0 / 0 | 0 / 213 | #18 historical/closed, unmerged, different head | KEEP — Canonical Integration |
| feature/ownership-provenance-lifecycle | e23648d84669f5d8c71e49361be7281d0cafbd5d | 2026-12-21 23:47 | 278 / 31 | 278 / 656 | #35 CLOSED/unmerged; #37 merged at an earlier head | DO NOT DELETE — unique ownership/systemd/VM work remains |
| feature/remnawave-user-migration | bad7de27ce085e9801e98989b2767b5654ca0ddc | 2026-12-16 23:47 | 88 / 8 | 88 / 3115 | no current PR ref | DO NOT DELETE — separate unique migration workstream |
| fix/warp-local-panel-api | 0fd628cc594d556ff102be17ba08f5c6ed1a745c | 2026-11-27 | 22 / 15 | 22 / 4372 | no current PR ref | DO NOT DELETE — unique WARP/Panel changes |
| main | 1d32629310802c770547aa352c16e7908cff7378 | 2026-12-16 | 3 / 3 | 3 / 4704 | default branch | KEEP — default primary branch; modification is outside authorized scope |
| reconcile/ownership-whitelist-lifecycle-2026-12-22 | 6e3228cce58895b26492aac6255eb3a950564f23 | 2026-12-24 13:23 | 599 / 64 | 599 / 403 | #70 OPEN / Draft | KEEP — open PR head |
| reconcile/pr70-into-current-canonical-20261224 | 27c70a1a71adfc961e5f8f02a79163c7557883c2 | 2026-12-24 15:07 | 0 / 0 | 0 / 207 | #83 OPEN / Draft | KEEP — open PR head |
| work/client-whitelist-recovery-audit-20261225 | 06c1097234f1bf99844ca49312d8eaadc5b4d687 | 2026-12-25 12:41 | 0 / 0 | 0 / 69 | none | KEEP UNTIL AUDIT — recovery review evidence |
| work/client-whitelist-sidecar-toctou-20261226 | 58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1 | 2026-12-26 00:51 | 0 / 0 | 0 / 43 | none | KEEP UNTIL AUDIT — Agent 8 source/evidence base |
| work/client-whitelist-terminal-state-race-20261226 | 2f9486ae57bd919b7af9be4b04500896d7de1d4d | 2026-12-26 01:46 | 0 / 0 | 0 / 0 | none | KEEP UNTIL AUDIT — Agent 9 starting point |
| work/f02-state-path-fork-concurrency-remediation-20261226 | 2f9486ae57bd919b7af9be4b04500896d7de1d4d | 2026-12-26 01:46 | 0 / 0 | 0 / 0 | none | SAFE TO DELETE AFTER APPROVAL — exact duplicate of Agent 9 branch HEAD; no unique commits/files |
| work/ownership-vm-harness-repin-20261224 | e2e6be273dded15046f5dee283ec108a3ff7d73b | 2026-12-24 13:11 | 589 / 63 | 589 / 403 | no current PR ref | DO NOT DELETE — separate unique VM/ownership harness work |
| work/f02-state-identity-fork-safe-remediation | 662fe050d98c3ea7c5f445baae428bf3f18e302a | 2026-12-26 05:49 | 0 / 0 | 44 / 0 | no PR created | KEEP — final F-02 remediation/evidence branch |

### Related PR refs not present in the current branch list

The complete pull request inventory also contained closed, unmerged head refs that are not among the 17 current branches: PR #39 (integration/workstreams-candidate-wl-reconciled), #44 (feature/aud06-common-lock-producer), #64 (fix/nftables-legacy-disable-restore-preflight-2026-12-22) and #66 (reconcile/config-profile-numbered-picker-2026-12-22). Their current branch refs are absent; no deletion action was taken. PR #70 and #83 remain the two open/draft heads listed above. PR #35/#36/#38 are closed/unmerged and their unique branch work is retained.

### Protected-ref preservation and GitHub protection settings

At the inventory snapshot:
- main remained at 1d32629310802c770547aa352c16e7908cff7378.
- Canonical Integration remained at d87d0604994d71f1f21bcc5ab03ce5015a40a248.
- PR #70 remained OPEN/Draft at 6e3228cce58895b26492aac6255eb3a950564f23.
- PR #83 remained OPEN/Draft at 27c70a1a71adfc961e5f8f02a79163c7557883c2.
- No branch was deleted, merged, force-pushed, reset or rebased.
- config/domains.env is not present in the 15 changed paths relative to Agent 9.

**Deletion proposal:** only work/f02-state-path-fork-concurrency-remediation-20261226 is proposed as SAFE TO DELETE AFTER APPROVAL. It points to the exact same SHA as the preserved Agent 9 branch and has zero unique commits/files relative to remediation. No deletion has been attempted.

GitHub API branch metadata at this snapshot reports `protected=false` for `main`, Canonical Integration and the remediation branch. Their KEEP status above describes required preservation under this task's scope; it does not assert that GitHub branch-protection rules are enabled. No branch protection settings were changed.

## 20. Final compare against combined remediation HEAD — 2026-12-26 06:06 UTC

This is a refreshed snapshot against the final combined documentation HEAD before this snapshot update:
\`93f30989d289176b5b3c10ad0d33030d60313fd5\`.
Compare semantics are GitHub \`final...branch\`: ahead_by = unique branch-only commits; behind_by = commits present only in remediation; file count = paths in the branch-side diff. A behind-only branch has zero branch-only commits/files, but may be retained as an audit/recovery reference. All 17 repository branches were inspected.

| Branch | HEAD SHA | Last commit UTC | Unique commits ahead / unique files | Behind final HEAD | Related PRs | Recommendation |
|---|---|---|---:|---:|---|---|
| \`audit/pr83-self-review-20261225\` | \`c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba\` | 2026-12-25 01:08 | 0 / 0 | 249 | none | KEEP UNTIL AUDIT — self-review evidence |
| \`feature/client-whitelist-crash-recovery-20261225\` | \`000599778e6a9ad66c1b4278ac7488692f061f79\` | 2026-12-25 08:52 | 5 / 8 | 201 | none currently attached | DO NOT DELETE — unique lifecycle/test/docs commits |
| \`feature/client-whitelist-crash-recovery-agent2-20261225\` | \`19fd7d4c43628955a9ff9f920913155274706c35\` | 2026-12-25 07:32 | 1 / 9 | 249 | none currently attached | DO NOT DELETE — unique lifecycle/actions/ADR/CI change |
| \`feature/client-whitelist-transaction-lifecycle\` | \`70001aa2c78b5e1c5f068c7b11e2f828e2c29e0e\` | 2026-12-21 23:56 | 243 / 34 | 702 | #36 and #38 CLOSED, unmerged | DO NOT DELETE — substantial unique unmerged work |
| \`feature/mtproxyl-haproxy-nginx-inspector\` | \`d87d0604994d71f1f21bcc5ab03ce5015a40a248\` | 2026-12-24 13:30 | 0 / 0 | 259 | #18 historical/closed | KEEP — Canonical Integration |
| \`feature/ownership-provenance-lifecycle\` | \`e23648d84669f5d8c71e49361be7281d0cafbd5d\` | 2026-12-21 23:47 | 278 / 31 | 702 | #35 CLOSED/unmerged; #37 merged at earlier head | DO NOT DELETE — unique ownership/systemd/VM work |
| \`feature/remnawave-user-migration\` | \`bad7de27ce085e9801e98989b2767b5654ca0ddc\` | 2026-12-16 23:47 | 88 / 8 | 3161 | none | DO NOT DELETE — separate unique migration workstream |
| \`fix/warp-local-panel-api\` | \`0fd628cc594d556ff102be17ba08f5c6ed1a745c\` | 2026-11-27 00:03 | 22 / 15 | 4418 | none | DO NOT DELETE — unique WARP/Panel changes |
| \`main\` | \`1d32629310802c770547aa352c16e7908cff7378\` | 2026-12-16 22:50 | 3 / 3 | 4750 | default branch | KEEP — default primary branch |
| \`reconcile/ownership-whitelist-lifecycle-2026-12-22\` | \`6e3228cce58895b26492aac6255eb3a950564f23\` | 2026-12-24 13:23 | 599 / 64 | 449 | #70 OPEN/Draft | KEEP — open PR head |
| \`reconcile/pr70-into-current-canonical-20261224\` | \`27c70a1a71adfc961e5f8f02a79163c7557883c2\` | 2026-12-24 15:07 | 0 / 0 | 253 | #83 OPEN/Draft | KEEP — open PR head |
| \`work/client-whitelist-recovery-audit-20261225\` | \`06c1097234f1bf99844ca49312d8eaadc5b4d687\` | 2026-12-25 12:41 | 0 / 0 | 115 | none | KEEP UNTIL AUDIT — recovery audit evidence |
| \`work/client-whitelist-sidecar-toctou-20261226\` | \`58cbc42eb626506b1db8a1e41bf43d1b3c7c26d1\` | 2026-12-26 00:51 | 0 / 0 | 89 | none | KEEP UNTIL AUDIT — Agent 8 evidence |
| \`work/client-whitelist-terminal-state-race-20261226\` | \`2f9486ae57bd919b7af9be4b04500896d7de1d4d\` | 2026-12-26 01:46 | 0 / 0 | 46 | none | KEEP UNTIL AUDIT — Agent 9 base |
| \`work/f02-state-path-fork-concurrency-remediation-20261226\` | \`2f9486ae57bd919b7af9be4b04500896d7de1d4d\` | 2026-12-26 01:46 | 0 / 0 | 46 | none | SAFE TO DELETE AFTER APPROVAL — exact duplicate of Agent 9 base branch; no unique commits/files |
| \`work/ownership-vm-harness-repin-20261224\` | \`e2e6be273dded15046f5dee283ec108a3ff7d73b\` | 2026-12-24 13:11 | 589 / 63 | 449 | none current | DO NOT DELETE — unique ownership VM harness work |
| \`work/f02-state-identity-fork-safe-remediation\` | \`93f30989d289176b5b3c10ad0d33030d60313fd5\` | 2026-12-26 06:06 | 0 / 0 | 0 | no PR | KEEP — final F-02 remediation branch |

At the snapshot, 8 refs are ancestors of the remediation branch (0 unique commits) and 9 refs are diverged. The exact duplicate state-path branch is the only deletion candidate. Historical branch contents of the other ancestor refs are preserved in remediation history, but Agent 8/9/recovery branches remain KEEP UNTIL AUDIT because they are useful provenance/evidence. Diverged branches with unique commits or open PR references are not deletion candidates.

GitHub branch metadata reported \`protected=false\` for main, Canonical Integration and remediation at this snapshot; KEEP is a task-scope/release-policy classification, not a claim that GitHub branch-protection rules are enabled.
