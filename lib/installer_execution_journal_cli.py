#!/usr/bin/env python3
"""Small, fail-closed CLI for the universal installer execution journal."""
from __future__ import annotations
import argparse, json, shlex, sys
from installer_execution_journal import (
    JournalError, begin_run, finish_run, finish_stage, link_operation, reconcile,
    register_worker, start_stage, status, unregister_worker,
)

def _stage(value):
    parts = value.split(":")
    if len(parts) != 3 or parts[1] not in {"0", "1"} or parts[2] not in {"0", "1"}:
        raise argparse.ArgumentTypeError("stage must be ID:MUTATING:OPTIONAL (0 or 1)")
    return {"id": parts[0], "mutating": parts[1] == "1", "optional": parts[2] == "1"}

def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    begin = commands.add_parser("begin")
    begin.add_argument("--profile", required=True); begin.add_argument("--entrypoint", required=True)
    begin.add_argument("--owner-pid", required=True, type=int); begin.add_argument("--source-revision")
    begin.add_argument("--stage", action="append", required=True, type=_stage)
    start = commands.add_parser("start"); start.add_argument("run_id"); start.add_argument("stage_id")
    worker_start = commands.add_parser("worker-start")
    worker_start.add_argument("run_id"); worker_start.add_argument("stage_id")
    worker_start.add_argument("--pid", required=True, type=int)
    worker_finish = commands.add_parser("worker-finish")
    worker_finish.add_argument("run_id"); worker_finish.add_argument("stage_id")
    worker_finish.add_argument("--pid", required=True, type=int)
    check = commands.add_parser("assert-running"); check.add_argument("run_id"); check.add_argument("stage_id")
    finish = commands.add_parser("finish"); finish.add_argument("run_id"); finish.add_argument("stage_id")
    finish.add_argument("--outcome", required=True); finish.add_argument("--exit-code", required=True, type=int)
    finish.add_argument("--effect-state", required=True); finish.add_argument("--detail")
    close = commands.add_parser("finish-run"); close.add_argument("run_id"); close.add_argument("--cancelled", action="store_true")
    state = commands.add_parser("status"); state.add_argument("run_id", nargs="?")
    link = commands.add_parser("link"); link.add_argument("run_id"); link.add_argument("stage_id")
    link.add_argument("--kind", required=True); link.add_argument("--operation-id", required=True); link.add_argument("--journal-ref", required=True)
    recovery = commands.add_parser("reconcile")
    recovery.add_argument("run_id")
    recovery.add_argument("--decision", action="append", default=[])
    recovery.add_argument("--evidence-note", required=True)
    recovery.add_argument("--confirm-workers-stopped", action="store_true", help="confirm descendant workers stopped and linked child journals inspected")
    return root

def _uncertain_stages(record):
    uncertain = []
    for stage in record.get("stages", []):
        if stage.get("reconciled"):
            continue
        state = stage.get("status")
        effect = stage.get("effect_state")
        if (state in {"UNKNOWN", "RECOVERY_REQUIRED"}
                or effect in {"PARTIAL", "UNKNOWN"}
                or (state == "FAILED" and effect not in {"NO_CHANGE", "ROLLED_BACK"})):
            uncertain.append(stage.get("id", "<unknown>"))
    return uncertain


def _begin_failure_diagnostics(exc):
    """Print safe recovery guidance without dumping journal records or notes."""
    try:
        snapshot = status()
    except (JournalError, OSError, ValueError):
        return False

    invalid = snapshot.get("invalid", [])
    if invalid:
        print(
            "installer journal: automatic continuation is blocked because one or more "
            "journal records are unreadable. Preserve the journal files for manual "
            "diagnostics; do not delete or move damaged records automatically.",
            file=sys.stderr,
        )
        print(
            "For a safe inventory, run: python3 lib/installer_execution_journal_cli.py status",
            file=sys.stderr,
        )
        return True

    candidates = [
        item for item in snapshot.get("runs", [])
        if item.get("status") in {"IN_PROGRESS", "RECOVERY_REQUIRED"}
    ]
    if not candidates:
        return False

    record = candidates[0]
    run_id = record.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return False
    status_command = (
        "python3 lib/installer_execution_journal_cli.py status " + shlex.quote(run_id)
    )
    owner_state = record.get("owner_state")
    owner_pid = record.get("owner", {}).get("pid")

    if record.get("status") == "IN_PROGRESS" and owner_state == "ALIVE":
        print(
            f"installer journal: run {run_id} is still owned by a live installer "
            f"process (PID {owner_pid}). Check the owner state before proceeding.",
            file=sys.stderr,
        )
        print(f"Inspect run state: {status_command}", file=sys.stderr)
        print(
            "Do not start a parallel mutating installer operation; wait for the live "
            "owner to finish or investigate that process first.",
            file=sys.stderr,
        )
        return True

    if record.get("status") == "RECOVERY_REQUIRED":
        print(f"installer journal: run {run_id} requires operator reconciliation.", file=sys.stderr)
        print(f"Inspect run state: {status_command}", file=sys.stderr)
        print(
            "Before reconciliation, inspect descendant/worker processes from the interrupted stage "
            "and every linked child journal; stop or contain survivors and verify their effects.",
            file=sys.stderr,
        )
        uncertain = _uncertain_stages(record)
        if uncertain:
            decisions = " ".join(
                "--decision " + shlex.quote(f"{stage_id}:EFFECT_STATE")
                for stage_id in uncertain
            )
            print(
                "Reconcile after verifying each uncertain stage (replace EFFECT_STATE "
                "with NO_CHANGE, APPLIED or ROLLED_BACK):",
                file=sys.stderr,
            )
            print(
                "python3 lib/installer_execution_journal_cli.py reconcile "
                + shlex.quote(run_id) + " " + decisions
                + ' --confirm-workers-stopped --evidence-note "verified effects on host"',
                file=sys.stderr,
            )
            print(
                "Supply exactly one --decision for every uncertain stage; incomplete "
                "or extra decisions are rejected.",
                file=sys.stderr,
            )
        else:
            print(
                "No uncertain stages need a --decision. After checking the host, run:",
                file=sys.stderr,
            )
            print(
                "python3 lib/installer_execution_journal_cli.py reconcile "
                + shlex.quote(run_id)
                + ' --confirm-workers-stopped --evidence-note "verified owner and workers stopped; child journals inspected"',
                file=sys.stderr,
            )
        if owner_state == "UNVERIFIABLE":
            print(
                "Warning: the owner process state is not verifiable. Do not reconcile "
                "while it may still be running; establish that it has stopped first.",
                file=sys.stderr,
            )
        print(
            "Reconciliation only records evidence and closes the journal run. It does "
            "not retry, resume, or apply any installer changes.",
            file=sys.stderr,
        )
        return True

    return False


def main():
    args = parser().parse_args()
    try:
        if args.command == "begin":
            print(begin_run(args.profile, args.stage, args.entrypoint, args.owner_pid, args.source_revision)); return 0
        if args.command == "start": start_stage(args.run_id, args.stage_id); return 0
        if args.command == "worker-start":
            register_worker(args.run_id, args.stage_id, args.pid); return 0
        if args.command == "worker-finish":
            unregister_worker(args.run_id, args.stage_id, args.pid); return 0
        if args.command == "assert-running":
            record = status(args.run_id)
            if record["status"] != "IN_PROGRESS" or record["owner_state"] != "ALIVE":
                raise JournalError("external installer run is not active with a verifiable live owner")
            if not any(stage["id"] == args.stage_id and stage["status"] == "RUNNING"
                       for stage in record["stages"]):
                raise JournalError("external installer stage is not RUNNING")
            return 0
        if args.command == "finish":
            finish_stage(args.run_id, args.stage_id, args.outcome, args.exit_code, args.effect_state, args.detail); return 0
        if args.command == "finish-run":
            record = finish_run(args.run_id, cancelled=args.cancelled); print(record["status"])
            return 3 if record["status"] == "RECOVERY_REQUIRED" else (1 if record["status"] == "FAILED" else 0)
        if args.command == "status": print(json.dumps(status(args.run_id), sort_keys=True)); return 0
        if args.command == "link":
            link_operation(args.run_id, args.stage_id, args.kind, args.operation_id, args.journal_ref); return 0
        if args.command == "reconcile":
            if not args.confirm_workers_stopped:
                raise JournalError("reconciliation requires explicit --confirm-workers-stopped after checking descendant workers and linked child journals")
            decisions = []
            for item in args.decision:
                parts = item.split(":")
                if len(parts) != 2:
                    raise ValueError("decision must be STAGE_ID:EFFECT_STATE")
                decisions.append({"stage_id": parts[0], "effect_state": parts[1]})
            record = reconcile(args.run_id, decisions, args.evidence_note)
            print(record["status"])
            return 0
    except (JournalError, OSError, ValueError) as exc:
        handled = args.command == "begin" and _begin_failure_diagnostics(exc)
        if not handled:
            print(f"installer journal: {exc}", file=sys.stderr)
        return 2
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
