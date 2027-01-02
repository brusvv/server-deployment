# Installer Journal Integration Review — 2027-01-01

**Repository:** `brusvv/server-deployment`  
**Branch:** `work/vps2-extendedplus-final-audit-20261229`  
**Reviewed source baseline:** `84553014f38de0e95cda37fbab17a81a0aff3411`  
**Review type:** read-only source and test audit  
**GitHub Actions:** run [#9597](https://github.com/brusvv/server-deployment/actions/runs/53171656717) — Fast/static PASS; Integration/filesystem PASS.

## Verdict

**Source integration: PASS with one documented P2 recovery-boundary limitation.** No code changes were made during this review. This is not a disposable-host or runtime acceptance verdict.

## Confirmed integration properties

1. **Profile admission and journal ordering.** `installer/main.sh` performs the eGamesAPI read-only admission guard, creates the outer journal before the Domain Wizard, then starts each profile stage before invoking `install.sh`. The Domain Wizard is therefore inside the recorded run boundary.
2. **Direct CLI path.** `install.sh --run` and `install.sh --run --stage NAME` create standalone journal runs. A child invoked by profile orchestration must pass `assert-running RUN_ID STAGE_ID` before executing the module. Legacy direct `--run` stage semantics are retained; it does not silently become the Extended+ profile.
3. **Outcome mapping.** Optional skip, uncertain failure and manual hand-off are distinguished. An uncertain optional failure stops rather than being treated as a harmless optional skip. Mutating failures without proof of no-change/rollback are conservatively recorded as UNKNOWN.
4. **Extended+ linkage.** `modules/12-routing-protection.sh` creates its specialized Extended+ journal and links its run ID/path to the active outer `routing-protection` stage before setting `stage_mutation_started` and before routing preparation. Host Binding is represented in the specialized journal before the Panel apply; its capture and recovery backup references are retained for review.
5. **No automatic resume.** The Installer Journal records stage/run lifecycle and child journal references. Reconciliation records evidence and closes a run; it does not retry or resume stages.
6. **Regression status.** Exact source baseline `84553014f38de0e95cda37fbab17a81a0aff3411` passed both primary GitHub Actions jobs in run #9597. This establishes L3 CI only.

## Open finding

### IJ-01 — Outer owner identity does not prove child-process termination

**Priority:** P2 — recovery hardening / explicit operational limitation  
**Status:** OPEN for disposable-host acceptance; not a demonstrated production failure.

The outer Installer Journal records the long-lived profile Bash process as its owner (PID, process start ticks and boot ID). The profile orchestrator invokes `install.sh` and modules as child processes. If the recorded parent is killed while a child survives, the outer journal can report the owner as DEAD even though a child may still be executing.

The architecture document explicitly acknowledges that the journal cannot see child processes that outlive their owner and places the burden on operator evidence. The linked Extended+ journal has its own owner identity, but the outer journal's generic reconciliation path does not inspect that child journal or prove that every descendant has stopped.

**Impact:** A careful operator can recover safely by inspecting the process tree, child journals and live effects before reconciliation. However, the current CLI's evidence-note mechanism is an operator assertion, not machine-verified child termination. The outer journal must not be described as proving that all child work has stopped.

**Required acceptance / possible remediation:**
- Add a disposable fixture where the profile owner is killed while a child stage remains alive.
- Verify that the outer status becomes RECOVERY_REQUIRED and that the recovery instructions explicitly require checking descendant/worker processes and linked child journals.
- Evaluate a minimal process-identity hand-off (child PID + start ticks + boot ID, or an equivalent supervised process-group identity) if the runtime fixture demonstrates that a child can continue after parent death.
- Do not let a generic process-group check accidentally include unrelated installer processes or treat PID reuse as a live worker.
- Reconcile only after the child/worker termination and effects are independently established.
- Preserve the current no-auto-resume rule.

## Non-findings

- No evidence was found in this review that the Extended+ journal is being replaced by the generic journal.
- No evidence was found that profile orchestration omits the Domain Wizard from the outer run.
- No evidence was found that direct `install.sh --run` is silently changed into the Extended+ profile.
- The existing process-lifetime limitation is already documented; IJ-01 is tracked because its operational recovery evidence needs an explicit test and possibly stronger enforcement, not because the implementation hid the limitation.

## Next action

Keep the primary MUP track moving. On a disposable Ubuntu 24.04 host, execute the installer journal crash/recovery matrix including parent/child interruption. If IJ-01 is reproducible, implement only the minimal worker-identity/recovery-diagnostic change and add the fixture before moving on to full Extended+ traffic acceptance.

Do not run SIGKILL/fault injection on the production VPS.

## Follow-up — IJ-01 bounded hardening package (2027-01-01)

The bounded hardening package is implemented in code/test commit `8c99e769d00f6adf050b2eee83e9d1ff16e48bfa`:

- Added a parent-SIGKILL/child-survives fixture to the Installer Journal CLI tests.
- Required the explicit `--confirm-workers-stopped` option before CLI reconciliation.
- Added recovery diagnostics instructing the operator to inspect descendant/worker processes and every linked child journal before acknowledging.
- Kept the generic journal core API and automatic resume behavior unchanged.
- GitHub Actions run [#9602](https://github.com/brusvv/server-deployment/actions/runs/53176047290): Fast/static PASS and Integration/filesystem PASS.

The flag is an explicit operator attestation. It does **not** make descendant tracking machine-verifiable and does not close IJ-01 by itself. IJ-01 remains OPEN pending disposable Ubuntu 24.04 acceptance and a decision, based on runtime evidence, whether worker-identity hand-off is necessary. No production fault injection is permitted.

## Follow-up — registered stage-worker identity (2027-01-02)

The direct-stage worker tracking hardening is implemented in commit
`23ecfda8f714efd780d4f41d9c776ecc05122627`:

- Added `register_worker` / `unregister_worker` to the generic Installer Journal.
  Each registered process is identified by PID, process start ticks and boot ID.
- The child stage wrapper registers its own process identity before `exec`-ing
  the module. If the outer profile owner has already died, registration fails
  and the module is not started.
- `status` exposes ALIVE / DEAD / UNVERIFIABLE state for registered workers.
  Stage/run completion refuses while worker records remain; reconciliation
  refuses while a registered worker is alive or unverifiable.
- Existing schema-v1 records without worker fields remain readable as empty
  worker lists. Specialized journals and their transaction semantics are unchanged.
- Added lifecycle, CLI and direct-installer regressions, including the case
  where the profile owner dies while a registered stage worker survives.

GitHub Actions run [#9637](https://github.com/brusvv/server-deployment/actions/runs/53310229714)
for exact HEAD `23ecfda8f714efd780d4f41d9c776ecc05122627`: Fast/static PASS;
Integration/filesystem PASS.

**IJ-01 remains OPEN but narrowed.** The journal now machine-checks the direct
module worker demonstrated by the fixture. It does not claim to track every
grandchild, daemon or process spawned by a module. The explicit
`--confirm-workers-stopped` acknowledgement remains necessary for those
unregistered descendants and linked child journals. Disposable Ubuntu 24.04
runtime acceptance is still NOT_RUN; do not perform fault injection on the
production VPS.

## Follow-up — Ubuntu 24.04 real profile-owner crash acceptance (2027-01-02)

Runtime evidence is now available from GitHub-hosted **Ubuntu 24.04**:

- The test runs the real `installer/main.sh` profile menu using an isolated
  Cascade Entry profile fixture and the real `install.sh --run --stage`
  stage wrapper. External modules are inert fixture scripts; no Panel, Docker,
  firewall, systemd service or production configuration is touched.
- The system stage worker registers its PID, process start ticks and boot ID
  before the module begins.
- The test sends SIGKILL to the actual outer `installer/main.sh` owner while
  the stage worker remains alive.
- Read-only journal status reports `RECOVERY_REQUIRED` and the registered
  worker as `ALIVE`.
- Reconciliation is rejected even when the explicit
  `--confirm-workers-stopped` flag is supplied.
- After the fixture worker and stage runner are stopped, the worker is observed
  as `DEAD`; evidence-gated reconciliation succeeds and closes the run as
  `FAILED`. No stage is automatically resumed.

Test: `tests/installer-stage-worker-runtime.py`.

GitHub Actions run [#9653](https://github.com/brusvv/server-deployment/actions/runs/53315724138)
for exact HEAD `3920c745604be7fa09610c4dad8abc2b046a71e4`: Fast/static PASS,
Integration/filesystem PASS, and Ubuntu 24.04 worker crash acceptance PASS.

**IJ-01 status: PARTIALLY MITIGATED; direct stage-worker crash acceptance PASS.**
The registered direct module worker is machine-checked. The journal does not
claim to discover every descendant, detached daemon or process independently
spawned by a module; explicit operator evidence for those unregistered
processes and linked child journals remains required.

This is process-lifecycle acceptance, not full Standard/Extended/Extended+
deployment acceptance. Real Remnawave API, Docker/Node, firewall, Xray traffic,
systemd reboot persistence and production runtime acceptance remain NOT_RUN.
No production VPS fault injection was performed.
