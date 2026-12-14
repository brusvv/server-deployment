# Routing DLC prepare — action and resource lifecycle design

**Date:** 2026-12-15  
**Reviewed code HEAD:** `11b2999bca8b7e8cc932ad4619707df230368510`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Status:** resolver, secure config observations, both resource apply primitives and in-process orchestration implemented; dispatcher/menu migration and execution validation remain pending.

## 1. Purpose and non-goals

Convert the existing Domain Sources “Prepare pinned DLC” operation into a plan-driven, TUI-only management action without hiding two independently mutable Git worktrees inside one opaque backend call.

In scope:
- the GitHub generation-source snapshot under the state directory;
- the pinned Client Whitelist DLC checkout;
- plan preview, explicit confirmation, stale-state detection, locking, typed outcomes and recovery guidance.

Out of scope:
- generating the Client Whitelist artifact;
- syncing Remnawave Subscription Templates or Config Profiles;
- firewall/nftables changes;
- service reloads, VPS changes or production acceptance;
- any mutating CLI route.

## 2. Current call graph and side effects

Current TUI callsite:

```text
manage_domain_sources_menu
  -> python3 lib/routing/protection_manager.py prepare-dlc
     -> _load_generation_manifest()
        -> prepare_generation_source()
           -> (GitHub mode) _sync_snapshot()
     -> ensure_pinned_dlc_checkout()
```

The key architectural issue is that `_load_generation_manifest()` is not a read-only resolver in GitHub mode. It calls `prepare_generation_source()`, which synchronizes the generation-source snapshot before the separate DLC checkout is prepared. Thus the current menu operation can mutate resource A and then fail on resource B.

The code already has separate resource locks:
- generation snapshot: `generation_source.py::_snapshot_lock()`, sibling lock outside the worktree;
- DLC checkout: `protection_manager.py::_checkout_lock()`, sibling lock outside the worktree.

The legacy DLC backend has exact-pin validation, clean-tree/origin checks, fast-forward-only update, rollback attempts and cleanup for new clones. The new `lib/routing/dlc_prepare.py` path now adds a read-only `ActionPlanV3` resolver, secure single-FD config observations, lock-time revalidation, separate apply primitives for Generation and DLC, and an in-process orchestrator that returns typed `ActionResult` values with independent resource outcomes. Both resources hold their own sibling flock across fetch/checkout/verification. Both apply primitives fetch and verify the exact planned commit; existing checkouts must advance by fast-forward only. A failed operation attempts local rollback or new-clone cleanup and returns `recovery_required` with the affected path if recovery cannot be verified. The `prepare-dlc` CLI branch and TUI callsite are intentionally still on the legacy path; dispatcher integration is the next stage.

## 3. Resource model

Treat the two worktrees as distinct resources, even when one user-visible operation coordinates them.

| Resource | Identity | Desired state | Independent lock |
|---|---|---|---|
| Generation snapshot | canonical absolute snapshot path + canonical repository | exact resolved branch commit containing the selected generation manifest | sibling snapshot lock |
| DLC checkout | canonical absolute checkout path + manifest repository | exact immutable DLC commit from the resolved manifest | sibling DLC lock |

A plan target must bind at least:
- resource kind and canonical absolute target path;
- ownership classification;
- canonical repository URL;
- requested ref (branch for generation source; immutable commit for DLC fetch);
- resolved immutable desired commit SHA;
- observed state marker: `absent`, `present` or `unknown`;
- if present: observed HEAD and canonical origin; whether the worktree is clean;
- a digest of the complete observed state.

An absent checkout is not represented by a missing/empty hash alone. It must be an explicit state marker. Unknown must never be treated as absent. A present-but-unreadable or conflicting checkout is a planning failure, not a target that can be “adopted” implicitly.

## 4. Read-only plan resolution

Plan construction must not call the current side-effecting `prepare_generation_source()` path for GitHub mode.

Proposed resolver:
1. Read the selected generation-source config and validate it.
2. For local mode, read the configured local manifest and record the installed repository HEAD when available. Do not write to the installed repository.
3. For GitHub mode, validate the configured remote and active branch, then resolve the branch to a full immutable commit. Fetch/read the manifest in an isolated temporary directory or temporary bare repository; never fetch into the managed snapshot target during planning.
4. Validate the manifest and resolve the provider ID, DLC repository, DLC ref and exact commit.
5. Inspect both managed target paths without modifying them. Record absent/present/unknown, HEAD, origin and clean-tree state. Reject symlinks, unexpected origins and dirty worktrees according to existing policy.
6. Build a single reviewed plan containing both target observations. The resolved remote commits and all target observations participate in the digest.

Temporary fetch material must be cleaned on every exit path. If cleanup fails, report a concrete recovery reference and do not proceed to confirmation. No plan may rely on a mutable name such as `FETCH_HEAD` after the immutable SHA has been resolved.

## 5. Versioned ActionPlan compatibility

The existing generic contract emits schema version 1 and computes its digest from the current target fields. Existing serialized v1 plans must retain their exact representation and digest semantics.

Do not add new optional keys to v1 canonical payloads. Implement a versioned extension (or a dedicated typed resource observation included by a new plan schema) with these requirements:
- v1 plans built by existing callers serialize and verify byte-for-byte as before;
- v2 explicitly identifies its schema version and includes typed resource metadata in canonical digest input;
- unknown schema versions and unknown resource-state markers fail closed;
- metadata keys/values are normalized and deterministic; duplicate keys are rejected;
- sensitive values and secret-like metadata are rejected;
- golden digest fixtures prove v1 compatibility and v2 determinism;
- changing repository, ref, desired commit, target path, observed state, observed HEAD or origin changes the v2 digest.

Do not overload free-form `preconditions` or `expected_effects` strings as the authoritative machine-readable resource identity. They remain operator-readable explanations only.

## 6. Apply and lock protocol

The plan is a snapshot, not a lock reservation. Confirmation must apply exactly that plan or fail stale.

For each resource:
1. Acquire only that resource's sibling exclusive flock.
2. Recheck path components and symlink policy under lock.
3. Re-read existence, origin, HEAD and worktree cleanliness.
4. Compare the observed state with the plan. If any value differs, return stale/failed without mutating that resource.
5. Fetch/checkout only the immutable desired commit recorded in the plan.
6. Verify final HEAD, origin, clean state and required manifest files before releasing the lock.

Never hold both resource locks for the entire workflow unless a future deadlock analysis proves that a fixed global lock order is necessary. Independent locks preserve isolation and allow unrelated operations on the other checkout.

## 7. Orchestration and partial outcomes

The two resource updates are not one atomic filesystem transaction. The operator-visible result must reflect that.

Recommended order: generation snapshot first, DLC checkout second, because the manifest pin belongs to the resolved generation source.

The orchestration result must include per-resource outcomes and a top-level normalized status. Follow the actual `ActionResult` contract: `PARTIAL` uses exit code 3 (not 1 or 2), `RECOVERY_REQUIRED` uses 2, `FAILED` uses 1, `CANCELLED` uses 130, and `VERIFIED`/`SUCCEEDED` use 0:
- both already match / both verified: `VERIFIED`, `changed=false` when no checkout changed;
- both completed with changes: `VERIFIED`, `changed=true`;
- user declined before apply: `CANCELLED`, no changes;
- first resource stale before mutation: `FAILED`, no changes;
- first resource succeeds and second fails before mutation: `PARTIAL`, `changed=true`, preserving both resource outcomes and identifying the generation snapshot as updated;
- either resource cannot restore its previous state or cannot clean an unverified new clone: `RECOVERY_REQUIRED`, exit code 2, exact affected path as recovery reference;
- a later failure must never erase an earlier successful resource outcome from the report.

Do not attempt an automatic cross-resource rollback. Rolling back a successfully synchronized generation snapshot after a DLC failure could itself fail and would obscure the actual state. The next invocation must inspect both resources and build a fresh plan.

## 8. Error and result mapping

Map domain exceptions at the action boundary:
- stale observed target → `ActionStatus.FAILED`, stable stale message code;
- operator decline → `ActionStatus.CANCELLED`;
- ordinary fetch/validation failure with known safe state → `ActionStatus.FAILED`;
- `DLCCheckoutRecoveryRequired` → `ActionStatus.RECOVERY_REQUIRED`, `recovery_reference=<exact checkout path>`;
- generation snapshot recovery/cleanup ambiguity, if introduced → same recovery-required mapping with its exact path.

Use the common `ActionResult` exit contract: success/verified 0, cancelled 130, failed 1, recovery-required 2, partial 3. Never print exception details containing secrets; operator-safe detail can be logged separately after sanitization.

## 9. Required acceptance tests

### Contract
- v1 golden serialized plan and digest remain unchanged;
- v2 deterministic digest and schema validation;
- every resource identity/observation field changes the digest;
- duplicate targets/metadata, unknown markers, malformed SHAs and secret-like values rejected.

### Locking and concurrency
- use two real OS processes and a shared temporary target, not only mocked flock calls;
- process B blocks while process A owns the generation lock, then re-reads observed state after acquiring it;
- repeat independently for DLC lock;
- different resource locks do not block each other;
- lock files remain regular, no-follow, mode 0600 and outside the worktree.

### Current HEAD gap analysis (2026-12-15)

- `lib/routing/dlc_prepare.py` contains `ActionPlanV3` resolution, secure single-FD configuration reads, per-resource lock/revalidation, and a first plan-bound apply primitive for the Generation snapshot.
- `apply_generation_snapshot(plan)` applies only `checkout:generation` while the shared sibling lock remains held. It revalidates the plan/config and target under that lock, clones an absent snapshot using the planned branch only to obtain the repository, then fetches and checks out the immutable `desired_commit` even if the source branch advanced after planning; existing snapshots also fetch that exact SHA. It verifies final HEAD, origin, clean worktree and manifest presence. On failure it removes a newly-created partial checkout or attempts to restore the previous HEAD; failed cleanup/rollback returns a typed `recovery_required` resource outcome with the exact path.
- `apply_dlc_checkout(plan)` applies only `checkout:dlc` under its independent sibling lock. It fetches and verifies the exact planned commit, requires a fast-forward from an existing checkout, checks out detached at that SHA, and verifies HEAD/origin/clean state. It removes an unverified new clone or attempts to restore the previous HEAD; ambiguous cleanup/rollback returns `recovery_required` with the checkout path.
- `execute_routing_dlc_prepare(plan)` runs Generation first and DLC second, preserving both `ResourceOutcome` values. It stops after a Generation failure, returns `PARTIAL` (exit 3) if Generation succeeded but DLC failed, and returns `RECOVERY_REQUIRED` (exit 2) with the affected path when cleanup/rollback cannot be verified. It does not attempt cross-resource rollback.
- Regression coverage now includes exact-SHA creation for both resources, Generation branch advancement after planning, rejection of non-fast-forward Generation updates, DLC idempotent rerun from a freshly resolved plan, preservation of a successful Generation outcome when DLC fails, stopping after Generation recovery-required, DLC rollback success/failure injection, and second-open flock assertions that both Generation and DLC locks remain held during clone mutation. These tests are present in `tests/routing-dlc-prepare-resolver.py`; execution is being validated through the branch CI runs, not assumed from the presence of the tests.
- This is still not a complete user-facing action: there is no durable journal, no TUI dispatcher/menu migration, no action registry entry, and no CLI boundary integration. The apply functions and orchestrator are domain primitives only.
- `locked_resource_revalidation()` protects one resource at a time and revalidates every `ActionPlanV3` config-file fingerprint before yielding. Both resource apply primitives perform their fetch/checkout/verification inside their respective lock scopes. The orchestration preserves outcomes in memory only; there is no durable partial-result persistence.
- `lib/routing/protection_manager.py` still uses the legacy `prepare-dlc` branch and `_load_generation_manifest()` / `ensure_pinned_dlc_checkout()` flow.
- `installer/management/menus/routing-domain-sources.sh` still calls the Python `prepare-dlc` command directly.
- `config/management-actions.json` has no `routing.dlc.prepare` registration; `installer/management-actions.sh` has no allow-listed dispatch case.
- The current `ActionResult` model already defines `ResourceOutcome`, `PARTIAL` exit code 3 and recovery references. The implementation and this document must use those real codes.
- Added `revalidate_plan_config_files()` and a regression that changes the provider config after plan creation; the lock-boundary now rejects it before yielding to a future apply body. This is a stale-input guard, not a substitute for a config-writer lock spanning the full apply.
- `ActionResult` provides structured per-resource result output, but it does not persist progress across process interruption. Before executor implementation, decide whether durable recovery is necessary for Git worktree sync. At minimum, make each resource operation independently idempotent and ensure a subsequent plan accurately observes any completed first step; do not claim durable journal recovery unless a journal exists and is tested.
- Do not claim `flock` is held unless the lock descriptor remains open through the mutation. The current context manager closes its FD on exit; executor must place the mutation inside the context.

### Fault matrix
- remote resolution/fetch failure before mutation;
- generation snapshot clone/fetch/checkout/final manifest verification failure;
- DLC fetch/ancestry/checkout/final verification failure;
- existing-checkout rollback success and rollback failure;
- new-clone cleanup success and cleanup failure;
- interruption after generation snapshot success but before DLC starts;
- interruption after DLC checkout but before result serialization;
- stale plan for each target independently;
- partial result preserves the first resource's successful outcome.

### UI and dispatcher
- registry action is mutating, root-required, TTY-required and TUI-only;
- no CLI route exists;
- dispatcher validates empty argument contract, TTY and root;
- backend independently validates TTY/root and the approved plan;
- existing menu label/navigation remains unchanged;
- tests assert the menu no longer invokes `prepare-dlc` directly.

## 10. Implementation sequence

1. Resolver and secure config observations are implemented; retain the v1/v2 action-plan compatibility guarantees and stale-plan rejection.
2. Generation and DLC apply primitives are implemented with independent locks, exact-SHA fetch/checkout, fast-forward-only updates for existing checkouts, rollback/cleanup attempts and typed recovery outcomes.
3. In-process orchestration is implemented with independent resource outcomes and honest `PARTIAL` semantics; no cross-resource rollback and no durable journal are claimed.
4. Continue fault injection for fetch, checkout, final verification, rollback, cleanup and interruption. The current regression suite includes lock-lifetime checks for both resources.
5. Register `routing.dlc.prepare` as mutating, root-required, TTY-required and TUI-only; add strict shell dispatcher argument/TTY/root validation and an independently enforced Python backend boundary.
6. Migrate only the existing “Prepare pinned DLC” menu callsite; preserve its label/navigation and remove the legacy direct mutation path from that callsite.
7. Update action inventory, roadmap and this checkpoint; run Fast/static, Integration/filesystem and Migration/API on the exact final code HEAD.
8. Keep PR #18 Draft and unmerged; do not perform VPS or production changes.

No implementation stage may add a mutating CLI route or combine artifact generation, Panel synchronization or firewall work into this action.
