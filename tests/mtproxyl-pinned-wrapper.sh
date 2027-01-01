#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT

make_fixture() {
  local dir="$1"
  mkdir -p "$dir/scripts" "$dir/vendor/mtproxyl/1.8.21" "$dir/config" "$dir/bin" "$dir/opt/mtproxyl" "$dir/opt/mtproxyl-haproxy/sbin"
  cp "$ROOT/scripts/mtproxyl-bootstrap-wrapper.sh" "$dir/scripts/"
  # Redirect absolute install-presence checks into this isolated fixture.
  sed -i \
    -e "s|/opt/mtproxyl/mtproxyl.sh|$dir/opt/mtproxyl/mtproxyl.sh|g" \
    -e "s|/opt/mtproxyl/settings.conf|$dir/opt/mtproxyl/settings.conf|g" \
    -e "s|/opt/mtproxyl-haproxy/sbin/haproxy|$dir/opt/mtproxyl-haproxy/sbin/haproxy|g" \
    "$dir/scripts/mtproxyl-bootstrap-wrapper.sh"
  cp "$ROOT/vendor/mtproxyl/1.8.21/install.sh" "$dir/vendor/mtproxyl/1.8.21/"
  cp "$ROOT/config/mtproxyl-compatibility.json" "$dir/config/"
  cat > "$dir/config/ports.env" <<'EOF'
PUBLIC_HTTP_PORT="80"
PUBLIC_HTTPS_PORT="443"
XRAY_LOOPBACK_HOST="127.0.0.1"
XRAY_LOOPBACK_PORT="1443"
EOF
  cat > "$dir/config/services.env" <<'EOF'
MTPROXYL_BOOTSTRAP_PORT="24443"
EOF
  cat > "$dir/config/domains.env" <<'EOF'
PANEL_DOMAIN="panel.example.com"
SUBSCRIPTION_DOMAIN="sub.example.com"
SELFSTEAL_DOMAIN="node.example.com"
SELFMASK_DOMAIN="mask.example.com"
WEB_DOMAIN="cdn.example.com"
REMNAWAVE_SNI_DOMAINS="api.example.com edge.example.com"
EOF
  cat > "$dir/bin/id" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-}" == "-u" ]]; then
  echo 0
else
  exec /usr/bin/id "$@"
fi
EOF
  cat > "$dir/bin/ss" <<'EOF'
#!/usr/bin/env bash
query="$*"
case "$query" in
  *"sport = :80"*)
    [[ "${SS_BUSY_PORT:-}" == "80" ]] && echo 'LISTEN 0 4096 *:80 *:* users:(("web",pid=10,fd=3))'
    ;;
  *"sport = :24443"*)
    [[ "${SS_BUSY_PORT:-}" == "24443" ]] && echo 'LISTEN 0 4096 *:24443 *:* users:(("other",pid=11,fd=3))'
    ;;
  *"sport = :443"*)
    echo 'LISTEN 0 4096 *:443 *:* users:(("rw-core",pid=12,fd=3))'
    ;;
  *"sport = :1443"*)
    if [[ "${SS_NO_XRAY_LOOPBACK:-0}" == "1" ]]; then
      echo 'LISTEN 0 4096 *:1443 *:* users:(("rw-core",pid=12,fd=4))'
    else
      echo 'LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=12,fd=4))'
    fi
    ;;
esac
exit 0
EOF
  cat > "$dir/bin/getent" <<'EOF'
#!/usr/bin/env bash
[[ "${DNS_FAIL_DOMAIN:-}" != "${2:-}" ]] || exit 2
echo "203.0.113.10 STREAM ${2:-test}"
EOF
  chmod 0700 "$dir/bin/"*
  git -C "$dir" init -q
}

run_check() {
  local dir="$1"
  shift
  env PATH="$dir/bin:$PATH" SD_ROOT="$dir" SD_LANGUAGE=en "$@" \
    bash "$dir/scripts/mtproxyl-bootstrap-wrapper.sh" --check
}

expect_failure() {
  local label="$1" expected="$2" dir="$3"
  shift 3
  if run_check "$dir" "$@" >"$TMP/output" 2>&1; then
    echo "$label unexpectedly passed" >&2
    cat "$TMP/output" >&2
    exit 1
  fi
  grep -Fq "$expected" "$TMP/output" || {
    echo "$label failed for the wrong reason; expected: $expected" >&2
    cat "$TMP/output" >&2
    exit 1
  }
}

fixture="$TMP/fixture"
make_fixture "$fixture"

# Baseline check is read-only and verifies the reviewed bootstrap installer and local prerequisites.
run_check "$fixture" >"$TMP/baseline.out" 2>&1 || {
  cat "$TMP/baseline.out" >&2
  exit 1
}
grep -Fq 'Preflight only: no MTProxyL installer' "$TMP/baseline.out"
grep -Fq 'MTProxyL upstream version: 1.8.21' "$TMP/baseline.out"

# Saved language must control the operator-facing wrapper summary and diagnostics.
run_check "$fixture" SD_LANGUAGE=ru >"$TMP/baseline-ru.out" 2>&1 || {
  cat "$TMP/baseline-ru.out" >&2
  exit 1
}
grep -Fq 'Только предварительная проверка: установщик MTProxyL' "$TMP/baseline-ru.out"
grep -Fq 'Версия upstream MTProxyL: 1.8.21' "$TMP/baseline-ru.out"

# External HAProxy must never fall through the MTProxyL-managed bootstrap path.
printf '\nINGRESS_PROVIDER="EXTERNAL_HAPROXY"\n' >> "$fixture/config/services.env"
expect_failure "External provider bootstrap guard" \
  "EXTERNAL_HAPROXY is not supported by this MTProxyL-managed stage" "$fixture"
sed -i '/^INGRESS_PROVIDER=/d' "$fixture/config/services.env"

# Both existing managed stages must fail closed for an external provider.
for stage_spec in "modules/05-haproxy.sh:haproxy" "modules/13-haproxy-bootstrap.sh:haproxy-bootstrap"; do
  stage="${stage_spec%%:*}"
  stage_id="${stage_spec##*:}"
  grep -Fq "source \"\$SD_ROOT/lib/ingress/provider-stage-guard.sh\"" "$ROOT/$stage" || {
    echo "$stage does not load the shared ingress-provider guard" >&2
    exit 1
  }
  grep -Fq "sd_require_ingress_provider_stage $stage_id" "$ROOT/$stage" || {
    echo "$stage does not invoke the shared ingress-provider guard for $stage_id" >&2
    exit 1
  }
done
grep -Fq 'EXTERNAL_HAPROXY' "$ROOT/lib/ingress/provider-stage-guard.sh" || {
  echo "Shared ingress-provider guard does not handle EXTERNAL_HAPROXY" >&2
  exit 1
}
run_check "$fixture" SD_LANGUAGE=ru_RU >"$TMP/baseline-ru-regional.out" 2>&1 || {
  cat "$TMP/baseline-ru-regional.out" >&2
  exit 1
}
grep -Fq 'Только предварительная проверка: установщик MTProxyL' "$TMP/baseline-ru-regional.out"
grep -Fq 'Версия upstream MTProxyL: 1.8.21' "$TMP/baseline-ru-regional.out"
sed -i 's/SELFMASK_DOMAIN="mask.example.com"/SELFMASK_DOMAIN="panel.example.com"/' "$fixture/config/domains.env"
if run_check "$fixture" SD_LANGUAGE=ru >"$TMP/russian-error.out" 2>&1; then
  echo "Russian Selfmask/Panel SNI collision unexpectedly passed" >&2
  exit 1
fi
grep -Fq 'SELFMASK_DOMAIN не должен совпадать с доменами SNI Remnawave' "$TMP/russian-error.out"
sed -i 's/SELFMASK_DOMAIN="panel.example.com"/SELFMASK_DOMAIN="mask.example.com"/' "$fixture/config/domains.env"
# The first install is MTProto-only on the temporary port; WEB stays disabled
# until the separately gated final cutover because the reviewed MTProxyL shared-WEB topology requires :443.
grep -Fq -- '--proxy-mode mtproto' "$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"
grep -Fq -- '--web no' "$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"
if grep -Fq -- '--web yes' "$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"; then
  echo "Bootstrap wrapper must not enable WEB" >&2
  exit 1
fi
if grep -Fq -- '--web-layout shared' "$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"; then
  echo "Bootstrap wrapper must not request WEB shared layout" >&2
  exit 1
fi
if grep -Fq -- '--web-domain' "$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"; then
  echo "Bootstrap wrapper must defer WEB domain setup" >&2
  exit 1
fi

# Shared WEB and Selfmask names must not collide.
sed -i 's/SELFMASK_DOMAIN="mask.example.com"/SELFMASK_DOMAIN="panel.example.com"/' "$fixture/config/domains.env"
expect_failure "Selfmask/Panel SNI collision" "SELFMASK_DOMAIN must not overlap" "$fixture"
sed -i 's/SELFMASK_DOMAIN="panel.example.com"/SELFMASK_DOMAIN="mask.example.com"/' "$fixture/config/domains.env"
sed -i 's/WEB_DOMAIN="cdn.example.com"/WEB_DOMAIN="api.example.com"/' "$fixture/config/domains.env"
expect_failure "WEB/Remnawave SNI collision" "WEB_DOMAIN must not overlap" "$fixture"
sed -i 's/WEB_DOMAIN="api.example.com"/WEB_DOMAIN="cdn.example.com"/' "$fixture/config/domains.env"

# Public HTTP and bootstrap sockets must be free, while the existing Xray listeners are expected.
expect_failure "Occupied TCP/80" "TCP/80 is occupied" "$fixture" SS_BUSY_PORT=80
expect_failure "Occupied bootstrap port" "TCP/24443 is occupied" "$fixture" SS_BUSY_PORT=24443
# The Xray loopback listener is required only for SNI activation, not MTProxyL installation.
run_check "$fixture" SS_NO_XRAY_LOOPBACK=1 >"$TMP/no-loopback.out" 2>&1 || {
  echo "MTProxyL install preflight must not require the deferred Xray loopback inbound" >&2
  cat "$TMP/no-loopback.out" >&2
  exit 1
}
grep -Fq "loopback :1443 is checked later before SNI bootstrap" "$TMP/no-loopback.out"

# Only Selfmask is part of the initial MTProto-only bootstrap; WEB DNS is deferred.
expect_failure "Unresolvable Selfmask domain" "SELFMASK_DOMAIN has no resolvable IPv4 A record" "$fixture" DNS_FAIL_DOMAIN=mask.example.com

# Integrity of the vendored upstream entrypoint is enforced before launch.
printf '\n# tampered\n' >> "$fixture/vendor/mtproxyl/1.8.21/install.sh"
expect_failure "Tampered vendor entrypoint" "MTProxyL bootstrap installer hash mismatch" "$fixture"

# The existing-installation guard must still reject a fixture installation.
touch "$fixture/opt/mtproxyl/settings.conf"
expect_failure "Existing MTProxyL installation" \
  "An MTProxyL installation already exists" "$fixture"
rm -f "$fixture/opt/mtproxyl/settings.conf"

echo "MTProxyL bootstrap wrapper preflight tests passed."
