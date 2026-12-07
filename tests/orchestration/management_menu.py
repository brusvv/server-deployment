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
        if inputs.startswith(b"10"):
            if language == "en":
                assert "Full route diagnostics (read-only)" in plain, plain
                assert "Quick route checks" in plain, plain
                assert "Configure read-only Route Inspector API token" in plain, plain
            else:
                assert "Быстрые проверки маршрута" in plain, plain
                assert "Подробный отчёт по маршруту (только чтение)" in plain, plain
            assert "[1/2/3/4/0]" in plain, plain
        if inputs.startswith(b"4"):
            migration = "Migrate Remnawave users (API, Dry-run / Apply)" if language == "en" else "Перенос пользователей Remnawave (API, Dry-run / Apply)"
            audit = "Audit related Remnawave data" if language == "en" else "Аудит связанных данных Remnawave"
            assert migration in plain and audit in plain, plain
        if inputs.startswith(b"5"):
            routing_expected = "Routing & Protection" if language == "en" else "Маршрутизация и защита"
            assert routing_expected in plain, plain
            domain_sources = "Domain Sources & Whitelist" if language == "en" else "Источники доменов и Whitelist"
            client_subscriptions = "Client Subscriptions & Templates" if language == "en" else "Клиентские подписки и шаблоны"
            server_protection = "Server Protection" if language == "en" else "Защита сервера"
            source_updates = "Source Auto-Update" if language == "en" else "Автообновление источников"
            assert all(label in plain for label in (domain_sources, client_subscriptions, server_protection, source_updates)), plain
        if inputs.startswith(b"5\n3"):
            domain_sources = "Domain Sources & Whitelist" if language == "en" else "Источники доменов и Whitelist"
            assert domain_sources in plain, plain
            show_sources = "Show active Whitelist domain sources" if language == "en" else "Просмотреть активные источники доменов Whitelist"
            edit_sources = "Edit Whitelist domain sources (editor)" if language == "en" else "Изменить источники доменов Whitelist (редактор)"
            assert show_sources in plain and edit_sources in plain, plain
        if inputs.startswith(b"5\n4"):
            client_subscriptions = "Client Subscriptions & Templates" if language == "en" else "Клиентские подписки и шаблоны"
            assert client_subscriptions in plain, plain
            assert ("Inspect Response Rules (read-only)" if language == "en" else "Посмотреть Response Rules (только чтение)") in plain, plain

def run():
    run_management_menu("en", b"4\n0\n0\n")
    run_management_menu("ru", b"4\n0\n0\n")
    run_management_menu("en")
    run_management_menu("ru")
    run_management_menu("en", b"10\n0\n0\n")
    run_management_menu("en", b"10\n2\n0\n0\n0\n")
    run_management_menu("ru", b"10\n2\n0\n0\n0\n")
    run_management_menu("en", b"5\n0\n0\n")
    run_management_menu("ru", b"5\n0\n0\n")
    run_management_menu("en", b"5\n3\n0\n0\n0\n")
    run_management_menu("ru", b"5\n3\n0\n0\n0\n")
    run_management_menu("en", b"5\n4\n0\n0\n0\n")
    run_management_menu("ru", b"5\n4\n0\n0\n0\n")
    print("Installer management menu tests passed.")


if __name__ == "__main__":
    run()
