# Client Whitelist writer-path and transaction audit

**Repository:** `brusvv/server-deployment`  
**Working branch:** `feature/client-whitelist-transaction-lifecycle`  
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Audit HEAD:** `4673db38d15d6c140f5759141cb167f51c09439c`  
**Integration baseline:** `0d428205b37b871e3d1f9123e79a1e9f105a2596`  
**Initial accepted working HEAD:** `cccdd805446c00e2e8344a526f9ae7322524cc46`

## 1. Executive conclusion

Client Whitelist now has an explicit local candidate lifecycle, a routing-domain action registry for apply/disable/reconcile, guarded source configuration writers, and a source-auto-update candidate bundle that includes the exact active Panel plan binding.

The important separation is:

1. Candidate creation and preview are read-only.
2. Confirmation is bound to an immutable plan digest.
3. Local publication is a CAS-checked transaction over exact artifact/provenance bytes.
4. Panel mutation is a distinct lifecycle phase that revalidates the same artifact, provenance and Panel plan fingerprints.
5. The auto-update path journals its local commit before remote Panel synchronization and can distinguish committed, partial and uncertain states.

This is not a distributed atomic transaction across the filesystem and Remnawave API. The architecture makes that boundary explicit and retains recovery evidence when the remote outcome cannot be proven.

## 2. Writer-path graph

```text
Management menu / CLI
  ├─ client-update
  │    └─ protection_manager
  │         └─ client_whitelist_actions.dispatch(apply)
  │              └─ preview_whitelist_candidate
  │                   └─ immutable ClientWhitelistCandidate
  │                        └─ apply_whitelist_candidate
  │                             ├─ publish_expansion_candidate (artifact + sidecar CAS)
  │                             └─ client_whitelist_lifecycle.enable_or_update
  │                                  └─ Panel template PATCH + read-back + lifecycle state
  │
  ├─ disable
  │    └─ client_protection
  │         └─ client_whitelist_actions.dispatch(disable)
  │              └─ client_whitelist_lifecycle.disable
  │
  └─ reconcile
       └─ protection_manager
            └─ client_whitelist_actions.dispatch(reconcile)
                 └─ client_whitelist_lifecycle.reconcile_managed_state

Scheduled / manual source auto-update
  └─ source_auto_update.run_update / approve_pending
       ├─ prepare exact provider + RU/IPv6 RU + artifact + sidecar + clean DLC checkout
       ├─ preview Panel against temporary candidate bytes (when Lifecycle ACTIVE)
       ├─ seal source bundle + Panel plan binding
       └─ promote under ordered resource locks + durable journal
            └─ synchronize_active_client_templates
                 └─ client_protection.sync_active_client_whitelist
                      └─ client_whitelist_lifecycle.enable_or_update
                           └─ revalidate expected Panel plan before PATCH

Source configuration actions
  ├─ provider select/reset
  │    └─ source_provider_transaction (provider/override pair transaction)
  └─ domain source edit
       └─ protection_manager.save_domain_source_overrides
            └─ reviewed ActionPlan + backup + private staged writer + read-back
```

## 3. Writer inventory

| Resource / state | Writer or entrypoint | Required transaction / guard | Status |
|---|---|---|---|
| Generated local whitelist artifact | `whitelist.dlc.publish_expansion_candidate` | Exact candidate bytes, pre-state SHA CAS, artifact/sidecar journal, read-back and rollback | Routed through candidate publisher |
| Provenance sidecar | Same artifact-pair publisher | Same transaction and candidate digest as artifact; never independently committed | Routed through candidate publisher |
| Candidate source snapshots | `client_whitelist_candidate.persist_candidate` | No-overwrite private file, immutable candidate ID/digest, exact byte serialization | Candidate-owned |
| Provider config (active path) | `source_provider_transaction` | Pair transaction with override state; sorted locks, backup/CAS/read-back | Active direct writer blocked |
| Provider config (staged/custom path) | `source_provider.write_provider_config` | Allowed only for a non-active candidate/custom path | Staging only |
| Provider config removal (active path) | `source_provider.clear_provider_config` | Must use source-provider transaction | Active direct remover blocked |
| Domain source override (active path) | `protection_manager.save_domain_source_overrides` | Confirmed ActionPlan, ordered lock, backup, final read-back | Active direct writer blocked |
| Domain source override (staged/custom path) | `domain_sources.write_source_override` | Custom path only; private file writer | Staging only |
| Panel subscription templates | `client_whitelist_lifecycle.enable_or_update` | Serialized Lifecycle; exact artifact/sidecar, plan and optional delivery/state fingerprints; backup, PATCH, read-back, compensation | Lifecycle-owned |
| Panel template disable/restore | `client_whitelist_lifecycle.disable` | Serialized Lifecycle; expected state digest; restore original payload and sidecar, verify | Registry-dispatched from CLI |
| Panel managed-state reconcile | `client_whitelist_lifecycle.reconcile_managed_state` | Serialized Lifecycle; expected state and reconcile digest | Registry-dispatched from CLI |
| Lifecycle transaction state | Lifecycle state writer | Lifecycle lock; durable before/after state and recovery status | Lifecycle-owned |
| Auto-update provider/RU/artifact/sidecar | `source_auto_update._promote_under_resource_locks` | Sealed bundle, ordered resource lease, durable schema-v5 journal, per-target read-back and rollback | Bundle-owned |
| Auto-update Panel sync | `source_auto_update.synchronize_active_client_templates` | Sealed artifact/sidecar + precomputed Panel plan + delivery + lifecycle state fingerprints | Registry-independent internal Lifecycle call; see §7 |
| Build-only legacy CLI | `client-build`, `whitelist/dlc.py --apply` | Shared source locks; refuses local-only publication while Lifecycle ACTIVE | Read-only or lock-aware |

### 3.1 Compatibility paths

The public compatibility function `whitelist.api.apply_client_whitelist()` no longer invokes the low-level Panel patcher as an independent mutation path. It captures the current plan and delegates to `client_whitelist_lifecycle.enable_or_update()` with the exact plan fingerprint.

The low-level `whitelist.api._apply_plan()` remains an internal Panel PATCH primitive for the Lifecycle engine. It is not a public apply entrypoint.

The public active-path source helpers `write_provider_config()`, `clear_provider_config()` and `write_source_override()` fail closed when pointed at the active managed files. The staged/custom-path behavior remains available for candidate construction and tests.

## 4. Source auto-update bundle and Panel binding

The source updater creates a private candidate containing:

- `provider.yaml`;
- `ru.zone`;
- `ru6.zone`;
- `client-whitelist.txt`;
- `client-whitelist.txt.manifest.json`;
- a pinned clean DLC Git checkout;
- `candidate-manifest.json`.

The manifest v2 binds the SHA-256 of every payload file, provider ID/repository/ref/commit, Git origin/HEAD/clean-worktree state and a Panel binding.

For an ACTIVE Lifecycle, the Panel binding is captured **before local promotion** from a read-only preview over the temporary candidate artifact and sidecar. It includes:

- lifecycle status and exact lifecycle-state SHA-256;
- current active format scope;
- delivery fingerprint (or the explicit-all-formats marker);
- rendered Panel template plan SHA-256.

For an OFF Lifecycle, the candidate binds OFF plus the exact state-file observation and deliberately does not enable Client Whitelist.

Before promotion, the exact candidate Panel preview is recomputed and compared with the sealed binding. Under the ordered resource lease, the lifecycle status and state-file fingerprint are checked again. After local promotion, synchronization passes the sealed plan SHA, delivery fingerprint, lifecycle-state SHA, artifact SHA and sidecar SHA to `sync_active_client_whitelist()`. The function recomputes the plan and the Lifecycle verifies the expected fingerprints immediately before mutation.

The source bundle and its Panel plan binding are also copied into the promotion backup index. A successful journal cannot be marked COMMITTED unless the Panel result matches the candidate's plan binding.

## 5. Durable auto-update journal

Schema-v5 source-promotion journal phases:

| Phase | Meaning | Recovery action |
|---|---|---|
| `PREPARED` | Before active mutations; complete before-image and bundle metadata are durable | Restore/no-op against before-image |
| `APPLYING` | At least one active target may have changed | CAS-check current before/after digests and restore exact previous bytes |
| `LOCAL_COMMITTED_PANEL_PENDING` | Exact local bundle is fully published and read-back verified | Re-run exact Panel synchronization from sealed plan |
| `PANEL_SYNC_FAILED` | Panel call definitively failed without uncertain mutation | Retry/reconcile Panel against exact candidate or retain PARTIAL |
| `PANEL_RECOVERY_REQUIRED` | Panel state or outcome is uncertain | Require Lifecycle recovery and exact revalidation |
| `LOCAL_RECOVERY_REQUIRED` | Local rollback could not prove restoration | Stop all promotion and require operator recovery |
| `COMMITTED` | Local bundle and matching Panel outcome are verified (or Lifecycle was sealed OFF) | Eligible for normal operator rollback |
| `ROLLED_BACK` | Interrupted local promotion restored and read-back verified | No further local recovery |

The journal is written and fsynced before the first active mutation, updated after each replacement, and re-read on the next updater/approval/rollback invocation. If a third-party writer changes a target to neither the before-image nor candidate-image digest, automatic rollback refuses to overwrite it and records RECOVERY_REQUIRED.

The filesystem and Panel API cannot be committed atomically. If the local bundle is committed but Panel sync fails, the result is PARTIAL. If Panel outcome is unknown, or lifecycle enters APPLYING/DISABLING/RECOVERY_REQUIRED, the updater records RECOVERY_REQUIRED. The old state is not falsely reported as restored.

## 6. Lock graph and CAS

All shared routing resource locks are normalized absolute paths, de-duplicated and acquired in one lexicographical order; release is reverse-order. Lock paths are no-follow and validated under owner-controlled mode-0700 directories.

The managed resource set includes:

1. provider config lock;
2. domain source override lock;
3. IPv4 RU-zone lock;
4. IPv6 RU-zone lock;
5. generated artifact lock;
6. Client Whitelist Lifecycle lock;
7. old/new DLC checkout locks.

Additional Generation config/Git snapshot resources are included in the Client Whitelist candidate observation/apply lease.

Important lock-lifetime rule: candidate publication releases its shared resource lease before entering the Lifecycle Panel phase. Source auto-update promotion likewise releases the shared resource lease before calling the Lifecycle Panel phase. This avoids recursively acquiring the same lock file and avoids holding the global local-resource lease across remote API calls. The Lifecycle then acquires its own serialization lock for its Panel transaction. The source updater state lock serializes scheduled/manual updater executions but does not replace the per-resource lease.

CAS rules:
- candidate input fingerprints are checked again under the shared lock;
- active source/target identities are re-read after lock acquisition;
- artifact and sidecar before-state hashes are checked as a pair;
- publication read-back must equal the exact candidate hashes;
- source bundle payloads are read once and those exact bytes are published;
- the auto-update journal compares current targets against recorded before/after hashes during recovery;
- Panel plan, delivery, artifact, sidecar and Lifecycle-state fingerprints are checked again before PATCH.

A stale or third-party-changed target is rejected, not overwritten.

## 7. Action registry, dispatcher and CLI/menu integration

The routing-domain registry is `lib/routing/client_whitelist_actions.py`. Registered actions:

| Canonical action | Existing CLI/menu alias | Mutation |
|---|---|---|
| `routing.clientwhitelist.apply` | `client-update`, `routing.client_whitelist.update` | Candidate apply / Panel sync |
| `routing.clientwhitelist.disable` | `client-disable` | Disable and restore baseline |
| `routing.clientwhitelist.reconcile` | `client-reconcile-state` | Reconcile only verified managed state |

The dispatcher validates the typed plan before apply and checks the corresponding typed ActionResult afterwards. The legacy menu-facing command names are retained; their CLI backend now enters the registry. Disable and reconcile CLI branches were migrated to the registry.

The management shell/menu scripts and shared action catalogue JSON are outside this task's allowed change boundary, so they were intentionally not edited. Their existing commands continue to invoke the migrated CLI entrypoints. This means backend mutation dispatch is unified, while catalogue labels/metadata were not redesigned in this change.

Source auto-update is a programmatic Lifecycle workflow rather than an operator menu action. It uses the same Lifecycle serialization and expected plan/state fingerprint contract, but calls the internal `client_protection.sync_active_client_whitelist()` engine directly rather than pretending that a background source update had a human CLI confirmation. The auto-update candidate's Panel plan is nevertheless sealed and revalidated as described in §4.

## 8. Test coverage and CI

Client Whitelist-specific coverage is in the dedicated `.github/workflows/client-whitelist-candidate.yml` workflow. It runs:
- immutable candidate primitive tests;
- preview/apply transaction tests;
- routing protection manager/registry tests;
- source provider and auto-update regressions;
- domain source/override regressions;
- Whitelist API publication and lifecycle regressions;
- branch diff formatting check.

The added source auto-update tests cover sealed bundle verification and tamper rejection, pre-promotion Panel-plan binding, exact Panel sync arguments, stale artifact-pair rejection, an injected failure between artifact and sidecar publication, durable journal outcome and restoration of the previous local bytes.

The exact run IDs and conclusions for the final HEAD are recorded in `CLIENT_WHITELIST_REFACTORING_CHECKPOINT.md`. A run on an earlier HEAD is not treated as evidence for later code.

## 9. Remaining risks and out-of-scope work

1. **Remote API uncertainty remains a distributed-systems boundary.** The recovery journal and Lifecycle state make it explicit; they do not make a remote Panel API transactional with local files.
2. **Management catalogue metadata remains unchanged by scope.** The old menu command names are compatible and their CLI backend dispatches through the registry; the JSON catalogue/labels are intentionally untouched.
3. **Live/staging acceptance is separate.** No production Panel/VPS calls or mutations were executed by this task.
4. **No PR merge is performed.** The integration branch is a second parent of the working branch; this branch remains reviewable as a draft.

## 10. Production boundary

No production Panel, production VPS, live API token, live subscription template, server firewall or production Client Whitelist lifecycle state was changed. All Panel interactions in this task are mock-backed CI/test invocations or read-only code inspection; no live API synchronization was executed.
