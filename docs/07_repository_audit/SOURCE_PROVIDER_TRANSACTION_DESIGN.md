# Routing source provider selection transaction

**Status:** Implemented and covered by Fast/static + Integration/filesystem CI at code/test HEAD 540fef8259e8dd84d5cc38b8ad0f530bdba1815c.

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

At code/test HEAD 9c236554be79b08b5c6ea4188b4efab8f0e2c596:

- Fast/static and Integration/filesystem: push run https://github.com/brusvv/server-deployment/actions/runs/49431578195, PR run https://github.com/brusvv/server-deployment/actions/runs/49432758590.
- Migration/API fixtures: https://github.com/brusvv/server-deployment/actions/runs/49432758612.

CI validates repository behavior only. No VPS, Panel, firewall or live traffic was changed.
