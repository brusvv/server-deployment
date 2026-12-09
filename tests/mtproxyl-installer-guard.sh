#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
fixture="$tmp/fixture"
mkdir -p "$fixture/lib"
cp "$ROOT/modules/04-mtproxyl.sh" "$fixture/mtproxyl.sh"
cat > "$fixture/lib/common.sh" <<'EOF'
#!/usr/bin/env bash
set -Eeuo pipefail
require_root(){ :; }
have(){ command -v "$1" >/dev/null 2>&1; }
die(){ printf 'ERROR: %s\n' "$*" >&2; exit 1; }
warn(){ printf 'WARN: %s\n' "$*" >&2; }
info(){ printf 'INFO: %s\n' "$*" >&2; }
err(){ printf 'ERROR: %s\n' "$*" >&2; }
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
case "${SS_FAKE_OCCUPIED:-0}:$*" in
  80:*:80*) printf 'LISTEN 0 4096 *:80 *:* users:(("web",pid=124,fd=4))\n' ;;
  443:*:443*) printf 'LISTEN 0 4096 *:443 *:* users:(("rw-core",pid=123,fd=4))\n' ;;
esac
EOF
chmod 0700 "$fixture/bin/ss"

fake_official="$tmp/official-installer.sh"
cat > "$fake_official" <<'EOF'
#!/bin/bash
REPO="Liafanx/MTProxyL"
INSTALL_DIR="/opt/mtproxyl"
WANT_VERSION="${MTPROXYL_VERSION:-}"
touch "${MTPROXYL_INSTALLER_RAN:-/tmp/mtproxyl-installer-should-not-run}"
EOF
cat > "$fixture/bin/git" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$GIT_LOG"
if [[ "$1" == ls-remote ]]; then
  printf '%s\n' '0123456789abcdef0123456789abcdef01234567 refs/heads/main'
fi
EOF
cat > "$fixture/bin/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$CURL_LOG"
output=""
while (($#)); do
  if [[ "$1" == "-o" ]]; then output="$2"; shift 2; else shift; fi
done
[[ -n "$output" ]] || exit 2
cp "$FAKE_INSTALLER_SOURCE" "$output"
EOF
chmod 0700 "$fixture/bin/git" "$fixture/bin/curl"

valid="$tmp/valid-installer.sh"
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
PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" MTPROXYL_INSTALLER_LOCAL="$valid" bash "$fixture/mtproxyl.sh" >"$tmp/valid.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { echo "Valid but declined installer should return optional-skip 10, got $status" >&2; exit 1; }

# Default installation resolves the latest official main commit and does not run it after decline.
git_log="$tmp/git.log"
curl_log="$tmp/curl.log"
installer_ran="$tmp/official-installer-ran"
set +e
PATH="$fixture/bin:$PATH" GIT_LOG="$git_log" CURL_LOG="$curl_log" FAKE_INSTALLER_SOURCE="$fake_official" \
 MTPROXYL_INSTALLER_RAN="$installer_ran" SD_ROOT="$fixture" bash "$fixture/mtproxyl.sh" >"$tmp/latest.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { cat "$tmp/latest.out" >&2; echo "Latest MTProxyL installer should stop on operator decline, got $status" >&2; exit 1; }
grep -q "refs/heads/main" "$git_log" || { cat "$git_log" >&2; echo "Latest MTProxyL main was not resolved" >&2; exit 1; }
grep -q "0123456789abcdef0123456789abcdef01234567/install.sh" "$curl_log" || { cat "$curl_log" >&2; echo "MTProxyL installer was not fetched by resolved commit" >&2; exit 1; }
grep -q "Resolved latest MTProxyL upstream main commit" "$tmp/latest.out" || { cat "$tmp/latest.out" >&2; echo "Resolved MTProxyL commit was not reported" >&2; exit 1; }
[[ ! -e "$installer_ran" ]] || { echo "Upstream installer ran after operator decline" >&2; exit 1; }

# Existing public ingress must be detected before running a third-party installer.
occupied_marker="$tmp/occupied-installer-ran"
occupied_installer="$tmp/occupied-installer.sh"
printf '#!/usr/bin/env bash\ntouch "%s"\n' "$occupied_marker" > "$occupied_installer"
chmod 0700 "$occupied_installer"
set +e
SS_FAKE_OCCUPIED=443 PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" \
 MTPROXYL_INSTALLER_LOCAL="$occupied_installer" bash "$fixture/mtproxyl.sh" >"$tmp/occupied.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { cat "$tmp/occupied.out" >&2; echo "Occupied public port must return optional-stage skip 10, got $status" >&2; exit 1; }
grep -q "SKIPPED: public TCP port 443 is already occupied" "$tmp/occupied.out" || {
  cat "$tmp/occupied.out" >&2
  echo "Expected occupied 443 safety guard was not reported" >&2
  exit 1
}
[[ ! -e "$occupied_marker" ]] || { echo "Installer ran while public 443 was occupied" >&2; exit 1; }

# HTTP-01's listener must not silently collide with an existing service either.
set +e
SS_FAKE_OCCUPIED=80 PATH="$fixture/bin:$PATH" SD_ROOT="$fixture" \
 MTPROXYL_INSTALLER_LOCAL="$occupied_installer" bash "$fixture/mtproxyl.sh" >"$tmp/occupied80.out" 2>&1
status=$?
set -e
[[ "$status" -eq 10 ]] || { cat "$tmp/occupied80.out" >&2; echo "Occupied public port 80 must return optional-stage skip 10, got $status" >&2; exit 1; }
grep -q "SKIPPED: public TCP port 80 is already occupied" "$tmp/occupied80.out" || {
  cat "$tmp/occupied80.out" >&2
  echo "Expected occupied 80 safety guard was not reported" >&2
  exit 1
}
[[ ! -e "$occupied_marker" ]] || { echo "Installer ran while public 80 was occupied" >&2; exit 1; }

# Check-only inspects an installed MTProxyL, but never fetches or executes an installer.
marker="$tmp/readiness-called"
installer_marker="$tmp/installer-ran"
check_installer="$tmp/check-installer.sh"
printf '#!/usr/bin/env bash\ntouch "%s"\n' "$installer_marker" > "$check_installer"
chmod 0700 "$check_installer"
mkdir -p "$fixture/mtproxyl"
printf '1.8.19\n' > "$fixture/mtproxyl/version"
printf '#!/usr/bin/env bash\nexit 0\n' > "$fixture/bin/mtproxyl"
chmod 0700 "$fixture/bin/mtproxyl"
rm -f "$git_log" "$curl_log"
READINESS_MARKER="$marker" SD_ROOT="$fixture" SD_MODE=check SD_DRY_RUN=0 \
 MTPROXYL_BIN="$fixture/bin/mtproxyl" MTProxyL_DIR="$fixture/mtproxyl" \
 MTPROXYL_INSTALLER_LOCAL="$check_installer" GIT_LOG="$git_log" CURL_LOG="$curl_log" \
 PATH="$fixture/bin:$PATH" bash "$fixture/mtproxyl.sh" >"$tmp/check.out" 2>&1
[[ -f "$marker" ]] || { echo "Readiness checker was not invoked in check-only mode for installed MTProxyL" >&2; exit 1; }
[[ ! -e "$installer_marker" ]] || { echo "Installer ran during check-only mode" >&2; exit 1; }
[[ ! -e "$git_log" && ! -e "$curl_log" ]] || { echo "Check-only fetched upstream MTProxyL installer" >&2; exit 1; }

echo "MTProxyL latest installer, port guard and check-only tests passed."
