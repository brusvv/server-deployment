# Installer execution journal (core)

`lib/installer_execution_journal.py` records installer runs and stages. It does
not apply, roll back, resume or retry, and never reads the specialized journals
it links to. The core is wired into direct CLI runs and the interactive profile runner.

## Storage
`STATE_DIR/installer/runs/<run_id>.json` (schema_version 1) and
`STATE_DIR/installer/locks/journal.lock`. Directories `0700`, files `0600`.
Records are replaced through `durable_fs.replace_bytes`; writers hold one
`flock`; `status()` takes no lock and creates nothing.

## API
Every function takes a keyword-only `state_dir` (default `$STATE_DIR`).

| Function | Returns | Notes |
|---|---|---|
| `begin_run(profile_id, stages, entrypoint, owner_pid, source_revision=None)` | run id | stage: `id`, `mutating` (required), `optional` |
| `start_stage(run_id, stage_id)` | `"RUNNING"` | declared order; never repeatable |
| `register_worker(run_id, stage_id, pid)` | `None` | records PID + start ticks + boot ID before stage work |
| `unregister_worker(run_id, stage_id, pid)` | `None` | only after that exact process is dead |
| `finish_stage(run_id, stage_id, outcome, exit_code, effect_state, detail=None)` | record | refuses while registered workers remain |
| `link_operation(run_id, stage_id, kind, operation_id, journal_ref)` | `None` | |
| `finish_run(run_id, *, cancelled=False)` | record | **check `status` in the result** |
| `status(run_id=None)` | view | effective state plus `invalid` files |
| `reconcile(run_id, decisions, evidence_note)` | record | decisions: `stage_id`, `effect_state` |

Slugs match `[a-z0-9][a-z0-9-]{0,63}`; `source_revision` is 7-64 hex digits.
Kinds: `backup-restore`, `warp-masque`, `client-whitelist`, `extended-plus`,
`source-provider`. Refusals raise `JournalError`. Filesystem errors may raise
`OSError`; treat both as failure and do not run the stage.

## Stage transitions
| From | To | exit_code | effect_state (mutating stage) |
|---|---|---|---|
| PENDING | RUNNING | - | - |
| PENDING | SKIPPED | any | NO_CHANGE, NOT_APPLICABLE |
| RUNNING | SUCCEEDED | 0 | APPLIED, NO_CHANGE |
| RUNNING | SKIPPED | any | NO_CHANGE, NOT_APPLICABLE |
| RUNNING | FAILED | not 0 | NO_CHANGE\*, ROLLED_BACK\*, APPLIED, PARTIAL, UNKNOWN |
| RUNNING | MANUAL_REQUIRED | any | NO_CHANGE, APPLIED, ROLLED_BACK, PARTIAL, UNKNOWN |
| RUNNING | UNKNOWN | any | UNKNOWN |
| RUNNING | RECOVERY_REQUIRED | any | PARTIAL, UNKNOWN |

\* requires `detail` as rollback or no-change evidence. A non-mutating stage
reports NO_CHANGE or NOT_APPLICABLE for SUCCEEDED, FAILED and MANUAL_REQUIRED.

A stage is *uncertain* when it is UNKNOWN or RECOVERY_REQUIRED, its effect is
PARTIAL or UNKNOWN, or it FAILED with APPLIED.

## Run states
| State | When |
|---|---|
| IN_PROGRESS | open, owner alive |
| RECOVERY_REQUIRED | a stage is uncertain, or the owner is gone |
| FAILED | a required stage failed; or reconciled with a failed stage |
| COMPLETED_WITH_WARNINGS | optional failure, manual step, or skipped required stage |
| COMPLETED | otherwise |
| CANCELLED | `finish_run(cancelled=True)`; or reconciled with no failed stage |

## Crash recovery
The owner is PID + start ticks + boot id. Another boot, a different start time,
a zombie or a missing process means dead. If `/proc` or the boot id cannot be
read, the owner is *unverifiable*: status reports RECOVERY_REQUIRED and nothing
is written. Each stage also records the direct module worker launched by the
installer, using PID + start ticks + boot ID. `status` reports each registered
worker as ALIVE, DEAD or UNVERIFIABLE. `finish_stage` and `finish_run` refuse
while registered workers remain; a worker can be unregistered only after its exact
process identity is dead. `reconcile` refuses while any registered worker is
ALIVE or UNVERIFIABLE, even if the operator supplies the acknowledgement flag.

`begin_run` is refused while any run is active, unresolved or unreadable, so a
new run cannot be used to retry uncertain work. `reconcile` needs a note and a
decision for exactly the uncertain stages. It closes the run, keeps the previous
values under `reconciliation`, and resumes nothing. Direct stage workers are
tracked, but the journal cannot prove that every descendant or worker spawned by
a module has stopped. The CLI therefore still requires the explicit
`--confirm-workers-stopped` acknowledgement before manual reconciliation.
Operator evidence must cover the full process tree, any unregistered descendants,
linked child journals and live effects.

## Guarantees and limits
- A returned success means the record and its directory entry were fsynced.
- After an `OSError` the new state may still be visible. A stage left RUNNING
  this way stays blocked until the owner exits and the run is reconciled.
- A damaged record blocks all new runs. There is no automatic repair: move the
  file aside after inspecting it.
- Records are never pruned.
- Free-text redaction for Installer Journal `detail`/`evidence_note` and
  Extended+ `error`/`recovery_note` uses the shared
  `lib/journal_redaction.py` policy. It preserves surrounding diagnostics while
  replacing recognized credential values. Read-back also sanitizes legacy
  schema-v1 text in memory; writes persist the sanitized value without changing
  the journal schema.
- Redaction is best effort, not a guarantee that every possible secret will be
  detected. The operator must not paste full commands, API responses, access
  tokens, passwords, private keys or other secrets into detail/evidence notes.
  Record concise reason codes and verification outcomes instead.
- Structured identifiers, backup/capture paths and journal references are not
  free-text redaction targets; do not put credentials in their values.
- Path checks reject symlinks and untrusted directories but do not protect
  against root or the same user. STATE_DIR must not be reached through a symlink.
- Power loss has not been tested.

## Installer lifecycle ownership
The long-lived Bash installer process is the recorded owner and must call
`finish-run` on controlled exits. If it is killed before closure, the owner
identity makes the run recoverable as RECOVERY_REQUIRED.


## Installer CLI integration

`lib/installer_execution_journal_cli.py` is the narrow command-line adapter
used by Bash. It exposes `begin`, `start`, `worker-start`, `worker-finish`,
`assert-running`, `finish`, `finish-run`, `status`, `link`, and evidence-gated
`reconcile`; it does not add a second persistence implementation.

Direct `install.sh --run` and `install.sh --run --stage NAME` create a
standalone run. `--check` and `--dry-run` do not create a journal. The
profile orchestrator owns one run across the Domain Wizard and all child stages,
rather than creating one run per child. A mutating failure without proof of
rollback/no-change is recorded UNKNOWN.

Profile orchestration is covered by the installer PTY fixture. The profile run
is created only after the read-only eGamesAPI admission guard and before the
Domain Wizard. Optional stage exit 11 is treated as an uncertain effect and
stops the profile; it is not silently continued merely because the stage is
optional. Manual hand-off exit 12 is recorded as MANUAL_REQUIRED and may be
followed by later declared stages. Optional exit 11 is also fail-closed when
its effects are unknown; optionality does not prove rollback.

The CLI reconciliation form is
`reconcile RUN_ID [--decision STAGE_ID:EFFECT_STATE] --confirm-workers-stopped --evidence-note TEXT`.
The explicit `--confirm-workers-stopped` acknowledgement is mandatory: before using it,
inspect descendant/worker processes from the interrupted stage, stop or contain any
survivors, inspect every linked child journal, and verify live effects on the host.
This is an operator attestation, not machine-verified descendant tracking. Supply one
`--decision` per uncertain stage. If there are no uncertain stages, omit
`--decision`; the core rejects missing, extra or duplicate decisions.
The command only records the operator's evidence-backed decision; it never
retries, resumes or applies installer changes.

When a new `begin` is blocked by an existing run, the CLI prints a bounded
recovery diagnostic rather than dumping the journal. For
`RECOVERY_REQUIRED`, it shows the run ID, a `status RUN_ID` command and a
parser-compatible `reconcile RUN_ID --evidence-note "..."` command. If
uncertain stages exist, the hint includes one `--decision STAGE_ID:EFFECT_STATE`
placeholder per stage and explains the allowed values. The operator must first
inspect the state and verify effects on the host. Reconciliation records the
operator's evidence and closes the journal only; it does not retry, resume or
apply changes.

If the run still belongs to a live owner, the CLI says so, recommends checking
the owner with `status RUN_ID`, and warns against parallel mutating work. If
the journal contains an unreadable record, automatic continuation is blocked;
preserve the damaged file for manual diagnosis. The CLI does not recommend
automatically deleting or moving it. Diagnostics do not print stage details,
recovery notes, credentials or the full journal.

The Extended+ component journal remains an independent specialized journal.
New runs include Xray Host Binding as the first component, followed by Client
Whitelist, Xray Server Guard and nftables Guard. Existing schema-v1 records
with the original three components remain readable and reconcilable.

The routing-protection module links the inner Extended+ run ID and journal path
to the active outer `routing-protection` stage through `link_operation`.
The outer journal stores a `STATE_DIR`-relative reference
(`routing/extended-plus-journal.json`) and the child run ID; the specialized
journal retains component outcomes, Host Binding backup references and recovery state.
The Host Binding CLI writes a private, machine-readable result file under the
routing state directory. Its path is recorded as the component capture reference
before the apply starts, and the recovery backup path is written as soon as the
backup is durably created, before the first Panel PATCH. If the process is
interrupted, both references remain available for operator inspection.
Verified compensation is recorded as ROLLED_BACK; missing or unproven results
remain UNKNOWN and require manual recovery. No automatic apply or retry is added.

A child `install.sh` process receiving `SD_INSTALL_RUN_ID` must pass
`assert-running RUN_ID STAGE_ID` before executing the module. This verifies
that the parent-owned run is live and that the parent already marked the exact
stage RUNNING; the environment variable alone is never treated as authority.
The module worker registers its own PID + start ticks + boot ID before
`exec`-ing the module. If the parent-owned run is already dead, registration
fails and the module is never executed. After the worker exits and is reaped,
the parent unregisters it before recording the stage result. If the profile
owner dies while the module worker remains alive, reconciliation is blocked
until that registered worker is proven dead. Schema-v1 records created before
worker tracking are read as having an empty worker list; no specialized journal
is migrated or replaced.
