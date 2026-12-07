#!/usr/bin/env python3
"""Shared paths and imports for installer orchestration tests."""
from __future__ import annotations

import os
import pathlib
import re
import pty
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]

def run_management_menu(language: str = "en", inputs: bytes = b"0\n"):
    with tempfile.TemporaryDirectory(prefix="management-menu-test-") as tmp:
        fixture = pathlib.Path(tmp)
        for directory in ("installer/lang", "lib", "config", "modules", "checks"):
            (fixture / directory).mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "installer" / "manage.sh", fixture / "installer" / "manage.sh")
        shutil.copy(ROOT / "installer" / "menu.sh", fixture / "installer" / "menu.sh")
        shutil.copy(ROOT / "installer" / "lang" / "en.sh", fixture / "installer" / "lang" / "en.sh")
        shutil.copy(ROOT / "installer" / "lang" / "ru.sh", fixture / "installer" / "lang" / "ru.sh")
        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "lib" / "config.sh", fixture / "lib" / "config.sh")
        (fixture / "config" / "ports.env").write_text('SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8")
        (fixture / "config" / "services.env").write_text(f'BACKUP_DIR="{fixture / "backups"}"\n', encoding="utf-8")
        env = os.environ.copy()
        env["SD_LANGUAGE"] = language
        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() != 0:
                os.execvpe("sudo", ["sudo", "-n", "env", f"SD_LANGUAGE={language}", "bash", str(fixture / "installer" / "manage.sh")], env)
            os.execvpe("bash", ["bash", str(fixture / "installer" / "manage.sh")], env)
        os.write(fd, inputs)
        output = bytearray()
        status = None
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                readable, _, _ = select.select([fd], [], [], 0.1)
                if not readable:
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                output.extend(chunk)
            except OSError:
                break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
        else:
            os.kill(pid, 9)
            raise AssertionError("management menu timed out")
        try:
            waited, final_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = final_status
            elif waited == 0:
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        rendered = bytes(output).decode(errors="replace")
        assert status is not None and os.waitstatus_to_exitcode(status) == 0, rendered
        expected = "SERVER MANAGEMENT" if language == "en" else "УПРАВЛЕНИЕ СЕРВЕРОМ"
        assert expected in rendered, rendered
        plain = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
        if inputs.startswith(b"8"):
            if language == "en":
                assert "Full route diagnostics (read-only)" in plain, plain
                assert "Quick route checks" in plain, plain
                assert "Configure read-only Route Inspector API token" in plain, plain
            else:
                assert "Быстрые проверки маршрута" in plain, plain
                assert "Подробный отчёт по маршруту (только чтение)" in plain, plain
            assert "[1/2/3/4/0]" in plain, plain
        if inputs.startswith(b"10"):
            routing_expected = "Routing & Protection" if language == "en" else "Маршрутизация и защита"
            assert routing_expected in plain, plain
            show_sources = "Show active Whitelist domain sources" if language == "en" else "Просмотреть активные источники доменов Whitelist"
            edit_sources = "Edit Whitelist domain sources (editor)" if language == "en" else "Изменить источники доменов Whitelist (редактор)"
            assert show_sources in plain and edit_sources in plain, plain
            auto_labels = (
                ("Source auto-update status", "Enable weekly source auto-update", "Enable daily source auto-update",
                 "Disable source auto-update", "Check and prepare source updates now",
                 "Show latest source update report", "Approve large pending source update",
                 "Roll back the latest local source update")
                if language == "en" else
                ("Состояние автообновления источников", "Включить еженедельное автообновление",
                 "Включить ежедневное автообновление", "Выключить автообновление источников",
                 "Проверить и подготовить обновления сейчас", "Показать последний отчёт обновления",
                 "Подтвердить крупное ожидающее обновление", "Откатить последнее локальное обновление источников")
            )
            assert all(label in plain for label in auto_labels), plain
            one_title = "Create a backup" if language == "en" else "Создать резервную копию"
            two_title = routing_expected
            one_line = next(line for line in plain.splitlines() if one_title in line)
            two_line = next(line for line in plain.splitlines() if two_title in line)
            assert one_line.index(one_title) == two_line.index(two_title), (one_line, two_line)

def run():
    run_management_menu("en")
    run_management_menu("ru")
    run_management_menu("en", b"8\n0\n0\n")
    run_management_menu("en", b"8\n2\n0\n0\n0\n")
    run_management_menu("ru", b"8\n2\n0\n0\n0\n")
    run_management_menu("en", b"10\n0\n0\n")
    run_management_menu("ru", b"10\n0\n0\n")
    print("Installer management menu tests passed.")


if __name__ == "__main__":
    run()
