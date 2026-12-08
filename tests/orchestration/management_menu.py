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
        top_labels = (
            ["Backups", "Diagnostics & Audit", "Routing & Protection", "Data Transfer & Migration",
             "Shared Remnawave API credentials", "Network Services", "Uninstall"]
            if language == "en"
            else ["Резервные копии", "Диагностика и аудит", "Маршрутизация и защита", "Перенос и миграция данных",
                  "Общие учётные данные Remnawave API", "Сетевые компоненты", "Удаление"]
        )
        positions = [plain.index(label) for label in top_labels]
        assert positions == sorted(positions), plain
        if inputs == b"0\n":
            assert ("Create a backup" if language == "en" else "Создать резервную копию") not in plain, plain
            assert ("List backups" if language == "en" else "Список резервных копий") not in plain, plain
            assert ("Restore from backup" if language == "en" else "Восстановить из резервной копии") not in plain, plain
        if inputs.startswith(b"1"):
            backup_actions = (
                ["Create a backup", "List backups", "Restore from backup"]
                if language == "en"
                else ["Создать резервную копию", "Список резервных копий", "Восстановить из резервной копии"]
            )
            assert all(label in plain for label in backup_actions), plain
            assert "[1/2/3/0]" in plain, plain
        if inputs.startswith(b"2"):
            diagnostic_actions = (
                ["Server / cascade audit", "Configuration and preflight checks"]
                if language == "en"
                else ["Аудит сервера / каскада", "Проверка конфигурации и preflight"]
            )
            assert all(label in plain for label in diagnostic_actions), plain
        if inputs.startswith(b"4"):
            migration = "Migrate Remnawave users (API, Dry-run / Apply)" if language == "en" else "Перенос пользователей Remnawave (API, Dry-run / Apply)"
            audit = "Audit related Remnawave data" if language == "en" else "Аудит связанных данных Remnawave"
            assert migration in plain and audit in plain, plain
        if inputs.startswith(b"3"):
            route_labels = (
                ["Component status (read-only)", "Route Diagnostics and Validation", "Domain Sources & Whitelist",
                 "Client Subscriptions & Templates", "Server Protection", "Source Auto-Update"]
                if language == "en"
                else ["Состояние компонентов (только чтение)", "Проверка и диагностика маршрутов",
                      "Источники доменов и Whitelist", "Клиентские подписки и шаблоны",
                      "Защита сервера", "Автообновление источников"]
            )
            assert all(label in plain for label in route_labels), plain
        if inputs.startswith(b"3\n2"):
            diagnostics_labels = (
                ["Full route diagnostics (read-only)", "Quick route checks",
                 "Configure read-only Route Inspector API token"]
                if language == "en"
                else ["Подробный отчёт по маршруту (только чтение)", "Быстрые проверки маршрута",
                      "Настроить read-only API-токен валидатора"]
            )
            assert all(label in plain for label in diagnostics_labels), plain
        if inputs.startswith(b"3\n3"):
            domain_labels = (
                ["Prepare pinned domain-list source", "Preview Whitelist source data",
                 "Build local Whitelist artifact", "Show active Whitelist domain sources",
                 "Edit Whitelist domain sources (editor)", "Choose domain-list provider (v2fly / RoscomVPN / Custom)"]
                if language == "en"
                else ["Подготовить закреплённый источник доменов", "Предпросмотр источников Whitelist",
                      "Собрать локальный список Whitelist", "Просмотреть активные источники доменов Whitelist",
                      "Изменить источники доменов Whitelist (редактор)",
                      "Выбрать провайдер доменных списков (v2fly / RoscomVPN / Custom)"]
            )
            assert all(label in plain for label in domain_labels), plain
        if inputs.startswith(b"3\n3\n7"):
            generation_labels = (
                ["GitHub — current files from the active branch",
                 "Local copy — files already on this server"]
                if language == "en"
                else ["GitHub — актуальные файлы из текущей ветки",
                      "Локальная копия — файлы на сервере"]
            )
            assert all(label in plain for label in generation_labels), plain
        if inputs.startswith(b"3\n4"):
            subscription_labels = (
                ["Manage Response Rules, HWID and subscription delivery settings",
                 "Inspect Xray JSON Template and outbound tags (read-only)", "Client Whitelist protection"]
                if language == "en"
                else ["Управление Response Rules, HWID и параметрами выдачи подписки",
                      "Проверить Xray JSON Template и outbound-теги (read-only)", "Защита Client Whitelist"]
            )
            assert all(label in plain for label in subscription_labels), plain
        if inputs.startswith(b"3\n4\n3"):
            lifecycle_labels = (
                ["Configure dedicated Client Whitelist API token",
                 "Preview protection compatibility for active client formats",
                 "Enable / update Client Whitelist",
                 "Client Whitelist status",
                 "Preview disable and template restore",
                 "Disable Whitelist and restore original templates"]
                if language == "en"
                else ["Настроить отдельный API-токен Client Whitelist",
                      "Проверить совместимость защиты с активными форматами (только чтение)",
                      "Включить / обновить Client Whitelist",
                      "Состояние Client Whitelist",
                      "Предпросмотр отключения и восстановления шаблонов",
                      "Отключить Whitelist и восстановить исходные шаблоны"]
            )
            assert all(label in plain for label in lifecycle_labels), plain
        if inputs.startswith(b"3\n5"):
            server_labels = ["Xray Server Guard", "nftables Guard"]
            assert all(label in plain for label in server_labels), plain
        if inputs.startswith(b"3\n5\n1"):
            xray_labels = (
                ["Preview Xray Server Guard",
                 "Enable Xray Server Guard (apply to Config Profile)",
                 "List saved Xray Server Guard backups",
                 "Preview Xray Server Guard rollback",
                 "Disable Xray Server Guard (restore Config Profile backup)",
                 "Manual ALLOW status: rule priority and DNS"]
                if language == "en"
                else ["Предпросмотр Xray Server Guard",
                      "Включить Xray Server Guard (применить к Config Profile)",
                      "Список резервных копий Xray Server Guard",
                      "Предпросмотр отката Xray Server Guard",
                      "Выключить Xray Server Guard (восстановить Config Profile)",
                      "Статус ручных ALLOW: приоритет правил и DNS"]
            )
            assert all(label in plain for label in xray_labels), plain
            manage_source = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
            assert 'manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status' in manage_source
        if inputs.startswith(b"3\n5\n2"):
            nft_labels = (
                ["Preview nftables Guard", "Enable nftables Guard (apply host-wide IPv4 policy)"]
                if language == "en"
                else ["Предпросмотр nftables Guard", "Включить nftables Guard (применить host-wide IPv4-политику)"]
            )
            assert all(label in plain for label in nft_labels), plain
            manage_source = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
            assert '2) manage_run "$(_menu_t manage_routing_nft_guard_apply)" python3 "$ROOT_DIR/lib/routing/nft_guard.py" apply ;;' in manage_source
        if inputs.startswith(b"6"):
            network_labels = (
                ["Cloudflare WARP / MASQUE", "Configure Shadowsocks Bridge"]
                if language == "en"
                else ["Cloudflare WARP / MASQUE", "Настройка Shadowsocks Bridge"]
            )
            assert all(label in plain for label in network_labels), plain


def run():
    for language in ("en", "ru"):
        run_management_menu(language, b"0\n")
        run_management_menu(language, b"1\n0\n0\n")
        run_management_menu(language, b"2\n0\n0\n")
        run_management_menu(language, b"3\n0\n0\n")
        run_management_menu(language, b"4\n0\n0\n")
        run_management_menu(language, b"6\n0\n0\n")
        run_management_menu(language, b"3\n2\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n7\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n4\n0\n0\n0\n")
        run_management_menu(language, b"3\n4\n3\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n3\nStealConfig\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n4\nStealConfig\n\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n5\nStealConfig\n\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n2\n0\n0\n0\n0\n")
    print("Installer management menu tests passed.")


if __name__ == "__main__":
    run()
