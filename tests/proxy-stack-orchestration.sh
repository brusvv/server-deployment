#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd -P)"

make_common() {
  local repo="$1"
  mkdir -p "$repo/lib" "$repo/modules" "$repo/mtproxyl" "$repo/scripts"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$repo/scripts/mtproxyl-bootstrap-wrapper.sh"
  chmod 0700 "$repo/scripts/mtproxyl-bootstrap-wrapper.sh"
  cat > "$repo/lib/common.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
EOF
  cp "$ROOT/modules/15-proxy-stack.sh" "$repo/modules/15-proxy-stack.sh"
}

run_fresh_case() {
  local name="$1" adapter_status="$2" preflight_status="$3" expected_status="$4" expected_trace="$5"
  local tmp repo trace output status actual_trace
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  trace="$tmp/trace.log"
  make_common "$repo"

  cat > "$repo/modules/03-network-adapter.sh" <<'EOF'
#!/usr/bin/env bash
printf 'adapter\n' >> "$TEST_TRACE"
exit "${TEST_ADAPTER_STATUS:-0}"
EOF
  cat > "$repo/modules/04-mtproxyl.sh" <<'EOF'
#!/usr/bin/env bash
printf 'mtproxyl-preflight\n' >> "$TEST_TRACE"
exit "${TEST_MTPROXYL_STATUS:-0}"
EOF

  set +e
  output="$(SD_ROOT="$repo" SD_MODE=check MTProxyL_DIR="$repo/mtproxyl" MTPROXYL_SETTINGS="$repo/mtproxyl/settings.conf" HAPROXY_CONFIG="$repo/mtproxyl/haproxy-custom.cfg" HAPROXY_BIN="$repo/bin/haproxy" TEST_TRACE="$trace" TEST_ADAPTER_STATUS="$adapter_status" TEST_MTPROXYL_STATUS="$preflight_status" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e

  actual_trace=""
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
  rm -rf "$tmp"
}

run_installed_case() {
  local name="$1" custom_enabled="$2" manager_state="$3" expected_status="$4" expected_text="$5"
  local tmp repo mtproxyl cli manager settings cfg bin output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  : > "$settings"
  : > "$cfg"
  cat > "$bin" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  cat > "$cli" <<EOF
#!/usr/bin/env bash
if [[ "\$*" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":$custom_enabled,"active":$custom_enabled,"front":"haproxy"}'
  exit 0
fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json, os
print(json.dumps({"state": os.environ.get("TEST_MANAGER_STATE", "OFF")}))
EOF
  chmod 0755 "$bin" "$cli"

  set +e
  output="$(SD_ROOT="$repo" SD_MODE=check MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" TEST_MANAGER_STATE="$manager_state" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e

  if [[ "$status" != "$expected_status" ]]; then
    printf 'FAIL %s: exit %s expected %s\n%s\n' "$name" "$status" "$expected_status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  if [[ -n "$expected_text" ]] && ! grep -Fq "$expected_text" <<< "$output"; then
    printf 'FAIL %s: expected output %q\n%s\n' "$name" "$expected_text" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_unreviewed_installer_case() {
  local tmp repo output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  make_common "$repo"
  mkdir -p "$repo/scripts"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$repo/scripts/mtproxyl-bootstrap-wrapper.sh"
  chmod 0700 "$repo/scripts/mtproxyl-bootstrap-wrapper.sh"
  printf '#!/usr/bin/env bash\necho unreviewed\n' > "$tmp/unreviewed.sh"
  chmod 0700 "$tmp/unreviewed.sh"
  set +e
  output="$(SD_ROOT="$repo" SD_MODE=run MTPROXYL_INSTALLER_LOCAL="$tmp/unreviewed.sh" \
    MTProxyL_DIR="$repo/mtproxyl" MTPROXYL_SETTINGS="$repo/mtproxyl/settings.conf" \
    HAPROXY_CONFIG="$repo/mtproxyl/haproxy-custom.cfg" HAPROXY_BIN="$repo/bin/haproxy" \
    bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 11 ]] || ! grep -Fq "Unreviewed MTProxyL installer path" <<< "$output"; then
    printf 'FAIL unreviewed installer rejection: exit=%s\n%s\n' "$status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_partial_footprint_case() {
  local tmp repo mtproxyl output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl"
  : > "$mtproxyl/settings.conf"
  set +e
  output="$(SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$mtproxyl/settings.conf" HAPROXY_CONFIG="$mtproxyl/haproxy-custom.cfg" HAPROXY_BIN="$tmp/haproxy" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 11 ]] || ! grep -Fq "partial MTProxyL installation" <<< "$output"; then
    printf 'FAIL partial install recovery gate: exit=%s\n%s\n' "$status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_deferred_sni_case() {
  local tmp repo mtproxyl settings cfg cli bin manager output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl" "$repo/bin"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  : > "$settings"
  : > "$cfg"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin"
  cat > "$repo/bin/ss" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  local start_marker="$tmp/telemt-start-called"
  cat > "$cli" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then touch "$START_MARKER"; exit 0; fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json
print(json.dumps({"state": "OFF"}))
EOF
  chmod 0755 "$repo/bin/ss" "$bin" "$cli"
  set +e
  output="$(PATH="$repo/bin:$PATH" SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" START_MARKER="$start_marker" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 12 ]] || ! grep -Fq "SNI bootstrap stays OFF" <<< "$output" || [[ -e "$start_marker" ]]; then
    printf 'FAIL deferred SNI without loopback: exit=%s\n%s\n' "$status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}


run_fresh_adapter_manual_deferred_case() {
  local tmp repo mtproxyl settings cfg cli bin manager output status trace
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/bin/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  trace="$tmp/trace.log"
  make_common "$repo"
  mkdir -p "$repo/bin" "$tmp/bin"

  cat > "$repo/modules/03-network-adapter.sh" <<'EOF'
#!/usr/bin/env bash
printf 'adapter\n' >> "$TEST_TRACE"
exit 12
EOF
  cat > "$repo/modules/04-mtproxyl.sh" <<'EOF'
#!/usr/bin/env bash
printf 'mtproxyl-install\n' >> "$TEST_TRACE"
mkdir -p "$TEST_MT_DIR" "$(dirname "$TEST_HAPROXY_BIN")"
: > "$TEST_SETTINGS"
: > "$TEST_CONFIG"
cat > "$TEST_CLI" <<'CLI'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then touch "$TEST_START_MARKER"; exit 0; fi
exit 1
CLI
  chmod 0700 "$TEST_CLI"
  # The pinned MTProxyL install command starts its independent MTProto engine
  # on the temporary bootstrap port (24443); it does not activate SNI ingress.
  touch "$TEST_BOOTSTRAP_START_MARKER"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$TEST_HAPROXY_BIN"
  chmod 0700 "$TEST_HAPROXY_BIN"
EOF
  cat > "$manager" <<'EOF'
import json
print(json.dumps({"state": "OFF"}))
EOF
  cat > "$repo/bin/ss" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
  chmod 0700 "$repo/bin/ss"

  set +e
  output="$(PATH="$repo/bin:$PATH" SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" \
    MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" \
    TEST_TRACE="$trace" TEST_MT_DIR="$mtproxyl" TEST_SETTINGS="$settings" \
    TEST_CONFIG="$cfg" TEST_CLI="$cli" TEST_HAPROXY_BIN="$bin" \
    TEST_BOOTSTRAP_START_MARKER="$tmp/mtproto-bootstrap-started" \
    TEST_START_MARKER="$tmp/sni-manager-started" \
    bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 12 || ! -f "$cli" || ! -f "$settings" || ! -f "$cfg" || ! -x "$bin" ]]; then
    printf 'FAIL fresh adapter hand-off must not block safe MTProxyL install: exit=%s\n%s\n' "$status" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  if [[ "$(cat "$trace")" != 
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_resume_start_case() {
  local tmp repo mtproxyl settings cfg cli bin manager start_marker output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  start_marker="$tmp/telemt-start-called"
  : > "$settings"
  : > "$cfg"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin"
  cat > "$cli" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then
  touch "$START_MARKER"
  exit 0
fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json
print(json.dumps({"state": "ACTIVE"}))
EOF
  chmod 0755 "$bin" "$cli"
  set +e
  output="$(SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" START_MARKER="$start_marker" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 0 || ! -e "$start_marker" ]]; then
    printf 'FAIL resume starts Telemt: exit=%s marker=%s\n%s\n' "$status" "$([[ -e "$start_marker" ]] && echo yes || echo no)" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_fresh_case "clean install preflight" 0 0 0 $'adapter\nmtproxyl-preflight'
run_fresh_case "adapter guidance failure" 42 0 11 "adapter"
run_fresh_case "MTProxyL preflight failure" 0 42 11 $'adapter\nmtproxyl-preflight'

run_installed_case "custom config missing" false OFF 11 "custom HAProxy config is not active"
run_installed_case "bootstrap already active" true ACTIVE 0 "already ACTIVE"
run_installed_case "custom config active bootstrap off check-only" true OFF 0 "not enabled yet"
run_installed_case "ambiguous manager state" true DEGRADED 11 "automatic enable is blocked"

run_partial_footprint_case
run_fresh_adapter_manual_deferred_case
run_deferred_sni_case
run_resume_start_case



run_ready_gate_case() {
  local tmp repo mtproxyl settings cfg cli bin manager start_marker output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl" "$repo/bin"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  start_marker="$tmp/telemt-start-called"
  : > "$settings"
  : > "$cfg"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin"
  cat > "$repo/bin/ss" <<'EOF'
#!/usr/bin/env bash
printf 'LISTEN 0 4096 127.0.0.1:1443 users:(("rw-core",pid=1234))\n'
EOF
  cat > "$cli" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then touch "$START_MARKER"; exit 0; fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json, subprocess, sys
if "status" in sys.argv:
    print(json.dumps({"state": "OFF"}))
    raise SystemExit(0)
if "enable" in sys.argv:
    if "--start-upstream" not in sys.argv:
        raise SystemExit(41)
    command = sys.argv[sys.argv.index("--start-upstream") + 1]
    result = subprocess.run([command, "start"], check=False)
    raise SystemExit(result.returncode)
raise SystemExit(42)
EOF
  chmod 0755 "$repo/bin/ss" "$bin" "$cli"
  set +e
  output="$(PATH="$repo/bin:$PATH" SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" START_MARKER="$start_marker" XRAY_LOOPBACK_HOST=127.0.0.1 XRAY_LOOPBACK_PORT=1443 XRAY_LISTENER_PROCESS_HINT=rw-core bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 0 || ! -e "$start_marker" ]]; then
    printf 'FAIL existing-install upstream hand-off: exit=%s marker=%s\n%s\n' "$status" "$([[ -e "$start_marker" ]] && echo yes || echo no)" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_unreviewed_installer_case

printf 'Combined MTProxyL bootstrap orchestration tests passed.\n'
adapter\nmtproxyl-install' || ! -e "$tmp/mtproto-bootstrap-started" || -e "$tmp/sni-manager-started" ]]; then
    printf 'FAIL bootstrap MTProto may start, but SNI manager must remain deferred: trace=%q bootstrap=%s sni=%s\n%s\n' "$(cat "$trace")" "$([[ -e "$tmp/mtproto-bootstrap-started" ]] && echo yes || echo no)" "$([[ -e "$tmp/sni-manager-started" ]] && echo yes || echo no)" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_resume_start_case() {
  local tmp repo mtproxyl settings cfg cli bin manager start_marker output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  start_marker="$tmp/telemt-start-called"
  : > "$settings"
  : > "$cfg"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin"
  cat > "$cli" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then
  touch "$START_MARKER"
  exit 0
fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json
print(json.dumps({"state": "ACTIVE"}))
EOF
  chmod 0755 "$bin" "$cli"
  set +e
  output="$(SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" START_MARKER="$start_marker" bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 0 || ! -e "$start_marker" ]]; then
    printf 'FAIL resume starts Telemt: exit=%s marker=%s\n%s\n' "$status" "$([[ -e "$start_marker" ]] && echo yes || echo no)" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_fresh_case "clean install preflight" 0 0 0 $'adapter\nmtproxyl-preflight'
run_fresh_case "adapter guidance failure" 42 0 11 "adapter"
run_fresh_case "MTProxyL preflight failure" 0 42 11 $'adapter\nmtproxyl-preflight'

run_installed_case "custom config missing" false OFF 11 "custom HAProxy config is not active"
run_installed_case "bootstrap already active" true ACTIVE 0 "already ACTIVE"
run_installed_case "custom config active bootstrap off check-only" true OFF 0 "not enabled yet"
run_installed_case "ambiguous manager state" true DEGRADED 11 "automatic enable is blocked"

run_partial_footprint_case
run_fresh_adapter_manual_deferred_case
run_deferred_sni_case
run_resume_start_case



run_ready_gate_case() {
  local tmp repo mtproxyl settings cfg cli bin manager start_marker output status
  tmp="$(mktemp -d)"
  repo="$tmp/repo"
  mtproxyl="$tmp/mtproxyl"
  make_common "$repo"
  mkdir -p "$mtproxyl" "$repo/bin"
  settings="$mtproxyl/settings.conf"
  cfg="$mtproxyl/haproxy-custom.cfg"
  cli="$mtproxyl/mtproxyl.sh"
  bin="$tmp/haproxy"
  manager="$repo/lib/haproxy_bootstrap_manager.py"
  start_marker="$tmp/telemt-start-called"
  : > "$settings"
  : > "$cfg"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin"
  cat > "$repo/bin/ss" <<'EOF'
#!/usr/bin/env bash
printf 'LISTEN 0 4096 127.0.0.1:1443 users:(("rw-core",pid=1234))\n'
EOF
  cat > "$cli" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-} ${2:-} ${3:-}" == "selfmask nginx-config status" ]]; then
  echo '{"enabled":true,"active":true,"front":"haproxy"}'
  exit 0
fi
if [[ "${1:-}" == "start" ]]; then touch "$START_MARKER"; exit 0; fi
exit 1
EOF
  cat > "$manager" <<'EOF'
import json, subprocess, sys
if "status" in sys.argv:
    print(json.dumps({"state": "OFF"}))
    raise SystemExit(0)
if "enable" in sys.argv:
    if "--start-upstream" not in sys.argv:
        raise SystemExit(41)
    command = sys.argv[sys.argv.index("--start-upstream") + 1]
    result = subprocess.run([command, "start"], check=False)
    raise SystemExit(result.returncode)
raise SystemExit(42)
EOF
  chmod 0755 "$repo/bin/ss" "$bin" "$cli"
  set +e
  output="$(PATH="$repo/bin:$PATH" SD_ROOT="$repo" SD_MODE=run MTProxyL_DIR="$mtproxyl" MTPROXYL_SETTINGS="$settings" HAPROXY_CONFIG="$cfg" HAPROXY_BIN="$bin" START_MARKER="$start_marker" XRAY_LOOPBACK_HOST=127.0.0.1 XRAY_LOOPBACK_PORT=1443 XRAY_LISTENER_PROCESS_HINT=rw-core bash "$repo/modules/15-proxy-stack.sh" 2>&1)"
  status=$?
  set -e
  if [[ "$status" -ne 0 || ! -e "$start_marker" ]]; then
    printf 'FAIL existing-install upstream hand-off: exit=%s marker=%s\n%s\n' "$status" "$([[ -e "$start_marker" ]] && echo yes || echo no)" "$output" >&2
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
}

run_unreviewed_installer_case

printf 'Combined MTProxyL bootstrap orchestration tests passed.\n'
