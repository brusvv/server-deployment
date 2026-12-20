#!/usr/bin/env bash
# shellcheck disable=SC2016
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"

source "$ROOT/profiles/remnawave-standard/profile.sh"
[[ "$PROFILE_ID" == "remnawave-standard" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api validate" ]]
# The standard profile must stay free of optional components and adapters.
[[ ! " ${PROFILE_STAGES[*]} " =~ " mtproxyl " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " haproxy " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " proxy-stack " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " warp-masque " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " adapter " ]]

# The adapter helper is a manual hand-off, never a successful configuration.
adapter_helper="$ROOT/modules/03-network-adapter.sh"
grep -Fq 'Status: NOT_CONFIGURED' "$adapter_helper"
last_adapter_command="$(grep -v '^[[:space:]]*
source "$ROOT/profiles/remnawave-extended/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api proxy-stack warp-masque" ]]

source "$ROOT/profiles/remnawave-extended-plus/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended-plus" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate routing-protection warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "proxy-stack warp-masque" ]]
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

# Optional HAProxy/proxy-stack stage status must never be reported as READY/success.
# Status 10 is a deliberate skip; status 11 is a failed optional component.
# Both keep the profile explicitly incomplete instead of claiming full deployment.
installer_main="$ROOT/installer/main.sh"
grep -Fq 'if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"
grep -Fq 'skipped_stages+=("$stage")' "$installer_main"
grep -Fq 'elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"
grep -Fq 'failed_optional_stages+=("$stage")' "$installer_main"
grep -Fq 'The profile is not fully deployed until these components are completed.' "$installer_main"
grep -Fq 'Профиль не следует считать полностью развёрнутым до выполнения этих компонентов.' "$installer_main"
if ! grep -Fq '_installer_stage_result skipped "$stage"' "$installer_main"; then
  echo "Optional status 10 must be rendered as skipped, not success/READY." >&2
  exit 1
fi
if ! grep -Fq '_installer_stage_result warning "$stage"' "$installer_main"; then
  echo "Optional status 11 must be rendered as warning, not success/READY." >&2
  exit 1
fi

source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api proxy-stack warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
 "$adapter_helper" | tail -n 1)"
[[ "$last_adapter_command" == "exit 10" ]]
grep -Fq 'adapter) run_stage "$STAGE" 03-network-adapter.sh;;' "$ROOT/install.sh"
grep -Fq 'Network adapter guidance (NOT_CONFIGURED)' "$ROOT/install.sh"

source "$ROOT/profiles/remnawave-extended/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api proxy-stack warp-masque" ]]

source "$ROOT/profiles/remnawave-extended-plus/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended-plus" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate routing-protection warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "proxy-stack warp-masque" ]]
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

# Optional HAProxy/proxy-stack stage status must never be reported as READY/success.
# Status 10 is a deliberate skip; status 11 is a failed optional component.
# Both keep the profile explicitly incomplete instead of claiming full deployment.
installer_main="$ROOT/installer/main.sh"
grep -Fq 'if (( result == 10 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"
grep -Fq 'skipped_stages+=("$stage")' "$installer_main"
grep -Fq 'elif (( result == 11 )) && [[ " ${PROFILE_OPTIONAL_STAGES[*]:-} " == *" $stage "* ]]' "$installer_main"
grep -Fq 'failed_optional_stages+=("$stage")' "$installer_main"
grep -Fq 'The profile is not fully deployed until these components are completed.' "$installer_main"
grep -Fq 'Профиль не следует считать полностью развёрнутым до выполнения этих компонентов.' "$installer_main"
if ! grep -Fq '_installer_stage_result skipped "$stage"' "$installer_main"; then
  echo "Optional status 10 must be rendered as skipped, not success/READY." >&2
  exit 1
fi
if ! grep -Fq '_installer_stage_result warning "$stage"' "$installer_main"; then
  echo "Optional status 11 must be rendered as warning, not success/READY." >&2
  exit 1
fi

source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api proxy-stack validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api proxy-stack warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
