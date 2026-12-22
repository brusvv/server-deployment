#!/usr/bin/env python3
"""Contract tests for the machine-readable management action registry."""
from __future__ import annotations

import json
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "config" / "management-actions.json"


def main() -> None:
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    assert data.get("schema_version") == 1
    actions = data.get("actions")
    assert isinstance(actions, list) and actions

    dispatcher = (ROOT / "installer" / "management-actions.sh").read_text(encoding="utf-8")
    manage_entry = (ROOT / "installer" / "manage.sh").read_text(encoding="utf-8")
    cli = (ROOT / "installer" / "management-cli.sh").read_text(encoding="utf-8")
    menu_files = [ROOT / "installer" / "manage.sh", *sorted((ROOT / "installer" / "management" / "menus").glob("*.sh"))]
    tui = "\n".join(path.read_text(encoding="utf-8") for path in menu_files)
    en = (ROOT / "installer" / "lang" / "en.sh").read_text(encoding="utf-8")
    ru = (ROOT / "installer" / "lang" / "ru.sh").read_text(encoding="utf-8")

    ids: set[str] = set()
    for action in actions:
        action_id = action.get("id")
        assert isinstance(action_id, str) and re.fullmatch(r"[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*)+", action_id)
        assert action_id not in ids, f"duplicate action ID: {action_id}"
        ids.add(action_id)

        safety_class = action.get("safety_class")
        assert safety_class in {"read_only", "mutating"}, (action_id, safety_class)
        requires_tty = action.get("requires_tty")
        assert isinstance(requires_tty, bool), action_id
        entrypoints = set(action.get("entrypoints", []))
        assert entrypoints and entrypoints <= {"cli", "tui"}, (action_id, entrypoints)
        if safety_class == "read_only":
            assert action.get("mutates_host") is False, action_id
            if action_id in {"remnawave.users.audit", "protection.xrayserverguard.profiles.select"}:
                assert requires_tty is True
                assert action.get("requires_root") is True
            else:
                assert requires_tty is False, action_id
            assert action.get("ownership_gate") == "not_applicable_read_only", action_id
        else:
            assert action_id in {"backup.create", "routing.generation.source.select", "routing.sources.edit", "routing.sources.provider.select", "routing.dlc.prepare"}, action_id
            assert action.get("mutates_host") is True
            assert requires_tty is True and action.get("requires_root") is True
            assert entrypoints == {"tui"}
            assert action.get("mutation", {}).get("plan_required") is True
            expected_confirmation = "interactive_tty_exact_SAVE" if action_id == "routing.sources.edit" else "interactive_tty_y_yes"
            assert action.get("mutation", {}).get("confirmation") == expected_confirmation
            assert action.get("mutation", {}).get("revalidate_before_apply") is True
            assert action.get("mutation", {}).get("cli_exposure") == "disabled"
            if action_id == "backup.create":
                assert action.get("ownership_gate") == "backup_source_and_destination_validation"
                mutation = action.get("mutation", {})
                assert mutation.get("journal") == "STATE_DIR/backup-operations.jsonl"
                assert mutation.get("recovery") == "backup-specific-reconciliation"
                assert mutation.get("verification") == ["final_path_sha256", "archive_validator"]
            elif action_id == "routing.generation.source.select":
                assert action.get("ownership_gate") == "generation_source_config_compare_and_swap"
                mutation = action.get("mutation", {})
                assert mutation.get("lock") == "generation-source-config-exclusive-flock"
                assert mutation.get("recovery") == "manual_review_if_post_replace_verification_fails"
                assert mutation.get("verification") == [
                    "config_read_back", "private_file_permissions", "parent_directory_fsync"
                ]
            elif action_id == "routing.sources.edit":
                assert action.get("ownership_gate") == "domain_source_override_compare_and_swap"
                mutation = action.get("mutation", {})
                assert mutation.get("lock") == "domain-source-override-exclusive-flock"
                assert mutation.get("backup") == "no_overwrite_publication_directory_fsync_sha256_readback"
                assert mutation.get("recovery") == "manual_inspection_of_override_file_and_timestamped_backup_before_retry"
                assert mutation.get("verification") == [
                    "override_sha256_read_back", "override_file_mode_0600",
                    "effective_manifest_loaded", "parent_directory_fsync"
                ]

        adapter = action.get("adapter", {})
        adapter_path = adapter.get("path")
        assert isinstance(adapter_path, str) and (ROOT / adapter_path).is_file(), action_id
        adapter_type = adapter.get("type")
        assert adapter_type in {"python_cli", "shell_command", "shell_script"}, action_id
        assert adapter_path in dispatcher, f"{action_id}: adapter path is not used by dispatcher"
        assert isinstance(adapter.get("argv"), list) and all(isinstance(arg, str) for arg in adapter["argv"])
        if adapter_type == "python_cli":
            assert (ROOT / adapter_path).is_file(), action_id
        elif adapter_type == "shell_command":
            assert adapter_path == "install.sh" and adapter["argv"] == ["--check"], action_id
            assert (ROOT / adapter_path).is_file(), action_id
        else:
            if action_id == "diagnostics.cascade.audit":
                assert adapter_path == "checks/cascade-audit.sh" and adapter["argv"] == ["${role}"], action_id
            elif action_id == "backup.list":
                assert adapter_path == "modules/07-backup.sh" and adapter["argv"] == ["list"], action_id
            elif action_id == "backup.create":
                assert adapter_path == "modules/07-backup.sh" and adapter["argv"] == ["create"], action_id
                module = (ROOT / adapter_path).read_text(encoding="utf-8")
                assert "require_root" in module
                assert "confirm_backup_plan" in module
                assert "backup_operation_journal.py" in module
            elif action_id == "remnawave.users.audit":
                assert adapter_path == "modules/09-remnawave-user-migration.sh" and adapter["argv"] == ["audit"], action_id
                module = (ROOT / adapter_path).read_text(encoding="utf-8")
                users_source = (ROOT / "lib" / "remnawave-users.sh").read_text(encoding="utf-8")
                audit_body = users_source.split("remnawave_users_related_audit() (", 1)[1].split("\n)", 1)[0]
                assert "require_root" in module
                assert "audit) remnawave_users_related_audit" in module
                assert "umask 077" in audit_body
                assert 'chmod 600 "$auth_config"' in audit_body
                assert "unset token" in audit_body
                assert "trap " in audit_body and 'rm -rf "$tmpdir"' in audit_body
                assert '--slurpfile source "$user_match"' in audit_body
                assert '--argjson source "$user_line"' not in audit_body
                assert not re.search(r"(?im)^\s*(?:INSERT|UPDATE|DELETE)\b", audit_body)
            else:
                raise AssertionError(f"{action_id}: unsupported shell_script adapter")
            assert (ROOT / adapter_path).is_file(), action_id

        arguments = action.get("arguments", [])
        assert isinstance(arguments, list), action_id
        argument_names: set[str] = set()
        for argument in arguments:
            name = argument.get("name")
            assert isinstance(name, str) and name and name not in argument_names, action_id
            argument_names.add(name)
            argument_type = argument.get("type")
            assert argument_type in {"boolean", "string", "path"}, (action_id, argument)
            flag = argument.get("flag")
            assert isinstance(flag, str) and flag.startswith("--"), action_id
            assert isinstance(argument.get("required"), bool), action_id
            if argument_type == "boolean":
                assert argument.get("value_required") is not True, (action_id, argument)
            else:
                assert argument.get("value_required") is True, (action_id, argument)

        if "cli" in entrypoints:
            cli_contract = action.get("cli", {})
            cli_argv = cli_contract.get("argv")
            assert isinstance(cli_argv, list) and cli_argv and all(isinstance(arg, str) for arg in cli_argv)
            assert len(cli_argv) == len(set(cli_argv)), action_id
        else:
            assert "cli" not in action, action_id
        if action_id == "protection.xrayserverguard.profiles.select":
            assert adapter_type == "python_cli"
            assert adapter_path == "lib/routing/server_guard.py"
            assert adapter.get("argv") == ["select-profile"]
            assert entrypoints == {"tui"}
            assert action.get("requires_root") is True and action.get("requires_tty") is True
            assert action.get("result", {}).get("cancel_exit_codes") == [10]
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile' in dispatcher
            assert "[[ -t 0 && -t 2 ]]" in dispatcher
            assert "management_action protection.xrayserverguard.profiles.select" in tui
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile' not in tui
            assert "protection.xrayserverguard.profiles.select" not in cli

        if action_id == "protection.xrayserverguard.profiles.select":
            assert adapter_type == "python_cli"
            assert adapter_path == "lib/routing/server_guard.py"
            assert adapter.get("argv") == ["select-profile"]
            assert entrypoints == {"tui"}
            assert action.get("requires_root") is True and action.get("requires_tty") is True
            assert action.get("result", {}).get("cancel_exit_codes") == [10]
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile' in dispatcher
            assert "[[ -t 0 && -t 2 ]]" in dispatcher
            assert "management_action protection.xrayserverguard.profiles.select" in tui
            assert 'python3 "$ROOT_DIR/lib/routing/server_guard.py" select-profile' not in tui
            assert "protection.xrayserverguard.profiles.select" not in cli

        if action_id == "remnawave.users.audit":
            assert adapter_type == "shell_script"
            assert action.get("requires_root") is True and action.get("requires_tty") is True
            assert 'bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" audit' in dispatcher
            assert "management_action remnawave.users.audit" in tui
            assert "remnawave users audit" in cli
            assert '[[ -t 0 && -t 1 ]]' in cli
            assert 'bash "$ROOT_DIR/modules/09-remnawave-user-migration.sh" audit' not in (ROOT / "installer" / "management" / "menus" / "network.sh").read_text(encoding="utf-8")

        if action_id == "routing.sourceupdates.report":
            assert adapter_type == "python_cli"
            assert adapter_path == "lib/routing/source_auto_update.py"
            assert adapter.get("argv") == ["report"]
            assert 'python3 "$ROOT_DIR/lib/routing/source_auto_update.py" report' in dispatcher
            assert "management_action routing.sourceupdates.report" in tui
            assert "routing updates report" in cli
            assert 'python3 "$ROOT_DIR/lib/routing/source_auto_update.py" report' not in (ROOT / "installer" / "management" / "menus" / "routing-source-updates.sh").read_text(encoding="utf-8")

        if action_id == "remnawave.clienttemplates.inspect":
            assert adapter_type == "python_cli"
            assert adapter_path == "lib/routing/whitelist/api.py"
            assert adapter.get("argv") == ["inspect-client-xray"]
            assert 'python3 "$ROOT_DIR/lib/routing/whitelist/api.py" inspect-client-xray' in dispatcher
            assert "management_action remnawave.clienttemplates.inspect" in tui
            assert "routing subscriptions inspect-xray-template" in cli
            assert "inspect-client-xray" not in (ROOT / "installer" / "management" / "menus" / "routing-client-whitelist.sh").read_text(encoding="utf-8")

        if action_id == "backup.create":
            backup_module = (ROOT / "modules" / "07-backup.sh").read_text(encoding="utf-8")
            assert adapter_type == "shell_script"
            assert adapter_path == "modules/07-backup.sh" and adapter.get("argv") == ["create"]
            assert 'bash "$ROOT_DIR/modules/07-backup.sh" create' in dispatcher
            assert "[[ -t 0 && -t 1 ]]" in dispatcher
            assert "management_action backup.create" in tui
            assert 'bash "$ROOT_DIR/modules/07-backup.sh" create' not in tui
            assert "backup.create" not in cli
            assert "require_root" in backup_module
            assert "confirm_backup_plan" in backup_module
            assert "backup_operation_journal.py" in backup_module
            assert "final-path validation" in backup_module
            no_tty = subprocess.run(
                [
                    "bash", "-c",
                    'ROOT_DIR="$1"; source "$ROOT_DIR/installer/management-actions.sh"; management_action backup.create',
                    "management-action-tty-test", str(ROOT),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            assert no_tty.returncode == 1, (no_tty.returncode, no_tty.stdout, no_tty.stderr)
            assert "requires an interactive TTY" in no_tty.stderr

        if action_id == "routing.sources.provider.select":
            assert action.get("safety_class") == "mutating"
            assert action.get("entrypoints") == ["tui"]
            assert action.get("requires_tty") is True and action.get("requires_root") is True
            assert action.get("adapter", {}).get("argv") == ["source-provider-select"]
            mutation = action.get("mutation", {})
            assert mutation.get("locks") == [
                "domain-source-override-exclusive-flock", "provider-config-exclusive-flock"
            ]
            assert mutation.get("journal") == "durable_phase_journal_with_interrupted_transaction_rollback"
            assert mutation.get("cli_exposure") == "disabled"
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select' in dispatcher
            assert "management_action routing.sources.provider.select" in tui
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" source-provider-select' not in tui
            assert "routing.sources.provider.select" not in cli
            assert 'elif [[ "$status" -eq 2 && ( ( "${1:-}" == "management_action" && ( "${2:-}" == "routing.dlc.prepare" || "${2:-}" == "routing.sources.provider.select" || "${2:-}" == "routing.generation.source.select" || "${2:-}" == "routing.sources.edit" ) ) || ( "${1:-}" == "python3" && "${3:-}" == "client-update" ) ) ]]' in tui
            transaction_module = (ROOT / "lib" / "routing" / "source_provider_transaction.py").read_text(encoding="utf-8")
            assert "def _recover_locked" in transaction_module
            assert "RECOVERY_REQUIRED" in transaction_module
            no_tty = subprocess.run(
                [
                    "bash", "-c",
                    'ROOT_DIR="$1"; source "$ROOT_DIR/installer/management-actions.sh"; management_action routing.sources.provider.select',
                    "management-action-tty-test", str(ROOT),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            assert no_tty.returncode == 1, (no_tty.returncode, no_tty.stdout, no_tty.stderr)
            assert "requires an interactive TTY" in no_tty.stderr

        if action_id == "routing.sources.edit":
            assert action.get("safety_class") == "mutating"
            assert action.get("entrypoints") == ["tui"]
            assert action.get("requires_tty") is True and action.get("requires_root") is True
            assert action.get("adapter", {}).get("argv") == ["sources-edit"]
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit' in dispatcher
            assert "management_action routing.sources.edit" in tui
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" sources-edit' not in tui
            assert "routing.sources.edit" not in cli
            source_module = (ROOT / "lib" / "routing" / "protection_manager.py").read_text(encoding="utf-8")
            assert "ActionPlan.build(" in source_module and "DOMAIN_SOURCE_OVERRIDE_VERIFIED" in source_module
            assert "DomainSourceRecoveryRequired" in source_module
            no_tty = subprocess.run(
                [
                    "bash", "-c",
                    'ROOT_DIR="$1"; source "$ROOT_DIR/installer/management-actions.sh"; management_action routing.sources.edit',
                    "management-action-tty-test", str(ROOT),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            assert no_tty.returncode == 1, (no_tty.returncode, no_tty.stdout, no_tty.stderr)
            assert "requires an interactive TTY" in no_tty.stderr

        if action_id == "routing.dlc.prepare":
            assert action.get("safety_class") == "mutating"
            assert action.get("entrypoints") == ["tui"]
            assert action.get("requires_tty") is True and action.get("requires_root") is True
            assert action.get("adapter", {}).get("argv") == ["prepare-dlc-action"]
            assert action.get("mutation", {}).get("locks") == [
                "generation-snapshot-exclusive-flock", "pinned-dlc-checkout-exclusive-flock"
            ]
            assert action.get("mutation", {}).get("cli_exposure") == "disabled"
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc-action' in dispatcher
            assert "management_action routing.dlc.prepare" in tui
            assert "routing.dlc.prepare" not in cli
            assert 'elif [[ "$status" -eq 3 ]]' in tui
            assert "manage_partial" in en and "manage_partial" in ru
            assert 'elif [[ "$status" -eq 2 && ( ( "${1:-}" == "management_action" && ( "${2:-}" == "routing.dlc.prepare" || "${2:-}" == "routing.sources.provider.select" || "${2:-}" == "routing.generation.source.select" || "${2:-}" == "routing.sources.edit" ) ) || ( "${1:-}" == "python3" && "${3:-}" == "client-update" ) ) ]]' in tui
            assert "manage_recovery_required" in en and "manage_recovery_required" in ru
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" prepare-dlc' not in tui
            protection_manager = (ROOT / "lib" / "routing" / "protection_manager.py").read_text(encoding="utf-8")
            assert '"prepare-dlc-action"' in protection_manager
            assert '"prepare-dlc",' not in protection_manager
            assert 'elif args.action == "prepare-dlc":' not in protection_manager
            no_tty = subprocess.run(
                [
                    "bash", "-c",
                    'ROOT_DIR="$1"; source "$ROOT_DIR/installer/management-actions.sh"; management_action routing.dlc.prepare',
                    "management-action-tty-test", str(ROOT),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            assert no_tty.returncode == 1, (no_tty.returncode, no_tty.stdout, no_tty.stderr)
            assert "requires an interactive TTY" in no_tty.stderr

        if action_id == "routing.generation.source.select":
            assert action.get("safety_class") == "mutating"
            assert action.get("entrypoints") == ["tui"]
            assert action.get("requires_tty") is True and action.get("requires_root") is True
            assert action.get("arguments") == [{
                "name": "source", "flag": "--source", "type": "string",
                "required": True, "value_required": True, "enum": ["local", "github"]
            }]
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" generation-source-set "$source"' in dispatcher
            assert "management_action routing.generation.source.select --source local" in tui
            assert "management_action routing.generation.source.select --source github" in tui
            assert "routing.generation.source.select" not in cli
            source_module = (ROOT / "lib" / "routing" / "generation_source.py").read_text(encoding="utf-8")
            assert "source_selection_plan" in source_module and "apply_source_selection" in source_module
            no_tty = subprocess.run(
                [
                    "bash", "-c",
                    'ROOT_DIR="$1"; source "$ROOT_DIR/installer/management-actions.sh"; management_action routing.generation.source.select --source local',
                    "management-action-tty-test", str(ROOT),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            assert no_tty.returncode == 1, (no_tty.returncode, no_tty.stdout, no_tty.stderr)
            assert "requires an interactive TTY" in no_tty.stderr

        if action_id == "backup.list":
            backup_module = (ROOT / "modules" / "07-backup.sh").read_text(encoding="utf-8")
            assert 'bash "$ROOT_DIR/modules/07-backup.sh" list' in dispatcher
            assert "management_action backup.list" in tui
            assert "backup list" in cli
            assert action.get("requires_root") is True
            assert "require_root" in backup_module
            assert 'python3 "$SD_ROOT/lib/backup_archive.py"' in backup_module
            assert "client-source-preview" not in backup_module


        if action_id == "diagnostics.cascade.audit":
            assert 'bash "$ROOT_DIR/checks/cascade-audit.sh" "$2"' in dispatcher
            assert 'management_action diagnostics.cascade.audit --role "$role"' in tui
            assert "diagnostics cascade-audit --role A|B" in cli
            assert action.get("arguments") == [{"name": "role", "flag": "--role", "type": "string", "required": True, "value_required": True, "enum": ["A", "B"]}]

        if action_id == "routing.clientwhitelist.sourcespreview":
            assert 'python3 "$ROOT_DIR/lib/routing/protection_manager.py" client-source-preview' not in tui
            assert "management_action routing.clientwhitelist.sourcespreview" in tui

        if action_id == "routing.clientwhitelist.inspect":
            assert 'python3 "$ROOT_DIR/lib/routing/client_protection.py" status' not in tui
            assert "management_action routing.clientwhitelist.inspect" in tui

        if action_id in {"routing.clientprotection.preview", "routing.clientwhitelist.disablepreview"}:
            expected_argv = "preview" if action_id == "routing.clientprotection.preview" else "disable-preview"
            assert f'python3 "$ROOT_DIR/lib/routing/client_protection.py" {expected_argv}' not in tui
            assert f"management_action {action_id}" in tui

        if action_id.startswith("protection.xrayserverguard.") and action_id != "protection.xrayserverguard.apply":
            for direct_command in ("inspect", "preview", "rollback-preview", "list-backups", "allowlist-status", "select-profile"):
                assert f'python3 "$ROOT_DIR/lib/routing/server_guard.py" {direct_command}' not in tui, (action_id, direct_command)
            assert f'management_action {action_id}' in tui, action_id

        if action_id == "protection.nftablesguard.restorepreview":
            assert entrypoints == {"tui"}
            assert action.get("adapter", {}).get("argv") == ["restore-preview"]
            assert action.get("arguments") == [{
                "name": "backup", "flag": "--backup", "type": "path",
                "required": True, "value_required": True,
            }]
            assert 'management_action protection.nftablesguard.restorepreview --backup "$path"' in tui
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore --backup "$path"' in tui
            assert 'python3 "$ROOT_DIR/lib/routing/nft_guard.py" restore-preview' not in tui

        if "tui" in entrypoints:
            tui_contract = action.get("tui", {})
            screen = tui_contract.get("screen")
            translation_key = tui_contract.get("translation_key")
            assert isinstance(screen, str) and re.search(rf"^{re.escape(screen)}\(\) \{{", tui, re.M), action_id
            assert isinstance(translation_key, str) and translation_key in en and translation_key in ru, action_id
            assert re.search(rf"management_action {re.escape(action_id)}", tui), action_id
        else:
            assert "tui" not in action, action_id

        assert re.search(rf"^    {re.escape(action_id)}\)", dispatcher, re.M), action_id
        if "cli" in entrypoints:
            assert re.search(rf"management_action {re.escape(action_id)}", cli), action_id

        result = action.get("result", {})
        assert result.get("success_exit_codes") == [0], action_id
        expected_failure_codes = {
            "routing.generation.source.select": [1, 2],
            "routing.sources.edit": [1, 2],
            "routing.sources.provider.select": [1, 2, 130],
            "routing.dlc.prepare": [1, 2, 3, 130],
        }.get(action_id, [1])
        assert result.get("failure_exit_codes") == expected_failure_codes, action_id
        assert result.get("usage_exit_code") == 2, action_id

    # Exercise the actual TUI wrapper with a stub backend that returns exit 2.
    # Recovery-capable mutating actions must show the recovery banner; unrelated
    # exit-2 results must remain ordinary failures.
    manage_run_start = manage_entry.find("manage_run() {")
    assert manage_run_start >= 0, "manage_run() must remain directly testable"
    manage_run_end = manage_entry.find("\n}\n", manage_run_start)
    assert manage_run_end >= 0, "manage_run() closing brace not found"
    manage_run_function = manage_entry[manage_run_start:manage_run_end + 2]
    recovery_probe = """
_menu_t() { printf '%s' "$1"; }
manage_pause() { :; }
management_action() { return 2; }
""" + manage_run_function + "\n"
    for recovery_action in (
        "routing.dlc.prepare",
        "routing.sources.provider.select",
        "routing.generation.source.select",
        "routing.sources.edit",
    ):
        recovery_probe += f'manage_run fixture management_action "{recovery_action}"\n'
    recovery_probe += 'manage_run fixture management_action "system.validate"\n'
    recovery_result = subprocess.run(
        ["bash", "-c", recovery_probe], capture_output=True, text=True, check=False
    )
    assert recovery_result.returncode == 0, (recovery_result.stdout, recovery_result.stderr)
    assert recovery_result.stdout.count("manage_recovery_required") == 4, recovery_result.stdout
    assert "manage_failed (exit 2)" in recovery_result.stderr, recovery_result.stderr

    registered = ids
    for source_name, source in (("CLI", cli), ("TUI", tui)):
        referenced = set(re.findall(r"management_action ([a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*)+)", source))
        unknown = referenced - registered
        assert not unknown, f"{source_name} references unregistered actions: {sorted(unknown)}"

    print(f"Management action registry contract passed: {len(actions)} actions.")


if __name__ == "__main__":
    main()
