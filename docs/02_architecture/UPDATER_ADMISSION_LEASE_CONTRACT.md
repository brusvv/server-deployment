# Updater Admission Lease Contract

Status: normative for the Routing Sources Ownership pilot; proposed shared contract for Client Whitelist integration.

## Problem

The scheduled updater previously read `auto-update.yaml` and checked `enabled` and Ownership ACTIVE before acquiring `auto-update.lock`. A concurrent Disable could therefore complete while an invocation that had already observed stale `enabled=true` continued into source I/O, promotion, or Panel synchronization.

The admission lease must serialize the complete admitted operation, not only its initial check.

## Shared admission lease

Canonical lock path:

`/var/lib/server-deployment/routing/auto-update.lock`

The path is derived from `STATE_DIR/routing/auto-update.lock`; every cooperating process must use the same resolved STATE_DIR. The lock is a root-owned (in production), single-link regular file with mode 0600 in a private directory. It is opened with `O_NOFOLLOW`, validated with `fstat`, and held with blocking exclusive `fcntl.flock`.

The lock is a kernel lease, not a PID file or time-based lease record. Process exit releases it automatically. No stale-lock cleanup is permitted.

## Public entrypoints

The following operations acquire the admission lease before reading mutable config or ownership state:

- `run_update(scheduled=True)` and `run_update(scheduled=False)`;
- `configure(True/False)`;
- `recover_existing_units(enable/disable)`;
- `adopt_existing_units()`;
- `initialize_ownership_ledger()`;
- `approve_pending()` and `rollback_latest()` (already use the same `state_lock()`).

Public wrappers acquire the lease exactly once and delegate to internal `*_under_admission` functions. Internal functions must never reacquire the admission flock.

For scheduled execution the order is mandatory:

1. Verify effective UID and basic execution prerequisites.
2. Acquire admission lease.
3. Read and validate `auto-update.yaml`.
4. If disabled, return `SKIPPED_DISABLED` without source or Panel I/O.
5. Read Ownership ledger and independently verify exact systemd ACTIVE identity.
6. Reject drift, incomplete records, or recovery-required state.
7. Perform source I/O, candidate preparation, promotion, automatic recovery, Panel synchronization and final result publication while retaining the lease.
8. Release lease on normal return or process exit.

No configuration or Ownership decision made before step 2 may authorize execution.

## Enable and Disable

Enable and Disable acquire the same lease before reading config. Disable writes `enabled=false` and completes the systemd lifecycle transition while holding it. A scheduled invocation already holding the lease must finish before Disable can enter. A queued invocation enters only after Disable releases the lease, rereads config and returns `SKIPPED_DISABLED`.

Enable performs its lifecycle transition under the same lease. It must not publish enabled config until lifecycle activation's existing verification and compensation contract has run.

A successful Disable therefore guarantees that no admitted updater operation remains in progress when it returns. A systemd service invocation that starts later may briefly acquire the lease, but it observes disabled config and performs no update.

## Recovery, adoption and initialization

Recovery and adoption acquire admission before reading schedule/config or Ownership state, retain typed TTY confirmation, and delegate to lifecycle methods that re-read ledger and systemd identity under their own lifecycle lock. Ledger initialization is also serialized, create-only, and never adopts resources.

The updater admission lease does not replace Ownership's lifecycle lock or the ledger CAS lock.

## Lock ordering

| Order | Lock | Path / identity | Purpose |
|---:|---|---|---|
| 1 | Admission | `$STATE_DIR/routing/auto-update.lock` | Serialize updater, enable/disable, recovery, adoption, initialization and source promotion |
| 2 | Lifecycle | `$STATE_DIR/ownership/.routing-source-units.lock` | Serialize exact systemd unit-pair lifecycle operation |
| 3 | Ledger | `$STATE_DIR/ownership/.ownership.lock` | Protect ledger read-modify-write/CAS publication |

Acquire in ascending order and release in reverse order. The ledger lock is held only inside store operations; callers must not hold it while attempting lifecycle or admission locks.

The systemd lifecycle lock currently uses nonblocking flock and fails closed if busy. Under the public contract, all pilot lifecycle callers first hold the admission lease, so cooperating callers cannot contend in reverse order. Direct lifecycle API callers outside these wrappers are not authorized integration entrypoints.

Do not reopen or flock the same admission path from an internal `*_under_admission` function. Do not use `nullcontext()` to hide nested acquisition. Do not acquire admission while holding lifecycle or ledger locks.

## Client Whitelist #36 integration requirements

Agent 2 must adopt this exact admission lock path and ordering when its operation can:
- read or change updater enable/config state;
- prepare, publish, promote, rollback or recover a shared routing-source bundle;
- synchronize Panel templates based on a source generation;
- coordinate a transaction whose result must not race with scheduled source refresh.

The Client Whitelist branch must not introduce a second independent admission lock. Its ordered resource locks are acquired only after admission, in a deterministic order, and released before admission. If it needs a resource lock also acquired by an Ownership lifecycle path, the joint order must be documented and tested before integration.

Agent 2 must split public wrappers from internal `*_under_admission` functions and must not reacquire the shared flock. It must add real subprocess tests using `fcntl.flock` for:
- scheduled refresh versus Disable;
- promotion/rollback versus scheduled refresh;
- concurrent whitelist bundle writers;
- recovery and retry while another operation is queued;
- crash while holding admission;
- lock-order inversion and bounded deadlock detection.

The #36 branch is not changed by this document or the Ownership implementation.

## Failure semantics

- Failure to open or validate the lock path is a hard failure; no fallback lock or unlocked execution.
- A process crash releases the kernel flock. Persisted lifecycle/ledger state remains authoritative and must be revalidated after reacquisition.
- A lock timeout is not currently used; acquisition is blocking. CI subprocess tests must impose their own bounded process timeout.
- A lifecycle error or drift must remain fail-closed and must not be converted into scheduled success.
- A successful Disable is not reported until the existing systemd read-back proves inactive and disabled and persisted config is false.

## Test matrix

`tests/updater-admission-lock.py` uses real subprocesses and the production `state_lock()` implementation to verify:
1. Disable wins and queued invocation reads fresh disabled config.
2. Scheduled update wins and Disable waits for terminal completion.
3. Ownership transition shares the same serialization domain.
4. Multiple queued invocations all observe disabled config.
5. Concurrent scheduled invocations do not overlap critical sections.
6. Process crash releases kernel flock.
7. Lock ordering and no-nested-public-reacquisition contract checks.

These tests prove interprocess lock behavior, not real systemd semantics. Existing Ownership lifecycle tests remain necessary, and disposable VM acceptance is still required.

## Acceptance limitations

No live systemd mutation, disposable VM acceptance, reboot, snapshot restore, or production operation is performed by this contract. The guarantee depends on every mutating entrypoint using the public admission wrappers. New cross-workstream writers must be audited before merge.
