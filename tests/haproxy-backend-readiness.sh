#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SD_ROOT="$ROOT"
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/port-discovery.sh"

ss_output=""
ss() { printf '%s\n' "$ss_output"; }

expect_ready() {
  local label="$1" host="$2" port="$3" process="$4"
  if ! check_backend_listener "$label" "$host" "$port" "$process"; then
    echo "Expected backend listener to be ready: $label $host:$port ($process)" >&2
    exit 1
  fi
}
expect_not_ready() {
  local label="$1" host="$2" port="$3" process="$4"
  if check_backend_listener "$label" "$host" "$port" "$process"; then
    echo "Unexpected backend listener readiness: $label $host:$port ($process)" >&2
    exit 1
  fi
}

ss_output='LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=123,fd=3))'
expect_ready "Xray" "127.0.0.1" "1443" "rw-core"
expect_not_ready "Xray" "127.0.0.1" "1443" "haproxy"
expect_not_ready "Xray" "127.0.0.2" "1443" "rw-core"
expect_not_ready "Xray" "127.0.0.1" "1444" "rw-core"

ss_output='LISTEN 0 4096 [::1]:1443 *:* users:(("rw-core",pid=123,fd=3))'
expect_ready "Xray IPv6" "::1" "1443" "rw-core"

ss_output='LISTEN 0 4096 0.0.0.0:1443 0.0.0.0:* users:(("rw-core",pid=123,fd=3))'
expect_ready "Wildcard bind" "0.0.0.0" "1443" "rw-core"

ss_output=""
expect_not_ready "Missing backend" "127.0.0.1" "1443" "rw-core"

echo "HAProxy backend listener readiness tests passed."
