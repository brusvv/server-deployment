# Routing source provider selection transaction

**Status:** Implemented and covered by Fast/static + Integration/filesystem CI at code/test HEAD decc083954a9c2e89b384e7c51fddeb1bca0ccfa.

## Scope

This workflow changes only the local provider configuration and domain-source override. It does not prepare the Generation snapshot or DLC checkout, rebuild the generated Client Whitelist artifact, synchronize Remnawave templates, or change firewall state.

Target files share the private routing/sources state directory:

- domain-provider.yaml — selected provider, repository, ref, immutable commit and tags.
- client-whitelist-overrides.yaml — selected DLC tags plus preserved extra domains and CIDRs.

The source manifest is a third read-only input. Its exact bytes are fingerprinted and passed to the YAML loader.

## Reviewed plan

build_provider_selection_plan() creates an ActionPlan with:

- logical targets for provider config and overrides, each bound to the original SHA-256 (an explicit sentinel represents an absent file);
- SHA-256 bindings for both absolute target paths and the source-manifest path;
- the source-manifest content digest;
- candidate provider and override digests, including explicit provider-file removal for the v2fly default;
- effects stating that generated artifacts must be rebuilt separately and Panel/firewall state is not changed.

The selector reads each private target once through O_NOFOLLOW, parses the same bytes, resolves non-default remote refs to an immutable commit, preserves the existing extra domains/CIDRs, prints the plan and requires y/yes confirmation. The same manifest bytes are used for source resolution and plan fingerprinting.

## Apply and locking

Apply verifies the plan digest, action ID, confirmation requirement, managed ownership, candidate digests and path bindings. It then acquires both exclusive flock files in deterministic sorted-path order:

1. .client-whitelist-overrides.lock — shared with the existing domain-source editor.
2. .domain-provider.yaml.lock — protects provider configuration writes.

While both locks remain held, apply:

1. reconciles any pending transaction journal;
2. re-reads and validates the source manifest and both target files against the reviewed digests;
3. returns SUCCEEDED without writes for an exact no-op;
4. stages candidate files when present and verified backups for pre-existing targets in the same private directory, mode 0600;
5. fsyncs staged files and the parent directory;
6. writes the durable journal in PREPARED, then APPLYING;
7. publishes provider config/removal and overrides separately, fsyncing the directory and updating the journal after each publication;
8. verifies final bytes/modes and loads the effective source manifest from the exact candidate bytes and the reviewed manifest bytes;
9. marks COMMITTED and cleans transaction files.

The two target renames are not claimed to be filesystem-atomic. The journal makes an interrupted multi-file publication observable and recoverable.

## Recovery semantics

Journal phases are PREPARED, APPLYING, COMMITTED, ROLLED_BACK and RECOVERY_REQUIRED.

- A pending non-committed transaction is rolled back to both original file states at the start of the next apply attempt. If that recovery changes the observations used by the already displayed plan, the subsequent compare-and-swap check rejects the stale plan and the operator must reopen the selector.
- A committed transaction is checked against both candidate digests and its cleanup is completed.
- A normal apply failure attempts to restore both original states. If both read-backs succeed, the action returns FAILED with no net change.
- If rollback or journal reconciliation cannot be verified, the action returns RECOVERY_REQUIRED with the journal path. It does not hide a mixed state behind a generic failure.
- There is no boot-time daemon recovery. Reconciliation occurs before the next provider-selection apply.

The operation never performs cross-resource rollback against the Generation snapshot, DLC checkout, generated artifact, Panel or firewall.

## UI and action boundary

The Domain Sources menu routes through management_action routing.sources.provider.select. The action is registered as mutating, root-required, TTY-required and TUI-only. Both the shell dispatcher and Python adapter enforce the root/TTY boundary. The existing provider/category/custom-repository prompts remain intact; a final plan confirmation is added.

The adapter returns typed ActionResult JSON and the established exit-code contract. The TUI displays exit code 2 as recovery-required. No management CLI route is registered.

## Regression coverage

tests/source-provider.py covers:

- first-time setup with no pre-existing state directory;
- custom provider and v2fly-default candidate publication;
- path, manifest and candidate digest binding;
- stale provider/override/manifest rejection;
- no-op rerun;
- second-file publication failure and successful two-file rollback;
- rollback failure followed by journal reconciliation;
- simulated process interruption after the first publication;
- final file bytes, private modes and journal/backup cleanup.

tests/management-actions-contract.py and tests/management-menu-catalog.py cover action registration, TUI-only metadata, root/TTY dispatcher guards, the menu route and recovery feedback.

## Verified CI

At code/test HEAD decc083954a9c2e89b384e7c51fddeb1bca0ccfa:

- Fast/static and Integration/filesystem: PR run https://github.com/brusvv/server-deployment/actions/runs/49433598008.
- Migration/API fixtures: https://github.com/brusvv/server-deployment/actions/runs/49433597968.

CI validates repository behavior only. No VPS, Panel, firewall or live traffic was changed.


## 9. Client Whitelist source-update handoff and Ownership gate

The source updater owns publication of the immutable source bundle; Client Whitelist Lifecycle owns the separate Panel template mutation. The WL source-update path must retain the candidate's exact artifact and provenance fingerprints, candidate bundle identity, template-plan SHA and Response Rules delivery binding through promotion and Panel synchronization. The local publication journal and read-back/CAS rollback do not make a local filesystem update and a remote Panel API update one atomic transaction.

When Client Whitelist is OFF, a scheduled source refresh must not silently enable it. When it is ACTIVE, synchronization enters the registered `routing.clientwhitelist.enable` action using the immutable candidate and the confirmed plan binding. An uncertain remote result is not success: the durable update journal must remain `PANEL_RECOVERY_REQUIRED` until the same sealed bundle and same expected fingerprints can be reconciled. A new source bundle must not overwrite an unresolved transaction.

### PR #35 dependency and shared-file merge contract

PR #35 (`feature/ownership-provenance-lifecycle`) is still open and unmerged at head `918ad0cc0c8995576deb1b4308a0a8855171005c`. PR #36 is based on integration SHA `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`. The two PRs overlap in `lib/routing/source_auto_update.py` and `tests/source-provider.py`; those files have not been reconciled because the Ownership PR must land first.

After PR #35 merges, merge the new integration baseline into the WL branch with an ordinary merge. Preserve both sides semantically:

- Ownership's systemd unit creation/read-back, managed-resource identity, adoption and explicit recovery;
- the scheduled-run verification that refuses to proceed when required Ownership is absent or drifted;
- WL's immutable candidate sealing, provenance publication, Panel plan binding, journaled promotion, rollback/read-back and restart recovery.

Do not replace either shared file wholesale. Do not rebase or force-push. Preserve both complete source-provider regression suites and add joint tests for ACTIVE ownership gating, drift rejection, timer disable while a transaction is already running, updater/Ownership verification and recovery race exclusion, deterministic lock acquisition, uncertain Panel response retention and retry of the same immutable bundle.

### Concurrency and recovery acceptance

The combined workflow must demonstrate that ownership verification and transaction execution observe one coherent ownership state. A timer disable may prevent a not-yet-started scheduled invocation, but it must not tear down locks or cancel a transaction already inside its serialized apply/recovery section. Lock paths must be globally sorted before acquisition, including the Ownership and source-update resources; no code path may acquire the same set in a different order.

A `PANEL_RECOVERY_REQUIRED` journal remains authoritative after an uncertain API response. Recovery can retry only the same candidate bundle, artifact/provenance pair and Panel plan binding. If those observations no longer match, the update must stop for operator reconciliation rather than silently accepting a new candidate.

These joint guarantees are pending PR #35 integration and joint CI. The current separate WL and Ownership branch successes do not constitute cross-system acceptance. No production Panel/VPS/firewall operation is part of this source-updater handoff.