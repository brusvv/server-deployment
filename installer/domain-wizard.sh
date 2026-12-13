#!/usr/bin/env bash
# Interactive domain configuration collected after profile confirmation.
set -Eeuo pipefail

_domain_wizard_is_ru() { [[ "${SD_LANGUAGE:-en}" == ru* ]]; }

_domain_wizard_use_color() {
  [[ -r /dev/tty && -w /dev/tty && -z "${NO_COLOR:-}" && "${TERM:-}" != "dumb" ]]
}

_domain_wizard_prompt_color() {
  local value="$1" label choice suffix
  if _domain_wizard_use_color; then
    # Keep ANSI sequences invisible to Readline and distinguish the field,
    # its saved/default value, and the text the operator types.
    if [[ "$value" == *" ["*"]:"* ]]; then
      label="\${value%% \[*}"
      suffix="\${value#*]}"
      choice="\${value#"$label "}"
      choice="\${choice#\[}"
      choice="\${choice%%]*}"
      printf '\001\033[1;36m\002%s' "$label"
      printf '\001\033[1;33m\002 [%s]' "$choice"
      printf '\001\033[37m\002%s\001\033[37m\002' "$suffix"
    else
      printf '\001\033[1;36m\002%s\001\033[37m\002' "$value"
    fi
  else
    printf '%s' "$value"
  fi
}
_domain_wizard_warn() {
  if _domain_wizard_use_color; then
    if _domain_wizard_is_ru; then printf '\033[1;31m  ОШИБКА: %s\033[0m\n' "$*" >&2
    else printf '\033[1;31m  ERROR: %s\033[0m\n' "$*" >&2; fi
  else
    if _domain_wizard_is_ru; then printf '  ОШИБКА: %s\n' "$*" >&2
    else printf '  ERROR: %s\n' "$*" >&2; fi
  fi
}

_domain_wizard_info() {
  local message="$*" label value
  if _domain_wizard_use_color; then
    # Keep summary labels cyan and values bright white/green for clear contrast.
    if [[ "$message" == *:* ]]; then
      label="${message%%:*}:"
      value="${message#*:}"
      printf '  \033[1;36m%s\033[0m' "$label"
      if [[ "$value" =~ (отключено|disabled)$ ]]; then
        printf '\033[2m%s\033[0m\n' "$value"
      else
        printf '\033[1;32m%s\033[0m\n' "$value"
      fi
    else
      printf '\033[1;36m  %s\033[0m\n' "$message"
    fi
  else
    printf '  %s\n' "$message"
  fi
}

_domain_wizard_read() {
  local prompt="$1"
  [[ -r /dev/tty && -w /dev/tty ]] || return 1
  local rendered_prompt
  rendered_prompt="$(_domain_wizard_prompt_color "$prompt")"
  read -e -r -p "$rendered_prompt" REPLY </dev/tty
}

_domain_wizard_read_value() {
  local file="$1" key="$2" raw
  [[ -f "$file" && ! -L "$file" ]] || return 0
  raw="$(grep -m1 "^$key=" "$file" 2>/dev/null || true)"
  raw="${raw#*=}"
  case "$raw" in
    \"*\") raw="${raw:1:${#raw}-2}" ;;
    \'*\') raw="${raw:1:${#raw}-2}" ;;
  esac
  printf '%s' "$raw"
}

_domain_wizard_valid_domain() {
  local value="$1"
  (( ${#value} <= 253 )) &&
    [[ "$value" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$ ]]
}

_domain_wizard_contains() {
  local wanted="${1,,}" raw="${2//,/ }" item
  local -a values=()
  read -r -a values <<< "$raw"
  for item in "${values[@]}"; do
    [[ "${item,,}" == "$wanted" ]] && return 0
  done
  return 1
}

_domain_wizard_normalize_list() {
  local raw="${1//,/ }" label="$2" allow_empty="${3:-0}"
  local item normalized
  local -a values=() normalized_values=()
  local -A seen=()
  read -r -a values <<< "$raw"
  if (( ${#values[@]} == 0 )); then
    [[ "$allow_empty" == "1" ]] && { printf ''; return 0; }
    if _domain_wizard_is_ru; then _domain_wizard_warn "$label: список не должен быть пустым."
    else _domain_wizard_warn "$label: list must not be empty."; fi
    return 1
  fi
  for item in "${values[@]}"; do
    normalized="${item,,}"
    if ! _domain_wizard_valid_domain "$normalized"; then
      if _domain_wizard_is_ru; then _domain_wizard_warn "$label: некорректное доменное имя '$item'. Укажи полное имя, например panel.example.com."
      else _domain_wizard_warn "$label: invalid hostname '$item'. Use a full name such as panel.example.com."; fi
      return 1
    fi
    if [[ -n "${seen[$normalized]:-}" ]]; then
      if _domain_wizard_is_ru; then _domain_wizard_warn "$label: домен '$item' указан повторно."
      else _domain_wizard_warn "$label: duplicate hostname '$item'."; fi
      return 1
    fi
    seen["$normalized"]=1
    normalized_values+=("$normalized")
  done
  printf '%s' "${normalized_values[*]}"
}

_domain_wizard_prompt_domain() {
  local label="$1" default="$2" used="$3" answer prompt
  while true; do
    prompt="  $label"
    [[ -z "$default" ]] || prompt+=" [$default]"
    prompt+=": "
    _domain_wizard_read "$prompt" || return 1
    answer="${REPLY:-$default}"
    answer="${answer,,}"
    if ! _domain_wizard_valid_domain "$answer"; then
      if _domain_wizard_is_ru; then _domain_wizard_warn "Укажи корректный домен, например panel.example.com."
      else _domain_wizard_warn "Enter a valid hostname, for example panel.example.com."; fi
      continue
    fi
    if _domain_wizard_contains "$answer" "$used"; then
      if _domain_wizard_is_ru; then _domain_wizard_warn "Это имя уже используется. Для каждой роли нужен отдельный домен."
      else _domain_wizard_warn "This hostname is already used by another role. Use a distinct name."; fi
      continue
    fi
    printf '%s' "$answer"
    return 0
  done
}

_domain_wizard_prompt_list() {
  local label="$1" default="$2" used="$3" answer normalized item prompt
  local -a normalized_items=()
  while true; do
    prompt="  $label"
    [[ -z "$default" ]] || prompt+=" [$default]"
    prompt+=": "
    _domain_wizard_read "$prompt" || return 1
    answer="${REPLY:-$default}"
    case "${answer,,}" in none|нет) printf ''; return 0 ;; esac
    if [[ -z "$answer" ]]; then printf ''; return 0; fi
    if ! normalized="$(_domain_wizard_normalize_list "$answer" "$label" 1)"; then
      continue
    fi
    read -r -a normalized_items <<< "$normalized"
    for item in "${normalized_items[@]}"; do
      if _domain_wizard_contains "$item" "$used"; then
        if _domain_wizard_is_ru; then _domain_wizard_warn "Домен '$item' уже назначен другой роли."
        else _domain_wizard_warn "Hostname '$item' is already assigned to another role."; fi
        normalized=""
        break
      fi
    done
    if [[ -n "$normalized" ]]; then printf '%s' "$normalized"; return 0; fi
    [[ -z "${answer//[[:space:],]/}" ]] && { printf ''; return 0; }
  done
}

_domain_wizard_existing_extras() {
  local raw="${1//,/ }" panel="$2" subscription="$3" node="$4" item
  local -a values=() extras=()
  read -r -a values <<< "$raw"
  for item in "${values[@]}"; do
    item="${item,,}"
    case "$item" in
      "$panel"|"$subscription"|"$node"|"") continue ;;
      *) extras+=("$item") ;;
    esac
  done
  printf '%s' "${extras[*]}"
}

_domain_wizard_prompt_redirects() {
  local current="$1" answer normalized shown
  shown="${current:-disabled}"
  while true; do
    if _domain_wizard_is_ru; then
      case "$shown" in
        disabled) shown="отключено" ;;
        all) shown="все домены" ;;
      esac
      _domain_wizard_info "Текущая политика перенаправления HTTP → HTTPS: $shown" >&2
      _domain_wizard_read "  Перенаправлять все HTTP-домены на HTTPS? [y/N]: " || return 1
    else
      _domain_wizard_info "Current HTTP → HTTPS policy: $shown" >&2
      _domain_wizard_read "  Redirect all HTTP hosts to HTTPS? [y/N]: " || return 1
    fi
    answer="${REPLY,,}"
    case "$answer" in
      y|yes) printf 'all'; return 0 ;;
      n|no|'') break ;;
      *)
        if _domain_wizard_is_ru; then _domain_wizard_warn "Введи y или n."
        else _domain_wizard_warn "Enter y or n."; fi
        ;;
    esac
  done

  while true; do
    if _domain_wizard_is_ru; then
      _domain_wizard_read "  Домены для перенаправления через запятую (Enter — отключить): " || return 1
    else
      _domain_wizard_read "  Domains to redirect, comma-separated (Enter to disable): " || return 1
    fi
    answer="$REPLY"
    [[ -n "$answer" ]] || { printf ''; return 0; }
    if [[ "${answer,,}" == "none" || "${answer,,}" == "нет" ]]; then
      printf ''
      return 0
    fi
    if normalized="$(_domain_wizard_normalize_list "$answer" "$(if _domain_wizard_is_ru; then printf 'Список доменов для перенаправления HTTP'; else printf 'HTTP redirect allowlist'; fi)" 0)"; then
      printf '%s' "${normalized// /,}"
      return 0
    fi
  done
}

installer_domain_wizard() {
  local file="$1" directory current_panel current_subscription current_node
  local current_selfmask current_web current_sni current_redirects extras used
  local panel subscription node selfmask web extra_sni remnawave redirects
  local answer tmp backup timestamp confirm_prompt
  local panel_label subscription_label node_label selfmask_label web_label extra_label

  [[ -t 0 && -t 1 ]] || { if _domain_wizard_is_ru; then _domain_wizard_warn "Настройка доменов требует интерактивного терминала."; else _domain_wizard_warn "Domain setup requires an interactive terminal."; fi; return 1; }
  [[ "${EUID:-$(id -u)}" -eq 0 ]] || { if _domain_wizard_is_ru; then _domain_wizard_warn "Запусти установщик от root: sudo ./install.sh."; else _domain_wizard_warn "Run the installer as root: sudo ./install.sh."; fi; return 1; }

  directory="$(dirname -- "$file")"
  if [[ -e "$file" || -L "$file" ]]; then
    [[ -f "$file" && ! -L "$file" ]] || {
      if _domain_wizard_is_ru; then _domain_wizard_warn "Путь к файлу доменов не является обычным файлом: $file"
      else _domain_wizard_warn "The domains path is not a regular file: $file"; fi
      return 1
    }
  fi

  current_panel="$(_domain_wizard_read_value "$file" PANEL_DOMAIN)"
  current_subscription="$(_domain_wizard_read_value "$file" SUBSCRIPTION_DOMAIN)"
  current_node="$(_domain_wizard_read_value "$file" SELFSTEAL_DOMAIN)"
  current_selfmask="$(_domain_wizard_read_value "$file" SELFMASK_DOMAIN)"
  current_web="$(_domain_wizard_read_value "$file" WEB_DOMAIN)"
  current_sni="$(_domain_wizard_read_value "$file" REMNAWAVE_SNI_DOMAINS)"
  current_redirects="$(_domain_wizard_read_value "$file" HTTP_REDIRECT_DOMAINS)"

  if _domain_wizard_is_ru; then
    if _domain_wizard_use_color; then printf '\n\033[1;36m  НАСТРОЙКА ДОМЕНОВ\033[0m\n'
    else printf '\n  НАСТРОЙКА ДОМЕНОВ\n'; fi
    if _domain_wizard_use_color; then
      printf '\033[37m  Укажи пять разных доменных имён. Нажми Enter, чтобы оставить сохранённое значение.\033[0m\n\n'
    else
      printf '  Укажи пять разных доменных имён. Нажми Enter, чтобы оставить сохранённое значение.\n\n'
    fi
    panel_label="Домен панели Remnawave"
    subscription_label="Домен страницы подписок"
    node_label="Домен узла Node / Selfsteal"
    selfmask_label="Домен MTProxyL Selfmask / FakeTLS (маскировка)"
    web_label="Домен MTProxyL WEB (веб-транспорт)"
    extra_label="Дополнительные имена SNI для Xray через запятую (необязательно)"
  else
    printf '\n  DOMAIN CONFIGURATION\n'
    if _domain_wizard_use_color; then
      printf '\033[37m  Enter five distinct DNS hostnames. Press Enter to keep a saved value.\033[0m\n\n'
    else
      printf '  Enter five distinct DNS hostnames. Press Enter to keep a saved value.\n\n'
    fi
    panel_label="Remnawave Panel domain"
    subscription_label="Subscription page domain"
    node_label="Node / Selfsteal domain"
    selfmask_label="MTProxyL Selfmask / FakeTLS domain"
    web_label="MTProxyL WEB domain"
    extra_label="Additional Xray SNI domains, comma-separated (optional)"
  fi

  panel="$(_domain_wizard_prompt_domain "$panel_label" "$current_panel" "")" || return 1
  subscription="$(_domain_wizard_prompt_domain "$subscription_label" "$current_subscription" "$panel")" || return 1
  node="$(_domain_wizard_prompt_domain "$node_label" "$current_node" "$panel $subscription")" || return 1
  used="$panel $subscription $node"
  selfmask="$(_domain_wizard_prompt_domain "$selfmask_label" "$current_selfmask" "$used")" || return 1
  used+=" $selfmask"
  web="$(_domain_wizard_prompt_domain "$web_label" "$current_web" "$used")" || return 1

  extras="$(_domain_wizard_existing_extras "$current_sni" "$panel" "$subscription" "$node")"
  used+=" $web"
  extra_sni="$(_domain_wizard_prompt_list "$extra_label" "$extras" "$used")" || return 1

  remnawave="$panel,$subscription,$node"
  [[ -z "$extra_sni" ]] || remnawave+=",$(printf '%s' "$extra_sni" | tr ' ' ',')"
  redirects="$(_domain_wizard_prompt_redirects "$current_redirects")" || return 1

  printf '\n'
  if _domain_wizard_is_ru; then
    _domain_wizard_info "Будет сохранено в config/domains.env:"
    _domain_wizard_info "Панель:          $panel"
    _domain_wizard_info "Подписки:        $subscription"
    _domain_wizard_info "Узел:            $node"
    _domain_wizard_info "Selfmask:        $selfmask"
    _domain_wizard_info "WEB:             $web"
    _domain_wizard_info "SNI для Xray:    $remnawave"
    _domain_wizard_info "Перенаправление HTTP: ${redirects:-отключено}"
    confirm_prompt="  Сохранить настройки доменов и продолжить установку? [Y/n]: "
  else
    _domain_wizard_info "Will be saved to config/domains.env:"
    _domain_wizard_info "Panel:         $panel"
    _domain_wizard_info "Subscriptions: $subscription"
    _domain_wizard_info "Node:           $node"
    _domain_wizard_info "Selfmask:       $selfmask"
    _domain_wizard_info "WEB:            $web"
    _domain_wizard_info "Xray SNI:       $remnawave"
    _domain_wizard_info "HTTP redirect:  ${redirects:-disabled}"
    confirm_prompt="  Save domains and continue installation? [Y/n]: "
  fi

  _domain_wizard_read "$confirm_prompt" || return 1
  answer="${REPLY,,}"
  case "$answer" in
    n|no)
      if _domain_wizard_is_ru; then _domain_wizard_info "Установка отменена. Файл доменов не изменён."
      else _domain_wizard_info "Installation cancelled. The domains file was not changed."; fi
      return 10
      ;;
    ''|y|yes) ;;
    *)
      if _domain_wizard_is_ru; then _domain_wizard_warn "Введи y или n, затем запусти установщик повторно."
      else _domain_wizard_warn "Enter y or n, then run the installer again."; fi
      return 10
      ;;
  esac

  mkdir -p -- "$directory"
  tmp="$(mktemp "$directory/.domains.env.XXXXXX")" || return 1
  {
    printf '# Generated by the Server Deployment interactive installer.\n'
    printf 'PANEL_DOMAIN="%s"\n' "$panel"
    printf 'SUBSCRIPTION_DOMAIN="%s"\n' "$subscription"
    printf 'SELFSTEAL_DOMAIN="%s"\n' "$node"
    printf 'SELFMASK_DOMAIN="%s"\n' "$selfmask"
    printf 'WEB_DOMAIN="%s"\n' "$web"
    printf 'REMNAWAVE_SNI_DOMAINS="%s"\n' "$remnawave"
    printf 'HTTP_REDIRECT_DOMAINS="%s"\n' "$redirects"
  } > "$tmp"
  chmod 0600 "$tmp"

  if [[ -f "$file" ]] && cmp -s "$tmp" "$file"; then
    rm -f -- "$tmp"
    if _domain_wizard_is_ru; then _domain_wizard_info "Настройки доменов не изменились."
    else _domain_wizard_info "Domain settings are unchanged."; fi
    return 0
  fi

  if [[ -f "$file" ]]; then
    timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
    backup="${file}.before-server-deployment.${timestamp}.$$"
    cp -a -- "$file" "$backup"
    chmod go-rwx "$backup"
    if _domain_wizard_is_ru; then _domain_wizard_info "Резервная копия: $backup"
    else _domain_wizard_info "Backup: $backup"; fi
  fi

  mv -f -- "$tmp" "$file"
  chmod 0600 "$file"
  chown root:root "$file"
  if _domain_wizard_is_ru; then _domain_wizard_info "Настройки доменов сохранены: $file (доступ только root, права 0600)."
  else _domain_wizard_info "Saved domain settings: $file (root-only, 0600)."; fi
}
