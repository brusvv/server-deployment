#!/usr/bin/env bash
# shellcheck disable=SC2016
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"

source "$ROOT/profiles/remnawave-standard/profile.sh"
[[ "$PROFILE_ID" == "remnawave-standard" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "backup api" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api validate" ]]
# The standard profile must stay free of optional components and adapters.
[[ ! " ${PROFILE_STAGES[*]} " =~ " mtproxyl " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " haproxy " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " proxy-stack " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " warp-masque " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " adapter " ]]

source "$ROOT/profiles/remnawave-extended/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "backup api proxy-stack warp-masque" ]]

source "$ROOT/profiles/remnawave-extended-plus/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended-plus" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate routing-protection warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "backup proxy-stack warp-masque" ]]
grep -Fq 'run_optional_stage backup 07-backup.sh' "$ROOT/install.sh"
routing_decline_block="$(sed -n '/^confirm .*nftables scope/,/^}/p' "$ROOT/modules/12-routing-protection.sh")"
grep -Fq 'Extended+ Routing & Protection declined' <<< "$routing_decline_block"
grep -Fq 'Настройка защиты Extended+ отменена' <<< "$routing_decline_block"
grep -Eq '^[[:space:]]*exit 10$' <<< "$routing_decline_block"
if grep -Eq '^[[:space:]]*exit 0$' <<< "$routing_decline_block"; then
  echo "Routing Protection decline must not exit successfully." >&2
  exit 1
fi
grep -Fq 'source_auto_update.py" configure --enable' "$ROOT/modules/12-routing-protection.sh"
grep -Fq 'Panel and firewall are never changed by this updater' "$ROOT/modules/12-routing-protection.sh"

# Extended+ must initialize a durable journal only after every read-only preview,
# then record each component before/after its independently confirmed apply.
routing_module="$ROOT/modules/12-routing-protection.sh"
grep -Fq 'EXTENDED_PLUS_JOURNAL="$SD_ROOT/lib/routing/extended_plus_journal.py"' "$routing_module"
grep -Fq 'INSTALLER_JOURNAL_CLI="$SD_ROOT/lib/installer_execution_journal_cli.py"' "$routing_module"
grep -Fq 'component-start "$RUN_ID" --component "Xray Host Binding"' "$routing_module"
grep -Fq 'component-success "$RUN_ID" --component "Xray Host Binding"' "$routing_module"
grep -Fq 'component-fail "$RUN_ID" --component "Xray Host Binding"' "$routing_module"
grep -Fq 'link "$SD_INSTALL_RUN_ID" routing-protection' "$routing_module"
grep -Fq -- '--result-file "$result_file"' "$routing_module"
grep -Fq -- '--capture-path "$result_file"' "$routing_module"
grep -Fq 'четыре компонента:' "$routing_module"
grep -Fq 'routing-protection-declined' "$ROOT/installer/main.sh"
grep -Fq 'JOURNAL_FILE="$STATE_ROOT/routing/extended-plus-journal.json"' "$routing_module"
grep -Fq 'component-start "$RUN_ID" --component "$component"' "$routing_module"
grep -Fq 'component-success "$RUN_ID" --component "$component"' "$routing_module"
grep -Fq 'component-fail "$RUN_ID" --component "$component"' "$routing_module"
grep -Fq -- '--recovery-required' "$routing_module"
grep -Fq 'finish "$RUN_ID"' "$routing_module"
grep -Fq 'if "$@" </dev/tty >/dev/tty 2>/dev/tty; then' "$routing_module"
profile_select_line="$(grep -n 'PROFILE_SELECTOR" select' "$routing_module" | head -n 1 | cut -d: -f1)"
profile_verify_line="$(grep -n 'PROFILE_SELECTOR" verify' "$routing_module" | head -n 1 | cut -d: -f1)"
journal_begin_line="$(grep -n 'begin --profile "$PROFILE_UUID"' "$routing_module" | cut -d: -f1)"
journal_link_line="$(grep -n 'INSTALLER_JOURNAL_CLI" link' "$routing_module" | cut -d: -f1)"
mutation_start_line="$(grep -n '^stage_mutation_started=1$' "$routing_module" | cut -d: -f1)"
host_binding_line="$(grep -n '^if run_host_binding; then$' "$routing_module" | cut -d: -f1)"
first_apply_line="$(grep -n '^run_tty "Client Whitelist"' "$routing_module" | cut -d: -f1)"
[[ -n "$profile_select_line" && -n "$profile_verify_line" && -n "$journal_begin_line" && -n "$journal_link_line" && -n "$mutation_start_line" && -n "$host_binding_line" && -n "$first_apply_line" ]]
(( profile_select_line < profile_verify_line && profile_verify_line < journal_begin_line && journal_begin_line < journal_link_line && journal_link_line < mutation_start_line && mutation_start_line < host_binding_line && host_binding_line < first_apply_line )) || {
  echo "Extended+ profile preflight and both journals must be ready before routing preparation and component apply." >&2
  exit 1
}
bash -n "$routing_module"

# Optional HAProxy/proxy-stack status 10 is a deliberate skip. Exit 11
# has no proven rollback contract and therefore stops for journal reconciliation.
installer_main="$ROOT/installer/main.sh"
grep -Fq 'if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"
grep -Fq 'skipped_stages+=("$stage")' "$installer_main"
grep -Fq 'uncertain effect' "$ROOT/install.sh"
if grep -Fq 'elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"; then
  echo "Optional exit 11 must not continue when the effect is unknown." >&2
  exit 1
fi
grep -Fq 'The profile is not fully deployed until these actions are completed.' "$installer_main"
grep -Fq 'Профиль не следует считать полностью развёрнутым до выполнения этих действий.' "$installer_main"
grep -Fq '_installer_stage_result skipped "$stage"' "$installer_main"
grep -Fq 'elif (( result == 12 )); then' "$installer_main"
grep -Fq '_installer_stage_result manual_required "$stage"' "$installer_main"

source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api proxy-stack warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
 
# The adapter is a required manual runtime hand-off, never a successful configuration.
adapter_helper="$ROOT/modules/03-network-adapter.sh"
grep -Fq 'MANUAL RUNTIME HAND-OFF REQUIRED' "$adapter_helper"
last_adapter_command="$(tail -n 1 "$adapter_helper")"
[[ "$last_adapter_command" == "exit 12" ]]
grep -Fq 'adapter) run_stage "$STAGE" 03-network-adapter.sh;;' "$ROOT/install.sh"
grep -Fq 'Network adapter manual hand-off (MANUAL_REQUIRED)' "$ROOT/install.sh"
grep -Fq 'Network adapter manual hand-off (MANUAL_REQUIRED)' "$ROOT/installer/main.sh"
grep -Fq 'Ручная проверка сетевого адаптера (MANUAL_REQUIRED)' "$ROOT/installer/main.sh"
grep -Fq 'elif (( result == 12 )); then' "$ROOT/installer/main.sh"
grep -Fq '_installer_stage_result manual_required "$stage"' "$ROOT/installer/main.sh"
grep -Fq 'manual_stages+=("$stage")' "$ROOT/installer/main.sh"
grep -Fq 'Требуют ручной настройки и проверки:' "$ROOT/installer/main.sh"
grep -Fq 'later safe stages continue' "$ROOT/installer/main.sh"
grep -Fq 'Xray loopback preparation is a manual follow-up. Continuing with MTProxyL/HAProxy installation; the SNI route will remain OFF until the live inbound is verified.' "$ROOT/modules/15-proxy-stack.sh"
grep -Fq 'if (( result == 12 )); then' "$ROOT/modules/15-proxy-stack.sh"
grep -Fq 'exit 12' "$ROOT/modules/15-proxy-stack.sh"

