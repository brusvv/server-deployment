#!/usr/bin/env python3
"""TTY-gated command line entrypoint for Xray Host binding."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys

_LIB = Path(__file__).resolve().parents[2]
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

import remnawave_api
from routing.whitelist import host_binding
from routing.whitelist.api import WhitelistAPIError, WhitelistApplyCancelled


def _text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def _write_result(path: str | None, outcome: str, *, backup: str | None = None,
                  plan_sha256: str | None = None) -> None:
    """Write a fail-closed, secret-free apply outcome to a private caller-owned file."""
    if path is None:
        return
    if outcome not in {"APPLIED", "NO_CHANGE", "CANCELLED", "ROLLED_BACK", "PARTIAL", "UNKNOWN"}:
        raise WhitelistAPIError("invalid Host binding result outcome")
    flags = (os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise WhitelistAPIError(f"cannot safely open Host binding result file: {exc}") from exc
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise WhitelistAPIError("Host binding result file must be a private single-link regular file")
        lines = [f"outcome={outcome}"]
        if backup:
            if (not Path(backup).is_absolute() or len(backup) > 1024
                    or any(ch in backup for ch in "\r\n\x00")):
                raise WhitelistAPIError("invalid Host binding backup reference")
            lines.append(f"backup={backup}")
        if plan_sha256:
            if len(plan_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in plan_sha256):
                raise WhitelistAPIError("invalid Host binding plan fingerprint")
            lines.append(f"plan_sha256={plan_sha256}")
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise WhitelistAPIError("short write to Host binding result file")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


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
    parser.add_argument("--result-file", help="apply only: private machine-readable outcome for the installer journal")
    args = parser.parse_args(argv)
    result_file = args.result_file if args.action == "apply" else None
    apply_started = False
    plan_sha256 = None
    try:
        if result_file:
            _write_result(result_file, "NO_CHANGE")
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
                _write_result(result_file, "NO_CHANGE", plan_sha256=plan["plan_sha256"])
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
            if answer != "APPLY":
                _write_result(result_file, "CANCELLED", plan_sha256=plan["plan_sha256"])
                raise WhitelistApplyCancelled("Xray Host binding apply was declined; no Panel writes were requested")
            apply_started = True
            plan_sha256 = plan["plan_sha256"]
            _write_result(result_file, "UNKNOWN", plan_sha256=plan_sha256)
            def record_recovery_backup(backup_path: str) -> None:
                _write_result(
                    result_file, "UNKNOWN", backup=backup_path,
                    plan_sha256=plan["plan_sha256"],
                )

            result = host_binding.apply(
                args.config_profile_uuid,
                confirmed=True,
                expected_plan_sha256=plan["plan_sha256"],
                state_file=args.state_file,
                selectors_file=args.selectors_file,
                backup_dir=args.backup_dir,
                result_callback=record_recovery_backup if result_file else None,
            )
            _write_result(
                result_file, "APPLIED" if result.get("applied") else "NO_CHANGE",
                backup=result.get("backup"), plan_sha256=plan["plan_sha256"],
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (WhitelistAPIError, WhitelistApplyCancelled, remnawave_api.RemnawaveAPIError) as exc:
        if result_file:
            if apply_started:
                outcome = getattr(exc, "effect_state", "UNKNOWN")
                if outcome not in {"NO_CHANGE", "ROLLED_BACK", "PARTIAL", "UNKNOWN"}:
                    outcome = "UNKNOWN"
                _write_result(result_file, outcome, backup=getattr(exc, "backup_path", None),
                              plan_sha256=plan_sha256)
            elif isinstance(exc, WhitelistApplyCancelled):
                _write_result(result_file, "CANCELLED", plan_sha256=plan_sha256)
            else:
                _write_result(result_file, "NO_CHANGE", plan_sha256=plan_sha256)
        print(f"{_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if result_file:
            _write_result(result_file, "UNKNOWN" if apply_started else "CANCELLED",
                          plan_sha256=plan_sha256)
        print(_text("INFO: operation interrupted; inspect Host Binding state before retrying.",
                    "ИНФО: операция прервана; перед повтором проверь состояние Host Binding."), file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
