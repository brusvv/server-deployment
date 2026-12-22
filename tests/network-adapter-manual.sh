#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/lib" "$tmp/bin"
cp "$ROOT/modules/03-network-adapter.sh" "$tmp/adapter.sh"

cat > "$tmp/lib/common.sh" <<'COMMON'
#!/usr/bin/env bash
require_root() { :; }
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
sd_msg() {
  if [[ "${SD_LANGUAGE:-ru}" == ru* ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi
}
_ui_color() { printf '%s' "$2"; }
COMMON
cat > "$tmp/lib/config.sh" <<'CONFIG'
#!/usr/bin/env bash
load_config() {
  XRAY_LOOPBACK_HOST=127.0.0.1
  XRAY_LOOPBACK_PORT=1443
  NGINX_SOCKET=/dev/shm/nginx.sock
  SD_PORT_PLAN_FILE="${TMP_ADAPTER}/missing-port-plan.json"
}
CONFIG
: > "$tmp/lib/port-discovery.sh"

cat > "$tmp/bin/python3" <<'PYTHON'
#!/usr/bin/env bash
if [[ "${1:-}" == "$SD_ROOT/lib/remnawave_api.py" ]]; then
  action="${2:-}"
  printf '%s\n' "$action" >> "$SD_TEST_API_CALLS"
  case "$action" in
    status)
      exit "${SD_TEST_STATUS_EXIT:-10}"
      ;;
    inspect-config-profile)
      [[ -t 0 ]] || { echo "Config Profile picker stdin must remain a TTY" >&2; exit 97; }
      IFS= read -r selection || selection="<EOF>"
      printf '%s\n' "$selection" > "$SD_TEST_SELECTION"
      printf 'Config Profile inspection fixture: %s\n' "$selection"
      exit "${SD_TEST_INSPECT_EXIT:-0}"
      ;;
  esac
fi
exec /usr/bin/python3 "$@"
PYTHON
chmod +x "$tmp/bin/python3"
export PATH="$tmp/bin:$PATH"
export SD_ROOT="$tmp" TMP_ADAPTER="$tmp"
export SD_TEST_API_CALLS="$tmp/api-calls"
export SD_TEST_SELECTION="$tmp/selection"

run_stage_pty() {
  local label="$1" mode="$2" dry_run="$3"
  printf '1\n' | env \
    SD_ROOT="$tmp" TMP_ADAPTER="$tmp" \
    SD_TEST_API_CALLS="$SD_TEST_API_CALLS" SD_TEST_SELECTION="$SD_TEST_SELECTION" \
    SD_TEST_STATUS_EXIT="${SD_TEST_STATUS_EXIT:-10}" \
    SD_TEST_INSPECT_EXIT="${SD_TEST_INSPECT_EXIT:-0}" \
    SD_LANGUAGE=en PATH="$PATH" SD_MODE="$mode" SD_DRY_RUN="$dry_run" \
    script -q -e -c "bash \"$tmp/adapter.sh\"" /dev/null > "$tmp/$label.out" 2>&1
}

# Non-TTY run must not probe the Panel and must retain the manual hand-off status.
: > "$SD_TEST_API_CALLS"
set +e
SD_LANGUAGE=en SD_MODE=run SD_DRY_RUN=0 bash "$tmp/adapter.sh" > "$tmp/run-no-tty.out" 2>&1
status=$?
set -e
[[ "$status" -eq 12 ]] || { cat "$tmp/run-no-tty.out" >&2; echo "Run mode must return 12, got $status" >&2; exit 1; }
grep -q "MANUAL RUNTIME HAND-OFF REQUIRED" "$tmp/run-no-tty.out"
grep -q "this stage never changes the Config Profile" "$tmp/run-no-tty.out"
[[ ! -s "$SD_TEST_API_CALLS" ]]

# --check and --dry-run are non-interactive/read-only and must not probe the Panel,
# even when /dev/tty exists.
: > "$SD_TEST_API_CALLS"
run_stage_pty check-no-api check 0
grep -q "MANUAL HAND-OFF" "$tmp/check-no-api.out"
[[ ! -s "$SD_TEST_API_CALLS" ]]

: > "$SD_TEST_API_CALLS"
run_stage_pty dry-run-no-api run 1
[[ ! -s "$SD_TEST_API_CALLS" ]]

# An unavailable API token (status 10) must skip the optional GET-only picker,
# while preserving MANUAL_REQUIRED status 12 for the whole adapter stage.
: > "$SD_TEST_API_CALLS"
SD_TEST_STATUS_EXIT=10 SD_TEST_INSPECT_EXIT=0
export SD_TEST_STATUS_EXIT SD_TEST_INSPECT_EXIT
set +e
run_stage_pty no-token run 0
status=$?
set -e
[[ "$status" -eq 12 ]] || { cat "$tmp/no-token.out" >&2; echo "No-token run must return 12, got $status" >&2; exit 1; }
grep -qx "status" "$SD_TEST_API_CALLS"
if grep -qx "inspect-config-profile" "$SD_TEST_API_CALLS"; then
  echo "Config Profile inspection must be skipped when the API token is unavailable" >&2
  exit 1
fi

# A stored-profile PASS is still only configuration evidence: even when the
# GET-only picker succeeds, the adapter must end in MANUAL_REQUIRED (12).
: > "$SD_TEST_API_CALLS"
rm -f "$SD_TEST_SELECTION"
SD_TEST_STATUS_EXIT=0 SD_TEST_INSPECT_EXIT=0
export SD_TEST_STATUS_EXIT SD_TEST_INSPECT_EXIT
set +e
run_stage_pty profile-pass-still-manual run 0
status=$?
set -e
[[ "$status" -eq 12 ]] || { cat "$tmp/profile-pass-still-manual.out" >&2; echo "Profile PASS must not bypass manual status 12, got $status" >&2; exit 1; }
grep -qx "status" "$SD_TEST_API_CALLS"
grep -qx "inspect-config-profile" "$SD_TEST_API_CALLS"
[[ "$(cat "$SD_TEST_SELECTION")" == "1" ]]
grep -q "Config Profile settings passed" "$tmp/profile-pass-still-manual.out"
grep -q "MANUAL RUNTIME HAND-OFF REQUIRED" "$tmp/profile-pass-still-manual.out"

echo "Network adapter MANUAL_REQUIRED, TTY picker and read-only hand-off tests passed."
