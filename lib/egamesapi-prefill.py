#!/usr/bin/env python3
"""Apply narrow, verified compatibility patches to the latest resolved eGamesAPI installer.

The upstream checkout is temporary. This helper never edits the eGamesAPI
repository or the user's installed copy; it only adjusts the fetched worktree.
"""
from __future__ import annotations

import pathlib
import re
import sys


LANGUAGE_OLD = '''load_language() {
    if [ -f "$LANG_FILE" ]; then'''
LANGUAGE_NEW = '''load_language() {
    # Server Deployment passes its selected language explicitly. Keep the
    # upstream saved-language behavior when no supported value is supplied.
    if [[ "${SD_LANGUAGE:-}" == "en" || "${SD_LANGUAGE:-}" == "ru" ]]; then
        set_language "$SD_LANGUAGE"
        return 0
    fi
    if [ -f "$LANG_FILE" ]; then'''

READING_OLD = '''reading() {
    read -rp " $(question "$1")" "$2"
}'''
READING_NEW = '''reading() {
    local prompt="$1" var="$2" preset=""
    preset="${!var:-}"
    if [[ -n "$preset" ]]; then
        printf ' %s %s\\n' "$(question "$prompt")" "$preset"
        printf -v "$var" '%s' "$preset"
        return 0
    fi
    read -rp " $(question "$prompt")" "$var"
}'''

WEBSERVER_OLD = "show_webserver_select() {\n    echo -e \"\"\n    echo -e \"${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}\"\n    echo -e \"\"\n    echo -e \"${COLOR_YELLOW}1. Nginx${COLOR_RESET}\"\n    echo -e \"${COLOR_YELLOW}2. Caddy${COLOR_RESET}\"\n    echo -e \"\"\n    echo -e \"${COLOR_YELLOW}0. ${LANG[EXIT]}${COLOR_RESET}\"\n    echo -e \"\"\n    reading \"${LANG[SELECT_WEBSERVER_PROMPT]}\" WEBSERVER_OPTION\n}"
WEBSERVER_NEW = "show_webserver_select() {\n    # Server Deployment post-install audits and hardening target remnawave-nginx.\n    # Caddy is not supported by this wrapper; select the compatible backend explicitly.\n    WEBSERVER_OPTION=1\n    echo -e \"${COLOR_GREEN}${LANG[SELECT_WEBSERVER_TITLE]}${COLOR_RESET}\"\n    echo -e \"${COLOR_YELLOW}Nginx selected automatically (required by Server Deployment).${COLOR_RESET}\"\n}"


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
    if len(sys.argv) != 2:
        print("Usage: egamesapi-prefill.py <latest-eGamesAPI-checkout>", file=sys.stderr)
        return 2

    root = pathlib.Path(sys.argv[1]).resolve()
    installer = root / "install_remnawave.sh"
    if not installer.is_file() or not (root / "src").is_dir():
        print("Invalid eGamesAPI checkout: installer or src directory missing", file=sys.stderr)
        return 2

    source = installer.read_text(encoding="utf-8")
    version_match = re.search(r"""(?m)^SCRIPT_VERSION\s*=\s*["']([^"']+)["']\s*$""", source)
    if not version_match:
        print("Refusing to patch eGamesAPI installer without a parseable SCRIPT_VERSION", file=sys.stderr)
        return 2
    print(f"Detected eGamesAPI installer version {version_match.group(1)}.")

    # Verify the selected combined-install mode still asks for these exact
    # variable names. The generic reader only consumes variables we export.
    for relative in ("src/caddy/install_panel_node.sh", "src/nginx/install_panel_node.sh"):
        path = root / relative
        if not path.is_file():
            print(f"Required upstream module missing: {relative}", file=sys.stderr)
            return 2
        module = path.read_text(encoding="utf-8")
        for variable in ("PANEL_DOMAIN", "SUB_DOMAIN", "SELFSTEAL_DOMAIN"):
            if f' {variable}' not in module:
                print(f"Expected {variable} prompt not found in {relative}", file=sys.stderr)
                return 2

    try:
        replace_once(installer, LANGUAGE_OLD, LANGUAGE_NEW)
        replace_once(installer, READING_OLD, READING_NEW)
        replace_once(installer, WEBSERVER_OLD, WEBSERVER_NEW)
    except (OSError, RuntimeError) as exc:
        print(f"Could not safely patch latest eGamesAPI installer: {exc}", file=sys.stderr)
        return 1

    print("Applied verified eGamesAPI language/domain prefill compatibility patch.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
