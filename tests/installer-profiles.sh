#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"

source "$ROOT/profiles/remnawave-standard/profile.sh"
[[ "$PROFILE_ID" == "remnawave-standard" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api validate" ]]
# The standard profile must stay free of optional components and adapters.
[[ ! " ${PROFILE_STAGES[*]} " =~ " mtproxyl " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " haproxy " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " warp-masque " ]]
[[ ! " ${PROFILE_STAGES[*]} " =~ " adapter " ]]

source "$ROOT/profiles/remnawave-extended/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api adapter mtproxyl haproxy validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api mtproxyl haproxy warp-masque" ]]

source "$ROOT/profiles/remnawave-extended-plus/profile.sh"
[[ "$PROFILE_ID" == "remnawave-extended-plus" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api adapter mtproxyl haproxy validate routing-protection warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "mtproxyl haproxy warp-masque" ]]
routing_decline_block="$(sed -n '/^confirm "I understand the host-wide/,/^}/p' "$ROOT/modules/12-routing-protection.sh")"
grep -Fq 'Extended+ Routing & Protection declined' <<< "$routing_decline_block"
grep -Eq '^[[:space:]]*exit 10source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api adapter mtproxyl haproxy validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api mtproxyl haproxy warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
 <<< "$routing_decline_block"
! grep -Eq '^[[:space:]]*exit 0source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api adapter mtproxyl haproxy validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api mtproxyl haproxy warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
 <<< "$routing_decline_block"

source "$ROOT/profiles/remnawave-cascade/entry.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-entry" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system validate" ]]

source "$ROOT/profiles/remnawave-cascade/exit-panel.sh"
[[ "$PROFILE_ID" == "remnawave-cascade-exit-panel" ]]
[[ "${PROFILE_STAGES[*]}" == "preflight backup system remnawave api adapter mtproxyl haproxy validate warp-masque" ]]
[[ "${PROFILE_OPTIONAL_STAGES[*]}" == "api mtproxyl haproxy warp-masque" ]]

printf 'Installer profile stage declarations passed.\n'
