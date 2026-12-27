#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORKSPACE="${F05_RUNTIME_TMPDIR:-}"
MODE="${1:-run}"
fail() { printf 'BLOCKED: %s\\n' "$*" >&2; exit 20; }
[[ -n "$WORKSPACE" ]] || fail "F05_RUNTIME_TMPDIR is required"
case "$MODE" in
  run) ;;
  --cleanup)
    [[ "$WORKSPACE" == /var/tmp/server-deployment-f05.* ]] || fail "refusing cleanup outside approved prefix"
    [[ -d "$WORKSPACE" && ! -L "$WORKSPACE" ]] || fail "cleanup target is not a real directory"
    RESOLVED="$(realpath -e -- "$WORKSPACE")"
    [[ "$RESOLVED" == /var/tmp/server-deployment-f05.* ]] || fail "resolved cleanup target escaped approved prefix"
    [[ "$(stat -c %u "$RESOLVED")" == "$(id -u)" ]] || fail "cleanup target owner mismatch"
    [[ "$RESOLVED" != /var/tmp && "$RESOLVED" != / ]] || fail "refusing unsafe cleanup target"
    rm -rf --one-file-system -- "$RESOLVED"
    printf 'CLEANUP=PASS\\n'
    exit 0
    ;;
  *) fail "usage: f05-ubuntu-24.04.sh [--cleanup]" ;;
esac
[[ "$WORKSPACE" == /var/tmp/server-deployment-f05.* ]] || fail "workspace outside approved prefix"
[[ -d "$WORKSPACE" && ! -L "$WORKSPACE" ]] || fail "workspace must be a real directory"
[[ "$(stat -c %a "$WORKSPACE")" == 700 ]] || fail "workspace mode must be 0700"
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 ]] || fail "requires Ubuntu 24.04"
[[ "$(dpkg --print-architecture)" == amd64 ]] || fail "requires amd64"
python3 -c 'import sys; assert sys.version_info[:2] == (3, 12), sys.version; print(sys.version)'
cd "$ROOT"
[[ -z "$(git status --porcelain)" ]] || fail "worktree dirty"
printf "RUNTIME_ACCEPTANCE=NOT_RUN\n"
printf "git_sha=%s\n" "$(git rev-parse HEAD)"
python3 -VV
uname -a
cat /etc/os-release
EVIDENCE="$WORKSPACE/evidence"
install -d -m 0700 "$EVIDENCE" "$WORKSPACE/state" "$WORKSPACE/panel" "$WORKSPACE/backups"
export PYTHONPATH="$ROOT/lib"
export PYTHONDONTWRITEBYTECODE=1
run_logged() {
  local name="$1"; shift
  local rc=0
  set +e
  "$@" >"$EVIDENCE/$name.log" 2>&1
  rc=$?
  set -e
  printf "%s\n" "$rc" >"$EVIDENCE/$name.exit"
  [[ "$rc" -eq 0 ]] || { tail -n 100 "$EVIDENCE/$name.log" >&2; fail "$name failed ($rc)"; }
}
run_logged shell-syntax bash -n tests/ci-fast.sh tests/ci-integration.sh
run_logged python-compile python3 -m compileall -q lib/routing lib/remnawave_api.py tests/f05-panel-concurrency.py
run_logged cas-mock python3 tests/f05-panel-concurrency.py
run_logged whitelist-api python3 tests/whitelist-api.py
run_logged whitelist-recovery python3 tests/client-whitelist-crash-recovery.py
run_logged whitelist-transaction python3 tests/client-whitelist-transaction.py
run_logged fast-static bash tests/ci-fast.sh
run_logged integration-filesystem bash tests/ci-integration.sh
( cd "$WORKSPACE"; find evidence state panel backups -type f -print0 | sort -z | xargs -0 sha256sum > evidence/SHA256SUMS )
chmod -R go-rwx "$WORKSPACE"
printf "PACKAGE_TESTS=PASS\n"
printf "RUNTIME_ACCEPTANCE=NOT_RUN (operator must run on disposable VM)\n"
