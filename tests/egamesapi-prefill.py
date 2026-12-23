#!/usr/bin/env python3
"""Regression tests for the temporary eGamesAPI language/domain prefill patch."""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import shlex
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHER = ROOT / "lib" / "egamesapi-prefill.py"
PINNED_COMMIT = "93e6631aae5f7bff28eadfc45faab43150cc22c6"
PINNED_BACKUP_RESTORE_COMMIT = "68cb909eb74da1c98f0a74578ea48724441a58b2"

INSTALLER = '''#!/bin/bash
SCRIPT_VERSION="3.8.4"
SOURCE_REPO="eGamesAPI/remnawave-reverse-proxy"
SOURCE_BRANCH="main"
SOURCE_BASE_URL="https://raw.githubusercontent.com/${SOURCE_REPO}/refs/heads/${SOURCE_BRANCH}"
run_backup_restore() {
    local script_url="https://raw.githubusercontent.com/distillium/remnawave-backup-restore/main/backup-restore.sh"
    local script_file="${HOME}/backup-restore.sh"

    # The script runs as root: it goes ahead only when two independent
    # sources served the same bytes (see download_script_verified).
    if ! download_script_verified "$script_url" "$script_file" "/bin/bash"; then
        rm -f "$script_file"
        echo -e "${COLOR_RED}${LANG[BACKUP_SCRIPT_UNVERIFIED]}${COLOR_RESET}"
        return 1
    fi

    chmod +x "$script_file"
    bash "$script_file"
}
load_language() {
    if [ -f "$LANG_FILE" ]; then
        local saved_lang=$(cat "$LANG_FILE")
    fi
}
set_language() {
     local lang="$1"
     local lang_file="${DIR_REMNAWAVE}lang/${lang}.sh"
     local force_update="${2:-false}"

     unset LANG
     declare -gA LANG

     if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/lang/${lang}.sh" ]; then
         source "${LOCAL_SRC_DIR}/lang/${lang}.sh"
         return 0
     fi

     if [ "$force_update" = "true" ] || [ ! -f "$lang_file" ]; then
         mkdir -p "${DIR_REMNAWAVE}lang"
         local lang_url="${LANG_BASE_URL}/${lang}.sh"
     fi
}

load_module() {
    local module_name="$1"
    local module_type="${2:-modules}"
    local module_file="${DIR_REMNAWAVE}${module_type}/${module_name}.sh"
    local module_url="${SOURCE_BASE_URL}/src/${module_type}/${module_name}.sh"
    local force_update="${3:-false}"

    if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh" ]; then
        source "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh"
        return 0
    fi

    if [ "$force_update" = "true" ] || [ ! -f "$module_file" ]; then
        mkdir -p "${DIR_REMNAWAVE}${module_type}"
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
        (root / "src" / "lang").mkdir(parents=True)
        for language in ("en", "ru"):
            (root / "src" / "lang" / f"{language}.sh").write_text(
                "#!/bin/bash\n" + "declare -gA LANG=()\n", encoding="utf-8"
            )
        (root / "src" / "api" / "remnawave_api.sh").write_text(API_MODULE, encoding="utf-8")
        (root / "install_remnawave.sh").write_text(INSTALLER, encoding="utf-8")
        for backend in ("caddy", "nginx"):
            (root / "src" / backend / "install_panel_node.sh").write_text(
                MODULE, encoding="utf-8"
            )

        result = subprocess.run(
            [sys.executable, str(PATCHER), str(root), PINNED_COMMIT],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        patched = (root / "install_remnawave.sh").read_text(encoding="utf-8")
        assert f'SOURCE_BRANCH="{PINNED_COMMIT}"' in patched
        assert 'SOURCE_BASE_URL="https://raw.githubusercontent.com/${SOURCE_REPO}/${SOURCE_BRANCH}"' in patched
        assert 'SOURCE_BRANCH="main"' not in patched
        assert 'refs/heads/main' not in patched
        backup_url = f"https://raw.githubusercontent.com/distillium/remnawave-backup-restore/{PINNED_BACKUP_RESTORE_COMMIT}/backup-restore.sh"
        assert f'local script_url="{backup_url}"' in patched
        assert "distillium/remnawave-backup-restore/main/backup-restore.sh" not in patched
        assert 'work_dir="$(mktemp -d "/tmp/server-deployment-backup-restore.XXXXXX")"' in patched
        assert 'chmod 700 "$work_dir"' in patched
        pin_call = 'python3 "$SERVER_DEPLOYMENT_BACKUP_HELPER_PIN" "$script_file"'
        assert pin_call in patched
        assert patched.index(pin_call) < patched.index('bash "$script_file"')
        assert 'case "${SD_LANGUAGE:-}" in' in patched and 'ru*) set_language "ru" || return 1; return 0 ;;' in patched
        assert 'set_language "ru"' in patched and 'set_language "en"' in patched
        assert 'preset="${!var:-}"' in patched
        assert 'printf -v "$var" \'%s\' "$preset"' in patched
        assert patched.count("reading() {") == 1
        assert 'if [[ "$var" == "WEBSERVER_OPTION" ]]; then' in patched
        assert 'preset="${SERVER_DEPLOYMENT_WEBSERVER_OPTION:-}"' in patched
        assert "Caddy (not supported in this managed workflow)" in patched
        assert 'ERROR: pinned eGamesAPI source is missing language: %s\\n' in patched
        assert 'ERROR: pinned eGamesAPI source is missing module: %s/%s.sh\\n' in patched
        set_language_gate = patched.index("set_language()")
        module_gate = patched.index("load_module()")
        assert patched.index('if [ -n "$LOCAL_SRC_DIR" ]; then', set_language_gate) < patched.index('if [ "$force_update" = "true"', set_language_gate)
        assert patched.index('if [ -n "$LOCAL_SRC_DIR" ]; then', module_gate) < patched.index('if [ "$force_update" = "true"', module_gate)
        syntax = subprocess.run(["bash", "-n", str(root / "install_remnawave.sh")], capture_output=True, text=True)
        assert syntax.returncode == 0, syntax.stderr

        # Exercise the actual patched loader functions: when a pinned checkout
        # misses an input, neither language nor module loading may hit main/mirrors.
        network_marker = root / "network-was-called"
        for function_name, call in (
            ("set_language", 'set_language "missing"'),
            ("load_module", 'load_module "missing" "modules" "false"'),
        ):
            pattern = re.compile(
                r"(?ms)^" + re.escape(function_name) + r"\(\) \{.*?^\}$"
            )
            match = pattern.search(patched)
            assert match is not None, f"patched shell function not found: {function_name}"
            function_source = match.group(0)
            probe = "\n".join((
                "#!/bin/bash",
                "set -u",
                f"LOCAL_SRC_DIR={shlex.quote(str(root / 'src'))}",
                f"DIR_REMNAWAVE={shlex.quote(str(root / 'cache'))}/",
                f"LANG_BASE_URL={shlex.quote('https://raw.example.invalid/src/lang')}",
                f"SOURCE_BASE_URL={shlex.quote('https://raw.example.invalid')}",
                f"NETWORK_MARKER={shlex.quote(str(network_marker))}",
                "download_with_mirrors() { : > \"$NETWORK_MARKER\"; return 0; }",
                function_source,
                f"if {call}; then exit 9; fi",
                '[ ! -e "$NETWORK_MARKER" ]',
            ))
            probe_result = subprocess.run(
                ["bash", "-c", probe],
                text=True,
                capture_output=True,
                check=False,
            )
            assert probe_result.returncode == 0, probe_result.stderr
            assert not network_marker.exists()
        assert "Caddy is not supported by the Server Deployment managed workflow yet" in patched

        # Managed mode must select Nginx without consulting interactive input.
        selector_match = re.search(
            r"(?ms)^show_webserver_select\(\) \{.*?^\}",
            patched,
        )
        assert selector_match is not None
        selector_probe = "\n".join((
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            "reading() { : > " + shlex.quote(str(root / "selector-read")) + "; return 0; }",
            selector_match.group(0),
            "show_webserver_select",
            '[[ "$WEBSERVER_OPTION" == "1" ]]',
            '[ ! -e ' + shlex.quote(str(root / "selector-read")) + ' ]',
        ))
        selector_result = subprocess.run(
            ["bash", "-c", selector_probe],
            env={**os.environ, "SERVER_DEPLOYMENT_MANAGED_INSTALL": "1"},
            text=True,
            capture_output=True,
            check=False,
        )
        assert selector_result.returncode == 0, selector_result.stderr
        assert not (root / "selector-read").exists()
        assert "Install or reinstall will not be started" in patched
        assert "Reinstall cancelled before removing the existing Remnawave stack." in patched
        assert "Subscription reinstall cancelled before removing the existing service." in patched
        assert patched.index("show_webserver_select", patched.index("choose_reinstall_type")) < patched.index("reinstall_remnawave", patched.index("choose_reinstall_type"))
        assert patched.index("show_webserver_select", patched.index("choose_reinstall_type")) < patched.index("reinstall_subscription", patched.index("choose_reinstall_type"))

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

        # The pinned eGamesAPI worktree must match both its immutable commit and tree.
        remnawave_module = (ROOT / "modules" / "02-remnawave.sh").read_text(encoding="utf-8")
        assert 'readonly EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"' in remnawave_module
        assert 'readonly EGAMES_TREE_SHA="1d489eea6bbcc9744896c0f40436302b7c829ab8"' in remnawave_module
        assert "HEAD^{tree}" in remnawave_module
        assert '[[ "$actual_tree" == "$EGAMES_TREE_SHA" ]]' in remnawave_module
        # The pinned eGamesAPI worktree must match both its immutable commit and tree.
        remnawave_module = (ROOT / "modules" / "02-remnawave.sh").read_text(encoding="utf-8")
        assert 'readonly EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"' in remnawave_module
        assert 'readonly EGAMES_TREE_SHA="1d489eea6bbcc9744896c0f40436302b7c829ab8"' in remnawave_module
        assert "HEAD^{tree}" in remnawave_module
        assert '[[ "$actual_tree" == "$EGAMES_TREE_SHA" ]]' in remnawave_module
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
        assert 'SERVER_DEPLOYMENT_BACKUP_HELPER_PIN="$SD_ROOT/lib/backup-restore-source-pin.py"' in wrapper
        assert "export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE SERVER_DEPLOYMENT_API_HELPER SERVER_DEPLOYMENT_SECRET_HELPER SERVER_DEPLOYMENT_BACKUP_HELPER_PIN" in wrapper

        # A caller cannot inject an arbitrary ref or a mutable branch name.
        (root / "install_remnawave.sh").write_text(INSTALLER, encoding="utf-8")
        invalid_pin = subprocess.run(
            [sys.executable, str(PATCHER), str(root), "main"],
            text=True,
            capture_output=True,
            check=False,
        )
        assert invalid_pin.returncode == 2
        assert "invalid pinned eGamesAPI source commit" in invalid_pin.stderr
        assert (root / "install_remnawave.sh").read_text(encoding="utf-8") == INSTALLER

        # Missing bundled languages fail closed rather than falling back to main.
        (root / "src" / "lang" / "ru.sh").unlink()
        missing_language = subprocess.run(
            [sys.executable, str(PATCHER), str(root), PINNED_COMMIT],
            text=True,
            capture_output=True,
            check=False,
        )
        assert missing_language.returncode == 2
        assert "Required pinned language source missing: src/lang/ru.sh" in missing_language.stderr
        (root / "src" / "lang" / "ru.sh").write_text(
            "#!/bin/bash\n" + "declare -gA LANG=()\n", encoding="utf-8"
        )

        # The source branch itself is an exact anchor. A changed upstream
        # default must fail closed rather than silently restore mutable main.
        (root / "install_remnawave.sh").write_text(
            INSTALLER.replace('SOURCE_BRANCH="main"', 'SOURCE_BRANCH="dev"'),
            encoding="utf-8",
        )
        drift = subprocess.run(
            [sys.executable, str(PATCHER), str(root), PINNED_COMMIT],
            text=True,
            capture_output=True,
            check=False,
        )
        assert drift.returncode != 0
        assert "expected exactly one patch anchor" in drift.stderr

        # Other upstream patch anchors remain strict as well.
        (root / "install_remnawave.sh").write_text(
            INSTALLER.replace('read -rp " $(question "$prompt")" "$var"', "read changed"),
            encoding="utf-8",
        )
        result = subprocess.run(
            [sys.executable, str(PATCHER), str(root), PINNED_COMMIT],
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode != 0
        assert "expected exactly one patch anchor" in result.stderr

    # Diagnostics respect the same SD_LANGUAGE selected by the installer.
    for language, expected in (
        ("ru", "Использование: egamesapi-prefill.py <закреплённый-каталог-eGamesAPI>"),
        ("ru_RU", "Использование: egamesapi-prefill.py <закреплённый-каталог-eGamesAPI>"),
        ("en", "Usage: egamesapi-prefill.py <pinned-eGamesAPI-checkout>"),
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
