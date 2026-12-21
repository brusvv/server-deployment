#!/usr/bin/env python3
"""Regression tests for the temporary eGamesAPI language/domain prefill patch."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHER = ROOT / "lib" / "egamesapi-prefill.py"

INSTALLER = '''#!/bin/bash
SCRIPT_VERSION="3.8.4"
load_language() {
    if [ -f "$LANG_FILE" ]; then
        local saved_lang=$(cat "$LANG_FILE")
    fi
}
reading() {
    read -rp " $(question "$1")" "$2"
}
# Web server selection
show_webserver_select() {
    echo -e ""
    echo -e "${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}1. Nginx${COLOR_RESET}"
    echo -e "${COLOR_YELLOW}2. Caddy${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}0. ${LANG[EXIT]}${COLOR_RESET}"
    echo -e ""
    reading "${LANG[SELECT_WEBSERVER_PROMPT]}" WEBSERVER_OPTION
}
choose_reinstall_type() {
    case $REINSTALL_OPTION in
        1|2|3|4)
                if [[ "$confirm" == "y" || "$confirm" == "Y" ]]; then
                    reinstall_remnawave
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
                    case $WEBSERVER_OPTION in
                        1) : ;;
                        2) : ;;
                        0) : ;;
                    esac
                fi
                ;;
        5)
                if [[ "$confirm" == "y" || "$confirm" == "Y" ]]; then
                    reinstall_subscription
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
                    case $WEBSERVER_OPTION in
                        1) : ;;
                        2) : ;;
                        0) : ;;
                    esac
                fi
                ;;
    esac
}
'''

API_MODULE = '''get_public_key() {
    sed -i "s|SECRET_KEY=\\\"PUBLIC KEY FROM REMNAWAVE-PANEL\\\"|SECRET_KEY=\\\"$pubkey\\\"|g" "$target_dir/docker-compose.yml"
}
'''

MODULE = '''install_panel_node() {
    local domain_url="127.0.0.1:3000" token="admin.jwt" target_dir="/opt/remnawave"
    reading "Panel domain" PANEL_DOMAIN
    reading "Subscription domain" SUB_DOMAIN
    reading "Node domain" SELFSTEAL_DOMAIN
    # Create API token for subscription page
    create_api_token "$domain_url" "$token" "$target_dir"
}
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="egamesapi-prefill-test-") as tmp:
        root = pathlib.Path(tmp)
        (root / "src" / "caddy").mkdir(parents=True)
        (root / "src" / "nginx").mkdir(parents=True)
        (root / "src" / "api").mkdir(parents=True)
        (root / "src" / "api" / "remnawave_api.sh").write_text(API_MODULE, encoding="utf-8")
        (root / "install_remnawave.sh").write_text(INSTALLER, encoding="utf-8")
        for backend in ("caddy", "nginx"):
            (root / "src" / backend / "install_panel_node.sh").write_text(
                MODULE, encoding="utf-8"
            )

        result = subprocess.run(
            [sys.executable, str(PATCHER), str(root)],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        patched = (root / "install_remnawave.sh").read_text(encoding="utf-8")
        assert 'case "${SD_LANGUAGE:-}" in' in patched and 'ru*) set_language "ru"; return 0 ;;' in patched
        assert 'set_language "ru"' in patched and 'set_language "en"' in patched
        assert 'preset="${!var:-}"' in patched
        assert 'printf -v "$var" \'%s\' "$preset"' in patched
        assert patched.count("reading() {") == 1
        assert 'if [[ "$var" == "WEBSERVER_OPTION" ]]; then' in patched
        assert 'preset="${SERVER_DEPLOYMENT_WEBSERVER_OPTION:-}"' in patched
        assert "Caddy (not supported in this managed workflow)" in patched
        assert "Caddy is not supported by the Server Deployment managed workflow yet" in patched
        assert "Install or reinstall will not be started" in patched
        assert "Reinstall cancelled before removing the existing Remnawave stack." in patched
        assert "Subscription reinstall cancelled before removing the existing service." in patched
        assert patched.index("show_webserver_select", patched.index("choose_reinstall_type")) < patched.index("reinstall_remnawave", patched.index("choose_reinstall_type"))
        assert patched.index("show_webserver_select", patched.index("choose_reinstall_type")) < patched.index("reinstall_subscription", patched.index("choose_reinstall_type"))
        assert "reinstall_remnawave\n                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then" not in patched
        assert "reinstall_subscription\n                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then" not in patched

        api_module = (root / "src" / "api" / "remnawave_api.sh").read_text(encoding="utf-8")
        assert "SECRET_KEY=\\\"$pubkey\\\"" not in api_module
        assert 'python3 "$SERVER_DEPLOYMENT_SECRET_HELPER" "$target_dir/docker-compose.yml"' in api_module
        assert "Server Deployment Node secret helper is unavailable" in api_module

        # Both supported eGamesAPI backends provision the single scoped
        # Server Deployment token while the installer still holds its ADMIN JWT.
        for backend in ("caddy", "nginx"):
            module = (root / "src" / backend / "install_panel_node.sh").read_text(encoding="utf-8")
            assert 'printf \'%s\\n\' "$token" | python3 "$SERVER_DEPLOYMENT_API_HELPER" configure-from-admin-jwt' in module
            assert 'name "server-deployment"' not in module
            assert "wildcard remnawave-reverse-proxy token" in module
            assert "set +x" in module
            assert "return 0" not in module
            assert module.index('create_api_token "$domain_url" "$token" "$target_dir"') < module.index("}")

        # The Server Deployment wrapper must localize its own prompts and map
        # the public config key SUBSCRIPTION_DOMAIN to eGamesAPI's SUB_DOMAIN.
        wrapper = (ROOT / "modules" / "02-remnawave.sh").read_text(encoding="utf-8")
        assert 'if [[ "${SD_LANGUAGE:-ru}" == ru* ]]' in wrapper
        assert "Домен панели Remnawave" in wrapper
        assert "Домен страницы подписок" in wrapper
        assert "Домен Node Selfsteal" in wrapper
        assert "Управляемый сценарий поддерживает только Nginx" in wrapper
        assert "The managed installation path supports Nginx only" in wrapper
        assert 'SUB_DOMAIN="$SUBSCRIPTION_DOMAIN"' in wrapper
        assert 'SERVER_DEPLOYMENT_API_HELPER="$SD_ROOT/lib/remnawave_api.py"' in wrapper
        assert 'SERVER_DEPLOYMENT_SECRET_HELPER="$SD_ROOT/lib/remnanode-secret.py"' in wrapper
        assert "export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE SERVER_DEPLOYMENT_API_HELPER SERVER_DEPLOYMENT_SECRET_HELPER" in wrapper

        # A changed upstream anchor must fail closed rather than fuzzy-patch.
        (root / "install_remnawave.sh").write_text(
            patched.replace('read -rp " $(question "$prompt")" "$var"', "read changed"),
            encoding="utf-8",
        )
        result = subprocess.run(
            [sys.executable, str(PATCHER), str(root)],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode != 0
        assert "expected exactly one patch anchor" in result.stderr

    # Diagnostics respect the same SD_LANGUAGE selected by the installer.
    for language, expected in (
        ("ru", "Использование: egamesapi-prefill.py"),
        ("ru_RU", "Использование: egamesapi-prefill.py"),
        ("en", "Usage: egamesapi-prefill.py"),
    ):
        env = dict(os.environ, SD_LANGUAGE=language)
        result = subprocess.run(
            [sys.executable, str(PATCHER)],
            text=True,
            capture_output=True,
            check=False,
            env=env,
        )
        assert result.returncode == 2
        assert expected in result.stderr

    print("eGamesAPI prefill patch regression passed.")


if __name__ == "__main__":
    main()
