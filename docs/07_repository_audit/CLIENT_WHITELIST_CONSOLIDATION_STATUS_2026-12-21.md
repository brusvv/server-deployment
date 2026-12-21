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
