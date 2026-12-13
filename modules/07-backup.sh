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
    [[ "$path" == /* && "$path" != "/" ]] || die "$(sd_msg "Backup directories must be absolute non-root paths: $path" "Каталоги резервных копий должны иметь абсолютные пути и не могут быть корневым каталогом: $path")"
    [[ ! -L "$path" ]] || die "$(sd_msg "Backup directories must not be symlinks: $path" "Каталоги резервных копий не должны быть символическими ссылками: $path")"
    case "/$path/" in */../*) die "$(sd_msg "Backup directory contains traversal: $path" "Путь каталога резервных копий содержит переход к родительскому каталогу: $path")";; esac
  done
  for path in "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config"; do
    [[ "$path" == /* && "$path" != "/" ]] || die "$(sd_msg "Configured backup path must be an absolute non-root path: $path" "Путь для резервного копирования должен быть абсолютным и не может указывать на корневой каталог: $path")"
    case "/$path/" in */../*) die "$(sd_msg "Configured backup path contains traversal: $path" "Путь для резервного копирования содержит переход к родительскому каталогу: $path")";; esac
    case "$BACKUP_DIR" in
      "$path"|"$path/"*) die "$(sd_msg "BACKUP_DIR must not be inside a path being backed up: $BACKUP_DIR" "BACKUP_DIR не должен находиться внутри каталога, который сам включается в резервную копию: $BACKUP_DIR")" ;;
    esac
  done
}

create_backup() {
  local prefix="${1:-server-deployment}" stamp tmp suffix archive path relative existing covered
  local -a relative_paths=()
  validate_backup_directories
  for path in "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config"; do
    [[ -e "$path" || -L "$path" ]] || continue
    [[ "$path" == /* && "$path" != "/" ]] || die "$(sd_msg "Backup path must be an absolute non-root path: $path" "Путь резервного копирования должен быть абсолютным и не может быть корневым: $path")"
    case "/$path/" in */../*) die "$(sd_msg "Backup path contains traversal: $path" "Путь резервного копирования содержит переход к родительскому каталогу: $path")";; esac
    relative="${path#/}"
    covered=0
    for existing in "${relative_paths[@]}"; do
      if [[ "$relative" == "$existing" || "$relative" == "$existing/"* ]]; then
        info "$(sd_msg "Backup path is already covered by its parent directory; skipping duplicate: $path" "Путь уже входит в резервную копию родительского каталога. Повторное добавление пропущено: $path")"
        covered=1
        break
      fi
    done
    (( covered == 1 )) && continue
    relative_paths+=("$relative")
  done
  (("${#relative_paths[@]}")) || die "$(sd_msg "No configured paths exist to back up" "Не найдено ни одного существующего настроенного пути для резервного копирования.")"
  warn "$(sd_msg "This backup covers configured application/config files only; Docker volumes, database data, /etc/letsencrypt, firewall state and the full VPS disk are not included." "Эта копия содержит только настроенные файлы приложений и конфигурации. Docker volumes, данные базы, /etc/letsencrypt, состояние firewall и весь диск VPS НЕ включаются.")"

  if [[ "$SD_DRY_RUN" == "1" ]]; then
    info "$(sd_msg "Dry-run: would create backup in $BACKUP_DIR from: ${relative_paths[*]}" "Dry-run: резервная копия была бы создана в $BACKUP_DIR из следующих путей: ${relative_paths[*]}")"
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
    die "$(sd_msg "Backup archive creation failed" "Не удалось создать архив резервной копии.")"
  fi
  if ! python3 "$SD_ROOT/lib/backup_archive.py" "$tmp" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config"; then
    rm -f -- "$tmp"
    die "$(sd_msg "Backup contains unsupported or unsafe entries; no archive was published." "Резервная копия содержит неподдерживаемые или небезопасные записи; архив не сохранён.")"
  fi
  chmod 0600 "$tmp"
  if ! ln -- "$tmp" "$archive"; then
    rm -f -- "$tmp"
    die "$(sd_msg "Refusing to overwrite existing backup: $archive" "Отказ от перезаписи существующей резервной копии: $archive")"
  fi
  rm -f -- "$tmp"
  LAST_BACKUP="$archive"
  info "$(sd_msg "Backup created: $archive" "Резервная копия создана: $archive")"
}

list_backups() {
  local archive size modified validation index=0 format
  [[ -d "$BACKUP_SOURCE_DIR" ]] || { info "$(sd_msg "Backup source directory does not exist: $BACKUP_SOURCE_DIR" "Каталог с резервными копиями не найден: $BACKUP_SOURCE_DIR")"; return 0; }
  printf '%s\n' "$(sd_msg "Archive source: $BACKUP_SOURCE_DIR" "Каталог резервных копий: $BACKUP_SOURCE_DIR")"
  printf '%-4s %-48s %-10s %-19s %-10s %s\n' "$(sd_msg "No." "№")" "$(sd_msg "Name" "Имя")" "$(sd_msg "Size" "Размер")" "$(sd_msg "Date (UTC)" "Дата (UTC)")" "$(sd_msg "Format" "Формат")" "$(sd_msg "Validation" "Проверка")"
  while IFS= read -r -d '' archive; do
    ((index += 1))
    size="$(du -h -- "$archive" | awk '{print $1}')"
    modified="$(date -u -r "$archive" '+%Y-%m-%d %H:%M:%S')"
    format="tar.gz"
    if python3 "$SD_ROOT/lib/backup_archive.py" "$archive" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config" >/dev/null 2>&1; then
      validation="$(sd_msg "VALID" "КОРРЕКТЕН")"
    else
      validation="$(sd_msg "INVALID" "ОШИБКА")"
    fi
    printf '%-4s %-48s %-10s %-19s %-10s %s\n' "$index" "$(basename -- "$archive")" "$size" "$modified" "$format" "$validation"
  done < <(find "$BACKUP_SOURCE_DIR" -maxdepth 1 -type f -name '*.tar.gz' -print0 | sort -z)
  (( index > 0 )) || info "$(sd_msg "No .tar.gz archives found." "Архивы .tar.gz не найдены.")"
}

validate_archive() {
  local archive="${1:-}"
  [[ -n "$archive" && -f "$archive" && ! -L "$archive" ]] || die "$(sd_msg "Usage: $0 validate /path/to/archive.tar.gz" "Использование: $0 validate /путь/к/архиву.tar.gz")"
  python3 "$SD_ROOT/lib/backup_archive.py" "$archive" "$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config" || die "$(sd_msg "Backup archive failed safety validation." "Архив резервной копии не прошёл проверку безопасности.")"
  info "$(sd_msg "Archive is structurally valid and targets configured backup paths. This is not an application/database compatibility check." "Структура архива корректна, его содержимое соответствует настроенным путям. Это не проверка совместимости приложения или базы данных.")"
}

restore_backup() {
  local archive="${1:-}" safe_archive pre_restore_backup
  [[ -n "$archive" && -f "$archive" && ! -L "$archive" ]] || die "$(sd_msg "Usage: $0 restore /path/to/archive.tar.gz" "Использование: $0 restore /путь/к/архиву.tar.gz")"
  validate_backup_directories
  local -a allowed_roots=()
  allowed_roots=("$REMNAWAVE_DIR" "${MTProxyL_DIR:-/opt/mtproxyl}" "$HAPROXY_CONFIG" "$SD_ROOT/config")
  install -d -m 0700 "$BACKUP_DIR"
  safe_archive="$(mktemp "$BACKUP_DIR/.restore.XXXXXX")"
  chmod 0600 "$safe_archive"
  cp -- "$archive" "$safe_archive"
  RESTORE_TEMP="$safe_archive"
  trap 'rm -f -- "${RESTORE_TEMP:-}"' EXIT

  python3 "$SD_ROOT/lib/backup_archive.py" "$safe_archive" "${allowed_roots[@]}" || die "$(sd_msg "Backup archive failed safety validation; nothing was restored." "Архив не прошёл проверку безопасности. Восстановление не выполнялось.")"

  # Direct extraction into / is not transaction-safe: a path can change after
  # validation and a failed extraction can leave a partially restored system.
  # Keep restore fail-closed until staged, no-follow, journaled apply/rollback
  # is implemented and covered by fault-injection tests.
  die "$(sd_msg "Restore is temporarily disabled: safe staged and rollback-capable restore is not implemented. No files were changed." "Восстановление временно отключено: безопасное применение через staging с защитой от symlink и откатом ещё не реализовано. Файлы не изменены.")"

  warn "$(sd_msg "Restore extracts files only. It does not restore Docker volumes/database data, restart services or validate application health." "Восстановление возвращает только файлы. Оно не восстанавливает Docker volumes и данные базы, не перезапускает службы и не проверяет работоспособность приложения.")"
  confirm "$(sd_msg "Restore validated archive '$archive'? Existing files inside configured backup roots may be overwritten." "Восстановить проверенный архив '$archive'? Существующие файлы внутри настроенных каталогов могут быть перезаписаны.")" || exit 0

  info "$(sd_msg "Creating a pre-restore safety backup." "Создаётся дополнительная резервная копия перед восстановлением.")"
  create_backup "pre-restore"
  pre_restore_backup="$LAST_BACKUP"
  if ! tar --numeric-owner --no-same-owner --no-same-permissions --no-overwrite-dir -xzf "$safe_archive" -C /; then
    err "$(sd_msg "Restore extraction failed. The pre-restore backup is retained at: $pre_restore_backup" "Не удалось распаковать архив. Резервная копия перед восстановлением сохранена здесь: $pre_restore_backup")"
    err "$(sd_msg "The live filesystem may be partially restored; manual recovery from the pre-restore archive is required." "Файловая система могла восстановиться частично. Требуется ручное восстановление из резервной копии, созданной перед этой операцией.")"
    exit 1
  fi
  info "$(sd_msg "Restore completed from: $archive" "Восстановление из архива завершено: $archive")"
}

action="${1:-create}"
case "$action" in
  create) create_backup ;;
  list) list_backups ;;
  validate) validate_archive "${2:-}" ;;
  restore) restore_backup "${2:-}" ;;
  *) die "$(sd_msg "Usage: $0 [create|list|validate /path/to/archive.tar.gz|restore /path/to/archive.tar.gz]" "Использование: $0 [create|list|validate /путь/к/архиву.tar.gz|restore /путь/к/архиву.tar.gz]")" ;;
esac
