#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT

unset WEB_DOMAIN REMNAWAVE_SNI_DOMAINS HTTP_REDIRECT_DOMAINS

fixture="$tmp/root"
mkdir -p "$fixture"/{lib,modules,checks,config} "$tmp/bin"
cp "$ROOT/lib/common.sh" "$fixture/lib/common.sh"
cp "$ROOT/lib/config.sh" "$fixture/lib/config.sh"
cp "$ROOT/lib/domain-validation.sh" "$fixture/lib/domain-validation.sh"
cp "$ROOT/modules/00-preflight.sh" "$fixture/modules/00-preflight.sh"
cp "$ROOT/modules/06-validation.sh" "$fixture/modules/06-validation.sh"
cp "$ROOT/checks/services.sh" "$fixture/checks/services.sh"
cp "$ROOT/checks/ports.sh" "$fixture/checks/ports.sh"
cp "$ROOT/checks/domains.sh" "$fixture/checks/domains.sh"

cat > "$fixture/config/ports.env" <<'EOF'
PUBLIC_HTTP_PORT="80"
PUBLIC_HTTPS_PORT="443"
SS_BRIDGE_ENABLED="0"
SS_BRIDGE_PORT="9999"
EOF
: > "$fixture/config/services.env"
# No domains.env is intentional: Entry host preparation must not require WEB_DOMAIN.
cat > "$tmp/bin/ss" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
chmod +x "$tmp/bin/ss"

if ! SD_ROOT="$fixture" SD_MODE=check SD_DRY_RUN=0 \
  SD_INSTALL_PROFILE=remnawave-cascade-entry \
  PUBLIC_HTTP_PORT=80 PUBLIC_HTTPS_PORT=443 SS_BRIDGE_ENABLED=0 SS_BRIDGE_PORT=9999 \
  PATH="$tmp/bin:$PATH" bash "$fixture/modules/00-preflight.sh" >"$tmp/entry.out" 2>&1; then
  cat "$tmp/entry.out" >&2
  echo "Entry host preflight should pass without application domains." >&2
  exit 1
fi
grep -Fq "Entry host preflight: application-domain checks are not applicable" "$tmp/entry.out"
grep -Fq "Preflight completed" "$tmp/entry.out"

# Entry also executes the shared validation stage; it must remain domain-independent.
if ! SD_ROOT="$fixture" SD_MODE=check SD_DRY_RUN=0 \
  SD_INSTALL_PROFILE=remnawave-cascade-entry \
  PUBLIC_HTTP_PORT=80 PUBLIC_HTTPS_PORT=443 SS_BRIDGE_ENABLED=0 SS_BRIDGE_PORT=9999 \
  PATH="$tmp/bin:$PATH" bash "$fixture/modules/06-validation.sh" >"$tmp/entry-validation.out" 2>&1; then
  cat "$tmp/entry-validation.out" >&2
  echo "Entry validation should pass without application domains." >&2
  exit 1
fi
grep -Fq "Diagnostic checks completed. This is not strict service acceptance or runtime acceptance" "$tmp/entry-validation.out"
if grep -Fq "Validation completed" "$tmp/entry-validation.out"; then
  echo "Validation must not report the old ambiguous completion status." >&2
  exit 1
fi

# The same missing-domain fixture must still fail closed for the regular profile.
if SD_ROOT="$fixture" SD_MODE=check SD_DRY_RUN=0 \
  SD_INSTALL_PROFILE=remnawave-standard \
  PUBLIC_HTTP_PORT=80 PUBLIC_HTTPS_PORT=443 SS_BRIDGE_ENABLED=0 SS_BRIDGE_PORT=9999 \
  PATH="$tmp/bin:$PATH" bash "$fixture/modules/00-preflight.sh" >"$tmp/standard.out" 2>&1; then
  cat "$tmp/standard.out" >&2
  echo "Standard preflight must continue requiring WEB_DOMAIN." >&2
  exit 1
fi
grep -Fq "Set WEB_DOMAIN in config/domains.env" "$tmp/standard.out"

echo "Cascade Entry domain-independent preflight and validation tests passed."
