#!/usr/bin/env python3
"""Optional Cloudflare WARP-over-MASQUE integration for Remnawave."""
from __future__ import annotations
import base64, datetime as dt, fcntl, getpass, hashlib, ipaddress, json, os, re, secrets, stat
import shutil, socket, ssl, subprocess, sys, tempfile, urllib.error, urllib.parse, urllib.request
from contextlib import contextmanager
from pathlib import Path

# The script is also loaded by tests via importlib from outside lib/.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import remnawave_api as remnawave_api

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = {
    "WARP_MASQUE_TRANSPORT": "h2", "WARP_MASQUE_TAG": "warp-masque",
    "WARP_MASQUE_ENDPOINT_PORT": "443", "WARP_MASQUE_SERVER_NAME": "consumer-masque.cloudflareclient.com",
    "WARP_MASQUE_API_URL": "https://api.cloudflareclient.com/v0a4471/reg",
    "WARP_MASQUE_PANEL_API_URL": "http://127.0.0.1:3000",
    "WARP_MASQUE_CLIENT_VERSION": "a-6.35-4471", "WARP_MASQUE_MIN_XRAY_VERSION": "26.10.31",
    "WARP_MASQUE_STATE_DIR": "/var/lib/server-deployment/warp-masque",
    "WARP_MASQUE_BACKUP_DIR": "/var/backups/server-deployment/warp-masque",
    "REMNAWAVE_API_STATE_FILE": "",
}
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$")

WarpError = remnawave_api.RemnawaveAPIError
PanelAuthError = remnawave_api.RemnawaveAuthError

def resolve_language(environ=None):
    """Reuse the installer's saved language, including direct sudo launches."""
    env = os.environ if environ is None else environ
    selected = str(env.get("SD_LANGUAGE", "")).strip().lower()
    if selected in ("ru", "en"):
        return selected
    home = Path(env.get("HOME") or Path.home())
    sudo_user = str(env.get("SUDO_USER", "")).strip()
    if sudo_user:
        try:
            import pwd
            home = Path(pwd.getpwnam(sudo_user).pw_dir)
        except (ImportError, KeyError, OSError):
            pass
        config_home = home / ".config"
    else:
        config_home = Path(env.get("XDG_CONFIG_HOME") or (home / ".config"))
    language_file = config_home / "server-deployment" / "selected_language"
    try:
        selected = language_file.read_text(encoding="utf-8").strip().lower()
    except (OSError, UnicodeError):
        selected = ""
    return selected if selected in ("ru", "en") else "en"


_RU = {
    "Config Profile changed in Panel since it was read; no PATCH was sent. Review the profile and retry": "Config Profile изменился в Panel после чтения; PATCH не отправлен. Проверьте профиль и повторите",
    "Cloudflare WARP / MASQUE manager": "Управление Cloudflare WARP / MASQUE",
    "Configure Remnawave API": "Настроить API Remnawave",
    "Register / re-register WARP device": "Зарегистрировать / перерегистрировать WARP",
    "Enable / update WARP in Config Profile": "Включить / обновить WARP в Config Profile",
    "Register WARP device": "Зарегистрировать устройство WARP",
    "Replace WARP device registration": "Заменить регистрацию устройства WARP",
    "Add WARP to Config Profile": "Добавить WARP в Config Profile",
    "Manage active WARP profiles": "Управление активными профилями WARP",
    "WARP profile: {name}": "Профиль WARP: {name}",
    "State: {state}": "Состояние: {state}",
    "Enabled": "Включён",
    "Changed outside this manager": "Изменён вне этого менеджера",
    "Inspect selected Config Profile": "Проверить выбранный Config Profile",
    "Change routing policy": "Изменить политику маршрутизации",
    "Switch transport (HTTP/2 / HTTP/3)": "Переключить транспорт (HTTP/2 / HTTP/3)",
    "Disable WARP in Config Profile": "Отключить WARP в Config Profile",
    "Status / endpoint probe": "Состояние / проверка endpoint",
    "Inspect Config Profile (read-only)": "Просмотреть Config Profile (только чтение)",
    "Back": "Назад",
    "Select: ": "Выбор: ",
    "Remnawave Config Profiles": "Профили конфигурации Remnawave",
    "Managed WARP profiles": "Профили WARP под управлением",
    "Config Profile — read-only inspection": "Config Profile — просмотр без изменений",
    "Name: {value}": "Имя: {value}",
    "UUID: {value}": "UUID: {value}",
    "Attached Nodes: {count}": "Подключено Node: {count}",
    "Inbounds: {count}": "Входящие подключения: {count}",
    "Outbounds: {count}": "Исходящие подключения: {count}",
    "Routing rules: {count}": "Правила маршрутизации: {count}",
    "Secrets and raw config values were not displayed; no changes were made.": "Секреты и исходные значения конфигурации не показывались; изменений не внесено.",
    "The consumer registration endpoint is undocumented and may change.": "Пользовательский endpoint регистрации не документирован и может измениться.",
    "Review Cloudflare WARP Terms: https://www.cloudflare.com/application/terms/": "Ознакомьтесь с условиями Cloudflare WARP: https://www.cloudflare.com/application/terms/",
    "A new device is created; old registrations are not revoked automatically.": "Будет создано новое устройство; старые регистрации автоматически не отзываются.",
    "Registration unchanged.": "Регистрация не изменена.",
    "WARP credentials saved securely (0600); private key was not displayed.": "Данные WARP сохранены с правами 0600; закрытый ключ не выводился.",
    "No WARP registration": "Регистрация WARP не найдена.",
    "No WARP credentials available": "Учётные данные WARP недоступны.",
    "Registration: present": "Регистрация: есть",
    "Registration: not registered": "Регистрация: отсутствует",
    "Select [{first}-{last}]: ": "Выбор [{first}-{last}]: ",
    "Selected Config Profile: {name} ({uuid})": "Выбран Config Profile: {name} ({uuid})",
    "Attached Node: {name} ({uuid})": "Подключённая Node: {name} ({uuid})",
    "The manager cannot independently prove this Node is the VPS where it is running.": "Менеджер не может самостоятельно подтвердить, что эта Node запущена именно на данном VPS.",
    "Confirm this is the local VPS Node. Type LOCAL: ": "Подтвердите, что это локальная Node данного VPS. Введите LOCAL: ",
    "Local Node confirmation failed; no profile changes were made.": "Локальная Node не подтверждена; профиль не изменён.",
    "Create a NEW WARP device registration? Type REGISTER: ": "Создать НОВУЮ регистрацию устройства WARP? Введите REGISTER: ",
    "Routing policy: 0=outbound only (default), 1=unmatched traffic, 2=selected domains": "Политика маршрутизации: 0=только outbound, 1=не совпавший трафик, 2=выбранные домены",
    "Select [0/1/2]: ": "Выбор [0/1/2]: ",
    "Domains: ": "Домены: ",
    "Transport h2/h3 [{transport}]: ": "Транспорт h2/h3 [{transport}]: ",
    "Routing: 0=outbound only, 1=unmatched traffic, 2=domains: ": "Маршрутизация: 0=только outbound, 1=не совпавший трафик, 2=домены: ",
    "Transport h2/h3 [{value}]: ": "Транспорт h2/h3 [{value}]: ",
    "Remove WARP outbound and managed route? Type DISABLE: ": "Удалить WARP outbound и управляемое правило? Введите DISABLE: ",
    "Cancelled.": "Отменено.",
    "Unknown selection.": "Неизвестный пункт меню.",
    "Xray version OK: {label}": "Версия Xray подходит: {label}",
    "Endpoint: {endpoint}:{port}; addresses: {addresses}": "Endpoint: {endpoint}:{port}; адреса: {addresses}",
    "UDP datagram sent; this is only a reachability hint, not a QUIC/MASQUE handshake test.": "UDP-дейтаграмма отправлена. Это только косвенная проверка доступности, не проверка рукопожатия QUIC/MASQUE.",
    "TLS + ALPN h2 and MASQUE endpoint public-key pin verified; WARP egress is not yet verified.": "TLS + ALPN h2 и закреплённый публичный ключ MASQUE endpoint проверены; выход в интернет через WARP ещё не подтверждён.",
    "WARP outbound removed. Registration credentials retained for later re-enable.": "WARP outbound удалён. Учётные данные регистрации сохранены для повторного включения.",
    "WARP MASQUE updated in Config Profile {name}; verify Node rollout in Panel.": "WARP MASQUE обновлён в Config Profile {name}; проверьте применение конфигурации Node в панели.",
    "Profile backup: {path}": "Резервная копия профиля: {path}",
    "Configure optional Cloudflare WARP via Xray MASQUE now? [y/N] ": "Настроить необязательный Cloudflare WARP через Xray MASQUE? [y/N] ",
    "Non-interactive run: WARP MASQUE remains disabled by default.": "Неинтерактивный запуск: WARP MASQUE по умолчанию остаётся выключенным.",
    "Could not decode terminal input; WARP/MASQUE was safely skipped. Configure later with ./manage.sh.": "Не удалось прочитать ввод терминала; WARP/MASQUE безопасно пропущен. Настроить позже можно через ./manage.sh.",
    "Skipped; configure later with ./manage.sh.": "Пропущено. Настроить позже можно через ./manage.sh.",
    "Cancelled by Ctrl+C. Returning to the shell.": "Отменено сочетанием Ctrl+C. Возврат в терминал.",
    "Remnawave API URL [{value}]: ": "Адрес API Remnawave [{value}]: ",
    "Using local Remnawave Backend; trusted reverse-proxy headers enabled.": "Используется локальный Remnawave Backend; доверенные заголовки reverse proxy включены.",
    "Using HTTPS reverse-proxy URL; forwarded headers are provided by the proxy.": "Используется HTTPS reverse proxy; необходимые forwarded-заголовки добавляет прокси.",
    "Saved Remnawave API token was rejected; re-authentication is required.": "Сохранённый API-токен Remnawave отклонён; требуется повторная авторизация.",
    "No Config Profiles found": "Config Profiles не найдены.",
    "Select [{first}-{last}]: ": "Выбор [{first}-{last}]: ",
    "Invalid profile selection": "Неверно выбран профиль.",
    "Read and accept Cloudflare's Terms of Service? Type ACCEPT: ": "Ознакомьтесь с условиями Cloudflare и примите их. Введите ACCEPT: ",
    "Registration cancelled": "Регистрация отменена.",
    "Selected Config Profile: {name} ({uuid})": "Выбран Config Profile: {name} ({uuid})",
    "Attached Node: {name} ({uuid})": "Подключённая Node: {name} ({uuid})",
    "Confirm this is the local VPS Node. Type LOCAL: ": "Подтвердите, что это локальная Node данного VPS. Введите LOCAL: ",
    "Local Node confirmation failed; no profile changes were made.": "Локальная Node не подтверждена; профиль не изменён.",
    "Create a NEW WARP device registration? Type REGISTER: ": "Создать НОВУЮ регистрацию устройства WARP? Введите REGISTER: ",
    "No WARP credentials available": "Учётные данные WARP недоступны.",
    "Routing policy: 0=outbound only (default), 1=unmatched traffic, 2=selected domains": "Политика маршрутизации: 0=только outbound, 1=не совпавший трафик, 2=выбранные домены",
    "Select [0/1/2]: ": "Выбор [0/1/2]: ",
    "Domains: ": "Домены: ",
    "Transport h2/h3 [{transport}]: ": "Транспорт h2/h3 [{transport}]: ",
    "Routing: 0=outbound only, 1=unmatched traffic, 2=domains: ": "Маршрутизация: 0=только outbound, 1=не совпавший трафик, 2=домены: ",
    "Transport h2/h3 [{value}]: ": "Транспорт h2/h3 [{value}]: ",
    "Remove WARP outbound and managed route? Type DISABLE: ": "Удалить WARP outbound и управляемое правило? Введите DISABLE: ",
    "Endpoint: {endpoint}:{port}; addresses: {addresses}": "Endpoint: {endpoint}:{port}; адреса: {addresses}",
    "Registration: {state}": "Регистрация: {state}",
    "Managed Config Profiles: {count}": "Профилей Config Profile под управлением: {count}",
    "Profile backup: {path}": "Резервная копия профиля: {path}",
    "Xray version OK: {label}": "Версия Xray подходит: {label}",
    "Panel did not confirm the new config; rollback was attempted": "Панель не подтвердила новую конфигурацию; выполнена попытка отката.",
    "Routing policy": "Политика маршрутизации",
    "Invalid routing choice": "Неверно выбрана политика маршрутизации.",
    "Invalid profile selection": "Неверно выбран профиль.",
    "Endpoint did not negotiate h2": "Endpoint не согласовал протокол h2.",
    "OpenSSL is required to verify the MASQUE endpoint certificate pin": "Для проверки закреплённого сертификата MASQUE endpoint необходим OpenSSL.",
    "MASQUE endpoint public-key pin does not match the registered device": "Публичный ключ MASQUE endpoint не совпадает с зарегистрированным устройством.",
    "No managed WARP profiles": "Нет профилей WARP под управлением.",
    "Cloudflare WARP / MASQUE registration": "Регистрация Cloudflare WARP / MASQUE",
    "present": "есть",
    "not registered": "не зарегистрирована",
    "Managed profiles: {count}": "Профилей под управлением: {count}",
    "ERROR": "ОШИБКА",
    "Transport must be h2 or h3": "Транспорт должен быть h2 или h3.",
    "Invalid outbound tag": "Некорректный тег outbound.",
    "Unsafe permissions on {path}; expected 0600": "Небезопасные права доступа к {path}; требуется 0600.",
    "Cannot read {path}: {error}": "Не удалось прочитать {path}: {error}",
    "Unexpected Config Profiles API response": "API Config Profiles вернул неожиданный ответ.",
    "Cannot verify Xray-core version locally or in a Remnawave Node container; refusing to apply MASQUE.": "Не удалось проверить версию Xray-core локально или в контейнере Node Remnawave; применение MASQUE запрещено.",
    "MASQUE requires Xray-core >= {minimum}": "Для MASQUE требуется Xray-core версии не ниже {minimum}.",
    "OpenSSL is required": "Требуется OpenSSL.",
    "Cloudflare registration returned no device id/token": "Ответ регистрации Cloudflare не содержит ID устройства или token.",
    "Cloudflare returned no MASQUE endpoint public key": "Cloudflare не вернул публичный ключ MASQUE endpoint.",
    "Cloudflare returned no valid MASQUE endpoint": "Cloudflare не вернул корректный MASQUE endpoint.",
    "Cloudflare returned no tunnel addresses": "Cloudflare не вернул адреса туннеля.",
    "Invalid domain: {item}": "Некорректный домен: {item}",
    "Unexpected Config Profile response or UUID mismatch": "Ответ Config Profile неожиданного формата или UUID не совпадает.",
    "Config Profile contains an unexpected inbound/outbound/routing structure": "Config Profile содержит неожиданную структуру inbound/outbound/routing.",
    "WARP profile changes require exactly one attached Node; found {count}. Split shared profiles before proceeding.": "Для изменения профиля WARP должна быть подключена ровно одна Node; найдено: {count}. Раздели общий профиль перед продолжением.",
    "Profile outbounds is not an array": "Поле outbounds профиля не является массивом.",
    "Outbound tag {tag} already exists or was edited outside this manager": "Тег outbound {tag} уже существует или был изменён вне этого менеджера.",
    "Managed outbound disappeared; inspect profile before continuing": "Управляемый outbound исчез; проверь профиль перед продолжением.",
    "Profile routing is not an object": "Поле routing профиля не является объектом.",
    "Profile routing.rules is not an array": "Поле routing.rules профиля не является массивом.",
    "Managed route rule was changed manually": "Управляемое правило маршрутизации было изменено вручную.",
    "Other routing rules reference the WARP tag; resolve them manually": "Другие правила маршрутизации ссылаются на тег WARP; исправь их вручную.",
    "Profile is not managed by this tool": "Профиль не находится под управлением этого инструмента.",
    "Managed outbound missing/modified; refusing cleanup": "Управляемый outbound отсутствует или изменён; очистка запрещена.",
    "Managed routing rule missing/modified; refusing cleanup": "Управляемое правило маршрутизации отсутствует или изменено; очистка запрещена.",
    "Other routing rules still reference WARP; remove them manually first": "Другие правила маршрутизации всё ещё ссылаются на WARP; сначала удали эти ссылки вручную.",
    "Invalid selection": "Некорректный выбор.",
    "Unexpected Config Profile response": "Config Profile вернул неожиданный ответ.",
    "UDP endpoint probe failed: {error}": "Проверка UDP endpoint не удалась: {error}",
    "Usage: warp_masque.py [menu|initial|status]": "Использование: warp_masque.py [menu|initial|status]",
    "Invalid routing policy": "Некорректная политика маршрутизации.",
    "no attached nodes": "нет подключённых Node",
    "unnamed": "без имени",
    "unknown UUID": "UUID неизвестен",
    "untagged": "без тега",
    "unknown": "неизвестно"
}


def tr(message, **values):
    rendered = _RU.get(message, message) if resolve_language() == "ru" else message
    return rendered.format(**values) if values else rendered


def color(code, text):
    if sys.stdout.isatty() and not os.environ.get("NO_COLOR"):
        return "\033[" + code + "m" + str(text) + "\033[0m"
    return str(text)

def heading(text):
    print()
    print(color("1;36", "╭─ " + text))
    print(color("1;36", "╰" + "─" * max(8, len(text) + 2)))

def section(text):
    print()
    print(color("1;37", text))
    print(color("1;36", "─" * max(12, len(text))))

def menu_option(number, label, tone="1;37"):
    """Render a consistent menu row with a cyan index and a styled label."""
    print(" " + color("1;36", f"{number}.") + " " + color(tone, label))

def menu_prompt(prompt):
    return input(color("1;36", prompt))

def status(kind, text):
    styles = {"ok": ("32", "✓"), "info": ("36", "·"), "warn": ("33", "⚠"), "error": ("31", "✗")}
    code, symbol = styles[kind]
    print(color(code, symbol + " " + str(text)))

def load_settings():
    cfg = dict(DEFAULTS)
    path = ROOT / "config" / "warp-masque.env"
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line: continue
            key, value = line.split("=", 1)
            if key.strip() in cfg: cfg[key.strip()] = value.strip().strip("'").strip('"')
    if cfg["WARP_MASQUE_TRANSPORT"] not in ("h2", "h3"): raise WarpError(tr("Transport must be h2 or h3"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cfg["WARP_MASQUE_TAG"]): raise WarpError(tr("Invalid outbound tag"))
    return cfg

def paths(cfg):
    state, backup = Path(cfg["WARP_MASQUE_STATE_DIR"]), Path(cfg["WARP_MASQUE_BACKUP_DIR"])
    shared_override = cfg.get("REMNAWAVE_API_STATE_FILE") or os.environ.get("SD_REMNAWAVE_API_STATE_FILE")
    shared_panel = Path(shared_override) if shared_override else remnawave_api.DEFAULT_STATE_FILE
    return {"state":state, "backup":backup, "creds":state/"credentials.json",
            "panel":state/"panel-api.json", "shared_panel":shared_panel,
            "managed":state/"managed-profiles.json", "transactions":state/"profile-transactions"}

def write_secure(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700); os.chmod(path.parent, 0o700)
    fd, temp = tempfile.mkstemp(prefix="."+path.name+".", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path); os.chmod(path, 0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try: os.fsync(directory_fd)
        finally: os.close(directory_fd)
    finally:
        if os.path.exists(temp): os.unlink(temp)

def read_json(path, default):
    if not path.exists(): return default
    if path.stat().st_mode & 0o077: raise WarpError(tr("Unsafe permissions on {path}; expected 0600", path=path))
    try: return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e: raise WarpError(tr("Cannot read {path}: {error}", path=path, error=e)) from e

def save_json(path, value):
    write_secure(path, (json.dumps(value, ensure_ascii=False, indent=2)+"\n").encode())

def unwrap(data):
    return data.get("response", data) if isinstance(data, dict) else data

def http_json(url, method, headers, body=None):
    return remnawave_api.http_json(url, method, headers, body)

def normalize_panel_url(value):
    return remnawave_api.normalize_api_url(value)

def panel_headers(panel):
    return remnawave_api.api_headers(panel["url"], panel.get("token"))

def panel_call(panel, method, path, body=None):
    return remnawave_api.api_call(panel, method, path, body, http_json_fn=http_json)

def jwt_role(token):
    return remnawave_api.jwt_role(token)

def create_panel_api_token(url, local):
    return remnawave_api.create_api_token(
        url, local, http_json_fn=http_json, input_fn=input,
        password_fn=getpass.getpass
    )

def configure_panel(cfg):
    p = paths(cfg)
    old = read_json(p["panel"], {})
    shared = remnawave_api.read_config(p["shared_panel"])
    default_url = (
        shared.get("url") or old.get("url")
        or cfg.get("WARP_MASQUE_PANEL_API_URL", DEFAULTS["WARP_MASQUE_PANEL_API_URL"])
    )
    entered_url = input(tr("Remnawave API URL [{value}]: ", value=default_url)).strip() or default_url
    url, local = normalize_panel_url(entered_url)
    panel = remnawave_api.configure_api(
        url=url,
        state_file=p["shared_panel"],
        legacy_paths=[p["panel"]],
        http_json_fn=http_json,
        api_call_fn=panel_call,
        input_fn=input,
        password_fn=getpass.getpass,
    )
    if local:
        print(tr("Using local Remnawave Backend; trusted reverse-proxy headers enabled."))
    else:
        print(tr("Using HTTPS reverse-proxy URL; forwarded headers are provided by the proxy."))
    return panel

def get_panel(cfg):
    p = paths(cfg)
    try:
        panel = remnawave_api.get_managed_config(
            p["shared_panel"],
            legacy_paths=[p["panel"]],
            api_call_fn=panel_call,
            http_json_fn=http_json,
        )
    except PanelAuthError:
        status("warn", tr("Saved Remnawave API token was rejected; re-authentication is required."))
        return configure_panel(cfg)
    if panel:
        return panel
    return configure_panel(cfg)

def profiles(panel):
    result = panel_call(panel,"GET","/api/config-profiles")
    rows = result.get("configProfiles") if isinstance(result,dict) else None
    if not isinstance(rows,list): raise WarpError(tr("Unexpected Config Profiles API response"))
    return rows

def select_profile(panel):
    rows = profiles(panel)
    if not rows: raise WarpError(tr("No Config Profiles found"))
    section(tr("Remnawave Config Profiles"))
    for i,row in enumerate(rows,1):
        nodes = ", ".join(n.get("name","?") for n in row.get("nodes",[])) or tr("no attached nodes")
        print(f"  {i}. {row.get('name')} | {row.get('uuid')} | {nodes}")
    value = input(tr("Select [{first}-{last}]: ", first=1, last=len(rows))).strip()
    if not value.isdigit() or not 1 <= int(value) <= len(rows): raise WarpError(tr("Invalid profile selection"))
    return rows[int(value)-1]

def xray_version(cfg):
    commands=[]
    binary=shutil.which("xray")
    if binary: commands.append([binary,"version"])
    docker=shutil.which("docker")
    if docker:
        try: names=subprocess.check_output([docker,"ps","--format","{{.Names}}"],text=True,timeout=10).splitlines()
        except (OSError,subprocess.SubprocessError): names=[]
        for name in names:
            if "remnanode" in name.lower() or "xray" in name.lower():
                commands.extend([[docker,"exec",name,"xray","version"],[docker,"exec",name,"/usr/local/bin/xray","version"]])
    for command in commands:
        try: output=subprocess.check_output(command,text=True,stderr=subprocess.STDOUT,timeout=12)
        except (OSError,subprocess.SubprocessError): continue
        m=re.search(r"(?<!\d)(\d+)\.(\d+)\.(\d+)(?!\d)",output)
        if m: return tuple(map(int,m.groups())), output.splitlines()[0]
    raise WarpError(tr("Cannot verify Xray-core version locally or in a Remnawave Node container; refusing to apply MASQUE."))

def require_xray(cfg):
    version,label=xray_version(cfg)
    minimum=tuple(map(int,cfg["WARP_MASQUE_MIN_XRAY_VERSION"].split(".")))
    if version < minimum: raise WarpError(f"{label}: {tr('MASQUE requires Xray-core >= {minimum}', minimum=cfg['WARP_MASQUE_MIN_XRAY_VERSION'])}")
    print(tr("Xray version OK: {label}", label=label))

def gen_p256():
    openssl=shutil.which("openssl")
    if not openssl: raise WarpError(tr("OpenSSL is required"))
    with tempfile.TemporaryDirectory(prefix="warp-masque-") as temp:
        key=Path(temp)/"key.pem"
        subprocess.run([openssl,"ecparam","-name","prime256v1","-genkey","-noout","-out",str(key)],check=True,stderr=subprocess.PIPE)
        private=subprocess.check_output([openssl,"ec","-in",str(key),"-outform","DER"],stderr=subprocess.DEVNULL)
        public=subprocess.check_output([openssl,"ec","-in",str(key),"-pubout","-outform","DER"],stderr=subprocess.DEVNULL)
    return base64.b64encode(private).decode(),base64.b64encode(public).decode()

def endpoint_host(value):
    if not isinstance(value,str) or not value: return ""
    value=value.strip()
    if value.startswith("["): value=value[1:].split("]",1)[0]
    elif value.count(":")==1: value=value.rsplit(":",1)[0]
    try: return str(ipaddress.ip_address(value))
    except ValueError: return ""

def register(cfg):
    heading(tr("Cloudflare WARP / MASQUE registration"))
    print(tr("The consumer registration endpoint is undocumented and may change."))
    print(tr("Review Cloudflare WARP Terms: https://www.cloudflare.com/application/terms/"))
    print(tr("A new device is created; old registrations are not revoked automatically."))
    if input(tr("Read and accept Cloudflare's Terms of Service? Type ACCEPT: ")).strip()!="ACCEPT":
        raise WarpError(tr("Registration cancelled"))
    private,public=gen_p256()
    base=cfg["WARP_MASQUE_API_URL"].rstrip("/")
    headers={"User-Agent":"WARP for Android","CF-Client-Version":cfg["WARP_MASQUE_CLIENT_VERSION"],
             "Accept":"application/json","Content-Type":"application/json"}
    tos=dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")
    first=http_json(base,"POST",headers,{
        "key":base64.b64encode(secrets.token_bytes(32)).decode(),"install_id":"","fcm_token":"",
        "tos":tos,"model":"PC","serial_number":secrets.token_bytes(8).hex(),
        "os_version":"10","key_type":"curve25519","tunnel_type":"wireguard","locale":"en_US"})
    device,token=first.get("id"),first.get("token")
    if not device or not token: raise WarpError(tr("Cloudflare registration returned no device id/token"))
    h=dict(headers); h["Authorization"]="Bearer "+token
    enrolled=http_json(base+"/"+urllib.parse.quote(str(device),safe=""),"PATCH",h,{
        "key":public,"key_type":"secp256r1","tunnel_type":"masque","name":"server-deployment"})
    config=enrolled.get("config",{}); peers=config.get("peers") or []
    addresses=config.get("interface",{}).get("addresses",{})
    if not peers or not peers[0].get("public_key"): raise WarpError(tr("Cloudflare returned no MASQUE endpoint public key"))
    endpoint=endpoint_host((peers[0].get("endpoint") or {}).get("v4","")) or endpoint_host((peers[0].get("endpoint") or {}).get("v6",""))
    if not endpoint: raise WarpError(tr("Cloudflare returned no valid MASQUE endpoint"))
    assigned=[]
    for family in ("v4","v6"):
        value=addresses.get(family)
        if value:
            try: assigned.append(str(ipaddress.ip_interface(value)))
            except ValueError: assigned.append(str(ipaddress.ip_address(value)))
    if not assigned: raise WarpError(tr("Cloudflare returned no tunnel addresses"))
    return {"registrationId":str(device),"privateKey":private,"publicKey":peers[0]["public_key"],
            "address":assigned,"endpoint":endpoint,"registeredAt":dt.datetime.now(dt.timezone.utc).isoformat()}

def build_outbound(creds,cfg,transport=None):
    transport=transport or cfg["WARP_MASQUE_TRANSPORT"]
    if transport not in ("h2","h3"): raise WarpError(tr("Transport must be h2 or h3"))
    return {"tag":cfg["WARP_MASQUE_TAG"],"protocol":"masque",
        "settings":{"address":creds["endpoint"],"port":int(cfg["WARP_MASQUE_ENDPOINT_PORT"])},
        "streamSettings":{"network":"masque","security":"tls",
            "tlsSettings":{"serverName":cfg["WARP_MASQUE_SERVER_NAME"],"alpn":[transport]},
            "masqueSettings":{"warp":{
                "privateKey":creds["privateKey"],"publicKey":creds["publicKey"],"address":creds["address"]}}}}

def build_rule(mode,tag,domains=None):
    if mode=="none": return None
    if mode=="all": return {"type":"field","outboundTag":tag}
    if mode=="domains" and domains: return {"type":"field","domain":["domain:"+d for d in domains],"outboundTag":tag}
    raise WarpError(tr("Invalid routing policy"))

def is_catch_all(rule):
    keys=("inboundTag","domain","ip","port","source","user","protocol","attrs","network","sourcePort")
    return isinstance(rule,dict) and not any(k in rule for k in keys)

def insert_before_fallback(rules, rule):
    index=next((i for i,item in enumerate(rules) if is_catch_all(item)),len(rules))
    rules.insert(index,rule)

def validate_domains(raw):
    result=[]
    for item in re.split(r"[\s,;]+",raw.strip()):
        if not item: continue
        domain=item.removeprefix("domain:").lower().rstrip(".")
        if not DOMAIN_RE.fullmatch(domain): raise WarpError(tr("Invalid domain: {item}", item=item))
        if domain not in result: result.append(domain)
    return result

def get_profile(panel,uuid):
    result=panel_call(panel,"GET","/api/config-profiles/"+urllib.parse.quote(uuid,safe=""))
    if isinstance(result,dict) and isinstance(result.get("configProfile"),dict): result=result["configProfile"]
    if not isinstance(result,dict) or result.get("uuid")!=uuid or not isinstance(result.get("config"),dict):
        raise WarpError(tr("Unexpected Config Profile response or UUID mismatch"))
    return result

def inspect_profile(panel, uuid):
    """Read a Config Profile and print a secret-safe structural summary only."""
    profile = get_profile(panel, uuid)
    config = profile["config"]
    inbounds = config.get("inbounds", [])
    outbounds = config.get("outbounds", [])
    routing = config.get("routing", {})
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(inbounds, list) or not isinstance(outbounds, list) or not isinstance(rules, list):
        raise WarpError(tr("Config Profile contains an unexpected inbound/outbound/routing structure"))
    nodes = profile.get("nodes") or []
    heading(tr("Config Profile — read-only inspection"))
    print(tr("Name: {value}", value=profile.get("name", tr("unnamed"))))
    print(tr("UUID: {value}", value=profile["uuid"]))
    print(tr("Attached Nodes: {count}", count=len(nodes)))
    for node in nodes:
        print(f"  - {node.get('name', tr('unnamed'))} ({node.get('uuid', tr('unknown UUID'))})")
    print(tr("Inbounds: {count}", count=len(inbounds)))
    for item in inbounds:
        if isinstance(item, dict):
            print(f"  - {item.get('tag', tr('untagged'))} | {item.get('protocol', tr('unknown'))} | port {item.get('port', 'unknown')}")
    print(tr("Outbounds: {count}", count=len(outbounds)))
    for item in outbounds:
        if isinstance(item, dict):
            print(f"  - {item.get('tag', tr('untagged'))} | {item.get('protocol', tr('unknown'))}")
    print(tr("Routing rules: {count}", count=len(rules)))
    safe_rule_fields = ("type", "inboundTag", "domain", "ip", "port", "network", "protocol", "outboundTag")
    for index, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            print(f"  {index}. [{tr('non-object rule')}]")
            continue
        parts = []
        for key in safe_rule_fields:
            value = rule.get(key)
            if value is None:
                continue
            if isinstance(value, list):
                rendered = ", ".join(str(item) for item in value)
            else:
                rendered = str(value)
            if len(rendered) > 180:
                rendered = rendered[:177] + "..."
            parts.append(f"{key}={rendered}")
        print(f"  {index}. " + ("; ".join(parts) if parts else f"[{tr('no standard match fields')}]"))
    print(tr("Secrets and raw config values were not displayed; no changes were made."))
    return profile

def backup_profile(profile,cfg):
    stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path=paths(cfg)["backup"]/str(profile["uuid"])/f"profile-{stamp}.json"
    save_json(path,profile); status("info", f"Profile backup: {path}")

def confirm_single_node_scope(profile):
    nodes=profile.get("nodes") or []
    if len(nodes)!=1:
        raise WarpError(tr("WARP profile changes require exactly one attached Node; found {count}. Split shared profiles before proceeding.", count=len(nodes)))
    node=nodes[0]
    node_name=node.get("name") or node.get("uuid") or "unnamed Node"
    node_uuid=node.get("uuid","unknown UUID")
    print(tr("Selected Config Profile: {name} ({uuid})", name=profile.get("name"), uuid=profile.get("uuid")))
    print(tr("Attached Node: {name} ({uuid})", name=node_name, uuid=node_uuid))
    print(tr("The manager cannot independently prove this Node is the VPS where it is running."))
    if input(tr("Confirm this is the local VPS Node. Type LOCAL: ")).strip()!="LOCAL":
        raise WarpError(tr("Local Node confirmation failed; no profile changes were made."))

def _profile_transaction_paths(cfg, profile_uuid):
    value = str(profile_uuid)
    if not value or len(value) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise WarpError(tr("Invalid Config Profile transaction identity"))
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    directory = paths(cfg)["transactions"]
    return directory / (digest + ".json"), directory / (digest + ".lock")


@contextmanager
def profile_transaction_lock(cfg, profile_uuid):
    journal_path, lock_path = _profile_transaction_paths(cfg, profile_uuid)
    directory = journal_path.parent
    if directory.is_symlink():
        raise WarpError(tr("Unsafe WARP transaction directory; refusing profile changes"))
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if directory.is_symlink() or not directory.is_dir():
        raise WarpError(tr("Unsafe WARP transaction directory; refusing profile changes"))
    os.chmod(directory, 0o700)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise WarpError(tr("Unsafe WARP transaction lock; refusing profile changes"))
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _remove_profile_transaction(path):
    if path.is_symlink():
        raise WarpError(tr("Unsafe WARP transaction journal; refusing to remove it"))
    try:
        path.unlink()
    except FileNotFoundError:
        return
    directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


@contextmanager
def _managed_state_lock(cfg):
    state_dir = paths(cfg)["state"]
    if state_dir.is_symlink():
        raise WarpError(tr("Unsafe WARP state directory; refusing managed-state changes"))
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if state_dir.is_symlink() or not state_dir.is_dir():
        raise WarpError(tr("Unsafe WARP state directory; refusing managed-state changes"))
    os.chmod(state_dir, 0o700)
    lock_path = state_dir / "managed-profiles.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise WarpError(tr("Unsafe managed-state lock; refusing profile changes"))
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _persist_managed_record(cfg, profile_uuid, present, record):
    managed_path = paths(cfg)["managed"]
    with _managed_state_lock(cfg):
        if managed_path.is_symlink():
            raise WarpError(tr("Unsafe managed WARP state file; transaction remains pending"))
        managed = read_json(managed_path, {})
        if not isinstance(managed, dict):
            raise WarpError(tr("Managed WARP profile state is malformed; transaction remains pending"))
        if present:
            if not isinstance(record, dict):
                raise WarpError(tr("Managed WARP transaction record is malformed; transaction remains pending"))
            managed[profile_uuid] = record
        else:
            managed.pop(profile_uuid, None)
        if not managed:
            try:
                managed_path.unlink()
            except FileNotFoundError:
                pass
            else:
                directory_fd = os.open(managed_path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            return
        save_json(managed_path, managed)


def _recover_profile_transaction_locked(panel, profile_uuid, cfg):
    journal_path, _ = _profile_transaction_paths(cfg, profile_uuid)
    if journal_path.is_symlink():
        raise WarpError(tr("Unsafe WARP transaction journal; refusing profile recovery"))
    try:
        journal_info = journal_path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(journal_info.st_mode) or journal_info.st_nlink != 1:
        raise WarpError(tr("Unsafe WARP transaction journal; refusing profile recovery"))
    journal = read_json(journal_path, None)
    required = {
        "schemaVersion", "profileUuid", "operation", "phase",
        "beforeConfig", "afterConfig", "managedBeforePresent",
        "managedBeforeRecord", "managedAfterPresent", "managedAfterRecord",
    }
    if (not isinstance(journal, dict) or set(journal) != required
            or journal.get("schemaVersion") != 1
            or journal.get("profileUuid") != profile_uuid
            or journal.get("operation") not in ("enable", "disable")
            or journal.get("phase") not in ("PREPARED", "PANEL_CONFIRMED")
            or not isinstance(journal.get("beforeConfig"), dict)
            or not isinstance(journal.get("afterConfig"), dict)
            or not isinstance(journal.get("managedBeforePresent"), bool)
            or not isinstance(journal.get("managedAfterPresent"), bool)):
        raise WarpError(tr("WARP transaction journal is malformed; manual review is required"))
    if journal["managedBeforePresent"] and not isinstance(journal["managedBeforeRecord"], dict):
        raise WarpError(tr("WARP transaction journal is malformed; manual review is required"))
    if journal["managedAfterPresent"] and not isinstance(journal["managedAfterRecord"], dict):
        raise WarpError(tr("WARP transaction journal is malformed; manual review is required"))

    live = get_profile(panel, profile_uuid)
    live_config = live.get("config")
    if not isinstance(live_config, dict):
        raise WarpError(tr("Unexpected Config Profile response"))
    if live_config == journal["afterConfig"]:
        _persist_managed_record(
            cfg, profile_uuid, journal["managedAfterPresent"], journal["managedAfterRecord"]
        )
        _remove_profile_transaction(journal_path)
        return "COMMITTED"
    if live_config == journal["beforeConfig"]:
        _persist_managed_record(
            cfg, profile_uuid, journal["managedBeforePresent"], journal["managedBeforeRecord"]
        )
        _remove_profile_transaction(journal_path)
        return "ABORTED"
    raise WarpError(tr("WARP transaction is ambiguous: Panel config differs from both journal snapshots; no PATCH was sent and the journal was preserved"))


def recover_profile_transaction(panel, profile_uuid, cfg):
    with profile_transaction_lock(cfg, profile_uuid):
        return _recover_profile_transaction_locked(panel, profile_uuid, cfg)


def recover_pending_profile_transactions(panel, cfg):
    directory = paths(cfg)["transactions"]
    if directory.is_symlink():
        raise WarpError(tr("Unsafe WARP transaction directory; refusing profile recovery"))
    if not directory.exists():
        return []
    if not directory.is_dir():
        raise WarpError(tr("Unsafe WARP transaction directory; refusing profile recovery"))
    recovered = []
    for journal_path in sorted(directory.glob("*.json")):
        if not re.fullmatch(r"[0-9a-f]{64}\.json", journal_path.name):
            raise WarpError(tr("Unexpected file in WARP transaction directory; manual review is required"))
        if journal_path.is_symlink():
            raise WarpError(tr("Unsafe WARP transaction journal; refusing profile recovery"))
        journal = read_json(journal_path, None)
        if not isinstance(journal, dict) or not isinstance(journal.get("profileUuid"), str):
            raise WarpError(tr("WARP transaction journal is malformed; manual review is required"))
        profile_uuid = journal["profileUuid"]
        expected_path, _ = _profile_transaction_paths(cfg, profile_uuid)
        if expected_path != journal_path:
            raise WarpError(tr("WARP transaction journal identity does not match its filename"))
        with profile_transaction_lock(cfg, profile_uuid):
            result = _recover_profile_transaction_locked(panel, profile_uuid, cfg)
        recovered.append((profile_uuid, result))
    return recovered


def patch_profile(panel, profile, config, cfg, managed_before, managed_after, operation):
    profile_uuid = profile.get("uuid")
    journal_path, _ = _profile_transaction_paths(cfg, profile_uuid)
    if journal_path.exists() or journal_path.is_symlink():
        raise WarpError(tr("A pending WARP profile transaction must be reconciled before another change"))
    # The snapshot predates an interactive prompt. Panel has no compare-and-swap,
    # so this narrows the lost-update window but cannot close it.
    if get_profile(panel, profile_uuid).get("config") != profile["config"]:
        raise WarpError(tr("Config Profile changed in Panel since it was read; no PATCH was sent. Review the profile and retry"))
    backup_profile(profile, cfg)
    journal = {
        "schemaVersion": 1,
        "profileUuid": profile_uuid,
        "operation": operation,
        "phase": "PREPARED",
        "beforeConfig": profile["config"],
        "afterConfig": config,
        "managedBeforePresent": isinstance(managed_before, dict),
        "managedBeforeRecord": managed_before,
        "managedAfterPresent": isinstance(managed_after, dict),
        "managedAfterRecord": managed_after,
    }
    save_json(journal_path, journal)

    patch_error = None
    try:
        panel_call(panel, "PATCH", "/api/config-profiles", {"uuid": profile_uuid, "config": config})
    except Exception as exc:
        # A failed HTTP response does not prove that the server left the profile
        # unchanged; reconcile using GET rather than issuing a blind rollback.
        patch_error = exc

    check = None
    read_error = None
    for _attempt in range(2):
        try:
            check = get_profile(panel, profile_uuid)
            break
        except Exception as exc:
            read_error = exc
    if check is None:
        raise WarpError(tr("Panel read-back is unavailable; the durable WARP transaction journal was preserved for later reconciliation")) from read_error

    actual = check.get("config")
    if actual == config:
        journal["phase"] = "PANEL_CONFIRMED"
        save_json(journal_path, journal)
        try:
            _persist_managed_record(
                cfg, profile_uuid, journal["managedAfterPresent"], journal["managedAfterRecord"]
            )
        except Exception as exc:
            raise WarpError(tr("Panel config is confirmed, but local managed state was not committed; the transaction journal was preserved")) from exc
        _remove_profile_transaction(journal_path)
        if patch_error is not None:
            status("warn", tr("PATCH response failed, but read-back confirms the requested Config Profile; local ownership state was reconciled"))
        return

    if actual == profile["config"]:
        try:
            _persist_managed_record(
                cfg, profile_uuid, journal["managedBeforePresent"], journal["managedBeforeRecord"]
            )
            _remove_profile_transaction(journal_path)
        except Exception as exc:
            raise WarpError(tr("Panel kept the original config, but local transaction cleanup is pending")) from exc
        if patch_error is not None:
            raise WarpError(tr("Panel PATCH failed and read-back confirms the original config; no remote change was committed")) from patch_error
        raise WarpError(tr("Panel did not apply the requested Config Profile; original config remains active"))

    raise WarpError(tr("Panel config differs from both transaction snapshots; journal preserved and no compensating PATCH was sent"))


def _update_profile_locked(panel, uuid, creds, cfg, mode, domains=None):
    require_xray(cfg)
    _recover_profile_transaction_locked(panel, uuid, cfg)
    p = paths(cfg)
    managed = read_json(p["managed"], {})
    if not isinstance(managed, dict):
        raise WarpError(tr("Managed WARP profile state is malformed"))
    profile = get_profile(panel, uuid)
    config = json.loads(json.dumps(profile["config"]))
    record = managed.get(uuid)
    if record is not None and not isinstance(record, dict):
        raise WarpError(tr("Managed WARP profile record is malformed"))
    tag = cfg["WARP_MASQUE_TAG"]
    outbounds = config.setdefault("outbounds", [])
    if not isinstance(outbounds, list):
        raise WarpError(tr("Profile outbounds is not an array"))
    found = [item for item in outbounds if isinstance(item, dict) and item.get("tag") == tag]
    outbound = build_outbound(creds, cfg)
    if found:
        if len(found) != 1 or not record or found[0] != record.get("outbound"):
            raise WarpError(tr("Outbound tag {tag} already exists or was edited outside this manager", tag=tag))
        outbounds[outbounds.index(found[0])] = outbound
    else:
        if record:
            raise WarpError(tr("Managed outbound disappeared; inspect profile before continuing"))
        outbounds.append(outbound)
    routing = config.setdefault("routing", {})
    if not isinstance(routing, dict):
        raise WarpError(tr("Profile routing is not an object"))
    rules = routing.setdefault("rules", [])
    if not isinstance(rules, list):
        raise WarpError(tr("Profile routing.rules is not an array"))
    old = record.get("rule") if record else None
    if old is not None:
        if old not in rules:
            raise WarpError(tr("Managed route rule was changed manually"))
        rules.remove(old)
    rule = build_rule(mode, tag, domains)
    if rule is not None:
        insert_before_fallback(rules, rule)
    if any(isinstance(item, dict) and item.get("outboundTag") == tag and item != rule for item in rules):
        raise WarpError(tr("Other routing rules reference the WARP tag; resolve them manually"))
    confirm_single_node_scope(profile)
    new_record = {
        "profileName": profile.get("name", ""),
        "outbound": outbound,
        "rule": rule,
        "transport": cfg["WARP_MASQUE_TRANSPORT"],
        "routeMode": mode,
        "domains": domains or [],
    }
    patch_profile(panel, profile, config, cfg, record, new_record, "enable")
    print(tr("WARP MASQUE updated in Config Profile {name}; verify Node rollout in Panel.", name=profile.get("name")))


def update_profile(panel, uuid, creds, cfg, mode, domains=None):
    with profile_transaction_lock(cfg, uuid):
        return _update_profile_locked(panel, uuid, creds, cfg, mode, domains)


def _disable_profile_locked(panel, uuid, cfg):
    _recover_profile_transaction_locked(panel, uuid, cfg)
    paths_cfg = paths(cfg)
    managed = read_json(paths_cfg["managed"], {})
    if not isinstance(managed, dict):
        raise WarpError(tr("Managed WARP profile state is malformed"))
    record = managed.get(uuid)
    if not isinstance(record, dict):
        raise WarpError(tr("Profile is not managed by this tool"))
    profile = get_profile(panel, uuid)
    confirm_single_node_scope(profile)
    config = json.loads(json.dumps(profile["config"]))
    tag = cfg["WARP_MASQUE_TAG"]
    outbounds = config.get("outbounds", [])
    if not isinstance(outbounds, list):
        raise WarpError(tr("Profile outbounds is not an array"))
    found = [item for item in outbounds if isinstance(item, dict) and item.get("tag") == tag]
    if len(found) != 1 or found[0] != record.get("outbound"):
        raise WarpError(tr("Managed outbound missing/modified; refusing cleanup"))
    outbounds.remove(found[0])
    routing = config.get("routing", {})
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(rules, list):
        raise WarpError(tr("Profile routing.rules is not an array"))
    old = record.get("rule")
    if old is not None:
        if old not in rules:
            raise WarpError(tr("Managed routing rule missing/modified; refusing cleanup"))
        rules.remove(old)
    if any(isinstance(item, dict) and item.get("outboundTag") == tag for item in rules):
        raise WarpError(tr("Other routing rules still reference WARP; remove them manually first"))
    patch_profile(panel, profile, config, cfg, record, None, "disable")
    print(tr("WARP outbound removed. Registration credentials retained for later re-enable."))


def disable_profile(panel, uuid, cfg):
    with profile_transaction_lock(cfg, uuid):
        return _disable_profile_locked(panel, uuid, cfg)


def register_or_replace(cfg):
    p=paths(cfg); current=read_json(p["creds"],{})
    if current and input(tr("Create a NEW WARP device registration? Type REGISTER: ")).strip()!="REGISTER":
        print(tr("Registration unchanged.")); return
    creds=register(cfg)
    if current:
        stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        save_json(p["backup"]/"credentials"/f"credentials-{stamp}.json",current)
    save_json(p["creds"],creds)
    print(tr("WARP credentials saved securely (0600); private key was not displayed."))

def enable_flow(cfg):
    p=paths(cfg); creds=read_json(p["creds"],{})
    if not creds: register_or_replace(cfg); creds=read_json(p["creds"],{})
    if not creds: raise WarpError(tr("No WARP credentials available"))
    panel=get_panel(cfg); profile=select_profile(panel)
    recover_profile_transaction(panel, profile["uuid"], cfg)
    previous=read_json(p["managed"],{}).get(profile["uuid"],{})
    cfg["WARP_MASQUE_TRANSPORT"]=previous.get("transport",cfg["WARP_MASQUE_TRANSPORT"])
    print("\n" + tr("Routing policy: 0=outbound only (default), 1=unmatched traffic, 2=selected domains"))
    choice=input(tr("Select [0/1/2]: ")).strip() or "0"
    if choice=="0": mode,domains="none",[]
    elif choice=="1": mode,domains="all",[]
    elif choice=="2": mode,domains="domains",validate_domains(input(tr("Domains: ")))
    else: raise WarpError(tr("Invalid routing choice"))
    transport=input(tr("Transport h2/h3 [{transport}]: ", transport=cfg["WARP_MASQUE_TRANSPORT"])).strip().lower()
    if transport:
        if transport not in ("h2","h3"): raise WarpError(tr("Transport must be h2 or h3"))
        cfg["WARP_MASQUE_TRANSPORT"]=transport
    update_profile(panel,profile["uuid"],creds,cfg,mode,domains)

def managed_profile(panel,cfg):
    managed=read_json(paths(cfg)["managed"],{})
    rows=[(uuid,item) for uuid,item in managed.items()]
    if not rows: raise WarpError(tr("No managed WARP profiles"))
    section(tr("Managed WARP profiles"))
    for i,(uuid,item) in enumerate(rows,1): print(f"  {i}. {item.get('profileName')} | {uuid} | {item.get('transport')} | {item.get('routeMode')}")
    value=input(tr("Select [{first}-{last}]: ", first=1, last=len(rows))).strip()
    if not value.isdigit() or not 1<=int(value)<=len(rows): raise WarpError(tr("Invalid selection"))
    return rows[int(value)-1][0]

def managed_profile_state(panel, uuid, cfg):
    """Return ACTIVE only while the live Config Profile still matches our saved WARP ownership record."""
    managed = read_json(paths(cfg)["managed"], {})
    record = managed.get(uuid)
    if not isinstance(record, dict):
        raise WarpError(tr("Profile is not managed by this tool"))
    profile = get_profile(panel, uuid)
    config = profile.get("config") if isinstance(profile, dict) else None
    if not isinstance(config, dict):
        raise WarpError(tr("Unexpected Config Profile response"))
    tag = cfg["WARP_MASQUE_TAG"]
    outbounds = config.get("outbounds", [])
    routing = config.get("routing", {})
    rules = routing.get("rules", []) if isinstance(routing, dict) else []
    if not isinstance(outbounds, list) or not isinstance(rules, list):
        return "DRIFT", profile
    found = [item for item in outbounds if isinstance(item, dict) and item.get("tag") == tag]
    expected_rule = record.get("rule")
    references = [
        item for item in rules
        if isinstance(item, dict) and item.get("outboundTag") == tag
    ]
    outbound_ok = len(found) == 1 and found[0] == record.get("outbound")
    if expected_rule is None:
        rule_ok = not references
    else:
        rule_ok = expected_rule in rules and references == [expected_rule]
    return ("ACTIVE" if outbound_ok and rule_ok else "DRIFT"), profile


def manage_active_warp_profiles(cfg):
    """Manage a selected WARP profile; destructive actions stay inside this profile-specific submenu."""
    panel = get_panel(cfg)
    recover_pending_profile_transactions(panel, cfg)
    uuid = managed_profile(panel, cfg)
    managed = read_json(paths(cfg)["managed"], {})
    record = managed.get(uuid) or {}
    while True:
        state, profile = managed_profile_state(panel, uuid, cfg)
        heading(tr("Managed WARP profiles"))
        print(tr("WARP profile: {name}", name=profile.get("name") or record.get("profileName") or uuid))
        state_label = tr("Enabled") if state == "ACTIVE" else tr("Changed outside this manager")
        print(tr("State: {state}", state=state_label))
        if state == "ACTIVE":
            menu_option(1, tr("Change routing policy"))
            menu_option(2, tr("Switch transport (HTTP/2 / HTTP/3)"))
            menu_option(3, tr("Disable WARP in Config Profile"), "1;31")
            menu_option(4, tr("Inspect selected Config Profile"), "1;36")
        else:
            menu_option(1, tr("Inspect selected Config Profile"), "1;36")
        menu_option(0, tr("Back"))
        choice = menu_prompt(tr("Select: ")).strip()
        if choice == "0":
            return
        if state != "ACTIVE":
            if choice == "1":
                inspect_profile(panel, uuid)
            else:
                print(tr("Unknown selection."))
            continue
        if choice == "4":
            inspect_profile(panel, uuid)
            continue
        if choice == "3":
            if input(tr("Remove WARP outbound and managed route? Type DISABLE: ")).strip() == "DISABLE":
                disable_profile(panel, uuid, cfg)
                return
            print(tr("Cancelled."))
            continue
        if choice not in ("1", "2"):
            print(tr("Unknown selection."))
            continue
        creds = read_json(paths(cfg)["creds"], {})
        current = read_json(paths(cfg)["managed"], {}).get(uuid, {})
        mode, domains = current.get("routeMode", "none"), current.get("domains", [])
        cfg["WARP_MASQUE_TRANSPORT"] = current.get("transport", "h2")
        if choice == "1":
            pick = input(tr("Routing: 0=outbound only, 1=unmatched traffic, 2=selected domains: ")).strip()
            if pick == "0":
                mode, domains = "none", []
            elif pick == "1":
                mode, domains = "all", []
            elif pick == "2":
                mode, domains = "domains", validate_domains(input(tr("Domains: ")))
            else:
                raise WarpError(tr("Invalid routing choice"))
        else:
            pick = input(tr("Transport h2/h3 [{value}]: ", value=current.get("transport", "h2"))).strip().lower()
            if pick and pick not in ("h2", "h3"):
                raise WarpError(tr("Transport must be h2 or h3"))
            if pick:
                cfg["WARP_MASQUE_TRANSPORT"] = pick
        update_profile(panel, uuid, creds, cfg, mode, domains)


def probe(cfg):
    creds=read_json(paths(cfg)["creds"],{})
    if not creds: raise WarpError(tr("No WARP registration"))
    host,port=creds["endpoint"],int(cfg["WARP_MASQUE_ENDPOINT_PORT"])
    if cfg["WARP_MASQUE_TRANSPORT"]=="h3":
        infos=socket.getaddrinfo(host,port,type=socket.SOCK_DGRAM)
        last_error=None
        for family,socktype,proto,_,sockaddr in infos:
            try:
                with socket.socket(family,socktype,proto) as sock:
                    sock.settimeout(3)
                    sock.sendto(b"",sockaddr)
                print(tr("UDP datagram sent; this is only a reachability hint, not a QUIC/MASQUE handshake test."))
                return
            except OSError as exc:
                last_error=exc
        raise WarpError(tr("UDP endpoint probe failed: {error}", error=last_error))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); context.check_hostname=False
    context.verify_mode=ssl.CERT_NONE; context.set_alpn_protocols(["h2"])
    with socket.create_connection((host,port),timeout=7) as raw:
        with context.wrap_socket(raw,server_hostname=cfg["WARP_MASQUE_SERVER_NAME"]) as tls:
            if tls.selected_alpn_protocol()!="h2": raise WarpError(tr("Endpoint did not negotiate h2"))
            cert_pem=ssl.DER_cert_to_PEM_cert(tls.getpeercert(binary_form=True))
    openssl=shutil.which("openssl")
    if not openssl: raise WarpError(tr("OpenSSL is required to verify the MASQUE endpoint certificate pin"))
    with tempfile.TemporaryDirectory(prefix="warp-masque-probe-") as temp:
        cert_file=Path(temp)/"peer.pem"; cert_file.write_text(cert_pem)
        peer_pem=subprocess.check_output([openssl,"x509","-in",str(cert_file),"-pubkey","-noout"])
        peer_der=subprocess.check_output([openssl,"pkey","-pubin","-outform","DER"],input=peer_pem)
    expected=creds["publicKey"]
    if "BEGIN PUBLIC KEY" in expected:
        encoded="".join(line for line in expected.splitlines() if not line.startswith("-----"))
        expected_der=base64.b64decode(encoded)
    else:
        expected_der=base64.b64decode(expected)
    if peer_der!=expected_der: raise WarpError(tr("MASQUE endpoint public-key pin does not match the registered device"))
    print(tr("TLS + ALPN h2 and MASQUE endpoint public-key pin verified; WARP egress is not yet verified."))

def menu(cfg):
    while True:
        try:
            p = paths(cfg)
            creds = read_json(p["creds"], {})
            managed = read_json(p["managed"], {})
            has_managed_profiles = bool(managed)
            heading(tr("Cloudflare WARP / MASQUE manager"))
            menu_option(1, tr("Configure Remnawave API"))
            registration_action = "Replace WARP device registration" if creds else "Register WARP device"
            menu_option(2, tr(registration_action))
            menu_option(3, tr("Add WARP to Config Profile"))
            if has_managed_profiles:
                menu_option(4, tr("Manage active WARP profiles"))
            status_choice = 5 if has_managed_profiles else 4
            inspect_choice = status_choice + 1
            menu_option(status_choice, tr("Status / endpoint probe"), "1;32")
            menu_option(inspect_choice, tr("Inspect Config Profile (read-only)"), "1;36")
            menu_option(0, tr("Back"))
            choice = menu_prompt(tr("Select: ")).strip()
            if choice == "0":
                return
            if choice == "1":
                configure_panel(cfg)
            elif choice == "2":
                register_or_replace(cfg)
            elif choice == "3":
                enable_flow(cfg)
            elif has_managed_profiles and choice == "4":
                manage_active_warp_profiles(cfg)
            elif choice == str(status_choice):
                creds = read_json(p["creds"], {})
                managed = read_json(p["managed"], {})
                registration = color("1;32", tr("present")) if creds else color("1;33", tr("not registered"))
                print(tr("Registration: {state}", state=registration))
                print(tr("Managed Config Profiles: {count}", count=color("1;36", str(len(managed)))))
                if creds:
                    print(tr("Endpoint: {endpoint}:{port}; addresses: {addresses}",
                             endpoint=creds.get("endpoint"), port=cfg["WARP_MASQUE_ENDPOINT_PORT"],
                             addresses=", ".join(creds.get("address", []))))
                    probe(cfg)
            elif choice == str(inspect_choice):
                panel = get_panel(cfg)
                profile = select_profile(panel)
                inspect_profile(panel, profile["uuid"])
            else:
                print(tr("Unknown selection."))
        except (WarpError, OSError, ValueError, KeyError) as exc:
            print(f"{tr('ERROR')}: {exc}", file=sys.stderr)


def parse_yes_no(answer: str) -> bool | None:
    """Return True for yes, False for no/Enter, or None for invalid input."""
    normalized = answer.strip().casefold()
    if normalized in ("", "n", "no"):
        return False
    if normalized in ("y", "yes"):
        return True
    return None


def initial(cfg):
    if not sys.stdin.isatty():
        print(tr("Non-interactive run: WARP MASQUE remains disabled by default.")); return 10
    while True:
        try:
            answer = input(tr("Configure optional Cloudflare WARP via Xray MASQUE now? [y/N] "))
        except (UnicodeDecodeError, EOFError):
            print(tr("Could not decode terminal input; WARP/MASQUE was safely skipped. Configure later with ./manage.sh."))
            return 10
        decision = parse_yes_no(answer)
        if decision is False:
            print(tr("Skipped; configure later with ./manage.sh.")); return 10
        if decision is True:
            enable_flow(cfg)
            return 0
        print(tr("Please answer y/yes or n/no."))

def main():
    cfg=load_settings(); command=sys.argv[1] if len(sys.argv)>1 else "menu"
    if command=="menu": menu(cfg)
    elif command=="initial": sys.exit(initial(cfg) or 0)
    elif command=="status":
        p=paths(cfg); print(tr("Registration: present" if read_json(p["creds"], {}) else "Registration: not registered"))
        print(tr("Managed profiles: {count}", count=len(read_json(p["managed"], {}))))
    else: raise WarpError(tr("Usage: warp_masque.py [menu|initial|status]"))

def cli() -> int:
    try:
        main()
    except KeyboardInterrupt:
        print("\n" + color("1;33", tr("Cancelled by Ctrl+C. Returning to the shell.")))
        return 130
    except (WarpError,OSError,ValueError,KeyError) as exc:
        print(f"{tr('ERROR')}: {exc}",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(cli())
