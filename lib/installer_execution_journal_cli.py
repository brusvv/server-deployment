#!/usr/bin/env python3
"""Small, fail-closed CLI for the universal installer execution journal."""
from __future__ import annotations
import argparse, json, sys
from installer_execution_journal import JournalError, begin_run, finish_run, finish_stage, link_operation, reconcile, start_stage, status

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
    recovery.add_argument("--decision", action="append", required=True)
    recovery.add_argument("--evidence-note", required=True)
    return root

def main():
    args = parser().parse_args()
    try:
        if args.command == "begin":
            print(begin_run(args.profile, args.stage, args.entrypoint, args.owner_pid, args.source_revision)); return 0
        if args.command == "start": start_stage(args.run_id, args.stage_id); return 0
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
        print(f"installer journal: {exc}", file=sys.stderr); return 2
    return 2

if __name__ == "__main__":
    raise SystemExit(main())
