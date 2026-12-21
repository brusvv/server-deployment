#!/usr/bin/env bash
set -Eeuo pipefail
trap 'printf "backup-restore-safety failed at line %s (exit %s): %s\\n" "$LINENO" "$?" "$BASH_COMMAND" >&2' ERR
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
cleanup() {
  if [[ "$EUID" == 0 ]]; then rm -rf -- "$tmp"; else sudo -n rm -rf -- "$tmp"; fi
}
trap cleanup EXIT

as_root() {
  if [[ "$EUID" == 0 ]]; then "$@"; else sudo -n "$@"; fi
}

count_backups() {
  if [[ -d "$tmp/backups" ]]; then
    as_root find "$tmp/backups" -maxdepth 1 -type f -name 'server-deployment-*.tar.gz' -print | wc -l
  else
    printf '0\n'
  fi
}

write_services_config() {
  local config_file="$tmp/services.env"
  cat > "$config_file"
  as_root install -m 0644 "$config_file" "$fixture/config/services.env"
}

fixture="$tmp/fixture"
mkdir -p "$fixture/lib" "$fixture/config" "$tmp/remnawave" "$tmp/mtproxyl" "$tmp/archive-source"
cp "$ROOT/modules/07-backup.sh" "$fixture/backup.sh"
cp "$ROOT/lib/common.sh" "$ROOT/lib/config.sh" "$ROOT/lib/backup_archive.py" "$ROOT/lib/backup_operation_journal.py" "$fixture/lib/"
: > "$fixture/config/ports.env"
write_services_config <<EOF
REMNAWAVE_DIR="$tmp/remnawave"
MTProxyL_DIR="$tmp/mtproxyl"
HAPROXY_CONFIG="$tmp/mtproxyl/haproxy.cfg"
BACKUP_DIR="$tmp/backups"
BACKUP_SOURCE_DIR="$tmp/archive-source"
STATE_DIR="$tmp/state"
EOF
printf 'original\n' > "$tmp/remnawave/marker"
printf 'haproxy\n' > "$tmp/mtproxyl/haproxy.cfg"

run_backup() {
  local quoted_args="" arg command
  for arg in "$@"; do printf -v quoted_args '%s %q' "$quoted_args" "$arg"; done
  command="env SD_ROOT=$(printf '%q' "$fixture") SD_MODE=run SD_DRY_RUN=0 SD_ASSUME_YES=1 bash $(printf '%q' "$fixture/backup.sh")$quoted_args"
  if [[ "$EUID" == 0 ]]; then
    printf 'y\n' | script -q -e -c "$command" /dev/null
  else
    printf 'y\n' | sudo -n script -q -e -c "$command" /dev/null
  fi
}

run_backup_decline() {
  local command
  command="env SD_ROOT=$(printf '%q' "$fixture") SD_MODE=run SD_DRY_RUN=0 SD_ASSUME_YES=1 bash $(printf '%q' "$fixture/backup.sh") create"
  if [[ "$EUID" == 0 ]]; then
    printf 'n\n' | script -q -e -c "$command" /dev/null
  else
    printf 'n\n' | sudo -n script -q -e -c "$command" /dev/null
  fi
}

# SD_ASSUME_YES must not bypass the backup-specific TTY confirmation.
before_count="$(count_backups)"
run_backup_decline >"$tmp/declined-backup.out"
grep -q "Backup creation cancelled" "$tmp/declined-backup.out"
after_decline_count="$(count_backups)"
[[ "$before_count" -eq "$after_decline_count" ]] || { echo "Declined backup created an archive" >&2; exit 1; }
[[ ! -e "$tmp/backups" ]] || { echo "Declined backup unexpectedly created the backup directory" >&2; exit 1; }
[[ ! -e "$tmp/state" ]] || { echo "Declined backup unexpectedly created operation state" >&2; exit 1; }

run_backup create
run_backup create
archive_count="$(as_root find "$tmp/backups" -maxdepth 1 -type f -name 'server-deployment-*.tar.gz' | wc -l)"
[[ "$archive_count" -eq 2 ]] || { echo "Expected two uniquely named backups, found $archive_count" >&2; exit 1; }
[[ "$(as_root grep -c '"event":"verified"' "$tmp/state/backup-operations.jsonl")" -eq 2 ]] || { echo "Expected two verified journal operations" >&2; exit 1; }
if as_root find "$tmp/backups" -maxdepth 1 -type f -name '.sd-backup-*.tmp' | grep -q .; then
  echo "Successful backup left a staging artifact" >&2
  exit 1
fi
[[ "$(as_root stat -c '%a' "$tmp/state")" == "700" ]] || { echo "Operation state directory permissions are not 0700" >&2; exit 1; }
[[ "$(as_root stat -c '%a' "$tmp/state/backup-operations.jsonl")" == "600" ]] || { echo "Operation journal permissions are not 0600" >&2; exit 1; }
archive="$(as_root find "$tmp/backups" -maxdepth 1 -type f -name 'server-deployment-*.tar.gz' | sort | head -n1)"
as_root cp "$archive" "$tmp/archive-source/imported.tar.gz"
list_output="$(run_backup list)"
grep -q "Archive source: $tmp/archive-source" <<<"$list_output"
grep -q "imported.tar.gz" <<<"$list_output"
grep -q "VALID" <<<"$list_output"
grep -q "tar.gz" <<<"$list_output"

printf 'modified\n' > "$tmp/remnawave/marker"
if run_backup restore "$tmp/archive-source/imported.tar.gz" >"$tmp/restore-disabled.out" 2>&1; then
  echo "Unsafe non-transactional restore was unexpectedly allowed" >&2
  exit 1
fi
grep -q "Restore is temporarily disabled" "$tmp/restore-disabled.out"
grep -q "pending separate transactional acceptance" "$tmp/restore-disabled.out"
grep -qx 'modified' "$tmp/remnawave/marker" || { echo "Disabled restore changed the destination file" >&2; exit 1; }

# A backup containing symlink members must fail before publishing an unusable archive.
ln -s "$tmp/outside-target" "$tmp/remnawave/unsafe-link"
before_count="$(count_backups)"
if run_backup create >"$tmp/symlink-source-backup.out" 2>&1; then
  echo "Backup containing a symlink was unexpectedly published" >&2
  exit 1
fi
after_count="$(count_backups)"
[[ "$before_count" -eq "$after_count" ]] || { echo "Rejected symlink backup left a published archive" >&2; exit 1; }
rm -- "$tmp/remnawave/unsafe-link"

if as_root find "$tmp/backups" -maxdepth 1 -type f -name 'pre-restore-*.tar.gz' | grep -q .; then
  echo "Disabled restore unexpectedly started a pre-restore operation" >&2
  exit 1
fi
[[ "$(as_root stat -c '%a' "$tmp/backups")" == "700" ]] || { echo "Backup directory permissions are not 0700" >&2; exit 1; }

write_services_config <<EOF
REMNAWAVE_DIR="$tmp/remnawave"
MTProxyL_DIR="$tmp/mtproxyl"
HAPROXY_CONFIG="$tmp/mtproxyl/haproxy.cfg"
BACKUP_DIR="$tmp/mtproxyl/backups"
BACKUP_SOURCE_DIR="$tmp/archive-source"
STATE_DIR="$tmp/state"
EOF
if run_backup create >"$tmp/nested-backup.out" 2>&1; then
  echo "Backup directory nested inside MTProxyL was unexpectedly accepted" >&2
  exit 1
fi
grep -q "BACKUP_DIR must not be inside a path being backed up" "$tmp/nested-backup.out"

write_services_config <<EOF
REMNAWAVE_DIR="/"
MTProxyL_DIR="$tmp/mtproxyl"
HAPROXY_CONFIG="$tmp/mtproxyl/haproxy.cfg"
BACKUP_DIR="$tmp/backups"
BACKUP_SOURCE_DIR="$tmp/archive-source"
STATE_DIR="$tmp/state"
EOF
if run_backup create >"$tmp/root-backup.out" 2>&1; then
  echo "Filesystem root backup target was unexpectedly accepted" >&2
  exit 1
fi
grep -q "absolute non-root path" "$tmp/root-backup.out"

mkdir -p "$tmp/backups-target"
ln -s "$tmp/backups-target" "$tmp/backups-link"
write_services_config <<EOF
REMNAWAVE_DIR="$tmp/remnawave"
MTProxyL_DIR="$tmp/mtproxyl"
HAPROXY_CONFIG="$tmp/mtproxyl/haproxy.cfg"
BACKUP_DIR="$tmp/backups-link"
BACKUP_SOURCE_DIR="$tmp/archive-source"
STATE_DIR="$tmp/state"
EOF
if run_backup create >"$tmp/symlink-backup.out" 2>&1; then
  echo "Symlinked BACKUP_DIR was unexpectedly accepted" >&2
  exit 1
fi
grep -q "Backup directories must not be symlinks" "$tmp/symlink-backup.out"

echo "Backup creation and fail-closed restore tests passed."
