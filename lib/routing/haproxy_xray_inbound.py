#!/usr/bin/env python3
"""Manage the dedicated loopback Xray inbound used by HAProxy PROXY routing.

The manager patches only the selected Remnawave Config Profile. It never edits
Node-generated Xray files, activates an inbound on a Node/Squad, changes Hosts,
or touches HAProxy/firewall services. The public source inbound remains intact.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import Any, Callable
import uuid as uuidlib

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "lib") not in sys.path:
    sys.path.insert(0, str(ROOT / "lib"))

import durable_fs
import remnawave_api

PROFILE_LIST_PATH = "/api/config-profiles"
PROFILE_PATCH_PATH = "/api/config-profiles"
PROFILE_BY_UUID_PATH = "/api/config-profiles/"
DEFAULT_STATE_FILE = (
    remnawave_api.DEFAULT_STATE_DIR / "remnawave" / "haproxy-xray-inbound.json"
)
DEFAULT_BACKUP_DIR = (
    remnawave_api.DEFAULT_STATE_DIR / "remnawave" / "config-profile-backups"
)
DEFAULT_SOURCE_TAG = "Steal"
DEFAULT_TARGET_TAG = "Steal-Haproxy"
DEFAULT_LOOPBACK_HOST = "127.0.0.1"
DEFAULT_LOOPBACK_PORT = 1443
DEFAULT_PUBLIC_PORT = 443
DEFAULT_CONTAINER = "remnanode"
DEFAULT_XRAY_BINARY = "/usr/local/bin/xray"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class InboundError(RuntimeError):
    """Unsafe Panel, Xray, backup or lifecycle state."""


def _operator_text(english: str, russian: str) -> str:
    """Localize operator-facing CLI text while preserving technical identifiers."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


# ANSI colors are used only for interactive terminal output. JSON output and
# redirected logs stay plain; NO_COLOR always takes precedence.
_COLOR_CODES = {
    "heading": "1;36",
    "label": "1;36",
    "value": "1;32",
    "number": "1;33",
    "success": "1;32",
    "warning": "1;33",
    "error": "1;31",
    "muted": "2",
    "prompt": "1;36",
}


def _paint(value: str, tone: str = "info", *, stream=None) -> str:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR") is not None or os.environ.get("TERM") == "dumb":
        return value
    force = os.environ.get("SD_FORCE_COLOR") == "1"
    try:
        enabled = force or bool(stream.isatty())
    except (AttributeError, OSError):
        enabled = force
    code = _COLOR_CODES.get(tone)
    escape = chr(27)
    return f"{escape}[{code}m{value}{escape}[0m" if enabled and code else value


def _print_field(label: str, value: str) -> None:
    print(f"{_paint(label, 'label')} {_paint(value, 'value')}")


def _state_label(state: str) -> tuple[str, str]:
    labels = {
        "ACTIVE": ("АКТИВЕН", "success"),
        "OFF": ("ВЫКЛЮЧЕН", "muted"),
        "NOT_CONFIGURED": ("НЕ НАСТРОЕН", "warning"),
        "PENDING": ("ТРЕБУЕТ ПРОВЕРКИ", "warning"),
        "DRIFTED": ("ОБНАРУЖЕНО ОТКЛОНЕНИЕ", "error"),
        "UNKNOWN": ("НЕИЗВЕСТНО", "error"),
    }
    return labels.get(state, (state, "muted"))



def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _api_call(panel: dict[str, Any], method: str, path: str,
              body: dict[str, Any] | None = None,
              api_call_fn: Callable | None = None) -> Any:
    return remnawave_api.dispatch_api_call(
        panel, method, path, body, api_call_fn=api_call_fn
    )


def _load_panel(api_state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE,
                api_call_fn: Callable | None = None) -> dict[str, Any]:
    """Load the shared API credentials; lifecycle state is stored separately."""
    panel = remnawave_api.get_managed_config(
        api_state_file, consumers=("config-profiles",), api_call_fn=api_call_fn
    )
    if not isinstance(panel, dict) or not panel.get("token"):
        raise InboundError(
            "Общие учётные данные Remnawave API для Config Profile не настроены. "
            "Откройте «Управление сервером → API» и сначала настройте общий API-токен."
        )
    return panel


def _validate_uuid(value: str) -> str:
    if not isinstance(value, str) or not _UUID_RE.fullmatch(value):
        raise InboundError("Панель вернула некорректный UUID профиля конфигурации.")
    canonical = str(uuidlib.UUID(value))
    if canonical != value.lower():
        raise InboundError("Панель вернула UUID профиля конфигурации в неподдерживаемом формате.")
    return canonical


def list_profiles(panel: dict[str, Any], api_call_fn: Callable | None = None) -> list[dict[str, str]]:
    response = _api_call(panel, "GET", PROFILE_LIST_PATH, api_call_fn=api_call_fn)
    items = response.get("configProfiles") if isinstance(response, dict) else None
    if not isinstance(items, list):
        raise InboundError("Панель вернула список профилей в неожиданном формате: отсутствует response.configProfiles.")
    result: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name, raw_uuid = item.get("name"), item.get("uuid")
        if isinstance(name, str) and name.strip() and isinstance(raw_uuid, str):
            result.append({"name": name.strip(), "uuid": _validate_uuid(raw_uuid)})
    return result


def get_profile(panel: dict[str, Any], profile_uuid: str, profile_name: str,
                api_call_fn: Callable | None = None) -> dict[str, Any]:
    profile_uuid = _validate_uuid(profile_uuid)
    result = _api_call(
        panel, "GET", PROFILE_BY_UUID_PATH + profile_uuid, api_call_fn=api_call_fn
    )
    if not isinstance(result, dict):
        raise InboundError("Панель вернула некорректный объект профиля конфигурации.")
    if result.get("uuid") != profile_uuid or result.get("name") != profile_name:
        raise InboundError("UUID или имя профиля конфигурации изменились после получения списка.")
    if not isinstance(result.get("config"), dict):
        raise InboundError("В профиле конфигурации отсутствует объект конфигурации Xray.")
    return result


def discover_profile(panel: dict[str, Any], profile_name: str,
                     api_call_fn: Callable | None = None) -> tuple[str, str]:
    matches = [item for item in list_profiles(panel, api_call_fn) if item["name"] == profile_name]
    if len(matches) != 1:
        raise InboundError(
            f"Профиль конфигурации {profile_name!r} найден в списке {len(matches)} раз(а); ожидалось ровно одно совпадение."
        )
    return matches[0]["uuid"], matches[0]["name"]


def select_profile(panel: dict[str, Any], profile_uuid: str | None = None,
                   input_fn: Callable[[str], str] = input,
                   api_call_fn: Callable | None = None) -> tuple[str, str]:
    profiles = list_profiles(panel, api_call_fn)
    if profile_uuid:
        selected = [item for item in profiles if item["uuid"] == _validate_uuid(profile_uuid)]
        if len(selected) != 1:
            raise InboundError("Указанный UUID профиля конфигурации отсутствует в актуальном списке панели.")
        return selected[0]["uuid"], selected[0]["name"]
    if not profiles:
        raise InboundError("Панель не вернула ни одного профиля конфигурации.")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Выберите профиль в интерактивном терминале или передайте его UUID через --profile-uuid.")
    print(_operator_text("CONFIG PROFILES", "ПРОФИЛИ КОНФИГУРАЦИИ"))
    for index, item in enumerate(profiles, 1):
        print(f"  {index}. {item['name']}")
    raw = input_fn(_operator_text("Select profile number: ", "Номер Config Profile: ")).strip()
    if not raw.isdigit() or not 1 <= int(raw) <= len(profiles):
        raise InboundError("Некорректный номер профиля конфигурации.")
    item = profiles[int(raw) - 1]
    return item["uuid"], item["name"]


def _inbounds(config: dict[str, Any]) -> list[dict[str, Any]]:
    items = config.get("inbounds")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise InboundError("Поле config.inbounds в профиле должно быть массивом объектов.")
    return items


def _one_by_tag(inbounds: list[dict[str, Any]], tag: str) -> dict[str, Any]:
    matches = [item for item in inbounds if item.get("tag") == tag]
    if len(matches) != 1:
        raise InboundError(f"Inbound с тегом {tag!r} найден {len(matches)} раз(а); ожидалось ровно одно совпадение.")
    return matches[0]


def _validate_source(source: dict[str, Any], source_tag: str, public_port: int) -> None:
    if source.get("tag") != source_tag:
        raise InboundError("Тег исходного inbound изменился во время проверки.")
    if source.get("port") != public_port:
        raise InboundError(f"Исходный inbound {source_tag!r} должен использовать публичный порт {public_port}.")
    protocol = source.get("protocol")
    if protocol != "vless":
        raise InboundError("Исходный inbound должен использовать протокол VLESS.")
    stream = source.get("streamSettings")
    if not isinstance(stream, dict):
        raise InboundError("В исходном inbound отсутствует объект streamSettings.")
    if stream.get("network") not in ("tcp", "raw"):
        raise InboundError("Исходный inbound должен работать по TCP (network=tcp/raw).")
    if stream.get("security") != "reality":
        raise InboundError("Для исходного inbound должна быть настроена защита REALITY.")
    reality = stream.get("realitySettings")
    if not isinstance(reality, dict):
        raise InboundError("В исходном inbound отсутствуют настройки REALITY.")
    if not isinstance(reality.get("privateKey"), str) or not reality["privateKey"].strip():
        raise InboundError("В исходном inbound отсутствует REALITY privateKey.")
    if not isinstance(reality.get("serverNames"), list) or not reality["serverNames"]:
        raise InboundError("В исходном inbound отсутствует список REALITY serverNames.")
    if not isinstance(reality.get("shortIds"), list) or not reality["shortIds"]:
        raise InboundError("В исходном inbound отсутствует список REALITY shortIds.")
    sockopt = stream.get("sockopt")
    if isinstance(sockopt, dict) and sockopt.get("acceptProxyProtocol") is True:
        raise InboundError("Публичный исходный inbound уже принимает PROXY protocol. Копирование такого состояния запрещено.")


def build_candidate(config: dict[str, Any], *, source_tag: str = DEFAULT_SOURCE_TAG,
                    target_tag: str = DEFAULT_TARGET_TAG,
                    loopback_host: str = DEFAULT_LOOPBACK_HOST,
                    loopback_port: int = DEFAULT_LOOPBACK_PORT,
                    public_port: int = DEFAULT_PUBLIC_PORT) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Clone the public VLESS/REALITY inbound without changing client credentials."""
    if loopback_host != "127.0.0.1":
        raise InboundError("Выделенный inbound Xray должен прослушивать только 127.0.0.1.")
    if not (1024 <= loopback_port <= 65535) or loopback_port == public_port:
        raise InboundError("Порт loopback-inbound Xray должен быть допустимым непубличным TCP-портом.")
    original = copy.deepcopy(config)
    candidate = copy.deepcopy(config)
    inbounds = _inbounds(candidate)
    source = _one_by_tag(inbounds, source_tag)
    _validate_source(source, source_tag, public_port)

    target_matches = [item for item in inbounds if item.get("tag") == target_tag]
    port_matches = [item for item in inbounds if item.get("port") == loopback_port]
    if len(target_matches) > 1:
        raise InboundError(f"Тег целевого inbound {target_tag!r} используется несколько раз.")
    if len(port_matches) > 1:
        raise InboundError(f"Loopback-порт {loopback_port} используется несколькими inbound.")

    expected = copy.deepcopy(source)
    expected["tag"] = target_tag
    expected["listen"] = loopback_host
    expected["port"] = loopback_port
    stream = expected["streamSettings"]
    sockopt = stream.get("sockopt")
    if sockopt is None:
        sockopt = {}
    if not isinstance(sockopt, dict):
        raise InboundError("Если задано streamSettings.sockopt исходного inbound, это поле должно быть объектом.")
    sockopt["acceptProxyProtocol"] = True
    stream["sockopt"] = sockopt

    if target_matches:
        if target_matches[0] != expected:
            raise InboundError(
                f"Inbound {target_tag!r} уже существует, но его параметры отличаются от ожидаемой конфигурации loopback/PROXY; "
                "требуется ручная проверка"
            )
        if len(port_matches) != 1 or port_matches[0] is not target_matches[0]:
            raise InboundError("Целевой тег не является единственным владельцем настроенного loopback-порта.")
        return original, candidate, False

    if port_matches:
        raise InboundError(
            f"TCP-порт {loopback_port} уже используется inbound {port_matches[0].get('tag')!r}."
        )
    inbounds.append(expected)
    if candidate["inbounds"][:-1] != original["inbounds"]:
        raise InboundError("Внутренняя ошибка: список исходных inbound изменился при подготовке конфигурации.")
    if _one_by_tag(_inbounds(original), source_tag) != _one_by_tag(_inbounds(candidate), source_tag):
        raise InboundError("Внутренняя ошибка: публичный исходный inbound был изменён.")
    return original, candidate, True


def validate_xray_config(config: dict[str, Any], *, container: str = DEFAULT_CONTAINER,
                         xray_binary: str = DEFAULT_XRAY_BINARY,
                         docker_binary: str = "docker",
                         runner: Callable = subprocess.run) -> None:
    payload = json.dumps(config, ensure_ascii=False, separators=(",", ":"))
    command = [docker_binary, "exec", "-i", container, xray_binary,
               "run", "-test", "-config=stdin:"]
    try:
        result = runner(command, input=payload, text=True, capture_output=True,
                        check=False, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InboundError(f"Не удалось проверить конфигурацию Xray в контейнере {container!r}: {exc}") from None
    if result.returncode != 0:
        detail = " ".join((result.stderr or result.stdout or "").split())
        detail = re.sub(r'(?i)(privateKey|password|token)\s*[:=]\s*[^\s,;]+', r'\1=[redacted]', detail)
        detail = re.sub(r'(?i)("privateKey"\s*:\s*")[^"]+', r'\1[redacted]', detail)
        raise InboundError(
            f"Xray отклонил полную подготовленную конфигурацию профиля (код {result.returncode}): {detail[:400]}"
        )


def _secure_directory(path: Path) -> None:
    for component in (path, *path.parents):
        if component.is_symlink():
            raise InboundError(f"В защищённом пути состояния обнаружена символическая ссылка: {component}")
    durable_fs.ensure_directory(path, 0o700)
    os.chmod(path, 0o700)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.geteuid():
        raise InboundError(f"Защищённый каталог состояния должен принадлежать текущему пользователю: {path}")


def _atomic_json(path: Path, document: dict[str, Any]) -> None:
    if path.is_symlink():
        raise InboundError(f"Отказ от перезаписи файла состояния, являющегося символической ссылкой: {path}")
    _secure_directory(path.parent)
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    durable_fs.replace_bytes(path, text.encode("utf-8"))


def _backup_error(path: Path, error: OSError) -> InboundError:
    return InboundError(_operator_text(
        f"Could not durably save the backup {path}; no PATCH was sent: {error}",
        f"Не удалось надёжно сохранить резервную копию {path}; PATCH не отправлялся: {error}",
    ))


def _mark_pending(path: Path, document: dict[str, Any]) -> None:
    """Record PENDING before the PATCH; take it back if it cannot be made durable."""
    try:
        previous = path.read_bytes() if path.is_file() else None
        try:
            _atomic_json(path, document)
        except OSError:
            # No PATCH follows, so the earlier record is still the truthful one.
            try:
                if previous is None:
                    path.unlink(missing_ok=True)
                    durable_fs.sync_directory(path.parent)
                else:
                    durable_fs.replace_bytes(path, previous)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise InboundError(_operator_text(
            f"Could not durably record the pending operation in {path}; no PATCH was sent. "
            f"Check the state file before retrying: {exc}",
            f"Не удалось надёжно записать незавершённую операцию в {path}; PATCH не отправлялся. "
            f"Перед повтором проверьте файл состояния: {exc}",
        )) from exc


def _record_outcome(path: Path, document: dict[str, Any], backup: Path) -> None:
    """Save the state that follows a verified PATCH."""
    try:
        _atomic_json(path, document)
    except OSError as exc:
        raise InboundError(_operator_text(
            f"The Panel profile was changed and verified, but {path} could not be saved durably. "
            f"Do not repeat the operation; check the status and the Panel. Backup: {backup}. Cause: {exc}",
            f"Профиль в панели изменён и проверен, но {path} не удалось надёжно сохранить. "
            f"Не повторяйте операцию; проверьте статус и панель. Копия: {backup}. Причина: {exc}",
        )) from exc


def read_state(path: str | Path = DEFAULT_STATE_FILE) -> dict[str, Any] | None:
    target = Path(path)
    if target.is_symlink():
        raise InboundError(f"Файл состояния inbound является символической ссылкой; операция запрещена: {target}")
    if not target.exists():
        return None
    info = target.stat()
    if (not target.is_file() or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise InboundError(
            f"Небезопасный файл состояния inbound {target}; требуется обычный файл текущего пользователя с правами 0600."
        )
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise InboundError(f"Не удалось прочитать файл состояния inbound: {target}") from None
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise InboundError("Файл состояния inbound имеет неподдерживаемую версию схемы.")
    return data


def write_backup(backup_dir: str | Path, *, operation: str, profile_uuid: str,
                 profile_name: str, before_config: dict[str, Any],
                 after_config: dict[str, Any]) -> Path:
    directory = Path(backup_dir)
    try:
        _secure_directory(directory)
    except OSError as exc:
        raise _backup_error(directory, exc) from exc
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = f"haproxy-xray-inbound-{operation}-{timestamp}"
    path = directory / f"{stem}.json"
    suffix = 1
    while path.exists() or path.is_symlink():
        path = directory / f"{stem}-{suffix}.json"
        suffix += 1
    document = {
        "schema_version": 1,
        "kind": "server-deployment-haproxy-xray-inbound",
        "operation": operation,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": {"uuid": profile_uuid, "name": profile_name},
        "before_config_sha256": sha256_json(before_config),
        "after_config_sha256": sha256_json(after_config),
        # Config Profile contains the REALITY private key; this backup is
        # deliberately root-only (0700 directory / 0600 file).
        "config": before_config,
    }
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    try:
        durable_fs.create_bytes(path, text.encode("utf-8"))
    except OSError as exc:
        raise _backup_error(path, exc) from exc
    return path


def _get_profile_config(panel: dict[str, Any], profile_uuid: str, profile_name: str,
                        api_call_fn: Callable | None = None) -> dict[str, Any]:
    return get_profile(panel, profile_uuid, profile_name, api_call_fn)["config"]


def _patch_transaction(panel: dict[str, Any], *, profile_uuid: str, profile_name: str,
                       before: dict[str, Any], after: dict[str, Any], backup_dir: str | Path,
                       operation: str, api_call_fn: Callable | None = None,
                       backup_path: Path | None = None,
                       before_patch: Callable[[], None] | None = None) -> Path:
    backup = backup_path or write_backup(
        backup_dir, operation=operation, profile_uuid=profile_uuid,
        profile_name=profile_name, before_config=before, after_config=after,
    )
    latest = _get_profile_config(panel, profile_uuid, profile_name, api_call_fn)
    if latest != before:
        raise InboundError(
            f"Профиль конфигурации изменился после предварительной проверки. Устаревший PATCH не отправлялся. Резервная копия: {backup}"
        )
    if before_patch is not None:
        before_patch()
    attempted = False
    try:
        attempted = True
        _api_call(panel, "PATCH", PROFILE_PATCH_PATH,
                  {"uuid": profile_uuid, "config": after}, api_call_fn)
        read_back = _get_profile_config(panel, profile_uuid, profile_name, api_call_fn)
        if read_back != after:
            raise InboundError("Данные профиля конфигурации после PATCH не совпали с отправленной конфигурацией.")
        return backup
    except Exception as original:
        # A timeout can happen after the Panel has committed. Re-read before
        # deciding whether the operation failed, succeeded or raced another edit.
        if not attempted:
            raise
        try:
            current = _get_profile_config(panel, profile_uuid, profile_name, api_call_fn)
        except Exception as read_error:
            raise InboundError(
                f"Результат PATCH не удалось однозначно определить; автоматический повтор или откат небезопасен. "
                f"Проверьте панель и при необходимости восстановите профиль из копии {backup}. Ошибка повторного чтения: {read_error}"
            ) from original
        if current == after:
            return backup
        if current == before:
            raise InboundError(
                f"В панели осталась исходная конфигурация профиля; изменение не применено. Резервная копия: {backup}. Cause: {original}"
            ) from original
        raise InboundError(
            f"Профиль конфигурации изменился параллельно после PATCH; откат не перезаписывал более новые данные. "
            f"Проверьте панель и используйте резервную копию {backup}. Cause: {original}"
        ) from original


def _require_confirmation(expected: str, prompt: str) -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Для изменения профиля конфигурации требуется интерактивный терминал.")
    print(prompt)
    answer = input(_operator_text(f"Type {expected} to continue: ", f"Введите {expected}, чтобы продолжить: ")).strip()
    if answer != expected:
        raise InboundError("Операция отменена; профиль конфигурации не изменён.")


def prepare(panel: dict[str, Any], *, profile_uuid: str, profile_name: str,
            source_tag: str = DEFAULT_SOURCE_TAG, target_tag: str = DEFAULT_TARGET_TAG,
            loopback_host: str = DEFAULT_LOOPBACK_HOST, loopback_port: int = DEFAULT_LOOPBACK_PORT,
            public_port: int = DEFAULT_PUBLIC_PORT,
            api_call_fn: Callable | None = None,
            xray_validator: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    profile = get_profile(panel, profile_uuid, profile_name, api_call_fn)
    before, after, changed = build_candidate(
        profile["config"], source_tag=source_tag, target_tag=target_tag,
        loopback_host=loopback_host, loopback_port=loopback_port, public_port=public_port,
    )
    # Validate the complete candidate even when an identical but untracked
    # inbound already exists. Preview must never imply validity based only on
    # local JSON construction; apply still refuses automatic adoption.
    if xray_validator:
        xray_validator(after)
    else:
        validate_xray_config(after)
    return {
        "profile_uuid": profile_uuid,
        "profile_name": profile_name,
        "before_config": before,
        "after_config": after,
        "changed": changed,
        "target_inbound": next(
            (item for item in after["inbounds"] if item.get("tag") == target_tag), None
        ),
    }


def _state_document(*, status: str, plan: dict[str, Any], target_tag: str,
                    loopback_host: str, loopback_port: int, source_tag: str,
                    backup: Path | None = None) -> dict[str, Any]:
    target = plan.get("target_inbound")
    return {
        "schema_version": 1,
        "status": status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "profile_uuid": plan["profile_uuid"],
        "profile_name": plan["profile_name"],
        "source_tag": source_tag,
        "target_tag": target_tag,
        "listen": loopback_host,
        "port": loopback_port,
        "inbound_sha256": sha256_json(target) if target else None,
        "backup_path": str(backup) if backup else None,
        "before_config_sha256": sha256_json(plan["before_config"]),
        "after_config_sha256": sha256_json(plan["after_config"]),
    }


def apply(panel: dict[str, Any], plan: dict[str, Any], *, state_file: str | Path = DEFAULT_STATE_FILE,
          backup_dir: str | Path = DEFAULT_BACKUP_DIR,
          source_tag: str = DEFAULT_SOURCE_TAG, target_tag: str = DEFAULT_TARGET_TAG,
          loopback_host: str = DEFAULT_LOOPBACK_HOST, loopback_port: int = DEFAULT_LOOPBACK_PORT,
          api_call_fn: Callable | None = None) -> dict[str, Any]:
    if not plan["changed"]:
        raise InboundError(
            "A matching loopback inbound already exists but is not tracked by Server Deployment; "
            "no automatic adoption or removal was attempted"
        )
    backup = write_backup(
        backup_dir, operation="add", profile_uuid=plan["profile_uuid"],
        profile_name=plan["profile_name"], before_config=plan["before_config"],
        after_config=plan["after_config"],
    )
    # Mark PENDING only after the optimistic-concurrency read has confirmed
    # that no newer profile revision exists, but before the mutating PATCH.
    pending = _state_document(
        status="PENDING", plan=plan, target_tag=target_tag,
        loopback_host=loopback_host, loopback_port=loopback_port,
        source_tag=source_tag, backup=backup,
    )
    _patch_transaction(
        panel, profile_uuid=plan["profile_uuid"], profile_name=plan["profile_name"],
        before=plan["before_config"], after=plan["after_config"],
        backup_dir=backup_dir, operation="add", api_call_fn=api_call_fn,
        backup_path=backup,
        before_patch=lambda: _mark_pending(Path(state_file), pending),
    )
    active = _state_document(
        status="ACTIVE", plan=plan, target_tag=target_tag,
        loopback_host=loopback_host, loopback_port=loopback_port,
        source_tag=source_tag, backup=backup,
    )
    _record_outcome(Path(state_file), active, backup)
    return {"applied": True, "status": "ACTIVE", "backup": str(backup),
            "profile_name": plan["profile_name"], "port": loopback_port}


def remove(panel: dict[str, Any], *, state_file: str | Path = DEFAULT_STATE_FILE,
           backup_dir: str | Path = DEFAULT_BACKUP_DIR,
           api_call_fn: Callable | None = None,
           xray_validator: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    state = read_state(state_file)
    if not state or state.get("status") != "ACTIVE":
        raise InboundError("Нет активной записи об управляемом loopback-inbound; удаление незарегистрированного inbound запрещено.")
    profile_uuid = _validate_uuid(state.get("profile_uuid"))
    profile_name = state.get("profile_name")
    if not isinstance(profile_name, str) or not profile_name:
        raise InboundError("В записи управляемого inbound отсутствует корректное имя профиля конфигурации.")
    profile = get_profile(panel, profile_uuid, profile_name, api_call_fn)
    before = copy.deepcopy(profile["config"])
    items = _inbounds(before)
    target_tag = state.get("target_tag")
    target_matches = [item for item in items if item.get("tag") == target_tag]
    if len(target_matches) != 1:
        raise InboundError("Тег управляемого inbound отсутствует или дублируется; требуется ручная проверка.")
    target = target_matches[0]
    if sha256_json(target) != state.get("inbound_sha256"):
        raise InboundError("Параметры управляемого inbound изменились после создания; автоматическое удаление запрещено.")
    expected_listen = state.get("listen")
    expected_port = state.get("port")
    if (not isinstance(expected_port, int) or isinstance(expected_port, bool)
            or not 1024 <= expected_port <= 65535 or expected_port == DEFAULT_PUBLIC_PORT
            or expected_listen != DEFAULT_LOOPBACK_HOST
            or target.get("listen") != expected_listen or target.get("port") != expected_port
            or target.get("protocol") != "vless"):
        raise InboundError("Параметры управляемого inbound больше не соответствуют сохранённому loopback-адресу VLESS.")
    stream = target.get("streamSettings")
    if not isinstance(stream, dict) or stream.get("security") != "reality":
        raise InboundError("Управляемый inbound больше не использует VLESS/REALITY.")
    sockopt = stream.get("sockopt")
    if not isinstance(sockopt, dict) or sockopt.get("acceptProxyProtocol") is not True:
        raise InboundError("У управляемого inbound больше не включён acceptProxyProtocol=true.")
    source_tag = state.get("source_tag")
    source = _one_by_tag(items, source_tag)
    _validate_source(source, source_tag, DEFAULT_PUBLIC_PORT)
    after = copy.deepcopy(before)
    after["inbounds"] = [item for item in after["inbounds"] if item.get("tag") != target_tag]
    if xray_validator:
        xray_validator(after)
    else:
        validate_xray_config(after)
    plan = {
        "profile_uuid": profile_uuid, "profile_name": profile_name,
        "before_config": before, "after_config": after,
        "target_inbound": target,
    }
    pending_state = copy.deepcopy(state)
    pending_state["status"] = "PENDING"
    pending_state["pending_operation"] = "remove"
    pending_state["updated_at"] = datetime.now(timezone.utc).isoformat()
    backup = _patch_transaction(
        panel, profile_uuid=profile_uuid, profile_name=profile_name,
        before=before, after=after, backup_dir=backup_dir,
        operation="remove", api_call_fn=api_call_fn,
        before_patch=lambda: _mark_pending(Path(state_file), pending_state),
    )
    state["status"] = "REMOVED"
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["last_backup_path"] = str(backup)
    _record_outcome(Path(state_file), state, backup)
    return {"removed": True, "status": "REMOVED", "backup": str(backup),
            "profile_name": profile_name}


def inspect_status(panel: dict[str, Any], state_file: str | Path = DEFAULT_STATE_FILE,
                   api_call_fn: Callable | None = None) -> dict[str, Any]:
    state = read_state(state_file)
    if not state:
        return {"state": "NOT_CONFIGURED", "message": "Запись об управляемом inbound отсутствует."}
    if state.get("status") == "PENDING":
        return {"state": "PENDING", "message": "Предыдущая операция была прервана; перед повтором проверьте состояние панели."}
    if state.get("status") not in ("ACTIVE", "REMOVED"):
        return {"state": "UNKNOWN", "message": "Неизвестное локальное состояние inbound."}
    profile = get_profile(panel, _validate_uuid(state.get("profile_uuid")),
                          state.get("profile_name"), api_call_fn)
    items = _inbounds(profile["config"])
    matches = [item for item in items if item.get("tag") == state.get("target_tag")]
    if state.get("status") == "REMOVED":
        if matches:
            return {"state": "DRIFTED", "message": "Inbound снова появился после управляемого удаления; требуется проверка."}
        return {"state": "OFF", "profile_name": state.get("profile_name")}
    if len(matches) != 1:
        return {"state": "DRIFTED", "message": "Управляемый inbound отсутствует или дублируется."}
    target = matches[0]
    if sha256_json(target) != state.get("inbound_sha256"):
        return {"state": "DRIFTED", "message": "Управляемый inbound отличается от сохранённого контрольного отпечатка."}
    return {"state": "ACTIVE", "profile_name": state.get("profile_name"),
            "listen": state.get("listen"), "port": state.get("port"),
            "target_tag": state.get("target_tag")}


def print_status(status: dict[str, Any], *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(status, ensure_ascii=False, sort_keys=True))
        return
    print(f"{_operator_text('Xray HAProxy inbound', 'Inbound Xray для HAProxy')}: {status.get('state', 'UNKNOWN')}")
    if status.get("profile_name"):
        print(f"{_operator_text('Config Profile', 'Профиль Config Profile')}: {status['profile_name']}")
    if status.get("listen") and status.get("port"):
        print(f"{_operator_text('Listener', 'Слушатель')}: {status['listen']}:{status['port']} ({status.get('target_tag', DEFAULT_TARGET_TAG)})")
    if status.get("message"):
        print(status["message"])


def interactive_menu(state_file: str | Path = DEFAULT_STATE_FILE,
                     api_state_file: str | Path = remnawave_api.DEFAULT_STATE_FILE) -> int:
    if os.geteuid() != 0:
        raise InboundError("Для управления inbound Xray и доступа к защищённому хранилищу API запустите команду от root.")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise InboundError("Управление inbound Xray требует интерактивного терминала.")
    panel = _load_panel(api_state_file)
    while True:
        status = inspect_status(panel, state_file)
        print("\n" + _operator_text("REMWNAWAVE / XRAY LOOPBACK BACKEND", "REMWNAWAVE / ЛОКАЛЬНЫЙ INBOUND XRAY"))
        print_status(status)
        if status["state"] in ("NOT_CONFIGURED", "OFF"):
            print("  1. " + _operator_text("Preview / add loopback inbound", "Проверить и добавить loopback inbound"))
            print("  0. " + _operator_text("Back", "Назад"))
            choice = input(_operator_text("Select: ", "Выбор: ")).strip()
            if choice == "0":
                return 0
            if choice != "1":
                print(_operator_text("Invalid selection", "Некорректный выбор"))
                continue
            profile_uuid, profile_name = select_profile(panel)
            plan = prepare(panel, profile_uuid=profile_uuid, profile_name=profile_name)
            print(f"\n{_operator_text('Candidate', 'Кандидат')}: {DEFAULT_TARGET_TAG} -> {DEFAULT_LOOPBACK_HOST}:{DEFAULT_LOOPBACK_PORT}")
            print(_operator_text(
                "REALITY privateKey, shortIds, serverNames and fallback are cloned unchanged.",
                "Параметры REALITY privateKey, shortIds, serverNames и fallback копируются без изменений."
            ))
            print(_operator_text(
                "The public :443 inbound is preserved byte-for-byte in the candidate.",
                "Публичный inbound :443 сохраняется в исходном виде."
            ))
            print(_operator_text(
                "Full candidate passed Xray config test; no Panel mutation has occurred.",
                "Вся конфигурация прошла проверку Xray; изменения в Panel ещё не вносились."
            ))
            if not plan["changed"]:
                print(_operator_text(
                    "Matching inbound already exists but is not tracked by Server Deployment; no adoption/removal is offered.",
                    "Совпадающий inbound уже существует, но не отслеживается Server Deployment. Автоматическое принятие или удаление не предлагается."
                ))
                continue
            _require_confirmation(
                "SINGLE-NODE",
                _operator_text(
                    "Confirm this Config Profile is assigned only to the intended disposable/test Node. If shared with another Node, cancel and use a dedicated profile.",
                    "Подтверди, что этот Config Profile назначен только тестовой Node. Если он общий с другой Node, отмени операцию и создай отдельный профиль."
                ),
            )
            _require_confirmation(
                "PATCH",
                _operator_text(
                    "A protected backup will be created before the Panel PATCH.",
                    "Перед PATCH в Panel будет создана защищённая резервная копия."
                )
            )
            result = apply(panel, plan, state_file=state_file)
            print(f"{_operator_text('Applied', 'Применено')}: {result['status']}; {_operator_text('backup', 'резервная копия')}: {result['backup']}")
            print(_operator_text(
                "Next: in Node → Core Configuration, enable Steal-Haproxy on the intended Node; then enable it in the same Internal Squad(s) as Steal.",
                "Далее: в Node → Core Configuration включи Steal-Haproxy на нужной Node, затем добавь его в те же Internal Squad(s), где включён Steal."
            ))
        elif status["state"] == "ACTIVE":
            print("  1. " + _operator_text("Status / verify", "Состояние и проверка"))
            print("  2. " + _operator_text("Remove managed inbound", "Удалить управляемый inbound"))
            print("  0. " + _operator_text("Back", "Назад"))
            choice = input(_operator_text("Select: ", "Выбор: ")).strip()
            if choice == "0":
                return 0
            if choice == "1":
                continue
            if choice == "2":
                _require_confirmation(
                    "REMOVE",
                    _operator_text(
                        "The managed loopback inbound will be removed from this Config Profile.",
                        "Управляемый loopback inbound будет удалён из этого Config Profile."
                    )
                )
                result = remove(panel, state_file=state_file)
                print(f"{_operator_text('Removed', 'Удалено')}; {_operator_text('backup', 'резервная копия')}: {result['backup']}")
            else:
                print(_operator_text("Invalid selection", "Некорректный выбор"))
        else:
            print("  1. " + _operator_text("Status / verify", "Состояние и проверка"))
            print("  0. " + _operator_text("Back", "Назад"))
            choice = input(_operator_text("Select: ", "Выбор: ")).strip()
            if choice == "0":
                return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("menu", "status", "preview", "apply", "remove"))
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_FILE),
                        help="protected lifecycle state file (not the API credential file)")
    parser.add_argument("--api-state-file", default=str(remnawave_api.DEFAULT_STATE_FILE),
                        help="shared Remnawave API credential file")
    parser.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR))
    parser.add_argument("--profile-uuid")
    parser.add_argument("--source-tag", default=DEFAULT_SOURCE_TAG)
    parser.add_argument("--target-tag", default=DEFAULT_TARGET_TAG)
    parser.add_argument("--loopback-host", default=DEFAULT_LOOPBACK_HOST)
    parser.add_argument("--loopback-port", type=int, default=DEFAULT_LOOPBACK_PORT)
    parser.add_argument("--public-port", type=int, default=DEFAULT_PUBLIC_PORT)
    parser.add_argument("--container", default=DEFAULT_CONTAINER)
    parser.add_argument("--xray-binary", default=DEFAULT_XRAY_BINARY)
    parser.add_argument("--docker-binary", default="docker")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.action in ("menu", "apply", "remove") and os.geteuid() != 0:
            raise InboundError("Для этой операции и доступа к защищённому хранилищу API требуются права root.")
        if args.action == "menu":
            return interactive_menu(args.state_file, args.api_state_file)
        panel = _load_panel(args.api_state_file)
        if args.action == "status":
            print_status(inspect_status(panel, args.state_file), as_json=args.json)
            return 0
        if args.action == "remove":
            state = read_state(args.state_file)
            if not state:
                raise InboundError(_operator_text("No managed inbound state exists", "Не найдено состояние управляемого inbound."))
            recorded_uuid = _validate_uuid(state.get("profile_uuid"))
            if args.profile_uuid and _validate_uuid(args.profile_uuid) != recorded_uuid:
                raise InboundError(
                    "UUID выбранного профиля не совпадает с профилем, записанным для этого управляемого inbound."
                )
            _require_confirmation("REMOVE", _operator_text("The managed loopback inbound will be removed from its Config Profile.", "Управляемый loopback inbound будет удалён из этого Config Profile."))
            result = remove(panel, state_file=args.state_file, backup_dir=args.backup_dir)
            print(f"{_operator_text('Managed inbound removed', 'Управляемый inbound удалён')}; {_operator_text('backup', 'резервная копия')}: {result['backup']}")
            return 0
        profile_uuid, profile_name = select_profile(panel, args.profile_uuid)
        plan = prepare(
            panel, profile_uuid=profile_uuid, profile_name=profile_name,
            source_tag=args.source_tag, target_tag=args.target_tag,
            loopback_host=args.loopback_host, loopback_port=args.loopback_port,
            public_port=args.public_port,
            xray_validator=lambda config: validate_xray_config(
                config, container=args.container, xray_binary=args.xray_binary,
                docker_binary=args.docker_binary,
            ),
        )
        print(f"{_operator_text('Config Profile', 'Профиль Config Profile')}: {profile_name}")
        print(f"{_operator_text('Target', 'Назначение')}: {args.target_tag} -> {args.loopback_host}:{args.loopback_port}")
        action = _operator_text("add", "добавить") if plan["changed"] else _operator_text("already present", "уже существует")
        print(f"{_operator_text('Action', 'Действие')}: {action}")
        print(_operator_text(
            "REALITY privateKey, shortIds, serverNames and fallback are preserved from the source inbound.",
            "Параметры REALITY privateKey, shortIds, serverNames и fallback сохраняются из исходного inbound."
        ))
        print(_operator_text(
            "The public source inbound is unchanged; Node/Squad activation is not performed by this tool.",
            "Исходный публичный inbound не изменяется. Активация на Node и в Internal Squad(s) этим инструментом не выполняется."
        ))
        if args.action == "preview":
            print(_operator_text("DRY-RUN: no Panel PATCH, backup or state change was made.", "ПРЕДПРОСМОТР: PATCH в Panel, резервная копия и изменение состояния не выполнялись."))
            return 0
        if not plan["changed"]:
            raise InboundError("Совпадающий inbound уже существует, но не зарегистрирован в Server Deployment. Автоматическое добавление в управление запрещено.")
        _require_confirmation(
            "SINGLE-NODE",
            _operator_text("Confirm this Config Profile is assigned only to the intended disposable/test Node. If shared with another Node, cancel and use a dedicated profile.", "Подтверди, что этот Config Profile назначен только тестовой Node. Если он общий с другой Node, отмени операцию и создай отдельный профиль."),
        )
        _require_confirmation("PATCH", _operator_text("A protected backup will be created before the Panel PATCH.", "Перед PATCH в Panel будет создана защищённая резервная копия."))
        result = apply(
            panel, plan, state_file=args.state_file, backup_dir=args.backup_dir,
            source_tag=args.source_tag, target_tag=args.target_tag,
            loopback_host=args.loopback_host, loopback_port=args.loopback_port,
        )
        print(f"{_operator_text('Applied', 'Применено')}: {result['status']}; {_operator_text('backup', 'резервная копия')}: {result.get('backup', 'not required')}")
        print(_operator_text("Next: in Node → Core Configuration, enable Steal-Haproxy on the intended Node; then enable it in the same Internal Squad(s) as Steal.", "Далее: в Node → Core Configuration включи Steal-Haproxy на нужной Node, затем добавь его в те же Internal Squad(s), где включён Steal."))
        return 0
    except (InboundError, remnawave_api.RemnawaveAPIError, ValueError) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
