#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/lib"
cp "$ROOT/modules/03-network-adapter.sh" "$tmp/adapter.sh"

cat > "$tmp/lib/common.sh" <<'COMMON'
#!/usr/bin/env bash
require_root() { :; }
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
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

set +e
SD_ROOT="$tmp" TMP_ADAPTER="$tmp" SD_MODE=run bash "$tmp/adapter.sh" >"$tmp/run.out" 2>&1
status=$?
set -e
[[ "$status" -eq 12 ]] || { cat "$tmp/run.out" >&2; echo "Run mode must return manual hand-off status 12, got $status" >&2; exit 1; }
grep -q "MANUAL HAND-OFF REQUIRED" "$tmp/run.out"
grep -q "no Remnawave Config Profile was changed or verified" "$tmp/run.out"

SD_ROOT="$tmp" TMP_ADAPTER="$tmp" SD_MODE=check bash "$tmp/adapter.sh" >"$tmp/check.out" 2>&1
grep -q "MANUAL HAND-OFF" "$tmp/check.out"
echo "Network adapter manual hand-off status tests passed."
