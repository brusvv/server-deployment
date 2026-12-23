#!/usr/bin/env bash
set -Eeuo pipefail
# shellcheck disable=SC2154
trap 'status=$?; printf "[management-cli] failure at line %s: %s (exit %s)\\n" "$LINENO" "$BASH_COMMAND" "$status" >&2; exit "$status"' ERR
trap 'status=$?; if [[ "$status" -ne 0 ]]; then printf "[management-cli] EXIT failure: exit %s (last command: %s)\\n" "$status" "$BASH_COMMAND" >&2; fi' EXIT

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/installer" "$TMP/lib/routing" "$TMP/config" "$TMP/bin" "$TMP/checks" "$TMP/modules"
cat > "$TMP/checks/cascade-audit.sh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$SD_TEST_CASCADE_CAPTURE"
printf 'cascade audit fixture: %s\n' "$1"
SH
chmod +x "$TMP/checks/cascade-audit.sh"
cat > "$TMP/modules/07-backup.sh" <<'SH'
#!/usr/bin/env bash
[[ "${1:-}" == list && $# -eq 1 ]] || exit 2
printf 'backup fixture: %s\n' "$1"
printf '%s\n' "$@" > "$SD_TEST_BACKUP_CAPTURE"
SH
chmod +x "$TMP/modules/07-backup.sh"
cat > "$TMP/modules/09-remnawave-user-migration.sh" <<'SH'
#!/usr/bin/env bash
[[ "${1:-}" == audit && $# -eq 1 ]] || exit 2
printf '%s\n' "$@" > "$SD_TEST_USERS_AUDIT_CAPTURE"
printf 'users audit fixture\n'
SH
chmod +x "$TMP/modules/09-remnawave-user-migration.sh"
cp "$ROOT/installer/manage.sh" "$TMP/installer/manage.sh"
MENU_SOURCES=("$ROOT/installer/manage.sh" "$ROOT"/installer/management/menus/*.sh)
cp "$ROOT/manage.sh" "$TMP/manage.sh"
cp "$ROOT/installer/management-cli.sh" "$TMP/installer/management-cli.sh"
cp "$ROOT/installer/management-actions.sh" "$TMP/installer/management-actions.sh"
cp "$ROOT/lib/common.sh" "$TMP/lib/common.sh"
cp "$ROOT/lib/config.sh" "$TMP/lib/config.sh"
: > "$TMP/config/ports.env"
cat > "$TMP/config/services.env" <<'ENV'
MTPROXYL_SETTINGS="/fixture/mtproxyl/settings.conf"
HAPROXY_CONFIG="/fixture/haproxy/haproxy.cfg"
HAPROXY_BIN="/fixture/haproxy/haproxy"
HAPROXY_SERVICE="fixture-haproxy.service"
ENV

cat > "$TMP/bin/python3" <<'PY'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$SD_TEST_CAPTURE"
printf '{"status":"ACTIVE","state":"ACTIVE"}\n'
PY
chmod +x "$TMP/bin/python3"
export PATH="$TMP/bin:$PATH"
export SD_TEST_CAPTURE="$TMP/captured-args"
export SD_TEST_CASCADE_CAPTURE="$TMP/cascade-captured-role"
export SD_TEST_BACKUP_CAPTURE="$TMP/backup-captured-args"
export SD_TEST_USERS_AUDIT_CAPTURE="$TMP/users-audit-captured-args"
export SD_TEST_PREFLIGHT_CAPTURE="$TMP/preflight-args"
cat > "$TMP/install.sh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$SD_TEST_PREFLIGHT_CAPTURE"
printf 'preflight fixture passed\n'
SH
chmod +x "$TMP/install.sh"
export SD_LANGUAGE=en

# The interactive menu and CLI must use the same stable action IDs.
grep -Fq "source \"\$ROOT_DIR/installer/management-actions.sh\"" "$ROOT/installer/manage.sh"
grep -q 'management_action system.overview.inspect' "$ROOT/installer/manage.sh"
grep -q 'management_action system.validate' "${MENU_SOURCES[@]}"
grep -q 'management_action system.validate' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.status.inspect' "${MENU_SOURCES[@]}"
grep -q 'management_action routing.domain.inspect.quick' "${MENU_SOURCES[@]}"
grep -q 'management_action routing.sources.list' "${MENU_SOURCES[@]}"
grep -q 'management_action routing.clientwhitelist.sourcespreview' "${MENU_SOURCES[@]}"
grep -q 'management_action routing.sourceupdates.inspect' "${MENU_SOURCES[@]}"
grep -q 'management_action haproxy.bootstrap.inspect' "${MENU_SOURCES[@]}"
grep -q 'management_action mtproxyl.runtime.inspect' "${MENU_SOURCES[@]}"
grep -q 'management_action routing.status.inspect' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.domain.inspect.quick' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.sources.list' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.clientwhitelist.sourcespreview' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.sourceupdates.inspect' "$ROOT/installer/management-cli.sh"
grep -q 'management_action haproxy.bootstrap.inspect' "$ROOT/installer/management-cli.sh"
grep -q 'management_action mtproxyl.runtime.inspect' "$ROOT/installer/management-cli.sh"
grep -q '^    system.overview.inspect)' "$ROOT/installer/management-actions.sh"
grep -q '^    system.validate)' "$ROOT/installer/management-actions.sh"
grep -q '^    routing.status.inspect)' "$ROOT/installer/management-actions.sh"
grep -q '^    routing.domain.inspect.quick)' "$ROOT/installer/management-actions.sh"
grep -q '^    routing.sources.list)' "$ROOT/installer/management-actions.sh"
grep -q '^    routing.clientwhitelist.sourcespreview)' "$ROOT/installer/management-actions.sh"
if grep -Fq "python3 \"\$ROOT_DIR/lib/routing/protection_manager.py\" client-source-preview" "$ROOT/installer/management/menus/routing-domain-sources.sh"; then
  echo "Client Whitelist source preview bypasses the shared dispatcher" >&2
  exit 1
fi
grep -q '^    routing.sourceupdates.inspect)' "$ROOT/installer/management-actions.sh"
grep -q '^    haproxy.bootstrap.inspect)' "$ROOT/installer/management-actions.sh"
grep -q '^    mtproxyl.runtime.inspect)' "$ROOT/installer/management-actions.sh"
grep -q '^    ingress.providers.inspect)' "$ROOT/installer/management-actions.sh"
grep -q 'management_action ingress.providers.inspect' "$ROOT/installer/management-cli.sh"
grep -q 'management_action routing.domain.inspect.full' "$ROOT/installer/management-cli.sh"
grep -q '^    routing.domain.inspect.full)' "$ROOT/installer/management-actions.sh"
if grep -Fq "python3 \"\$ROOT_DIR/checks/ingress-provider-discover.py\"" "$ROOT/installer/management-cli.sh"; then
  echo "provider discovery CLI bypasses the shared dispatcher" >&2
  exit 1
fi
grep -Fq "data=\"\$(management_action haproxy.bootstrap.inspect --json" "${MENU_SOURCES[@]}"

help="$("$TMP/manage.sh" --help)"
grep -q "Server Deployment management CLI" <<<"$help"
grep -q "routing status --json" <<<"$help"
grep -q "routing inspect" <<<"$help"
grep -q "routing diagnostics" <<<"$help"
grep -q "routing protection xray-server-guard" <<<"$help"
grep -q "rollback-preview" <<<"$help"
grep -q "allowlist-status" <<<"$help"
grep -q "client-whitelist status" <<<"$help"
grep -q "client-whitelist disable-preview" <<<"$help"
grep -q "client-protection preview" <<<"$help"
grep -q "routing subscriptions inspect-xray-template" <<<"$help"
grep -q "routing sources --json" <<<"$help"
grep -q "client-whitelist-preview" <<<"$help"
grep -q "routing updates status --json" <<<"$help"
grep -q "routing updates report" <<<"$help"
grep -q "ingress providers inspect" <<<"$help"
grep -q "status --json" <<<"$help"
grep -q "preflight config" <<<"$help"
grep -q "diagnostics cascade-audit --role A|B" <<<"$help"
echo "[management-cli] help passed"
grep -q "remnawave users audit" <<<"$help"
set +e
"$TMP/manage.sh" remnawave users audit </dev/null > "$TMP/users-audit-no-tty.out" 2> "$TMP/users-audit-no-tty.err"; users_audit_no_tty=$?
set -e
[[ "$users_audit_no_tty" -eq 2 ]]
command -v script >/dev/null 2>&1 || { echo "script utility is required for TTY CLI fixture" >&2; exit 1; }
script -q -e -c "'$TMP/manage.sh' remnawave users audit" /dev/null > "$TMP/users-audit-pty.out"
grep -q "users audit fixture" "$TMP/users-audit-pty.out"
grep -qx "audit" "$SD_TEST_USERS_AUDIT_CAPTURE"
echo "[management-cli] interactive Remnawave users audit TTY dispatch passed"
"$TMP/manage.sh" diagnostics cascade-audit --role A > "$TMP/cascade-audit.out"
grep -qx "A" "$SD_TEST_CASCADE_CAPTURE"
grep -q "cascade audit fixture: A" "$TMP/cascade-audit.out"
"$TMP/manage.sh" diagnostics cascade-audit --role B > "$TMP/cascade-audit-b.out"
grep -qx "B" "$SD_TEST_CASCADE_CAPTURE"
set +e
"$TMP/manage.sh" diagnostics cascade-audit > "$TMP/cascade-missing.out" 2> "$TMP/cascade-missing.err"; cascade_missing=$?
"$TMP/manage.sh" diagnostics cascade-audit --role C > "$TMP/cascade-invalid.out" 2> "$TMP/cascade-invalid.err"; cascade_invalid=$?
"$TMP/manage.sh" diagnostics cascade-audit --role A extra > "$TMP/cascade-extra.out" 2> "$TMP/cascade-extra.err"; cascade_extra=$?
set -e
[[ "$cascade_missing" -eq 2 && "$cascade_invalid" -eq 2 && "$cascade_extra" -eq 2 ]]
echo "[management-cli] cascade audit role validation passed"
"$TMP/manage.sh" backup list > "$TMP/backup-list.out"
grep -q "backup fixture: list" "$TMP/backup-list.out"
grep -qx "list" "$SD_TEST_BACKUP_CAPTURE"
set +e
"$TMP/manage.sh" backup > "$TMP/backup-missing.out" 2> "$TMP/backup-missing.err"; backup_missing=$?
"$TMP/manage.sh" backup list extra > "$TMP/backup-extra.out" 2> "$TMP/backup-extra.err"; backup_extra=$?
set -e
[[ "$backup_missing" -eq 2 && "$backup_extra" -eq 2 ]]
echo "[management-cli] backup listing dispatch and argument validation passed"
"$TMP/manage.sh" preflight config > "$TMP/preflight.out"
grep -q "preflight fixture passed" "$TMP/preflight.out"
grep -qx -- "--check" "$SD_TEST_PREFLIGHT_CAPTURE"
echo "[management-cli] shared preflight action passed"

"$TMP/manage.sh" routing subscriptions inspect-xray-template > "$TMP/template-inspect.out"
grep -q '"status":"ACTIVE"' "$TMP/template-inspect.out"
grep -q "$TMP/lib/routing/whitelist/api.py" "$SD_TEST_CAPTURE"
grep -qx "inspect-client-xray" <(tail -n 1 "$SD_TEST_CAPTURE")
set +e
"$TMP/manage.sh" routing subscriptions > "$TMP/template-missing.out" 2> "$TMP/template-missing.err"; template_missing=$?
"$TMP/manage.sh" routing subscriptions inspect-xray-template extra > "$TMP/template-extra.out" 2> "$TMP/template-extra.err"; template_extra=$?
set -e
[[ "$template_missing" -eq 2 && "$template_extra" -eq 2 ]]
echo "[management-cli] Xray template inspection dispatch and argument validation passed"

"$TMP/manage.sh" status --json > "$TMP/overview.json"
grep -q '"status":"ACTIVE"' "$TMP/overview.json"
grep -q "$TMP/lib/system_overview.py" "$SD_TEST_CAPTURE"
grep -qx -- "--json" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] overview status passed"

"$TMP/manage.sh" routing status --json > "$TMP/status.json"
grep -q '"status":"ACTIVE"' "$TMP/status.json"
grep -q "$TMP/lib/routing/protection_manager.py" "$SD_TEST_CAPTURE"
grep -qx "status" <(tail -n 1 "$SD_TEST_CAPTURE")
"$TMP/manage.sh" routing inspect --all-inbounds > "$TMP/route-inspect.out"
grep -q '"status":"ACTIVE"' "$TMP/route-inspect.out"
grep -q "$TMP/lib/domain_route_inspector.py" "$SD_TEST_CAPTURE"
grep -qx -- "--quick" <(sed -n '2p' "$SD_TEST_CAPTURE")
grep -qx -- "--all-inbounds" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] quick route inspection passed"

set +e
"$TMP/manage.sh" routing inspect --unknown > "$TMP/route-invalid.out" 2> "$TMP/route-invalid.err"
route_invalid_status=$?
set -e
[[ "$route_invalid_status" -eq 2 ]]
grep -q "routing inspect" "$TMP/route-invalid.err"
echo "[management-cli] quick route argument validation passed"

"$TMP/manage.sh" routing diagnostics > "$TMP/full-route.out"
grep -q '"status":"ACTIVE"' "$TMP/full-route.out"
grep -q "$TMP/lib/domain_route_inspector.py" "$SD_TEST_CAPTURE"
[[ "$(wc -l < "$SD_TEST_CAPTURE")" -eq 1 ]]
echo "[management-cli] full route diagnostics passed"

set +e
"$TMP/manage.sh" routing diagnostics --unexpected > "$TMP/full-route-invalid.out" 2> "$TMP/full-route-invalid.err"
full_route_invalid_status=$?
set -e
[[ "$full_route_invalid_status" -eq 2 ]]
grep -q "routing diagnostics" "$TMP/full-route-invalid.err"
echo "[management-cli] full route argument validation passed"


echo "[management-cli] routing status passed"

"$TMP/manage.sh" routing sources client-whitelist-preview > "$TMP/client-whitelist-source-preview.json"
grep -q "$TMP/lib/routing/protection_manager.py" "$SD_TEST_CAPTURE"
grep -qx "client-source-preview" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Client Whitelist source preview passed"

set +e
"$TMP/manage.sh" routing sources client-whitelist-preview --unexpected > "$TMP/source-preview-invalid.out" 2> "$TMP/source-preview-invalid.err"
source_preview_invalid=$?
set -e
[[ "$source_preview_invalid" -eq 2 ]]
echo "[management-cli] Client Whitelist source preview argument validation passed"

"$TMP/manage.sh" routing protection xray-server-guard inspect --profile-name StealConfig > "$TMP/server-guard-inspect.json"
grep -q "$TMP/lib/routing/server_guard.py" "$SD_TEST_CAPTURE"
grep -qx "inspect" <(sed -n '2p' "$SD_TEST_CAPTURE")
grep -qx -- "--profile-name" <(sed -n '3p' "$SD_TEST_CAPTURE")
grep -qx "StealConfig" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard inspect passed"

"$TMP/manage.sh" routing protection xray-server-guard preview --profile-name ExplicitProfile > "$TMP/server-guard-preview.json"
grep -q "$TMP/lib/routing/server_guard.py" "$SD_TEST_CAPTURE"
grep -qx "preview" <(sed -n '2p' "$SD_TEST_CAPTURE")
grep -qx "ExplicitProfile" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard preview passed"

"$TMP/manage.sh" routing protection xray-server-guard rollback-preview --profile-name ExplicitProfile > "$TMP/server-guard-rollback-preview.json"
grep -q "$TMP/lib/routing/server_guard.py" "$SD_TEST_CAPTURE"
grep -qx "rollback-preview" <(sed -n '2p' "$SD_TEST_CAPTURE")
grep -qx -- "--profile-name" <(sed -n '3p' "$SD_TEST_CAPTURE")
grep -qx "ExplicitProfile" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard rollback preview passed"

"$TMP/manage.sh" routing protection xray-server-guard rollback-preview --profile-name ExplicitProfile --backup backup.json > "$TMP/server-guard-rollback-preview-backup.json"
grep -qx -- "--backup" <(tail -n 2 "$SD_TEST_CAPTURE" | head -n 1)
grep -qx "backup.json" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard rollback preview backup selection passed"

"$TMP/manage.sh" routing protection xray-server-guard backups --profile-name ExplicitProfile > "$TMP/server-guard-backups.json"
grep -qx "list-backups" <(sed -n '2p' "$SD_TEST_CAPTURE")
grep -qx "ExplicitProfile" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard backup listing passed"

"$TMP/manage.sh" routing protection xray-server-guard allowlist-status > "$TMP/server-guard-allowlist.json"
grep -qx "allowlist-status" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Server Guard allowlist inspection passed"

"$TMP/manage.sh" routing protection nftables-guard preview > "$TMP/nftables-guard-preview.json"
grep -q "$TMP/lib/routing/protection_manager.py" "$SD_TEST_CAPTURE"
grep -qx "nftables-guard-preview" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] nftables Guard preview passed"

set +e
"$TMP/manage.sh" routing protection nftables-guard apply > "$TMP/nftables-guard-invalid.out" 2> "$TMP/nftables-guard-invalid.err"; nftables_invalid_status=$?
set -e
[[ "$nftables_invalid_status" -eq 2 ]]
echo "[management-cli] nftables Guard CLI argument validation passed"

"$TMP/manage.sh" routing protection client-whitelist status > "$TMP/client-whitelist-status.json"
grep -q '"status":"ACTIVE"' "$TMP/client-whitelist-status.json"
grep -q "$TMP/lib/routing/client_protection.py" "$SD_TEST_CAPTURE"
grep -qx "status" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Client Whitelist status passed"

set +e
"$TMP/manage.sh" routing protection client-whitelist > "$TMP/client-whitelist-missing.out" 2> "$TMP/client-whitelist-missing.err"; client_whitelist_missing=$?
"$TMP/manage.sh" routing protection client-whitelist status --unexpected > "$TMP/client-whitelist-extra.out" 2> "$TMP/client-whitelist-extra.err"; client_whitelist_extra=$?
set -e
[[ "$client_whitelist_missing" -eq 2 && "$client_whitelist_extra" -eq 2 ]]
echo "[management-cli] Client Whitelist status argument validation passed"

"$TMP/manage.sh" routing protection client-protection preview > "$TMP/client-protection-preview.json"
grep -q "$TMP/lib/routing/client_protection.py" "$SD_TEST_CAPTURE"
grep -qx "preview" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Client Protection preview passed"

"$TMP/manage.sh" routing protection client-whitelist disable-preview > "$TMP/client-whitelist-disable-preview.json"
grep -q "$TMP/lib/routing/client_protection.py" "$SD_TEST_CAPTURE"
grep -qx "disable-preview" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] Client Whitelist disable preview passed"

set +e
"$TMP/manage.sh" routing protection client-protection preview --unexpected > "$TMP/client-protection-preview-invalid.out" 2> "$TMP/client-protection-preview-invalid.err"; client_protection_preview_invalid=$?
"$TMP/manage.sh" routing protection client-whitelist disable-preview --unexpected > "$TMP/client-whitelist-disable-invalid.out" 2> "$TMP/client-whitelist-disable-invalid.err"; client_whitelist_disable_invalid=$?
set -e
[[ "$client_protection_preview_invalid" -eq 2 && "$client_whitelist_disable_invalid" -eq 2 ]]
echo "[management-cli] Client Whitelist preview argument validation passed"


set +e
"$TMP/manage.sh" routing protection xray-server-guard inspect > "$TMP/server-guard-missing.out" 2> "$TMP/server-guard-missing.err"; missing_profile_status=$?
"$TMP/manage.sh" routing protection xray-server-guard inspect --profile-name > "$TMP/server-guard-empty.out" 2> "$TMP/server-guard-empty.err"; empty_profile_status=$?
"$TMP/manage.sh" routing protection xray-server-guard inspect --profile-name One --profile-name Two > "$TMP/server-guard-repeat.out" 2> "$TMP/server-guard-repeat.err"; repeat_profile_status=$?
"$TMP/manage.sh" routing protection xray-server-guard inspect --unknown Value > "$TMP/server-guard-unknown.out" 2> "$TMP/server-guard-unknown.err"; unknown_profile_status=$?
set -e
[[ "$missing_profile_status" -eq 2 && "$empty_profile_status" -eq 2 && "$repeat_profile_status" -eq 2 && "$unknown_profile_status" -eq 2 ]]
echo "[management-cli] Server Guard profile argument validation passed"

set +e
"$TMP/manage.sh" routing protection xray-server-guard rollback-preview --profile-name P --backup > "$TMP/rollback-missing-backup.out" 2> "$TMP/rollback-missing-backup.err"; rollback_missing_backup_status=$?
"$TMP/manage.sh" routing protection xray-server-guard rollback-preview --profile-name P --backup one --backup two > "$TMP/rollback-repeat-backup.out" 2> "$TMP/rollback-repeat-backup.err"; rollback_repeat_backup_status=$?
"$TMP/manage.sh" routing protection xray-server-guard backups --profile-name > "$TMP/backups-missing.out" 2> "$TMP/backups-missing.err"; backups_missing_status=$?
"$TMP/manage.sh" routing protection xray-server-guard allowlist-status --unexpected > "$TMP/allowlist-invalid.out" 2> "$TMP/allowlist-invalid.err"; allowlist_invalid_status=$?
set -e
[[ "$rollback_missing_backup_status" -eq 2 && "$rollback_repeat_backup_status" -eq 2 && "$backups_missing_status" -eq 2 && "$allowlist_invalid_status" -eq 2 ]]
echo "[management-cli] Server Guard read-only argument validation passed"



"$TMP/manage.sh" routing sources --json > "$TMP/sources.json"
grep -q '"status":"ACTIVE"' "$TMP/sources.json"
grep -q "$TMP/lib/routing/protection_manager.py" "$SD_TEST_CAPTURE"
grep -qx "sources-show" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] routing sources passed"

"$TMP/manage.sh" routing updates status --json > "$TMP/updates.json"
grep -q '"status":"ACTIVE"' "$TMP/updates.json"
grep -q "$TMP/lib/routing/source_auto_update.py" "$SD_TEST_CAPTURE"
grep -qx "status" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] routing updates status passed"
"$TMP/manage.sh" routing updates report > "$TMP/source-update-report.out"
grep -q "$TMP/lib/routing/source_auto_update.py" "$SD_TEST_CAPTURE"
grep -qx "report" <(tail -n 1 "$SD_TEST_CAPTURE")
set +e
"$TMP/manage.sh" routing updates report extra > "$TMP/source-update-report-extra.out" 2> "$TMP/source-update-report-extra.err"; source_report_extra=$?
set -e
[[ "$source_report_extra" -eq 2 ]]
echo "[management-cli] source-update report dispatch and argument validation passed"

"$TMP/manage.sh" ingress haproxy-bootstrap status --json > "$TMP/haproxy.json"
grep -q "$TMP/lib/haproxy_bootstrap_manager.py" "$SD_TEST_CAPTURE"
grep -q -- "--services-env" "$SD_TEST_CAPTURE"
grep -qx "$TMP/config/services.env" <(grep -A1 -- "--services-env" "$SD_TEST_CAPTURE" | tail -n 1)
grep -q -- "--config" "$SD_TEST_CAPTURE"
grep -q -- "--service" "$SD_TEST_CAPTURE"
grep -qx "status" <(grep -v '^--' "$SD_TEST_CAPTURE" | tail -n 1)
grep -qx -- "--json" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] haproxy status passed"

"$TMP/manage.sh" ingress mtproxyl inspect > "$TMP/mtproxyl.txt"
grep -q "$TMP/checks/mtproxyl-runtime-inspect.py" "$SD_TEST_CAPTURE"
grep -q -- "--settings" "$SD_TEST_CAPTURE"
grep -q -- "--target-public-port" "$SD_TEST_CAPTURE"
echo "[management-cli] mtproxyl inspect passed"

"$TMP/manage.sh" ingress mtproxyl inspect --json > "$TMP/mtproxyl.json"
grep -q "$TMP/checks/mtproxyl-runtime-inspect.py" "$SD_TEST_CAPTURE"
grep -qx -- "--json" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] mtproxyl JSON inspect passed"

"$TMP/manage.sh" ingress providers inspect --runtime-report "$TMP/runtime.json" --json > "$TMP/providers.json"
grep -q "$TMP/checks/ingress-provider-discover.py" "$SD_TEST_CAPTURE"
grep -q -- "--services-env" "$SD_TEST_CAPTURE"
grep -q -- "--runtime-report" "$SD_TEST_CAPTURE"
grep -qx "$TMP/runtime.json" <(grep -A1 -- "--runtime-report" "$SD_TEST_CAPTURE" | tail -n 1)
grep -qx -- "--json" <(tail -n 1 "$SD_TEST_CAPTURE")
echo "[management-cli] ingress provider discovery with explicit runtime report passed"

set +e
"$TMP/manage.sh" ingress providers inspect --runtime-report > "$TMP/providers-invalid.out" 2> "$TMP/providers-invalid.err"
providers_invalid_status=$?
set -e
[[ "$providers_invalid_status" -eq 2 ]]
grep -q -- "--runtime-report requires" "$TMP/providers-invalid.err"
echo "[management-cli] ingress provider argument validation passed"

set +e
"$TMP/manage.sh" unknown > "$TMP/unknown.out" 2> "$TMP/unknown.err"
unknown_status=$?
"$TMP/manage.sh" > "$TMP/no-tty.out" 2> "$TMP/no-tty.err"
no_tty_status=$?
set -e
[[ "$unknown_status" -eq 2 ]]
grep -q "unknown command" "$TMP/unknown.err"
[[ "$no_tty_status" -eq 2 ]]
grep -q "requires an interactive terminal" "$TMP/no-tty.err"
echo "[management-cli] error and no-tty handling passed"

echo "Management CLI routing tests passed."
