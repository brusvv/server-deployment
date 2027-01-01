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




def read_management_ui() -> str:
    files = [ROOT / "installer" / "manage.sh"]
    files.extend(sorted((ROOT / "installer" / "management" / "menus").glob("*.sh")))
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def require_ui(fragment: str, reason: str) -> None:
    source = read_management_ui()
    if fragment not in source:
        raise AssertionError(f"{reason}: expected {fragment!r} in management TUI modules")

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
    require("modules/01-system.sh", 'if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then', "direct system check/dry-run must branch before any mutation")
    require("modules/01-system.sh", "Check-only: apt indexes, packages and directories were not changed.", "system check/dry-run must explicitly report its read-only boundary")
    require_order(
        "modules/01-system.sh",
        ['if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then', "exit 0", "apt-get -o Dpkg::Use-Pty=0 update -qq"],
        "system read-only inspection must exit before apt package-index or package mutation",
    )
    require("installer/main.sh", "_installer_stage_header", "profile stages must have a consistent numbered heading")
    require("installer/main.sh", "bar_width=10", "profile runner must display per-stage progress")
    require("installer/main.sh", "Stage $stage_label: completed.", "profile runner must localize stage results to English")
    require("installer/main.sh", "Этап «$stage_label»: успешно.", "profile runner must retain Russian stage results")
    require("modules/02-remnawave.sh", 'ui_path_value="Ваш выбор: 1 → 1"', "Russian eGamesAPI navigation path must be explicit")
    require("modules/02-remnawave.sh", 'ui_path_value="Selection: 1 → 1"', "English eGamesAPI navigation path must be explicit")
    require("modules/02-remnawave.sh", '_ui_color "1;36" "$ui_path_value"', "eGamesAPI navigation path must be highlighted")
    require("modules/02-remnawave.sh", "1 → 1", "eGamesAPI single-host menu path must be unambiguous")
    require("modules/02-remnawave.sh", 'confirm "$ui_confirm" || die "$ui_declined"', "eGamesAPI install must be confirmed")
    require("modules/02-remnawave.sh", 'ui_declined="eGamesAPI installation was not confirmed."', "English eGamesAPI decline message must remain available")
    require("modules/02-remnawave.sh", 'ui_declined="Установка eGamesAPI не подтверждена."', "Russian eGamesAPI decline message must remain available")
    require("modules/02-remnawave.sh", 'EGAMES_COMMIT="93e6631aae5f7bff28eadfc45faab43150cc22c6"', "eGamesAPI revision must stay pinned")

    # Post-install checks and TTY hand-off contracts.
    require("modules/02-remnawave.sh", "remnawave-container-audit.sh", "Remnawave container audit must be invoked")
    require("modules/11-remnawave-api.sh", "lib/remnawave_api.py", "shared API stage must call the common token manager")
    require("modules/11-remnawave-api.sh", "configure-extended-plus", "Extended+ must provision API tokens before Routing & Protection")
    require("lib/remnawave_api.py", "def configure_extended_plus_tokens(", "Extended+ must share one administrator login across least-privilege tokens")
    require("lib/remnawave_api.py", "def list_config_profiles(", "Config Profile selection must be sourced from the Panel API")
    require("modules/12-routing-protection.sh", '"$PROFILE_SELECTOR" select', "Routing & Protection must select the Config Profile from proven Panel data")
    require("modules/12-routing-protection.sh", '"$PROFILE_SELECTOR" verify', "the selection must be revalidated before any apply")
    require("modules/12-routing-protection.sh", '--profile-name "$PROFILE_UUID"', "the Config Profile UUID is the identity for preview and apply")
    require("modules/11-remnawave-api.sh", "exit 10", "shared API setup must remain an optional stage")
    require("modules/11-remnawave-api.sh", "exit 11", "API setup failures must be distinguishable from a declined optional stage")
    require("install.sh", "uncertain effect", "optional direct-run failures without rollback evidence must stop for reconciliation")
    require("installer/main.sh", "UNKNOWN", "profile orchestration must record unproven mutating failures as uncertain")
    require("installer/main.sh", "finish-run", "profile orchestration must close or leave recoverable run evidence")
    if 'elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' in read("installer/main.sh"):
        raise AssertionError("optional profile failures with unknown effects must not continue")
    require("modules/11-remnawave-api.sh", "2>/dev/tty", "administrator password prompt must bypass installer logs")
    require("modules/11-remnawave-api.sh", '${STATE_DIR:-/var/lib/server-deployment}/remnawave/api.json', "API state path must honor configured STATE_DIR")
    require("installer/manage.sh", 'export STATE_DIR="${STATE_DIR:-/var/lib/server-deployment}"', "management helpers must share the configured state path")
    require("modules/10-uninstall-self.sh", "State data and transaction journals will be PRESERVED.", "self-removal must preserve recovery evidence and credentials")
    require("modules/10-uninstall-self.sh", "Project files and logs removed. STATE_DIR and backups were preserved for manual review.", "self-removal must report preserved state and backups")
    require("installer/manage.sh", 'lib/remnawave_api.py" configure', "shared API credentials must be manageable after installation")
    require_ui("manage_backups_menu", "backup actions must be grouped under one Backups entry")
    require_ui("manage_diagnostics_menu", "server audit and preflight must share Diagnostics & Audit")
    require_ui('manage_run "$(_menu_t manage_validate)" management_action system.validate', "Diagnostics must preserve the read-only configuration preflight through the shared dispatcher")
    require_ui("manage_routing_menu", "routing tools must remain grouped separately from general diagnostics")
    require_ui('configure-route-inspector', "Route Inspector API credentials must remain inside Routing & Protection")
    require_ui("manage_network_services_menu", "WARP/MASQUE and Shadowsocks Bridge must share Network Services")
    require_ui('lib/routing/haproxy_xray_inbound.py" menu', "SNI management must expose the managed Config Profile loopback inbound workflow")
    require("lib/routing/haproxy_xray_inbound.py", "sockopt[\"acceptProxyProtocol\"] = True", "The managed inbound must explicitly require HAProxy PROXY protocol")
    require("lib/domain_route_inspector.py", "def read_config(path: Path, container: str | None)", "Inspector must retain guarded local/container config reading")
    require("lib/domain_route_inspector.py", "testRoute", "Inspector must call the live Xray RoutingService TestRoute")
    require("lib/domain_route_inspector.py", "PublishResult: false", "Inspector must not publish synthetic routing statistics")
    require("lib/domain_route_inspector.py", "unix-abstract:///", "Inspector must use RemnaNode's local abstract socket, not an exposed TCP port")
    require_ui("management_action routing.domain.inspect.full", "Domain Route Inspector must use the shared read-only action from Manage")
    require_order(
        "install.sh",
        ["run_stage remnawave 02-remnawave.sh", "run_optional_stage api 11-remnawave-api.sh", "run_optional_stage proxy-stack 15-proxy-stack.sh"],
        "shared API setup must run before the optional combined proxy stack",
    )
    require("checks/remnawave-container-audit.sh", "remnawave-subscription-page", "container audit must inspect subscription page")
    require("checks/remnawave-container-audit.sh", "State.Health", "container audit must inspect Docker health")
    require("install.sh", 'SD_FORCE_COLOR_LOGS=1 bash "$ROOT_DIR/modules/$file"', "piped child stages must preserve colored live output")
    require("lib/common.sh", 'SD_FORCE_COLOR_LOGS:-0', "logger must support color when stage output is piped")
    require("lib/common.sh", 'TERM:-}" != "dumb"', "shared output must disable ANSI colors on dumb terminals")
    require("installer/menu.sh", "_installer_stage_list", "profile confirmation must display localized stage names")
    require("installer/menu.sh", "_menu_style \'1;37\'", "installer menu titles must use the shared color palette")
    require("install.sh", "git clone --filter=blob:none --no-checkout", "server bootstrap must use a partial clone")
    require("install.sh", 'sparse-checkout set --no-cone "/*" "!*.md" "!/docs/"', "server checkout must omit Markdown files and documentation")
    require("install.sh", "remote.origin.partialclonefilter blob:none", "existing server checkouts must filter future Markdown blobs")
    require("install.sh", "tee >(sed -u", "ANSI colors must be stripped from persistent run logs")
    require("modules/04-mtproxyl.sh", "exit 10", "optional MTProxyL skip code must remain explicit")
    require("install.sh", "run_optional_stage proxy-stack 15-proxy-stack.sh", "profiles must expose one combined MTProxyL + HAProxy step")
    require_order(
        "modules/15-proxy-stack.sh",
        [
            'if run_component "Xray loopback inbound preparation"',
            'if run_component "MTProxyL installation',
            "if enable_custom_config",
            'status_json="$(bootstrap_status)"',
            'case "$state" in',
            "ACTIVE)",
            'bash "$MTPROXYL_CLI" start',
            "OFF)",
            "if run_bootstrap_manager",
        ],
        "combined proxy stage must inspect SNI state before any resume start or new READY-gated enable",
    )
    require(
        "modules/15-proxy-stack.sh",
        'enable --start-upstream "$MTPROXYL_CLI"',
        "new SNI enable must delegate upstream start to the lifecycle manager after READY",
    )
    require_order(
        "lib/haproxy_bootstrap_manager.py",
        [
            "if not ask_profile_confirmation():",
            "start_upstream_cli(upstream_cli)",
            "update_flags(args.services_env, True)",
            'run_stage("check", "haproxy-bootstrap")',
        ],
        "the SNI manager must receive READY before starting Telemt or mutating PROXY flags",
    )
    require(
        "lib/haproxy_bootstrap_manager.py",
        'enable_parser.add_argument(',
        "the SNI manager must expose the explicit gated upstream hand-off",
    )
    require(
        "tests/proxy-stack-orchestration.sh",
        "run_ready_gate_case",
        "proxy stack tests must cover the existing-install READY hand-off",
    )
    require(
        "tests/haproxy-bootstrap-manager-ux.py",
        "test_upstream_starts_only_after_ready_confirmation",
        "manager tests must cover READY-before-upstream ordering",
    )
    require(
        "tests/haproxy-bootstrap-manager-ux.py",
        "test_cancel_never_starts_upstream",
        "manager cancellation must not start upstream or mutate flags",
    )
    require("modules/15-proxy-stack.sh", "selfmask nginx-config on", "custom config must be activated through the native MTProxyL CLI")
    require("modules/15-proxy-stack.sh", "WEB disabled during bootstrap", "the bootstrap phase must not enable WEB before public :443 is released")
    require("lib/haproxy_bootstrap_manager.py", "haproxy-bootstrap", "the unified stage must delegate the temporary SNI apply to the lifecycle manager, not the final WEB cutover")
    require("modules/15-proxy-stack.sh", "Proxy stack is PARTIAL", "a cancelled custom-config/bootstrap operation must not be reported as complete")
    require("lib/haproxy_bootstrap_manager.py", 'env["SD_ASSUME_YES"] = "1"', "the lifecycle manager's READY attestation must be the single confirmation before bootstrap apply")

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
    require("modules/05-haproxy.sh", 'prompt="$(_ui_prompt_text', "HAProxy confirmation must use the shared Readline-safe prompt renderer")
    require("modules/05-haproxy.sh", 'confirm_tty "$(sd_msg "Apply the selected port layout', "HAProxy port layout must retain localized operator confirmation")
    require("modules/05-haproxy.sh", "Using the recommended port layout discovered", "normal HAProxy setup must auto-discover ports without a manual picker")
    require("modules/03-network-adapter.sh", "selected Remnawave Config Profile", "network adapter must expose profile selection")

    # Legacy all-stage entrypoint must attempt backup before system mutation;
    # the clean-host no-source-path result is an explicit optional skip.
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
