#!/usr/bin/env python3
"""TTY-gated command line entrypoint for Xray Host binding."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

_LIB = Path(__file__).resolve().parents[2]
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api
from routing.whitelist import host_binding
from routing.whitelist.api import WhitelistAPIError, WhitelistApplyCancelled


def _text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=_text(
            "Preview or apply the Remnawave Xray Subscription Template -> Host binding.",
            "Предпросмотр и применение привязки Remnawave Xray Subscription Template к Host.",
        )
    )
    parser.add_argument("action", choices=("preview", "apply", "rollback"))
    parser.add_argument("--config-profile-uuid")
    parser.add_argument("--state-file", default=str(remnawave_api.DEFAULT_STATE_FILE))
    parser.add_argument("--selectors-file", default=str(host_binding.whitelist_api.DEFAULT_SELECTORS_FILE))
    parser.add_argument("--backup-dir", default=str(host_binding.whitelist_api.DEFAULT_BACKUP_DIR))
    parser.add_argument("--backup")
    args = parser.parse_args(argv)
    try:
        if args.action == "rollback":
            if not args.backup:
                raise WhitelistAPIError("--backup is required for Xray Host binding rollback")
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise WhitelistApplyCancelled("Xray Host binding rollback requires an interactive TTY")
            document = host_binding._load_recovery_backup(args.backup)
            summary = {
                "mode": "XRAY_HOST_BINDING_ROLLBACK_PREVIEW",
                "backup": args.backup,
                "plan_sha256": document["plan_sha256"],
                "template": {
                    "uuid": document["template"]["uuid"],
                    "name": document["template"]["name"],
                },
                "host": {
                    "uuid": document["host"]["uuid"],
                    "before": document["host"]["before"],
                    "after": document["host"]["after"],
                },
                "panel_changed": False,
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            answer = input(_text("Type ROLLBACK to restore the saved before-images: ", "Введи ROLLBACK для восстановления сохранённых исходных значений: ")).strip()
            result = host_binding.rollback(
                args.backup,
                confirmed=(answer == "ROLLBACK"),
                state_file=args.state_file,
            )
        elif args.action == "preview":
            if not args.config_profile_uuid:
                raise WhitelistAPIError("--config-profile-uuid is required for Xray Host binding preview")
            result = host_binding.preview(
                args.config_profile_uuid,
                state_file=args.state_file,
                selectors_file=args.selectors_file,
            )
        else:
            if not args.config_profile_uuid:
                raise WhitelistAPIError("--config-profile-uuid is required for Xray Host binding apply")
            plan = host_binding.preview(
                args.config_profile_uuid,
                state_file=args.state_file,
                selectors_file=args.selectors_file,
            )
            if plan.get("status") == "NOT_REQUIRED":
                result = {
                    "mode": "XRAY_HOST_BINDING_NOT_REQUIRED",
                    "applied": False,
                    "plan_sha256": plan["plan_sha256"],
                    "reason": "A static outbound already provides the selected proxy tag.",
                    "panel_changed": False,
                }
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                raise WhitelistApplyCancelled("Xray Host binding apply requires an interactive TTY")
            print(_text(
                "Review the exact Xray Host binding plan below. No Panel changes have been made yet.",
                "Проверь точный план привязки Xray Host ниже. Изменения в Panel ещё не вносились.",
            ))
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            print(_text(
                "A private before-image backup, stale-state checks, PATCH read-back and compensating rollback will run.",
                "Будут созданы закрытые резервные копии, проверено отсутствие устаревших изменений, выполнен PATCH с read-back и компенсирующий rollback.",
            ))
            answer = input(_text("Type APPLY to continue: ", "Введи APPLY для продолжения: ")).strip()
            result = host_binding.apply(
                args.config_profile_uuid,
                confirmed=(answer == "APPLY"),
                expected_plan_sha256=plan["plan_sha256"],
                state_file=args.state_file,
                selectors_file=args.selectors_file,
                backup_dir=args.backup_dir,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (WhitelistAPIError, WhitelistApplyCancelled, remnawave_api.RemnawaveAPIError) as exc:
        print(f"{_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(_text("INFO: operation cancelled; no changes were requested.", "ИНФО: операция отменена; изменения не запрашивались."), file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
