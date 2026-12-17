# Ownership / Provenance / Lifecycle — Adversarial Audit

Date: 2026-12-17
Repository: `brusvv/server-deployment`
Branch: `feature/ownership-provenance-lifecycle`
Audited baseline: `307e478e92f8468ef0975511dc55303febeef0e4`
Integration baseline: `0d428205b37b871e3d1f9123e79a1e9f105a2596`
PR: #35

## Scope

Independent adversarial review of the existing Routing Sources systemd pilot only:

- `server-deployment-routing-sources.service`
- `server-deployment-routing-sources.timer`
- creator path `lib/routing/source_auto_update.py::configure()`

No additional resource type was introduced. No Client Whitelist or Backup/Restore implementation was changed during this audit.

## Audit result

The pilot uses create-only unit publication, no-follow directory/file opens, root-owned non-writable path traversal, regular-file and single-link checks, exact mode/content checks, stable metadata read-back, systemd property read-back, CAS ledger updates, and an operation lock spanning each lifecycle operation.

### Invariants reviewed

1. **ACTIVE requires independent read-back.** Activation persists file/systemd observations while records remain PLANNED, then enables the timer and performs a second read-back before committing ACTIVE. Schema validation rejects ACTIVE records without evidence; runtime verification compares the complete stable-evidence set.
2. **Systemd command success is not accepted as state evidence.** Enable checks ActiveState=active and UnitFileState=enabled. Disable now checks ActiveState=inactive and UnitFileState=disabled.
3. **Fragment substitution.** Read-back opens the exact file without following symlinks, checks owner/mode/link count and metadata, reads exact expected bytes, checks systemd FragmentPath, and reopens the fragment after systemd read-back to detect replacement during the verification window.
4. **Parent path and file substitution.** Directory components are opened descriptor-relative with O_NOFOLLOW; writable path components are rejected. File reads reject symlinks, non-regular files and hardlinks.
5. **Service/timer consistency.** The service ExecStart is compared with the planned command; the timer calendar must contain exactly one expected expression and Unit must name the exact service.
6. **Stale manager state and drop-ins.** Both units require systemd NeedDaemonReload=no and DropInPaths to be present and empty. This prevents adopting a fragment whose on-disk bytes have been restored but whose effective manager state has not been reloaded.
7. **Partial create and restart.** PLANNED records precede side effects. A retry without explicit recovery is rejected. Missing files that have prior read-back evidence or ADOPTED provenance are not recreated implicitly.
8. **Process interruption.** Tests terminate a child process abruptly at each of nine lifecycle boundaries and verify the resulting ledger/recovery path.
9. **Drift after ACTIVE.** Scheduled admission re-reads both resources and compares stable evidence; mismatch is persisted as RECOVERY_REQUIRED and execution is blocked.
10. **Recovery.** Enable and disable recovery have separate exact typed confirmations. Recovery checks the journaled identity and does not delete resources.
11. **Adoption.** Adoption is never automatic; exact typed confirmation, canonical attestation UUID, exact expected fragment identity and independent systemd/file read-back are required. Provenance is written before ACTIVE. Existing ledger records prevent repeat adoption.
12. **Concurrency.** Lifecycle operations use a dedicated nonblocking flock held across each full lifecycle transition. Scheduled refresh jobs are serialized by the updater state lock. The scheduled ownership check is an admission gate; disabling a timer does not cancel a service process already started by systemd and already past that gate.

## Defect found and corrected in this audit

The original disable and disable-recovery paths treated `systemctl disable --now` plus `ActiveState=inactive|failed` as sufficient. They did not read back `UnitFileState`, so a successful command could have been reported as DISABLED while the timer remained enabled. The original read-back also omitted `NeedDaemonReload`, allowing a restored on-disk fragment to coexist with stale effective systemd manager state.

Correction:
- both disable paths now request `UnitFileState`;
- success requires exactly `ActiveState=inactive` and `UnitFileState=disabled`;
- any mismatch is treated as uncertain and persisted as RECOVERY_REQUIRED;
- a regression test simulates systemctl returning success while UnitFileState remains enabled, verifies both normal disable and disable recovery fail closed, then verifies explicit recovery succeeds after the read-back changes to disabled.

## Adoption review

- No discovery path adopts resources.
- `initialize-ownership-ledger` and `adopt-existing-units` are separate interactive commands.
- Adoption uses exact typed confirmation and a canonical UUID attestation.
- It does not create, overwrite, enable, disable or delete unit files.
- Existing records prevent repeat adoption.
- If interrupted after the PLANNED adoption journal write, the record remains recoverable only through explicit recovery.
- Recovery is only available for resources already recorded by the ownership operation; it does not turn an unrecorded resource into an owned resource.

## Test manifest review

The validator uses a closed `EVIDENCE_LEVELS` allowlist. The additional value `local_filesystem_and_fault_injection` is not a wildcard and exactly matches the existing GeoIP test entry `routing-geoip-provider` in the integration branch's manifest. The GeoIP suite exercises local filesystem fixtures and injected transaction/crash failures.

The existing `ownership-ledger-store` manifest entry remains `local_filesystem_and_permissions`; its manifest metadata was not changed. The new evidence value does not claim that the ownership suite has live-systemd evidence. No `tests/test-manifest.json` edit was made.

## Changes in source_auto_update.py attributable to Ownership

The Ownership integration in this shared file is limited to:
- importing the systemd lifecycle and ledger initialization/opening helpers;
- generating the exact service/timer specs used as typed resource identity;
- providing the lifecycle factory and injecting the existing `systemctl` adapter;
- adding explicit initialize-ledger, adopt-existing-units and recover-existing-units operator flows with TTY confirmation;
- routing `configure()` enable/disable through the lifecycle API and persisting the enabled config only through the lifecycle callback;
- calling `verify_active()` before a scheduled refresh.

Client Whitelist source generation, candidate preparation/promotion, Panel template synchronization and rollback logic were not rewritten as part of this audit. No additional edit to `source_auto_update.py` was made during this audit because it is shared with the Client Whitelist workstream.

## Remaining limitations

- No disposable-VM test against a real systemd daemon has been run. CI uses local filesystem fixtures and a controlled systemctl adapter.
- The pilot proves resource identity and scheduler state, not successful routing-source refresh or application-level health.
- The scheduled ownership check is a point-in-time admission gate. A service process already launched by systemd and past the gate is not cancelled by a concurrent timer disable; this matches systemd's in-flight service semantics.
- A schedule change for an owned timer is deliberately rejected until a dedicated transactional reconfiguration operation exists.
- No uninstall or resource deletion path exists.
- No other resource type or creator path is covered by this pilot.

## Safety confirmation

No production VPS, systemd daemon, Panel, firewall, Docker or live network state was changed. No unmanaged resource was deleted, overwritten or automatically adopted. `modules/09-uninstall-components.sh` remains unchanged and fail-closed. Client Whitelist and Backup/Restore were not modified.


## Follow-up P2 review findings — 2026-12-17

### Activation compensation

The activation path tracks the timer-enable attempt and successful enabled-config publication. A later failure invokes compensating systemd disable and disabled-config persistence. Compensation is not accepted from command exit status: independent checks require timer `ActiveState=inactive`, `UnitFileState=disabled`, the config verifier to confirm `enabled=false`, and a fresh full file/systemd read-back with unchanged service/timer fragment identities and stable evidence. Recovery observations are saved with `RECOVERY_REQUIRED`; the original activation error is retained, and any compensation error is appended. The creator and explicit ENABLE recovery supply disabled-config persistence and an independent config verifier. Explicit DISABLE recovery is the restart path for an interrupted activation; no resources are removed.

Fault injection covers post-publication failures, systemd read-back failure, ACTIVE-ledger commit failure, a successful disable exit code with the timer still enabled, secondary compensation failures, and process termination between publication, systemd disable, disabled-config persistence and independent read-back.

### ACTIVE menu schedule actions

The ACTIVE Routing Sources menu displays the current daily/weekly cadence as read-only and exposes only status, disable, run-now, report, approve and rollback. Its old schedule-change entries and handlers are absent. OFF retains its existing enable choices; UNKNOWN remains status/report only. PTY regressions exercise the old ACTIVE choice numbers and verify they map only to safe actions or invalid input, never to schedule reconfiguration.
