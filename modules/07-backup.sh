#!/usr/bin/env bash
set -Eeuo pipefail
source "$SD_ROOT/lib/common.sh"
source "$SD_ROOT/lib/config.sh"
# shellcheck disable=SC1090
load_config
require_root
LAST_BACKUP=""
BACKUP_SOURCE_DIR="${BACKUP_SOURCE_DIR:-$BACKUP_DIR}"

validate_backup_directories() {
  local path
  for path in "$BACKUP_DIR" "$BACKUP_SOURCE_DIR"; do
    [[ "$path" == /* && "$path" != "/" ]] || die "Backup directories must be absolute non-root paths: $path"
    [[ ! -L "$path" ]] || die "Backup directories must not be symlinks: $path"
    case "/$path/" in */../*) die "Backup directory contains traversal: $path";; esac
  done
  for path in "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config"; do
    [[ "$path" == /* && "$path" != "/" ]] || die "Configured backup path must be an absolute non-root path: $path"
    case "/$path/" in */../*) die "Configured backup path contains traversal: $path";; esac
    case "$BACKUP_DIR" in
      "$path"|"$path/"*) die "BACKUP_DIR must not be inside a path being backed up: $BACKUP_DIR" ;;
    esac
  done
}

create_backup() {
  local prefix="${1:-server-deployment}" stamp tmp suffix archive path relative existing covered
  local -a relative_paths=()
  validate_backup_directories
  for path in "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config"; do
    [[ -e "$path" || -L "$path" ]] || continue
    [[ "$path" == /* && "$path" != "/" ]] || die "Backup path must be an absolute non-root path: $path"
    case "/$path/" in */../*) die "Backup path contains traversal: $path";; esac
    relative="${path#/}"
    covered=0
    for existing in "${relative_paths[@]}"; do
      if [[ "$relative" == "$existing" || "$relative" == "$existing/"* ]]; then
        info "Backup path is already covered by its parent directory; skipping duplicate: $path"
        covered=1
        break
      fi
    done
    (( covered == 1 )) && continue
    relative_paths+=("$relative")
  done
  if ((${#relative_paths[@]} == 0)); then
    if [[ "$SD_DRY_RUN" == "1" ]]; then
      warn "No configured application paths exist yet; a backup will become available after components are installed."
      return 0
    fi
    warn "No configured application paths exist yet; skipping the optional pre-install backup on this clean host."
    return 10
  fi
  warn "This backup covers configured application/config files only; Docker volumes, database data, /etc/letsencrypt, firewall state and the full VPS disk are not included."

  if [[ "$SD_DRY_RUN" == "1" ]]; then
    info "Dry-run: would create backup in $BACKUP_DIR from: ${relative_paths[*]}"
    return 0
  fi

  install -d -m 0700 "$BACKUP_DIR"
  chmod 0700 "$BACKUP_DIR"
  stamp="$(date -u +%Y%m%dT%H%M%S)"
  tmp="$(mktemp "$BACKUP_DIR/.${prefix}-${stamp}.XXXXXX")"
  suffix="${tmp##*.}"
  archive="$BACKUP_DIR/${prefix}-${stamp}-${suffix}.tar.gz"

  if ! tar --numeric-owner -czf "$tmp" -C / -- "${relative_paths[@]}"; then
    rm -f -- "$tmp"
    die "Backup archive creation failed"
  fi
  chmod 0600 "$tmp"
  if ! ln -- "$tmp" "$archive"; then
    rm -f -- "$tmp"
    die "Refusing to overwrite existing backup: $archive"
  fi
  rm -f -- "$tmp"
  LAST_BACKUP="$archive"
  info "Backup created: $archive"
}

list_backups() {
  local archive size modified validation index=0 format
  [[ -d "$BACKUP_SOURCE_DIR" ]] || { info "Backup source directory does not exist: $BACKUP_SOURCE_DIR"; return 0; }
  printf 'Archive source: %s\n' "$BACKUP_SOURCE_DIR"
  printf '%-4s %-48s %-10s %-19s %-10s %s\n' "No." "Name" "Size" "Date (UTC)" "Format" "Validation"
  while IFS= read -r -d '' archive; do
    ((index += 1))
    size="$(du -h -- "$archive" | awk '{print $1}')"
    modified="$(date -u -r "$archive" '+%Y-%m-%d %H:%M:%S')"
    format="tar.gz"
    if python3 "$SD_ROOT/lib/backup_archive.py" "$archive" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config" >/dev/null 2>&1; then
      validation="VALID"
    else
      validation="INVALID"
    fi
    printf '%-4s %-48s %-10s %-19s %-10s %s\n' "$index" "$(basename -- "$archive")" "$size" "$modified" "$format" "$validation"
  done < <(find "$BACKUP_SOURCE_DIR" -maxdepth 1 -type f -name '*.tar.gz' -print0 | sort -z)
  (( index > 0 )) || info "No .tar.gz archives found."
}

validate_archive() {
  local archive="${1:-}"
  [[ -n "$archive" && -f "$archive" && ! -L "$archive" ]] || die "Usage: $0 validate /path/to/archive.tar.gz"
  python3 "$SD_ROOT/lib/backup_archive.py" "$archive" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config" || die "Backup archive failed safety validation."
  info "Archive is structurally valid and targets configured backup paths. This is not an application/database compatibility check."
}

restore_backup() {
  local archive="${1:-}" safe_archive pre_restore_backup
  [[ -n "$archive" && -f "$archive" && ! -L "$archive" ]] || die "Usage: $0 restore /path/to/archive.tar.gz"
  validate_backup_directories
  local -a allowed_roots=()
  allowed_roots=("$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config")
  install -d -m 0700 "$BACKUP_DIR"
  safe_archive="$(mktemp "$BACKUP_DIR/.restore.XXXXXX")"
  chmod 0600 "$safe_archive"
  cp -- "$archive" "$safe_archive"
  RESTORE_TEMP="$safe_archive"
  trap 'rm -f -- "${RESTORE_TEMP:-}"' EXIT

  python3 "$SD_ROOT/lib/backup_archive.py" "$safe_archive" "${allowed_roots[@]}" || die "Backup archive failed safety validation; nothing was restored."
  warn "Restore extracts files only. It does not restore Docker volumes/database data, restart services or validate application health."
  confirm "Restore validated archive '$archive'? Existing files inside configured backup roots may be overwritten." || exit 0

  info "Creating a pre-restore safety backup."
  create_backup "pre-restore"
  pre_restore_backup="$LAST_BACKUP"
  if ! tar --numeric-owner --no-same-owner --no-same-permissions --no-overwrite-dir -xzf "$safe_archive" -C /; then
    err "Restore extraction failed. The pre-restore backup is retained at: $pre_restore_backup"
    err "The live filesystem may be partially restored; manual recovery from the pre-restore archive is required."
    exit 1
  fi
  info "Restore completed from: $archive"
}

action="${1:-create}"
if [[ "${SD_MODE:-run}" == "check" || "${SD_DRY_RUN:-0}" == "1" ]]; then
  case "$action" in
    create) SD_DRY_RUN=1 ;;
    list|validate) ;;
    restore) die "Backup restore is not available in check/dry-run mode." ;;
    *) die "Usage: $0 [create|list|validate /path/to/archive.tar.gz|restore /path/to/archive.tar.gz]" ;;
  esac
fi
case "$action" in
  create) create_backup ;;
  list) list_backups ;;
  validate) validate_archive "${2:-}" ;;
  restore) restore_backup "${2:-}" ;;
  *) die "Usage: $0 [create|list|validate /path/to/archive.tar.gz|restore /path/to/archive.tar.gz]" ;;
esac
