#!/usr/bin/env python3
"""Static source-contract checks for critical installer safety and hand-off behavior.

These checks intentionally remain source-level contracts. They do not replace
PTY, disposable-VM, or live integration acceptance.
"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    target = ROOT / path
    if not target.is_file():
        raise AssertionError(f"missing source file: {path}")
    return target.read_text(encoding="utf-8")


def require(path: str, fragment: str, reason: str) -> None:
    source = read(path)
    if fragment not in source:
        raise AssertionError(f"{reason}: expected {fragment!r} in {path}")


def require_order(path: str, fragments: list[str], reason: str) -> None:
    source = read(path)
    cursor = 0
    for fragment in fragments:
        position = source.find(fragment, cursor)
        if position < 0:
            raise AssertionError(f"{reason}: missing or out of order {fragment!r} in {path}")
        cursor = position + len(fragment)


def main() -> None:
    # Mandatory stages must fail closed when the operator declines.
    require("modules/01-system.sh", "gettext-base python3", "required system packages must remain explicit")
    require("modules/01-system.sh", "apt-get -o Dpkg::Use-Pty=0 update -qq", "system package output must remain compact")
    require("installer/main.sh", "_installer_stage_header", "profile stages must have a consistent numbered heading")
    require("installer/main.sh", "bar_width=10", "profile runner must display per-stage progress")
    require("installer/main.sh", "Stage $stage: completed.", "profile runner must localize stage results to English")
    require("installer/main.sh", "Результат этапа $stage: успешно.", "profile runner must retain Russian stage results")
    require("modules/02-remnawave.sh", 'ui_path_value="Ваш выбор: 1 → 1"', "Russian eGamesAPI navigation path must be explicit")
    require("modules/02-remnawave.sh", 'ui_path_value="Selection: 1 → 1"', "English eGamesAPI navigation path must be explicit")
    require("modules/02-remnawave.sh", '_ui_color "1;36" "$ui_path_value"', "eGamesAPI navigation path must be highlighted")
    require("modules/02-remnawave.sh", "1 → 1", "eGamesAPI single-host menu path must be unambiguous")
    require("modules/02-remnawave.sh", 'confirm "$ui_confirm" || die "$ui_declined"', "eGamesAPI install must be confirmed")
    require("modules/02-remnawave.sh", 'ui_declined="eGamesAPI installation was not confirmed."', "English eGamesAPI decline message must remain available")
    require("modules/02-remnawave.sh", 'ui_declined="Установка eGamesAPI не подтверждена."', "Russian eGamesAPI decline message must remain available")
    require("modules/02-remnawave.sh", 'EGAMES_BRANCH="main"', "eGamesAPI must resolve the current upstream branch")
    require("modules/02-remnawave.sh", 'fetch --quiet --depth 1 origin "refs/heads/$EGAMES_BRANCH"', "eGamesAPI must fetch latest upstream HEAD rather than a pinned commit")
    require("modules/02-remnawave.sh", 'actual_commit="$(git -C "$work_dir" rev-parse HEAD)"', "resolved eGamesAPI commit must be captured")
    require("modules/02-remnawave.sh", 'write_component_state "verified"', "resolved eGamesAPI version and image provenance must be persisted")

    # Post-install checks and TTY hand-off contracts.
    require("modules/02-remnawave.sh", "remnawave-container-audit.sh", "Remnawave container audit must be invoked")
    require("modules/11-remnawave-api.sh", "lib/remnawave_api.py", "shared API stage must call the common token manager")
    require("modules/11-remnawave-api.sh", "configure-extended-plus", "Extended+ must provision API tokens before Routing & Protection")
    require("lib/remnawave_api.py", "def configure_extended_plus_tokens(", "Extended+ must share one administrator login across least-privilege tokens")
    require("lib/remnawave_api.py", "def list_config_profiles(", "Config Profile selection must be sourced from the Panel API")
    require("modules/12-routing-protection.sh", "list-config-profiles", "Routing & Protection must offer Panel Config Profiles")
    require("modules/12-routing-protection.sh", "Config Profile number [1-$profile_count]", "Config Profile selection must be numeric")
    require("modules/11-remnawave-api.sh", "exit 10", "shared API setup must remain an optional stage")
    require("modules/11-remnawave-api.sh", "exit 11", "API setup failures must be distinguishable from a declined optional stage")
    require("install.sh", "result == 11", "direct full-run mode must continue after optional API setup failure")
    require("installer/main.sh", "result == 11", "profile orchestration must report and continue after optional API failure")
    require("modules/11-remnawave-api.sh", "2>/dev/tty", "administrator password prompt must bypass installer logs")
    require("modules/11-remnawave-api.sh", '${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json', "API state path must honor configured STATE_DIR")
    require("installer/manage.sh", 'export STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"', "management helpers must share the configured state path")
    require("modules/10-uninstall-self.sh", 'rm -rf --one-file-system -- /var/log/server-deployment "$STATE_DIR"', "self-removal must remove the same configured state directory")
    require("installer/manage.sh", 'lib/remnawave_api.py" configure', "shared API credentials must be manageable after installation")
    require("installer/manage.sh", "manage_backups_menu", "backup actions must be grouped under one Backups entry")
    require("installer/manage.sh", "manage_diagnostics_menu", "server audit and preflight must share Diagnostics & Audit")
    require("installer/manage.sh", 'manage_run "$(_menu_t manage_validate)" bash "$ROOT_DIR/install.sh" --check', "Diagnostics must preserve the read-only configuration preflight")
    require("installer/manage.sh", "manage_routing_menu", "routing tools must remain grouped separately from general diagnostics")
    require("installer/manage.sh", 'configure-route-inspector', "Route Inspector API credentials must remain inside Routing & Protection")
    require("installer/manage.sh", "manage_network_services_menu", "WARP/MASQUE and Shadowsocks Bridge must share Network Services")
    require("lib/domain_route_inspector.py", "def read_config(path: Path, container: str | None)", "Inspector must retain guarded local/container config reading")
    require("lib/domain_route_inspector.py", "testRoute", "Inspector must call the live Xray RoutingService TestRoute")
    require("lib/domain_route_inspector.py", "PublishResult: false", "Inspector must not publish synthetic routing statistics")
    require("lib/domain_route_inspector.py", "unix-abstract:///", "Inspector must use RemnaNode's local abstract socket, not an exposed TCP port")
    require("installer/manage.sh", 'lib/domain_route_inspector.py"', "Domain Route Inspector must run locally from Manage")
    require_order(
        "install.sh",
        ["run_stage remnawave 02-remnawave.sh", "run_stage api 11-remnawave-api.sh", "run_manual_stage adapter 03-network-adapter.sh"],
        "required API authorization must run after Panel readiness and before optional adapters",
    )
    require("checks/remnawave-container-audit.sh", "remnawave-subscription-page", "container audit must inspect subscription page")
    require("checks/remnawave-container-audit.sh", "State.Health", "container audit must inspect Docker health")
    require("install.sh", 'SD_FORCE_COLOR_LOGS=1 bash "$ROOT_DIR/modules/$file"', "piped child stages must preserve colored live output")
    require("lib/common.sh", 'SD_FORCE_COLOR_LOGS:-0', "logger must support color when stage output is piped")
    require("install.sh", "git clone --filter=blob:none --no-checkout", "server bootstrap must use a partial clone")
    require("install.sh", 'sparse-checkout set --no-cone "/*" "!*.md" "!/docs/"', "server checkout must omit Markdown files and documentation")
    require("install.sh", "remote.origin.partialclonefilter blob:none", "existing server checkouts must filter future Markdown blobs")
    require("install.sh", "tee >(sed -u", "ANSI colors must be stripped from persistent run logs")
    require("modules/04-mtproxyl.sh", "exit 10", "optional MTProxyL skip code must remain explicit")
    require("modules/04-mtproxyl.sh", "https://github.com/Liafanx/MTProxyL.git refs/heads/main", "MTProxyL must resolve the latest upstream main commit")
    require("modules/04-mtproxyl.sh", 'env -u MTPROXYL_VERSION -u MTPROXYL_BRANCH bash "$installer"', "MTProxyL must use upstream latest release defaults")
    require("modules/04-mtproxyl.sh", 'components/mtproxyl.json', "MTProxyL installed version and source provenance must be recorded")
    require("modules/02-remnawave.sh", 'refs/heads/$EGAMES_BRANCH', "eGamesAPI must resolve latest upstream source")
    require("modules/02-remnawave.sh", 'components/egamesapi.json', "eGamesAPI version and image provenance must be recorded")
    require("modules/01-system.sh", "Check-only: apt indexes, packages and directories were not changed.", "system check mode must not install packages or create directories")
    require("modules/02-remnawave.sh", "no eGamesAPI source was fetched", "eGamesAPI check mode must not fetch or execute upstream code")
    require("modules/07-backup.sh", "Backup restore is not available in check/dry-run mode.", "backup restore must be blocked in check-only mode")
    require_order(
        "install.sh",
        [
            "run_stage preflight 00-preflight.sh",
            "run_optional_stage backup 07-backup.sh",
            "run_stage system 01-system.sh",
            "run_stage remnawave 02-remnawave.sh",
            "run_stage api 11-remnawave-api.sh",
            "run_manual_stage adapter 03-network-adapter.sh",
            "run_optional_stage mtproxyl 04-mtproxyl.sh",
            "run_optional_stage haproxy 05-haproxy.sh",
            "run_stage validate 06-validation.sh",
            "run_stage routing-protection 12-routing-protection.sh",
            "run_optional_stage warp-masque 08-warp-masque.sh",
        ],
        "full Extended+ run must preserve backup ordering and require API authorization plus server protection",
    )
    require_order("install.sh", ["run_check_stage preflight 00-preflight.sh", "run_check_stage backup 07-backup.sh", "run_check_stage system 01-system.sh", "run_check_stage remnawave 02-remnawave.sh", "run_check_stage routing-protection 12-routing-protection.sh"], "full check path must include all stages including server protection")

    # HAProxy optionality and backend safety.
    require("installer/main.sh", "PROFILE_OPTIONAL_STAGES", "profile optional-stage contract must be consumed")
    require("config/services.env", 'XRAY_LISTENER_REQUIRED="1"', "Xray listener requirement must be explicit")
    require("modules/05-haproxy.sh", 'check_backend_listener "Xray"', "HAProxy must validate Xray backend")
    require("modules/05-haproxy.sh", "exit 10", "HAProxy optional skip code must remain explicit")
    require_order(
        "modules/05-haproxy.sh",
        ["if (( READY == 0 )); then", "exit 10"],
        "unready HAProxy backend must be handled as optional skip",
    )
    require("modules/05-haproxy.sh", 'confirm_tty "Apply the selected port layout', "HAProxy port layout must require operator confirmation")
    require("modules/03-network-adapter.sh", "selected Remnawave Config Profile", "network adapter must expose profile selection")

    # Legacy all-stage entrypoint must create backup before system mutation.
    require_order(
        "install.sh",
        [
            'if [[ "$STAGE" == all ]]; then',
            "run_stage preflight 00-preflight.sh",
            "run_optional_stage backup 07-backup.sh",
            "run_stage system 01-system.sh",
        ],
        "legacy full-install order must back up before system changes",
    )
    print("Installer source contracts passed (static evidence only).")


if __name__ == "__main__":
    main()
