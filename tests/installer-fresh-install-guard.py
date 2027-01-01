#!/usr/bin/env python3
"""Regressions for interactive fresh-install admission and optional Backup policy."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]


def fixture_run(
    profile_relative: str,
    *,
    guard_status: int = 0,
    backup_status: int = 0,
    fail_stage: str = "",
    fail_code: int = 42,
) -> tuple[int, list[str], str, str]:
    with tempfile.TemporaryDirectory(prefix="installer-fresh-guard-") as raw:
        root = pathlib.Path(raw)
        for directory in ("installer", "installer/lang", "lib", "config", "profiles/test"):
            (root / directory).mkdir(parents=True, exist_ok=True)

        (root / "installer" / "main.sh").write_bytes(
            (ROOT / "installer" / "main.sh").read_bytes()
        )
        (root / "installer" / "lang" / "en.sh").write_text("", encoding="utf-8")
        profile = root / "profiles" / "test" / "profile.sh"
        profile.write_bytes((ROOT / profile_relative).read_bytes())

        state_dir = pathlib.Path("/tmp") / f"sd-installer-fresh-guard-{os.getpid()}-{root.name}"
        for name in ("common.sh", "config.sh", "durable_fs.py",
                     "journal_redaction.py", "installer_execution_journal.py",
                     "installer_execution_journal_cli.py"):
            shutil.copy(ROOT / "lib" / name, root / "lib" / name)
        (root / "config" / "ports.env").write_text(
            'PUBLIC_HTTP_PORT="80"\nPUBLIC_HTTPS_PORT="443"\n'
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8"
        )
        (root / "config" / "services.env").write_text(
            f'BACKUP_DIR="/tmp/unused-backups"\nSTATE_DIR="{state_dir}"\n', encoding="utf-8"
        )
        events = root / "events.log"
        domains = root / "config" / "domains.env"
        original_domains = 'PANEL_DOMAIN="preserve-me.example.com"\n'
        domains.write_text(original_domains, encoding="utf-8")

        menu = r'''#!/usr/bin/env bash
_menu_load_language() { SD_LANGUAGE=en; export SD_LANGUAGE; return 0; }
_menu_t() { printf '%s' "$1"; }
_menu_style() { :; }
_menu_reset() { :; }
_menu_warn() { printf 'WARN: %s\n' "$*" >&2; }
installer_menu_main() { return 0; }
installer_menu_select_profile() { INSTALL_PROFILE_FILE="$PROFILE_FILE"; return 0; }
installer_menu_confirm_profile() { return 0; }
'''
        (root / "installer" / "menu.sh").write_text(menu, encoding="utf-8")

        wizard = r'''#!/usr/bin/env bash
installer_domain_wizard() {
  printf 'wizard\n' >> "$EVENTS"
  printf 'wizard-mutated\n' >> "$1"
  return 0
}
'''
        (root / "installer" / "domain-wizard.sh").write_text(wizard, encoding="utf-8")

        guard = r'''#!/usr/bin/env bash
egamesapi_install_state_check() {
  printf 'guard\n' >> "$EVENTS"
  return "${FAKE_GUARD_STATUS:-0}"
}
'''
        (root / "lib" / "egamesapi-install-state.sh").write_text(guard, encoding="utf-8")

        fake_install = r'''#!/usr/bin/env bash
set -Eeuo pipefail
stage="${3:-missing}"
printf 'stage:%s\n' "$stage" >> "$EVENTS"
if [[ "$stage" == backup && "${FAKE_BACKUP_STATUS:-0}" != 0 ]]; then
  exit "$FAKE_BACKUP_STATUS"
fi
if [[ "$stage" == "${FAKE_FAIL_STAGE:-__never__}" ]]; then
  exit "${FAKE_FAIL_CODE:-42}"
fi
exit 0
'''
        (root / "install.sh").write_text(fake_install, encoding="utf-8")

        env = os.environ.copy()
        env.update({
            "EVENTS": str(events),
            "PROFILE_FILE": str(profile),
            "FAKE_GUARD_STATUS": str(guard_status),
            "FAKE_BACKUP_STATUS": str(backup_status),
            "FAKE_FAIL_STAGE": fail_stage,
            "FAKE_FAIL_CODE": str(fail_code),
            "STATE_DIR": str(state_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        command = ["bash", str(root / "installer" / "main.sh")]
        if os.geteuid() != 0:
            if not shutil.which("sudo"):
                raise AssertionError("This installer regression requires root or passwordless sudo.")
            assignments = [
                f"{key}={env[key]}"
                for key in (
                    "EVENTS", "PROFILE_FILE", "FAKE_GUARD_STATUS",
                    "FAKE_BACKUP_STATUS", "FAKE_FAIL_STAGE", "FAKE_FAIL_CODE", "STATE_DIR", "PYTHONDONTWRITEBYTECODE",
                )
            ]
            command = ["sudo", "-n", "env", *assignments, *command]

        result = subprocess.run(
            command,
            env=env,
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        lines = events.read_text(encoding="utf-8").splitlines() if events.exists() else []
        if os.geteuid() == 0:
            shutil.rmtree(state_dir, ignore_errors=True)
        else:
            subprocess.run(["sudo", "-n", "rm", "-rf", "--", str(state_dir)],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return result.returncode, lines, result.stdout + result.stderr, domains.read_text(encoding="utf-8")


def main() -> None:
    main_source = (ROOT / "installer" / "main.sh").read_text(encoding="utf-8")
    root_check = main_source.index('if [[ "${EUID:-$(id -u)}" != 0 ]]; then')
    guard_source = main_source.index('source "$ROOT_DIR/lib/egamesapi-install-state.sh"')
    guard_call = main_source.index("egamesapi_install_state_check")
    wizard_call = main_source.index('installer_domain_wizard "$ROOT_DIR/config/domains.env"')
    assert root_check < guard_source < guard_call < wizard_call, (
        "root check and fail-closed profile guard must precede the Domain Wizard"
    )

    # RECOVERY_REQUIRED preserves the helper's exact status and prevents every
    # mutating phase, including a write to config/domains.env.
    code, events, output, domain_content = fixture_run(
        "profiles/remnawave-standard/profile.sh", guard_status=20
    )
    assert code == 20, (code, output)
    assert events == ["guard"], events
    assert domain_content == 'PANEL_DOMAIN="preserve-me.example.com"\n', domain_content
    assert "RECOVERY_REQUIRED" not in output or "guard" in events

    # Backup's clean-host exit 10 is rendered as SKIPPED for both Standard and
    # Extended, and later mandatory stages continue.
    for profile in (
        "profiles/remnawave-standard/profile.sh",
        "profiles/remnawave-extended/profile.sh",
    ):
        code, events, output, _ = fixture_run(profile, backup_status=10)
        assert code == 0, (profile, code, output)
        assert events[:3] == ["guard", "wizard", "stage:preflight"], (profile, events, output)
        assert "stage:backup" in events, (profile, events)
        assert "Stage Backup: skipped (optional)." in output, (profile, output)
        assert "stage:system" in events, (profile, events)

    # A mandatory stage failure still stops the profile immediately.
    code, events, output, _ = fixture_run(
        "profiles/remnawave-standard/profile.sh",
        fail_stage="system",
        fail_code=42,
    )
    assert code == 42, (code, output)
    assert events[-1] == "stage:system" and "stage:remnawave" not in events, events
    assert "Stage System preparation exited with code 42; installation stopped." in output, output

    # Cascade Entry intentionally has no eGamesAPI stage or Domain Wizard, so
    # it does not run the full profile guard.
    code, events, output, _ = fixture_run("profiles/remnawave-cascade/entry.sh")
    assert code == 0, (code, output)
    assert not any(item in {"guard", "wizard"} for item in events), events

    # Keep both the direct CLI's full-run guard and the independent final
    # eGamesAPI hand-off check. Single-stage CLI calls are explicitly lower-level.
    cli = (ROOT / "install.sh").read_text(encoding="utf-8")
    cli_guard = 'if [[ "$MODE" == "run" && ( "$STAGE" == "all" || "$STAGE" == "remnawave" ) ]]; then'
    assert cli_guard in cli, "direct --run and --run --stage remnawave must keep the profile guard"
    module = (ROOT / "modules" / "02-remnawave.sh").read_text(encoding="utf-8")
    module_guard = module.index("egamesapi_install_state_check")
    module_confirm = module.index('confirm "$ui_confirm"')
    assert module_guard < module_confirm, "module must re-check immediately before eGamesAPI hand-off"

    docs = (ROOT / "docs" / "03_workstreams" / "remnawave" / "INSTALLATION_PROFILES.md").read_text(encoding="utf-8")
    for fragment in ("--check", "--configure-bridge", "./install.sh backup", "--run --stage system", "--run --stage remnawave"):
        assert fragment in docs, f"direct CLI guard boundary is undocumented: {fragment}"

    print("Interactive fresh-install guard and optional Backup regressions passed.")


if __name__ == "__main__":
    main()
