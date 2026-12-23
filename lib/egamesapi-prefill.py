#!/usr/bin/env python3
"""Apply narrow, verified compatibility patches to the pinned eGamesAPI installer.

The upstream checkout is temporary. This helper never edits the eGamesAPI
repository or the user's installed copy; it only adjusts the fetched worktree.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys


def _message(english: str, russian: str) -> str:
    return russian if os.environ.get("SD_LANGUAGE", "en").lower().startswith("ru") else english


SOURCE_CONFIG_OLD = '''SOURCE_REPO="eGamesAPI/remnawave-reverse-proxy"
SOURCE_BRANCH="main"
SOURCE_BASE_URL="https://raw.githubusercontent.com/${SOURCE_REPO}/refs/heads/${SOURCE_BRANCH}"'''

BACKUP_RESTORE_COMMIT = "68cb909eb74da1c98f0a74578ea48724441a58b2"
BACKUP_RESTORE_OLD = '''run_backup_restore() {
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
}'''
BACKUP_RESTORE_NEW = '''run_backup_restore() {
    local script_url="https://raw.githubusercontent.com/distillium/remnawave-backup-restore/68cb909eb74da1c98f0a74578ea48724441a58b2/backup-restore.sh"
    local work_dir script_file run_status=0

    work_dir="$(mktemp -d "/tmp/server-deployment-backup-restore.XXXXXX")" || {
        echo "Could not create a private backup/restore helper directory." >&2
        return 1
    }
    if ! chmod 700 "$work_dir"; then
        rm -rf -- "$work_dir"
        return 1
    fi
    script_file="$work_dir/backup-restore.sh"

    # Verify both independent downloads before editing or executing the helper.
    if ! download_script_verified "$script_url" "$script_file" "/bin/bash"; then
        rm -f "$script_file"
        rm -rf -- "$work_dir"
        echo -e "${COLOR_RED}${LANG[BACKUP_SCRIPT_UNVERIFIED]}${COLOR_RESET}"
        return 1
    fi

    if [[ -z "${SERVER_DEPLOYMENT_BACKUP_HELPER_PIN:-}" || ! -s "$SERVER_DEPLOYMENT_BACKUP_HELPER_PIN" ]]; then
        rm -f "$script_file"
        rm -rf -- "$work_dir"
        echo "Server Deployment backup/restore source pin helper is unavailable; refusing to run." >&2
        return 1
    fi
    if ! python3 "$SERVER_DEPLOYMENT_BACKUP_HELPER_PIN" "$script_file"; then
        rm -f "$script_file"
        rm -rf -- "$work_dir"
        echo "Could not pin backup/restore helper self-update URL; refusing to run." >&2
        return 1
    fi
    if ! chmod +x "$script_file"; then
        rm -rf -- "$work_dir"
        return 1
    fi

    bash "$script_file" || run_status=$?
    rm -rf -- "$work_dir"
    return "$run_status"
}'''


def pinned_source_config(source_commit: str) -> str:
    return (
        'SOURCE_REPO="eGamesAPI/remnawave-reverse-proxy"\n'
        f'SOURCE_BRANCH="{source_commit}"\n'
        'SOURCE_BASE_URL="https://raw.githubusercontent.com/${SOURCE_REPO}/${SOURCE_BRANCH}"'
    )


LANGUAGE_OLD = '''load_language() {
    if [ -f "$LANG_FILE" ]; then'''
LANGUAGE_NEW = '''load_language() {
    # Server Deployment passes its selected language explicitly. Keep the
    # upstream saved-language behavior when no supported value is supplied.
    case "${SD_LANGUAGE:-}" in
        en*) set_language "en" || return 1; return 0 ;;
        ru*) set_language "ru" || return 1; return 0 ;;
    esac
    if [ -f "$LANG_FILE" ]; then'''


SET_LANGUAGE_SOURCE_OLD = '''     if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/lang/${lang}.sh" ]; then
         source "${LOCAL_SRC_DIR}/lang/${lang}.sh"
         return 0
     fi
'''
SET_LANGUAGE_SOURCE_NEW = SET_LANGUAGE_SOURCE_OLD + '''     if [ -n "$LOCAL_SRC_DIR" ]; then
         printf "ERROR: pinned eGamesAPI source is missing language: %s\\n" "$lang" >&2
         return 1
     fi
'''

LOAD_MODULE_SOURCE_OLD = '''    if [ -n "$LOCAL_SRC_DIR" ] && [ -f "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh" ]; then
        source "${LOCAL_SRC_DIR}/${module_type}/${module_name}.sh"
        return 0
    fi
'''
LOAD_MODULE_SOURCE_NEW = LOAD_MODULE_SOURCE_OLD + '''    if [ -n "$LOCAL_SRC_DIR" ]; then
        printf "ERROR: pinned eGamesAPI source is missing module: %s/%s.sh\\n" "$module_type" "$module_name" >&2
        return 1
    fi
'''

READING_OLD = '''reading() {
    read -rp " $(question "$1")" "$2"
}'''
READING_NEW = '''reading() {
    local prompt="$1" var="$2" preset=""
    # Menu choices must be read afresh: a Caddy rejection rewrites the
    # current WEBSERVER_OPTION to zero and must not stick on the next visit.
    if [[ "$var" == "WEBSERVER_OPTION" ]]; then
        preset="${SERVER_DEPLOYMENT_WEBSERVER_OPTION:-}"
    else
        preset="${!var:-}"
    fi
    if [[ -n "$preset" ]]; then
        printf ' %s %s\\n' "$(question "$prompt")" "$preset"
        printf -v "$var" '%s' "$preset"
        return 0
    fi
    read -rp " $(question "$prompt")" "$var"
}'''


WEB_SERVER_SELECT_OLD = '''# Web server selection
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
'''
WEB_SERVER_SELECT_NEW = '''# Server Deployment's managed installer path currently supports Nginx only.
# Caddy is rejected before install or reinstall because the post-install
# container audit and hardening acceptance are Nginx-specific.
show_webserver_select() {
    if [[ "${SERVER_DEPLOYMENT_MANAGED_INSTALL:-}" == "1" ]]; then
        WEBSERVER_OPTION=1
        echo "Managed installation: Nginx is enforced by the immutable OCI dependency lock."
        return 0
    fi
    echo -e ""
    echo -e "${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}1. Nginx (supported by Server Deployment)${COLOR_RESET}"
    echo -e "${COLOR_YELLOW}2. Caddy (not supported in this managed workflow)${COLOR_RESET}"
    echo -e ""
    echo -e "${COLOR_YELLOW}0. ${LANG[EXIT]}${COLOR_RESET}"
    echo -e ""
    reading "${LANG[SELECT_WEBSERVER_PROMPT]}" WEBSERVER_OPTION
    if [[ "$WEBSERVER_OPTION" == "2" ]]; then
        if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then
            echo -e "${COLOR_RED}Caddy пока не поддерживается в управляемом сценарии Server Deployment. Установка или переустановка не будет запущена.${COLOR_RESET}" >&2
        else
            echo -e "${COLOR_RED}Caddy is not supported by the Server Deployment managed workflow yet. Install or reinstall will not be started.${COLOR_RESET}" >&2
        fi
        WEBSERVER_OPTION="0"
    fi
}
'''

REINSTALL_REMNAWAVE_OLD = '''                    reinstall_remnawave
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
'''
REINSTALL_REMNAWAVE_NEW = '''                    # Select and validate the reverse proxy before destructive reinstall.
                    show_webserver_select
                    if [[ "$WEBSERVER_OPTION" != "1" ]]; then
                        echo "Reinstall cancelled before removing the existing Remnawave stack." >&2
                        return 0
                    fi
                    reinstall_remnawave
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
'''

REINSTALL_SUBSCRIPTION_OLD = '''                    reinstall_subscription
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
                    show_webserver_select
'''
REINSTALL_SUBSCRIPTION_NEW = '''                    # Select and validate the reverse proxy before removing subscription services.
                    show_webserver_select
                    if [[ "$WEBSERVER_OPTION" != "1" ]]; then
                        echo "Subscription reinstall cancelled before removing the existing service." >&2
                        return 0
                    fi
                    reinstall_subscription
                    if [ ! -f ${DIR_REMNAWAVE}install_packages ]; then
                        install_packages
                    fi
'''

API_TOKEN_OLD = '''    # Create API token for subscription page
    create_api_token "$domain_url" "$token" "$target_dir"
'''
SECRET_KEY_OLD = '''    sed -i "s|SECRET_KEY=\\\"PUBLIC KEY FROM REMNAWAVE-PANEL\\\"|SECRET_KEY=\\\"$pubkey\\\"|g" "$target_dir/docker-compose.yml"
'''
SECRET_KEY_NEW = '''    # The upstream sed replacement wraps JSON in literal quotes inside the
    # Compose list item. Use a YAML-safe encoder and validate the Panel key.
    if [[ -z "${SERVER_DEPLOYMENT_SECRET_HELPER:-}" || ! -s "$SERVER_DEPLOYMENT_SECRET_HELPER" ]]; then
        echo "ERROR: Server Deployment Node secret helper is unavailable." >&2
        return 1
    fi
    if ! printf '%s' "$pubkey" | python3 "$SERVER_DEPLOYMENT_SECRET_HELPER" "$target_dir/docker-compose.yml"; then
        echo "ERROR: Remnawave returned an invalid Node SECRET_KEY." >&2
        return 1
    fi
'''

API_TOKEN_NEW = '''    # Create API token for subscription page
    create_api_token "$domain_url" "$token" "$target_dir"

    # Create the single least-privilege Server Deployment token while the
    # one-time ADMIN JWT is still in memory. Do not reuse eGamesAPI's own
    # wildcard remnawave-reverse-proxy token for this integration.
    local sd_was_xtrace=0
    [[ "$-" == *x* ]] && sd_was_xtrace=1
    set +x
    if [[ -n "${SERVER_DEPLOYMENT_API_HELPER:-}" && -s "$SERVER_DEPLOYMENT_API_HELPER" ]]; then
        if ! printf '%s\\n' "$token" | python3 "$SERVER_DEPLOYMENT_API_HELPER" configure-from-admin-jwt --url "http://$domain_url"; then
            echo "WARNING: Server Deployment API token was not provisioned; configure it later from Manage server → API." >&2
        fi
    else
        echo "WARNING: Server Deployment API helper is unavailable; configure its token later from Manage server → API." >&2
    fi
    [[ "$sd_was_xtrace" -eq 1 ]] && set -x
'''



def replace_once(path: pathlib.Path, old: str, new: str) -> None:
    content = path.read_text(encoding="utf-8")
    count = content.count(old)
    if count != 1:
        raise RuntimeError(
            f"{path}: expected exactly one patch anchor, found {count}; "
            "upstream source may have changed"
        )
    path.write_text(content.replace(old, new, 1), encoding="utf-8")


def main() -> int:
    if len(sys.argv) != 3:
        print(_message(
            "Usage: egamesapi-prefill.py <pinned-eGamesAPI-checkout> <40-character-pinned-source-commit>",
            "Использование: egamesapi-prefill.py <закреплённый-каталог-eGamesAPI> <40-символьный-коммит-источника>",
        ), file=sys.stderr)
        return 2

    root = pathlib.Path(sys.argv[1]).resolve()
    source_commit = sys.argv[2]
    if re.fullmatch(r"[0-9a-f]{40}", source_commit) is None:
        print(_message(
            "Refusing an invalid pinned eGamesAPI source commit; expected 40 lowercase hexadecimal characters.",
            "Отказ: неверный закреплённый коммит eGamesAPI; требуется 40 строчных шестнадцатеричных символов.",
        ), file=sys.stderr)
        return 2
    installer = root / "install_remnawave.sh"
    if not installer.is_file() or not (root / "src").is_dir():
        print(_message("Invalid eGamesAPI checkout: installer or src directory missing", "Некорректный checkout eGamesAPI: отсутствует установщик или каталог src."), file=sys.stderr)
        return 2


    # Both supported languages must be present in the pinned checkout. When
    # LOCAL_SRC_DIR is set, no language/module may fall back to mutable main.
    for language in ("en", "ru"):
        language_path = root / "src" / "lang" / f"{language}.sh"
        if not language_path.is_file():
            print(_message(
                f"Required pinned language source missing: src/lang/{language}.sh",
                f"В закреплённом источнике отсутствует язык: src/lang/{language}.sh",
            ), file=sys.stderr)
            return 2
        try:
            language_source = language_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            print(_message(f"Could not read pinned language source: {exc}", f"Не удалось прочитать закреплённый файл языка: {exc}"), file=sys.stderr)
            return 2
        if not language_source.startswith("#!/bin/bash\n") or "declare -gA LANG" not in language_source:
            print(_message(
                f"Pinned language source failed its content contract: src/lang/{language}.sh",
                f"Закреплённый файл языка не прошёл проверку содержимого: src/lang/{language}.sh",
            ), file=sys.stderr)
            return 2

    source = installer.read_text(encoding="utf-8")
    if 'SCRIPT_VERSION="3.8.4"' not in source:
        print(_message("Refusing to patch an unexpected eGamesAPI version.", "Отказ: версия eGamesAPI не совпадает с ожидаемой; патч не применён."), file=sys.stderr)
        return 2

    # Verify the selected combined-install mode still asks for these exact
    # variable names. The generic reader only consumes variables we export.
    for relative in ("src/caddy/install_panel_node.sh", "src/nginx/install_panel_node.sh"):
        path = root / relative
        if not path.is_file():
            print(_message(f"Required upstream module missing: {relative}", f"В upstream отсутствует обязательный модуль: {relative}"), file=sys.stderr)
            return 2
        module = path.read_text(encoding="utf-8")
        for variable in ("PANEL_DOMAIN", "SUB_DOMAIN", "SELFSTEAL_DOMAIN"):
            if f' {variable}' not in module:
                print(_message(f"Expected {variable} prompt not found in {relative}", f"В {relative} не найден ожидаемый запрос переменной {variable}"), file=sys.stderr)
                return 2

    try:
        replace_once(installer, SOURCE_CONFIG_OLD, pinned_source_config(source_commit))
        replace_once(installer, BACKUP_RESTORE_OLD, BACKUP_RESTORE_NEW)
        replace_once(installer, LANGUAGE_OLD, LANGUAGE_NEW)
        replace_once(installer, SET_LANGUAGE_SOURCE_OLD, SET_LANGUAGE_SOURCE_NEW)
        replace_once(installer, LOAD_MODULE_SOURCE_OLD, LOAD_MODULE_SOURCE_NEW)
        replace_once(installer, READING_OLD, READING_NEW)
        replace_once(installer, WEB_SERVER_SELECT_OLD, WEB_SERVER_SELECT_NEW)
        replace_once(installer, REINSTALL_REMNAWAVE_OLD, REINSTALL_REMNAWAVE_NEW)
        replace_once(installer, REINSTALL_SUBSCRIPTION_OLD, REINSTALL_SUBSCRIPTION_NEW)
        for relative in ("src/caddy/install_panel_node.sh", "src/nginx/install_panel_node.sh"):
            replace_once(root / relative, API_TOKEN_OLD, API_TOKEN_NEW)
        replace_once(root / "src/api/remnawave_api.sh", SECRET_KEY_OLD, SECRET_KEY_NEW)
    except (OSError, RuntimeError) as exc:
        print(_message(f"Could not safely patch pinned eGamesAPI installer: {exc}", f"Не удалось безопасно изменить закреплённый установщик eGamesAPI: {exc}"), file=sys.stderr)
        return 1

    print(_message("Applied immutable eGamesAPI source pin and verified compatibility patches.", "Закреплён commit источника eGamesAPI и применены проверки совместимости."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
