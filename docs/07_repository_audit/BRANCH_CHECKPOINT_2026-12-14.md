# Branch checkpoint — 2026-12-14

**Repository:** `brusvv/server-deployment`  
**Branch:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Source baseline reviewed:** `f61fa08107d8d865b66ab2ea0a8abd8fa034ab2d`  
**Source commit time:** 2026-12-13 23:51:30 UTC  
**Purpose:** current-state handoff for repository architecture and refactoring work.

This is a checkpoint, not a declaration that the repository audit or target architecture is complete. The source facts below were reviewed against the exact source baseline above. Documentation-only commits made after that baseline are not covered by its CI runs.

## 1. Repository snapshot and CI evidence

At source baseline `f61fa08`, the recursive Git tree contained:

- 313 tracked file blobs;
- 87 Markdown files under `docs/`;
- 364 tree entries including directories.

The exact-HEAD CI evidence available at review time:

| Workflow run | Jobs | Result |
|---|---|---|
| [49181267754](https://github.com/brusvv/server-deployment/actions/runs/49181267754) | Fast/static; Integration/filesystem | Both passed |
| [49181264061](https://github.com/brusvv/server-deployment/actions/runs/49181264061) | Fast/static; Integration/filesystem | Both passed |
| [49181267809](https://github.com/brusvv/server-deployment/actions/runs/49181267809) | Migration API fixtures | Passed |

These runs establish only the CI coverage in those workflows at source HEAD `f61fa08`. They do not prove live VPS behavior, external provider acceptance, end-to-end traffic acceptance or successful transactional restore. Documentation edits committed after `f61fa08` require their own CI check if the branch workflow is expected to validate documentation changes.

## 2. Current implementation facts

### 2.1 Management UI and CLI

The management TUI has been partially decomposed:

- `installer/manage.sh` is 173 lines at the source baseline and owns the home menu, overview and shared presentation/run helpers.
- Task-area screens are extracted into `installer/management/menus/system.sh`, `routing.sh`, `network.sh` and `integrations.sh`.
- The home menu has nine numbered entries; the current prompt range is 1–9/0.
- `installer/management-cli.sh` is 173 lines and keeps a hand-written nested command router.
- `installer/management-actions.sh` is a 90-line allow-listed Bash dispatcher.

Action metadata is only partially unified:

- `config/management-actions.json` contains eight unique read-only action definitions.
- `config/management-menu-actions.json` contains 60 entries and 57 distinct action IDs.
- Eight catalog entries use `shared_dispatcher`; 52 remain `legacy_direct`.
- `manage.sh ingress providers inspect` directly invokes the read-only discovery script and is not yet a registered action.
- `tests/management-menu-catalog.py` validates the catalog against `manage_run` callsites; it is not a complete graph of navigation, visibility rules, state probes and all process launches.

Therefore the UI code extraction is real, but the action/workflow convergence is not complete. Mutating CLI actions remain unavailable by design.

Canonical documents:
- [CLI, Installer and Management UX](../02_architecture/CLI_AND_MANAGEMENT_UX.md)
- [Management UI Inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md)

### 2.2 Ingress discovery and runtime evidence

Implemented at the source baseline:

- Read-only HAProxy/provider discovery in `checks/ingress-provider-discover.py`.
- Provider assessment contract in `lib/ingress/provider_contract.py`.
- MTProxyL-specific runtime inspection in `checks/mtproxyl-runtime-inspect.py`.
- Conservative runtime-evidence mapping in `lib/ingress/runtime_evidence.py`.

The provider assessment distinguishes configured selection, detected candidates, process/unit/listener ownership evidence and adoption. Discovery does not adopt a provider or modify services/configuration.

The runtime evidence adapter requires report schema version 2, the expected inspector identity, validated check counts/status, a fresh timestamp and an exact HAProxy config binding (path and SHA-256). A stale report or config mismatch is not applied. The adapter only consumes MTProxyL inspector evidence for the MTProxyL-managed provider. PROXY Protocol negotiation and real traffic acceptance remain `UNKNOWN`.

Important support boundary:

- MTProxyL-managed HAProxy is the only implemented ingress lifecycle.
- External HAProxy discovery/assessment exists, but standalone installation, render/apply, public-port cutover and rollback are not implemented as a supported workflow.
- Nginx is not a selectable ingress provider.
- Provider discovery must not be interpreted as ownership or permission to mutate a detected installation.

Canonical document: [Ingress topology options](INGRESS_TOPOLOGY_OPTIONS.md).

### 2.3 Ownership, uninstall and backup/restore

- Ownership schema/store code exists, but the component-removal path does not yet have enough durable resource-creation/adoption evidence to authorize deletion.
- `modules/09-uninstall-components.sh` performs read-only inventory and exits before confirmation or mutation. Component removal is intentionally unavailable.
- Backup create/list/archive validation exist.
- `modules/07-backup.sh restore` validates the selected archive and then exits with an explicit disabled message. It does not write destination files.
- Staged no-follow restore, durable journaling, rollback and crash recovery are not implemented.

Do not re-enable component removal or restore by removing the fail-closed guards. The ownership and transaction gates must be implemented and fault-tested first.

Canonical documents:
- [Resource Ownership Contract](../02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md)
- [P0 lifecycle safety plan](P0_LIFECYCLE_SAFETY_PLAN.md)

### 2.4 Configuration source of truth

The Python configuration foundation exists:

- `lib/configuration/schema.py`
- `lib/configuration/loader.py`
- `lib/configuration/writer.py`
- associated CLI and contract tests.

However, `config/settings.json` is not present at this source baseline and the current installer/runtime still consumes legacy `*.env` files through multiple readers/writers. The canonical JSON all-consumer cutover is not complete. The settings schema's provider default and settings-directory ownership policy remain explicit design issues; do not silently change them in unrelated work.

Canonical documents:
- [Configuration source inventory](CONFIGURATION_INVENTORY.md)
- [Configuration target architecture](CONFIGURATION_TARGET.md)

### 2.5 Source index and audit coverage

`docs/02_architecture/SOURCE_MODULE_INDEX.md` is known to be stale against the current tree. In particular, it does not fully reflect the current modules 10–15 and the complete current package/test layout. Treat it as a documentation debt item until it is regenerated or mechanically checked.

The repository-wide audit is not file-complete. Historical findings in `REPOSITORY_AUDIT.md` retain their original baseline and must not be silently relabelled as findings from `f61fa08`.

## 3. Documentation ownership map

Avoid creating parallel specifications. Keep one canonical owner for each topic:

| Topic | Canonical document |
|---|---|
| Overall target architecture and layer boundaries | [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md) |
| Ordered implementation phases and gates | [REFACTORING_ROADMAP.md](REFACTORING_ROADMAP.md) |
| Confirmed source findings and evidence | [REPOSITORY_AUDIT.md](REPOSITORY_AUDIT.md) |
| Installer and management UX | [CLI_AND_MANAGEMENT_UX.md](../02_architecture/CLI_AND_MANAGEMENT_UX.md) |
| Current menu/action inventory | [MANAGEMENT_UI_INVENTORY.md](../02_architecture/MANAGEMENT_UI_INVENTORY.md) |
| Ingress provider support boundary | [INGRESS_TOPOLOGY_OPTIONS.md](INGRESS_TOPOLOGY_OPTIONS.md) |
| MTProxyL admission/certification policy | [MTPROXYL_INSTALLATION_ADMISSION.md](MTPROXYL_INSTALLATION_ADMISSION.md) |
| Resource ownership | [RESOURCE_OWNERSHIP_CONTRACT.md](../02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md) |
| Configuration migration | [CONFIGURATION_TARGET.md](CONFIGURATION_TARGET.md) |
| Uninstall and restore safety | [P0_LIFECYCLE_SAFETY_PLAN.md](P0_LIFECYCLE_SAFETY_PLAN.md) |

This checkpoint is the dated source-status handoff; it does not replace these specifications or the older historical audit baseline.

## 4. Recommended continuation

Continue in the order and safety gates defined in [REFACTORING_ROADMAP.md](REFACTORING_ROADMAP.md):

1. Finish the remaining high-risk source audit and reconcile defect statuses against the current branch.
2. Keep component uninstall and restore blocked until ownership and transaction/recovery requirements pass.
3. Complete the shared configuration and state/ownership contracts before migrating more consumers.
4. Normalize existing inspectors and capability/evidence contracts; do not create duplicate provider-specific discovery paths.
5. Converge action metadata, dispatcher, TUI and CLI after the required lifecycle contracts exist. Do not add new `legacy_direct` actions.
6. Implement provider mutation/cutover only after the external provider prerequisites and disposable-VM acceptance are proven.

Do not treat the completion of a source-file split, a green CI run or a successful static inspector as completion of the broader architecture refactor.
