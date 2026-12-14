# Mutating Action Inventory and Lifecycle Priorities

**Repository:** `brusvv/server-deployment`  
**Branch checkpoint:** `4e5c26942e6cd0b472bea29befbefde2d3950ab8`  
**Date:** 2026-12-14

## Purpose

This document classifies the remaining legacy mutating menu actions by the resources they change and the safety model they need. The menu catalog is metadata, not proof that the implementation already enforces a plan or confirmation. Backend behavior and preconditions must be audited before an action is migrated.

## Current baseline

- 25 registered read-only actions.
- 60 menu catalog entries and 57 distinct action IDs.
- 24 menu entries use the shared dispatcher; 36 remain legacy-direct.
- Legacy-direct entries: 35 mutating and one destructive.
- All read-only menu actions are on the shared dispatcher.
- Mutating CLI exposure remains disabled.

Repeated menu entries are retained in the count because the same action can appear in more than one context.

## Mutation families

| Family | Action IDs | Main resources / side effects | Risk and lifecycle notes |
|---|---|---|---|
| Backup creation | `backup.create` | New local archive and backup directory permissions | Local-only write. Existing backend validates source paths, rejects unsafe archive members, stages in the destination directory and publishes with a no-overwrite hard link. Best first end-to-end lifecycle candidate. |
| Routing source selection | `routing.generation_source.select_local`, `routing.generation_source.select_github`, `routing.sources.provider.select`, `routing.sources.edit` | Source-provider/configuration files and selected source metadata | Config-only or metadata changes. Plan must show old/new provider, source identity, repository/ref and resulting configuration; preserve user overrides. |
| Routing artifact preparation | `routing.dlc.prepare`, `routing.client_whitelist.update` | Downloaded/pinned source data and generated whitelist artifacts | Separate source acquisition from publication. Plan needs source revision/digest, generated counts and exact destination paths. Verify checksums/manifests after publication. |
| Client protection lifecycle | `routing.client_protection.apply`, `routing.client_protection.disable`, `routing.client_whitelist.reconcile`, `remnawave.client_whitelist.configure_api`, `remnawave.subscription_rules.configure` | Remnawave templates/API configuration, subscription rules, local lifecycle state | External API and/or client-impacting changes. Requires API capability checks, target/template identity, before/after diff, ownership and post-write GET verification. Disable/reconcile need distinct recovery semantics. |
| Server protection lifecycle | `protection.xray_server_guard.apply`, `protection.xray_server_guard.update`, `protection.xray_server_guard.rollback`, `protection.nftables_guard.apply`, `protection.nftables_guard.update` | Xray config profile, host files, nftables rules and possibly live traffic | High impact. Require explicit preview, managed-resource ownership, backup identity, conflict detection, staged writes, service/ruleset validation, apply, runtime verification and a tested rollback path. Never treat a successful file write as successful protection. |
| Scheduled source updates | `routing.source_updates.schedule.weekly`, `routing.source_updates.schedule.daily`, `routing.source_updates.enable.weekly`, `routing.source_updates.enable.daily`, `routing.source_updates.disable`, `routing.source_updates.run`, `routing.source_updates.approve`, `routing.source_updates.rollback` | Persistent schedule state, systemd timer/service and routing artifacts | Split scheduler configuration from a source refresh run. Timer changes need unit/config preflight and systemd state verification. Source runs need candidate review, approval identity and artifact rollback. |
| Ingress / network services | `haproxy.bootstrap.enable`, `haproxy.bootstrap.disable`, `haproxy.xray_inbound.configure`, `warp.configure`, `bridge.configure` | HAProxy config/service, Xray inbound config, network routes and external installer state | Network availability risk. Require listener/port conflict plan, config validation, service reload/restart verification, live listener checks and explicit recovery. Interactive nested flows must become typed inputs rather than opaque menu callbacks. |
| Remnawave access and data | `remnawave.route_inspector.configure_api`, `remnawave.api.configure`, `remnawave.users.migrate` | Credential/config files and remote Panel users/permissions | Secret handling and remote mutation. Never put tokens in argv/logs. Separate credential setup from user migration. Migration needs a dry-run diff, stable source/target identity, duplicate policy, per-user result journal and resumable/idempotent writes. |
| Destructive system action | `system.uninstall.plan` | Managed components, files, services and potentially data | Remains separately gated and fail-closed. Must not be enabled by the generic mutation path. Requires a complete ownership inventory and explicit irreversible-impact confirmation. |

## Recommended first implementation: `backup.create`

Why this is the right first vertical slice:

1. It is local-only and does not change traffic, firewall rules, Remnawave objects or service configuration.
2. The backend already has meaningful safety primitives: absolute/non-root path validation, symlink rejection for backup directories, source-path de-duplication, restricted archive-member validation, private directory/file modes, temporary staging and no-overwrite publication.
3. It already has focused filesystem tests in `tests/backup-dry-run.sh` and `tests/backup-restore-safety.sh`.
4. The output is independently verifiable with the existing `lib/backup_archive.py` validator.
5. The same workflow can establish the first tested contract without exposing a mutating CLI route.

### Required vertical-slice behavior

- **Plan:** resolve the exact source paths that exist, reject invalid/overlapping backup destinations, show destination, scope exclusions and expected archive name. The plan is informational and must not create the backup directory or archive.
- **Confirm:** explicit interactive confirmation after the plan. Cancellation must leave no archive and no published temporary file. No implicit yes in the TUI.
- **Revalidate:** recompute the plan immediately before staging; abort if source paths, destination safety or relevant preconditions changed.
- **Apply:** preserve same-filesystem staging and no-overwrite publication. Never overwrite an existing archive.
- **Journal:** record operation ID, plan digest, timestamps, destination, status and final archive path in a private state file. Do not record file contents, credentials or sensitive configuration values. An interrupted operation must be distinguishable from a verified completion.
- **Verify:** validate the published archive at its final path, then mark the operation verified. A failed verification must not report success.
- **Recovery:** remove only unpublished temporary artifacts owned by the operation. Do not automatically delete a published archive after an ambiguous result; inspect and validate it first. Retry semantics must not silently create a second archive for the same operation.

### Implementation audit findings — HEAD 5fa28da

The first source review identified several gaps that must be resolved before the lifecycle is wired into the menu:

- `modules/07-backup.sh:create_backup()` currently performs directory creation, staging, archive creation and publication without calling the shared `confirm()` helper. The current menu therefore starts a backup immediately after selection; there is no displayed plan or explicit confirmation.
- `installer/management/menus/system.sh:manage_backups_menu()` invokes `modules/07-backup.sh create` directly. This bypasses the shared Action Dispatcher and its action boundary.
- The shared `confirm()` helper in `lib/common.sh` accepts `SD_ASSUME_YES=1`. That behavior is useful for controlled tests and other automation, but must not be inherited by the interactive backup TUI. A backup-specific confirmation boundary must require a real TTY and a positive response; EOF, Ctrl+C and every non-positive response must cancel.
- `tests/backup-restore-safety.sh` currently sets `SD_ASSUME_YES=1` and creates two archives. Preserve the existing regression coverage, but split test-only non-interactive execution from the production TUI confirmation contract. Do not weaken the production gate to accommodate the old fixture.
- `manage.sh` exports the configured `STATE_DIR` (default `/var/lib/server-deployment`), while the backup module currently does not use it. The journal should live under this existing state root, in a dedicated private subdirectory; do not introduce a second state root.
- The current backend already re-computes source paths on each invocation, but it does not retain a plan identity across confirmation. The new flow must calculate a canonical plan and digest, display that exact plan, then recompute and compare it immediately before staging.
- The existing validator and archive-member policy are already exercised by `tests/backup-archive-validation.py`; keep those semantics unchanged. Restore remains disabled.

Implementation order is therefore: first establish a TTY-only plan/confirmation boundary and test cancellation/EOF; next add the private append-only operation journal and crash reconciliation; then wire the completed operation through the dispatcher and update the menu catalog/contract. Do not route the action through the dispatcher before its mutation lifecycle is complete.

### Explicit non-goals

- Do not enable backup restore. The current restore path is intentionally fail-closed because direct extraction is not transaction-safe.
- Do not change the backup contents/scope, archive format, or validator policy in this refactor.
- Do not expose `backup.create` as a non-interactive CLI command in the first slice.
- Do not generalize a backup-specific recovery mechanism into a universal rollback API before another resource family demonstrates the same contract.

## Implementation order after the first slice

1. Complete and fault-test the backup creation lifecycle.
2. Implement a small typed action/plan/result contract that can be reused without embedding backend-specific policy in the menu.
3. Take a config-only workflow (generation source selection) through the same contract and test stale-plan rejection.
4. Address source-update scheduling separately from source refresh/approval/rollback.
5. Address client and server protection only after ownership, conflict detection and recovery behavior are proven.
6. Keep user migration, ingress/network changes and uninstall behind dedicated higher-risk workflows.

## Acceptance gates

A mutating action is not considered migrated merely because its menu handler calls the dispatcher. Acceptance requires:

- typed and validated arguments;
- plan output containing exact affected resources and side effects;
- explicit confirmation at the correct risk level;
- precondition revalidation immediately before mutation;
- operation journal with unambiguous terminal/partial states;
- idempotency or explicitly documented retry behavior;
- post-apply verification against the actual target;
- bounded recovery behavior tested with injected failures;
- TUI cancellation, EOF and Ctrl+C behavior;
- CLI remains unavailable unless its own non-interactive safety contract is complete;
- Fast/static, Integration/filesystem and relevant fixture suites pass on the same HEAD.
