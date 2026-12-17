#!/usr/bin/env python3
"""Apply a narrow, fail-closed eGamesAPI Panel+local-Exit compatibility patch.

The patch only relaxes SR_SAME_BOX when the selected host already resolves to a
registered, connected Node with a readable active profile. It never provisions
a Node or changes Panel objects, firewall rules, or Xray profiles.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def _operator_text(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


ORIGINAL = r'''    if [ -n "$panel_ip" ] && { [ "$host" = "$panel_ip" ] || [ "$host_ip" = "$panel_ip" ]; }; then
        echo -e "${COLOR_RED}${LANG[SR_SAME_BOX]}${COLOR_RESET}"
        return 1
    fi'''

PATCHED = r'''    if [ -n "$panel_ip" ] && { [ "$host" = "$panel_ip" ] || [ "$host_ip" = "$panel_ip" ]; }; then
        # Permit Panel + Exit co-location only for an existing, connected Node.
        # Never let an unknown host fall through to the remote-node installer.
        if ! sr_find_node_by_host "$host" \
           || [ "$SR_NODE_CONNECTED" != "true" ] \
           || [ -z "$SR_NODE_UUID" ] \
           || [ -z "$SR_NODE_PROFILE" ]; then
            echo -e "${COLOR_RED}${LANG[SR_SAME_BOX]}${COLOR_RESET}"
            return 1
        fi
        echo -e "${COLOR_GREEN}[ ✓ ]${COLOR_RESET} Reusing the existing connected local Node."
    fi'''

def backup_path(target: Path) -> Path:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = target.with_name(target.name + f".before-server-deployment.{stamp}")
    suffix = 1
    while candidate.exists():
        candidate = target.with_name(
            target.name + f".before-server-deployment.{stamp}.{suffix}"
        )
        suffix += 1
    return candidate

def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text(
        "Apply a narrow, fail-closed eGamesAPI Panel + local-Exit compatibility patch.",
        "Применить узкий fail-closed патч совместимости Panel + local-Exit для eGamesAPI.",
    ))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help=_operator_text(
        "check patch context only (read-only)", "проверить контекст патча без изменений"
    ))
    action.add_argument("--apply", action="store_true", help=_operator_text(
        "apply after typed confirmation", "применить после подтверждения вводом"
    ))
    parser.add_argument("module", type=Path, help=_operator_text(
        "absolute path to eGamesAPI server_routing.sh",
        "абсолютный путь к server_routing.sh eGamesAPI",
    ))
    args = parser.parse_args()

    target = args.module
    if not target.is_absolute():
        parser.error(_operator_text("module path must be absolute",
                                    "путь к module должен быть абсолютным"))
    if target.is_symlink() or not target.is_file():
        print(f"{_operator_text('ERROR: refusing missing file or symlink', 'ОШИБКА: файл отсутствует или является symlink')}: {target}", file=sys.stderr)
        return 2

    try:
        original_text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"{_operator_text('ERROR: cannot read module', 'ОШИБКА: не удалось прочитать модуль')}: {exc}", file=sys.stderr)
        return 2

    if original_text.count(PATCHED) == 1:
        print(f"{_operator_text('OK: compatibility patch is already present', 'ГОТОВО: патч совместимости уже установлен')}: {target}")
        return 0
    if PATCHED in original_text:
        print(_operator_text("ERROR: patched context appears more than once; refusing ambiguity.", "ОШИБКА: изменённый контекст встречается несколько раз; неоднозначный патч запрещён."), file=sys.stderr)
        return 2
    count = original_text.count(ORIGINAL)
    if count != 1:
        print(
            f"{_operator_text('ERROR: expected exactly one known SR_SAME_BOX block, found', 'ОШИБКА: ожидался ровно один известный блок SR_SAME_BOX, найдено')} {count}. "
            + _operator_text("The installed eGamesAPI module differs; no changes made.", "Установленный модуль eGamesAPI отличается от ожидаемого; изменения не внесены."),
            file=sys.stderr,
        )
        return 2

    print(_operator_text("OK: exact eGamesAPI same-box guard found.", "ГОТОВО: найден точный same-box guard eGamesAPI."))
    print(_operator_text("The proposed exception requires a matching registered Node, active profile, and connected state.", "Исключение разрешено только для совпадающего зарегистрированного Node с активным профилем и подключённым состоянием."))
    if args.check:
        print(_operator_text("CHECK ONLY: no file or backup was changed.", "ТОЛЬКО ПРОВЕРКА: файлы и резервные копии не изменялись."))
        return 0

    print(f"{_operator_text('Target', 'Целевой файл')}: {target}")
    try:
        answer = input(_operator_text("Type APPLY to create a backup and patch this module: ", "Введите APPLY, чтобы создать резервную копию и изменить модуль: "))
    except EOFError:
        answer = ""
    if answer != "APPLY":
        print(_operator_text("Cancelled; no changes made.", "Отменено; изменения не внесены."))
        return 0

    new_text = original_text.replace(ORIGINAL, PATCHED, 1)
    st = target.stat()
    temp_name = None
    backup = backup_path(target)
    try:
        shutil.copy2(target, backup)
        fd, temp_name = tempfile.mkstemp(prefix=target.name + ".tmp.", dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(new_text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, st.st_mode & 0o7777)
        try:
            os.chown(temp_name, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        syntax = subprocess.run(
            ["bash", "-n", temp_name],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if syntax.returncode != 0:
            raise RuntimeError("patched module failed bash -n: " + syntax.stderr.strip())
        os.replace(temp_name, target)
        temp_name = None
        print(f"{_operator_text('APPLIED', 'ПРИМЕНЕНО')}: {target}")
        print(f"{_operator_text('BACKUP', 'РЕЗЕРВНАЯ КОПИЯ')}: {backup}")
        print(_operator_text("No Node, profile, inbound, firewall, or service was changed.", "Node, профиль, inbound, firewall и службы не изменялись."))
        return 0
    except Exception as exc:  # keep the original module untouched on pre-replace failures
        print(f"{_operator_text('ERROR: patch failed', 'ОШИБКА: не удалось применить патч')}: {exc}", file=sys.stderr)
        print(_operator_text("The original module was not replaced.", "Исходный модуль не заменён."), file=sys.stderr)
        if backup.exists():
            print(f"{_operator_text('Backup retained', 'Резервная копия сохранена')}: {backup}", file=sys.stderr)
        return 1
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass

if __name__ == "__main__":
    raise SystemExit(main())
