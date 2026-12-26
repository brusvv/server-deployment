# Client Whitelist writer-path and transaction audit

**Repository:** `brusvv/server-deployment`
**Working branch:** `feature/client-whitelist-transaction-lifecycle`
**Integration branch:** `feature/mtproxyl-haproxy-nginx-inspector`
**Audit branch:** `feature/client-whitelist-transaction-lifecycle`
**Initial integration baseline:** `0d428205b37b871e3d1f9123e79a1e9f105a2596`
**Live integration HEAD (not yet merged into this branch):** `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
**Initial accepted working HEAD:** `cccdd805446c00e2e8344a526f9ae7322524cc46`

## 1. Executive conclusion

Client Whitelist has an explicit local candidate lifecycle, a routing-domain action registry for enable/apply/disable/reconcile, guarded source configuration writers, and a source-auto-update candidate bundle that includes the exact active Panel plan binding.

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
  │                             ├─ publish_expansion_candidate (artifact + provenance CAS)
  │                             └─ client_whitelist_lifecycle.enable_or_update
  │                                  └─ Panel template PATCH + read-back + lifecycle state
  │
  ├─ public Whitelist API / active Protection CLI / Extended+ install CLI
  │    └─ client_whitelist_actions.dispatch(enable)
  │         ├─ ActionPlan binds artifact + provenance + managed-sidecar PRESENT/ABSENT
  │         ├─ lifecycle state + Response Rules delivery + template plan
  │         └─ client_whitelist_lifecycle.enable_or_update
  │
  ├─ disable / reconcile CLI
  │    └─ client_whitelist_actions.dispatch(disable | reconcile)
  │         └─ serialized Lifecycle handlers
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
| Panel subscription templates | `client_whitelist_actions.dispatch(enable)` → `client_whitelist_lifecycle.enable_or_update` | Typed ActionPlan; exact artifact + provenance; exact managed-sidecar PRESENT/ABSENT CAS; lifecycle state; template plan; delivery fingerprint; Lifecycle lock, backup, PATCH, read-back, compensation | Registry + Lifecycle-owned |
| Panel template disable/restore | `client_whitelist_lifecycle.disable` | Serialized Lifecycle; expected state digest; restore original payload and sidecar, verify | Registry-dispatched from CLI |
| Panel managed-state reconcile | `client_whitelist_lifecycle.reconcile_managed_state` | Serialized Lifecycle; expected state and reconcile digest | Registry-dispatched from CLI |
| Lifecycle transaction state | Lifecycle state writer | Lifecycle lock; durable before/after state and recovery status | Lifecycle-owned |
| Auto-update provider/RU/artifact/sidecar | `source_auto_update._promote_under_resource_locks` | Sealed bundle, ordered resource lease, durable schema-v5 journal, per-target read-back and rollback | Bundle-owned |
| Auto-update Panel sync | `source_auto_update.synchronize_active_client_templates` | Sealed artifact/sidecar + precomputed Panel plan + delivery + lifecycle state fingerprints | Registry-independent internal Lifecycle call; see §7 |
| Build-only legacy CLI | `client-build`, `whitelist/dlc.py --apply` | Shared source locks; refuses local-only publication while Lifecycle ACTIVE | Read-only or lock-aware |

### 3.1 Compatibility paths

The public compatibility function `whitelist.api.apply_client_whitelist()` no longer invokes the low-level Panel patcher or Lifecycle enable method as an independent mutation path. It performs an enable preview and delegates through `client_whitelist_actions.dispatch(enable)`. Active Response Rules CLI, Extended+ install-enable and scheduled source-update synchronization use the same enable action.

The low-level `whitelist.api._apply_plan()` remains an internal Panel PATCH primitive called only by `client_whitelist_lifecycle.enable_or_update()`. It is not a public apply entrypoint. The registry handlers are the only routing-domain callers of Lifecycle enable/disable/reconcile methods.

The public active-path source helpers `write_provider_config()`, `clear_provider_config()` and `write_source_override()` fail closed when pointed at the active managed files. The staged/custom-path behavior remains available for candidate construction and tests.

The mandatory artifact provenance file (`generated/client-whitelist.txt.manifest.json`) is distinct from the optional Sing-box ownership sidecar configured by Lifecycle. The ActionPlan binds provenance SHA separately and binds the Sing-box managed sidecar as PRESENT with its exact SHA or as ABSENT. Lifecycle rechecks this before-image under its serialization lock and again in the final pre-PATCH guard. A first-enable ABSENT sidecar is therefore supported without treating a missing source provenance manifest as valid.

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

| Canonical action | Existing CLI/API alias | Mutation |
|---|---|---|
| `routing.clientwhitelist.apply` | `client-update`, `routing.client_whitelist.update` | Apply an immutable generated candidate |
| `routing.clientwhitelist.enable` | `client-enable`, active Protection CLI apply, Extended+ install-enable, public `whitelist.api.apply_client_whitelist()` | Enable/update a confirmed ActionPlan through Lifecycle |
| `routing.clientwhitelist.disable` | `client-disable` | Disable and restore exact baseline |
| `routing.clientwhitelist.reconcile` | `client-reconcile-state` | Reconcile only verified managed state |

The dispatcher validates the typed plan (action ID, operation ID and digest) before apply and validates a typed ActionResult tied to that action/operation afterwards. The legacy menu-facing command names are retained. The management shell/menu scripts and shared action catalogue JSON are outside the allowed change boundary and were not redesigned; their existing command names reach the migrated CLI backends.

The enable ActionPlan binds:
- generated artifact bytes and mandatory artifact provenance bytes separately;
- the optional managed Sing-box sidecar as PRESENT + SHA or ABSENT;
- Lifecycle state as PRESENT + SHA or ABSENT;
- exact template plan and active Response Rules delivery fingerprints;
- the selected format scope.

The dispatcher refreshes those observations immediately before Lifecycle entry. Lifecycle rechecks the expected lifecycle-state and managed-sidecar before-image under its serialization lock and again in `verify_before_patch` directly before the first Panel PATCH. A change after preview is rejected before mutation.

Source auto-update is a programmatic Lifecycle workflow, not a human menu action. It enters the same enable dispatcher through `client_protection.sync_active_client_whitelist()`, while retaining the sealed candidate's expected plan/delivery/state fingerprints. It does not invent an operator confirmation for a scheduled task.

## 8. Test coverage and CI

The exact code/test HEAD `c6a9bf33d7f67ba4a83fa59dd67f6085ed0cb4eb` passed:

- Candidate Push `50074707017` / job `154379170845`;
- Candidate PR `50074727177` / job `154379240864`;
- Shell Push `50074706784`: Fast/static `154380022641`, Integration/filesystem `154380022058`;
- Shell PR `50074726741`: Fast/static `154379498668`, Integration/filesystem `154379499411`.

Both shell workflows and both candidate workflows concluded SUCCESS. The candidate workflow ran the immutable candidate, transaction, routing-protection-manager, source-provider, domain-sources and whitelist-api suites plus `git diff --check`. The shell Fast/static suite includes the full `tests/client-protection.py` regression, while Integration/filesystem runs independently.

The active Client Whitelist Protection regression reaches the real typed dispatcher with a temporary dedicated Subscription Settings token and mock Panel transport. It asserts preview READY, the same template-plan SHA and delivery fingerprint, the identical confirmed ActionPlan and plan SHA on apply, and a verified ActionResult. Missing dedicated token remains fail-closed. Extended+ still binds all five explicit formats and the `EXPLICIT_ALL_FIVE_FORMATS` delivery marker.

These results are for the code/test HEAD above; a documentation-only follow-up is separately checked on its resulting HEAD.

## 9. Ownership integration boundary

PR #35 (`feature/ownership-provenance-lifecycle`) remains OPEN and unmerged at head `918ad0cc0c8995576deb1b4308a0a8855171005c`; it is based on `762ad4eff77e848574586807f0e0071542355ddf`. PR #36 targets integration SHA `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`.

The overlap remains exactly:

- `lib/routing/source_auto_update.py`;
- `tests/source-provider.py`.

The WL branch contributes immutable source candidate sealing, artifact/provenance publication, pre-promotion Panel-plan binding, journaled promotion, CAS rollback, Panel-result persistence and restart recovery. Ownership contributes the managed systemd service/timer creation/read-back, adoption/recovery and scheduled-run verification. Both must survive the eventual semantic merge.

No synchronization with the unmerged Ownership PR was attempted and neither shared file received an additional edit in this correction batch. After PR #35 merges, update the integration baseline with an ordinary merge, compare both shared files semantically, and combine rather than replace their test suites. Joint tests must prove ACTIVE ownership gating, drift rejection, timer-disable/in-flight transaction behavior, verification/recovery race exclusion, deterministic lock order, uncertain Panel outcome retention and same-bundle retry. Do not select either complete version of a shared file as the winner.

## 10. Remaining risks and out-of-scope work

1. **Remote API uncertainty remains a distributed-systems boundary.** The recovery journal and Lifecycle state make it explicit; they do not make a remote Panel API transactional with local files.
2. **Management catalogue metadata remains unchanged by scope.** The old menu command names are compatible and their CLI backend dispatches through the registry; the JSON catalogue/labels are intentionally untouched.
3. **Live/staging acceptance is separate.** No production Panel/VPS calls or mutations were executed by this task.
4. **Ownership integration is pending PR #35.** Do not merge this PR until both overlapping files are reconciled and joint tests pass.
5. **No PR merge is performed.** This branch remains reviewable as a draft.

## 11. Production boundary

No production Panel, production VPS, live API token, live subscription template, server firewall or production Client Whitelist lifecycle state was changed. All Panel interactions in this task are mock-backed CI/test invocations or read-only code inspection; no live API synchronization was executed.


## 12. Active Protection scope binding correction

The Subscription Settings compatibility report exposes its resolved Response Rules scope as `protection_scope.mode`. The dispatcher preview now reads that canonical field, validates it as a non-empty string, includes it in the immutable input snapshot and checks the same value again at apply. Reading a nonexistent `scope_mode` key previously serialized the Python value `None` into the plan precondition and caused the fresh READY plan to be rejected even when every input fingerprint was unchanged.

The correction preserves fail-closed behavior: an absent scope mode is rejected; it is not normalized to a default. Artifact bytes, provenance bytes, managed-sidecar PRESENT/ABSENT, lifecycle state PRESENT/ABSENT, template-plan SHA and delivery fingerprint remain bound and rechecked. The dedicated Subscription Settings API token is still required on the active Response Rules path.

## 13. Agent 9 lifecycle Sidecar terminal concurrency update — 2026-12-26

This section supersedes the earlier description of the lifecycle file-lock pathname as the authoritative writer lock.

### Lifecycle Sidecar writer call graph

| Active writer | Entry path | Low-level operation | New lease |
|---|---|---|---|
| APPLY / UPDATE | Action Registry → client_whitelist_lifecycle.enable_or_update → whitelist_api._apply_plan | _atomic_private_bytes → renameat2 CAS / exact raw read-back | State and Sidecar parent directory inodes held for the complete lifecycle call |
| APPLY rollback | enable_or_update exception compensation | _restore_sidecar_bytes → exact expected-current raw SHA / atomic publish or removal | Same lease |
| DISABLE restore | Action Registry → client_whitelist_lifecycle.disable | _restore_sidecar_bytes | Same lease through terminal OFF fsync |
| RECOVER | Action Registry → recover_interrupted_lifecycle | _restore_sidecar_bytes when compensating exact AFTER | Same lease through terminal archive and ACTIVE/OFF fsync |
| RECONCILE | Action Registry → reconcile_managed_state | Writes lifecycle metadata only; adopts the read Sidecar image, does not independently publish Sidecar | Same lease |
| Dormant legacy helper | whitelist_api._restore_sidecar | Legacy JSON replace/unlink | No active call site found; not a permitted lifecycle writer |

All active file writes are inside the above lifecycle mutators. CLI and menu entrypoints delegate through client_protection / Action Registry. source_auto_update.synchronize_active_client_templates also routes through the lifecycle API. Its source-promotion resource lock is released before the lifecycle synchronization call; the audited call graph has no reverse lock-order edge.

The local generated artifact/provenance pair client-whitelist.txt + .manifest.json is a different resource, with its own schema-versioned pair transaction in whitelist/dlc.py; it does not write the lifecycle-owned Sing-box Sidecar.

### Lock semantics

The lifecycle no longer opens .client-whitelist-lifecycle.lock. It opens the actual state and existing Sidecar parent directories with O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, validates UID/mode/type, pins device/inode, acquires flock(LOCK_EX) in device/inode order and revalidates path identities before entering the mutating function. The FDs remain open through terminal persistence. The old lock file is left in place but inert.

Agent 11 enforces a bidirectional canonical identity: one Sidecar path per state_file and one state_file per Sidecar path, using separate stable Sidecar/state resource locks and private registries. The identity exists before the Sidecar parent and survives parent creation. A competing state path fails closed before Panel mutations. Private 0700 directories exclude unrelated UIDs. Root or same-service-UID code that bypasses the lease remains outside the trust boundary. The repository has no active shell/systemd writer for this Sidecar.

## Agent 9 final test and trust-boundary evidence — 2026-12-26

Final source/test SHA 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 passed exact-head Run #9013 (51877730608): Fast/static 160389601301 SUCCESS; Integration/filesystem 160389601554 SUCCESS. The Fast/static log confirms:
- Agent 9 directory-inode concurrency tests passed;
- Agent 9 multi-directory ordering and SIGKILL lock-release tests passed;
- Agent 9 terminal-state persistence SIGKILL tests passed;
- Agent 9 Sidecar in-place/rename/unlink/symlink race matrix passed;
- Agent 9 same-UID lock-bypass trust-boundary demonstration passed.

The final same-UID bypass test deliberately confirms that a process which writes without the public API can change the Sidecar despite the advisory directory flock. This is the documented excluded principal, not a bug hidden by a passing test. All supported lifecycle writers must use the same canonical lifecycle state path and directory-inode lease. Old binaries using the historical lock-file protocol must be drained before rollout.

### Agent 9 pre-publication Sidecar stage crash evidence — 2026-12-26

The Sidecar writer acceptance now additionally exercises the stage-to-publish boundary in APPLY: a child process is killed after the exact temp candidate bytes have been written and fsynced, immediately before renameat2. The live Sidecar remains ABSENT, the temp file's bytes match journaled sidecar_after raw-byte provenance, Panel mutations are compensated by a fresh interpreter, and the backup plus orphan temp inode are retained. Run #9027 / SHA 466a2d4ea0a616a94bae8d500454ac5c35b5127b passed the pre-publication test marker and both CI jobs. This is separate from the after-rename publication SIGKILL test.


## 14. Agent 11 state identity, fork policy and concurrency evidence — 2026-12-26

The Agent 9 directory-inode lease is now preceded by a stable Sidecar resource identity. The resource lock directory is keyed by SHA-256 of the normalized absolute Sidecar pathname and is independent of the Sidecar parent. Its durable private registry permits only one canonical lifecycle state_file for that Sidecar. The nearest existing private Sidecar ancestor is separately inode-pinned and included in the ordered lease. Registry ownership/mode, regular-file/single-link type, no-follow open, bounded full read, duplicate JSON keys and pathname identity are validated. A positional call is bound through the original Python function signature before path resolution.

Fork semantics are explicitly constrained. The lease never issues LOCK_UN; it closes its own descriptors. A Python fork child during lease acquisition or ownership exits with code 125 before it can continue the copied critical section. Exec-only subprocesses without a Python preexec callback are allowed because the child immediately execs and lease FDs are close-on-exec. Python preexec callbacks, multiprocessing fork start method and native fork APIs bypassing at-fork hooks are unsupported while a lease is held.

Exact CI evidence: Push Run #9066 (`51899825228`) at `197427741621008d0458e21a98da153989c51dc2`; Fast/static `160460540404` SUCCESS; Integration/filesystem `160460540516` SUCCESS. The exact Fast/static log contains the Agent 11 A10-01/A10-02 and C-01…C-14 pass markers. Runtime Acceptance remains NOT_RUN; F-05 remains OPEN; Agent 12 independent re-audit is pending.

## 15. Final Claude audit remediation and writer-path evidence — 2026-12-26

Final source/test SHA 662fe050d98c3ea7c5f445baae428bf3f18e302a passed Run #9081 (51905195675): Fast/static 160477793002 SUCCESS and Integration/filesystem 160477792532 SUCCESS.

The lifecycle call path now binds the actual Python signature before resolving resources. A persistent Sidecar-path lock plus a persistent state-path lock are both included in deterministic device/inode ordering. The Sidecar registry binds the normalized Sidecar path to one normalized state_file; the reverse state registry prevents one lifecycle state from being reused for a different Sidecar. Registration is serialized under the state-resource lock. Existing one-way Agent 11 registries can be upgraded only after validating their canonical path, hash, owner, mode and JSON identity. Corrupt registries fail closed.

New transaction journal schema v3 records the normalized absolute Sidecar path. Preview and Recovery compare the requested path before Panel calls; schema-v2 interrupted journals can be recovered only where a pre-existing one-way Sidecar registry proves the exact path. The Sidecar payload/raw-byte representation itself is unchanged.

N-1 through N-7 were reproduced by the current GitHub Fast/static subprocess suite. N-1 covers each committed Panel PATCH and the Sidecar exchange; N-2 archive retries compare immutable images while allowing append-only evidence; N-3 covers payload write, file fsync, replace and parent fsync failures; N-4 covers bidirectional/concurrent identity registration and legacy migration; N-5 exact journal path; N-6 non-mutating directory permissions; N-7 C-13/R8 pathname replacement and bounded trust model.

Fork semantics: active Python fork child exit 125, idle-fork PID reset, PID ownership guard on lease entry, close-only descriptor cleanup and no LOCK_UN. Exec-only subprocess without a Python pre-exec callback is supported; bypassing native fork APIs or unsupported process launchers remain outside the guarantee.

The same-UID direct-writer trust boundary remains explicit. A same-UID process that bypasses the supported lifecycle APIs can bypass advisory flock; it is not misreported as a supported-writer pass. F-05 Panel GET/PATCH server-side revision/ETag precondition remains OPEN. Runtime Acceptance remains NOT_RUN.