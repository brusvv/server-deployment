#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
tmp="$(mktemp -d)"
cleanup() {
  if [[ "$EUID" == 0 ]]; then rm -rf -- "$tmp"; else sudo -n rm -rf -- "$tmp"; fi
}
trap cleanup EXIT

fixture="$tmp/fixture"
mkdir -p "$fixture/lib" "$fixture/config"
cp "$ROOT/modules/07-backup.sh" "$fixture/backup.sh"
cp "$ROOT/lib/common.sh" "$ROOT/lib/config.sh" "$fixture/lib/"
: > "$fixture/config/ports.env"
cat > "$fixture/config/services.env" <<EOF
REMNAWAVE_DIR="$tmp/nonexistent-remnawave"
MTProxyL_DIR="$tmp/nonexistent-mtproxyl"
HAPROXY_CONFIG="$tmp/nonexistent-haproxy.cfg"
BACKUP_DIR="$tmp/backups"
STATE_DIR="$tmp/state"
EOF

run_backup_dry_run() {
  if [[ "$EUID" == 0 ]]; then
    env SD_ROOT="$fixture" SD_DRY_RUN=1 SD_MODE=run bash "$fixture/backup.sh"
  else
    sudo -n env SD_ROOT="$fixture" SD_DRY_RUN=1 SD_MODE=run bash "$fixture/backup.sh"
  fi
}
run_backup_dry_run
[[ ! -e "$tmp/backups" ]] || { echo "Dry-run unexpectedly created backup directory" >&2; exit 1; }

# A genuinely clean host can have no application/config paths to archive yet.
# In this state run mode must return the optional SKIPPED code (10) before
# attempting the interactive confirmation; dry-run remains a successful no-op.
empty_fixture="$tmp/empty-host"
mkdir -p "$empty_fixture/lib"
cp "$ROOT/modules/07-backup.sh" "$empty_fixture/backup.sh"
cat > "$empty_fixture/lib/common.sh" <<'COMMON'
#!/usr/bin/env bash
require_root() { :; }
info() { printf 'INFO: %s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
sd_msg() {
  if [[ "${SD_LANGUAGE:-en}" == ru* ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi
}
COMMON
cat > "$empty_fixture/lib/config.sh" <<'CONFIG'
#!/usr/bin/env bash
load_config() {
  REMNAWAVE_DIR="$EMPTY_HOST/nonexistent-remnawave"
  MTProxyL_DIR="$EMPTY_HOST/nonexistent-mtproxyl"
  HAPROXY_CONFIG="$EMPTY_HOST/nonexistent-haproxy.cfg"
  BACKUP_DIR="$EMPTY_HOST/backups"
  BACKUP_SOURCE_DIR="$BACKUP_DIR"
  STATE_DIR="$EMPTY_HOST/state"
}
CONFIG
set +e
EMPTY_HOST="$empty_fixture" SD_ROOT="$empty_fixture" SD_MODE=run SD_DRY_RUN=0 SD_LANGUAGE=en \
  bash "$empty_fixture/backup.sh" > "$empty_fixture/run.out" 2>&1
empty_run_status=$?
set -e
[[ "$empty_run_status" -eq 10 ]] || {
  cat "$empty_fixture/run.out" >&2
  echo "Clean-host backup must return optional SKIPPED status 10, got $empty_run_status" >&2
  exit 1
}
grep -q "skipping the optional pre-install backup on this clean host" "$empty_fixture/run.out"
[[ ! -e "$empty_fixture/backups" && ! -e "$empty_fixture/state" ]]

EMPTY_HOST="$empty_fixture" SD_ROOT="$empty_fixture" SD_MODE=run SD_DRY_RUN=1 SD_LANGUAGE=en \
  bash "$empty_fixture/backup.sh" > "$empty_fixture/dry-run.out" 2>&1
grep -q "a backup will become available after components are installed" "$empty_fixture/dry-run.out"
[[ ! -e "$empty_fixture/backups" && ! -e "$empty_fixture/state" ]]

echo "Backup dry-run and clean-host optional pre-install skip tests passed."
