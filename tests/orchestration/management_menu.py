#!/usr/bin/env python3
"""Shared paths and imports for installer orchestration tests."""
from __future__ import annotations

import os
import pathlib
import json
import re
import pty
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]


def management_source() -> str:
    files = [ROOT / "installer" / "manage.sh"]
    files.extend(sorted((ROOT / "installer" / "management" / "menus").glob("*.sh")))
    return "\n".join(path.read_text(encoding="utf-8") for path in files)

def run_management_menu(language: str | None = "en", inputs: bytes = b"0\n", nft_state: str = "UNKNOWN"):
    with tempfile.TemporaryDirectory(prefix="management-menu-test-") as tmp:
        fixture = pathlib.Path(tmp)
        for directory in ("installer/lang", "installer/management/menus", "lib/routing", "config", "modules", "checks"):
            (fixture / directory).mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "installer" / "manage.sh", fixture / "installer" / "manage.sh")
        for menu_file in (ROOT / "installer" / "management" / "menus").glob("*.sh"):
            shutil.copy(menu_file, fixture / "installer" / "management" / "menus" / menu_file.name)
        shutil.copy(ROOT / "installer" / "management-actions.sh", fixture / "installer" / "management-actions.sh")
        shutil.copy(ROOT / "installer" / "menu.sh", fixture / "installer" / "menu.sh")
        shutil.copy(ROOT / "installer" / "lang" / "en.sh", fixture / "installer" / "lang" / "en.sh")
        shutil.copy(ROOT / "installer" / "lang" / "ru.sh", fixture / "installer" / "lang" / "ru.sh")
        shutil.copy(ROOT / "lib" / "common.sh", fixture / "lib" / "common.sh")
        shutil.copy(ROOT / "lib" / "config.sh", fixture / "lib" / "config.sh")
        shutil.copy(ROOT / "lib" / "system_overview.py", fixture / "lib" / "system_overview.py")
        shutil.copy(ROOT / "lib" / "haproxy_bootstrap_manager.py", fixture / "lib" / "haproxy_bootstrap_manager.py")
        (fixture / "lib" / "routing" / "nft_guard.py").write_text(
            "import json, os, sys\n"
            "action = sys.argv[1] if len(sys.argv) > 1 else ''\n"
            "if action == 'status':\n"
            "    print(json.dumps({'status': os.environ.get('SD_TEST_NFT_GUARD_STATE', 'UNKNOWN')}))\n"
            "elif action == 'restore-preview':\n"
            "    print(json.dumps({'backup': sys.argv[3], 'can_restore_without_overwriting_external_state': True, 'current_status': 'OFF', 'conflicts': []}))\n"
            "elif action == 'restore':\n"
            "    print(json.dumps({'restored': True, 'backup': sys.argv[3]}))\n",
            encoding="utf-8",
        )
        selected_profile_uuid = "550e8400-e29b-41d4-a716-446655440000"
        server_guard_calls = fixture / "server-guard-calls.jsonl"
        (fixture / "lib" / "routing" / "server_guard.py").write_text(
            """import json, os, sys
args = sys.argv[1:]
with open(os.environ["SD_TEST_SERVER_GUARD_CALLS"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\\n")
action = args[0] if args else ""
profile_uuid = os.environ.get("SD_TEST_SERVER_GUARD_UUID", "")
if action == "select-profile":
    print(json.dumps({"name": "Production Foreign Node", "uuid": profile_uuid}))
elif action == "list-backups":
    print(json.dumps({"backups": []}))
elif action == "rollback-preview":
    print(json.dumps({"state": "NOT_READY"}))
elif action == "preview":
    print(json.dumps({"changed": False}))
elif action == "inspect":
    print(json.dumps({"status": "PASS", "profile": {"name": "Production Foreign Node"}}))
else:
    print(json.dumps({"status": "NOT_READY"}))
""",
            encoding="utf-8",
        )
        (fixture / "config" / "ports.env").write_text('SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8")
        (fixture / "config" / "services.env").write_text(
            'BACKUP_DIR="' + str(fixture / "backups") + '"\n'
            'MTProxyL_DIR="/opt/mtproxyl"\n'
            'MTPROXYL_SETTINGS="' + str(fixture / "settings.conf") + '"\n'
            'HAPROXY_CONFIG="' + str(fixture / "haproxy.cfg") + '"\n'
            'HAPROXY_BIN="/usr/sbin/haproxy"\n'
            'HAPROXY_SERVICE="mtproxyl-haproxy.service"\n'
            'HAPROXY_SNI_BOOTSTRAP_PORT="24444"\n'
            'XRAY_SEND_PROXY="0"\n'
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="0"\n',
            encoding="utf-8",
        )
        env = os.environ.copy()
        fake_bin = fixture / "bin"
        fake_bin.mkdir()
        docker = fake_bin / "docker"
        docker.write_text("#!/usr/bin/env bash\nif [[ \"$1 $2\" == \"info --format\" ]]; then echo 27.1.0; else echo 2.29.1; fi\n", encoding="utf-8")
        docker.chmod(0o755)
        env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
        env["SD_TEST_NFT_GUARD_STATE"] = nft_state
        env["SD_TEST_SERVER_GUARD_CALLS"] = str(server_guard_calls)
        env["SD_TEST_SERVER_GUARD_UUID"] = selected_profile_uuid
        if language is None:
            env.pop("SD_LANGUAGE", None)
            env["SUDO_USER"] = ""
            env["XDG_CONFIG_HOME"] = str(fixture / "xdg")
        else:
            env["SD_LANGUAGE"] = language
        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() != 0:
                os.execvpe("sudo", ["sudo", "-n", "env", f"SD_LANGUAGE={language or ''}", f"SD_TEST_NFT_GUARD_STATE={nft_state}", f"SD_TEST_SERVER_GUARD_CALLS={server_guard_calls}", f"SD_TEST_SERVER_GUARD_UUID={selected_profile_uuid}", "SUDO_USER=", f"XDG_CONFIG_HOME={env.get('XDG_CONFIG_HOME', str(fixture / 'xdg'))}", f"PATH={env['PATH']}", "bash", str(fixture / "installer" / "manage.sh")], env)
            os.execvpe("bash", ["bash", str(fixture / "installer" / "manage.sh")], env)
        send_after_prompt = language is None
        if not send_after_prompt:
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
                if send_after_prompt and b"Your choice [1/2]:" in output:
                    time.sleep(0.05)
                    os.write(fd, inputs)
                    send_after_prompt = False
            except OSError:
                break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
        else:
            os.kill(pid, 9)
            raise AssertionError("management menu timed out: " + bytes(output).decode(errors="replace"))
        try:
            waited, final_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = final_status
            elif waited == 0:
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        rendered = bytes(output).decode(errors="replace")
        assert status is not None, rendered
        exit_code = os.waitstatus_to_exitcode(status)
        plain = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
        if language is None:
            assert exit_code == 0, rendered
            assert "LANGUAGE SELECTION" in plain, rendered
            assert "SERVER MANAGEMENT" not in plain, rendered
            return
        assert exit_code == 0, rendered
        expected = "SERVER MANAGEMENT" if language == "en" else "УПРАВЛЕНИЕ СЕРВЕРОМ"
        assert expected in rendered, rendered
        plain = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
        manage_source = management_source()
        ru_dictionary = (ROOT / "installer" / "lang" / "ru.sh").read_text(encoding="utf-8")
        en_dictionary = (ROOT / "installer" / "lang" / "en.sh").read_text(encoding="utf-8")
        assert "manage_backup_path_prompt" in manage_source
        assert "Backup path or filename [latest]" not in manage_source
        assert "Путь или имя резервной копии [latest]" in ru_dictionary
        assert "Backup path or filename [latest]" in en_dictionary
        top_labels = (
            ["Backups", "Diagnostics & Audit", "Routing & Protection", "Network Services", "Data Transfer & Migration",
             "Configure shared Server Deployment API token", "External management panels", "Uninstall"]
            if language == "en"
            else ["Резервные копии", "Диагностика и аудит", "Маршрутизация и защита", "Сетевые компоненты",
                  "Перенос и миграция данных", "Настроить общий API-токен Server Deployment", "Внешние панели управления", "Удаление"]
        )
        positions = [plain.index(label) for label in top_labels]
        assert positions == sorted(positions), plain
        assert "[1–9/0]" in plain, plain
        if inputs == b"0\n":
            assert ("Create a backup" if language == "en" else "Создать резервную копию") not in plain, plain
            assert ("List backups" if language == "en" else "Список резервных копий") not in plain, plain
            assert ("Restore from backup" if language == "en" else "Восстановить из резервной копии") not in plain, plain
        if inputs.startswith(b"9"):
            overview_title = "Overview" if language == "en" else "Обзор"
            assert overview_title in plain, plain
            assert "UNKNOWN" in plain, plain
        if inputs.startswith(b"1"):
            backup_actions = (
                ["Create a backup", "List backups"]
                if language == "en"
                else ["Создать резервную копию", "Список резервных копий"]
            )
            assert all(label in plain for label in backup_actions), plain
            assert ("Restore from backup" if language == "en" else "Восстановить из резервной копии") not in plain, plain
            assert "[1/2/0]" in plain, plain
        if inputs.startswith(b"2"):
            diagnostic_actions = (
                ["Server / cascade audit", "Configuration and preflight checks"]
                if language == "en"
                else ["Аудит сервера / каскада", "Проверка конфигурации и preflight"]
            )
            assert all(label in plain for label in diagnostic_actions), plain
        if inputs.startswith(b"4\n4"):
            sni_labels = (
                ["Remnawave → MTProxyL SNI ingress", "Show detailed SNI ingress status"]
                if language == "en"
                else ["SNI-вход Remnawave → MTProxyL", "Показать подробное состояние SNI-входа"]
            )
            assert all(label in plain for label in sni_labels), plain
            assert "[1/2/3/4/0]" in plain, plain
        if inputs.startswith(b"7"):
            external_labels = (
                ["Open eGamesAPI / Remnawave menu", "Open MTProxyL / Telemt menu"]
                if language == "en"
                else ["Открыть меню eGamesAPI / Remnawave", "Открыть меню MTProxyL / Telemt"]
            )
            assert all(label in plain for label in external_labels), plain
            manage_source = management_source()
            assert "/usr/local/bin/remnawave_reverse" in manage_source
            assert 'manage_external_panel_launch "$(_menu_t manage_mtproxyl_menu)" mtproxyl' in manage_source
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
                 "Configure shared Server Deployment API token"]
                if language == "en"
                else ["Подробный отчёт по маршруту (только чтение)", "Быстрые проверки маршрута",
                      "Настроить общий API-токен Server Deployment"]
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
            manage_source = management_source()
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
                      "Проверить шаблон Xray JSON и outbound-теги (только чтение)"]
            )
            assert all(label in plain for label in subscription_labels), plain
        if inputs.startswith(b"3\n2"):
            lifecycle_labels = (
                ["Client Whitelist status", "Configure shared Server Deployment API token"]
                if language == "en"
                else ["Состояние Client Whitelist", "Настроить общий API-токен Server Deployment"]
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
                else ["Проверить Config Profile (только чтение)", "Предпросмотр Xray Server Guard",
                      "Список резервных копий Xray Server Guard",
                      "Статус ручных ALLOW: приоритет правил и DNS"]
            )
            assert all(label in plain for label in xray_labels), plain
            manage_source = management_source()
            assert 'management_action protection.xrayserverguard.profiles.select' in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile' not in manage_source
            assert 'manage_json_field "$profile_selection" uuid' in manage_source
            assert 'manage_json_field "$profile_selection" name' in manage_source
            assert 'manage_run "$(_menu_t manage_routing_server_guard_allowlist_status)" management_action protection.xrayserverguard.allowlist.inspect' in manage_source
            assert 'manage_run "$(_menu_t manage_routing_server_guard_backups)" management_action protection.xrayserverguard.backups.list' in manage_source
            assert 'management_action protection.xrayserverguard.rollbackpreview' in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" allowlist-status' not in manage_source
        if inputs == b"3\n3\n1\n1\n0\n0\n0\n":
            assert "Production Foreign Node" in plain, plain
            calls = [json.loads(line) for line in server_guard_calls.read_text(encoding="utf-8").splitlines()]
            assert ["select-profile"] in calls, calls
            assert any(call[:1] == ["list-backups"] and "--profile-name" in call and selected_profile_uuid in call for call in calls), calls
            assert any(call[:1] == ["inspect"] and "--profile-name" in call and selected_profile_uuid in call for call in calls), calls
        if inputs.startswith(b"3\n3\n2\n3\n"):
            assert "can_restore_without_overwriting_external_state" in plain, plain
            assert "can_restore_without_overwriting_external_state" in plain, plain
            assert "restored" in plain, plain
            assert "/tmp/server-deployment-test-nft-restore.json" in plain, plain
        if inputs.startswith(b"3\n3\n2"):
            manage_source = management_source()
            if nft_state == "ACTIVE":
                nft_labels = (
                    ["Preview nftables Guard", "Update nftables Guard rules",
                     "Preview nftables Guard disable",
                     "Disable nftables Guard (remove only the owned table and files)"]
                    if language == "en"
                    else ["Предпросмотр nftables Guard", "Обновить правила nftables Guard",
                          "Предпросмотр отключения nftables Guard",
                          "Отключить nftables Guard (удалить только собственную таблицу и файлы)"]
                )
                assert all(label in plain for label in nft_labels), plain
                assert ("Enable nftables Guard" if language == "en" else "Включить nftables Guard") not in plain
            elif nft_state == "OFF":
                nft_labels = (
                    ["Preview nftables Guard", "Enable nftables Guard (apply host-wide IPv4 policy)",
                     "Restore nftables Guard from recovery backup"]
                    if language == "en"
                    else ["Предпросмотр nftables Guard", "Включить nftables Guard (применить host-wide IPv4-политику)",
                          "Восстановить nftables Guard из recovery backup"]
                )
                assert all(label in plain for label in nft_labels), plain
            elif nft_state == "RECOVERY_REQUIRED":
                nft_labels = (
                    ["Inspect nftables Guard state (read-only)", "Preview nftables Guard disable",
                     "Disable nftables Guard (remove only the owned table and files)",
                     "Restore nftables Guard from recovery backup"]
                    if language == "en"
                    else ["Проверить состояние nftables Guard (только чтение)", "Предпросмотр отключения nftables Guard",
                          "Отключить nftables Guard (удалить только собственную таблицу и файлы)",
                          "Восстановить nftables Guard из recovery backup"]
                )
                assert all(label in plain for label in nft_labels), plain
                assert ("Enable nftables Guard" if language == "en" else "Включить nftables Guard") not in plain
                assert ("Update nftables Guard rules" if language == "en" else "Обновить правила nftables Guard") not in plain
            else:
                status_label = "Inspect nftables Guard state (read-only)" if language == "en" else "Проверить состояние nftables Guard (только чтение)"
                assert status_label in plain, plain
                assert "Disable nftables Guard" not in plain and "Restore nftables Guard" not in plain
            assert 'management_action protection.nftablesguard.status' in manage_source
            assert 'management_action protection.nftablesguard.disablepreview' in manage_source
            assert 'management_action protection.nftablesguard.restorepreview --backup "$path"' in manage_source
            assert 'management_action protection.nftablesguard.preview' in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" status' not in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable-preview' not in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore-preview' not in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" disable' in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore --backup "$path"' in manage_source
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" preview' not in manage_source
            assert 'manage_nft_guard_restore_menu() {' in manage_source
            assert 'can_restore_without_overwriting_external_state' in manage_source
            assert "manage_nft_guard_disable_unavailable" not in manage_source
        if inputs.startswith(b"4"):
            network_labels = (
                ["Cloudflare WARP / MASQUE", "Configure Shadowsocks Bridge",
                 "MTProxyL / HAProxy runtime inspection (read-only)", "Remnawave → MTProxyL SNI ingress"]
                if language == "en"
                else ["Cloudflare WARP / MASQUE", "Настройка Shadowsocks Bridge",
                      "Проверка MTProxyL / HAProxy (только чтение)", "SNI-вход Remnawave → MTProxyL"]
            )
            assert all(label in plain for label in network_labels), plain


def run():
    for language in ("en", "ru"):
        run_management_menu(language, b"0\n")
        run_management_menu(language, b"1\n0\n0\n")
        run_management_menu(language, b"2\n0\n0\n")
        run_management_menu(language, b"3\n0\n0\n")
        run_management_menu(language, b"5\n0\n0\n")
        run_management_menu(language, b"7\n0\n0\n")
        run_management_menu(language, b"9\n0\n0\n")
        run_management_menu(language, b"4\n0\n0\n")
        run_management_menu(language, b"3\n4\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n0\n0\n0\n")
        run_management_menu(language, b"3\n5\n1\n2\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n7\n0\n0\n0\n")
        run_management_menu(language, b"3\n2\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n1\n\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n1\n1\n3\n1\n0\n0\n0\n0\n0\n")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="UNKNOWN")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="ACTIVE")
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="OFF")
        run_management_menu(
            language,
            b"3\n3\n2\n3\n/tmp/server-deployment-test-nft-restore.json\n0\n0\n0\n0\n0\n",
            nft_state="OFF",
        )
        run_management_menu(language, b"3\n3\n2\n0\n0\n0\n0\n", nft_state="RECOVERY_REQUIRED")
    run_management_menu("ru_RU", b"0\n")
    run_management_menu(None, b"\x04")
    print("Installer management menu tests passed.")


if __name__ == "__main__":
    run()
