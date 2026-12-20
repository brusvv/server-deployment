# Resource Ownership Contract

Status: schema/store and the Routing Sources systemd service+timer pilot are implemented on branch `feature/ownership-provenance-lifecycle`; exact-head CI is green, but disposable-VM live-systemd acceptance remains NOT_RUN. Other creator paths and uninstall remain out of scope and fail-closed.

This document defines when Server Deployment may mutate or delete a host resource. It is intentionally stricter than resource discovery. A resource being present, configured in `services.env`, named `mtproxyl*`, or located under a familiar directory is not proof of ownership.

## 1. Security invariant

**Discovery is not authorization.** Inspection may classify any compatible installation, including installations not created by a pinned or verified installer. Mutation and deletion require independently established ownership and capability evidence.

If ownership is missing, malformed, stale, ambiguous, or inconsistent with the live resource, the operation must preserve the resource and report why. There is no implicit takeover and no automatic adoption.

## 2. Ownership states

| State | Meaning | Allowed behavior |
|---|---|---|
| `DISCOVERED` | Resource was observed; ownership is not established | Inspect and report |
| `OWNED` | A valid ledger record and matching live evidence establish project ownership | Mutate within the recorded scope |
| `ADOPTED` | Operator explicitly adopted an existing resource through a separate workflow | Mutate within the adopted scope |
| `UNMANAGED` | Ownership is absent or not established | Preserve |
| `CONFLICT` | Ledger and live evidence disagree, or identity is ambiguous | Preserve; require operator review |
| `MISSING` | A ledger resource no longer exists | Report; do not recreate or delete anything |

These are ownership classifications, not runtime health states. A resource may be `OWNED` and still be unhealthy.

## 3. Ledger location and protection

The canonical ledger is a root-owned runtime artifact under:

```text
/var/lib/server-deployment/ownership/ledger.json
```

Requirements:

- Parent directories are root-owned and not group/world writable.
- Ledger file is a regular file, root-owned, mode `0600`; symlinks and hard links are rejected.
- Updates use a same-filesystem temporary file, fsync, atomic replace, and parent-directory fsync.
- A corrupt, unsupported, or partially written ledger is not repaired implicitly. Destructive workflows fail closed.
- The ledger is runtime state, not user-editable settings and not a backup source of authority.
- Every mutation records an operation ID and a journal entry before the side effect.

A future implementation may choose a different persistence backend only after crash-consistency tests. This contract does not mandate SQLite or JSONL.

## 4. Record model

The logical record shape is:

```json
{
  "schema_version": 1,
  "installation_id": "stable-random-installation-id",
  "resource_id": "stable-random-resource-id",
  "resource_type": "systemd_unit",
  "component": "mtproxyl_haproxy",
  "provider": "MTPROXYL_MANAGED",
  "identity": {
    "unit_name": "mtproxyl-haproxy.service",
    "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
    "fragment_sha256": "sha256:..."
  },
  "created_by": {
    "operation_id": "operation-id",
    "workflow": "install_ingress",
    "timestamp": "RFC3339 UTC timestamp"
  },
  "evidence": [
    {
      "kind": "unit_fragment_hash",
      "value": "sha256:...",
      "observed_at": "RFC3339 UTC timestamp"
    }
  ],
  "lifecycle": "ACTIVE"
}
```

The example is illustrative, not a released schema. Implementations must validate types, required fields, duplicate IDs, path canonicalization, and supported schema versions.

Required semantics:

- `installation_id` identifies one Server Deployment installation and remains stable across its component operations.
- `resource_id` identifies one managed resource record.
- `resource_type` is a closed enum, not an arbitrary shell command or path.
- `component` and `provider` identify the responsible subsystem and ownership boundary.
- `identity` contains the exact stable identity for that resource type.
- `ownership` records `CREATED` or `ADOPTED`, the operation ID, workflow, timestamp and (for adoption) a separate attestation ID.
- `evidence` stores observations needed to revalidate identity. Evidence is not an authorization substitute without a valid ledger record.
- `lifecycle` distinguishes planned, active, decommissioning, removed, and recovery-required records.

Never store secrets, API tokens, private keys, or full secret-bearing configuration in the ledger. Hashes and non-secret identifiers are sufficient.

## 5. Resource-specific identity

### systemd units

A unit name or matching prefix is insufficient. Verify the exact unit name, resolved FragmentPath, canonical file identity, expected ExecStart/config references, and a project-owned marker or matching ledger fingerprint. Recheck immediately before stop and before deleting the unit file.

Do not stop a unit merely because `systemctl list-unit-files` returned a matching name. Do not remove vendor-owned units outside the exact recorded path. A changed fragment is a conflict, not permission to overwrite or delete it.

### Docker Compose projects

A Compose file path or directory is insufficient. Record the canonical project directory, explicit project name, exact Compose file set and fingerprints, and project-specific container/network labels. Before `down`, enumerate the project resources and verify that every resource in scope carries the expected project and installation identity.

Invoke Compose with explicit `--project-name` and `--file` arguments. Never rely on the current directory's implicit project name. Do not remove volumes, images, or orphan containers as part of ordinary component uninstall. Unexpected resources or labels produce `CONFLICT` and preserve the project.

### Filesystem paths

A configured path existing on disk is insufficient. Record the canonical path and resource marker/identity. Before deletion, reject symlink components, mount-point boundaries, unexpected ownership/permissions, path overlap with unrelated managed resources, and any identity drift.

A parent path and its nested child must not be independently scheduled for recursive deletion unless the plan explicitly collapses them into one safe deletion root. Canonicalization must not follow symlinks.

### External APIs and remote objects

Use provider object IDs and provider-returned ownership metadata where available. Names, hostnames, labels entered by the operator, and matching configuration values alone are not sufficient. Remote mutation requires a separate capability and ownership check.

## 6. Adoption workflow

Adoption is an explicit, separate workflow:

1. Inspect the resource read-only and collect identity/evidence.
2. Show the exact resource, scope, current state, and consequences.
3. Validate compatibility and prove there is no conflicting ledger owner.
4. Require an explicit confirmation naming the resource or scope.
5. Write an adoption record and durable operation journal.
6. Read back the ledger and re-inspect the live resource.

No install, provider switch, update, or uninstall flow may silently adopt a discovered resource. A failed or interrupted adoption must not leave the resource treated as owned.

## 7. Operation authorization

Every mutating workflow follows:

`Inspect → Plan → Confirm → Revalidate → Journal → Apply → Verify → Commit`

For each target resource:

- A valid `OWNED` or `ADOPTED` record is mandatory.
- Live identity and required capabilities must still match the record.
- The planned scope must be no broader than the recorded scope.
- Revalidation happens immediately before the first destructive side effect.
- Any unknown, changed, or ambiguous resource aborts the affected operation before mutation.
- Multi-resource workflows must not claim atomicity unless rollback is proven. Journal partial progress and preserve untouched resources.

For Uninstall specifically, an unknown resource is never stopped as a preliminary convenience. Stop is itself a mutation and requires ownership authorization.

## 8. Implemented pilot: Routing Sources systemd service and timer

The first complete creator-path pilot is limited to these exact units:

- `server-deployment-routing-sources.service`
- `server-deployment-routing-sources.timer`

The creator is `lib/routing/source_auto_update.py::configure()`. It now delegates unit creation, identity verification, adoption, disable and recovery to `lib/ownership/systemd_lifecycle.py`. The two units are recorded as separate resources under one operation ID.

The lifecycle is:

1. Persist both resources as `PLANNED` with expected fragment and directive fingerprints using ledger SHA-256 compare-and-swap.
2. Create each unit file with a pinned systemd directory FD and create-only hard-link publication. Existing files are never overwritten.
3. Run `systemctl daemon-reload`, then independently read back each file and systemd's `Id`, `LoadState`, `FragmentPath`, `ExecStart` or `OnCalendar`, and timer-to-service binding.
4. Persist the read-back evidence while the records remain `PLANNED`.
5. Enable the timer, persist the enabled scheduler config, then read back the active/enabled timer and exact unit identities again.
6. Only after all checks pass are both records committed as `ACTIVE`.

The `scheduled-run` entrypoint performs an ownership admission gate before beginning a scheduled refresh: both ledger records must be `ACTIVE`, both unit identities and stable file evidence (including device/inode, owner, mode and link count) must match, systemd must report the timer active/enabled, `NeedDaemonReload=no`, and no systemd drop-ins may alter the units. Any mismatch is persisted as `RECOVERY_REQUIRED` and the scheduled refresh is blocked. The updater's own state lock serializes refresh jobs. A timer disable prevents future triggers but does not cancel a service process that systemd has already started and that has passed the admission gate. A manual `run-now` remains a separate operator action.

Any exception after the plan is persisted attempts to move both records to `RECOVERY_REQUIRED`. A process interruption that leaves `PLANNED` is detected on the next ordinary activation and requires explicit recovery. A private operation lock serializes the full lifecycle; the ledger lock separately serializes CAS writes.

Resource files are checked through no-follow directory/file descriptors, regular-file type, trusted owner, exact mode 0644, single-link count, bounded size, stable metadata, exact fragment bytes and exact unit-specific directive. The timer identity uses `OnCalendar`; the service identity uses `ExecStart`. Systemd `NeedDaemonReload` must be `no`, `DropInPaths` must be empty and the loaded `TimersCalendar` property must contain exactly the expected single calendar expression. This prevents a drop-in from silently changing the command or schedule while the base fragment remains unchanged. The typed directive form extends schema v1 for timer support while the validator continues accepting the prior ExecStart-only service shape for backward compatibility.

### Explicit adoption and recovery

- A missing ledger is initialized automatically only when the pilot's exact unit files are absent and the ownership directory itself is new.
- If the units already exist, an operator must first explicitly initialize an empty ledger with `initialize-ownership-ledger`, then run `adopt-existing-units`. Adoption requires the exact typed confirmation `ADOPT server-deployment-routing-sources.timer`, exact expected fragments, owner/mode/link checks and independent systemd read-back. It writes `ADOPTED` provenance with a distinct attestation UUID. Discovery never adopts.
- Interrupted activation recovery is exposed as `recover-existing-units --enable` and requires `RECOVER server-deployment-routing-sources.timer ENABLE`.
- Interrupted disable recovery is separately exposed as `recover-existing-units --disable` and requires `RECOVER server-deployment-routing-sources.timer DISABLE`.
- Disable leaves the unit files in place. The ledger remains `ACTIVE` because ownership and resource identity remain valid; scheduler runtime state is reported separately as `DISABLED`. A successful `systemctl disable --now` is insufficient by itself: read-back must confirm both `ActiveState=inactive` and `UnitFileState=disabled`; any other result is `RECOVERY_REQUIRED`.
- Changing daily/weekly cadence for an already-owned timer is rejected rather than rewriting the unit outside a dedicated update transaction. No unit removal, uninstall or automatic resource cleanup is implemented.

### Current implementation status

- `lib/ownership/schema.py` validates ledger schema v1, canonical IDs, closed resource types, typed service/timer directive identity, provenance, UTC timestamps, evidence, lifecycle values, duplicate IDs/identities and secret-like field names. `ACTIVE` requires read-back evidence; `RECOVERY_REQUIRED` may have none when interruption preceded the first read-back.
- `lib/ownership/store.py` provides root-owner-by-default persistence: component-by-component no-follow directory traversal, protected parent/final directory checks, no-follow regular-file and lock handling, hard-link rejection, strict JSON parsing, an 8 MiB ceiling, exclusive flock, create-only initialization, SHA-256 compare-and-swap updates, temporary-file fsync, atomic replace and directory fsync.
- `lib/ownership/systemd_lifecycle.py` implements the single pilot's create/read-back/activate, idempotent retry, typed adoption, explicit recovery, disable and recovery-required handling. It never removes resources.
- `lib/routing/source_auto_update.py` is the only creator path migrated in this increment.
- `tests/ownership-schema.py` and `tests/ownership-store.py` cover schema, ledger persistence and the pilot's local systemd lifecycle fault matrix. The existing test manifest was not changed; the lifecycle tests are added to the already-registered ownership-store suite.
- `modules/09-uninstall-components.sh` remains fail-closed before confirmation or mutation. No uninstall capability was added.

### Remaining scope and risks

- No other systemd unit, Compose project, filesystem path or remote API creator path has been migrated.
- The pilot uses systemd's read-back plus exact fragment fingerprints; it does not prove service application-level health or successful routing-source refresh.
- No production VPS/systemd acceptance has been run. CI/local fixtures do not substitute for a disposable-VM test.
- Uninstall, unit-file removal, cleanup of orphaned temporary files and broad ownership adoption remain unavailable.
- The next reusable mechanisms are the operation lock, typed resource identity, create-only publication, CAS ledger transitions, independent read-back and explicit recovery. Their extraction into a generic framework should wait until a second resource family demonstrates the same needs.

Unknown, drifted or ambiguous resources remain preserved. Compatibility discovery remains separate from ownership authorization.


### Activation compensation after timer-enable attempt

Activation sets `timer_enable_attempted = True` immediately before `systemctl enable --now`; enabled-config attempt/publication are tracked separately. Any exception after the timer-enable attempt—including a non-zero or ambiguous command result, or an exception at the `after_enable` boundary before `persist_enabled()` is called—enters compensation. Compensation requests timer disable, persists the disabled scheduler config, and independently verifies timer `ActiveState=inactive`, `UnitFileState=disabled`, disabled-config read-back, and fresh service/timer file plus systemd identity read-back. Command exit status alone is not accepted as proof. Observed recovery evidence is saved as `RECOVERY_REQUIRED`; even a confirmed compensation does not silently re-authorize a retry. The error preserves the primary activation failure and any compensation failure. No unit file or other resource is removed.

The regression `test_uncertain_enable_result_is_compensated_before_config_persist` injects failure at `after_enable` and proves that `persist_enabled()` was not called, disabled config was persisted and independently read back, the timer is inactive/disabled, exact unit fragments remain, and the ledger is `RECOVERY_REQUIRED`.

A process crash in a compensation window can leave the durable ledger at `PLANNED` or `RECOVERY_REQUIRED`. Ordinary activation never silently retries it. The operator must use the separately typed DISABLE recovery to reconcile an interrupted activation to a known disabled state, or explicitly choose ENABLE recovery to resume activation.

### Client Whitelist coexistence and integration guardrails

Ownership and Client Whitelist are separate lifecycles. An Ownership record in `ACTIVE` means the exact systemd resource remains owned; it does not mean Client Whitelist is ACTIVE. Conversely, Client Whitelist being OFF does not remove Ownership records or authorize the updater to disable, overwrite or delete the timer.

At WL HEAD `219fd0831afbeaf77cd25fc7e03a406a8db0f567`, `lib/ownership/systemd_lifecycle.py` is absent and the WL `source_auto_update.py::configure()` directly writes the service/timer files via `atomic()`. That branch state is not yet compatible with the Ownership pilot. The post-PR-#35 semantic integration must satisfy all of the following:

1. The Ownership lifecycle remains the sole create/read-back/enable/disable/adopt/recovery authority for the two exact pilot units. WL source promotion, rollback, candidate apply and Panel synchronization must never write or remove those unit fragments.
2. No generic `atomic()`, copy, rollback or restore path may overwrite the owned unit files. Existing, unknown or drifted units remain preserved; only explicit typed adoption can record an existing exact pair.
3. Preserve root-owned no-follow path traversal, exact owner/mode/link/content checks, create-only publication, stable file identity, empty drop-ins, `NeedDaemonReload=no`, exact `ExecStart`, exact `OnCalendar` and timer-to-service binding.
4. Preserve the ledger's root-only directory/file boundary, SHA-256 CAS, flock, PLANNED-before-side-effect ordering and RECOVERY_REQUIRED behavior. WL must not edit the ownership ledger directly or bypass the lifecycle operation lock.
5. For scheduled source refresh, the exact Ownership `verify_active()` admission gate must run before updater resource mutation, candidate promotion or Panel mutation. Drift or missing ownership must stop the scheduled path before source/Panel changes. Manual run-now remains a separate operator action.
6. Ownership verification is a point-in-time gate: disabling the timer does not cancel a service process already started by systemd and already past that gate. WL integration must not report timer disable as cancellation or roll back an already-started local transaction solely because a later disable occurred.
7. Keep Ownership state distinct from Client Whitelist lifecycle state. If WL is OFF, source refresh must not enable it as a side effect. If WL is ACTIVE, retain the sealed candidate, artifact/provenance pair, Panel plan/delivery/state fingerprints, durable promotion journal and explicit PARTIAL versus RECOVERY_REQUIRED outcomes.
8. Preserve WL's deterministic lexicographic resource-lock ordering, CAS, rollback and Panel recovery. The Ownership operation lock must not be held across long source or remote Panel operations; define and test one lock acquisition order so verification/recovery cannot deadlock with updater/candidate locks.
9. An owned timer schedule change must remain rejected until a dedicated transactional systemd reconfiguration exists. WL menus and update paths must not bypass that guard by regenerating or atomically replacing the timer.
10. ENABLE/DISABLE recovery and adoption remain separate, root-only, interactive operations with exact typed confirmations. Scheduled/manual WL actions must never auto-adopt or invoke recovery implicitly.
11. Preserve all Ownership and WL tests, including both transaction/fault matrices in `tests/ownership-store.py` and the WL source bundle/Panel promotion regressions in `tests/source-provider.py`. Do not change the test manifest or suppress evidence levels to resolve the shared-file merge.

Joint acceptance after integration must prove: active Ownership gates scheduled updates; drift blocks source and Panel writes; timer disable does not delete/cancel in-flight work; the combined lock graph is deterministic and deadlock-free; uncertain Panel outcomes remain recoverable; an OFF Client Whitelist remains OFF; and unmanaged systemd resources are unchanged.
