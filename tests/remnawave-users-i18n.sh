#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$ROOT/lib/remnawave-users.sh"

ru="$(SD_LANGUAGE=ru _users_msg "Target Panel URL" "URL целевой панели")"
en="$(SD_LANGUAGE=en _users_msg "Target Panel URL" "URL целевой панели")"
[[ "$ru" == "URL целевой панели" ]]
[[ "$en" == "Target Panel URL" ]]
ru_regional="$(SD_LANGUAGE=ru_RU _users_msg "Target Panel URL" "URL целевой панели")"
[[ "$ru_regional" == "URL целевой панели" ]]

grep -Fq 'Target Panel URL (https://panel.example.com)' "$ROOT/lib/remnawave-users.sh"
grep -Fq 'Для запуска введите yes' "$ROOT/lib/remnawave-users.sh"
grep -Fq 'Type yes to start' "$ROOT/lib/remnawave-users.sh"
grep -Fq 'Remnawave related-data audit (read-only)' "$ROOT/lib/remnawave-users.sh"
grep -Fq 'Аудит связанных данных Remnawave (только чтение)' "$ROOT/lib/remnawave-users.sh"
grep -Fq 'umask 077' "$ROOT/lib/remnawave-users.sh"
grep -Fq "chmod 600 \"\$auth_config\"" "$ROOT/lib/remnawave-users.sh"
grep -Fq 'unset token' "$ROOT/lib/remnawave-users.sh"
grep -Fq "trap 'rm -rf \"\$tmpdir\"' EXIT" "$ROOT/lib/remnawave-users.sh"
grep -Fq -- "--slurpfile source \"\$source_json\"" "$ROOT/lib/remnawave-users.sh"
if grep -Fq -- "--argjson source \"\$user_line\"" "$ROOT/lib/remnawave-users.sh"; then
  echo "Remnawave audit exposes source credential fields in jq process arguments" >&2
  exit 1
fi
# The test intentionally searches for a literal shell expression.
# shellcheck disable=SC2016
grep -Fq 'if [[ "${SD_LANGUAGE:-ru}" == ru* ]]' "$ROOT/modules/09-remnawave-user-migration.sh"

echo "Remnawave users helper localization checks passed."
