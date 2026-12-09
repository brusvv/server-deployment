#!/usr/bin/env python3
"""Regression tests for the temporary eGamesAPI language/domain prefill patch."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHER = ROOT / "lib" / "egamesapi-prefill.py"

INSTALLER = '''#!/bin/bash
SCRIPT_VERSION="9.9.9"
load_language() {
    if [ -f "$LANG_FILE" ]; then
        local saved_lang=$(cat "$LANG_FILE")
    fi
}
reading() {
    read -rp " $(question "$1")" "$2"
}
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

MODULE = '''install_panel_node() {
    reading "Panel domain" PANEL_DOMAIN
    reading "Subscription domain" SUB_DOMAIN
    reading "Node domain" SELFSTEAL_DOMAIN
}
'''


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="egamesapi-prefill-test-") as tmp:
        root = pathlib.Path(tmp)
        (root / "src" / "caddy").mkdir(parents=True)
        (root / "src" / "nginx").mkdir(parents=True)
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
        assert 'if [[ "${SD_LANGUAGE:-}" == "en" || "${SD_LANGUAGE:-}" == "ru" ]]' in patched
        assert 'set_language "$SD_LANGUAGE"' in patched
        assert 'preset="${!var:-}"' in patched
        assert 'printf -v "$var" \'%s\' "$preset"' in patched
        assert patched.count("reading() {") == 1
        assert "WEBSERVER_OPTION=1" in patched
        assert "Nginx selected automatically (required by Server Deployment)." in patched
        assert "2. Caddy" not in patched

        # The Server Deployment wrapper must localize its own prompts and map
        # the public config key SUBSCRIPTION_DOMAIN to eGamesAPI's SUB_DOMAIN.
        wrapper = (ROOT / "modules" / "02-remnawave.sh").read_text(encoding="utf-8")
        assert 'if [[ "${SD_LANGUAGE:-ru}" == "ru" ]]' in wrapper
        assert "Домен панели Remnawave" in wrapper
        assert "Домен страницы подписок" in wrapper
        assert "Домен Node Selfsteal" in wrapper
        assert 'SUB_DOMAIN="$SUBSCRIPTION_DOMAIN"' in wrapper
        assert "export PANEL_DOMAIN SUB_DOMAIN SELFSTEAL_DOMAIN SD_LANGUAGE" in wrapper

        # The patcher accepts the version resolved from upstream; it does not pin 3.8.4.
        assert "Detected eGamesAPI installer version 9.9.9." in result.stdout

        # A missing version must still fail closed.
        (root / "install_remnawave.sh").write_text(patched.replace('SCRIPT_VERSION="9.9.9"', "VERSION_UNAVAILABLE"), encoding="utf-8")
        missing_version = subprocess.run(
            [sys.executable, str(PATCHER), str(root)],
            text=True, capture_output=True, check=False,
        )
        assert missing_version.returncode != 0
        assert "without a parseable SCRIPT_VERSION" in missing_version.stderr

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

    print("eGamesAPI prefill patch regression passed.")


if __name__ == "__main__":
    main()
