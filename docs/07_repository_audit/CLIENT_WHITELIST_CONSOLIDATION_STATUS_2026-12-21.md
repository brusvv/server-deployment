# Client Whitelist consolidation status — 2026-12-21

## Canonical boundary

Canonical integration is \`feature/mtproxyl-haproxy-nginx-inspector\` at
\`12f64cd5d010eb76abe4e7032ff0f65684924850\`.

- PR #36: OPEN / Draft / unmerged; head
  \`2795c095ce6ae061c79ef18a08bfc7325957887a\`; base canonical.
- PR #38: OPEN, candidate-only; base
  \`integration/workstreams-candidate\`; it is not a canonical integration path.
- PR #39: OPEN / Draft, candidate-only; head
  \`36274d560d04f95c98cd6dc6e85aff9207d6f21e\`; base
  \`integration/workstreams-candidate\`.
- Candidate #39 has its own passing push and PR CI, but those results are
  separate-branch evidence. Its compare with #36 is 260 commits ahead / 464
  behind, merge-base \`0ab33db0ecfb5f1e93c5fa43580cdeb688760b36\`.
  Candidate history includes Ownership context; do not merge #38/#39 wholesale
  or change the #36 base to candidate history.

## Joint acceptance — all nine BLOCKED / NOT RUN

The candidate checkpoint explicitly records all nine joint tests as
\`BLOCKED — NOT RUN\`. Standalone WL and Ownership suites do not count as joint
acceptance. The gate remains closed until the required Ownership integration
and a single combined exact-head test pass.

| # | Joint acceptance scenario | Current state |
|---|---|---|
| 1 | ACTIVE Ownership admission: missing ledger/units, PLANNED, RECOVERY_REQUIRED, inactive timer or drift blocks scheduled work before source/Panel mutation. | BLOCKED — NOT RUN |
| 2 | Queued invocation cannot act on stale \`enabled=True\` after timer Disable. | BLOCKED — NOT RUN |
| 3 | Disable and scheduled update serialize without an unverified state transition. | BLOCKED — NOT RUN |
| 4 | Ownership verification/recovery and scheduled update cannot observe or create a half-transition. | BLOCKED — NOT RUN |
| 5 | Combined lock order is deterministic; reverse-entry probes do not deadlock. | BLOCKED — NOT RUN |
| 6 | Real recovery entrypoints (\`run_update\`, \`approve_pending\`, \`rollback_latest\`) do not reacquire a held flock; subprocess timeout is bounded. | BLOCKED — NOT RUN |
| 7 | Ambiguous/lost Panel response remains \`PANEL_RECOVERY_REQUIRED\`, never COMMITTED. | BLOCKED — NOT RUN |
| 8 | Retry validates and reuses the same sealed bundle, artifact, sidecar and Panel binding. | BLOCKED — NOT RUN |
| 9 | Scheduled recovery cannot bypass the ACTIVE gate; manual TTY path remains separate. | BLOCKED — NOT RUN |

## Reconciliation corrections to preserve

The separate candidate work contains substantial changes that must be
semantically extracted only after the Ownership gate is accepted. Preserve
these exact areas and their regression coverage; do not reimplement already
accepted WL-01…WL-04 absent a proven defect:

1. Nested recovery lock / same-process flock handling.
2. Sealed-bundle retry and complete bundle identity revalidation.
3. Post-sync lifecycle compare-and-swap.
4. Response Rules format binding between selected and returned formats.
5. Lock-order parity and deterministic acquisition.
6. Artifact + sidecar pair recovery, including uncertain Panel outcomes.
7. Cleanup-failure recovery and preservation of foreign/operator-owned state.

Relevant candidate source/test surfaces include
\`lib/routing/source_auto_update.py\`,
\`lib/routing/protection_manager.py\`,
\`lib/routing/client_protection.py\`,
\`lib/routing/client_whitelist_lifecycle.py\`,
\`lib/routing/whitelist/dlc.py\`,
\`tests/source-update-recovery-lock.py\`,
\`tests/client-whitelist-transaction.py\`, and
\`tests/updater-admission-lock.py\`.

The candidate run logs show its standalone source recovery and Client
Whitelist candidate tests passed, with its manifest reporting 86 tests and 18
required coverage records at that candidate checkpoint. That is not evidence
that the nine joint scenarios ran.

## Required sequence

1. Keep PR #35 open/unmerged. Reconcile its Ownership source against the
   current canonical branch using a controlled ordinary merge, preserve
   semantic changes and review exact diffs. The latest Ownership branch is
   diverged from canonical; its CI-green runbook-only commit is not merge
   acceptance.
2. Complete the separate Ownership VM-01…VM-08 acceptance programme only
   after a distinct user authorization for a disposable VM. Production VPS
   remains prohibited. Until then, VM acceptance is NOT RUN.
3. After Ownership acceptance, merge the accepted Ownership integration into
   the Client Whitelist branch with an ordinary merge; do not rebase or
   force-push and do not change PR #36 base.
4. Semantically reconcile shared updater/provider files while preserving both
   full suites and the seven corrections listed above.
5. Implement and execute all nine joint scenarios through real lifecycle and
   lock entrypoints on one exact merged HEAD.
6. Run Candidate Push/PR and shell Fast/static + Integration/filesystem
   Push/PR on that same exact HEAD. Keep PR #36 Draft until all nine are PASS.
7. Only then consider integrating Client Whitelist into canonical.

## Safety and merge state

- No Client Whitelist or Ownership changes from candidate history have been
  integrated into canonical.
- No production Panel/VPS, live API token, firewall, subscription template or
  routing state was changed in this audit.
- Restore Apply remains DISABLED / NOT ACCEPTED.
- CI_GREEN is not RUNTIME_ACCEPTED and neither is RELEASE_READY.


---

## Live refresh after branch cleanup — 2026-12-21

Canonical Integration is now
feature/mtproxyl-haproxy-nginx-inspector at
48d59b01c1640e86852a7fdb495a927ea38b38b5.

### Current PR refs

- #36 remains OPEN / Draft at
  2795c095ce6ae061c79ef18a08bfc7325957887a, based on canonical Integration
  (the PR's recorded base SHA is older than current canonical).
- #38 is OPEN / candidate-only and points to the exact same head branch/SHA
  as #36. It is not an independent code branch and is not mergeable into its
  candidate base.
- #39 remains OPEN / Draft at
  36274d560d04f95c98cd6dc6e85aff9207d6f21e, based on
  integration/workstreams-candidate at
  849ced0305e58915f815213e5332c9dd4bb47e04.

### Review findings to carry forward

The current #36 head still has the two P1 concerns raised on #38:

1. _preview_source_candidate_panel() passes the provenance manifest path
   as sidecar_file. The managed Sing-box sidecar must instead be used for
   template ownership state; the provenance digest remains a separate
   expected_candidate_sidecar_sha256 binding.
2. recover_incomplete_promotions() invokes Panel synchronization while
   holding overlapping ordered resource locks, risking same-file flock
   reacquisition/deadlock through the public lifecycle entrypoint.

Candidate #39 contains later fixes in this area, including a distinct managed
sidecar path and post-sync recovery that verifies a sealed candidate bundle,
checks PRE_SYNC or candidate-bound POST_SYNC lifecycle state, performs
read-only Panel verification for an already durable post-sync checkpoint,
then reacquires locks and revalidates before journal COMMITTED. This is
candidate-branch evidence only and must be ported/reviewed on the #36 feature
head; do not infer that #36 is fixed.

### Required disposition

- Do not merge #36 or #39 yet.
- Do not merge candidate history wholesale into canonical.
- Do not close #38 until the P1 corrections are carried to #36 and the PR
  tracker no longer needs it; then close #38 as duplicate/candidate-only.
- Keep all nine joint Ownership + Client Whitelist scenarios
  BLOCKED / NOT RUN until the reconciled code is on one exact head and the
  scenario suite plus required CI passes.
- Ownership VM-01…VM-08 remain NOT RUN; production VPS is not a test target.
- Restore Apply remains DISABLED / NOT ACCEPTED.

### Required reconciliation work

1. Compare exact current #36 and #39 versions of
   lib/routing/source_auto_update.py,
   lib/routing/client_whitelist_lifecycle.py,
   lib/routing/whitelist/api.py,
   tests/source-provider.py,
   tests/source-update-recovery-lock.py,
   tests/client-whitelist-transaction.py, and the test manifest.
2. Port only the needed Client Whitelist/source updater fixes; keep
   Ownership-specific files and VM runner changes outside the WL patch unless
   the code is a shared contract with a deliberate review.
3. Run regression tests for sidecar separation, lock ordering, sealed-bundle
   retry, lifecycle post-sync CAS, ambiguous Panel response, and terminal
   artifact-pair recovery.
4. Run all nine joint scenarios on the same exact head. Candidate CI, shell
   CI, and mock Panel tests must be reported separately from runtime acceptance.


### #38 tracking status

PR #38 remains OPEN / Draft and points to the exact same #36 head SHA
`2795c095ce6ae061c79ef18a08bfc7325957887a`. Its two P1 findings are copied
to the #36 top-level PR conversation. It remains a candidate-only tracker,
not an integration route, and must stay open until the fixes are present and
verified on #36; then it can be closed as superseded.


---

## Follow-up fix stack — live refresh 2026-12-21

### PR #57 — sidecar/provenance correction

- Branch: `fix/client-whitelist-managed-sidecar-binding-2026-12-21`
- HEAD: `4cc4081e2472b3c632f07a77be5e74a2334bef39`
- Base: PR #36 feature head `2795c095ce6ae061c79ef18a08bfc7325957887a`.
- The managed Sing-box sidecar now supplies `sidecar_file` for Response Rules
  and explicit all-five preview. The candidate provenance manifest remains
  separately bound by `expected_candidate_sidecar_sha256`.
- Exact push and PR Fast/static + Integration/filesystem jobs passed.
- Codex review completed with no findings on this exact head.

### PR #58 — recovery lock release and checkpoint CAS

- Branch: `fix/client-whitelist-recovery-lock-cas-2026-12-21`
- Current HEAD: `11a9f90f309f01214a23a9317ae0f0665a71a6f7`.
- Stacked on PR #57.
- Recovery validates the sealed bundle and lifecycle checkpoint under ordered
  resource locks, releases overlapping flocks for public Panel lifecycle
  synchronization, reacquires the locks, and requires exact equality of the
  original phase, candidate bundle digest, Panel binding and the original
  disable-baseline field presence/value before COMMITTED.
- New promotions persist the immutable original disable-baseline digest;
  legacy v5 journals without it are limited to exact PRE_SYNC recovery.
- Root-only bounded subprocess suite now actually runs in CI via `sudo -n`;
  a non-root invocation exits nonzero rather than silently skipping.
- Added fault injection for changed journal phase and changed baseline while
  resource locks are released.
- Exact PR and Push CI on current head: Fast/static and Integration/filesystem
  SUCCESS. Manifest validation: 84 tests / 20 coverage items. The Fast/static
  log records successful completion of the recovery bundle/post-sync CAS/
  public-entrypoint lock suite.
- A prior Codex review on `d8dcc07` found a P2 journal comparison gap. It was
  addressed on `11a9f90`; independent review of the current head remains
  pending.
- PR remains Draft/unmerged.

### Disposition

Do not merge #36 or #39 yet. Do not close #38 until #57/#58 are integrated
into #36 and the candidate tracker can be retired. All nine joint scenarios
remain BLOCKED / NOT RUN. The #58 Panel/systemd proof is fixture-only.



---

## 2026-12-22 live state refresh

- #36 remains OPEN / Draft at
  `2795c095ce6ae061c79ef18a08bfc7325957887a`.
- #38 remains OPEN / Draft, same head as #36 and candidate-only.
- #39 remains OPEN / Draft on `integration/workstreams-candidate-wl-reconciled`.
- #57 is the focused managed-sidecar/provenance correction; its current CI
  passed. It remains Draft and targets #36.
- #58 is the recovery lock-release + post-sync CAS correction stacked on #57.
  Its current HEAD is `11a9f90f309f01214a23a9317ae0f0665a71a6f7`;
  Push and PR Fast/static + Integration/filesystem CI passed. An independent
  P2 about exact post-unlock journal checkpoint CAS was fixed and its review
  thread resolved. It snapshots and compares the pending phase plus the
  presence/value of `panel_lifecycle_baseline_sha256`.
- #59 corrects the Config Profile API response shape on the #15 branch; it
  is separate from the Client Whitelist chain and remains Draft.

All nine joint Ownership + Client Whitelist acceptance scenarios remain
BLOCKED / NOT RUN. Do not merge #36/#39 or close #38 until the targeted
fixes are reviewed, integrated into the canonical feature path, and the nine
scenarios pass on one exact HEAD.


---

## Authoritative live refresh — 2026-12-22

- PR #36 remains OPEN / Draft at `2795c095ce6ae061c79ef18a08bfc7325957887a`.
- PR #38 remains candidate-only and points to the exact same #36 head.
- PR #39 remains a separate candidate-only branch at
  `36274d560d04f95c98cd6dc6e85aff9207d6f21e`.
- PR #57 at `4cc4081e2472b3c632f07a77be5e74a2334bef39` corrects managed
  sidecar/provenance separation. Push and PR CI passed.
- PR #58 at `11a9f90f309f01214a23a9317ae0f0665a71a6f7` corrects recovery
  lock lifetime and post-sync CAS. Push and PR CI passed. The P2 journal
  checkpoint comparison finding is fixed and its review thread resolved.
- All nine joint Ownership + Client Whitelist acceptance scenarios remain
  BLOCKED / NOT RUN. The #57/#58 evidence is fixture/CI evidence, not live
  Panel or systemd acceptance.
- Keep #38 open until the fixes are integrated into #36 and the candidate
  tracker is no longer needed. Do not merge #39 wholesale.
- Restore Apply remains DISABLED / NOT ACCEPTED.

---

## Authoritative live refresh — 2026-12-22 (post-review)

- PR #36 remains OPEN / Draft at 2795c095ce6ae061c79ef18a08bfc7325957887a.
- PR #38 remains the candidate-only tracker with the same head as #36.
- PR #39 remains a separate candidate-only reconciliation branch at
  36274d560d04f95c98cd6dc6e85aff9207d6f21e.
- PR #57 exact head 4cc4081e2472b3c632f07a77be5e74a2334bef39 passed Push and PR
  Fast/static + Integration/filesystem CI; its fresh Codex review completed
  without findings.
- PR #58 exact head 11a9f90f309f01214a23a9317ae0f0665a71a6f7 passed all four
  Push/PR jobs; fresh Codex review completed without findings; the P2
  post-unlock journal checkpoint thread is resolved.
- PR #59 exact head 8069db29dc927d0d36fbe2c755460eac2464a1dc passed all four
  Push/PR jobs; the Config Profile fixture validates the independent top-level
  metadata inbounds and raw nested config.inbounds arrays. Fresh review
  has no findings and the corresponding P2 thread is resolved.
- PR #61 is an Ownership runbook correction, not part of the Client Whitelist
  stack. Its exact-head Push and PR CI passed; independent review had no
  findings; the source #35 runbook P2 is resolved.
- PR #60 and #62 are Routing Protection follow-ups based on #15, not
  Client Whitelist workstreams.

All nine joint Ownership + Client Whitelist acceptance scenarios remain
BLOCKED / NOT RUN. Do not merge #36/#39 or close #38 until the stack is
integrated deliberately and all nine scenarios pass on one exact HEAD.
PR #58 Panel/systemd proof remains fixture-only. No live Panel or systemd
acceptance occurred. Restore Apply remains DISABLED / NOT ACCEPTED.
---
## Live stack and acceptance update — 2026-12-22

PR #63 addresses fail-closed Remnawave API provisioning on canonical
Integration and has passed exact-head Push and Pull Request CI and fresh
independent review. It remains Draft/unmerged.

PR #64 addresses the unsafe legacy Disable → Restore boundary for Routing
Protection on #15. Exact-head Push and Pull Request CI both passed. The
current implementation blocks Disable before backup/delete unless the
snapshot is fully accepted by the current strict Restore path. Independent
review is still running. This does not claim complete support for legacy
RU Guard restore.

PR #62's kernel-handle deletion and race fixture passed exact-head CI and
independent review; its P1 thread is resolved. PR #60/#61/#62/#64 remain
follow-ups to #15/#35 rather than replacements for the source workstreams.

All nine joint Ownership + Client Whitelist acceptance scenarios remain
BLOCKED / NOT RUN. No #36/#38/#39 merge is authorized by this checkpoint.

## Orphaned-from-PR inventory

The all-input planning branch remains unmerged and contains 38 commits and
10 paths with a distinct plan module and regression tests. It is not safe to
delete solely because it is not the head/base of an open PR. The Client
Whitelist implementation and its nine joint acceptance scenarios remain
subject to the main #36/#57/#58 integration gate.

## Post-merge integration note — 2026-12-22

The Remnawave API fail-closed slice from PR #63 is now merged into canonical
Integration at b8ea4fa6a8d3f5a900544016636f1d81529536ad. It is independent of
the Client Whitelist stack; all nine joint Ownership + Client Whitelist
acceptance scenarios remain BLOCKED / NOT RUN.
