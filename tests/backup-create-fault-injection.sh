#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
cleanup() {
  if [[ "$EUID" == 0 ]]; then rm -rf -- "$tmp"; else sudo -n rm -rf -- "$tmp"; fi
}
trap cleanup EXIT

as_root() {
  if [[ "$EUID" == 0 ]]; then "$@"; else sudo -n "$@"; fi
}

fixture="$tmp/fixture"
mkdir -p "$fixture/lib" "$fixture/config" "$fixture/bin" "$tmp/remnawave" "$tmp/mtproxyl" "$tmp/source"
cp "$ROOT/modules/07-backup.sh" "$fixture/backup.sh"
cp "$ROOT/lib/common.sh" "$ROOT/lib/config.sh" "$ROOT/lib/backup_archive.py" "$ROOT/lib/backup_operation_journal.py" "$fixture/lib/"
: > "$fixture/config/ports.env"
cat > "$tmp/services.env" <<EOF
REMNAWAVE_DIR="$tmp/remnawave"
MTProxyL_DIR="$tmp/mtproxyl"
HAPROXY_CONFIG="$tmp/mtproxyl/haproxy.cfg"
BACKUP_DIR="$tmp/backups"
BACKUP_SOURCE_DIR="$tmp/source"
STATE_DIR="$tmp/state"
EOF
as_root install -m 0644 "$tmp/services.env" "$fixture/config/services.env"
printf 'payload\n' > "$tmp/remnawave/marker"
printf 'haproxy\n' > "$tmp/mtproxyl/haproxy.cfg"

run_backup_with_path() {
  local bin="$1" command
  command="env PATH=$(printf '%q' "$bin:$PATH") SD_ROOT=$(printf '%q' "$fixture") SD_MODE=run SD_DRY_RUN=0 SD_ASSUME_YES=1 bash $(printf '%q' "$fixture/backup.sh") create"
  if [[ "$EUID" == 0 ]]; then
    printf 'y\n' | script -q -e -c "$command" /dev/null
  else
    printf 'y\n' | sudo -n script -q -e -c "$command" /dev/null
  fi
}

archive_count() {
  if [[ -d "$tmp/backups" ]]; then
    as_root find "$tmp/backups" -maxdepth 1 -type f -name 'server-deployment-*.tar.gz' | wc -l
  else
    printf '0\n'
  fi
}

staging_count() {
  if [[ -d "$tmp/backups" ]]; then
    as_root find "$tmp/backups" -maxdepth 1 -type f -name '.sd-backup-*.tmp' | wc -l
  else
    printf '0\n'
  fi
}

reconcile() {
  as_root python3 "$fixture/lib/backup_operation_journal.py" reconcile \
    --state-dir "$tmp/state" --backup-dir "$tmp/backups" \
    --validator "$fixture/lib/backup_archive.py" \
    --allowed-root "$tmp/remnawave" --allowed-root "$tmp/mtproxyl" \
    --allowed-root "$tmp/mtproxyl/haproxy.cfg" --allowed-root "$fixture/config"
}

# tar failure: no archive or staging file may be left behind.
mkdir -p "$tmp/fail-tar"
cat > "$tmp/fail-tar/tar" <<'EOF'
#!/usr/bin/env bash
exit 42
EOF
chmod 0755 "$tmp/fail-tar/tar"
if run_backup_with_path "$tmp/fail-tar" >"$tmp/tar-failure.out" 2>&1; then
  echo "Injected tar failure unexpectedly succeeded" >&2
  exit 1
fi
[[ "$(archive_count)" -eq 0 ]] || { echo "tar failure published an archive" >&2; exit 1; }
[[ "$(staging_count)" -eq 0 ]] || { echo "tar failure left a staging file" >&2; exit 1; }
as_root grep -q '"event":"failed"' "$tmp/state/backup-operations.jsonl"

# Validator failure: the staged file is removed and the operation is terminally failed.
mkdir -p "$tmp/fail-validator"
cat > "$tmp/fail-validator/python3" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-}" == */backup_archive.py ]]; then exit 42; fi
exec /usr/bin/python3 "$@"
EOF
chmod 0755 "$tmp/fail-validator/python3"
if run_backup_with_path "$tmp/fail-validator" >"$tmp/validator-failure.out" 2>&1; then
  echo "Injected validator failure unexpectedly succeeded" >&2
  exit 1
fi
[[ "$(archive_count)" -eq 0 ]] || { echo "validator failure published an archive" >&2; exit 1; }
[[ "$(staging_count)" -eq 0 ]] || { echo "validator failure left a staging file" >&2; exit 1; }
[[ "$(as_root grep -c '"event":"failed"' "$tmp/state/backup-operations.jsonl")" -eq 2 ]]

# Publication collision: the existing target must remain untouched.
mkdir -p "$tmp/fail-collision"
cat > "$tmp/fail-collision/ln" <<'EOF'
#!/usr/bin/env bash
printf 'pre-existing collision\n' > "$3"
exit 1
EOF
chmod 0755 "$tmp/fail-collision/ln"
if run_backup_with_path "$tmp/fail-collision" >"$tmp/collision.out" 2>&1; then
  echo "Injected publication collision unexpectedly succeeded" >&2
  exit 1
fi
collision="$(as_root find "$tmp/backups" -maxdepth 1 -type f -name 'server-deployment-*.tar.gz' | head -n1)"
[[ -n "$collision" ]] || { echo "Collision fixture did not create its target" >&2; exit 1; }
as_root grep -qx 'pre-existing collision' "$collision"
[[ "$(staging_count)" -eq 0 ]] || { echo "Publication collision left a staging file" >&2; exit 1; }

# Crash after staging but before publication: reconciliation removes only the registered temp file.
mkdir -p "$tmp/crash-before-publish"
cat > "$tmp/crash-before-publish/ln" <<'EOF'
#!/usr/bin/env bash
kill -KILL "$PPID"
sleep 1
exit 99
EOF
chmod 0755 "$tmp/crash-before-publish/ln"
if run_backup_with_path "$tmp/crash-before-publish" >"$tmp/crash-before.out" 2>&1; then
  echo "Pre-publication crash fixture unexpectedly succeeded" >&2
  exit 1
fi
[[ "$(staging_count)" -eq 1 ]] || { echo "Pre-publication crash did not leave the registered staging file" >&2; exit 1; }
reconcile
[[ "$(staging_count)" -eq 0 ]] || { echo "Recovery did not remove the owned unpublished staging file" >&2; exit 1; }
as_root grep -q '"event":"interrupted"' "$tmp/state/backup-operations.jsonl"

# Crash after the hard-link publication but before its journal event: recovery verifies the final path.
mkdir -p "$tmp/crash-after-publish"
cat > "$tmp/crash-after-publish/ln" <<'EOF'
#!/usr/bin/env bash
/usr/bin/ln "$@" || exit $?
kill -KILL "$PPID"
sleep 1
exit 99
EOF
chmod 0755 "$tmp/crash-after-publish/ln"
before="$(archive_count)"
if run_backup_with_path "$tmp/crash-after-publish" >"$tmp/crash-after.out" 2>&1; then
  echo "Post-publication crash fixture unexpectedly succeeded" >&2
  exit 1
fi
[[ "$(archive_count)" -eq $((before + 1)) ]] || { echo "Post-publication crash did not preserve the published archive" >&2; exit 1; }
[[ "$(staging_count)" -eq 1 ]] || { echo "Post-publication crash fixture did not retain the staging hard link" >&2; exit 1; }
reconcile
[[ "$(staging_count)" -eq 0 ]] || { echo "Recovery did not remove the verified staging hard link" >&2; exit 1; }
as_root grep -q '"event":"verified".*"recovered":true' "$tmp/state/backup-operations.jsonl"

# Concurrency: the second creator must fail while the first holds the exclusive lock.
mkdir -p "$tmp/slow-tar"
marker="$tmp/tar-started"
cat > "$tmp/slow-tar/tar" <<EOF
#!/usr/bin/env bash
: > "$marker"
sleep 3
exec /usr/bin/tar "\$@"
EOF
chmod 0755 "$tmp/slow-tar/tar"
run_backup_with_path "$tmp/slow-tar" >"$tmp/first-concurrent.out" 2>&1 &
first_pid=$!
for _ in $(seq 1 100); do
  [[ -e "$marker" ]] && break
  sleep 0.1
done
[[ -e "$marker" ]] || { echo "First backup never reached the locked tar stage" >&2; kill "$first_pid" 2>/dev/null || true; exit 1; }
if run_backup_with_path "$fixture/bin" >"$tmp/second-concurrent.out" 2>&1; then
  echo "Concurrent second backup unexpectedly acquired the operation lock" >&2
  kill "$first_pid" 2>/dev/null || true
  exit 1
fi
grep -q "Another backup operation is already running" "$tmp/second-concurrent.out"
wait "$first_pid"
echo "Backup create fault-injection and concurrency tests passed."
