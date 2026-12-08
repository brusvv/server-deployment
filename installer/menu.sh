#!/usr/bin/env bash
set -Eeuo pipefail
ROOT_DIR="${SD_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)}"
INSTALL_SCRIPT="$ROOT_DIR/install.sh"
source "$ROOT_DIR/lib/common.sh"
source "$ROOT_DIR/lib/config.sh"

pause(){ read -r -p "Нажмите Enter, чтобы продолжить..." _ || true; }
run_stage(){
  local mode="$1" stage="$2"
  if [[ "$mode" == run && "${EUID:-$(id -u)}" != 0 ]]; then
    command -v sudo >/dev/null 2>&1 || { err "Нужен root или sudo."; return 1; }
    sudo bash "$INSTALL_SCRIPT" --run --stage "$stage"
  else
    bash "$INSTALL_SCRIPT" "--$mode" --stage "$stage"
  fi
}
run_backup(){
  local action="$1"; shift
  if [[ "${EUID:-$(id -u)}" == 0 ]]; then
    SD_MODE=run SD_DRY_RUN=0 bash "$ROOT_DIR/modules/07-backup.sh" "$action" "$@"
  else
    command -v sudo >/dev/null 2>&1 || { err "Нужен root или sudo."; return 1; }
    sudo env SD_ROOT="$ROOT_DIR" SD_MODE=run SD_DRY_RUN=0 bash "$ROOT_DIR/modules/07-backup.sh" "$action" "$@"
  fi
}
service_state(){
  local unit="$1"
  command -v systemctl >/dev/null 2>&1 || { printf 'systemd недоступен'; return; }
  systemctl list-unit-files "$unit" --no-legend 2>/dev/null | grep -q "$unit" || { printf 'не установлен'; return; }
  systemctl is-active --quiet "$unit" && printf 'работает' || printf 'установлен, не запущен'
}
show_status(){
  local panel="не обнаружен" mt="не обнаружен" hp="не обнаружен" sock="отсутствует"
  if command -v docker >/dev/null 2>&1; then
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -Eqi 'remnawave|remnanode'; then panel="контейнеры запущены"
    elif docker ps -a --format '{{.Names}}' 2>/dev/null | grep -Eqi 'remnawave|remnanode'; then panel="контейнеры остановлены"; fi
  fi
  # shellcheck disable=SC2154
  [[ -f "$MTProxyL_DIR/settings.conf" ]] && mt="конфигурация найдена"
  [[ -f "$HAPROXY_CONFIG" ]] && hp="конфигурация найдена"
  [[ -S "$NGINX_SOCKET" ]] && sock="найден"
  printf '\n  СОСТОЯНИЕ КОМПОНЕНТОВ\n  ───────────────────────────────────────────\n'
  printf '  eGamesAPI / Remnawave : %s\n' "$panel"
  printf '  Remnawave Node        : %s\n' "$(service_state "$XRAY_SERVICE_HINT")"
  printf '  Nginx Unix socket     : %s\n' "$sock"
  printf '  MTProxyL / Telemt     : %s\n' "$mt"
  printf '  HAProxy               : %s; сервис: %s\n' "$hp" "$(service_state "$HAPROXY_SERVICE")"
  printf '\n  Занятость TCP 80/443:\n'
  "$ROOT_DIR/checks/ports.sh" || true
}
installation_menu(){
  local choice stage title
  while true; do
    printf '\n  УСТАНОВКА И НАСТРОЙКА\n  ───────────────────────────────────────────\n'
    printf '  1. Preflight — проверка ОС, DNS и портов\n'
    printf '  2. Системные зависимости\n'
    printf '  3. eGamesAPI + Remnawave Panel\n'
    printf '  4. Адаптер Xray (loopback / fallback)\n'
    printf '  5. MTProxyL / Telemt\n'
    printf '  6. Интеграция HAProxy\n'
    printf '  7. Итоговая проверка\n'
    printf '  0. Назад\n'
    read -r -p "Выберите этап: " choice || return
    case "$choice" in
      1) stage=preflight; title="Preflight";;
      2) stage=system; title="Системные зависимости";;
      3) stage=remnawave; title="eGamesAPI + Remnawave";;
      4) stage=adapter; title="Адаптер Xray";;
      5) stage=mtproxyl; title="MTProxyL / Telemt";;
      6) stage=haproxy; title="Интеграция HAProxy";;
      7) stage=validate; title="Итоговая проверка";;
      0) return;;
      *) warn "Неизвестный пункт."; continue;;
    esac
    while true; do
      printf '\n  %s\n  1. Проверить (без изменений)\n  2. Выполнить этап\n  0. Назад\n' "$title"
      read -r -p "Действие: " choice || return
      case "$choice" in
        1) run_stage check "$stage"; pause;;
        2) printf '\nЭтап может изменить систему.\n'; run_stage run "$stage"; pause;;
        0) break;;
        *) warn "Неизвестный пункт.";;
      esac
    done
  done
}
backup_menu(){
  local choice archive
  while true; do
    printf '\n  РЕЗЕРВНЫЕ КОПИИ\n  1. Создать\n  2. Список\n  3. Восстановить\n  0. Назад\n'
    read -r -p "Действие: " choice || return
    case "$choice" in
      1) run_backup create; pause;;
      2) run_backup list; pause;;
      3) read -r -p "Полный путь к архиву: " archive; [[ -n "$archive" ]] && run_backup restore "$archive"; pause;;
      0) return;;
      *) warn "Неизвестный пункт.";;
    esac
  done
}
edit_domains(){
  local file="$ROOT_DIR/config/domains.env" editor="${EDITOR:-nano}"
  [[ -f "$file" ]] || { cp "$ROOT_DIR/config/domains.env.example" "$file"; warn "Создан domains.env из шаблона."; }
  command -v "$editor" >/dev/null 2>&1 || editor="vi"
  "$editor" "$file"
}
main_menu(){
  local choice
  while true; do
    clear 2>/dev/null || true
    cat <<'EOF'
  SERVER DEPLOYMENT  / МЕНЕДЖЕР УСТАНОВКИ
  ───────────────────────────────────────────
  1. Установка и настройка компонентов
  2. Состояние компонентов и портов
  3. Настроить домены
  4. Резервные копии
  5. Последние логи установщика
  0. Выход
EOF
    read -r -p "Выберите действие: " choice || exit 0
    case "$choice" in
      1) installation_menu;;
      2) show_status; pause;;
      3) edit_domains; pause;;
      4) backup_menu;;
      5) if [[ -d /var/log/server-deployment ]]; then find /var/log/server-deployment -maxdepth 1 -type f -name 'run-*.log' -printf '%T@ %p\n' | sort -nr | head -5 | cut -d' ' -f2-; else printf 'Логи пока не созданы.\n'; fi; pause;;
      0) exit 0;;
      *) warn "Неизвестный пункт."; pause;;
    esac
  done
}
main_menu
