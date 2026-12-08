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

def run_management_menu(language: str = "en", inputs: bytes = b"0\n", nft_state: str = "UNKNOWN", xray_state: str = "UNKNOWN", mtproxyl_state: str = "OFF", mtproxyl_backend: str = "docker"):
    with tempfile.TemporaryDirectory(prefix="management-menu-test-") as tmp:
        fixture = pathlib.Path(tmp)
        for directory in ("installer/lang", "lib", "lib/routing", "config", "modules", "checks", "bin", "mtproxyl"):
            (fixture / directory).mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "installer" / "manage.sh", fixture / "installer" / "manage.sh")
        shutil.copy(ROOT / "installer" / "menu.sh", fixture / "installer" / "menu.sh")
        shutil.copy(ROOT / "installer" / "lang" / "en.sh", fixture / "installer" / "lang" / "en.sh")
        shutil.copy(ROOT / "installer" / "lang" / "ru.sh", fixture / "installer" / "lang" / "ru.sh")
        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "lib" / "config.sh", fixture / "lib" / "config.sh")
        (fixture / "config" / "ports.env").write_text('SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8")
        (fixture / "config" / "services.env").write_text(
            f'BACKUP_DIR="{fixture / "backups"}"\n'
            f'MTPROXYL_BIN="{fixture / "bin" / "mtproxyl"}"\n'
            f'MTProxyL_DIR="{fixture / "mtproxyl"}"\n',
            encoding="utf-8",
        )
        if mtproxyl_state == "ACTIVE":
            mtproxyl_bin = fixture / "bin" / "mtproxyl"
            mtproxyl_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            mtproxyl_bin.chmod(0o755)
            (fixture / "mtproxyl" / "version").write_text("1.8.19\n", encoding="utf-8")
            if mtproxyl_backend == "binary":
                (fixture / "mtproxyl" / "engine").mkdir()
                (fixture / "mtproxyl" / "engine" / ".version").write_text("3.5.15\n", encoding="utf-8")
            else:
                (fixture / "mtproxyl" / ".telemt_version").write_text("3.5.15\n", encoding="utf-8")
            (fixture / "mtproxyl" / "settings.conf").write_text(f"ENGINE_BACKEND='{mtproxyl_backend}'\n", encoding="utf-8")
        (fixture / "lib" / "remnawave_api.py").write_text(
            "import sys\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'list-config-profiles':\n"
            "    print('CONFIG PROFILES\\n  1. StealConfig\\n  2. Default')\n",
            encoding="utf-8",
        )
        (fixture / "lib" / "routing" / "nft_guard.py").write_text(
            "import json, os, sys\n"
            "if len(sys.argv) > 1 and sys.argv[1] == 'status':\n"
            "    print(json.dumps({'status': os.environ.get('SD_TEST_NFT_GUARD_STATE', 'UNKNOWN')}))\n",
            encoding="utf-8",
        )
        (fixture / "lib" / "routing" / "server_guard.py").write_text(
            "import json, os, sys\n"
            "action = sys.argv[1] if len(sys.argv) > 1 else ''\n"
            "state = os.environ.get('SD_TEST_XRAY_GUARD_STATE', 'UNKNOWN')\n"
            "if action == 'list-backups':\n"
            "    print(json.dumps({'backups': [{'name': 'fixture.bak'}] if state in ('ACTIVE', 'DRIFT') else []}))\n"
            "elif action == 'rollback-preview':\n"
            "    print(json.dumps({'state': 'READY_TO_ROLLBACK' if state == 'ACTIVE' else 'ALREADY_RESTORED' if state == 'OFF' else 'UNKNOWN'}))\n"
            "elif action == 'preview':\n"
            "    print(json.dumps({'changed': state == 'OFF'}))\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        test_home = fixture / "home"
        test_home.mkdir()
        env["HOME"] = str(test_home)
        env.pop("SUDO_USER", None)
        env["SD_TEST_NFT_GUARD_STATE"] = nft_state
        env["SD_LANGUAGE"] = language
        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() != 0:
                os.execvpe("sudo", ["sudo", "-n", "env", f"SD_LANGUAGE={language}", f"SD_TEST_NFT_GUARD_STATE={nft_state}", f"SD_TEST_XRAY_GUARD_STATE={xray_state}", "bash", str(fixture / "installer" / "manage.sh")], env)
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
            ["Backups", "Diagnostics & Audit", "Routing & Protection", "Network Services", "Data Transfer & Migration",
             "Shared Remnawave API credentials", "Uninstall"]
            if language == "en"
            else ["Резервные копии", "Диагностика и аудит", "Маршрутизация и защита", "Сетевые компоненты",
                  "Перенос и миграция данных", "Общие учётные данные Remnawave API", "Удаление"]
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
        if inputs.startswith(b"5"):
            migration = "Migrate Remnawave users (API, Dry-run / Apply)" if language == "en" else "Перенос пользователей Remnawave (API, Dry-run / Apply)"
            audit = "Audit related Remnawave data" if language == "en" else "Аудит связанных данных Remnawave"
            assert migration in plain and audit in plain, plain
        if inputs.startswith(b"3"):
            route_labels = (
                ["Component status (read-only)", "Client Whitelist protection", "Server Protection",
                 "Route Diagnostics and Validation", "Domain Sources & Whitelist", "Source Auto-Update",
                 "Client Subscriptions & Templates"]
                if language == "en"
                else ["Состояние компонентов (только чтение)", "Защита Client Whitelist", "Защита сервера",
                      "Проверка и диагностика маршрутов", "Источники доменов и Whitelist",
                      "Автообновление источников", "Клиентские подписки и шаблоны"]
            )
            assert all(label in plain for label in route_labels), plain
        if inputs.startswith(b"3\n4"):
            diagnostics_labels = (
                ["Full route diagnostics (read-only)", "Quick route checks",
                 "Configure read-only Route Inspector API token"]
                if language == "en"
                else ["Подробный отчёт по маршруту (только чтение)", "Быстрые проверки маршрута",
                      "Настроить read-only API-токен валидатора"]
            )
            assert all(label in plain for label in diagnostics_labels), plain
        if inputs.startswith(b"3\n5"):
            domain_labels = (
                ["Source settings", "Prepare pinned domain-list source", "Preview Whitelist source data",
                 "Update Whitelist and synchronize templates", "Show active Whitelist domain sources"]
                if language == "en"
                else ["Настройки источников", "Подготовить закреплённый источник доменов",
                      "Предпросмотр источников Whitelist", "Обновить Whitelist и синхронизировать шаблоны",
                      "Просмотреть активные источники доменов Whitelist"]
            )
            assert all(label in plain for label in domain_labels), plain
            manage_source = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
            assert 'checks/mtproxyl-status.py' in manage_source, manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-update' in manage_source
            assert 'ACTIVE:3) manage_run "$(_menu_t manage_client_protection_update)"' not in manage_source
            assert 'ACTIVE:6) manage_run "$(_menu_t manage_client_whitelist_reconcile)" python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-reconcile-state' in manage_source
        if inputs.startswith(b"3\n5\n1\n2"):
            generation_labels = (
                ["GitHub — current files from the active branch",
                 "Local copy — files already on this server"]
                if language == "en"
                else ["GitHub — актуальные файлы из текущей ветки",
                      "Локальная копия — файлы на сервере"]
            )
            assert all(label in plain for label in generation_labels), plain
        if inputs.startswith(b"3\n7"):
            subscription_labels = (
                ["Manage Response Rules, HWID and subscription delivery settings",
                 "Inspect Xray JSON Template and outbound tags (read-only)"]
                if language == "en"
                else ["Управление Response Rules, HWID и параметрами выдачи подписки",
                      "Проверить Xray JSON Template и outbound-теги (read-only)"]
            )
            assert all(label in plain for label in subscription_labels), plain
        if inputs.startswith(b"3\n2"):
            lifecycle_labels = (
                ["Client Whitelist status", "Configure dedicated Client Whitelist API token"]
                if language == "en"
                else ["Состояние Client Whitelist", "Настроить отдельный API-токен Client Whitelist"]
            )
            assert all(label in plain for label in lifecycle_labels), plain
        if inputs.startswith(b"3\n3"):
            server_labels = ["Xray Server Guard", "nftables Guard"]
            assert all(label in plain for label in server_labels), plain
        if inputs.startswith(b"3\n3\n1"):
            xray_labels = (
                ["Inspect Config Profile (read-only)", "Preview Xray Server Guard",
                 "List saved Xray Server Guard backups",
                 "Manual ALLOW status: rule priority and DNS"]
                if language == "en"
                else ["Проверить Config Profile (read-only)", "Предпросмотр Xray Server Guard",
                      "Список резервных копий Xray Server Guard",
                      "Статус ручных ALLOW: приоритет правил и DNS"]
            )
            assert all(label in plain for label in xray_labels), plain
            assert "CONFIG PROFILES" in plain and "1. StealConfig" in plain, plain
            if xray_state == "ACTIVE":
                lifecycle = (
                    ["Update Xray Server Guard rules", "Preview Xray Server Guard rollback",
                     "Disable Xray Server Guard (restore Config Profile backup)"]
                    if language == "en"
                    else ["Обновить правила Xray Server Guard", "Предпросмотр отката Xray Server Guard",
                          "Выключить Xray Server Guard (восстановить Config Profile)"]
                )
                assert all(label in plain for label in lifecycle), plain
                assert ("Enable Xray Server Guard" if language == "en" else "Включить Xray Server Guard") not in plain, plain
            elif xray_state == "OFF":
                enable = "Enable Xray Server Guard" if language == "en" else "Включить Xray Server Guard"
                assert enable in plain, plain
                assert ("Update Xray Server Guard" if language == "en" else "Обновить Xray Server Guard") not in plain, plain
                assert ("Disable Xray Server Guard" if language == "en" else "Выключить Xray Server Guard") not in plain, plain
            assert ("Select the Config Profile used by the local RemnaNode" if language == "en" else "Выберите Config Profile локальной RemnaNode") in plain, plain
            manage_source = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
            assert 'manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status' in manage_source
        if inputs.startswith(b"3\n3\n2"):
            if nft_state == "UNKNOWN":
                unknown_label = "Inspect nftables Guard state (read-only)" if language == "en" else "Проверить состояние nftables Guard (read-only)"
                assert unknown_label in plain, plain
            if nft_state == "ACTIVE":
                active_labels = (
                    ["Update nftables Guard rules", "Preview nftables Guard disable",
                     "Disable nftables Guard (remove only the owned table and files)"]
                    if language == "en"
                    else ["Обновить правила nftables Guard", "Предпросмотр отключения nftables Guard",
                          "Отключить nftables Guard (удалить только собственную таблицу и файлы)"]
                )
                assert all(label in plain for label in active_labels), plain
                assert ("Enable nftables Guard" if language == "en" else "Включить nftables Guard") not in plain, plain
            elif nft_state == "OFF":
                enable_label = "Enable nftables Guard" if language == "en" else "Включить nftables Guard"
                disable_label = "Disable nftables Guard" if language == "en" else "Отключить nftables Guard"
                assert enable_label in plain, plain
                assert disable_label not in plain and "Update nftables Guard rules" not in plain, plain
            elif nft_state == "RECOVERY_REQUIRED":
                recovery_labels = (
                    ["Inspect nftables Guard state (read-only)", "Preview nftables Guard disable",
                     "Disable nftables Guard (remove only the owned table and files)",
                     "Restore nftables Guard from recovery backup"]
                    if language == "en"
                    else ["Проверить состояние nftables Guard (read-only)", "Предпросмотр отключения nftables Guard",
                          "Отключить nftables Guard (удалить только собственную таблицу и файлы)",
                          "Восстановить nftables Guard из recovery backup"]
                )
                assert all(label in plain for label in recovery_labels), plain
                assert ("Enable nftables Guard" if language == "en" else "Включить nftables Guard") not in plain, plain
                assert ("Update nftables Guard rules" if language == "en" else "Обновить правила nftables Guard") not in plain, plain
            manage_source = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" status' in manage_source
        if inputs.startswith(b"4"):
            network_labels = (
                ["Cloudflare WARP / MASQUE", "Configure Shadowsocks Bridge"]
                if language == "en"
                else ["Cloudflare WARP / MASQUE", "Настройка Shadowsocks Bridge"]
            )
            assert all(label in plain for label in network_labels), plain
            if inputs.startswith(b"4\n3"):
                if mtproxyl_state == "ACTIVE":
                    labels = (
                        ["MTProxyL / Telemt", "MTProxyL status", "Update MTProxyL to the latest stable release",
                         "Roll back MTProxyL to the previous release", "Installed version: 1.8.19", "Settings file found",
                         f"Engine backend: {mtproxyl_backend}", "Telemt engine version: 3.5.15"]
                        if language == "en"
                        else ["MTProxyL / Telemt", "Состояние MTProxyL", "Обновить MTProxyL до последней стабильной версии",
                              "Откатить MTProxyL на предыдущую версию", "Установленная версия: 1.8.19", "Файл настроек найден",
                              f"Тип движка: {mtproxyl_backend}", "Версия Telemt engine: 3.5.15"]
                    )
                    missing = [label for label in labels if label not in plain]
                    assert not missing, f"Missing labels: {missing!r}\\n{plain}"
                    assert ("Install latest MTProxyL / Telemt" if language == "en" else "Установить последнюю версию MTProxyL / Telemt") not in plain, plain
                else:
                    install_label = "Install latest MTProxyL / Telemt" if language == "en" else "Установить последнюю версию MTProxyL / Telemt"
                    assert install_label in plain, plain
                    assert ("Update MTProxyL to the latest stable release" if language == "en" else "Обновить MTProxyL до последней стабильной версии") not in plain, plain


def run():
    for language in ("en", "ru"):
        run_management_menu(language, b"0\n")
        run_management_menu(language, b"1\n0\n0\n")
        run_management_menu(language, b"2\n0\n0\n")
        run_management_menu(language, b"3\n0\n0\n")
        run_management_menu(language, b"5\n0\n0\n")
        run_management_menu(language, b"4\n0\n0\n")
        run_management_menu(language, b"3\n4\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n2\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n7\n0\n0\n0\n")
        run_management_menu(language, b"3\n2\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n1\n1\nYES\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n1\n1\nYES\n0\n0\n0\n0\n", xray_state="ACTIVE")
        run_management_menu(language, b"3\n3\n1\n1\nYES\n0\n0\n0\n0\n", xray_state="OFF")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="ACTIVE")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="OFF")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="RECOVERY_REQUIRED")
        run_management_menu(language, b"4\n3\n0\n0\n0\n", mtproxyl_state="OFF")
        run_management_menu(language, b"4\n3\n0\n0\n0\n", mtproxyl_state="ACTIVE")
        run_management_menu(language, b"4\n3\n0\n0\n0\n", mtproxyl_state="ACTIVE", mtproxyl_backend="binary")
    print("Installer management menu tests passed.")


if __name__ == "__main__":
    run()
