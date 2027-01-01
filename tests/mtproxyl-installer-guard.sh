#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
fixture="$tmp/fixture"
mkdir -p "$fixture/lib" "$fixture/scripts" "$fixture/config" "$fixture/lib/ingress"
cp "$ROOT/modules/04-mtproxyl.sh" "$fixture/mtproxyl.sh"
cp "$ROOT/lib/config.sh" "$fixture/lib/config.sh"
cp "$ROOT/lib/ingress/provider-stage-guard.sh" "$fixture/lib/ingress/provider-stage-guard.sh"
cat > "$fixture/config/ports.env" <<'EOF'
PUBLIC_HTTP_PORT="80"
PUBLIC_HTTPS_PORT="443"
EOF
cat > "$fixture/config/services.env" <<'EOF'
STATE_DIR="/tmp/mtproxyl-guard-test"
BACKUP_DIR="/tmp/mtproxyl-guard-test/backups"
EOF
cat > "$fixture/config/ingress.env" <<'EOF'
INGRESS_PROVIDER="MTPROXYL_MANAGED"
EOF
cat > "$fixture/lib/common.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
require_root(){ :; }
die(){ printf 'ERROR: %s\n' "$*" >&2; exit 1; }
warn(){ printf 'WARN: %s\n' "$*" >&2; }
info(){ :; }
err(){ printf 'ERROR: %s\n' "$*" >&2; }
sd_msg(){ if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
confirm(){ return 1; }
EOF

mkdir -p "$fixture/checks"
cat > "$fixture/checks/mtproxyl-readiness.py" <<'EOF'
#!/usr/bin/env python3
from pathlib import Path
import os
Path(os.environ["READINESS_MARKER"]).write_text("called", encoding="utf-8")
raise SystemExit(1)
EOF

mkdir -p "$fixture/bin"
cat > "$fixture/bin/ss" <<'EOF'
#!/usr/bin/env bash
requested=""
for arg in "$@"; do
  if [[ "$arg" =~ sport[[:space:]]*=[[:space:]]*:([0-9]+) ]]; then
    requested="${BASH_REMATCH[1]}"
    break
  fi
done
case "${SS_FAKE_OCCUPIED:-443}:$requested" in
  80:80) printf 'LISTEN 0 4096 *:80 *:* users:(("web",pid=124,fd=4))\\n' ;;
  24443:24443) printf 'LISTEN 0 4096 *:24443 *:* users:(("other-service",pid=125,fd=4))\\n' ;;
  443:443) printf 'LISTEN 0 4096 *:443 *:* users:(("rw-core",pid=123,fd=4))\\n' ;;
esac
EOF
chmod 0700 "$fixture/bin/ss"

valid="$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"
printf '#!/usr/bin/env bash\necho should-not-run\n' > "$valid"
chmod 0700 "$valid"
invalid="$tmp/invalid-installer.sh"
printf '#!/usr/bin/env bash\nif then\n' > "$invalid"
symlink="$tmp/installer-link.sh"
ln -s "$valid" "$symlink"

expect_failure() {
  local label="$1" path="$2"
  if SD_ROOT="$fixture" MTPROXYL_INSTALLER_LOCAL="$path" bash "$fixture/mtproxyl.sh" >"$tmp/out" 2>&1; then
    echo "$label unexpectedly passed" >&2
    exit 1
  fi
}
expect_failure "Relative installer path" "relative-installer.sh"
expect_failure "Symlink installer" "$symlink"
expect_failure "Invalid Bash installer" "$invalid"

set +e
PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" INGRESS_PROVIDER="MTPROXYL_MANAGED" MTPROXYL_INSTALLER_LOCAL="$valid" bash "$fixture/mtproxyl.sh" >"$tmp/valid.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { echo "Valid but declined installer should return optional-skip 10, got $status" >&2; exit 1; }

# Existing Xray on :443 is expected during bootstrap and must not block the hand-off.
occupied_marker="$tmp/occupied-installer-ran"
occupied_installer="$valid"
printf '#!/usr/bin/env bash\ntouch "%s"\n' "$occupied_marker" > "$occupied_installer"
chmod 0700 "$occupied_installer"
set +e
PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" INGRESS_PROVIDER="MTPROXYL_MANAGED" MTPROXYL_BOOTSTRAP_PORT="24443" \
 MTPROXYL_INSTALLER_LOCAL="$occupied_installer" bash "$fixture/mtproxyl.sh" >"$tmp/occupied443.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { echo "Existing Xray :443 should allow the declined bootstrap hand-off" >&2; cat "$tmp/occupied443.out" >&2; exit 1; }
grep -q "Public TCP/443 is occupied; this is allowed during bootstrap" "$tmp/occupied443.out" || {
  cat "$tmp/occupied443.out" >&2
  echo "Expected safe bootstrap advisory for occupied 443 was not reported" >&2
  exit 1
}
[[ ! -e "$occupied_marker" ]] || { echo "Installer ran before the explicit operator confirmation" >&2; exit 1; }

# HTTP-01's listener must not silently collide with an existing service either.
set +e
SS_FAKE_OCCUPIED=80 PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" MTPROXYL_BOOTSTRAP_PORT="24443" \
 MTPROXYL_INSTALLER_LOCAL="$occupied_installer" bash "$fixture/mtproxyl.sh" >"$tmp/occupied80.out" 2>&1
status=$?
set -e
[[ "$status" -ne 0 ]] || { echo "Occupied public port 80 unexpectedly passed MTProxyL hand-off" >&2; exit 1; }
grep -q "Public HTTP port 80 is already occupied" "$tmp/occupied80.out" || {
  cat "$tmp/occupied80.out" >&2
  echo "Expected occupied 80 safety guard was not reported" >&2
  exit 1
}
[[ ! -e "$occupied_marker" ]] || { echo "Installer ran while public 80 was occupied" >&2; exit 1; }

# The temporary public port must also be free.
set +e
SS_FAKE_OCCUPIED=24443 PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" MTPROXYL_BOOTSTRAP_PORT="24443" \
 MTPROXYL_INSTALLER_LOCAL="$occupied_installer" bash "$fixture/mtproxyl.sh" >"$tmp/bootstrap-busy.out" 2>&1
status=$?
set -e
[[ "$status" -ne 0 ]] || { echo "Occupied bootstrap port unexpectedly passed" >&2; exit 1; }
grep -q "MTProxyL bootstrap port 24443 is already occupied" "$tmp/bootstrap-busy.out" || {
  cat "$tmp/bootstrap-busy.out" >&2
  echo "Expected occupied bootstrap port guard was not reported" >&2
  exit 1
}
[[ ! -e "$occupied_marker" ]] || { echo "Installer ran while bootstrap port was occupied" >&2; exit 1; }

# Check-only delegates to the reviewed wrapper's --check mode and must not run install.
marker="$tmp/wrapper-check-called"
installer_marker="$tmp/installer-ran"
check_installer="$fixture/scripts/mtproxyl-bootstrap-wrapper.sh"
mkdir -p "$fixture/scripts"
cat > "$check_installer" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-}" == "--check" ]]; then
  printf '%s\\n' "$*" > "$WRAPPER_CHECK_MARKER"
  exit 0
fi
touch "$INSTALLER_MARKER"
EOF
chmod 0700 "$check_installer"
WRAPPER_CHECK_MARKER="$marker" INSTALLER_MARKER="$installer_marker" \
 SD_ROOT="$fixture" INGRESS_PROVIDER="MTPROXYL_MANAGED" SD_MODE=check SD_DRY_RUN=0 \
 MTPROXYL_INSTALLER_LOCAL="$check_installer" bash "$fixture/mtproxyl.sh" >"$tmp/check.out" 2>&1
[[ -f "$marker" ]] || { echo "Pinned wrapper --check was not invoked in check-only mode" >&2; cat "$tmp/check.out" >&2; exit 1; }
grep -Fq -- '--check' "$marker" || { echo "Wrapper was not called with --check" >&2; exit 1; }
[[ ! -e "$installer_marker" ]] || { echo "Installer ran during check-only mode" >&2; exit 1; }


# Arbitrary absolute paths must be rejected before the supplied script can run,
# including in check-only mode.
for mode in run check; do
  marker="$tmp/unreviewed-$mode-ran"
  arbitrary="$tmp/arbitrary-$mode.sh"
  printf '#!/usr/bin/env bash\ntouch "%s"\n' "$marker" > "$arbitrary"
  chmod 0700 "$arbitrary"
  set +e
  PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" INGRESS_PROVIDER="MTPROXYL_MANAGED" SD_MODE="$mode" SD_DRY_RUN=0 \
    MTPROXYL_BOOTSTRAP_PORT=24443 MTPROXYL_INSTALLER_LOCAL="$arbitrary" \
    bash "$fixture/mtproxyl.sh" >"$tmp/unreviewed-$mode.out" 2>&1
  status=$?
  set -e
  [[ "$status" -ne 0 ]] || { echo "Unreviewed installer unexpectedly passed in $mode mode" >&2; exit 1; }
  [[ ! -e "$marker" ]] || { echo "Unreviewed installer executed in $mode mode" >&2; exit 1; }
  grep -q "Only the repository's reviewed MTProxyL bootstrap wrapper is accepted" "$tmp/unreviewed-$mode.out" || {
    cat "$tmp/unreviewed-$mode.out" >&2
    echo "Expected reviewed-wrapper rejection was not reported in $mode mode" >&2
    exit 1
  }
done

echo "MTProxyL local installer guard tests passed."
