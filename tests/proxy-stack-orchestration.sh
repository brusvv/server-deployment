#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"

run_case() {
  local name="$1" adapter_status="$2" mtproxyl_status="$3" haproxy_status="$4" expected_status="$5" expected_trace="$6"
  local tmp repo status trace output
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  trace="$tmp/trace.log"
  mkdir -p "$repo/lib" "$repo/modules"
  cp "$ROOT/modules/15-proxy-stack.sh" "$repo/modules/15-proxy-stack.sh"

  cat > "$repo/lib/common.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
EOF
  cat > "$repo/modules/03-network-adapter.sh" <<'EOF'
#!/usr/bin/env bash
printf 'adapter\n' >> "$TEST_TRACE"
exit "${TEST_ADAPTER_STATUS:-0}"
EOF
  cat > "$repo/modules/04-mtproxyl.sh" <<'EOF'
#!/usr/bin/env bash
printf 'mtproxyl\n' >> "$TEST_TRACE"
exit "${TEST_MTPROXYL_STATUS:-0}"
EOF
  cat > "$repo/modules/05-haproxy.sh" <<'EOF'
#!/usr/bin/env bash
printf 'haproxy\n' >> "$TEST_TRACE"
exit "${TEST_HAPROXY_STATUS:-0}"
EOF

  set +e
  output="$(SD_ROOT="$repo" SD_MODE=check TEST_TRACE="$trace" TEST_ADAPTER_STATUS="$adapter_status" TEST_MTPROXYL_STATUS="$mtproxyl_status" TEST_HAPROXY_STATUS="$haproxy_status" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e

  local actual_trace=""
  [[ ! -f "$trace" ]] || actual_trace="$(cat "$trace")"
  if [[ "$status" != "$expected_status" ]]; then
    printf 'FAIL %s: exit %s expected %s\n%s\n' "$name" "$status" "$expected_status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  if [[ "$actual_trace" != "$expected_trace" ]]; then
    printf 'FAIL %s: trace %q expected %q\n%s\n' "$name" "$actual_trace" "$expected_trace" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  case "$name" in
    "HAProxy cancelled")
      grep -Fq "proxy stack is PARTIAL" <<< "$output" || { printf '%s\n' "$output" >&2; rm -rf "$tmp"; return 1; }
      ;;
    "MTProxyL declined")
      grep -Fq "Proxy stack skipped" <<< "$output" || { printf '%s\n' "$output" >&2; rm -rf "$tmp"; return 1; }
      ;;
  esac
  rm -rf "$tmp"
}

run_case "all stages succeed" 0 0 0 0 

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
adapter\nmtproxyl\nhaproxy'
run_case "adapter failed" 42 0 0 42 "adapter"
run_case "MTProxyL declined" 0 10 0 10 

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
adapter\nmtproxyl'
run_case "MTProxyL optional hand-off incomplete" 0 11 0 11 

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
adapter\nmtproxyl'
run_case "HAProxy cancelled" 0 0 10 11 

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
adapter\nmtproxyl\nhaproxy'
run_case "HAProxy fatal error" 0 0 42 42 

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
adapter\nmtproxyl\nhaproxy'

printf 'Combined MTProxyL + HAProxy stage orchestration tests passed.\n'
